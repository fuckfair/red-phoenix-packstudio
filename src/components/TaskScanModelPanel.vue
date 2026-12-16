<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import ScanModel3DViewer from "./ScanModel3DViewer.vue";
import { runAsyncTask } from "../lib/asyncTask";
import {
  computeDimensionComparison,
  DEFAULT_SCANNER_MODEL,
  deleteTaskScanModel,
  formatScanBytes,
  importDemoBottleScanModel,
  importTaskScanModel,
  inspectScanModelFile,
  listTaskScanModels,
  loadScanModelPreview,
  pickScanModelFile,
  SCAN_DIM_DEVIATION_WARN_MM,
  setActiveTaskScanModel,
  type ScanModelBboxMm,
  type ScanModelInspectPayload,
  type ScanModelInspectResponse,
  type ScanPreviewMesh,
  type TaskScanModel,
} from "../lib/scanTauri";
import {
  listScannerEquipment,
  pickDefaultScannerModel,
  resolveScannerModelOptions,
} from "../lib/scannerEquipment";
import type { EquipmentProfile } from "../lib/tauri";

const props = defineProps<{
  taskId: number;
  taskCode: string;
  artifactName: string;
  taskLengthMm: number | null;
  taskWidthMm: number | null;
  taskHeightMm: number | null;
  isLocked: boolean;
  reloadToken?: number;
}>();

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "model-updated", model?: TaskScanModel): void;
}>();

const models = ref<TaskScanModel[]>([]);
const activeModel = ref<TaskScanModel | null>(null);
const activeInspect = ref<ScanModelInspectPayload | null>(null);

const loadingList = ref<boolean>(false);
const loadingPreview = ref<boolean>(false);
const inspectingFile = ref<boolean>(false);
const importingFile = ref<boolean>(false);
const importingDemo = ref<boolean>(false);
const deletingId = ref<number | null>(null);

const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);

// Pending file inspection & explicit unit confirmation state (NEVER silent)
const pendingInspect = ref<ScanModelInspectResponse | null>(null);
const pendingScaleFactor = ref<number>(1.0);
const pendingUnitNote = ref<string>("mm (原值)");
const pendingConflictMode = ref<"new_version" | "overwrite">("new_version");
const scannerModelInput = ref<string>(DEFAULT_SCANNER_MODEL);
const scannerProfiles = ref<EquipmentProfile[]>([]);
const scannerModelChoices = computed<string[]>(() =>
  resolveScannerModelOptions(scannerProfiles.value, scannerModelInput.value)
);

async function loadScannerProfiles(): Promise<void> {
  const profiles = await listScannerEquipment();
  scannerProfiles.value = profiles;
  scannerModelInput.value = pickDefaultScannerModel(profiles, scannerModelInput.value);
}

const displayedPreviewMesh = computed<ScanPreviewMesh | null>(() => {
  if (pendingInspect.value) {
    return pendingInspect.value.inspect.preview_mesh;
  }
  return activeInspect.value?.preview_mesh ?? null;
});

const displayedBboxMm = computed<ScanModelBboxMm | null>(() => {
  if (pendingInspect.value) {
    return pendingInspect.value.inspect.bbox_mm;
  }
  if (activeInspect.value) {
    return activeInspect.value.bbox_mm;
  }
  if (activeModel.value) {
    const m = activeModel.value;
    return {
      min_x_mm: m.bbox_min_x_mm,
      min_y_mm: m.bbox_min_y_mm,
      min_z_mm: m.bbox_min_z_mm,
      max_x_mm: m.bbox_max_x_mm,
      max_y_mm: m.bbox_max_y_mm,
      max_z_mm: m.bbox_max_z_mm,
      length_x_mm: m.length_x_mm,
      width_y_mm: m.width_y_mm,
      height_z_mm: m.height_z_mm,
    };
  }
  return null;
});

const displayedLabel = computed<string>(() => {
  if (pendingInspect.value) {
    return `待确认：${pendingInspect.value.inspect.filename}`;
  }
  if (activeModel.value) {
    return `${activeModel.value.source_filename} (v${activeModel.value.version_no})`;
  }
  return "";
});

