<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import RulesAssistPanel from "./RulesAssistPanel.vue";
import RulesCheckDialog from "./RulesCheckDialog.vue";
import { isTaskRunning, runAsyncTask } from "../lib/asyncTask";
import {
  deleteNestingBatch,
  exportMultiTaskNestedDxf,
  exportSavedBatchDxf,
  getNestingBatchDetail,
  listEquipment,
  listMaterials,
  listNestingBatches,
  applySchemeThicknesses,
  listTasks,
  pickMultiDxfExportDirectory,
  runMultiTaskNesting,
  saveNestingBatch,
  type EquipmentProfile,
  type MaterialProfile,
  type MultiNestedPartMm,
  type MultiNestedSheetMm,
  type MultiNestingGroupResult,
  type MaterialScheme,
  type MultiTaskNestingResult,
  type MultiNestedDxfExportResult,
  type NestingBatchDetail,
  type NestingBatchSummary,
  type PackagingTask,
  type TaskStatus,
} from "../lib/tauri";

const props = defineProps<{
  initialTaskIds?: number[];
  initialBatchId?: number | null;
}>();

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "open-task", taskId: number): void;
  (e: "open-reports", month: string): void;
}>();

const STATUS_LABELS: Record<TaskStatus, string> = {
  draft: "草稿",
  designing: "设计中",
  trial_pending: "待试装",
  finalized: "已定稿",
  packed: "已装箱",
};

// High-contrast color palette per task on the SVG nesting sheet
const TASK_COLORS = [
  { fill: "rgba(37, 99, 235, 0.22)", stroke: "#1d4ed8", badge: "#1d4ed8" },
  { fill: "rgba(5, 150, 105, 0.22)", stroke: "#047857", badge: "#047857" },
  { fill: "rgba(217, 119, 6, 0.24)", stroke: "#b45309", badge: "#b45309" },
  { fill: "rgba(147, 51, 234, 0.22)", stroke: "#7e22ce", badge: "#7e22ce" },
  { fill: "rgba(220, 38, 38, 0.20)", stroke: "#b91c1c", badge: "#b91c1c" },
  { fill: "rgba(8, 145, 178, 0.22)", stroke: "#0e7490", badge: "#0e7490" },
  { fill: "rgba(202, 138, 4, 0.22)", stroke: "#a16207", badge: "#a16207" },
  { fill: "rgba(190, 24, 93, 0.20)", stroke: "#9d174d", badge: "#9d174d" },
];

const tasks = ref<PackagingTask[]>([]);
const materials = ref<MaterialProfile[]>([]);
const equipmentList = ref<EquipmentProfile[]>([]);
const batches = ref<NestingBatchSummary[]>([]);

const loading = ref<boolean>(false);
const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);

// Task selection & filter for new multi-task nesting
const selectedTaskIds = ref<number[]>([]);
const taskSearch = ref<string>("");
const onlyReadyTasks = ref<boolean>(false);

// Sheet & equipment parameters (strictly in mm)
const selectedEquipmentId = ref<number | null>(null);
const sheetLengthMm = ref<number>(1200);
const sheetWidthMm = ref<number>(1000);
const marginMm = ref<number>(10);
const partGapMm = ref<number>(10);
const allowRotation = ref<boolean>(true);
const forcedBatchRotationDeg = ref<number | null>(null);
const rulesGate = ref<{
  confirm: (input: { taskIds?: number[]; actor?: string }) => Promise<boolean>;
} | null>(null);

// Live calculation state vs recalled saved batch state
const liveResult = ref<MultiTaskNestingResult | null>(null);
const recalledDetail = ref<NestingBatchDetail | null>(null);
const recalledResult = ref<MultiTaskNestingResult | null>(null);
const confirmDeleteBatchId = ref<number | null>(null);

// Save batch form state
const batchName = ref<string>("");
const batchCreatedBy = ref<string>("");
const batchNotes = ref<string>("");

// Active group / sheet / hovered part in viewer
const activeGroupIdx = ref<number>(0);
const activeSheetIdx = ref<number>(0);
const inspectedPart = ref<MultiNestedPartMm | null>(null);

// Last DXF export result
const lastDxfExport = ref<MultiNestedDxfExportResult | null>(null);

const isRecallMode = computed<boolean>(() => recalledDetail.value !== null);

const displayedResult = computed<MultiTaskNestingResult | null>(() => {
  return isRecallMode.value ? recalledResult.value : liveResult.value;
});

const selectedEquipment = computed<EquipmentProfile | null>(() => {
  if (selectedEquipmentId.value === null) return null;
  return equipmentList.value.find((e) => e.id === selectedEquipmentId.value) ?? null;
});

const materialById = computed<Map<number, MaterialProfile>>(() => {
  const m = new Map<number, MaterialProfile>();
  for (const item of materials.value) {
    m.set(item.id, item);
  }
  return m;
});

const filteredTasks = computed<PackagingTask[]>(() => {
  const kw = taskSearch.value.trim().toLowerCase();
  return tasks.value.filter((t) => {
    if (onlyReadyTasks.value && !t.has_layer_plan) return false;
    if (!kw) return true;
    return [t.task_code, t.artifact_name, t.material_name ?? "", STATUS_LABELS[t.status]]
      .join(" ")
      .toLowerCase()
      .includes(kw);
  });
});

const selectedTaskObjects = computed<PackagingTask[]>(() => {
  const idSet = new Set(selectedTaskIds.value);
  return tasks.value.filter((t) => idSet.has(t.id));
});

const selectedUnfinalizedTasks = computed<PackagingTask[]>(() => {
  return selectedTaskObjects.value.filter(
    (t) => t.status !== "finalized" && t.status !== "packed"
  );
});

const selectedMissingLayerTasks = computed<PackagingTask[]>(() => {
  return selectedTaskObjects.value.filter((t) => !t.has_layer_plan);
});

const canRunNesting = computed<boolean>(() => {
  return (
    selectedTaskObjects.value.length > 0 &&
    selectedMissingLayerTasks.value.length === 0 &&
    sheetLengthMm.value > 0 &&
    sheetWidthMm.value > 0 &&
    !isTaskRunning("batch:nest")
  );
});

const activeGroup = computed<MultiNestingGroupResult | null>(() => {
  const res = displayedResult.value;
  if (!res || res.groups.length === 0) return null;
  const idx = Math.min(Math.max(0, activeGroupIdx.value), res.groups.length - 1);
  return res.groups[idx] ?? null;
});

const activeSheet = computed<MultiNestedSheetMm | null>(() => {
  const grp = activeGroup.value;
  if (!grp || grp.sheets.length === 0) return null;
  const idx = Math.min(Math.max(0, activeSheetIdx.value), grp.sheets.length - 1);
  return grp.sheets[idx] ?? null;
});

const taskColorMap = computed<Map<number, (typeof TASK_COLORS)[number]>>(() => {
  const map = new Map<number, (typeof TASK_COLORS)[number]>();
  const res = displayedResult.value;
  if (!res) return map;
  res.task_allocations.forEach((alloc, idx) => {
    map.set(alloc.task_id, TASK_COLORS[idx % TASK_COLORS.length]);
  });
  return map;
});

function colorForTask(taskId: number): (typeof TASK_COLORS)[number] {
  return taskColorMap.value.get(taskId) ?? TASK_COLORS[0];
}

