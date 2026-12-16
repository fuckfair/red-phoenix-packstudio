<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import CrateLoading3DView, { type UnitPaletteColor } from "./CrateLoading3DView.vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import { isTaskRunning, runAsyncTask } from "../lib/asyncTask";
import {
  createOuterCrate,
  deleteLoadingPlan,
  deleteOuterCrate,
  exportLoadingWorkOrderPdf,
  exportSavedLoadingPlanPdf,
  getLoadingPlanDetail,
  listLoadingPlans,
  listOuterCrates,
  listTasks,
  pickLoadingPdfPath,
  saveLoadingPlan,
  solveCrateLoading,
  updateOuterCrate,
  type CrateLayerSummary,
  type CrateLoadingResult,
  type CrateSelectionInput,
  type LoadingFragilityLevel,
  type LoadingOrientationRule,
  type LoadingPlanDetail,
  type LoadingPlanSummary,
  type LoadingUnitInput,
  type LoadingWorkOrderPdfResult,
  type OuterCrateInput,
  type OuterCrateProfile,
  type OuterCrateStatus,
  type OuterCrateType,
  type PackagingTask,
  type PlacedCrateUnit,
  type SolvedCratePlan,
  type TaskStatus,
} from "../lib/tauri";

const props = defineProps<{
  initialPlanId?: number | null;
}>();

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "open-task", taskId: number): void;
}>();

const CRATE_TYPE_LABELS: Record<OuterCrateType, string> = {
  wooden_crate: "木箱",
  flight_case: "航空箱",
};

const CRATE_STATUS_LABELS: Record<OuterCrateStatus, string> = {
  active: "在用",
  draft: "草稿",
  retired: "停用",
};

const ORIENTATION_LABELS: Record<LoadingOrientationRule, string> = {
  any: "任意",
  this_way_up: "此面朝上",
  no_invert: "严禁倒置",
};

const FRAGILITY_LABELS: Record<LoadingFragilityLevel, string> = {
  low: "常规",
  normal: "易碎",
  high: "极易碎",
};

const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  draft: "草稿",
  designing: "设计中",
  trial_pending: "待试装",
  finalized: "已定稿",
  packed: "已装箱",
};

const BOX_COLORS = [
  { fill: "rgba(37, 99, 235, 0.22)", stroke: "#1d4ed8", text: "#1e3a8a" },
  { fill: "rgba(5, 150, 105, 0.22)", stroke: "#047857", text: "#064e3b" },
  { fill: "rgba(217, 119, 6, 0.24)", stroke: "#b45309", text: "#78350f" },
  { fill: "rgba(147, 51, 234, 0.22)", stroke: "#7e22ce", text: "#581c87" },
  { fill: "rgba(220, 38, 38, 0.20)", stroke: "#b91c1c", text: "#7f1d1d" },
  { fill: "rgba(8, 145, 178, 0.22)", stroke: "#0e7490", text: "#164e63" },
  { fill: "rgba(202, 138, 4, 0.22)", stroke: "#a16207", text: "#713f12" },
  { fill: "rgba(190, 24, 93, 0.20)", stroke: "#9d174d", text: "#831843" },
];

type SubView = "designer" | "crates";
const activeSubView = ref<SubView>("designer");

const loading = ref<boolean>(false);
const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);

// Master data
const outerCrates = ref<OuterCrateProfile[]>([]);
const tasks = ref<PackagingTask[]>([]);
const savedPlans = ref<LoadingPlanSummary[]>([]);

// === Designer State ===
const planName = ref<string>("");
const shipmentNo = ref<string>("");
const createdBy = ref<string>("");
const planNotes = ref<string>("");
const gapMm = ref<number>(20);

// Selected crates: map crateId -> quantity (0 or absent = unselected)
const selectedCrateQty = ref<Record<number, number>>({});

// Task picker filters
const taskSearch = ref<string>("");
const onlyFinalizedTasks = ref<boolean>(true);

// Loading units queue (both task-sourced and manual)
const unitQueue = ref<LoadingUnitInput[]>([]);
let manualSeq = 1;

// Manual item quick-add form
const manualCode = ref<string>("MANUAL-01");
const manualName = ref<string>("");
const manualLengthMm = ref<number | string>(320);
const manualWidthMm = ref<number | string>(260);
const manualHeightMm = ref<number | string>(220);
const manualWeightKg = ref<number | string>(8.5);
const manualOrientation = ref<LoadingOrientationRule>("this_way_up");
const manualStackable = ref<boolean>(true);
const manualFragility = ref<LoadingFragilityLevel>("normal");

// Live vs Recall state
const liveResult = ref<CrateLoadingResult | null>(null);
const recalledDetail = ref<LoadingPlanDetail | null>(null);
const recalledResult = ref<CrateLoadingResult | null>(null);
const confirmDeletePlanId = ref<number | null>(null);
const lastPdfExport = ref<LoadingWorkOrderPdfResult | null>(null);

// Active viewer indices
const activeCrateIdx = ref<number>(0);
const activeLayerIdx = ref<number>(0);
const inspectedUnit = ref<PlacedCrateUnit | null>(null);
const stageViewMode = ref<"2d" | "3d">("2d");
const webglFallbackNotice = ref<string | null>(null);

// === Outer Crate Archive CRUD State ===
const editingCrateId = ref<number | null>(null);
const isCreatingCrate = ref<boolean>(false);
const confirmDeleteCrateId = ref<number | null>(null);
const savingCrate = ref<boolean>(false);

const crateFormName = ref<string>("");
const crateFormType = ref<OuterCrateType>("wooden_crate");
const crateFormLengthMm = ref<number | string>(1200);
const crateFormWidthMm = ref<number | string>(800);
const crateFormHeightMm = ref<number | string>(800);
const crateFormMaxPayloadKg = ref<number | string>(300);
const crateFormTareWeightKg = ref<number | string>(40);
const crateFormStatus = ref<OuterCrateStatus>("active");
const crateFormNotes = ref<string>("");

const isRecallMode = computed<boolean>(() => recalledDetail.value !== null);

const displayedResult = computed<CrateLoadingResult | null>(() => {
  return isRecallMode.value ? recalledResult.value : liveResult.value;
});

const activeCratePlan = computed<SolvedCratePlan | null>(() => {
  const res = displayedResult.value;
  if (!res || res.crates.length === 0) return null;
  const idx = Math.min(Math.max(0, activeCrateIdx.value), res.crates.length - 1);
  return res.crates[idx] ?? null;
});

const activeLayer = computed<CrateLayerSummary | null>(() => {
  const crate = activeCratePlan.value;
  if (!crate || crate.layers.length === 0) return null;
  const idx = Math.min(Math.max(0, activeLayerIdx.value), crate.layers.length - 1);
  return crate.layers[idx] ?? null;
});

const activeLayerPlacements = computed<PlacedCrateUnit[]>(() => {
  const crate = activeCratePlan.value;
  const layer = activeLayer.value;
  if (!crate || !layer) return [];
  const uidSet = new Set(layer.item_uids);
  return crate.placements.filter(
    (p) => uidSet.has(p.item_uid) || p.layer_index === layer.layer_index
  );
});

const unitColorMap = computed<Map<string, (typeof BOX_COLORS)[number]>>(() => {
  const map = new Map<string, (typeof BOX_COLORS)[number]>();
  const res = displayedResult.value;
  if (!res) return map;
  let idx = 0;
  for (const c of res.crates) {
    for (const p of c.placements) {
      if (!map.has(p.item_uid)) {
        map.set(p.item_uid, BOX_COLORS[idx % BOX_COLORS.length]);
        idx += 1;
      }
    }
  }
  return map;
});

function colorForUnit(uid: string): (typeof BOX_COLORS)[number] {
  return unitColorMap.value.get(uid) ?? BOX_COLORS[0];
}

const unitColorRecord = computed<Record<string, UnitPaletteColor>>(() => {
  const out: Record<string, UnitPaletteColor> = {};
  for (const [uid, palette] of unitColorMap.value.entries()) {
    out[uid] = palette;
  }
  return out;
});

function switchStageViewMode(mode: "2d" | "3d"): void {
  if (mode === "3d") {
    webglFallbackNotice.value = null;
  }
  stageViewMode.value = mode;
}

function handleSelectUnitFrom3D(unit: PlacedCrateUnit | null): void {
  inspectedUnit.value = unit;
  if (unit && activeCratePlan.value) {
    const idx = activeCratePlan.value.layers.findIndex(
      (l) => l.layer_index === unit.layer_index
    );
    if (idx >= 0) {
      activeLayerIdx.value = idx;
    }
  }
}

function handleWebglUnavailable(reason: string): void {
  webglFallbackNotice.value = `当前环境不支持 WebGL（${reason}），已自动回退至分层俯视图（2D）。`;
  stageViewMode.value = "2d";
}

const availableCratesForSelection = computed<OuterCrateProfile[]>(() => {
  return outerCrates.value.filter((c) => c.status !== "retired");
});

const selectedCratesPayload = computed<CrateSelectionInput[]>(() => {
  const out: CrateSelectionInput[] = [];
  for (const c of outerCrates.value) {
    const qty = Number(selectedCrateQty.value[c.id] ?? 0);
    if (qty > 0) {
      out.push({
        crate_id: c.id,
        name: c.name,
        crate_type: c.crate_type,
        inner_length_mm: c.inner_length_mm,
        inner_width_mm: c.inner_width_mm,
        inner_height_mm: c.inner_height_mm,
        max_payload_kg: c.max_payload_kg,
        tare_weight_kg: c.tare_weight_kg,
        quantity: qty,
      });
    }
  }
  return out;
});

const totalSelectedCrateSlots = computed<number>(() => {
  return selectedCratesPayload.value.reduce((acc, c) => acc + c.quantity, 0);
});

const selectedTaskIdSet = computed<Set<number>>(() => {
  const s = new Set<number>();
  for (const u of unitQueue.value) {
    if (u.source_type === "task" && u.task_id !== null) {
      s.add(u.task_id);
    }
  }
  return s;
});

const filteredTasks = computed<PackagingTask[]>(() => {
  const kw = taskSearch.value.trim().toLowerCase();
  return tasks.value.filter((t) => {
    if (onlyFinalizedTasks.value && t.status !== "finalized" && t.status !== "packed") {
      return false;
    }
    if (!kw) return true;
    return [t.task_code, t.artifact_name, TASK_STATUS_LABELS[t.status]]
      .join(" ")
      .toLowerCase()
      .includes(kw);
  });
});