const dimComparison = computed(() => {
  const bb = displayedBboxMm.value;
  if (!bb) return null;
  return computeDimensionComparison(
    {
      length_x_mm: bb.length_x_mm,
      width_y_mm: bb.width_y_mm,
      height_z_mm: bb.height_z_mm,
    },
    {
      length_mm: props.taskLengthMm,
      width_mm: props.taskWidthMm,
      height_mm: props.taskHeightMm,
    },
    SCAN_DIM_DEVIATION_WARN_MM
  );
});

const unitNeedsExplicitChoice = computed<boolean>(() => {
  if (!pendingInspect.value) return false;
  return pendingInspect.value.inspect.unit_check.status === "warning";
});

const unitChoiceConfirmed = ref<boolean>(false);

async function loadModelsAndActivePreview(): Promise<void> {
  if (!props.taskId) return;
  loadingList.value = true;
  errorMessage.value = null;
  try {
    const list = await listTaskScanModels(props.taskId);
    models.value = list;
    const chosen = list.find((m) => m.is_active) ?? list[0] ?? null;
    activeModel.value = chosen;
    activeInspect.value = null;
    if (chosen?.scanner_model && !props.isLocked) {
      const options = resolveScannerModelOptions(scannerProfiles.value, chosen.scanner_model);
      if (options.includes(chosen.scanner_model)) {
        scannerModelInput.value = chosen.scanner_model;
      }
    }
    if (chosen) {
      await loadPreviewForModel(chosen.id);
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loadingList.value = false;
  }
}

async function loadPreviewForModel(modelId: number): Promise<void> {
  loadingPreview.value = true;
  errorMessage.value = null;
  try {
    const res = await loadScanModelPreview(modelId);
    if (res && res.model) {
      activeModel.value = res.model;
      activeInspect.value = res.inspect;
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loadingPreview.value = false;
  }
}

async function handlePickAndInspectFile(): Promise<void> {
  if (props.isLocked || inspectingFile.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const picked = await pickScanModelFile();
    if (!picked) return;
    await inspectCandidateFile(picked, 1.0, "mm (原值)", false);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function inspectCandidateFile(
  filePath: string,
  scaleFactor: number,
  unitNote: string,
  confirmedUnit: boolean
): Promise<void> {
  inspectingFile.value = true;
  errorMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:inspect-file",
        label: "正在解析三维网格与包围盒（mm）…",
        errorTitle: "三维模型解析失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        inspectScanModelFile({
          filePath,
          scaleFactor,
          taskId: props.taskId,
          includePreview: true,
        })
    );
    if (!res) return;
    pendingInspect.value = res;
    pendingScaleFactor.value = scaleFactor;
    pendingUnitNote.value = unitNote;
    pendingConflictMode.value = res.has_same_name_in_task ? "overwrite" : "new_version";
    unitChoiceConfirmed.value = confirmedUnit || res.inspect.unit_check.status === "ok";
  } finally {
    inspectingFile.value = false;
  }
}

async function handleSelectUnitOption(scaleFactor: number, label: string): Promise<void> {
  if (!pendingInspect.value || inspectingFile.value) return;
  await inspectCandidateFile(pendingInspect.value.inspect.file_path, scaleFactor, label, true);
}

function handleCancelPending(): void {
  pendingInspect.value = null;
  pendingScaleFactor.value = 1.0;
  pendingUnitNote.value = "mm (原值)";
  unitChoiceConfirmed.value = false;
  errorMessage.value = null;
}