function isTaskUnfinalized(status: string): boolean {
  return status !== "finalized" && status !== "packed";
}

function formatUnitPrice(materialId: number | null): string {
  if (materialId === null) return "—";
  const m = materialById.value.get(materialId);
  if (!m || m.unit_price_cny_m2 === null) return "未设单价";
  return `¥${m.unit_price_cny_m2.toFixed(2)}/㎡`;
}

function toggleTaskChecked(taskId: number): void {
  const idx = selectedTaskIds.value.indexOf(taskId);
  if (idx >= 0) {
    selectedTaskIds.value = selectedTaskIds.value.filter((id) => id !== taskId);
  } else {
    selectedTaskIds.value = [...selectedTaskIds.value, taskId];
  }
}

function selectAllReadyTasks(): void {
  selectedTaskIds.value = filteredTasks.value.filter((t) => t.has_layer_plan).map((t) => t.id);
}

function clearSelection(): void {
  selectedTaskIds.value = [];
}

function applySheetPreset(lenMm: number, widMm: number): void {
  sheetLengthMm.value = lenMm;
  sheetWidthMm.value = widMm;
}

function fillFromEquipmentBed(): void {
  if (!selectedEquipment.value) return;
  sheetLengthMm.value = selectedEquipment.value.bed_length_mm;
  sheetWidthMm.value = selectedEquipment.value.bed_width_mm;
}

function polygonToSvgPoints(poly: [number, number][], sheetHeightMm: number): string {
  return poly.map(([x, y]) => `${x.toFixed(2)},${(sheetHeightMm - y).toFixed(2)}`).join(" ");
}

function partFontSizeMm(part: MultiNestedPartMm, sheet: MultiNestedSheetMm): number {
  const minDim = Math.min(part.placed_width_mm, part.placed_height_mm);
  const maxSheet = Math.max(sheet.sheet_length_mm, sheet.sheet_width_mm);
  return Math.max(maxSheet * 0.012, Math.min(minDim * 0.16, maxSheet * 0.026));
}

function selectGroup(idx: number): void {
  activeGroupIdx.value = idx;
  activeSheetIdx.value = 0;
  inspectedPart.value = null;
}

function selectSheet(idx: number): void {
  activeSheetIdx.value = idx;
  inspectedPart.value = null;
}

function exitRecallMode(): void {
  recalledDetail.value = null;
  recalledResult.value = null;
  activeGroupIdx.value = 0;
  activeSheetIdx.value = 0;
  inspectedPart.value = null;
  lastDxfExport.value = null;
}