const totalQueueWeightKg = computed<number>(() => {
  return unitQueue.value.reduce((acc, u) => acc + Number(u.weight_kg || 0), 0);
});

const canSolve = computed<boolean>(() => {
  return (
    selectedCratesPayload.value.length > 0 &&
    unitQueue.value.length > 0 &&
    Number.isFinite(Number(gapMm.value)) &&
    Number(gapMm.value) >= 0 &&
    !isTaskRunning("crate:solve")
  );
});

function resolveTaskUnitDimsMm(task: PackagingTask): {
  l: number | null;
  w: number | null;
  h: number | null;
  fromBoxCalc: boolean;
} {
  if (
    task.unit_outer_length_mm &&
    task.unit_outer_width_mm &&
    task.unit_outer_height_mm &&
    task.unit_outer_length_mm > 0 &&
    task.unit_outer_width_mm > 0 &&
    task.unit_outer_height_mm > 0
  ) {
    return {
      l: task.unit_outer_length_mm,
      w: task.unit_outer_width_mm,
      h: task.unit_outer_height_mm,
      fromBoxCalc: true,
    };
  }
  if (
    task.length_mm &&
    task.width_mm &&
    task.height_mm &&
    task.length_mm > 0 &&
    task.width_mm > 0 &&
    task.height_mm > 0
  ) {
    return {
      l: task.length_mm,
      w: task.width_mm,
      h: task.height_mm,
      fromBoxCalc: false,
    };
  }
  return { l: null, w: null, h: null, fromBoxCalc: false };
}

function mapTaskOrientation(raw: string | null | undefined): LoadingOrientationRule {
  if (raw === "no_invert") return "no_invert";
  if (raw === "any") return "any";
  return "this_way_up";
}

function toggleTaskUnit(task: PackagingTask): void {
  errorMessage.value = null;
  if (selectedTaskIdSet.value.has(task.id)) {
    unitQueue.value = unitQueue.value.filter(
      (u) => !(u.source_type === "task" && u.task_id === task.id)
    );
    return;
  }
  const dims = resolveTaskUnitDimsMm(task);
  if (dims.l === null || dims.w === null || dims.h === null) {
    errorMessage.value = `任务 ${task.task_code}（${task.artifact_name}）尚未完成箱体尺寸计算且缺少外廓尺寸（mm），请先在任务详情中完成箱体计算。`;
    return;
  }
  const weightG = task.weight_g !== null && task.weight_g >= 0 ? task.weight_g : 1000;
  const weightKg = Math.round((weightG / 1000) * 10000) / 10000;
  const fragility: LoadingFragilityLevel = task.label_fragile ? "normal" : "low";
  unitQueue.value = [
    ...unitQueue.value,
    {
      item_uid: `TASK-${task.id}-${task.task_code}`,
      source_type: "task",
      task_id: task.id,
      task_code: task.task_code,
      label_name: task.artifact_name,
      length_mm: dims.l,
      width_mm: dims.w,
      height_mm: dims.h,
      weight_kg: weightKg,
      weight_source_g: task.weight_g,
      orientation_rule: mapTaskOrientation(task.label_orientation),
      stackable: true,
      fragility_level: fragility,
    },
  ];
}

function addManualUnit(): void {
  errorMessage.value = null;
  const l = Number(manualLengthMm.value);
  const w = Number(manualWidthMm.value);
  const h = Number(manualHeightMm.value);
  const kg = Number(manualWeightKg.value);
  if (!Number.isFinite(l) || l <= 0 || !Number.isFinite(w) || w <= 0 || !Number.isFinite(h) || h <= 0) {
    errorMessage.value = "手工箱件的长、宽、高必须为大于 0 的毫米（mm）数值。";
    return;
  }
  if (!Number.isFinite(kg) || kg < 0) {
    errorMessage.value = "手工箱件重量必须为大于等于 0 的千克（kg）数值。";
    return;
  }
  const code = manualCode.value.trim() || `MANUAL-${String(manualSeq).padStart(2, "0")}`;
  const label = manualName.value.trim() || `手工箱件 ${code}`;
  const uid = `MAN-${Date.now()}-${manualSeq}`;
  manualSeq += 1;

  unitQueue.value = [
    ...unitQueue.value,
    {
      item_uid: uid,
      source_type: "manual",
      task_id: null,
      task_code: code,
      label_name: label,
      length_mm: Math.round(l * 100) / 100,
      width_mm: Math.round(w * 100) / 100,
      height_mm: Math.round(h * 100) / 100,
      weight_kg: Math.round(kg * 1000) / 1000,
      weight_source_g: Math.round(kg * 1000),
      orientation_rule: manualOrientation.value,
      stackable: manualStackable.value,
      fragility_level: manualFragility.value,
    },
  ];
  manualCode.value = `MANUAL-${String(manualSeq).padStart(2, "0")}`;
  manualName.value = "";
}

function removeUnit(uid: string): void {
  unitQueue.value = unitQueue.value.filter((u) => u.item_uid !== uid);
}

function toggleCrateSelected(crateId: number): void {
  const cur = Number(selectedCrateQty.value[crateId] ?? 0);
  selectedCrateQty.value = {
    ...selectedCrateQty.value,
    [crateId]: cur > 0 ? 0 : 1,
  };
}

function setCrateQty(crateId: number, qty: number): void {
  const clamped = Math.max(0, Math.min(20, Math.round(qty)));
  selectedCrateQty.value = {
    ...selectedCrateQty.value,
    [crateId]: clamped,
  };
}

function selectCratePlan(idx: number): void {
  activeCrateIdx.value = idx;
  activeLayerIdx.value = 0;
  inspectedUnit.value = null;
}

function selectLayer(idx: number): void {
  activeLayerIdx.value = idx;
  inspectedUnit.value = null;
}

function exitRecallMode(): void {
  recalledDetail.value = null;
  recalledResult.value = null;
  activeCrateIdx.value = 0;
  activeLayerIdx.value = 0;
  inspectedUnit.value = null;
}

// === Core Actions ===