async function handleConfirmImport(): Promise<void> {
  if (!pendingInspect.value || importingFile.value || props.isLocked) return;
  if (unitNeedsExplicitChoice.value && !unitChoiceConfirmed.value) {
    errorMessage.value = "检测到单位异常，请先在上方点击选择一个换算倍率（或「保持原数值」）后再确认导入。";
    return;
  }
  importingFile.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const filePath = pendingInspect.value.inspect.file_path;
    const res = await runAsyncTask(
      {
        key: "scan:import-file",
        label: "正在复制三维模型至应用数据目录并存入任务…",
        errorTitle: "三维模型导入失败",
        successToast: (r) => `已导入三维模型 ${r.model.source_filename} (v${r.model.version_no})`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        importTaskScanModel({
          task_id: props.taskId,
          file_path: filePath,
          scale_factor: pendingScaleFactor.value,
          unit_note: pendingUnitNote.value,
          scanner_model: scannerModelInput.value.trim() || DEFAULT_SCANNER_MODEL,
          conflict_mode: pendingConflictMode.value,
        })
    );
    if (!res) return;
    pendingInspect.value = null;
    unitChoiceConfirmed.value = false;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    models.value = await listTaskScanModels(props.taskId);
    noticeMessage.value = `已存入任务：${res.model.source_filename}（v${res.model.version_no} · ${res.model.scanner_model} · ${res.model.length_x_mm.toFixed(1)} × ${res.model.width_y_mm.toFixed(1)} × ${res.model.height_z_mm.toFixed(1)} mm）。`;
    emit("db-updated");
    emit("model-updated", res.model);
  } finally {
    importingFile.value = false;
  }
}

async function handleImportDemoBottle(): Promise<void> {
  if (importingDemo.value || props.isLocked) return;
  importingDemo.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  pendingInspect.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:import-demo-bottle",
        label: "正在生成合成瓶体演示 STL（120×120×240 mm）并导入…",
        errorTitle: "导入演示瓶体 STL 失败",
        successToast: (r) =>
          `已导入演示瓶体 STL（${r.model.length_x_mm.toFixed(1)}×${r.model.width_y_mm.toFixed(1)}×${r.model.height_z_mm.toFixed(1)} mm）`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () => importDemoBottleScanModel(props.taskId, "new_version")
    );
    if (!res) return;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    models.value = await listTaskScanModels(props.taskId);
    noticeMessage.value = `已一键导入合成瓶体演示模型：${res.model.source_filename}（预置 120.0 × 120.0 × 240.0 mm，实测包围盒 ${res.model.length_x_mm.toFixed(1)} × ${res.model.width_y_mm.toFixed(1)} × ${res.model.height_z_mm.toFixed(1)} mm，扫描仪 ${res.model.scanner_model}）。`;
    emit("db-updated");
    emit("model-updated", res.model);
  } finally {
    importingDemo.value = false;
  }
}