async function loadWorkspaceData(preserveBatchId?: number | null): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  try {
    const [taskList, matList, eqList, batchList] = await Promise.all([
      listTasks(),
      listMaterials(),
      listEquipment(),
      listNestingBatches(),
    ]);
    tasks.value = taskList;
    materials.value = matList;
    const cuttingEquipment = eqList.filter((e) => e.equipment_type !== "scanner");
    equipmentList.value = cuttingEquipment;
    batches.value = batchList;

    if (selectedEquipmentId.value === null && cuttingEquipment.length > 0) {
      const preferred =
        cuttingEquipment.find((e) => e.status === "active" && e.equipment_type === "oscillating_knife") ??
        cuttingEquipment.find((e) => e.status !== "retired") ??
        cuttingEquipment[0];
      selectedEquipmentId.value = preferred.id;
    }

    // Apply initial task IDs if provided
    if (props.initialTaskIds && props.initialTaskIds.length > 0) {
      const validIds = new Set(taskList.map((t) => t.id));
      selectedTaskIds.value = props.initialTaskIds.filter((id) => validIds.has(id));
    }

    const targetBatch = preserveBatchId ?? props.initialBatchId ?? null;
    if (targetBatch !== null) {
      await handleRecallBatch(targetBatch);
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

async function handleRunMultiTaskNesting(): Promise<void> {
  if (!canRunNesting.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  lastDxfExport.value = null;
  exitRecallMode();

  await runAsyncTask(
    {
      key: "batch:nest",
      label: `正在执行 ${selectedTaskIds.value.length} 个任务的多任务拼板与碰撞校验…`,
      errorTitle: "多任务拼板失败",
      onError: (msg) => {
        errorMessage.value = msg;
      },
    },
    async () => {
      const res = await runMultiTaskNesting({
        taskIds: selectedTaskIds.value,
        equipmentId: selectedEquipmentId.value,
        sheetLengthMm: Number(sheetLengthMm.value),
        sheetWidthMm: Number(sheetWidthMm.value),
        marginMm: Number(marginMm.value),
        partGapMm: Number(partGapMm.value),
        allowRotation: allowRotation.value,
        forcedRotationDeg: allowRotation.value ? null : forcedBatchRotationDeg.value,
      });
      liveResult.value = res;
      activeGroupIdx.value = 0;
      activeSheetIdx.value = 0;
      inspectedPart.value = null;
      noticeMessage.value = `拼板完成：共 ${res.group_count} 组 · ${res.total_sheet_count} 张板材（较单任务节省 ${res.comparison.sheets_saved} 张），碰撞校验${res.collision_check.passed ? "通过（0 重叠）" : "存在异常"}。`;
      return res;
    }
  );
}

async function handleSaveBatch(): Promise<void> {
  if (!liveResult.value || isTaskRunning("batch:save")) return;
  errorMessage.value = null;
  noticeMessage.value = null;

  await runAsyncTask(
    {
      key: "batch:save",
      label: "正在保存生产批次并写入每任务耗材与成本…",
      errorTitle: "保存生产批次失败",
      successToast: (saved) =>
        `已保存生产批次 ${saved.batch.batch_code}，并将耗材面积与材料成本写入 ${saved.tasks.length} 个任务。`,
      onError: (msg) => {
        errorMessage.value = msg;
      },
    },
    async () => {
      const saved = await saveNestingBatch({
        batch_name: batchName.value.trim(),
        equipment_id: selectedEquipmentId.value,
        equipment_name: selectedEquipment.value?.name ?? "",
        notes: batchNotes.value.trim(),
        created_by: batchCreatedBy.value.trim(),
        result_json: JSON.stringify(liveResult.value),
      });
      batches.value = await listNestingBatches();
      tasks.value = await listTasks();
      recalledDetail.value = saved;
      recalledResult.value = JSON.parse(saved.result_json) as MultiTaskNestingResult;
      batchName.value = "";
      batchNotes.value = "";
      noticeMessage.value = `已保存生产批次 ${saved.batch.batch_code}（共 ${saved.batch.task_count} 项任务，材料总成本 ¥${saved.batch.total_material_cost_cny.toFixed(2)}，已写入各任务与作业单）。`;
      emit("db-updated");
      return saved;
    }
  );
}

async function handleRecallBatch(batchId: number): Promise<void> {
  errorMessage.value = null;
  noticeMessage.value = null;
  lastDxfExport.value = null;
  confirmDeleteBatchId.value = null;
  try {
    const detail = await getNestingBatchDetail(batchId);
    recalledDetail.value = detail;
    recalledResult.value = JSON.parse(detail.result_json) as MultiTaskNestingResult;
    activeGroupIdx.value = 0;
    activeSheetIdx.value = 0;
    inspectedPart.value = null;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

function onBatchRotationChange(): void {
  if (allowRotation.value) {
    forcedBatchRotationDeg.value = null;
  }
}

async function adoptBatchScheme(scheme: MaterialScheme): Promise<void> {
  sheetLengthMm.value = scheme.sheet_length_mm;
  sheetWidthMm.value = scheme.sheet_width_mm;
  if (scheme.rotation_mode === "auto") {
    allowRotation.value = true;
    forcedBatchRotationDeg.value = null;
  } else {
    allowRotation.value = false;
    forcedBatchRotationDeg.value = scheme.rotation_deg ?? 0;
  }
  const assignments = (scheme.task_thicknesses ?? [])
    .filter((row) => row.task_id)
    .map((row) => ({
      task_id: row.task_id,
      sheet_thickness_mm: row.sheet_thickness_mm,
    }));
  if (assignments.length > 0) {
    await applySchemeThicknesses(assignments);
    tasks.value = await listTasks();
  }
  await handleRunMultiTaskNesting();
}

function batchExportTaskIds(): number[] {
  if (recalledDetail.value) {
    return recalledDetail.value.tasks
      .map((item) => item.task_id)
      .filter((id): id is number => id !== null);
  }
  return selectedTaskIds.value;
}

async function handleExportDxf(): Promise<void> {
  if (!displayedResult.value || isTaskRunning("batch:export-dxf")) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const allowed = await rulesGate.value?.confirm({
      taskIds: batchExportTaskIds(),
      actor: batchCreatedBy.value.trim(),
    });
    if (!allowed) return;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
    return;
  }

  const dir = await pickMultiDxfExportDirectory();
  if (!dir) return;

  await runAsyncTask(
    {
      key: "batch:export-dxf",
      label: "正在按板导出多任务拼板 DXF（含 MARK 任务归属标注）…",
      errorTitle: "拼板 DXF 导出失败",
      successToast: (res) => `已按板导出 ${res.sheet_count} 份拼板 DXF 文件。`,
      onError: (msg) => {
        errorMessage.value = msg;
      },
    },
    async () => {
      let res: MultiNestedDxfExportResult;
      if (recalledDetail.value) {
        res = await exportSavedBatchDxf(recalledDetail.value.batch.id, dir, 0.1);
      } else {
        const previewCode = batchName.value.trim() || "PREVIEW-BATCH";
        res = await exportMultiTaskNestedDxf({
          outputDir: dir,
          multiNestingResult: liveResult.value!,
          batchCode: previewCode,
          equipmentName: selectedEquipment.value?.name ?? "",
          chordToleranceMm: 0.1,
        });
      }
      lastDxfExport.value = res;
      noticeMessage.value = `已成功按板导出 ${res.sheet_count} 份 DXF 到目录：${dir}`;
      return res;
    }
  );
}

async function handleDeleteBatch(batchId: number): Promise<void> {
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    await deleteNestingBatch(batchId);
    confirmDeleteBatchId.value = null;
    if (recalledDetail.value?.batch.id === batchId) {
      exitRecallMode();
    }
    batches.value = await listNestingBatches();
    noticeMessage.value = "已删除该生产批次记录。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

watch(
  () => props.initialTaskIds,
  (nextIds) => {
    if (nextIds && nextIds.length > 0 && tasks.value.length > 0) {
      const validIds = new Set(tasks.value.map((t) => t.id));
      selectedTaskIds.value = nextIds.filter((id) => validIds.has(id));
      exitRecallMode();
    }
  }
);

watch(
  () => props.initialBatchId,
  (nextBatchId) => {
    if (nextBatchId !== null && nextBatchId !== undefined) {
      void handleRecallBatch(nextBatchId);
    }
  }
);

onMounted(() => {
  void loadWorkspaceData();
});
</script>

<template>
  <div class="batch-layout">
    <!-- Left Main Column: New Multi-Task Nesting or Recalled Batch Viewer -->
    <section class="main-column">
      <div class="col-header">
        <div>
          <h2 class="col-title">
            {{ isRecallMode ? `生产批次详情 · ${recalledDetail?.batch.batch_code}` : "多任务拼板排版与耗材分摊" }}
          </h2>
          <p class="col-sub">
            同材料同板厚自动分组拼板（包围盒排版 + 精确轮廓碰撞校验 · 单位 mm）；按包围盒面积占比分摊整板耗材（仅计材料成本，不含人工）。
          </p>
        </div>
        <div class="header-btns">
          <button
            v-if="isRecallMode"
            type="button"
            class="btn-secondary"
            @click="exitRecallMode"
          >
            + 新建拼板方案
          </button>
          <ActionButton
            v-if="displayedResult && displayedResult.total_sheet_count > 0"
            type="button"
            class="btn-secondary"
            task-key="batch:export-dxf"
            loading-text="导出 DXF 中…"
            @click="handleExportDxf"
          >
            {{ isRecallMode ? "重新导出拼板 DXF" : "按板导出拼板 DXF" }}
          </ActionButton>
          <button
            v-if="isRecallMode && recalledDetail"
            type="button"
            class="btn-secondary"
            @click="emit('open-reports', recalledDetail.batch.batch_month)"
          >
            查看 {{ recalledDetail.batch.batch_month }} 成本报表 →
          </button>
        </div>
      </div>

      <div v-if="noticeMessage" class="banner banner-ok">{{ noticeMessage }}</div>
      <div v-if="errorMessage" class="banner banner-err">{{ errorMessage }}</div>

      <!-- Recalled Batch Metadata Banner -->
      <div v-if="isRecallMode && recalledDetail" class="recall-card">
        <div class="recall-meta-row">
          <div>
            <span class="batch-code-pill">{{ recalledDetail.batch.batch_code }}</span>
            <strong class="recall-name">{{ recalledDetail.batch.batch_name }}</strong>
            <span v-if="recalledDetail.batch.has_unfinalized_tasks" class="warn-pill">
              含未定稿任务
            </span>
          </div>
          <span class="meta-muted">
            保存时间：{{ recalledDetail.batch.created_at }}
            <template v-if="recalledDetail.batch.created_by">
              · 操作人：{{ recalledDetail.batch.created_by }}
            </template>
          </span>
        </div>
        <div class="recall-specs">
          板材：{{ recalledDetail.batch.sheet_length_mm.toFixed(0) }} ×
          {{ recalledDetail.batch.sheet_width_mm.toFixed(0) }} mm · 留边
          {{ recalledDetail.batch.margin_mm }} mm · 件距
          {{ recalledDetail.batch.part_gap_mm }} mm · 刀宽
          {{ recalledDetail.batch.kerf_mm.toFixed(2) }} mm
          <template v-if="recalledDetail.batch.equipment_name">
            · 设备：{{ recalledDetail.batch.equipment_name }}
          </template>
          <template v-if="recalledDetail.batch.notes">
            · 备注：{{ recalledDetail.batch.notes }}
          </template>
        </div>
      </div>

      <!-- New Multi-Task Nesting Setup Panel (hidden while inspecting a recalled batch) -->
      <div v-if="!isRecallMode" class="setup-grid">
        <!-- Task picker -->
        <div class="card">
          <div class="card-head">
            <div class="card-title-row">
              <h3>1. 勾选参与拼板的任务</h3>
              <span class="count-pill">已勾选 {{ selectedTaskIds.length }} 项</span>
            </div>
            <div class="card-head-tools">
              <input
                v-model="taskSearch"
                type="search"
                class="mini-search"
                placeholder="搜索编号 / 文物 / 材料…"
              />
              <label class="mini-check">
                <input v-model="onlyReadyTasks" type="checkbox" />
                仅看已分层
              </label>
              <button type="button" class="btn-xs" @click="selectAllReadyTasks">全选已分层</button>
              <button type="button" class="btn-xs" @click="clearSelection">清空</button>
            </div>
          </div>

          <div v-if="selectedUnfinalizedTasks.length > 0" class="banner banner-warn">
            <strong>⚠️ 未定稿任务警告：</strong>
            已勾选 {{ selectedUnfinalizedTasks.length }} 个未定稿任务（{{
              selectedUnfinalizedTasks
                .map((t) => `${t.task_code}[${STATUS_LABELS[t.status]}]`)
                .join("、")
            }}）。未定稿任务的轮廓或间隙可能仍有变动，投产切割前请务必确认定稿！
          </div>

          <div v-if="selectedMissingLayerTasks.length > 0" class="banner banner-err">
            <strong>无法拼板：</strong>
            以下已勾选任务尚未生成分层方案（{{
              selectedMissingLayerTasks.map((t) => t.task_code).join("、")
            }}），请先在「取型」页生成分层或取消勾选。
          </div>

          <div class="task-picker-scroll">
            <div v-if="loading && tasks.length === 0" class="empty-mini">正在加载任务…</div>
            <div v-else-if="filteredTasks.length === 0" class="empty-mini">暂无匹配任务</div>
            <table v-else class="mini-table">
              <thead>
                <tr>
                  <th style="width: 30px;">选</th>
                  <th>任务编号 / 版本</th>
                  <th>文物名称</th>
                  <th>状态</th>
                  <th>材料 / 单价</th>
                  <th>分层状态</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="task in filteredTasks"
                  :key="task.id"
                  :class="{
                    'row-checked': selectedTaskIds.includes(task.id),
                    'row-disabled': !task.has_layer_plan,
                  }"
                  @click="toggleTaskChecked(task.id)"
                >
                  <td @click.stop>
                    <input
                      type="checkbox"
                      :checked="selectedTaskIds.includes(task.id)"
                      @change="toggleTaskChecked(task.id)"
                    />
                  </td>
                  <td class="mono">
                    {{ task.task_code }}
                    <span class="ver-tag">v{{ task.version_no }}</span>
                  </td>
                  <td>{{ task.artifact_name }}</td>
                  <td>
                    <div class="status-cell-stack">
                      <span :class="['status-pill', `status-${task.status}`]">
                        {{ STATUS_LABELS[task.status] }}
                      </span>
                      <span v-if="isTaskUnfinalized(task.status)" class="unfin-dot" title="未定稿">
                        未定稿
                      </span>
                    </div>
                  </td>
                  <td>
                    <span>{{ task.material_name || "未绑定" }}</span>
                    <span class="sub-inline"> · {{ formatUnitPrice(task.material_id) }}</span>
                  </td>
                  <td>
                    <span :class="task.has_layer_plan ? 'ready-ok' : 'ready-no'">
                      {{ task.has_layer_plan ? "已分层 ✓" : "未分层" }}
                    </span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- Sheet & Equipment parameters -->
        <div class="card">
          <div class="card-head">
            <h3>2. 拼板板材与设备参数（mm）</h3>
          </div>
          <div class="param-form">
            <label class="p-field">
              <span>加工设备档案</span>
              <select v-model="selectedEquipmentId" class="p-input">
                <option :value="null">不指定设备（刀宽 0.00 mm）</option>
                <option
                  v-for="eq in equipmentList"
                  :key="eq.id"
                  :value="eq.id"
                  :disabled="eq.status === 'retired'"
                >
                  {{ eq.name }}（台面 {{ eq.bed_length_mm }}×{{ eq.bed_width_mm }} mm · 刀宽
                  {{ eq.kerf_mm.toFixed(2) }} mm）
                </option>
              </select>
            </label>

            <div class="p-row-2">
              <label class="p-field">
                <span>板材长 X (mm)</span>
                <input v-model.number="sheetLengthMm" type="number" min="50" step="10" class="p-input" />
              </label>
              <label class="p-field">
                <span>板材宽 Y (mm)</span>
                <input v-model.number="sheetWidthMm" type="number" min="50" step="10" class="p-input" />
              </label>
            </div>

            <div class="preset-chips">
              <button type="button" class="btn-xs" @click="applySheetPreset(2000, 1200)">2000×1200 mm</button>
              <button type="button" class="btn-xs" @click="applySheetPreset(1200, 1000)">1200×1000 mm</button>
              <button type="button" class="btn-xs" @click="applySheetPreset(600, 400)">600×400 mm</button>
              <button
                v-if="selectedEquipment"
                type="button"
                class="btn-xs"
                @click="fillFromEquipmentBed"
              >
                按设备台面填入
              </button>
            </div>

            <div class="p-row-2">
              <label class="p-field">
                <span>板材留边 (mm)</span>
                <input v-model.number="marginMm" type="number" min="0" step="1" class="p-input" />
              </label>
              <label class="p-field">
                <span>件间间距 (mm)</span>
                <input v-model.number="partGapMm" type="number" min="0" step="1" class="p-input" />
              </label>
            </div>

            <label class="rot-check">
              <input v-model="allowRotation" type="checkbox" @change="onBatchRotationChange" />
              <span>
                允许 90° 旋转拼板（叠加刀宽补偿 +{{ (selectedEquipment?.kerf_mm ?? 0).toFixed(2) }} mm）
              </span>
            </label>

            <ActionButton
              type="button"
              class="btn-primary btn-run-full"
              task-key="batch:nest"
              :disabled="!canRunNesting"
              loading-text="正在分组拼板与碰撞校验…"
              @click="handleRunMultiTaskNesting"
            >
              执行多任务拼板计算（{{ selectedTaskIds.length }} 项任务）
            </ActionButton>
            <RulesAssistPanel
              mode="batch"
              :task-ids="selectedTaskIds"
              :equipment-id="selectedEquipmentId"
              :sheet-length-mm="Number(sheetLengthMm)"
              :sheet-width-mm="Number(sheetWidthMm)"
              :margin-mm="Number(marginMm)"
              :part-gap-mm="Number(partGapMm)"
              :kerf-mm="selectedEquipment?.kerf_mm ?? 0"
              :allow-rotation="allowRotation"
              :forced-rotation-deg="forcedBatchRotationDeg"
              :nesting-result="displayedResult"
              :source-batch-code="recalledDetail?.batch.batch_code ?? ''"
              :material-id="null"
              :material-name="''"
              :current-thickness-mm="null"
              @adopt="adoptBatchScheme"
            />
          </div>
        </div>
      </div>
      <RulesCheckDialog ref="rulesGate" />

      <!-- Nesting Results Area (Live Preview or Recalled Batch) -->
      <template v-if="displayedResult">
        <!-- Structured Warnings -->
        <div v-if="displayedResult.warnings.length > 0" class="warnings-stack">
          <div
            v-for="(w, idx) in displayedResult.warnings"
            :key="`bw-${idx}`"
            :class="['banner', w.level === 'danger' ? 'banner-err' : w.level === 'warning' ? 'banner-warn' : 'banner-info']"
          >
            <strong>【{{ w.title }}】</strong> {{ w.message }}
          </div>
        </div>

        <!-- Comparison KPI Cards (Multi-Task vs Single-Task) -->
        <div class="kpi-grid">
          <div class="kpi-card kpi-accent">
            <div class="kpi-label">拼板用板数 vs 单任务</div>
            <div class="kpi-value">
              {{ displayedResult.total_sheet_count }} 张
              <span class="kpi-sub-val">
                （单任务 {{ displayedResult.comparison.single_task_total_sheets }} 张）
              </span>
            </div>
            <div class="kpi-delta" :class="{ positive: displayedResult.comparison.sheets_saved > 0 }">
              {{
                displayedResult.comparison.sheets_saved > 0
                  ? `节省 ${displayedResult.comparison.sheets_saved} 张板（省 ${displayedResult.comparison.sheet_area_saved_m2.toFixed(4)} ㎡）`
                  : "板数与单任务持平"
              }}
            </div>
          </div>

          <div class="kpi-card">
            <div class="kpi-label">净轮廓利用率（拼板 vs 单任务）</div>
            <div class="kpi-value">
              {{ displayedResult.overall_utilization_pct.toFixed(2) }}%
              <span class="kpi-sub-val">
                vs {{ displayedResult.comparison.single_task_overall_utilization_pct.toFixed(2) }}%
              </span>
            </div>
            <div
              class="kpi-delta"
              :class="{ positive: displayedResult.comparison.utilization_gain_pct > 0 }"
            >
              {{
                displayedResult.comparison.utilization_gain_pct >= 0
                  ? `+${displayedResult.comparison.utilization_gain_pct.toFixed(2)} 个百分点`
                  : `${displayedResult.comparison.utilization_gain_pct.toFixed(2)} 个百分点`
              }}
            </div>
          </div>

          <div class="kpi-card">
            <div class="kpi-label">包围盒利用率（拼板 vs 单任务）</div>
            <div class="kpi-value">
              {{ displayedResult.overall_bbox_utilization_pct.toFixed(2) }}%
              <span class="kpi-sub-val">
                vs {{ displayedResult.comparison.single_task_overall_bbox_utilization_pct.toFixed(2) }}%
              </span>
            </div>
            <div
              class="kpi-delta"
              :class="{ positive: displayedResult.comparison.bbox_utilization_gain_pct > 0 }"
            >
              {{
                displayedResult.comparison.bbox_utilization_gain_pct >= 0
                  ? `+${displayedResult.comparison.bbox_utilization_gain_pct.toFixed(2)} 个百分点`
                  : `${displayedResult.comparison.bbox_utilization_gain_pct.toFixed(2)} 个百分点`
              }}
            </div>
          </div>

          <div class="kpi-card">
            <div class="kpi-label">耗材面积 / 材料总成本（仅材料）</div>
            <div class="kpi-value">
              ¥{{ displayedResult.total_material_cost_cny.toFixed(2) }}
              <span class="kpi-sub-val">
                · {{ displayedResult.total_allocated_area_m2.toFixed(4) }} ㎡
              </span>
            </div>
            <div
              class="kpi-delta"
              :class="{ positive: displayedResult.comparison.material_cost_saved_cny > 0 }"
            >
              {{
                displayedResult.comparison.material_cost_saved_cny > 0
                  ? `较单任务省材料费 ¥${displayedResult.comparison.material_cost_saved_cny.toFixed(2)}（不含人工）`
                  : "成本仅算材料、不算人工"
              }}
            </div>
          </div>

          <div class="kpi-card">
            <div class="kpi-label">轮廓碰撞校验</div>
            <div
              class="kpi-value"
              :class="displayedResult.collision_check.passed ? 'text-ok' : 'text-err'"
            >
              {{ displayedResult.collision_check.passed ? "通过 (0 重叠)" : "存在异常" }}
            </div>
            <div class="kpi-delta">
              越界 {{ displayedResult.collision_check.out_of_bounds_count }} · 最小净距
              {{
                displayedResult.collision_check.min_clearance_mm !== null
                  ? `${displayedResult.collision_check.min_clearance_mm.toFixed(2)} mm`
                  : "—"
              }}
            </div>
          </div>
        </div>

        <!-- Group & Sheet SVG Viewer -->
        <div class="card viewer-card">
          <div class="viewer-toolbar">
            <div class="group-tabs">
              <button
                v-for="(grp, gi) in displayedResult.groups"
                :key="grp.group_key"
                type="button"
                :class="['group-tab', { active: activeGroupIdx === gi }]"
                @click="selectGroup(gi)"
              >
                <span>{{ grp.group_label }}</span>
                <span class="group-tab-meta">
                  {{ grp.sheet_count }}板 · {{ grp.task_count }}任务 ·
                  {{ grp.overall_utilization_pct.toFixed(1) }}%
                </span>
              </button>
            </div>

            <div v-if="activeGroup && activeGroup.sheets.length > 0" class="sheet-tabs">
              <button
                v-for="(sh, si) in activeGroup.sheets"
                :key="`sh-${sh.sheet_index}`"
                type="button"
                :class="['sheet-tab', { active: activeSheetIdx === si }]"
                @click="selectSheet(si)"
              >
                {{ sh.sheet_code }} ({{ sh.part_count }}件 · {{ sh.utilization_pct.toFixed(1) }}%)
              </button>
            </div>
          </div>

          <div v-if="activeGroup" class="group-meta-bar">
            <span>
              <strong>同材料同板厚分组：</strong>{{ activeGroup.material_name }} · 板厚
              {{ activeGroup.sheet_thickness_mm.toFixed(1) }} mm
              <template v-if="activeGroup.unit_price_cny_m2 !== null">
                · 单价 ¥{{ activeGroup.unit_price_cny_m2.toFixed(2) }}/㎡
              </template>
              <template v-else> · 未设单价</template>
            </span>
            <span>
              本组对比：拼板 {{ activeGroup.sheet_count }} 张（{{
                activeGroup.overall_utilization_pct.toFixed(1)
              }}%）vs 单任务 {{ activeGroup.single_task_sheet_count }} 张（{{
                activeGroup.single_task_utilization_pct.toFixed(1)
              }}%）
            </span>
          </div>

          <!-- Interactive SVG Sheet Drawing (mm) -->
          <div v-if="activeSheet" class="svg-stage">
            <svg
              class="sheet-svg"
              :viewBox="`-18 -18 ${activeSheet.sheet_length_mm + 36} ${activeSheet.sheet_width_mm + 36}`"
              preserveAspectRatio="xMidYMid meet"
            >
              <!-- Outer Sheet Board -->
              <rect
                x="0"
                y="0"
                :width="activeSheet.sheet_length_mm"
                :height="activeSheet.sheet_width_mm"
                fill="#f8fafc"
                stroke="#334155"
                stroke-width="2.2"
              />
              <!-- Usable Margin Frame -->
              <rect
                :x="displayedResult.margin_mm"
                :y="displayedResult.margin_mm"
                :width="Math.max(0, activeSheet.sheet_length_mm - 2 * displayedResult.margin_mm)"
                :height="Math.max(0, activeSheet.sheet_width_mm - 2 * displayedResult.margin_mm)"
                fill="none"
                stroke="#94a3b8"
                stroke-width="1.1"
                stroke-dasharray="8 6"
              />
              <!-- Placed Parts -->
              <g
                v-for="part in activeSheet.parts"
                :key="part.part_code"
                class="svg-part-group"
                @mouseenter="inspectedPart = part"
                @click="inspectedPart = part"
              >
                <!-- Subtle BBox -->
                <rect
                  :x="part.bbox_mm.min_x_mm"
                  :y="activeSheet.sheet_width_mm - part.bbox_mm.max_y_mm"
                  :width="part.placed_width_mm"
                  :height="part.placed_height_mm"
                  fill="none"
                  :stroke="colorForTask(part.task_id).stroke"
                  stroke-opacity="0.35"
                  stroke-width="1"
                  stroke-dasharray="4 4"
                />
                <!-- Actual Cut Contour Polygon -->
                <polygon
                  :points="polygonToSvgPoints(part.placed_polyline_mm, activeSheet.sheet_width_mm)"
                  :fill="colorForTask(part.task_id).fill"
                  :stroke="colorForTask(part.task_id).stroke"
                  :stroke-width="inspectedPart?.part_code === part.part_code ? 3.2 : 1.8"
                />
                <!-- Task Code + Layer Code Center Label -->
                <text
                  :x="(part.bbox_mm.min_x_mm + part.bbox_mm.max_x_mm) * 0.5"
                  :y="
                    activeSheet.sheet_width_mm -
                    (part.bbox_mm.min_y_mm + part.bbox_mm.max_y_mm) * 0.5 -
                    partFontSizeMm(part, activeSheet) * 0.35
                  "
                  text-anchor="middle"
                  dominant-baseline="middle"
                  :font-size="partFontSizeMm(part, activeSheet)"
                  font-weight="700"
                  :fill="colorForTask(part.task_id).stroke"
                >
                  {{ part.task_code }}
                </text>
                <text
                  :x="(part.bbox_mm.min_x_mm + part.bbox_mm.max_x_mm) * 0.5"
                  :y="
                    activeSheet.sheet_width_mm -
                    (part.bbox_mm.min_y_mm + part.bbox_mm.max_y_mm) * 0.5 +
                    partFontSizeMm(part, activeSheet) * 0.72
                  "
                  text-anchor="middle"
                  dominant-baseline="middle"
                  :font-size="partFontSizeMm(part, activeSheet) * 0.85"
                  font-weight="600"
                  fill="#0f172a"
                >
                  {{ part.layer_code }}{{ part.rotation_deg ? ` R${part.rotation_deg}°` : ""
                  }}{{ part.is_unfinalized ? " ⚠" : "" }}
                </text>
              </g>

              <!-- Sheet Dimension Labels -->
              <text
                :x="activeSheet.sheet_length_mm * 0.5"
                :y="-6"
                text-anchor="middle"
                font-size="16"
                fill="#475569"
              >
                {{ activeSheet.sheet_length_mm.toFixed(0) }} mm
              </text>
              <text
                :x="activeSheet.sheet_length_mm + 10"
                :y="activeSheet.sheet_width_mm * 0.5"
                text-anchor="middle"
                font-size="16"
                fill="#475569"
                :transform="`rotate(90, ${activeSheet.sheet_length_mm + 10}, ${activeSheet.sheet_width_mm * 0.5})`"
              >
                {{ activeSheet.sheet_width_mm.toFixed(0) }} mm
              </text>
            </svg>

            <!-- Task Color Legend on Current Sheet -->
            <div class="sheet-legend">
              <span
                v-for="ts in activeSheet.tasks_on_sheet"
                :key="`leg-${ts.task_id}`"
                class="legend-chip"
                :style="{ borderColor: colorForTask(ts.task_id).stroke }"
              >
                <span
                  class="legend-swatch"
                  :style="{ background: colorForTask(ts.task_id).badge }"
                />
                <strong>{{ ts.task_code }}</strong>
                <span>{{ ts.artifact_name }}</span>
                <span class="legend-layers">({{ ts.layer_codes.join(", ") }})</span>
                <span v-if="ts.is_unfinalized" class="unfin-dot">未定稿</span>
              </span>
            </div>

            <!-- Hovered / Selected Part Inspector -->
            <div v-if="inspectedPart" class="part-inspector">
              <strong>{{ inspectedPart.task_code }} · {{ inspectedPart.layer_code }}</strong>
              <span>{{ inspectedPart.artifact_name }}</span>
              <span>
                坐标 ({{ inspectedPart.x_mm.toFixed(1) }}, {{ inspectedPart.y_mm.toFixed(1) }}) mm ·
                尺寸 {{ inspectedPart.placed_width_mm.toFixed(1) }}×{{
                  inspectedPart.placed_height_mm.toFixed(1)
                }}
                mm
              </span>
              <span>
                包围盒占比 <strong>{{ inspectedPart.bbox_share_pct.toFixed(2) }}%</strong> → 分摊耗材
                <strong>{{ inspectedPart.allocated_area_m2.toFixed(4) }} ㎡</strong>
                <template v-if="inspectedPart.allocated_cost_cny !== null">
                  · 材料费 <strong>¥{{ inspectedPart.allocated_cost_cny.toFixed(2) }}</strong>
                </template>
              </span>
            </div>
          </div>
        </div>

        <!-- Per-Task Cost Allocation Table -->
        <div class="card">
          <div class="card-head">
            <h3>每任务耗材分摊与材料成本明细（按包围盒面积占比分摊 · 仅材料费，不含人工）</h3>
          </div>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr>
                  <th>任务编号 / 文物</th>
                  <th>状态</th>
                  <th>材料 / 板厚</th>
                  <th>排入层数</th>
                  <th>包围盒合计 (mm²)</th>
                  <th>分摊耗材面积</th>
                  <th>单价 (元/㎡)</th>
                  <th>材料成本 (元)</th>
                  <th>单任务对比</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="alloc in displayedResult.task_allocations" :key="alloc.task_id">
                  <td>
                    <button
                      type="button"
                      class="link-code"
                      @click="emit('open-task', alloc.task_id)"
                    >
                      {{ alloc.task_code }} v{{ alloc.version_no }}
                    </button>
                    <div class="sub-cell">{{ alloc.artifact_name }}</div>
                  </td>
                  <td>
                    <span :class="['status-pill', `status-${alloc.task_status}`]">
                      {{ alloc.task_status_label }}
                    </span>
                    <div v-if="alloc.is_unfinalized" class="unfin-mini">未定稿</div>
                  </td>
                  <td>
                    <div>{{ alloc.material_name }}</div>
                    <div class="sub-cell">{{ alloc.sheet_thickness_mm.toFixed(1) }} mm</div>
                  </td>
                  <td class="num">{{ alloc.layer_count }}/{{ alloc.total_layer_count }} 层</td>
                  <td class="num mono">{{ alloc.bbox_area_mm2.toFixed(0) }}</td>
                  <td class="num mono">
                    <strong>{{ alloc.allocated_area_m2.toFixed(4) }} ㎡</strong>
                    <div class="sub-cell">{{ alloc.allocated_area_mm2.toFixed(0) }} mm²</div>
                  </td>
                  <td class="num mono">
                    {{
                      alloc.unit_price_cny_m2 !== null
                        ? `¥${alloc.unit_price_cny_m2.toFixed(2)}`
                        : "未设单价"
                    }}
                  </td>
                  <td class="num mono cost-strong">
                    {{
                      alloc.material_cost_cny !== null
                        ? `¥${alloc.material_cost_cny.toFixed(2)}`
                        : "—"
                    }}
                  </td>
                  <td class="sub-cell">
                    单任务 {{ alloc.single_task_sheet_count }} 板 ·
                    {{ alloc.single_task_utilization_pct.toFixed(1) }}%
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- Save Production Batch Form (Live Preview Mode) -->
        <div v-if="!isRecallMode" class="card save-batch-card">
          <div class="card-head">
            <h3>保存为生产批次记录（写入每任务耗材面积与材料成本）</h3>
          </div>
          <div class="save-form-row">
            <input
              v-model="batchName"
              type="text"
              class="p-input"
              placeholder="批次名称（可选，留空自动生成 PB-YYYYMMDD-NNN）"
            />
            <input
              v-model="batchCreatedBy"
              type="text"
              class="p-input"
              style="max-width: 150px;"
              placeholder="操作人（可选）"
            />
            <input
              v-model="batchNotes"
              type="text"
              class="p-input"
              placeholder="生产备注（可选）"
            />
            <ActionButton
              type="button"
              class="btn-primary"
              task-key="batch:save"
              :disabled="displayedResult.total_sheet_count <= 0"
              loading-text="保存中…"
              @click="handleSaveBatch"
            >
              保存生产批次并写入任务成本
            </ActionButton>
          </div>
        </div>

        <!-- Exported DXF Files Summary -->
        <div v-if="lastDxfExport" class="card dxf-result-card">
          <div class="card-head">
            <h3>已导出拼板 DXF 文件（共 {{ lastDxfExport.sheet_count }} 张板 · 单位 mm）</h3>
            <span class="meta-muted">
              最大弦高误差 {{ lastDxfExport.max_chord_error_mm.toFixed(4) }} mm
            </span>
          </div>
          <div class="dxf-file-list">
            <div v-for="sf in lastDxfExport.sheet_files" :key="sf.file_path" class="dxf-file-item">
              <div class="dxf-file-top">
                <strong class="mono">{{ sf.file_name }}</strong>
                <span class="meta-muted">{{ sf.group_label }} · 板{{ sf.sheet_index }} · {{ sf.part_count }} 件</span>
              </div>
              <div class="dxf-file-sub">MARK 归属：{{ sf.ownership_summary }}</div>
              <div class="dxf-file-path">{{ sf.file_path }}</div>
            </div>
          </div>
        </div>
      </template>
    </section>

    <!-- Right Resizable Pane: Production Batch History -->
    <ResizableRightPane
      storage-key="batch-nesting"
      title="生产批次记录"
      :default-width="360"
      :min-width="280"
      :max-width="560"
    >
      <div class="history-pane">
        <div class="history-head">
          <span class="count-pill">共 {{ batches.length }} 条批次</span>
          <button type="button" class="btn-xs" @click="loadWorkspaceData(recalledDetail?.batch.id ?? null)">
            刷新
          </button>
        </div>

        <div v-if="batches.length === 0" class="empty-mini">
          暂无已保存的生产批次记录。在左侧勾选多个任务执行拼板并保存后，可在此随时回看与重新导出 DXF。
        </div>

        <div v-else class="batch-list">
          <div
            v-for="b in batches"
            :key="b.id"
            :class="['batch-item', { active: recalledDetail?.batch.id === b.id }]"
            @click="handleRecallBatch(b.id)"
          >
            <div class="batch-item-top">
              <span class="batch-code-pill">{{ b.batch_code }}</span>
              <span v-if="b.has_unfinalized_tasks" class="unfin-dot">含未定稿</span>
              <span class="batch-time">{{ b.created_at.slice(0, 16) }}</span>
            </div>
            <div class="batch-item-name">{{ b.batch_name }}</div>
            <div class="batch-item-metrics">
              <span>{{ b.sheet_length_mm.toFixed(0) }}×{{ b.sheet_width_mm.toFixed(0) }} mm</span>
              <span>· {{ b.total_sheet_count }} 板（省 {{ b.sheets_saved }}）</span>
              <span>· 利用率 {{ b.overall_utilization_pct.toFixed(1) }}%</span>
            </div>
            <div class="batch-item-cost">
              <span>{{ b.task_count }} 项任务 · {{ b.total_allocated_area_m2.toFixed(4) }} ㎡</span>
              <strong>¥{{ b.total_material_cost_cny.toFixed(2) }}</strong>
            </div>
            <div class="batch-task-chips">
              <span v-for="tc in b.task_codes.slice(0, 5)" :key="`${b.id}-${tc}`" class="t-chip">
                {{ tc }}
              </span>
              <span v-if="b.task_codes.length > 5" class="t-chip">+{{ b.task_codes.length - 5 }}</span>
            </div>
            <div class="batch-item-actions" @click.stop>
              <button type="button" class="btn-xs" @click="handleRecallBatch(b.id)">回看详情</button>
              <template v-if="confirmDeleteBatchId === b.id">
                <button type="button" class="btn-xs btn-xs-danger" @click="handleDeleteBatch(b.id)">
                  确认删除
                </button>
                <button type="button" class="btn-xs" @click="confirmDeleteBatchId = null">取消</button>
              </template>
              <button
                v-else
                type="button"
                class="btn-xs btn-xs-muted"
                @click="confirmDeleteBatchId = b.id"
              >
                删除
              </button>
            </div>
          </div>
        </div>
      </div>
    </ResizableRightPane>
  </div>
</template>

<style scoped>
.batch-layout {
  display: flex;
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  min-height: 0;
  margin: 0 auto;
  overflow: hidden;
  background: var(--bg-app);
}

.main-column {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 16px 20px 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.col-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.col-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 700;
  color: var(--text-primary);
}

.col-sub {
  margin: var(--space-1) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.header-btns {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.setup-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(300px, 1fr);
  gap: 14px;
}

@media (max-width: 1120px) {
  .setup-grid {
    grid-template-columns: 1fr;
  }
}

.card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-card-pad);
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.card-head h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--text-primary);
}

.card-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.card-head-tools {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mini-search {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 12px;
  width: 160px;
  background: var(--bg-surface);
  color: var(--text-primary);
}

.mini-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-secondary);
  cursor: pointer;
}

.task-picker-scroll {
  max-height: 245px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 8px;
}

.mini-table,
.data-table {
  width: 100%;
  table-layout: fixed;
  border-collapse: collapse;
  font-size: var(--text-base);
}

.mini-table { min-width: 738px; }
.mini-table th:nth-child(1) { width: 34px; }
.mini-table th:nth-child(2) { width: 200px; }
.mini-table th:nth-child(3) { width: 180px; }
.mini-table th:nth-child(4) { width: 88px; }
.mini-table th:nth-child(5) { width: 150px; }
.mini-table th:nth-child(6) { width: 86px; }
.mini-table td,
.mini-table th { overflow-wrap: anywhere; }
.main-column .data-table { min-width: 1126px; }
.main-column .data-table th:nth-child(1) { width: 210px; }
.main-column .data-table th:nth-child(2) { width: 88px; }
.main-column .data-table th:nth-child(3) { width: 148px; }
.main-column .data-table th:nth-child(4) { width: 84px; }
.main-column .data-table th:nth-child(5) { width: 124px; }
.main-column .data-table th:nth-child(6) { width: 126px; }
.main-column .data-table th:nth-child(7) { width: 96px; }
.main-column .data-table th:nth-child(8) { width: 100px; }
.main-column .data-table th:nth-child(9) { width: 150px; }
.main-column .data-table td { overflow-wrap: break-word; word-break: normal; }

.mini-table th,
.mini-table td,
.data-table th,
.data-table td {
  padding: 9px 10px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: middle;
}

.mini-table th,
.data-table th {
  position: sticky;
  top: 0;
  background: var(--bg-subtle);
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-secondary);
  z-index: 1;
}