async function loadAllData(): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  try {
    const [cratesList, tasksList, plansList] = await Promise.all([
      listOuterCrates(),
      listTasks(),
      listLoadingPlans(),
    ]);
    outerCrates.value = cratesList;
    tasks.value = tasksList;
    savedPlans.value = plansList;

    // Default select the first active crate if none selected yet
    const hasSelected = Object.values(selectedCrateQty.value).some((q) => q > 0);
    if (!hasSelected && cratesList.length > 0) {
      const firstActive = cratesList.find((c) => c.status === "active") ?? cratesList[0];
      selectedCrateQty.value = { [firstActive.id]: 1 };
    }

    // Populate archive editor with first crate if not creating
    if (cratesList.length > 0 && !isCreatingCrate.value && editingCrateId.value === null) {
      populateCrateForm(cratesList[0]);
    } else if (cratesList.length === 0) {
      startCreateCrate();
    }
    if (
      props.initialPlanId !== null &&
      props.initialPlanId !== undefined &&
      plansList.some((p) => p.id === props.initialPlanId)
    ) {
      await handleRecallPlan(props.initialPlanId);
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

async function handleSolveLoading(): Promise<void> {
  if (!canSolve.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  exitRecallMode();
  lastPdfExport.value = null;

  const res = await runAsyncTask(
    {
      key: "crate:solve",
      label: "正在执行三维外箱装载启发式求解与重心平衡优化…",
      errorTitle: "三维装载求解失败",
      onError: (msg) => {
        errorMessage.value = msg;
      },
    },
    async () =>
      solveCrateLoading({
        crates: selectedCratesPayload.value,
        items: unitQueue.value,
        gapMm: Number(gapMm.value),
      })
  );
  if (!res) return;
  liveResult.value = res;
  activeCrateIdx.value = 0;
  activeLayerIdx.value = 0;
  inspectedUnit.value = null;

  if (res.summary.all_placed) {
    noticeMessage.value = `求解完成：${res.summary.placed_item_count} 件已全部装入 ${res.summary.used_crate_count} 个外箱，综合容积利用率 ${res.summary.overall_utilization_pct.toFixed(1)}%。`;
  } else {
    noticeMessage.value = `求解完成：已装入 ${res.summary.placed_item_count} 件，仍有 ${res.summary.unplaced_item_count} 件未能装入，请查看红色警示与加箱/换大箱建议。`;
  }
}

async function handleSavePlan(): Promise<void> {
  const res = liveResult.value;
  if (!res) return;
  errorMessage.value = null;
  noticeMessage.value = null;

  const saved = await runAsyncTask(
    {
      key: "crate:save",
      label: "正在保存装载单到本地 SQLite…",
      errorTitle: "保存装载单失败",
      onError: (msg) => {
        errorMessage.value = msg;
      },
    },
    async () =>
      saveLoadingPlan({
        plan_name: planName.value.trim(),
        shipment_no: shipmentNo.value.trim(),
        gap_mm: Number(gapMm.value),
        selected_crates_json: JSON.stringify(selectedCratesPayload.value),
        items_json: JSON.stringify(unitQueue.value),
        result_json: JSON.stringify(res),
        notes: planNotes.value.trim(),
        created_by: createdBy.value.trim(),
      })
  );
  if (!saved) return;
  savedPlans.value = await listLoadingPlans();
  recalledDetail.value = saved;
  recalledResult.value = JSON.parse(saved.result_json) as CrateLoadingResult;
  noticeMessage.value = `已保存装载单 ${saved.plan.plan_code}（可随时回看或重新导出作业单 PDF）。`;
  emit("db-updated");
}

async function handleRecallPlan(planId: number): Promise<void> {
  errorMessage.value = null;
  noticeMessage.value = null;
  lastPdfExport.value = null;
  try {
    const detail = await getLoadingPlanDetail(planId);
    recalledDetail.value = detail;
    recalledResult.value = JSON.parse(detail.result_json) as CrateLoadingResult;
    activeCrateIdx.value = 0;
    activeLayerIdx.value = 0;
    inspectedUnit.value = null;
    activeSubView.value = "designer";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function handleDeletePlan(planId: number): Promise<void> {
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    await deleteLoadingPlan(planId);
    if (recalledDetail.value?.plan.id === planId) {
      exitRecallMode();
    }
    confirmDeletePlanId.value = null;
    savedPlans.value = await listLoadingPlans();
    noticeMessage.value = "已删除该装载单记录。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function handleExportWorkOrderPdf(savedPlanId?: number): Promise<void> {
  errorMessage.value = null;
  noticeMessage.value = null;

  const targetPlanId = savedPlanId ?? (isRecallMode.value ? recalledDetail.value?.plan.id : undefined);
  const codeHint =
    savedPlanId !== undefined
      ? savedPlans.value.find((p) => p.id === savedPlanId)?.plan_code ?? `LP-${savedPlanId}`
      : isRecallMode.value
      ? recalledDetail.value?.plan.plan_code ?? "LP-SAVED"
      : "LP-DRAFT";

  try {
    const outPath = await pickLoadingPdfPath(`PackStudio_装箱作业单_${codeHint}.pdf`);
    if (!outPath) return;

  const pdfRes = await runAsyncTask(
    {
      key: "crate:pdf",
      label: "正在生成中文嵌入字体装箱作业单 PDF…",
      errorTitle: "导出装箱作业单 PDF 失败",
      onError: (msg) => {
        errorMessage.value = msg;
      },
    },
    async () => {
      if (targetPlanId !== undefined) {
        return exportSavedLoadingPlanPdf(targetPlanId, outPath);
      }
      if (!liveResult.value) {
        throw new Error("请先计算装载方案后再导出作业单 PDF。");
      }
      return exportLoadingWorkOrderPdf({
        outputPath: outPath,
        planMeta: {
          plan_code: "LP-DRAFT",
          plan_name: planName.value.trim() || "外箱装载方案",
          shipment_no: shipmentNo.value.trim(),
          created_by: createdBy.value.trim(),
          notes: planNotes.value.trim(),
        },
        loadingResult: liveResult.value,
      });
    }
  );
  if (!pdfRes) return;
  lastPdfExport.value = pdfRes;
  noticeMessage.value = `装箱作业单 PDF 已导出（共 ${pdfRes.page_count} 页，${pdfRes.checklist_item_count} 件勾选清单）：${pdfRes.file_path}`;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

// === Outer Crate Archive CRUD Handlers ===

function populateCrateForm(item: OuterCrateProfile): void {
  isCreatingCrate.value = false;
  editingCrateId.value = item.id;
  confirmDeleteCrateId.value = null;
  crateFormName.value = item.name;
  crateFormType.value = item.crate_type;
  crateFormLengthMm.value = item.inner_length_mm;
  crateFormWidthMm.value = item.inner_width_mm;
  crateFormHeightMm.value = item.inner_height_mm;
  crateFormMaxPayloadKg.value = item.max_payload_kg;
  crateFormTareWeightKg.value = item.tare_weight_kg;
  crateFormStatus.value = item.status;
  crateFormNotes.value = item.notes;
}

function startCreateCrate(): void {
  isCreatingCrate.value = true;
  editingCrateId.value = null;
  confirmDeleteCrateId.value = null;
  crateFormName.value = "";
  crateFormType.value = "wooden_crate";
  crateFormLengthMm.value = 1200;
  crateFormWidthMm.value = 800;
  crateFormHeightMm.value = 800;
  crateFormMaxPayloadKg.value = 300;
  crateFormTareWeightKg.value = 45;
  crateFormStatus.value = "active";
  crateFormNotes.value = "";
}

function applyCratePreset(
  type: OuterCrateType,
  l: number,
  w: number,
  h: number,
  payloadKg: number,
  tareKg: number
): void {
  crateFormType.value = type;
  crateFormLengthMm.value = l;
  crateFormWidthMm.value = w;
  crateFormHeightMm.value = h;
  crateFormMaxPayloadKg.value = payloadKg;
  crateFormTareWeightKg.value = tareKg;
}

async function handleSaveCrate(): Promise<void> {
  if (savingCrate.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;

  const name = crateFormName.value.trim();
  const l = Number(crateFormLengthMm.value);
  const w = Number(crateFormWidthMm.value);
  const h = Number(crateFormHeightMm.value);
  const maxKg = Number(crateFormMaxPayloadKg.value);
  const tareKg = Number(crateFormTareWeightKg.value || 0);

  if (!name) {
    errorMessage.value = "请填写外箱规格名称。";
    return;
  }
  if (!Number.isFinite(l) || l <= 0 || !Number.isFinite(w) || w <= 0 || !Number.isFinite(h) || h <= 0) {
    errorMessage.value = "外箱内尺寸（长/宽/高）必须为大于 0 的毫米（mm）数值。";
    return;
  }
  if (!Number.isFinite(maxKg) || maxKg <= 0) {
    errorMessage.value = "外箱承重上限必须为大于 0 的千克（kg）数值。";
    return;
  }
  if (!Number.isFinite(tareKg) || tareKg < 0) {
    errorMessage.value = "外箱自重不能为负数（kg）。";
    return;
  }

  const payload: OuterCrateInput = {
    name,
    crate_type: crateFormType.value,
    inner_length_mm: l,
    inner_width_mm: w,
    inner_height_mm: h,
    max_payload_kg: maxKg,
    tare_weight_kg: tareKg,
    status: crateFormStatus.value,
    notes: crateFormNotes.value.trim(),
  };

  savingCrate.value = true;
  try {
    let saved: OuterCrateProfile;
    if (isCreatingCrate.value || editingCrateId.value === null) {
      saved = await createOuterCrate(payload);
      noticeMessage.value = `已新增外箱规格「${saved.name}」。`;
    } else {
      saved = await updateOuterCrate(editingCrateId.value, payload);
      noticeMessage.value = `已保存外箱规格「${saved.name}」。`;
    }
    outerCrates.value = await listOuterCrates();
    populateCrateForm(saved);
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    savingCrate.value = false;
  }
}

async function handleDeleteCrate(id: number): Promise<void> {
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    await deleteOuterCrate(id);
    const nextQty = { ...selectedCrateQty.value };
    delete nextQty[id];
    selectedCrateQty.value = nextQty;
    outerCrates.value = await listOuterCrates();
    confirmDeleteCrateId.value = null;
    if (outerCrates.value.length > 0) {
      populateCrateForm(outerCrates.value[0]);
    } else {
      startCreateCrate();
    }
    noticeMessage.value = "已删除该外箱规格档案。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

// SVG layout helpers (origin top-left in crate floor plane)
function svgBoxFontSize(unit: PlacedCrateUnit, crate: SolvedCratePlan): number {
  const minDim = Math.min(unit.placed_length_mm, unit.placed_width_mm);
  const maxCrate = Math.max(crate.inner_length_mm, crate.inner_width_mm);
  return Math.max(maxCrate * 0.015, Math.min(minDim * 0.14, maxCrate * 0.028));
}

function unitBadgesText(u: PlacedCrateUnit): string {
  const tags: string[] = [];
  if (u.orientation_rule === "this_way_up") tags.push("↑向上");
  else if (u.orientation_rule === "no_invert") tags.push("禁倒");
  if (!u.stackable) tags.push("禁压");
  if (u.fragility_level === "high") tags.push("极易碎");
  else if (u.fragility_level === "normal") tags.push("易碎");
  return tags.join("·");
}

watch(
  () => props.initialPlanId,
  (nextId) => {
    if (nextId !== null && nextId !== undefined && savedPlans.value.some((p) => p.id === nextId)) {
      void handleRecallPlan(nextId);
    }
  }
);

onMounted(() => {
  void loadAllData();
});
</script>

<template>
  <div class="cl-root">
    <!-- Top sub-navigation bar -->
    <div class="cl-subbar">
      <div class="cl-subtabs" role="tablist">
        <button
          type="button"
          :class="['subtab-btn', { active: activeSubView === 'designer' }]"
          @click="activeSubView = 'designer'"
        >
          三维装载设计
        </button>
        <button
          type="button"
          :class="['subtab-btn', { active: activeSubView === 'crates' }]"
          @click="activeSubView = 'crates'"
        >
          外箱规格档案（{{ outerCrates.length }}）
        </button>
      </div>

      <div class="cl-subbar-meta">
        <span>尺寸单位：<strong>mm</strong> · 重量单位：<strong>kg</strong>（1 kg = 1000 g）</span>
        <span class="sep">|</span>
        <span class="hint">不接服务端 · 运输单号手填预留</span>
      </div>
    </div>

    <div v-if="errorMessage" class="banner banner-err" role="alert">
      <span>{{ errorMessage }}</span>
      <button type="button" class="banner-close" @click="errorMessage = null">×</button>
    </div>
    <div v-if="noticeMessage" class="banner banner-ok">
      <span>{{ noticeMessage }}</span>
      <button type="button" class="banner-close" @click="noticeMessage = null">×</button>
    </div>

    <!-- ======================= SUB-VIEW 1: 3D LOADING DESIGNER ======================= -->
    <div v-if="activeSubView === 'designer'" class="cl-body">
      <!-- LEFT PANE: Configuration, Outer Crate Selection & Packaging Units -->
      <aside class="cl-left">
        <!-- 1. Basic Loading Settings -->
        <section class="panel-card">
          <div class="card-head">
            <h3>1. 装载单参数</h3>
          </div>
          <div class="form-grid-2">
            <label class="field">
              <span>装载单名称</span>
              <input v-model="planName" type="text" placeholder="如：2026外展专车装载单" />
            </label>
            <label class="field">
              <span>运输单号（手填预留）</span>
              <input v-model="shipmentNo" type="text" placeholder="选填，暂不接服务端" />
            </label>
          </div>
          <div class="form-grid-2">
            <label class="field">
              <span>件间缓冲间隙 (mm)</span>
              <input v-model.number="gapMm" type="number" min="0" max="150" step="5" />
            </label>
            <div class="field field-note">
              <span>间隙说明</span>
              <small>默认 20 mm（同层隔条与层间垫板均按此值校验）</small>
            </div>
          </div>
        </section>

        <!-- 2. Outer Crate Selection -->
        <section class="panel-card">
          <div class="card-head">
            <h3>2. 选择外箱（已选 {{ totalSelectedCrateSlots }} 箱）</h3>
            <button type="button" class="link-btn" @click="activeSubView = 'crates'">
              管理外箱档案 →
            </button>
          </div>
          <div v-if="availableCratesForSelection.length === 0" class="empty-inline">
            暂无可用外箱规格，请先在「外箱规格档案」中新建。
          </div>
          <div v-else class="crate-pick-list">
            <div
              v-for="c in availableCratesForSelection"
              :key="c.id"
              :class="['crate-pick-item', { selected: (selectedCrateQty[c.id] ?? 0) > 0 }]"
            >
              <label class="crate-pick-main">
                <input
                  type="checkbox"
                  :checked="(selectedCrateQty[c.id] ?? 0) > 0"
                  @change="toggleCrateSelected(c.id)"
                />
                <div class="crate-pick-info">
                  <div class="crate-pick-title">
                    <strong>{{ c.name }}</strong>
                    <span :class="['pill', c.crate_type === 'flight_case' ? 'pill-blue' : 'pill-amber']">
                      {{ CRATE_TYPE_LABELS[c.crate_type] }}
                    </span>
                  </div>
                  <div class="crate-pick-dims">
                    内尺寸 {{ c.inner_length_mm }}×{{ c.inner_width_mm }}×{{ c.inner_height_mm }} mm ·
                    承重 ≤ {{ c.max_payload_kg }} kg
                  </div>
                </div>
              </label>
              <div v-if="(selectedCrateQty[c.id] ?? 0) > 0" class="qty-ctrl">
                <span>数量</span>
                <input
                  type="number"
                  min="1"
                  max="20"
                  :value="selectedCrateQty[c.id]"
                  @input="setCrateQty(c.id, Number(($event.target as HTMLInputElement).value))"
                />
              </div>
            </div>
          </div>
        </section>

        <!-- 3. Select Finalized Tasks as Packaging Units -->
        <section class="panel-card">
          <div class="card-head">
            <h3>3. 勾选任务作为包装单元</h3>
            <label class="inline-check">
              <input v-model="onlyFinalizedTasks" type="checkbox" />
              <span>仅已定稿</span>
            </label>
          </div>
          <input
            v-model="taskSearch"
            type="text"
            class="search-input"
            placeholder="搜索任务编号 / 文物名称…"
          />
          <div v-if="filteredTasks.length === 0" class="empty-inline">
            暂无符合条件的任务（也可在下方手工添加无任务箱件）。
          </div>
          <div v-else class="task-pick-list">
            <label
              v-for="t in filteredTasks"
              :key="t.id"
              :class="['task-pick-row', { checked: selectedTaskIdSet.has(t.id) }]"
            >
              <input
                type="checkbox"
                :checked="selectedTaskIdSet.has(t.id)"
                @change="toggleTaskUnit(t)"
              />
              <div class="task-pick-info">
                <div class="task-pick-top">
                  <strong>{{ t.task_code }}</strong>
                  <span>{{ t.artifact_name }}</span>
                  <span :class="['pill', `status-${t.status}`]">{{ TASK_STATUS_LABELS[t.status] }}</span>
                </div>
                <div class="task-pick-sub">
                  <template v-if="t.unit_outer_length_mm && t.unit_outer_width_mm && t.unit_outer_height_mm">
                    箱体计算外尺寸 {{ t.unit_outer_length_mm }}×{{ t.unit_outer_width_mm }}×{{ t.unit_outer_height_mm }} mm
                  </template>
                  <template v-else-if="t.length_mm && t.width_mm && t.height_mm">
                    <span class="warn-txt">未算箱体（暂取文物尺寸 {{ t.length_mm }}×{{ t.width_mm }}×{{ t.height_mm }} mm）</span>
                  </template>
                  <template v-else>
                    <span class="err-txt">缺少尺寸（mm）</span>
                  </template>
                  ·
                  <template v-if="t.weight_g !== null">
                    {{ (t.weight_g / 1000).toFixed(2) }} kg ({{ t.weight_g }} g)
                  </template>
                  <template v-else>未填重（默认 1.00 kg）</template>
                </div>
              </div>
            </label>
          </div>
        </section>

        <!-- 4. Manual Box Entry -->
        <section class="panel-card">
          <div class="card-head">
            <h3>4. 手工添加无任务箱件</h3>
          </div>
          <div class="form-grid-2">
            <label class="field">
              <span>箱件编号</span>
              <input v-model="manualCode" type="text" placeholder="MANUAL-01" />
            </label>
            <label class="field">
              <span>箱件名称</span>
              <input v-model="manualName" type="text" placeholder="如：展具配件箱" />
            </label>
          </div>
          <div class="form-grid-4">
            <label class="field">
              <span>长 (mm)</span>
              <input v-model="manualLengthMm" type="number" min="1" step="10" />
            </label>
            <label class="field">
              <span>宽 (mm)</span>
              <input v-model="manualWidthMm" type="number" min="1" step="10" />
            </label>
            <label class="field">
              <span>高 (mm)</span>
              <input v-model="manualHeightMm" type="number" min="1" step="10" />
            </label>
            <label class="field">
              <span>重量 (kg)</span>
              <input v-model="manualWeightKg" type="number" min="0" step="0.5" />
            </label>
          </div>
          <div class="form-grid-3">
            <label class="field">
              <span>朝向限制</span>
              <select v-model="manualOrientation">
                <option value="this_way_up">此面朝上</option>
                <option value="no_invert">严禁倒置</option>
                <option value="any">任意</option>
              </select>
            </label>
            <label class="field">
              <span>易碎等级</span>
              <select v-model="manualFragility">
                <option value="low">常规</option>
                <option value="normal">易碎</option>
                <option value="high">极易碎</option>
              </select>
            </label>
            <label class="field field-checkbox">
              <span>堆叠</span>
              <label class="inline-check">
                <input v-model="manualStackable" type="checkbox" />
                <span>可堆叠</span>
              </label>
            </label>
          </div>
          <div class="manual-footer">
            <small class="unit-conv">
              折合 {{ Math.round(Number(manualWeightKg || 0) * 1000) }} g（1 kg = 1000 g）
            </small>
            <button type="button" class="btn-secondary" @click="addManualUnit">
              + 加入待装清单
            </button>
          </div>
        </section>

        <!-- 5. Active Queue of Units with Inline Constraint Controls -->
        <section class="panel-card">
          <div class="card-head">
            <h3>5. 待装清单（{{ unitQueue.length }} 件 · {{ totalQueueWeightKg.toFixed(2) }} kg）</h3>
            <button
              v-if="unitQueue.length > 0"
              type="button"
              class="link-btn danger-link"
              @click="unitQueue = []"
            >
              清空
            </button>
          </div>
          <div v-if="unitQueue.length === 0" class="empty-inline">
            请从上方勾选已定稿任务，或手工添加待装箱件。
          </div>
          <div v-else class="queue-list">
            <div v-for="u in unitQueue" :key="u.item_uid" class="queue-card">
              <div class="queue-card-top">
                <div>
                  <span :class="['pill', u.source_type === 'task' ? 'pill-blue' : 'pill-neutral']">
                    {{ u.source_type === "task" ? "任务" : "手工" }}
                  </span>
                  <strong class="q-code">{{ u.task_code }}</strong>
                  <span class="q-name">{{ u.label_name }}</span>
                </div>
                <button type="button" class="icon-del" title="移除" @click="removeUnit(u.item_uid)">
                  ×
                </button>
              </div>
              <div class="queue-dims">
                {{ u.length_mm }}×{{ u.width_mm }}×{{ u.height_mm }} mm ·
                <strong>{{ u.weight_kg.toFixed(2) }} kg</strong>
                <span v-if="u.weight_source_g !== null" class="g-note">
                  （{{ u.weight_source_g }} g ÷ 1000）
                </span>
              </div>
              <div class="queue-controls">
                <select v-model="u.orientation_rule" title="朝向限制">
                  <option value="this_way_up">此面朝上</option>
                  <option value="no_invert">严禁倒置</option>
                  <option value="any">任意朝向</option>
                </select>
                <select v-model="u.fragility_level" title="易碎等级">
                  <option value="low">常规</option>
                  <option value="normal">易碎</option>
                  <option value="high">极易碎</option>
                </select>
                <label class="inline-check">
                  <input v-model="u.stackable" type="checkbox" />
                  <span>{{ u.stackable ? "可堆叠" : "禁压" }}</span>
                </label>
              </div>
            </div>
          </div>

          <div class="solve-bar">
            <ActionButton
              type="button"
              class="btn-primary btn-block"
              :disabled="!canSolve"
              :loading="isTaskRunning('crate:solve')"
              loading-text="三维装箱计算中…"
              @click="handleSolveLoading"
            >
              计算三维装载方案
            </ActionButton>
          </div>
        </section>
      </aside>

      <!-- CENTER PANE: Visual Layered Floor Plans, Placement Table & Filler List -->
      <section class="cl-center">
        <div v-if="isRecallMode && recalledDetail" class="recall-banner">
          <div>
            <strong>回看已保存装载单：{{ recalledDetail.plan.plan_code }}</strong>
            <span>{{ recalledDetail.plan.plan_name }}</span>
            <span v-if="recalledDetail.plan.shipment_no">· 运输单号：{{ recalledDetail.plan.shipment_no }}</span>
            <span>· 保存于 {{ recalledDetail.plan.created_at }}</span>
          </div>
          <div class="recall-actions">
            <ActionButton
              type="button"
              class="btn-primary btn-sm"
              :loading="isTaskRunning('crate:pdf')"
              loading-text="导出中…"
              @click="handleExportWorkOrderPdf(recalledDetail.plan.id)"
            >
              重新导出作业单 PDF
            </ActionButton>
            <button type="button" class="btn-secondary btn-sm" @click="exitRecallMode">
              返回编辑模式
            </button>
          </div>
        </div>

        <div v-if="!displayedResult" class="empty-canvas">
          <div class="empty-canvas-box">
            <h2>外箱三维装载设计</h2>
            <p>
              在左侧选择 1 个或多个外箱，勾选已定稿任务（自动读取箱体计算外尺寸 mm 与重量 kg）或手工录入箱件，
              点击<strong>「计算三维装载方案」</strong>即可生成满足朝向、禁压、重下轻上、件间缓冲间隙与承重上限的分层装载方案。
            </p>
            <p class="empty-note">
              优化顺序：装得下 &gt; 外箱数量最少 &gt; 容积利用率最高 &gt; 重心居中；装不下将明确报出具体箱件与建议，绝不静默丢件。
            </p>
          </div>
        </div>

        <template v-else>
          <!-- Field Safety Disclaimer -->
          <div class="safety-strip">
            <strong>⚠ 现场复核提示：</strong>
            <span>{{ displayedResult.safety_disclaimer }}</span>
          </div>

          <!-- Unplaced Items Alert (Never Silent!) -->
          <div v-if="displayedResult.unplaced_items.length > 0" class="unplaced-alert">
            <div class="unplaced-head">
              <strong>
                ⚠ 有 {{ displayedResult.unplaced_items.length }} 件箱件未能装入（绝不静默丢件）
              </strong>
            </div>
            <ul class="unplaced-list">
              <li v-for="u in displayedResult.unplaced_items" :key="u.item_uid">
                <strong>{{ u.task_code }}（{{ u.label_name }}）</strong>
                — {{ u.length_mm }}×{{ u.width_mm }}×{{ u.height_mm }} mm，{{ u.weight_kg.toFixed(2) }} kg：
                <span>{{ u.reason }}</span>
                <em class="suggestion-txt">{{ u.suggestion }}</em>
              </li>
            </ul>
            <div v-if="displayedResult.recommendations.length > 0" class="rec-box">
              <div v-for="(rec, rIdx) in displayedResult.recommendations" :key="rIdx">
                建议 {{ rIdx + 1 }}：{{ rec }}
              </div>
            </div>
          </div>

          <!-- KPI Summary Strip -->
          <div class="kpi-row">
            <div :class="['kpi-card', displayedResult.summary.all_placed ? 'kpi-ok' : 'kpi-err']">
              <span class="kpi-lbl">装载件数</span>
              <strong class="kpi-val">
                {{ displayedResult.summary.placed_item_count }} / {{ displayedResult.summary.total_item_count }} 件
              </strong>
              <small>{{ displayedResult.summary.all_placed ? "全部装入" : `未装入 ${displayedResult.summary.unplaced_item_count} 件` }}</small>
            </div>
            <div class="kpi-card">
              <span class="kpi-lbl">启用外箱</span>
              <strong class="kpi-val">{{ displayedResult.summary.used_crate_count }} 箱</strong>
              <small>件间间隙 {{ displayedResult.gap_mm }} mm</small>
            </div>
            <div class="kpi-card">
              <span class="kpi-lbl">内件总重</span>
              <strong class="kpi-val">{{ displayedResult.summary.total_placed_weight_kg.toFixed(2) }} kg</strong>
              <small>1 kg = 1000 g</small>
            </div>
            <div class="kpi-card">
              <span class="kpi-lbl">综合容积利用率</span>
              <strong class="kpi-val">{{ displayedResult.summary.overall_utilization_pct.toFixed(1) }}%</strong>
              <small>最大重心偏移 {{ displayedResult.summary.max_cog_xy_offset_pct.toFixed(1) }}%</small>
            </div>
            <div :class="['kpi-card', displayedResult.verification.passed ? 'kpi-ok' : 'kpi-err']">
              <span class="kpi-lbl">硬约束校核</span>
              <strong class="kpi-val">{{ displayedResult.verification.passed ? "全部通过" : "存在告警" }}</strong>
              <small>
                重叠 {{ displayedResult.verification.total_overlap_pairs }} ·
                朝向违规 {{ displayedResult.verification.total_orientation_violations }} ·
                堆叠违规 {{ displayedResult.verification.total_stacking_violations }}
              </small>
            </div>
          </div>

          <!-- Crate Selector Tabs & Active Crate Metrics -->
          <div v-if="displayedResult.crates.length > 0 && activeCratePlan" class="result-section">
            <div class="crate-tabs">
              <button
                v-for="(c, idx) in displayedResult.crates"
                :key="c.crate_code"
                type="button"
                :class="['crate-tab', { active: idx === activeCrateIdx }]"
                @click="selectCratePlan(idx)"
              >
                <strong>{{ c.crate_code }} · {{ c.name }}</strong>
                <span>{{ c.item_count }} 件 · {{ c.total_weight_kg.toFixed(1) }}/{{ c.max_payload_kg }} kg · {{ c.volume_utilization_pct.toFixed(1) }}%</span>
              </button>
            </div>

            <!-- Active Crate Detail Bar (Weight + CoG) -->
            <div class="crate-meta-strip">
              <div>
                <span class="meta-k">外箱规格：</span>
                <strong>{{ activeCratePlan.name }}</strong>
                （{{ activeCratePlan.crate_type_label }} · 内尺寸
                {{ activeCratePlan.inner_length_mm }}×{{ activeCratePlan.inner_width_mm }}×{{ activeCratePlan.inner_height_mm }} mm）
              </div>
              <div>
                <span class="meta-k">载重：</span>
                <strong>{{ activeCratePlan.total_weight_kg.toFixed(2) }} kg</strong> / {{ activeCratePlan.max_payload_kg }} kg
                （{{ activeCratePlan.payload_utilization_pct.toFixed(1) }}%），含箱自重毛重
                {{ activeCratePlan.gross_weight_kg.toFixed(2) }} kg
              </div>
              <div>
                <span class="meta-k">重心位置：</span>
                <strong>
                  X={{ activeCratePlan.center_of_gravity.cog_x_mm }} mm
                  ({{ activeCratePlan.center_of_gravity.offset_x_pct >= 0 ? "+" : "" }}{{ activeCratePlan.center_of_gravity.offset_x_pct.toFixed(1) }}%)，
                  Y={{ activeCratePlan.center_of_gravity.cog_y_mm }} mm
                  ({{ activeCratePlan.center_of_gravity.offset_y_pct >= 0 ? "+" : "" }}{{ activeCratePlan.center_of_gravity.offset_y_pct.toFixed(1) }}%)，
                  Z={{ activeCratePlan.center_of_gravity.cog_z_mm }} mm
                  (高占比 {{ activeCratePlan.center_of_gravity.z_height_ratio_pct.toFixed(1) }}%)
                </strong>
                <span
                  :class="[
                    'pill',
                    activeCratePlan.center_of_gravity.balance_rating === 'balanced'
                      ? 'pill-ok'
                      : activeCratePlan.center_of_gravity.balance_rating === 'acceptable'
                      ? 'pill-amber'
                      : 'pill-err',
                  ]"
                >
                  {{ activeCratePlan.center_of_gravity.balance_label }}
                </span>
              </div>
            </div>

            <!-- Layer Selector Tabs & 2D/3D View Mode Switcher -->
            <div class="stage-control-bar">
              <div class="layer-tabs">
                <button
                  v-for="(lyr, lIdx) in activeCratePlan.layers"
                  :key="lyr.layer_code"
                  type="button"
                  :class="['layer-tab', { active: lIdx === activeLayerIdx }]"
                  @click="selectLayer(lIdx)"
                >
                  第 {{ lyr.layer_index }} 层（Z: {{ lyr.z_start_mm }}–{{ lyr.z_end_mm }} mm ·
                  {{ lyr.item_count }} 件 · {{ lyr.layer_weight_kg.toFixed(1) }} kg）
                </button>
              </div>
              <div class="view-mode-switch" role="tablist" aria-label="装载视图切换">
                <button
                  type="button"
                  role="tab"
                  :aria-selected="stageViewMode === '2d'"
                  :class="['view-mode-btn', { active: stageViewMode === '2d' }]"
                  data-testid="crate-view-2d-btn"
                  @click="switchStageViewMode('2d')"
                >
                  分层俯视图 (2D)
                </button>
                <button
                  type="button"
                  role="tab"
                  :aria-selected="stageViewMode === '3d'"
                  :class="['view-mode-btn', { active: stageViewMode === '3d' }]"
                  data-testid="crate-view-3d-btn"
                  @click="switchStageViewMode('3d')"
                >
                  三维立体视图 (3D)
                </button>
              </div>
            </div>

            <div
              v-if="webglFallbackNotice"
              class="webgl-fallback-banner"
              data-testid="webgl-fallback-notice"
            >
              <span>⚠ {{ webglFallbackNotice }}</span>
              <button type="button" class="link-dismiss" @click="webglFallbackNotice = null">
                关闭提示
              </button>
            </div>

            <!-- Layered Top-Down 2D SVG / Interactive 3D Stage (shared data source) -->
            <div v-if="activeLayer" class="svg-stage">
              <CrateLoading3DView
                v-if="stageViewMode === '3d'"
                :crate-plan="activeCratePlan"
                :active-layer-index="activeLayer.layer_index"
                :selected-unit-uid="inspectedUnit?.item_uid ?? null"
                :unit-colors="unitColorRecord"
                @select-unit="handleSelectUnitFrom3D"
                @webgl-unavailable="handleWebglUnavailable"
              />
              <svg
                v-else
                class="floor-svg"
                :viewBox="`-90 -65 ${activeCratePlan.inner_length_mm + 145} ${activeCratePlan.inner_width_mm + 125}`"
                preserveAspectRatio="xMidYMid meet"
              >
                <defs>
                  <pattern
                    id="protrudeHatch"
                    width="24"
                    height="24"
                    patternUnits="userSpaceOnUse"
                    patternTransform="rotate(45)"
                  >
                    <line x1="0" y1="0" x2="0" y2="24" stroke="#9ca3af" stroke-width="5" />
                  </pattern>
                </defs>

                <!-- Crate inner boundary -->
                <rect
                  x="0"
                  y="0"
                  :width="activeCratePlan.inner_length_mm"
                  :height="activeCratePlan.inner_width_mm"
                  fill="#fafbfc"
                  stroke="#1f2937"
                  stroke-width="6"
                />

                <!-- Dimension Labels -->
                <text
                  :x="activeCratePlan.inner_length_mm / 2"
                  y="-24"
                  text-anchor="middle"
                  fill="#374151"
                  font-size="28"
                  font-weight="600"
                >
                  外箱内长 X = {{ activeCratePlan.inner_length_mm }} mm
                </text>
                <text
                  x="-30"
                  :y="activeCratePlan.inner_width_mm / 2"
                  text-anchor="middle"
                  fill="#374151"
                  font-size="28"
                  font-weight="600"
                  :transform="`rotate(-90 -30 ${activeCratePlan.inner_width_mm / 2})`"
                >
                  内宽 Y = {{ activeCratePlan.inner_width_mm }} mm
                </text>

                <!-- Dashed geometric centerlines -->
                <line
                  :x1="activeCratePlan.inner_length_mm / 2"
                  y1="0"
                  :x2="activeCratePlan.inner_length_mm / 2"
                  :y2="activeCratePlan.inner_width_mm"
                  stroke="#cbd5e1"
                  stroke-width="3"
                  stroke-dasharray="14 10"
                />
                <line
                  x1="0"
                  :y1="activeCratePlan.inner_width_mm / 2"
                  :x2="activeCratePlan.inner_length_mm"
                  :y2="activeCratePlan.inner_width_mm / 2"
                  stroke="#cbd5e1"
                  stroke-width="3"
                  stroke-dasharray="14 10"
                />

                <!-- Protruding tall items from lower layers -->
                <g v-for="prot in activeLayer.protruding_items" :key="`prot-${prot.item_uid}`">
                  <rect
                    :x="prot.x_mm"
                    :y="prot.y_mm"
                    :width="prot.dx_mm"
                    :height="prot.dy_mm"
                    fill="url(#protrudeHatch)"
                    stroke="#6b7280"
                    stroke-width="3"
                    stroke-dasharray="10 8"
                  />
                  <text
                    :x="prot.x_mm + prot.dx_mm / 2"
                    :y="prot.y_mm + prot.dy_mm / 2"
                    text-anchor="middle"
                    dominant-baseline="middle"
                    fill="#374151"
                    font-size="22"
                    font-weight="600"
                  >
                    {{ prot.task_code }}（下层贯通）
                  </text>
                </g>

                <!-- Placed units in current layer -->
                <g
                  v-for="u in activeLayerPlacements"
                  :key="u.item_uid"
                  class="svg-unit-group"
                  @mouseenter="inspectedUnit = u"
                  @click="inspectedUnit = u"
                >
                  <rect
                    :x="u.x_mm"
                    :y="u.y_mm"
                    :width="u.placed_length_mm"
                    :height="u.placed_width_mm"
                    :fill="colorForUnit(u.item_uid).fill"
                    :stroke="inspectedUnit?.item_uid === u.item_uid ? 'var(--accent)' : colorForUnit(u.item_uid).stroke"
                    :stroke-width="inspectedUnit?.item_uid === u.item_uid ? 7 : 4"
                    rx="4"
                  />
                  <text
                    :x="u.x_mm + u.placed_length_mm / 2"
                    :y="u.y_mm + u.placed_width_mm / 2 - svgBoxFontSize(u, activeCratePlan) * 0.7"
                    text-anchor="middle"
                    dominant-baseline="middle"
                    :fill="colorForUnit(u.item_uid).text"
                    :font-size="svgBoxFontSize(u, activeCratePlan)"
                    font-weight="700"
                  >
                    {{ u.task_code }}
                  </text>
                  <text
                    :x="u.x_mm + u.placed_length_mm / 2"
                    :y="u.y_mm + u.placed_width_mm / 2 + svgBoxFontSize(u, activeCratePlan) * 0.45"
                    text-anchor="middle"
                    dominant-baseline="middle"
                    fill="#1f2937"
                    :font-size="svgBoxFontSize(u, activeCratePlan) * 0.76"
                  >
                    {{ u.placed_length_mm }}×{{ u.placed_width_mm }}×{{ u.placed_height_mm }} · {{ u.weight_kg }}kg
                  </text>
                  <text
                    v-if="unitBadgesText(u)"
                    :x="u.x_mm + u.placed_length_mm / 2"
                    :y="u.y_mm + u.placed_width_mm / 2 + svgBoxFontSize(u, activeCratePlan) * 1.45"
                    text-anchor="middle"
                    dominant-baseline="middle"
                    :fill="colorForUnit(u.item_uid).stroke"
                    :font-size="svgBoxFontSize(u, activeCratePlan) * 0.72"
                    font-weight="600"
                  >
                    {{ unitBadgesText(u) }}
                  </text>
                </g>

                <!-- Overall Crate CoG Crosshair -->
                <g class="cog-marker">
                  <circle
                    :cx="activeCratePlan.center_of_gravity.cog_x_mm"
                    :cy="activeCratePlan.center_of_gravity.cog_y_mm"
                    r="16"
                    fill="rgba(220, 38, 38, 0.16)"
                    stroke="#dc2626"
                    stroke-width="4"
                  />
                  <line
                    :x1="activeCratePlan.center_of_gravity.cog_x_mm - 26"
                    :y1="activeCratePlan.center_of_gravity.cog_y_mm"
                    :x2="activeCratePlan.center_of_gravity.cog_x_mm + 26"
                    :y2="activeCratePlan.center_of_gravity.cog_y_mm"
                    stroke="#dc2626"
                    stroke-width="4"
                  />
                  <line
                    :x1="activeCratePlan.center_of_gravity.cog_x_mm"
                    :y1="activeCratePlan.center_of_gravity.cog_y_mm - 26"
                    :x2="activeCratePlan.center_of_gravity.cog_x_mm"
                    :y2="activeCratePlan.center_of_gravity.cog_y_mm + 26"
                    stroke="#dc2626"
                    stroke-width="4"
                  />
                </g>

                <!-- Footer Legend inside SVG -->
                <text
                  x="0"
                  :y="activeCratePlan.inner_width_mm + 38"
                  fill="#4b5563"
                  font-size="24"
                >
                  虚线：外箱中心 ({{ activeCratePlan.center_of_gravity.crate_center_x_mm }}, {{ activeCratePlan.center_of_gravity.crate_center_y_mm }}) mm · 红十字：整箱重心 ({{ activeCratePlan.center_of_gravity.cog_x_mm }}, {{ activeCratePlan.center_of_gravity.cog_y_mm }}) mm
                </text>
              </svg>

              <div v-if="inspectedUnit" class="inspect-strip">
                <strong>选中箱件：{{ inspectedUnit.task_code }} {{ inspectedUnit.label_name }}</strong>
                <span>所在：{{ inspectedUnit.crate_code }}-{{ inspectedUnit.layer_code }}</span>
                <span>坐标：({{ inspectedUnit.x_mm }}, {{ inspectedUnit.y_mm }}, {{ inspectedUnit.z_mm }}) mm</span>
                <span>摆放尺寸：{{ inspectedUnit.placed_length_mm }}×{{ inspectedUnit.placed_width_mm }}×{{ inspectedUnit.placed_height_mm }} mm</span>
                <span>朝向：{{ inspectedUnit.orientation_label }}</span>
                <span>重量：{{ inspectedUnit.weight_kg.toFixed(2) }} kg</span>
              </div>
            </div>

            <!-- Item-by-Item Placement Coordinates & Orientation Table -->
            <div class="sub-card">
              <div class="sub-card-head">
                <h4>逐件摆放坐标与朝向表（{{ activeCratePlan.crate_code }} · 共 {{ activeCratePlan.placements.length }} 件）</h4>
                <small>坐标系：箱底左前角为原点 (0, 0, 0) mm，X 为内长、Y 为内宽、Z 为高度</small>
              </div>
              <div class="table-wrap">
                <table class="data-table placements-table">
                  <thead>
                    <tr>
                      <th>层</th>
                      <th>任务编号 / 名称</th>
                      <th>摆放尺寸 (mm)</th>
                      <th>坐标 X, Y, Z (mm)</th>
                      <th>摆放朝向</th>
                      <th>重量 (kg)</th>
                      <th>约束标记</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="p in activeCratePlan.placements"
                      :key="p.item_uid"
                      :class="{ active: inspectedUnit?.item_uid === p.item_uid }"
                      @click="
                        activeLayerIdx = Math.max(0, p.layer_index - 1);
                        inspectedUnit = p;
                      "
                    >
                      <td><strong>{{ p.layer_code }}</strong></td>
                      <td>
                        <strong>{{ p.task_code }}</strong>
                        <span class="tbl-sub">{{ p.label_name }}</span>
                      </td>
                      <td>{{ p.placed_length_mm }}×{{ p.placed_width_mm }}×{{ p.placed_height_mm }}</td>
                      <td>({{ p.x_mm }}, {{ p.y_mm }}, {{ p.z_mm }})</td>
                      <td>{{ p.orientation_label }}</td>
                      <td>{{ p.weight_kg.toFixed(2) }}</td>
                      <td>
                        <span class="tag-chip">{{ ORIENTATION_LABELS[p.orientation_rule] }}</span>
                        <span :class="['tag-chip', p.stackable ? '' : 'tag-warn']">
                          {{ p.stackable ? "可堆叠" : "不可堆叠" }}
                        </span>
                        <span :class="['tag-chip', p.fragility_level === 'high' ? 'tag-err' : '']">
                          {{ FRAGILITY_LABELS[p.fragility_level] }}
                        </span>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <!-- Filler Material Estimation Table -->
            <div class="sub-card">
              <div class="sub-card-head">
                <h4>填充缓冲材料估算清单（{{ activeCratePlan.crate_code }}）</h4>
                <small>{{ activeCratePlan.filler_materials.volume_conversion_note }}</small>
              </div>
              <div class="filler-meta">
                <span>外箱内容积：<strong>{{ activeCratePlan.filler_materials.crate_inner_volume_l?.toFixed(1) }} L</strong></span>
                <span>箱件总体积：<strong>{{ activeCratePlan.filler_materials.items_volume_l?.toFixed(1) }} L</strong></span>
                <span>总剩余间隙体积：<strong>{{ activeCratePlan.filler_materials.total_void_volume_l.toFixed(1) }} L</strong>（{{ activeCratePlan.filler_materials.total_void_volume_m3.toFixed(3) }} m³）</span>
              </div>
              <div class="table-wrap">
                <table class="data-table filler-table">
                  <thead>
                    <tr>
                      <th>填充材料项目</th>
                      <th>估算面积 (㎡)</th>
                      <th>估算体积 (L)</th>
                      <th>估算体积 (m³)</th>
                      <th>用途说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="fm in activeCratePlan.filler_materials.materials" :key="fm.category">
                      <td><strong>{{ fm.name }}</strong></td>
                      <td>{{ fm.area_m2 !== null && fm.area_m2 !== undefined ? fm.area_m2.toFixed(3) : "—" }}</td>
                      <td>{{ fm.volume_l.toFixed(2) }}</td>
                      <td>{{ fm.volume_m3.toFixed(4) }}</td>
                      <td class="tbl-note">{{ fm.note ?? "" }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </template>
      </section>

      <!-- RIGHT PANE: Save Plan, Export Work Order PDF & Saved History Recall -->
      <ResizableRightPane storage-key="crate-loading-right" :default-width="310" :min-width="260" :max-width="460">
        <div class="cl-right">
          <section class="panel-card">
            <div class="card-head">
              <h3>保存装载单与导出作业单</h3>
            </div>
            <label class="field">
              <span>编制人</span>
              <input v-model="createdBy" type="text" placeholder="如：王工" />
            </label>
            <label class="field">
              <span>备注</span>
              <textarea v-model="planNotes" rows="2" placeholder="装车注意事项、车辆或温湿度要求…" />
            </label>
            <div class="action-stack">
              <ActionButton
                type="button"
                class="btn-primary"
                :disabled="!liveResult || isRecallMode"
                :loading="isTaskRunning('crate:save')"
                loading-text="保存中…"
                @click="handleSavePlan"
              >
                保存当前装载单
              </ActionButton>
              <ActionButton
                type="button"
                class="btn-secondary"
                :disabled="!displayedResult"
                :loading="isTaskRunning('crate:pdf')"
                loading-text="生成 PDF 中…"
                @click="handleExportWorkOrderPdf()"
              >
                导出装箱作业单 PDF
              </ActionButton>
            </div>
            <div v-if="lastPdfExport" class="pdf-export-box">
              <strong>最近导出 PDF：</strong>
              <div>{{ lastPdfExport.file_path }}</div>
              <small>
                {{ lastPdfExport.page_count }} 页 A4 · {{ lastPdfExport.layer_count }} 幅分层图 ·
                {{ lastPdfExport.checklist_item_count }} 件勾选清单
              </small>
            </div>
          </section>

          <section class="panel-card history-card">
            <div class="card-head">
              <h3>已保存装载单（{{ savedPlans.length }}）</h3>
            </div>
            <div v-if="savedPlans.length === 0" class="empty-inline">
              暂无已保存装载单。计算方案后点击「保存当前装载单」即可归档回看与重新导出 PDF。
            </div>
            <div v-else class="history-list">
              <div
                v-for="p in savedPlans"
                :key="p.id"
                :class="['history-item', { active: recalledDetail?.plan.id === p.id }]"
              >
                <div class="history-top">
                  <strong>{{ p.plan_code }}</strong>
                  <span :class="['pill', p.all_placed ? 'pill-ok' : 'pill-err']">
                    {{ p.placed_item_count }}/{{ p.total_item_count }} 件
                  </span>
                </div>
                <div class="history-name">{{ p.plan_name }}</div>
                <div class="history-meta">
                  <span v-if="p.shipment_no">运单：{{ p.shipment_no }} · </span>
                  {{ p.crate_used_count }} 箱 · {{ p.total_weight_kg.toFixed(1) }} kg ·
                  {{ p.overall_utilization_pct.toFixed(1) }}%
                </div>
                <div class="history-date">{{ p.created_at }}</div>
                <div class="history-actions">
                  <button type="button" class="btn-mini" @click="handleRecallPlan(p.id)">回看</button>
                  <button type="button" class="btn-mini" @click="handleExportWorkOrderPdf(p.id)">重导 PDF</button>
                  <template v-if="confirmDeletePlanId === p.id">
                    <button type="button" class="btn-mini btn-mini-err" @click="handleDeletePlan(p.id)">确认删</button>
                    <button type="button" class="btn-mini" @click="confirmDeletePlanId = null">取消</button>
                  </template>
                  <button
                    v-else
                    type="button"
                    class="btn-mini btn-mini-ghost"
                    @click="confirmDeletePlanId = p.id"
                  >
                    删除
                  </button>
                </div>
              </div>
            </div>
          </section>
        </div>
      </ResizableRightPane>
    </div>

    <!-- ======================= SUB-VIEW 2: OUTER CRATE ARCHIVE CRUD ======================= -->
    <div v-else class="cl-crates-view">
      <aside class="crates-list-pane">
        <div class="card-head">
          <h3>外箱规格档案列表</h3>
          <button type="button" class="btn-primary btn-sm" @click="startCreateCrate">+ 新建外箱</button>
        </div>
        <div class="crates-cards">
          <button
            v-for="c in outerCrates"
            :key="c.id"
            type="button"
            :class="['crate-archive-item', { active: !isCreatingCrate && editingCrateId === c.id }]"
            @click="populateCrateForm(c)"
          >
            <div class="crate-pick-title">
              <strong>{{ c.name }}</strong>
              <span :class="['pill', c.crate_type === 'flight_case' ? 'pill-blue' : 'pill-amber']">
                {{ CRATE_TYPE_LABELS[c.crate_type] }}
              </span>
            </div>
            <div class="crate-pick-dims">
              内净 {{ c.inner_length_mm }}×{{ c.inner_width_mm }}×{{ c.inner_height_mm }} mm ·
              承重上限 {{ c.max_payload_kg }} kg
            </div>
            <div class="crate-pick-sub">
              状态：{{ CRATE_STATUS_LABELS[c.status] }} · 自重 {{ c.tare_weight_kg }} kg
            </div>
          </button>
        </div>
      </aside>

      <section class="crates-editor-pane">
        <div class="panel-card editor-card">
          <div class="card-head">
            <h3>{{ isCreatingCrate ? "新建外箱规格档案" : "编辑外箱规格档案" }}</h3>
            <button type="button" class="btn-secondary btn-sm" @click="activeSubView = 'designer'">
              ← 返回装载设计
            </button>
          </div>

          <div class="preset-bar">
            <span>常用规格快填：</span>
            <button
              type="button"
              class="btn-mini"
              @click="applyCratePreset('wooden_crate', 1200, 800, 800, 300, 45)"
            >
              大型木箱 1200×800×800
            </button>
            <button
              type="button"
              class="btn-mini"
              @click="applyCratePreset('wooden_crate', 1000, 700, 650, 200, 32)"
            >
              中型木箱 1000×700×650
            </button>
            <button
              type="button"
              class="btn-mini"
              @click="applyCratePreset('flight_case', 1100, 750, 700, 150, 28)"
            >
              航空箱 1100×750×700
            </button>
          </div>

          <div class="form-grid-2">
            <label class="field">
              <span>外箱名称 *</span>
              <input v-model="crateFormName" type="text" placeholder="如：巡展定制木箱-1号" />
            </label>
            <label class="field">
              <span>外箱类型 *</span>
              <select v-model="crateFormType">
                <option value="wooden_crate">木箱</option>
                <option value="flight_case">航空箱</option>
              </select>
            </label>
          </div>

          <div class="form-grid-3">
            <label class="field">
              <span>内长 X (mm) *</span>
              <input v-model="crateFormLengthMm" type="number" min="1" step="10" />
            </label>
            <label class="field">
              <span>内宽 Y (mm) *</span>
              <input v-model="crateFormWidthMm" type="number" min="1" step="10" />
            </label>
            <label class="field">
              <span>内高 Z (mm) *</span>
              <input v-model="crateFormHeightMm" type="number" min="1" step="10" />
            </label>
          </div>

          <div class="form-grid-3">
            <label class="field">
              <span>承重上限 (kg) *</span>
              <input v-model="crateFormMaxPayloadKg" type="number" min="1" step="10" />
            </label>
            <label class="field">
              <span>外箱自重 (kg)</span>
              <input v-model="crateFormTareWeightKg" type="number" min="0" step="1" />
            </label>
            <label class="field">
              <span>状态</span>
              <select v-model="crateFormStatus">
                <option value="active">在用</option>
                <option value="draft">草稿</option>
                <option value="retired">停用</option>
              </select>
            </label>
          </div>

          <label class="field">
            <span>备注</span>
            <textarea v-model="crateFormNotes" rows="3" placeholder="内衬预装厚度、叉车槽、锁扣或航空限重说明…" />
          </label>

          <div class="editor-actions">
            <ActionButton
              type="button"
              class="btn-primary"
              :loading="savingCrate"
              loading-text="保存中…"
              @click="handleSaveCrate"
            >
              {{ isCreatingCrate ? "创建外箱档案" : "保存修改" }}
            </ActionButton>

            <template v-if="!isCreatingCrate && editingCrateId !== null">
              <template v-if="confirmDeleteCrateId === editingCrateId">
                <button
                  type="button"
                  class="btn-danger"
                  @click="handleDeleteCrate(editingCrateId)"
                >
                  确认删除此档案
                </button>
                <button
                  type="button"
                  class="btn-secondary"
                  @click="confirmDeleteCrateId = null"
                >
                  取消
                </button>
              </template>
              <button
                v-else
                type="button"
                class="btn-secondary"
                @click="confirmDeleteCrateId = editingCrateId"
              >
                删除档案
              </button>
            </template>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.cl-root {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  min-height: 0;
  margin: 0 auto;
  background: var(--bg-app);
}

.cl-subbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 16px;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
}

.cl-subtabs {
  display: inline-flex;
  gap: 6px;
}

.subtab-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  padding: 5px 12px;
  border-radius: 6px;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}

.subtab-btn.active {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.cl-subbar-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

.cl-subbar-meta .sep {
  color: var(--border);
}

.banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 16px;
  font-size: 13px;
}

.banner-err {
  background: var(--err-soft);
  color: var(--err-strong);
  border-bottom: 1px solid var(--err-border);
}

.banner-ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border-bottom: 1px solid var(--ok-border);
}

.banner-close {
  appearance: none;
  border: 0;
  background: transparent;
  color: inherit;
  font-size: 16px;
  cursor: pointer;
}

.cl-body {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.cl-left {
  width: 370px;
  min-width: 320px;
  border-right: 1px solid var(--border);
  background: var(--bg-app);
  padding: 12px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cl-center {
  flex: 1;
  min-width: 0;
  padding: 14px 16px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.cl-right {
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: 100%;
  overflow-y: auto;
}

.panel-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-4);
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.card-head h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
}

.form-grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.form-grid-3 {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 8px;
}

.form-grid-4 {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 6px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.field input,
.field select,
.field textarea,
.search-input {
  width: 100%;
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: var(--text-base);
  color: var(--text-primary);
  background: var(--bg-input);
}

.field-note small {
  font-size: 11px;
  line-height: 1.35;
  color: var(--text-secondary);
}

.field-checkbox {
  justify-content: space-between;
}

.inline-check {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-primary);
  cursor: pointer;
  white-space: nowrap;
}

.crate-pick-list,
.task-pick-list,
.queue-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 210px;
  overflow-y: auto;
}

.queue-list {
  max-height: 270px;
}

.crate-pick-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-subtle);
}

.crate-pick-item.selected {
  background: var(--accent-soft);
  border-color: var(--accent);
}

.crate-pick-main {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  flex: 1;
  cursor: pointer;
}

.crate-pick-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
}

.crate-pick-dims,
.crate-pick-sub {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.qty-ctrl {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
}

.qty-ctrl input {
  width: 48px;
  padding: 3px 5px;
  border: 1px solid var(--border);
  border-radius: 5px;
  text-align: center;
}

.task-pick-row {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  cursor: pointer;
  background: var(--bg-surface);
}

.task-pick-row.checked {
  background: var(--accent-soft);
  border-color: var(--accent-border);
}

.task-pick-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  flex-wrap: wrap;
}

.task-pick-sub {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  margin-top: 2px;
}

.warn-txt {
  color: var(--warn);
}

.err-txt {
  color: var(--err);
}

.manual-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.unit-conv {
  font-size: 11px;
  color: var(--text-secondary);
}

.queue-card {
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 7px 8px;
  background: var(--bg-subtle);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.queue-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: 12px;
}

.q-code {
  margin: 0 5px;
}

.q-name {
  color: var(--text-secondary);
}

.queue-dims {
  font-size: 11.5px;
  color: var(--text-primary);
}

.g-note {
  color: var(--text-secondary);
  font-size: 11px;
}

.queue-controls {
  display: flex;
  align-items: center;
  gap: 6px;
}

.queue-controls select {
  flex: 1;
  padding: 3px 5px;
  font-size: 11.5px;
  border: 1px solid var(--border);
  border-radius: 5px;
  background: var(--bg-surface);
}

.icon-del {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font-size: 16px;
  cursor: pointer;
  line-height: 1;
}

.icon-del:hover {
  color: var(--err);
}

.solve-bar {
  margin-top: 4px;
}

.recall-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  font-size: var(--text-sm);
  color: var(--info-strong);
  flex-wrap: wrap;
}

.recall-actions {
  display: flex;
  gap: 6px;
}

.safety-strip {
  padding: 8px 12px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-sm);
}

.unplaced-alert {
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  font-size: var(--text-sm);
}

.unplaced-list {
  margin: 6px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.suggestion-txt {
  display: inline-block;
  margin-left: 4px;
  font-style: normal;
  font-weight: 600;
  color: var(--err-strong);
}

.rec-box {
  margin-top: 8px;
  padding-top: 6px;
  border-top: 1px dashed var(--err-border);
  font-weight: 500;
}

.kpi-row {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 8px;
}

.kpi-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 11px 12px;
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.kpi-ok {
  border-color: var(--ok-border);
  background: var(--ok-soft);
}

.kpi-err {
  border-color: var(--err-border);
  background: var(--err-soft);
}

.kpi-lbl {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.kpi-val {
  font-size: var(--text-xl);
  font-weight: 700;
  line-height: var(--leading-tight);
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}

.kpi-card small {
  font-size: 11px;
  color: var(--text-secondary);
}

.result-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.crate-tabs {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.crate-tab {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  border-radius: 8px;
  padding: 7px 12px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
}

.crate-tab.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.crate-meta-strip {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 9px 12px;
  font-size: 12.5px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.meta-k {
  color: var(--text-secondary);
}

.stage-control-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.layer-tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.view-mode-switch {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-subtle);
  padding: 2px;
  gap: 2px;
}

.view-mode-btn {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  border-radius: 5px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.14s ease, color 0.14s ease;
}

.view-mode-btn:hover {
  color: var(--text-primary);
}

.view-mode-btn.active {
  background: var(--accent);
  color: var(--text-on-accent);
  font-weight: 600;
}

.webgl-fallback-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-sm);
}

.link-dismiss {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--warn-strong);
  font-size: var(--text-xs);
  text-decoration: underline;
  cursor: pointer;
  white-space: nowrap;
}

.layer-tab {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  color: var(--text-primary);
  border-radius: var(--radius-sm);
  padding: 5px 11px;
  font-size: var(--text-xs);
  cursor: pointer;
}

.layer-tab.active {
  background: var(--bg-topbar);
  border-color: var(--bg-topbar);
  color: var(--text-on-dark);
}

.svg-stage {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.floor-svg {
  width: 100%;
  max-height: 410px;
  display: block;
}

.svg-unit-group {
  cursor: pointer;
}

.inspect-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  padding: 7px 10px;
  border-radius: 6px;
  background: var(--bg-subtle);
  font-size: 12px;
}

.sub-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sub-card-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.sub-card-head h4 {
  margin: 0;
  font-size: 13px;
}

.sub-card-head small {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.filler-meta {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.table-wrap {
  overflow-x: auto;
}

.data-table {
  width: 100%;
  min-width: 1060px;
  table-layout: fixed;
  border-collapse: collapse;
  font-size: var(--text-base);
}

/* 固定列宽只防止宽屏拉伸，min-width 等于各列宽度之和，窄屏横向滚动不挤压内容 */
.data-table.placements-table { min-width: 1060px; }
.data-table.placements-table th:nth-child(1) { width: 64px; }
.data-table.placements-table th:nth-child(2) { width: 220px; }
.data-table.placements-table th:nth-child(3) { width: 160px; }
.data-table.placements-table th:nth-child(4) { width: 176px; }
.data-table.placements-table th:nth-child(5) { width: 112px; }
.data-table.placements-table th:nth-child(6) { width: 104px; }
.data-table.placements-table th:nth-child(7) { width: 220px; }
.data-table.filler-table { min-width: 828px; }
.data-table.filler-table th:nth-child(1) { width: 220px; }
.data-table.filler-table th:nth-child(2) { width: 120px; }
.data-table.filler-table th:nth-child(3) { width: 114px; }
.data-table.filler-table th:nth-child(4) { width: 114px; }
.data-table.filler-table th:nth-child(5) { width: 260px; }

.data-table th,
.data-table td {
  overflow-wrap: break-word;
  word-break: normal;
}

.data-table th,
.data-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  white-space: nowrap;
}

.data-table.placements-table td:nth-child(2),
.data-table.placements-table td:nth-child(7),
.data-table.filler-table td:first-child {
  white-space: normal;
}

.data-table th {
  background: var(--bg-subtle);
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-secondary);
}

.data-table tbody tr {
  cursor: pointer;
}

.data-table tbody tr:hover,
.data-table tbody tr.active {
  background: var(--accent-soft);
}

.tbl-sub {
  margin-left: 6px;
  color: var(--text-secondary);
}

.tbl-note {
  white-space: normal;
  color: var(--text-secondary);
}

.tag-chip {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  font-size: var(--text-xs);
  line-height: 1.2;
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  margin-right: 4px;
  white-space: nowrap;
}

.tag-warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border-color: var(--warn-border);
}