async function handleSwitchVersion(model: TaskScanModel): Promise<void> {
  if (loadingPreview.value) return;
  pendingInspect.value = null;
  errorMessage.value = null;
  try {
    if (!props.isLocked && !model.is_active) {
      await setActiveTaskScanModel(props.taskId, model.id);
      models.value = await listTaskScanModels(props.taskId);
    }
    await loadPreviewForModel(model.id);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function handleDeleteModel(model: TaskScanModel): Promise<void> {
  if (props.isLocked || deletingId.value !== null) return;
  deletingId.value = model.id;
  errorMessage.value = null;
  try {
    await deleteTaskScanModel(model.id);
    await loadModelsAndActivePreview();
    noticeMessage.value = `已删除三维模型版本 v${model.version_no}（${model.source_filename}）。`;
    emit("db-updated");
    emit("model-updated", activeModel.value ?? undefined);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    deletingId.value = null;
  }
}

watch(
  () => [props.taskId, props.reloadToken],
  () => {
    pendingInspect.value = null;
    errorMessage.value = null;
    noticeMessage.value = null;
    void loadModelsAndActivePreview();
  }
);

onMounted(() => {
  void loadScannerProfiles().then(() => loadModelsAndActivePreview());
});
</script>

<template>
  <div class="scan-panel" data-testid="task-scan-panel">
    <!-- Top action bar -->
    <div class="scan-head-card">
      <div class="scan-head-row">
        <div>
          <h4 class="scan-title">三维扫描模型导入与尺寸核对（mm）</h4>
          <p class="scan-sub">
            支持 POP 4 / Revo Scan 等设备导出的 STL、OBJ、网格 PLY（点云 PLY 将提示先建网）。扫描仪型号从设备库选择，本阶段只做导入、预览与包围盒核对。
          </p>
        </div>
        <span class="scanner-badge">扫描仪：{{ scannerModelInput || DEFAULT_SCANNER_MODEL }}</span>
      </div>

      <div class="scan-controls">
        <ActionButton
          type="button"
          class="btn btn-primary"
          :loading="inspectingFile"
          loading-text="解析中…"
          :disabled="isLocked || importingFile || importingDemo"
          @click="handlePickAndInspectFile"
        >
          导入 STL / OBJ / PLY
        </ActionButton>

        <ActionButton
          type="button"
          class="btn btn-accent-outline"
          :loading="importingDemo"
          loading-text="生成导入中…"
          :disabled="isLocked || inspectingFile || importingFile"
          @click="handleImportDemoBottle"
        >
          一键导入演示瓶体 STL (120×120×240 mm)
        </ActionButton>

        <label class="scanner-input-wrap">
          <span>绑定扫描仪型号（设备库）</span>
          <select
            v-model="scannerModelInput"
            class="scanner-select"
            data-testid="scan-scanner-select"
            :disabled="isLocked"
          >
            <option v-for="name in scannerModelChoices" :key="name" :value="name">
              {{ name }}
            </option>
          </select>
        </label>
      </div>

      <p v-if="isLocked" class="lock-hint">
        当前任务已定稿锁定，仅可查看已存档三维模型；如需更新模型请先「新建版本」。
      </p>
    </div>

    <div v-if="errorMessage" class="banner banner-err" data-testid="scan-error-banner">
      {{ errorMessage }}
    </div>
    <div v-if="noticeMessage" class="banner banner-ok" data-testid="scan-notice-banner">
      {{ noticeMessage }}
    </div>

    <!-- Pending import inspection + explicit unit check confirmation -->
    <section
      v-if="pendingInspect"
      class="pending-card"
      :class="{ 'pending-card-warn': unitNeedsExplicitChoice }"
      data-testid="scan-pending-import"
    >
      <div class="pending-head">
        <div>
          <strong>待确认导入：{{ pendingInspect.inspect.filename }}</strong>
          <span class="pending-meta">
            {{ pendingInspect.inspect.file_format.toUpperCase() }} ·
            {{ pendingInspect.inspect.vertex_count.toLocaleString() }} 顶点 ·
            {{ pendingInspect.inspect.face_count.toLocaleString() }} 三角面 ·
            {{ formatScanBytes(pendingInspect.inspect.file_size_bytes) }}
          </span>
        </div>
        <button type="button" class="btn-link" @click="handleCancelPending">取消</button>
      </div>

      <!-- Unit anomaly explicit warning & one-click conversion (NEVER silent) -->
      <div
        v-if="pendingInspect.inspect.unit_check.status === 'warning'"
        class="unit-warning-box"
        data-testid="scan-unit-warning"
      >
        <div class="unit-warning-title">{{ pendingInspect.inspect.unit_check.title }}</div>
        <p class="unit-warning-msg">{{ pendingInspect.inspect.unit_check.message }}</p>
        <div class="unit-options-grid">
          <button
            v-for="opt in pendingInspect.inspect.unit_check.options"
            :key="opt.scale_factor"
            type="button"
            :class="[
              'unit-opt-btn',
              {
                selected:
                  unitChoiceConfirmed &&
                  Math.abs(pendingScaleFactor - opt.scale_factor) < 1e-6,
                recommended: opt.recommended,
              },
            ]"
            :disabled="inspectingFile"
            @click="handleSelectUnitOption(opt.scale_factor, opt.label)"
          >
            <span class="opt-label">
              {{ opt.label }}
              <em v-if="opt.recommended" class="opt-rec">推荐</em>
            </span>
            <span class="opt-preview">
              换算后：{{ opt.preview_bbox_mm.length_x_mm.toFixed(1) }} ×
              {{ opt.preview_bbox_mm.width_y_mm.toFixed(1) }} ×
              {{ opt.preview_bbox_mm.height_z_mm.toFixed(1) }} mm
            </span>
          </button>
        </div>
      </div>

      <div v-else class="unit-ok-bar">
        <span>✓ 单位校验正常（mm）：当前包围盒</span>
        <strong>
          {{ pendingInspect.inspect.bbox_mm.length_x_mm.toFixed(1) }} ×
          {{ pendingInspect.inspect.bbox_mm.width_y_mm.toFixed(1) }} ×
          {{ pendingInspect.inspect.bbox_mm.height_z_mm.toFixed(1) }} mm
        </strong>
      </div>

      <!-- Same-name conflict choice -->
      <div v-if="pendingInspect.has_same_name_in_task" class="conflict-box">
        <div class="conflict-title">
          当前任务已存在同名文件「{{ pendingInspect.inspect.filename }}」，请选择处理方式：
        </div>
        <div class="conflict-radios">
          <label class="radio-chip">
            <input v-model="pendingConflictMode" type="radio" value="overwrite" />
            <span>覆盖原模型</span>
          </label>
          <label class="radio-chip">
            <input v-model="pendingConflictMode" type="radio" value="new_version" />
            <span>另存为新版本</span>
          </label>
        </div>
      </div>

      <div class="pending-actions">
        <ActionButton
          type="button"
          class="btn btn-primary"
          :loading="importingFile"
          loading-text="导入存档中…"
          :disabled="inspectingFile || (unitNeedsExplicitChoice && !unitChoiceConfirmed)"
          @click="handleConfirmImport"
        >
          {{
            unitNeedsExplicitChoice && !unitChoiceConfirmed
              ? "请先点击上方换算选项确认单位"
              : `确认导入并存入任务（${pendingUnitNote}）`
          }}
        </ActionButton>
        <button type="button" class="btn btn-subtle" :disabled="importingFile" @click="handleCancelPending">
          取消
        </button>
      </div>
    </section>

    <!-- Three.js 3D Preview -->
    <div v-if="displayedBboxMm" class="preview-block">
      <div v-if="loadingPreview" class="loading-inline">正在加载三维模型网格预览…</div>
      <ScanModel3DViewer
        v-else
        :preview-mesh="displayedPreviewMesh"
        :bbox-mm="displayedBboxMm"
        :model-label="displayedLabel"
      />

      <!-- Bounding box & task recorded dimension comparison table -->
      <section v-if="dimComparison" class="compare-card" data-testid="scan-dim-compare">
        <div class="compare-head">
          <h5>包围盒尺寸与任务录入尺寸核对（mm）</h5>
          <span
            v-if="dimComparison.has_deviation_warning"
            class="pill pill-warn"
            data-testid="scan-dim-warn-pill"
          >
            偏差超 {{ SCAN_DIM_DEVIATION_WARN_MM }} mm（已标黄）
          </span>
          <span v-else-if="dimComparison.has_task_dims" class="pill pill-ok">
            三向偏差 ≤ {{ SCAN_DIM_DEVIATION_WARN_MM }} mm
          </span>
          <span v-else class="pill pill-neutral">任务未录入参考尺寸</span>
        </div>

        <table class="compare-table">
          <thead>
            <tr>
              <th>维度</th>
              <th>扫描模型包围盒 (mm)</th>
              <th>任务录入尺寸 (mm)</th>
              <th>偏差 (mm)</th>
              <th>核对</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in dimComparison.rows"
              :key="row.key"
              :class="{ 'row-warn': row.exceeds_threshold }"
              :data-testid="`scan-dim-row-${row.key}`"
            >
              <td>{{ row.label }}</td>
              <td class="num-cell">{{ row.model_mm.toFixed(1) }}</td>
              <td class="num-cell">{{ row.task_mm !== null ? row.task_mm.toFixed(1) : "未录入" }}</td>
              <td class="num-cell">
                <template v-if="row.diff_mm !== null">
                  {{ row.diff_mm >= 0 ? "+" : "" }}{{ row.diff_mm.toFixed(1) }}
                </template>
                <template v-else>—</template>
              </td>
              <td>
                <span v-if="row.exceeds_threshold" class="cell-badge-warn">偏差超 5mm</span>
                <span v-else-if="row.diff_mm !== null" class="cell-badge-ok">一致</span>
                <span v-else class="cell-badge-muted">待录入</span>
              </td>
            </tr>
          </tbody>
        </table>

        <p v-if="dimComparison.axis_order_mismatch_hint" class="axis-hint">
          提示：按三边长短排序后与任务尺寸偏差在 5 mm 内，可能是扫描坐标系朝向与录入长宽高顺序不同（姿态调整将在下一切片提供）。
        </p>
      </section>

      <!-- Stored model metadata card -->
      <section v-if="activeModel && !pendingInspect" class="meta-card" data-testid="scan-model-meta">
        <div class="meta-title">已存档模型信息（任务 {{ taskCode }} · {{ artifactName }}）</div>
        <div class="meta-grid">
          <div class="meta-item">
            <span class="meta-k">来源文件名</span>
            <span class="meta-v">{{ activeModel.source_filename }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">扫描仪型号</span>
            <span class="meta-v">{{ activeModel.scanner_model }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">导入时间</span>
            <span class="meta-v">{{ activeModel.imported_at }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">版本 / 格式</span>
            <span class="meta-v">
              v{{ activeModel.version_no }} · {{ activeModel.file_format.toUpperCase() }}（{{
                formatScanBytes(activeModel.file_size_bytes)
              }}）
            </span>
          </div>
          <div class="meta-item">
            <span class="meta-k">网格统计</span>
            <span class="meta-v">
              {{ activeModel.vertex_count.toLocaleString() }} 顶点 /
              {{ activeModel.face_count.toLocaleString() }} 三角面
            </span>
          </div>
          <div class="meta-item">
            <span class="meta-k">单位换算</span>
            <span class="meta-v">{{ activeModel.unit_note }}</span>
          </div>
        </div>
      </section>

      <!-- Saved versions list -->
      <section v-if="models.length > 0" class="versions-card">
        <div class="versions-head">任务已存扫描版本（{{ models.length }}）</div>
        <div class="versions-list">
          <div
            v-for="item in models"
            :key="item.id"
            :class="['version-row', { active: activeModel?.id === item.id }]"
          >
            <button type="button" class="version-select" @click="handleSwitchVersion(item)">
              <span class="ver-tag">v{{ item.version_no }}</span>
              <span class="ver-name">{{ item.source_filename }}</span>
              <span class="ver-dims">
                {{ item.length_x_mm.toFixed(1) }}×{{ item.width_y_mm.toFixed(1) }}×{{
                  item.height_z_mm.toFixed(1)
                }}
                mm
              </span>
              <span v-if="item.is_active" class="ver-active-dot">当前</span>
            </button>
            <button
              v-if="!isLocked"
              type="button"
              class="ver-del-btn"
              :disabled="deletingId === item.id"
              title="删除此版本"
              @click="handleDeleteModel(item)"
            >
              删除
            </button>
          </div>
        </div>
      </section>
    </div>

    <!-- Empty state -->
    <div v-else-if="!loadingList && !pendingInspect" class="empty-scan-box">
      <div class="empty-title">当前任务尚未导入三维扫描模型</div>
      <p class="empty-desc">
        点击上方「导入 STL / OBJ / PLY」加载 Revo Scan 导出的三角网格模型，或点击「一键导入演示瓶体 STL」立即体验 POP 4 扫描模型预览与尺寸核对全链路。
      </p>
    </div>
  </div>
</template>

<style scoped>
.scan-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.scan-head-card,
.pending-card,
.compare-card,
.meta-card,
.versions-card {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 12px;
  background: var(--bg-surface);
}

.scan-head-row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 10px;
}

.scan-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.scan-sub {
  margin: 4px 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.5;
}

.scanner-badge {
  flex-shrink: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.scan-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-btn-gap);
  margin-top: var(--space-2);
}

.scanner-input-wrap {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.scanner-select,
.scanner-input {
  min-width: 120px;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-sm);
}

.lock-hint {
  margin: 10px 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.btn {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 7px 12px;
  font-size: var(--text-sm);
  font-weight: 500;
  cursor: pointer;
}

.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-primary {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.btn-accent-outline {
  background: var(--bg-surface);
  border-color: var(--accent);
  color: var(--accent);
}

.btn-subtle {
  background: var(--bg-subtle);
  color: var(--text-primary);
}

.btn-link {
  border: 0;
  background: transparent;
  color: var(--accent);
  font-size: var(--text-sm);
  cursor: pointer;
}

.banner {
  padding: 10px 12px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.banner-err {
  background: var(--err-soft);
  color: var(--err);
  border: 1px solid var(--err-border);
}

.banner-ok {
  background: var(--ok-soft);
  color: var(--ok);
  border: 1px solid var(--ok-border);
}

.pending-card-warn {
  border-color: var(--warn-border);
  background: var(--warn-soft);
}

.pending-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
  font-size: var(--text-sm);
}

.pending-meta {
  display: block;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  margin-top: 2px;
}

.unit-warning-box {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-md);
  padding: 12px;
  margin-bottom: 12px;
}

.unit-warning-title {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--warn-strong);
  margin-bottom: 4px;
}

.unit-warning-msg {
  margin: 0 0 10px;
  font-size: var(--text-sm);
  color: var(--warn-strong);
  line-height: 1.5;
}

.unit-options-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
}

.unit-opt-btn {
  text-align: left;
  border: 1px solid var(--warn-border);
  background: var(--bg-surface);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.unit-opt-btn:hover {
  background: var(--bg-app);
}

.unit-opt-btn.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent);
}