.mini-table tbody tr {
  cursor: pointer;
}

.mini-table tbody tr:hover {
  background: var(--bg-app);
}

.mini-table tbody tr.row-checked {
  background: var(--accent-soft);
}

.mini-table tbody tr.row-disabled {
  opacity: 0.65;
}

.param-form {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.p-row-2 {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 10px;
}

.p-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.p-input {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 6px 9px;
  font-size: var(--text-sm);
  background: var(--bg-input);
  color: var(--text-primary);
}

.preset-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.rot-check {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-primary);
  cursor: pointer;
}

.btn-run-full {
  width: 100%;
  margin-top: var(--space-2);
  min-height: var(--control-height-md);
  font-size: var(--text-base);
  justify-content: center;
}

.banner {
  padding: 9px 12px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
  line-height: 1.45;
}

.banner-ok {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
}

.banner-warn {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
}

.banner-err {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
}

.banner-info {
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  color: var(--info-strong);
}

.warnings-stack {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 10px;
}

.kpi-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 13px 15px;
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kpi-card.kpi-accent {
  border-color: var(--accent-border);
  background: var(--accent-soft);
}

.kpi-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.kpi-value {
  font-size: var(--text-xl);
  font-weight: 700;
  line-height: var(--leading-tight);
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}

.kpi-sub-val {
  font-size: var(--text-xs);
  font-weight: 500;
  color: var(--text-secondary);
}