.tag-err {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: var(--accent-border);
}

.pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  font-size: var(--text-xs);
  font-weight: 600;
  line-height: 1.2;
  white-space: nowrap;
}

.pill-neutral {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.pill-blue {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.pill-amber {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.pill-ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.pill-err {
  background: var(--accent-soft);
  color: var(--accent);
  border: 1px solid var(--accent-border);
}

.pill.status-draft {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.pill.status-designing {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.pill.status-trial_pending {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.pill.status-finalized {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.pill.status-packed {
  background: var(--ok);
  color: var(--text-on-accent);
  border: 1px solid var(--ok);
}

.action-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-btn-gap);
  margin-top: var(--space-text-to-actions);
}

.pdf-export-box {
  padding: 7px 8px;
  border-radius: 6px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 11.5px;
  word-break: break-all;
}

.history-card {
  flex: 1;
  min-height: 0;
}

.history-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
}

.history-item {
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 8px 9px;
  background: var(--bg-subtle);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.history-item.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.history-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12px;
}

.history-name {
  font-size: 12.5px;
  font-weight: 500;
}

.history-meta,
.history-date {
  font-size: 11px;
  color: var(--text-secondary);
}

.history-actions {
  display: flex;
  gap: var(--space-2);
  margin-top: var(--space-2);
}

.empty-canvas {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
}

.empty-canvas-box {
  max-width: 560px;
  background: var(--bg-surface);
  border: 1px dashed var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-8);
  text-align: center;
}

.empty-canvas-box h2 {
  margin: 0 0 var(--space-3);
  font-size: var(--text-xl);
}

.empty-canvas-box p {
  margin: 0 0 var(--space-3);
  color: var(--text-secondary);
  font-size: var(--text-base);
  line-height: var(--leading-relaxed);
}

.empty-note {
  font-size: 12.5px !important;
  color: var(--accent) !important;
}

.empty-inline {
  font-size: 12px;
  color: var(--text-secondary);
  padding: 6px 0;
}

/* Outer Crate Archive Sub-view */
.cl-crates-view {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.crates-list-pane {
  width: 340px;
  border-right: 1px solid var(--border);
  background: var(--bg-surface);
  padding: 14px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.crates-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.crate-archive-item {
  appearance: none;
  width: 100%;
  text-align: left;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  border-radius: 8px;
  padding: 10px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.crate-archive-item.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.crates-editor-pane {
  flex: 1;
  padding: 20px;
  overflow-y: auto;
}

.editor-card {
  max-width: 680px;
}

.preset-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-secondary);
}

.editor-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}

/* Buttons */
.btn-primary {
  appearance: none;
  border: 1px solid var(--accent);
  background: var(--accent);
  color: var(--text-on-accent);
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 16px;
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}

.btn-primary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-secondary {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 14px;
  font-size: var(--text-base);
  cursor: pointer;
}

.btn-secondary:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.btn-secondary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-danger {
  appearance: none;
  border: 1px solid var(--err);
  background: var(--err);
  color: var(--text-on-accent);
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 13px;
  font-size: var(--text-sm);
  cursor: pointer;
}

.btn-sm {
  min-height: 30px;
  padding: 5px 10px;
  font-size: var(--text-xs);
}

.btn-block {
  width: 100%;
  min-height: var(--control-height-md);
  font-size: var(--text-base);
}

.btn-mini {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: var(--radius-sm);
  padding: 3px 8px;
  font-size: var(--text-xs);
  cursor: pointer;
}

.btn-mini-err {
  border-color: var(--err);
  background: var(--err);
  color: var(--text-on-accent);
}

.btn-mini-ghost {
  color: var(--text-secondary);
}

.link-btn {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-size: 12px;
  cursor: pointer;
  padding: 0;
}

.danger-link {
  color: var(--err);
}
</style>