.opt-label {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.opt-rec {
  font-style: normal;
  font-size: var(--text-xs);
  margin-left: 4px;
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  background: var(--warn);
  color: var(--text-on-accent);
}

.opt-preview {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.unit-ok-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: var(--ok-soft);
  color: var(--ok);
  border: 1px solid var(--ok-border);
  font-size: var(--text-sm);
  margin-bottom: 12px;
}

.conflict-box {
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  margin-bottom: 12px;
}

.conflict-title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--info-strong);
  margin-bottom: 6px;
}

.conflict-radios {
  display: flex;
  gap: 14px;
}

.radio-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--text-sm);
  cursor: pointer;
}

.pending-actions {
  display: flex;
  gap: var(--space-btn-gap);
}

.preview-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.loading-inline {
  padding: 28px;
  text-align: center;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  border: 1px dashed var(--border);
  border-radius: var(--radius-md);
}

.compare-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.compare-head h5 {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
}

.pill {
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
}

.pill-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.pill-warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.pill-neutral {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.compare-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-base);
}

.compare-table th,
.compare-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  text-align: left;
}

.compare-table th {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-weight: 600;
  background: var(--bg-subtle);
}

.num-cell {
  font-variant-numeric: tabular-nums;
  font-weight: 500;
}

.row-warn {
  background: var(--warn-soft);
}