.kpi-delta {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.kpi-delta.positive {
  color: var(--ok-strong);
  font-weight: 600;
}

.viewer-toolbar {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.group-tabs,
.sheet-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.group-tab,
.sheet-tab {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  color: var(--text-primary);
  border-radius: 7px;
  padding: 6px 10px;
  font-size: 12px;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.group-tab.active,
.sheet-tab.active {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
  font-weight: 600;
}

.group-tab-meta {
  font-size: 11px;
  opacity: 0.85;
}

.group-meta-bar {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-secondary);
  background: var(--bg-subtle);
  padding: 7px 10px;
  border-radius: 7px;
}

.svg-stage {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sheet-svg {
  width: 100%;
  max-height: 460px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
}

.svg-part-group {
  cursor: pointer;
}

.sheet-legend {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.legend-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 8px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  font-size: 11.5px;
}

.legend-swatch {
  width: 10px;
  height: 10px;
  border-radius: 999px;
}

.legend-layers {
  color: var(--text-secondary);
}

.part-inspector {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  font-size: var(--text-sm);
  color: var(--info-strong);
}

.table-scroll {
  overflow-x: auto;
}

.num {
  text-align: right !important;
}

.mono {
  font-family: var(--font-mono);
}

.cost-strong {
  color: var(--accent);
  font-weight: 700;
}

.sub-cell {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.sub-inline {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.link-code {
  appearance: none;
  border: 0;
  background: transparent;
  padding: 0;
  color: var(--accent);
  font-weight: 600;
  cursor: pointer;
  font-family: var(--font-mono);
}

.link-code:hover {
  text-decoration: underline;
}

.save-batch-card {
  border-color: var(--accent-border);
  background: var(--accent-soft);
}

.save-form-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
}

.save-form-row .p-input {
  flex: 1;
  min-width: 140px;
}

.dxf-result-card {
  border-color: var(--ok-border);
  background: var(--ok-soft);
}

.dxf-file-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.dxf-file-item {
  background: var(--bg-surface);
  border: 1px solid var(--ok-border);
  border-radius: var(--radius-md);
  padding: 7px 10px;
  font-size: var(--text-sm);
}

.dxf-file-top {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.dxf-file-sub {
  margin-top: 2px;
  color: var(--ok-strong);
  font-weight: 500;
}

.dxf-file-path {
  margin-top: 2px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  word-break: break-all;
}

.recall-card {
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  border-radius: var(--radius-lg);
  padding: 10px 14px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.recall-meta-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.recall-name {
  margin-left: 8px;
  font-size: 14px;
}

.recall-specs {
  font-size: 12px;
  color: var(--text-secondary);
}

.history-pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
}

.history-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.batch-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.batch-item {
  border: 1px solid var(--border);
  border-radius: 9px;
  padding: 10px 11px;
  background: var(--bg-surface);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 5px;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.batch-item:hover {
  border-color: var(--accent-border);
}

.batch-item.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.batch-item-top {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.batch-code-pill {
  display: inline-block;
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 700;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.batch-time {
  margin-left: auto;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.batch-item-name {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.batch-item-metrics {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.batch-item-cost {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: var(--text-sm);
}

.batch-item-cost strong {
  color: var(--accent);
}

.batch-task-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.t-chip {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.batch-item-actions {
  display: flex;
  gap: var(--space-2);
  margin-top: var(--space-2);
}

.btn-primary,
.btn-secondary,
.btn-xs {
  appearance: none;
  border-radius: var(--radius-md);
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
}

.btn-primary {
  border: 1px solid var(--accent);
  background: var(--accent);
  color: var(--text-on-accent);
  min-height: var(--control-height-sm);
  padding: 8px 15px;
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}

.btn-primary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-secondary {
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  min-height: var(--control-height-sm);
  padding: 8px 13px;
}

.btn-secondary:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.btn-xs {
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  padding: 4px 9px;
  font-size: var(--text-xs);
  font-weight: 500;
}

.btn-xs:hover {
  background: var(--bg-subtle);
}

.btn-xs-danger {
  border-color: var(--err-border);
  background: var(--err-soft);
  color: var(--err-strong);
}

.btn-xs-muted {
  color: var(--text-secondary);
}

.count-pill {
  font-size: var(--text-xs);
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.ver-tag {
  font-size: 10.5px;
  color: var(--text-secondary);
}

.status-cell-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: var(--text-xs);
  line-height: 1.2;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  font-weight: 600;
  white-space: nowrap;
}

.status-draft {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.status-designing {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.status-trial_pending {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.status-finalized {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.status-packed {
  background: var(--ok);
  color: var(--text-on-accent);
  border: 1px solid var(--ok);
}

.unfin-dot,
.warn-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 10.5px;
  line-height: 1.2;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
  font-weight: 600;
  white-space: nowrap;
}

.status-cell-stack .unfin-dot {
  margin-left: 0;
}

.unfin-mini {
  font-size: 10.5px;
  color: var(--warn);
  margin-top: 2px;
}

.ready-ok {
  color: var(--ok-strong);
  font-weight: 600;
}

.ready-no {
  color: var(--err);
}

.text-ok {
  color: var(--ok-strong);
}

.text-err {
  color: var(--err);
}

.meta-muted {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.empty-mini {
  padding: 18px 12px;
  text-align: center;
  font-size: 12px;
  color: var(--text-secondary);
}
</style>