.row-warn td {
  color: var(--warn-strong);
  font-weight: 600;
}

.cell-badge-warn {
  display: inline-block;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--warn);
  color: var(--text-on-accent);
  font-size: var(--text-xs);
}

.cell-badge-ok {
  color: var(--ok);
  font-weight: 600;
  font-size: var(--text-xs);
}

.cell-badge-muted {
  color: var(--text-secondary);
  font-size: var(--text-xs);
}

.axis-hint {
  margin: 10px 0 0;
  font-size: var(--text-sm);
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  padding: 7px 10px;
}

.meta-title,
.versions-head {
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 8px;
}

.meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.meta-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--text-sm);
}

.meta-k {
  color: var(--text-secondary);
}

.meta-v {
  color: var(--text-primary);
  font-weight: 500;
  word-break: break-all;
}

.versions-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.version-row {
  display: flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 6px 8px;
}

.version-row.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.version-select {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  cursor: pointer;
  text-align: left;
  color: var(--text-primary);
}

.ver-tag {
  font-weight: 700;
  color: var(--accent);
  flex-shrink: 0;
}

.ver-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}

.ver-dims {
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.ver-active-dot {
  font-size: var(--text-xs);
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  background: var(--accent);
  color: var(--text-on-accent);
  flex-shrink: 0;
}

.ver-del-btn {
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--err);
  border-radius: var(--radius-xs);
  font-size: var(--text-xs);
  padding: 3px 8px;
  cursor: pointer;
}

.empty-scan-box {
  border: 1px dashed var(--border);
  border-radius: var(--radius-md);
  padding: 24px 16px;
  text-align: center;
  background: var(--bg-subtle);
}

.empty-title {
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 6px;
}

.empty-desc {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.55;
}
</style>
