<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import ScanModel3DViewer from "./ScanModel3DViewer.vue";
import { runAsyncTask } from "../lib/asyncTask";
import {
  applyRepairScanModel,
  applyScanModelThreePointPose,
  computeDimensionComparison,
  computePoseDeltaMatrix,
  computeRotatedPreviewBbox,
  DEFAULT_SCANNER_MODEL,
  deleteTaskScanModel,
  effectiveModelBbox,
  effectiveModelDims,
  formatScanBytes,
  generateScanModelLayerPlan,
  getScanWatchConfig,
  importDemoBottleScanModel,
  importTaskScanModel,
  inspectScanModelFile,
  inspectScanModelHealth,
  listTaskScanModels,
  loadScanModelPreview,
  pickScanModelFile,
  previewRepairScanModel,
  resetScanModelPose,
  revertScanModelRepair,
  saveScanModelPose,
  SCAN_DIM_DEVIATION_WARN_MM,
  setActiveTaskScanModel,
  suggestScanModelPose,
  type PreviewRepairScanModelResponse,
  type ScanMeshHealthReport,
  type ScanModelBboxMm,
  type ScanModelInspectPayload,
  type ScanModelInspectResponse,
  type ScanModelPoseSuggestion,
  type ScanRepairOptions,
  type GenerateScanModelLayerPlanResponse,
  type ScanPreviewMesh,
  type TaskScanModel,
} from "../lib/scanTauri";
import {
  listScannerEquipment,
  pickDefaultScannerModel,
  resolveScannerModelOptions,
} from "../lib/scannerEquipment";
import { listMaterials } from "../lib/tauri";
import type { EquipmentProfile, LayerPlanResult, MaterialProfile, TaskStatus } from "../lib/tauri";
import { summarizePlanSlicingWarnings } from "../lib/slicingWarnings";

type ScanNavSubTab = "info" | "box" | "trials" | "audit";

const props = defineProps<{
  taskId: number;
  taskCode: string;
  artifactName: string;
  taskLengthMm: number | null;
  taskWidthMm: number | null;
  taskHeightMm: number | null;
  isLocked: boolean;
  reloadToken?: number;
  taskMaterialId?: number | null;
  defaultOffsetMm?: number | null;
  layerDesignThicknessMm?: number | null;
  hasLayerPlan?: boolean;
  hasNesting?: boolean;
  hasJobSheet?: boolean;
  taskStatus?: TaskStatus | null;
  layout?: "compact" | "workbench";
}>();

const isWorkbench = computed<boolean>(() => props.layout === "workbench");

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "model-updated", model?: TaskScanModel): void;
  (e: "layers-invalidated"): void;
  (
    e: "layer-plan-generated",
    payload: { response: GenerateScanModelLayerPlanResponse; model: TaskScanModel }
  ): void;
  (e: "open-batch-nesting", taskIds: number[]): void;
  (e: "open-task", taskId: number, subTab?: ScanNavSubTab): void;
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
const noticeTone = ref<"ok" | "warn">("ok");

watch(noticeMessage, (val) => {
  if (!val || !val.includes("⚠")) {
    noticeTone.value = "ok";
  }
});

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

// Scan-slice layered design state (all dimensions in mm)
const sliceMaterials = ref<MaterialProfile[]>([]);
const sliceMaterialId = ref<number | null>(props.taskMaterialId ?? null);
const sliceThicknessMm = ref<number>(30);
const SCAN_LAYER_GAP_DEFAULT_MM = 5;
const sliceGapMm = ref<number>(SCAN_LAYER_GAP_DEFAULT_MM);
const watchStatusLine = ref<string>("文件夹监听未开启。");
const generatingSliceLayers = ref<boolean>(false);

function defaultSliceThicknessForMaterial(material: MaterialProfile | null): number {
  if (
    props.layerDesignThicknessMm !== null &&
    props.layerDesignThicknessMm !== undefined &&
    Number.isFinite(props.layerDesignThicknessMm) &&
    props.layerDesignThicknessMm > 0
  ) {
    return Number(props.layerDesignThicknessMm);
  }
  const specs = material?.thickness_specs_mm ?? [10, 20, 30, 50];
  if (specs.includes(30)) return 30;
  if (specs.length > 0) return specs[0];
  return 30;
}

function syncSliceDefaults(): void {
  const list = sliceMaterials.value;
  const bound = props.taskMaterialId != null ? list.find((m) => m.id === props.taskMaterialId) : null;
  if (bound) {
    sliceMaterialId.value = bound.id;
  } else if (
    sliceMaterialId.value === null ||
    !list.some((m) => m.id === sliceMaterialId.value)
  ) {
    sliceMaterialId.value = null;
  }
  const chosen = list.find((m) => m.id === sliceMaterialId.value) ?? bound ?? null;
  sliceThicknessMm.value = defaultSliceThicknessForMaterial(chosen);
}

function onSliceMaterialChange(event: Event): void {
  const raw = (event.target as HTMLSelectElement).value;
  const nextId = raw === "" ? null : Number(raw);
  sliceMaterialId.value = nextId !== null && Number.isFinite(nextId) ? nextId : null;
  const chosen = sliceMaterials.value.find((m) => m.id === sliceMaterialId.value) ?? null;
  sliceThicknessMm.value = defaultSliceThicknessForMaterial(chosen);
}

const slicePredictedLayerCount = computed<number>(() => {
  const m = activeModel.value;
  if (!m) return 0;
  const d = effectiveModelDims(m);
  const h = d.height_z_mm;
  const t = Number(sliceThicknessMm.value);
  if (!Number.isFinite(h) || h <= 0 || !Number.isFinite(t) || t <= 0) return 0;
  return Math.max(1, Math.ceil(h / t - 1e-9));
});

const sliceThicknessSpecs = computed<number[]>(() => {
  const mat = sliceMaterials.value.find((m) => m.id === sliceMaterialId.value) ?? null;
  const specs = mat?.thickness_specs_mm ?? [];
  return specs.length > 0 ? specs : [10, 20, 30, 50];
});

async function loadSliceMaterials(): Promise<void> {
  try {
    const list = await listMaterials();
    sliceMaterials.value = Array.isArray(list) ? list : [];
  } catch {
    sliceMaterials.value = [];
  }
  syncSliceDefaults();
}

async function handleGenerateScanLayerPlan(): Promise<void> {
  if (!activeModel.value || props.isLocked || generatingSliceLayers.value) return;
  if (hasUnconfirmedRepairPreview.value) {
    errorMessage.value = "当前修复预览尚未确认，不能直接生成分层；请先在第 1 步确认应用或放弃预览。";
    return;
  }
  const thickness = Number(sliceThicknessMm.value);
  const gap = Number(sliceGapMm.value);
  if (!Number.isFinite(thickness) || thickness <= 0) {
    errorMessage.value = "请选择或输入大于 0 的材料层厚（mm）。";
    return;
  }
  if (!Number.isFinite(gap) || gap < 0 || gap > 200) {
    errorMessage.value = "请输入 0 到 200 mm 之间的外扩间隙。";
    return;
  }
  const modelId = activeModel.value.id;
  const modelSnapshot = { ...activeModel.value };
  generatingSliceLayers.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:layer-plan",
        label: "正在按摆正模型沿 Z 轴切片并生成分层设计（mm）…",
        errorTitle: "扫描切片分层设计生成失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        generateScanModelLayerPlan({
          task_id: props.taskId,
          model_id: modelId,
          material_id: sliceMaterialId.value,
          sheet_thickness_mm: thickness,
          default_offset_mm: gap,
          tolerance_mm: 0.5,
        })
    );
    if (!res) return;
    const plan: LayerPlanResult = res.plan;
    const maxLayer =
      plan.layers.reduce(
        (best, lyr) =>
          lyr.bbox_mm.width_mm * lyr.bbox_mm.height_mm >
          best.bbox_mm.width_mm * best.bbox_mm.height_mm
            ? lyr
            : best,
        plan.layers[0]
      ) ?? null;
    const maxText = maxLayer
      ? `，最大层轮廓 ${maxLayer.bbox_mm.width_mm.toFixed(1)} × ${maxLayer.bbox_mm.height_mm.toFixed(1)} mm（${maxLayer.layer_code}）`
      : "";
    const slicingSummary = summarizePlanSlicingWarnings(plan);
    if (slicingSummary.hasWarnings) {
      noticeTone.value = "warn";
      noticeMessage.value = `已生成扫描切片分层设计：共 ${plan.layer_count} 层，层高总和 ${plan.total_liner_height_mm.toFixed(0)} mm${maxText}。⚠ ${slicingSummary.headline}`;
    } else if (slicingSummary.droppedMinorTotal > 0) {
      noticeTone.value = "ok";
      noticeMessage.value = `已生成扫描切片分层设计：共 ${plan.layer_count} 层，层高总和 ${plan.total_liner_height_mm.toFixed(0)} mm${maxText}。（检测到 ${slicingSummary.droppedMinorTotal} 处微小分离岛已按噪声排除）`;
    } else {
      noticeTone.value = "ok";
      noticeMessage.value = `已生成扫描切片分层设计：共 ${plan.layer_count} 层，层高总和 ${plan.total_liner_height_mm.toFixed(0)} mm${maxText}。`;
    }
    emit("db-updated");
    emit("layer-plan-generated", { response: res, model: modelSnapshot });
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    generatingSliceLayers.value = false;
  }
}

async function loadScannerProfiles(): Promise<void> {
  const profiles = await listScannerEquipment();
  scannerProfiles.value = profiles;
  scannerModelInput.value = pickDefaultScannerModel(profiles, scannerModelInput.value);
}

// Non-destructive two-stage mesh repair state (never rewrites original file)
const meshHealth = ref<ScanMeshHealthReport | null>(null);
const inspectingHealth = ref<boolean>(false);
const repairPreviewResp = ref<PreviewRepairScanModelResponse | null>(null);
const repairPreviewOptionsSnapshot = ref<ScanRepairOptions | null>(null);
const repairPreviewInvalidatedHint = ref<string | null>(null);
const repairPreviewMode = ref<"before" | "after">("after");
const previewingRepair = ref<boolean>(false);
const applyingRepair = ref<boolean>(false);
const revertingRepair = ref<boolean>(false);
const repairOptions = ref<ScanRepairOptions>({
  remove_duplicates_and_degenerates: true,
  remove_floating_fragments: true,
  fix_normals: true,
  fill_holes: true,
  fill_open_mouth: false,
  max_hole_edges: 256,
});

function repairOptionsEqual(a: ScanRepairOptions | null, b: ScanRepairOptions | null): boolean {
  if (!a || !b) return false;
  return (
    a.remove_duplicates_and_degenerates === b.remove_duplicates_and_degenerates &&
    a.remove_floating_fragments === b.remove_floating_fragments &&
    a.fix_normals === b.fix_normals &&
    a.fill_holes === b.fill_holes &&
    a.fill_open_mouth === b.fill_open_mouth &&
    Number(a.max_hole_edges) === Number(b.max_hole_edges)
  );
}

watch(
  repairOptions,
  (next) => {
    if (
      repairPreviewResp.value &&
      repairPreviewOptionsSnapshot.value &&
      !repairOptionsEqual(next, repairPreviewOptionsSnapshot.value)
    ) {
      repairPreviewResp.value = null;
      repairPreviewOptionsSnapshot.value = null;
      repairPreviewInvalidatedHint.value =
        "修复选项已变更，原预览已作废，请重新点击「生成修复预览」确认后再应用。";
      noticeMessage.value = null;
    }
  },
  { deep: true }
);

function hasRepairedChildren(model: TaskScanModel): boolean {
  return models.value.some((m) => Boolean(m.is_repaired) && m.parent_model_id === model.id);
}

const hasUnconfirmedRepairPreview = computed<boolean>(() => Boolean(repairPreviewResp.value));

const activeModelRepairSummary = computed<{
  filled_hole_count: number;
  removed_fragment_count: number;
  filled_hole_area_mm2: number;
  is_watertight: boolean;
} | null>(() => {
  const raw = activeModel.value?.repair_summary_json;
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as {
      delta?: {
        filled_hole_count?: number;
        removed_fragment_count?: number;
        filled_hole_area_mm2?: number;
      };
      after?: { is_watertight?: boolean };
    };
    return {
      filled_hole_count: Number(parsed?.delta?.filled_hole_count ?? 0),
      removed_fragment_count: Number(parsed?.delta?.removed_fragment_count ?? 0),
      filled_hole_area_mm2: Number(parsed?.delta?.filled_hole_area_mm2 ?? 0),
      is_watertight: Boolean(parsed?.after?.is_watertight),
    };
  } catch {
    return null;
  }
});

const repairStatusPill = computed<{ cls: string; text: string }>(() => {
  if (repairPreviewResp.value) {
    return { cls: "pill-warn", text: "预览待确认" };
  }
  if (activeModel.value?.is_repaired) {
    return { cls: "pill-ok", text: "已修复" };
  }
  if (inspectingHealth.value) {
    return { cls: "pill-neutral", text: "检查中…" };
  }
  if (meshHealth.value?.needs_repair) {
    return { cls: "pill-warn", text: "发现待修复问题" };
  }
  if (meshHealth.value) {
    return { cls: "pill-ok", text: "模型完整" };
  }
  return { cls: "pill-neutral", text: "待检查" };
});

const repairViewerMesh = computed<ScanPreviewMesh | null>(() => {
  const prev = repairPreviewResp.value?.preview;
  if (!prev) return null;
  return repairPreviewMode.value === "before" ? prev.before_preview_mesh : prev.preview_mesh;
});

const repairViewerBbox = computed<ScanModelBboxMm | null>(() => {
  const prev = repairPreviewResp.value?.preview;
  if (!prev) return null;
  return repairPreviewMode.value === "before" ? prev.before.bbox_mm : prev.after.bbox_mm;
});

const repairViewerFilledHoles = computed<ScanPreviewMesh | null>(() => {
  const prev = repairPreviewResp.value?.preview;
  if (!prev || repairPreviewMode.value !== "after") return null;
  return prev.highlight_overlays?.filled_holes_mesh ?? null;
});

const repairViewerRemovedFragments = computed<ScanPreviewMesh | null>(() => {
  const prev = repairPreviewResp.value?.preview;
  if (!prev) return null;
  return repairPreviewMode.value === "before"
    ? (prev.highlight_overlays?.before_removed_fragments_mesh ??
        prev.highlight_overlays?.removed_fragments_mesh ??
        null)
    : (prev.highlight_overlays?.removed_fragments_mesh ?? null);
});

const repairNeedsDownstreamWarning = computed<boolean>(() => {
  if (!repairPreviewResp.value) return false;
  return Boolean(
    repairPreviewResp.value.downstream_warning?.requires_redo ||
      hasSavedPose.value ||
      props.hasLayerPlan
  );
});

const repairDownstreamWarningText = computed<string>(() => {
  if (repairPreviewResp.value?.downstream_warning?.message) {
    return repairPreviewResp.value.downstream_warning.message;
  }
  if (hasSavedPose.value && props.hasLayerPlan) {
    return "当前任务已有摆正姿态和分层设计，确认应用修复后二者将失效，需要重新摆正并生成分层。";
  }
  if (hasSavedPose.value) {
    return "当前任务已有摆正姿态，确认应用修复后原有摆正将失效，需要重新摆正。";
  }
  if (props.hasLayerPlan) {
    return "当前任务已有分层设计，确认应用修复后原有分层将失效，需要重新生成分层。";
  }
  return "";
});

async function loadMeshHealthForModel(modelId: number): Promise<void> {
  inspectingHealth.value = true;
  meshHealth.value = null;
  try {
    const report = await inspectScanModelHealth(modelId);
    if (activeModel.value?.id === modelId) {
      meshHealth.value = report;
    }
  } catch {
    meshHealth.value = null;
  } finally {
    inspectingHealth.value = false;
  }
}

async function handlePreviewMeshRepair(): Promise<void> {
  if (!activeModel.value || props.isLocked || previewingRepair.value || applyingRepair.value) return;
  const modelId = activeModel.value.id;
  previewingRepair.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  repairPreviewInvalidatedHint.value = null;
  try {
    const clampedMaxEdges = Math.max(
      8,
      Math.min(512, Math.round(Number(repairOptions.value.max_hole_edges) || 256))
    );
    repairOptions.value.max_hole_edges = clampedMaxEdges;
    const submittedOptions: ScanRepairOptions = { ...repairOptions.value };
    const res = await runAsyncTask(
      {
        key: "scan:repair-preview",
        label: "正在生成网格修复预览（不改动原始文件）…",
        errorTitle: "生成修复预览失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        previewRepairScanModel({
          model_id: modelId,
          options: submittedOptions,
        })
    );
    if (!res) return;
    repairPreviewResp.value = res;
    repairPreviewOptionsSnapshot.value = { ...submittedOptions };
    repairPreviewInvalidatedHint.value = null;
    repairPreviewMode.value = "after";
    noticeMessage.value = "已生成修复预览（尚未保存），请核对修复前后尺寸、补洞与碎片清单后再确认应用。";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    previewingRepair.value = false;
  }
}

function handleDiscardRepairPreview(): void {
  if (applyingRepair.value) return;
  repairPreviewResp.value = null;
  repairPreviewOptionsSnapshot.value = null;
  repairPreviewInvalidatedHint.value = null;
  repairPreviewMode.value = "after";
  errorMessage.value = null;
  noticeMessage.value = "已放弃修复预览，当前仍使用原模型。";
}

async function handleApplyMeshRepair(): Promise<void> {
  if (
    !activeModel.value ||
    !repairPreviewResp.value ||
    !repairPreviewOptionsSnapshot.value ||
    props.isLocked ||
    applyingRepair.value
  ) {
    return;
  }
  if (!repairOptionsEqual(repairOptions.value, repairPreviewOptionsSnapshot.value)) {
    repairPreviewResp.value = null;
    repairPreviewOptionsSnapshot.value = null;
    repairPreviewInvalidatedHint.value =
      "修复选项已变更，原预览已作废，请重新点击「生成修复预览」确认后再应用。";
    return;
  }
  const modelId = activeModel.value.id;
  const lockedOptions: ScanRepairOptions = { ...repairPreviewOptionsSnapshot.value };
  applyingRepair.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:repair-apply",
        label: "正在保存修复版模型（原始扫描文件保持不变）…",
        errorTitle: "应用修复版模型失败",
        successToast: (r) => `已应用修复版模型（v${r.model.version_no}）`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        applyRepairScanModel({
          model_id: modelId,
          options: lockedOptions,
        })
    );
    if (!res) return;
    repairPreviewResp.value = null;
    repairPreviewOptionsSnapshot.value = null;
    repairPreviewInvalidatedHint.value = null;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    void loadMeshHealthForModel(res.model.id);
    if (res.downstream_invalidated?.had_layer_plan) {
      emit("layers-invalidated");
    }
    const delta = res.repair_report?.delta;
    const summaryBits: string[] = [];
    if (delta && delta.removed_fragment_count > 0) {
      summaryBits.push(`清理碎片 ${delta.removed_fragment_count} 处`);
    }
    if (delta && delta.filled_hole_count > 0) {
      summaryBits.push(
        `修补破洞 ${delta.filled_hole_count} 处（${delta.filled_hole_area_mm2.toFixed(1)} mm²）`
      );
    }
    const baseMsg = `已应用修复版模型（v${res.model.version_no}${summaryBits.length ? `：${summaryBits.join("、")}` : ""}），原始文件已完整保留。`;
    noticeMessage.value = res.downstream_invalidated?.requires_redo
      ? `${baseMsg} ${res.downstream_invalidated.message}`
      : baseMsg;
    emit("db-updated");
    emit("model-updated", res.model);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    applyingRepair.value = false;
  }
}

async function handleRevertMeshRepair(): Promise<void> {
  if (!activeModel.value || !activeModel.value.is_repaired || props.isLocked || revertingRepair.value) {
    return;
  }
  const modelId = activeModel.value.id;
  revertingRepair.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:repair-revert",
        label: "正在撤销修复并恢复原始扫描模型…",
        errorTitle: "撤销修复失败",
        successToast: (r) => `已恢复原始扫描模型（v${r.model.version_no}）`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () => revertScanModelRepair(modelId)
    );
    if (!res) return;
    repairPreviewResp.value = null;
    repairPreviewOptionsSnapshot.value = null;
    repairPreviewInvalidatedHint.value = null;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    void loadMeshHealthForModel(res.model.id);
    if (res.downstream_invalidated?.had_layer_plan) {
      emit("layers-invalidated");
    }
    const baseRevert = `已撤销修复，恢复为原始模型 ${res.model.source_filename}（v${res.model.version_no}）。`;
    noticeMessage.value =
      res.downstream_invalidated?.requires_redo && res.downstream_invalidated.message
        ? `${baseRevert} ${res.downstream_invalidated.message}`
        : baseRevert;
    emit("db-updated");
    emit("model-updated", res.model);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    revertingRepair.value = false;
  }
}

// Non-destructive pose state
const draftAngles = ref<[number, number, number]>([0, 0, 0]);
const suggestionPreview = ref<ScanModelPoseSuggestion | null>(null);
const suggestingPose = ref<boolean>(false);
const savingPose = ref<boolean>(false);
const resettingPose = ref<boolean>(false);
const threePointMode = ref<boolean>(false);
const threePointConfirming = ref<boolean>(false);
const threePointPreview = ref<{
  before: string;
  after: string;
} | null>(null);
const pickedPoints = ref<[number, number, number][]>([]);
const computingThreePoint = ref<boolean>(false);

function normalizeAngleTuple(raw: unknown): [number, number, number] {
  if (!Array.isArray(raw) || raw.length < 3) return [0, 0, 0];
  const clamp = (v: unknown) => {
    const n = Number(v);
    return Number.isFinite(n) ? Math.max(-3600, Math.min(3600, n)) : 0;
  };
  return [clamp(raw[0]), clamp(raw[1]), clamp(raw[2])];
}

function syncPoseStateFromModel(model: TaskScanModel | null): void {
  suggestionPreview.value = null;
  threePointMode.value = false;
  threePointConfirming.value = false;
  threePointPreview.value = null;
  pickedPoints.value = [];
  if (model && model.pose_source && model.pose_source !== "none") {
    draftAngles.value = normalizeAngleTuple([
      model.pose_rotation_x_deg,
      model.pose_rotation_y_deg,
      model.pose_rotation_z_deg,
    ]);
  } else {
    draftAngles.value = [0, 0, 0];
  }
}

const savedPoseAngles = computed<[number, number, number]>(() => {
  const m = activeModel.value;
  if (!m || !m.pose_source || m.pose_source === "none") return [0, 0, 0];
  return normalizeAngleTuple([
    m.pose_rotation_x_deg,
    m.pose_rotation_y_deg,
    m.pose_rotation_z_deg,
  ]);
});

const hasSavedPose = computed<boolean>(() => {
  const m = activeModel.value;
  return Boolean(m && m.pose_source && m.pose_source !== "none");
});

type ScanStepKey = "import" | "pose" | "layers";

interface ScanWorkflowStepItem {
  num: number;
  key: ScanStepKey;
  label: string;
  testId: string;
  title: string;
  statusText: string;
  done: boolean;
  current: boolean;
}

const activeScanStep = ref<ScanStepKey>("import");
const userPickedStep = ref<boolean>(false);

const stepImportDone = computed<boolean>(() => Boolean(activeModel.value));
const stepPoseDone = computed<boolean>(() => hasSavedPose.value);
const stepLayersDone = computed<boolean>(() => Boolean(props.hasLayerPlan));

const rawBboxDimsText = computed<string>(() => {
  const m = activeModel.value;
  if (!m) return "—";
  return `${m.length_x_mm.toFixed(1)} × ${m.width_y_mm.toFixed(1)} × ${m.height_z_mm.toFixed(1)} mm`;
});

const currentBboxDimsText = computed<string>(() => {
  const bb = displayedBboxMm.value;
  if (!bb) return "—";
  return `${bb.length_x_mm.toFixed(1)} × ${bb.width_y_mm.toFixed(1)} × ${bb.height_z_mm.toFixed(1)} mm`;
});

const scanWorkflowSteps = computed<ScanWorkflowStepItem[]>(() => [
  {
    num: 1,
    key: "import",
    label: "导入模型",
    testId: "scan-step-import",
    title: "导入扫描模型并核对毫米尺寸",
    statusText: activeModel.value ? activeModel.value.source_filename : "选择或拖入模型",
    done: stepImportDone.value,
    current: activeScanStep.value === "import",
  },
  {
    num: 2,
    key: "pose",
    label: "摆正",
    testId: "scan-step-pose",
    title: "放平底面并确认长宽高",
    statusText: hasSavedPose.value
      ? savedUprightDimsText.value
      : activeModel.value
        ? "待放平底面"
        : "等待导入模型",
    done: stepPoseDone.value,
    current: activeScanStep.value === "pose",
  },
  {
    num: 3,
    key: "layers",
    label: "生成分层",
    testId: "scan-step-layers",
    title: "按材料层厚与间隙生成随型内衬",
    statusText: stepLayersDone.value
      ? `已生成 · 间隙 ${Number(sliceGapMm.value) || 0} mm`
      : activeModel.value
        ? `预计 ${slicePredictedLayerCount.value} 层`
        : "等待导入模型",
    done: stepLayersDone.value,
    current: activeScanStep.value === "layers",
  },
]);

function selectScanStep(step: ScanStepKey): void {
  if (step !== "import" && hasUnconfirmedRepairPreview.value) {
    errorMessage.value = "当前修复预览尚未确认，不会进入摆正与分层；请先「确认应用修复」或「放弃预览」。";
    return;
  }
  userPickedStep.value = true;
  activeScanStep.value = step;
}

function syncDefaultScanStep(): void {
  if (userPickedStep.value) return;
  if (!activeModel.value) {
    activeScanStep.value = "import";
  } else if (!hasSavedPose.value) {
    activeScanStep.value = "pose";
  } else {
    activeScanStep.value = "layers";
  }
}

const poseSourceLabel = computed<string>(() => {
  const src = activeModel.value?.pose_source || "none";
  if (src === "auto") return "自动建议（已确认）";
  if (src === "manual") return "手动微调（已保存）";
  return "未摆正（原始导入方向）";
});

const savedPoseDisplayAngles = computed<string>(() => {
  const a = savedPoseAngles.value;
  return `X ${a[0].toFixed(1)}° / Y ${a[1].toFixed(1)}° / Z ${a[2].toFixed(1)}°`;
});

const suggestionLowConfidence = computed<boolean>(() => {
  const s = suggestionPreview.value;
  if (!s) return false;
  return s.confidence === "low" || s.is_squat_wide || s.requires_manual_confirmation;
});

const savedUprightDimsText = computed<string>(() => {
  const m = activeModel.value;
  if (!m || !hasSavedPose.value) return "未摆正";
  const d = effectiveModelDims(m);
  return `${d.length_x_mm.toFixed(1)} × ${d.width_y_mm.toFixed(1)} × ${d.height_z_mm.toFixed(1)} mm`;
});

const draftDeltaMatrix = computed(() =>
  computePoseDeltaMatrix(draftAngles.value, savedPoseAngles.value)
);

const isDraftDeltaIdentity = computed<boolean>(() => {
  const m = draftDeltaMatrix.value;
  return (
    Math.abs(m[0] - 1) < 1e-6 &&
    Math.abs(m[4] - 1) < 1e-6 &&
    Math.abs(m[8] - 1) < 1e-6 &&
    Math.abs(m[1]) < 1e-6 &&
    Math.abs(m[2]) < 1e-6 &&
    Math.abs(m[3]) < 1e-6 &&
    Math.abs(m[5]) < 1e-6 &&
    Math.abs(m[6]) < 1e-6 &&
    Math.abs(m[7]) < 1e-6
  );
});

const hasUnsavedDraft = computed<boolean>(() => {
  if (!activeModel.value || pendingInspect.value || suggestionPreview.value) return false;
  if (!isDraftDeltaIdentity.value) return true;
  const saved = savedPoseAngles.value;
  return (
    Math.abs(draftAngles.value[0] - saved[0]) > 0.05 ||
    Math.abs(draftAngles.value[1] - saved[1]) > 0.05 ||
    Math.abs(draftAngles.value[2] - saved[2]) > 0.05
  );
});

const displayedPreviewMesh = computed<ScanPreviewMesh | null>(() => {
  if (pendingInspect.value) {
    return pendingInspect.value.inspect.preview_mesh;
  }
  if (suggestionPreview.value) {
    return suggestionPreview.value.preview_mesh ?? activeInspect.value?.preview_mesh ?? null;
  }
  return activeInspect.value?.preview_mesh ?? null;
});

const viewerRotationDeg = computed<[number, number, number]>(() =>
  pendingInspect.value || suggestionPreview.value ? [0, 0, 0] : draftAngles.value
);
const viewerSavedRotationDeg = computed<[number, number, number]>(() =>
  pendingInspect.value || suggestionPreview.value ? [0, 0, 0] : savedPoseAngles.value
);

const displayedBboxMm = computed<ScanModelBboxMm | null>(() => {
  if (pendingInspect.value) {
    return pendingInspect.value.inspect.bbox_mm;
  }
  if (suggestionPreview.value) {
    return suggestionPreview.value.after_bbox_mm;
  }
  if (activeInspect.value) {
    if (!isDraftDeltaIdentity.value) {
      const rotated = computeRotatedPreviewBbox(
        activeInspect.value.preview_mesh,
        draftDeltaMatrix.value
      );
      if (rotated) return rotated;
    }
    return activeInspect.value.bbox_mm;
  }
  if (activeModel.value) {
    return effectiveModelBbox(activeModel.value);
  }
  return null;
});

function versionDimsText(model: TaskScanModel): string {
  const d = effectiveModelDims(model);
  return `${d.length_x_mm.toFixed(1)}×${d.width_y_mm.toFixed(1)}×${d.height_z_mm.toFixed(1)} mm`;
}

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
    syncDefaultScanStep();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loadingList.value = false;
  }
}

async function loadPreviewForModel(modelId: number): Promise<void> {
  loadingPreview.value = true;
  errorMessage.value = null;
  repairPreviewResp.value = null;
  try {
    const res = await loadScanModelPreview(modelId);
    if (res && res.model) {
      activeModel.value = res.model;
      activeInspect.value = res.inspect;
      syncPoseStateFromModel(res.model);
      void loadMeshHealthForModel(res.model.id);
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
    repairPreviewResp.value = null;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    void loadMeshHealthForModel(res.model.id);
    noticeMessage.value = `已存入任务：${res.model.source_filename}（v${res.model.version_no} · ${res.model.scanner_model} · ${res.model.length_x_mm.toFixed(1)} × ${res.model.width_y_mm.toFixed(1)} × ${res.model.height_z_mm.toFixed(1)} mm）。`;
    if (isWorkbench.value) {
      activeScanStep.value = "pose";
      userPickedStep.value = true;
    }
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
    repairPreviewResp.value = null;
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    void loadMeshHealthForModel(res.model.id);
    noticeMessage.value = `已一键导入合成瓶体演示模型：${res.model.source_filename}（预置 120.0 × 120.0 × 240.0 mm，实测包围盒 ${res.model.length_x_mm.toFixed(1)} × ${res.model.width_y_mm.toFixed(1)} × ${res.model.height_z_mm.toFixed(1)} mm，扫描仪 ${res.model.scanner_model}）。`;
    if (isWorkbench.value) {
      activeScanStep.value = "pose";
      userPickedStep.value = true;
    }
    emit("db-updated");
    emit("model-updated", res.model);
  } finally {
    importingDemo.value = false;
  }
}

function handleAngleInput(index: 0 | 1 | 2, event: Event): void {
  const raw = (event.target as HTMLInputElement).value;
  const val = raw.trim() === "" ? 0 : Number(raw);
  const next = [...draftAngles.value] as [number, number, number];
  next[index] = Number.isFinite(val) ? Math.max(-3600, Math.min(3600, val)) : 0;
  suggestionPreview.value = null;
  draftAngles.value = next;
}

function rotateAxis90(index: 0 | 1 | 2, direction: 1 | -1): void {
  const next = [...draftAngles.value] as [number, number, number];
  next[index] = Math.round((next[index] + direction * 90) * 100) / 100;
  suggestionPreview.value = null;
  draftAngles.value = next;
}

function handleDiscardDraft(): void {
  if (savingPose.value || resettingPose.value) return;
  suggestionPreview.value = null;
  threePointMode.value = false;
  threePointConfirming.value = false;
  threePointPreview.value = null;
  pickedPoints.value = [];
  draftAngles.value = [...savedPoseAngles.value] as [number, number, number];
  noticeMessage.value = "已取消未保存的模型姿态微调，预览恢复为数据库已保存姿态。";
  errorMessage.value = null;
}

function buildInspectDimsText(bb: ScanModelBboxMm | null | undefined): string {
  if (!bb) return "";
  return `${bb.length_x_mm.toFixed(1)} × ${bb.width_y_mm.toFixed(1)} × ${bb.height_z_mm.toFixed(1)} mm`;
}

async function handleSuggestAutoUpright(): Promise<void> {
  if (!activeModel.value || props.isLocked || suggestingPose.value) return;
  threePointMode.value = false;
  threePointConfirming.value = false;
  threePointPreview.value = null;
  pickedPoints.value = [];
  suggestingPose.value = true
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const modelId = activeModel.value.id;
    const res = await runAsyncTask(
      {
        key: "scan:suggest-pose",
        label: "正在分析主轴与底面平面，生成自动摆正建议预览（不写入数据库）…",
        errorTitle: "自动摆正建议生成失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () => suggestScanModelPose(modelId)
    );
    if (!res) return;
    suggestionPreview.value = res;
    draftAngles.value = normalizeAngleTuple(res.angles_deg);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    suggestingPose.value = false;
  }
}

function handleCancelSuggestion(): void {
  if (savingPose.value) return;
  suggestionPreview.value = null;
  draftAngles.value = [...savedPoseAngles.value] as [number, number, number];
  errorMessage.value = null;
  noticeMessage.value = "已取消自动摆正建议：未修改模型姿态，也未回填任务尺寸。";
}

async function handleConfirmSuggestion(): Promise<void> {
  if (!suggestionPreview.value || !activeModel.value || props.isLocked || savingPose.value) return;
  const suggestion = suggestionPreview.value;
  const modelId = activeModel.value.id;
  savingPose.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:save-pose",
        label: "正在确认自动摆正建议并回填任务尺寸（mm，Z 轴为高）…",
        errorTitle: "保存摆正姿态失败",
        successToast: (r) => {
          const dims = buildInspectDimsText(r.inspect?.bbox_mm);
          return `已确认自动摆正姿态${dims ? `（${dims}）` : ""}${r.dims_backfilled ? "并回填任务尺寸" : ""}`;
        },
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        saveScanModelPose({
          model_id: modelId,
          rotation_x_deg: suggestion.angles_deg[0],
          rotation_y_deg: suggestion.angles_deg[1],
          rotation_z_deg: suggestion.angles_deg[2],
          source: "auto",
          backfill_task_dims: true,
        })
    );
    if (!res) return;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    const dimsText = buildInspectDimsText(res.inspect?.bbox_mm);
    const backfillText = res.dims_backfilled
      ? "；摆正后尺寸已回填任务（长 × 宽 × 高，mm）"
      : "；未回填任务尺寸";
    noticeMessage.value = `已确认自动摆正姿态（来源：自动建议${suggestion.is_squat_wide ? " / 矮宽器物人工确认" : ""}）${dimsText ? `：${dimsText}` : ""}${backfillText}。`;
    emit("db-updated");
    emit("model-updated", res.model);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    savingPose.value = false;
  }
}

async function handleSaveManualPose(): Promise<void> {
  if (!activeModel.value || props.isLocked || savingPose.value) return;
  const modelId = activeModel.value.id;
  const angles = normalizeAngleTuple(draftAngles.value);
  savingPose.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:save-pose",
        label: "正在保存手动模型姿态并回填任务尺寸（mm，Z 轴为高）…",
        errorTitle: "保存手动姿态失败",
        successToast: (r) => {
          const dims = buildInspectDimsText(r.inspect?.bbox_mm);
          return `已保存手动姿态${dims ? `（${dims}）` : ""}${r.dims_backfilled ? "并回填任务尺寸" : ""}`;
        },
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        saveScanModelPose({
          model_id: modelId,
          rotation_x_deg: angles[0],
          rotation_y_deg: angles[1],
          rotation_z_deg: angles[2],
          source: "manual",
          backfill_task_dims: true,
        })
    );
    if (!res) return;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    const dimsText = buildInspectDimsText(res.inspect?.bbox_mm);
    const backfillText = res.dims_backfilled
      ? "；摆正后尺寸已回填任务（长 × 宽 × 高，mm）"
      : "；未回填任务尺寸";
    noticeMessage.value = `已保存手动姿态（来源：手动微调）${dimsText ? `：${dimsText}` : ""}${backfillText}。`;
    emit("db-updated");
    emit("model-updated", res.model);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    savingPose.value = false;
  }
}

async function handleResetPose(): Promise<void> {
  if (!activeModel.value || props.isLocked || resettingPose.value) return;
  const modelId = activeModel.value.id;
  const originalDimsText = buildInspectDimsText({
    min_x_mm: activeModel.value.bbox_min_x_mm,
    min_y_mm: activeModel.value.bbox_min_y_mm,
    min_z_mm: activeModel.value.bbox_min_z_mm,
    max_x_mm: activeModel.value.bbox_max_x_mm,
    max_y_mm: activeModel.value.bbox_max_y_mm,
    max_z_mm: activeModel.value.bbox_max_z_mm,
    length_x_mm: activeModel.value.length_x_mm,
    width_y_mm: activeModel.value.width_y_mm,
    height_z_mm: activeModel.value.height_z_mm,
  });
  resettingPose.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:reset-pose",
        label: "正在重置模型姿态并恢复原始导入方向…",
        errorTitle: "重置姿态失败",
        successToast: (r) =>
          `已重置姿态为原始导入方向${r.dims_restored ? "，并恢复任务原始尺寸" : ""}`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () => resetScanModelPose(modelId)
    );
    if (!res) return;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    noticeMessage.value = `已重置姿态为原始导入方向（角度清零，摆正记录已清除），包围盒恢复为 ${originalDimsText}${
      res.dims_restored ? "；任务尺寸已恢复为导入原始包围盒尺寸" : ""
    }。`;
    emit("db-updated");
    emit("model-updated", res.model);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    resettingPose.value = false;
  }
}

function beginThreePointMode(): void {
  suggestionPreview.value = null;
  draftAngles.value = [...savedPoseAngles.value] as [number, number, number];
  pickedPoints.value = [];
  threePointConfirming.value = false;
  threePointPreview.value = null;
  threePointMode.value = true;
  errorMessage.value = null;
  noticeMessage.value = "请在底面点三个点，选满后先看摆正效果，确认后才保存。";
}

function formatBboxText(box: { length_x_mm: number; width_y_mm: number; height_z_mm: number } | null | undefined): string {
  if (!box) return "尺寸未知";
  return `${box.length_x_mm.toFixed(1)} × ${box.width_y_mm.toFixed(1)} × ${box.height_z_mm.toFixed(1)} mm`;
}

function handleToggleThreePointMode(): void {
  if (props.isLocked || savingPose.value || resettingPose.value || suggestingPose.value || computingThreePoint.value) {
    return;
  }
  if (threePointMode.value) {
    handleCancelThreePoint();
    return;
  }
  beginThreePointMode();
}

function handleStartThreePointFromSuggestion(): void {
  if (props.isLocked || savingPose.value || resettingPose.value || computingThreePoint.value) return;
  beginThreePointMode();
}

function restoreDraftAngles(): void {
  draftAngles.value = [...savedPoseAngles.value] as [number, number, number];
}

function handleCancelThreePoint(): void {
  if (computingThreePoint.value) return;
  threePointMode.value = false;
  threePointConfirming.value = false;
  threePointPreview.value = null;
  pickedPoints.value = [];
  restoreDraftAngles();
  errorMessage.value = null;
  noticeMessage.value = "已取消选点，模型姿态没有改动。";
}

function handleClearPicks(): void {
  if (computingThreePoint.value) return;
  threePointConfirming.value = false;
  threePointPreview.value = null;
  pickedPoints.value = [];
  restoreDraftAngles();
}

function handleUndoPick(): void {
  if (computingThreePoint.value || pickedPoints.value.length === 0) return;
  if (threePointConfirming.value) {
    threePointConfirming.value = false;
    threePointPreview.value = null;
    restoreDraftAngles();
  }
  pickedPoints.value = pickedPoints.value.slice(0, -1);
}

function handleReselectThreePoint(): void {
  if (computingThreePoint.value) return;
  threePointConfirming.value = false;
  threePointPreview.value = null;
  pickedPoints.value = [];
  restoreDraftAngles();
  threePointMode.value = true;
  noticeMessage.value = "已清空选点，可以重新点底面。";
}

function handleViewerPick(point: [number, number, number]): void {
  if (!threePointMode.value || threePointConfirming.value || computingThreePoint.value || savingPose.value) return;
  if (pickedPoints.value.length >= 3) return;
  pickedPoints.value = [...pickedPoints.value, point];
  if (pickedPoints.value.length === 3) {
    void previewThreePointPose();
  }
}

async function previewThreePointPose(): Promise<void> {
  if (!activeModel.value || props.isLocked || computingThreePoint.value) return;
  if (pickedPoints.value.length !== 3) return;
  const modelId = activeModel.value.id;
  const before = formatBboxText(effectiveModelDims(activeModel.value));
  const pts = pickedPoints.value.map((p) => [p[0], p[1], p[2]] as [number, number, number]);
  computingThreePoint.value = true;
  errorMessage.value = null;
  try {
    const res = await applyScanModelThreePointPose({
      model_id: modelId,
      points_mm: pts,
      backfill_task_dims: false,
      commit: false,
    });
    const angles = normalizeAngleTuple(res.angles_deg);
    draftAngles.value = angles;
    threePointPreview.value = {
      before,
      after: formatBboxText(res.after_bbox_mm),
    };
    threePointConfirming.value = true;
    noticeMessage.value = "三个点已选好，请看摆正前后的尺寸，确认后才保存。";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
    threePointConfirming.value = false;
    threePointPreview.value = null;
    restoreDraftAngles();
  } finally {
    computingThreePoint.value = false;
  }
}

async function handleComputeThreePointPose(): Promise<void> {
  if (!activeModel.value || props.isLocked || computingThreePoint.value) return;
  if (pickedPoints.value.length !== 3) {
    errorMessage.value = "请先在模型底面点选 3 个不共线的点。";
    return;
  }
  const modelId = activeModel.value.id;
  const pts = pickedPoints.value.map((p) => [p[0], p[1], p[2]] as [number, number, number]);
  computingThreePoint.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await runAsyncTask(
      {
        key: "scan:three-point-pose",
        label: "正在按三点拟合底面平面法线并扶正到水平（Z 轴为高，mm）…",
        errorTitle: "三点定底面扶正失败",
        successToast: (r) => {
          const dims = buildInspectDimsText(r.inspect?.bbox_mm);
          return `已按三点定底面扶正${dims ? `（${dims}）` : ""}${r.dims_backfilled ? "并回填任务尺寸" : ""}`;
        },
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      () =>
        applyScanModelThreePointPose({
          model_id: modelId,
          points_mm: pts,
          backfill_task_dims: true,
          commit: true,
        })
    );
    if (!res) return;
    activeModel.value = res.model;
    activeInspect.value = res.inspect;
    syncPoseStateFromModel(res.model);
    threePointMode.value = false;
    pickedPoints.value = [];
    models.value = await listTaskScanModels(props.taskId);
    const dimsText = buildInspectDimsText(res.inspect?.bbox_mm);
    const angles = res.angles_deg || [0, 0, 0];
    const normal = res.plane_normal_current || [0, 0, -1];
    const backfillText = res.dims_backfilled
      ? "；摆正后尺寸已回填任务（长 × 宽 × 高，mm）"
      : "；未回填任务尺寸";
    noticeMessage.value = `已按三点定底面扶正（平面法线 [${normal
      .map((v) => Number(v).toFixed(2))
      .join(", ")}] → 水平底面向下；姿态 X ${angles[0].toFixed(1)}° / Y ${angles[1].toFixed(
      1
    )}° / Z ${angles[2].toFixed(1)}°）：${dimsText}${backfillText}。`;
    emit("db-updated");
    emit("model-updated", res.model);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    computingThreePoint.value = false;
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
  if (hasRepairedChildren(model)) {
    errorMessage.value =
      "该原始模型存在已修复子版本，为保证可撤销恢复原始版，禁止删除原始模型；请先撤销或删除对应的修复版后再试。";
    return;
  }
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
    suggestionPreview.value = null;
    repairPreviewResp.value = null;
    meshHealth.value = null;
    errorMessage.value = null;
    noticeMessage.value = null;
    userPickedStep.value = false;
    syncSliceDefaults();
    void loadModelsAndActivePreview();
  }
);

async function loadWatchStatus(): Promise<void> {
  try {
    const cfg = await getScanWatchConfig();
    if (!cfg || !cfg.enabled) {
      watchStatusLine.value = "文件夹监听未开启。";
      return;
    }
    const recent = cfg.last_detected_filename ? `，最近看到 ${cfg.last_detected_filename}` : "";
    watchStatusLine.value = cfg.is_running
      ? `正在监听文件夹里的新模型${recent}。`
      : "已记下监听文件夹，当前没有在监听。";
  } catch {
    watchStatusLine.value = "暂时读不到文件夹监听状态。";
  }
}

onMounted(() => {
  void loadScannerProfiles()
    .then(() => loadSliceMaterials())
    .then(() => loadModelsAndActivePreview())
    .then(() => loadWatchStatus());
});
</script>

<template>
  <div class="scan-panel" :class="{ 'is-workbench': isWorkbench }" data-testid="task-scan-panel">
    <!-- Top 3-Step Focused Stepper (Workbench Mode) -->
    <div v-if="isWorkbench" class="scan-stepper-bar">
      <ol class="scan-stepper" data-testid="scan-step-bar" aria-label="三维扫描流程步骤">
        <li
          v-for="(step, idx) in scanWorkflowSteps"
          :key="step.key"
          :data-testid="step.testId"
          class="scan-stepper-item"
          :class="{ done: step.done, current: step.current }"
        >
          <button
            type="button"
            class="scan-stepper-btn"
            :class="{ active: step.current, done: step.done }"
            :title="step.title"
            :aria-current="step.current ? 'step' : undefined"
            @click="selectScanStep(step.key)"
          >
            <span class="step-badge" aria-hidden="true">
              <svg v-if="step.done && !step.current" width="13" height="13" viewBox="0 0 16 16" fill="none">
                <path d="M3.5 8.5L6.5 11.5L12.5 4.5" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
              </svg>
              <template v-else>{{ step.num }}</template>
            </span>
            <span class="step-text">
              <strong>{{ step.label }}</strong>
              <small>{{ step.statusText }}</small>
            </span>
          </button>
          <span
            v-if="idx < scanWorkflowSteps.length - 1"
            class="step-connector"
            :class="{ filled: step.done }"
            aria-hidden="true"
          ></span>
        </li>
      </ol>

      <div v-if="activeModel && !pendingInspect" class="active-model-pill" data-testid="scan-model-meta">
        <span class="model-pill-name" :title="activeModel.source_filename">
          {{ activeModel.source_filename }}
        </span>
        <span class="model-pill-sep">·</span>
        <span>v{{ activeModel.version_no }}</span>
        <span class="model-pill-sep">·</span>
        <span>{{ activeModel.scanner_model }}</span>
        <span class="model-pill-sep">·</span>
        <span data-testid="scan-meta-pose-source">{{ poseSourceLabel }}</span>
        <span class="sr-only" data-testid="scan-meta-pose-angles">{{ savedPoseDisplayAngles }}</span>
        <span class="sr-only" data-testid="scan-meta-upright-dims">{{ savedUprightDimsText }}</span>
        <span class="sr-only" data-testid="scan-meta-pose-confirmed">{{ activeModel.pose_confirmed_at || "未确认" }}</span>
      </div>
    </div>

    <!-- Global feedback banners (always visible in active step) -->
    <div v-if="errorMessage || noticeMessage || isLocked" class="scan-feedback-stack">
      <div v-if="isLocked" class="banner banner-neutral">
        当前任务已定稿锁定，仅可查看已存档模型；如需修改请先新建版本。
      </div>
      <div v-if="errorMessage" class="banner banner-err" data-testid="scan-error-banner">
        <span>{{ errorMessage }}</span>
        <button type="button" class="banner-close" aria-label="关闭提示" @click="errorMessage = null">×</button>
      </div>
      <div
        v-if="noticeMessage"
        :class="['banner', noticeTone === 'warn' ? 'banner-warn' : 'banner-ok']"
        :data-tone="noticeTone"
        data-testid="scan-notice-banner"
      >
        <span>{{ noticeMessage }}</span>
        <button type="button" class="banner-close" aria-label="关闭提示" @click="noticeMessage = null">×</button>
      </div>
    </div>

    <div class="scan-stage-body" :class="{ 'is-pose-step': isWorkbench && activeScanStep === 'pose' }">
      <!-- STEP 1: IMPORT MODEL -->
      <section
        v-show="!isWorkbench || activeScanStep === 'import'"
        class="scan-step-pane scan-import-pane"
        data-testid="scan-step-card-import"
      >
        <div class="import-layout">
          <div class="import-main capture-panel">
            <div class="capture-panel-head">
              <div>
                <h3>1. 导入模型</h3>
                <p class="capture-lead">选择扫描导出的 STL、OBJ 或 PLY 文件，自动核对毫米尺寸。</p>
              </div>
              <span :class="activeModel ? 'pill-ok' : 'pill-warn'">{{ activeModel ? "已导入" : "未导入" }}</span>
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
                <span>✓ 尺寸单位正常（mm）</span>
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

            <!-- Empty / Ready Import Dropzone (Workbench) or Compact Buttons (Drawer) -->
            <template v-else>
              <div v-if="isWorkbench && !activeModel" class="import-dropzone">
                <div class="dropzone-icon" aria-hidden="true">
                  <svg width="40" height="40" viewBox="0 0 24 24" fill="none">
                    <path d="M12 2.5L20.5 7.25V16.75L12 21.5L3.5 16.75V7.25L12 2.5Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
                    <path d="M12 21.5V12M12 12L20.5 7.25M12 12L3.5 7.25" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" />
                  </svg>
                </div>
                <h4>导入三维扫描模型开始取型</h4>
                <p>支持 Revo Scan 等扫描仪导出的 STL / OBJ / PLY 网格模型，导入后自动进入摆正。</p>
                <div class="dropzone-actions">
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
                    class="btn btn-secondary"
                    :loading="importingDemo"
                    loading-text="生成导入中…"
                    :disabled="isLocked || inspectingFile || importingFile"
                    @click="handleImportDemoBottle"
                  >
                    一键导入演示瓶体 STL (120×120×240 mm)
                  </ActionButton>
                </div>
              </div>

              <div v-else-if="isWorkbench && activeModel" class="loaded-model-card">
                <div class="loaded-model-head">
                  <div>
                    <div class="loaded-model-title">{{ activeModel.source_filename }}</div>
                    <div class="loaded-model-sub">
                      v{{ activeModel.version_no }} · {{ activeModel.file_format.toUpperCase() }} ·
                      {{ formatScanBytes(activeModel.file_size_bytes) }} ·
                      {{ activeModel.vertex_count.toLocaleString() }} 顶点 / {{ activeModel.face_count.toLocaleString() }} 面
                    </div>
                  </div>
                  <span :class="hasSavedPose ? 'pill-ok' : 'pill-neutral'">{{ poseSourceLabel }}</span>
                </div>

                <div class="loaded-metrics-row">
                  <div class="loaded-metric">
                    <span>原始尺寸（mm）</span>
                    <strong>{{ rawBboxDimsText }}</strong>
                  </div>
                  <div class="loaded-metric">
                    <span>摆正后尺寸（mm）</span>
                    <strong :class="{ accent: hasSavedPose }">{{ savedUprightDimsText }}</strong>
                  </div>
                  <div class="loaded-metric">
                    <span>单位换算</span>
                    <strong>{{ activeModel.unit_note }}</strong>
                  </div>
                </div>

                <div class="loaded-model-actions">
                  <ActionButton
                    type="button"
                    class="btn btn-secondary"
                    :loading="inspectingFile"
                    loading-text="解析中…"
                    :disabled="isLocked || importingFile || importingDemo"
                    @click="handlePickAndInspectFile"
                  >
                    导入 STL / OBJ / PLY
                  </ActionButton>
                  <ActionButton
                    type="button"
                    class="btn btn-subtle"
                    :loading="importingDemo"
                    loading-text="生成导入中…"
                    :disabled="isLocked || inspectingFile || importingFile"
                    @click="handleImportDemoBottle"
                  >
                    一键导入演示瓶体 STL (120×120×240 mm)
                  </ActionButton>
                  <button
                    type="button"
                    class="btn btn-primary ml-auto"
                    data-testid="scan-next-to-pose-btn"
                    :disabled="hasUnconfirmedRepairPreview"
                    @click="selectScanStep('pose')"
                  >
                    下一步：摆正模型 →
                  </button>
                </div>
              </div>

              <!-- Compact drawer import actions -->
              <div v-else class="compact-import-actions">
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
                  class="btn btn-secondary"
                  :loading="importingDemo"
                  loading-text="生成导入中…"
                  :disabled="isLocked || inspectingFile || importingFile"
                  @click="handleImportDemoBottle"
                >
                  一键导入演示瓶体 STL (120×120×240 mm)
                </ActionButton>
              </div>

              <!-- Mesh Repair Sub-Section inside Step 1 Import Card (non-destructive two-stage) -->
              <section
                v-if="activeModel"
                class="repair-section"
                data-testid="scan-repair-section"
              >
                <div class="capture-panel-head">
                  <div>
                    <h4 class="repair-title">网格修复</h4>
                    <p class="capture-lead">
                      清理破洞、浮空碎片与表面朝向问题；原始扫描文件永不改写，先看预览再确认应用。
                    </p>
                  </div>
                  <span :class="repairStatusPill.cls" data-testid="scan-repair-status-pill">
                    {{ repairStatusPill.text }}
                  </span>
                </div>

                <!-- Health summary badges -->
                <div v-if="meshHealth" class="repair-health-row" data-testid="scan-repair-health">
                  <span
                    v-for="(item, idx) in meshHealth.summary_items"
                    :key="idx"
                    :class="meshHealth.needs_repair ? 'pill-warn' : 'pill-ok'"
                  >
                    {{ item }}
                  </span>
                </div>

                <!-- Applied repair summary bar + undo -->
                <div
                  v-if="activeModel.is_repaired && !repairPreviewResp"
                  class="repair-applied-bar"
                  data-testid="scan-repair-applied-bar"
                >
                  <div class="repair-applied-text">
                    <strong>当前为已修复版本（v{{ activeModel.version_no }}）</strong>
                    <span v-if="activeModelRepairSummary">
                      · 清理碎片 {{ activeModelRepairSummary.removed_fragment_count }} 处 ·
                      修补破洞 {{ activeModelRepairSummary.filled_hole_count }} 处（{{ activeModelRepairSummary.filled_hole_area_mm2.toFixed(1) }} mm²）·
                      {{ activeModelRepairSummary.is_watertight ? "表面已封闭" : "仍有未封闭口" }}
                    </span>
                  </div>
                  <ActionButton
                    type="button"
                    class="btn btn-subtle"
                    data-testid="scan-repair-revert-btn"
                    :loading="revertingRepair"
                    loading-text="恢复中…"
                    :disabled="isLocked || previewingRepair || applyingRepair"
                    @click="handleRevertMeshRepair"
                  >
                    撤销修复，恢复原始版
                  </ActionButton>
                </div>

                <!-- Repair options -->
                <div class="repair-options-grid" data-testid="scan-repair-options">
                  <label class="repair-check">
                    <input
                      v-model="repairOptions.remove_duplicates_and_degenerates"
                      type="checkbox"
                      :disabled="isLocked || previewingRepair || applyingRepair"
                    />
                    <span>清理重叠与无效面</span>
                  </label>
                  <label class="repair-check">
                    <input
                      v-model="repairOptions.remove_floating_fragments"
                      type="checkbox"
                      :disabled="isLocked || previewingRepair || applyingRepair"
                    />
                    <span>清理浮空碎片（保护分体部件）</span>
                  </label>
                  <label class="repair-check">
                    <input
                      v-model="repairOptions.fix_normals"
                      type="checkbox"
                      :disabled="isLocked || previewingRepair || applyingRepair"
                    />
                    <span>统一表面朝向</span>
                  </label>
                  <label class="repair-check">
                    <input
                      v-model="repairOptions.fill_holes"
                      type="checkbox"
                      :disabled="isLocked || previewingRepair || applyingRepair"
                    />
                    <span>自动修补破洞</span>
                  </label>
                  <label class="repair-check">
                    <input
                      v-model="repairOptions.fill_open_mouth"
                      type="checkbox"
                      data-testid="scan-repair-fill-mouth-checkbox"
                      :disabled="isLocked || previewingRepair || applyingRepair || !repairOptions.fill_holes"
                    />
                    <span>封闭开放器口（如碗口/瓶口，默认不封）</span>
                  </label>
                  <label class="repair-limit-field">
                    <span class="capture-field">破洞边数上限</span>
                    <div class="unit-input">
                      <input
                        v-model.number="repairOptions.max_hole_edges"
                        type="number"
                        min="8"
                        max="512"
                        step="8"
                        data-testid="scan-repair-max-edges-input"
                        :disabled="isLocked || previewingRepair || applyingRepair || !repairOptions.fill_holes"
                      />
                      <span class="unit-suffix">边</span>
                    </div>
                  </label>
                </div>

                <div class="btn-row">
                  <ActionButton
                    type="button"
                    class="btn btn-secondary"
                    data-testid="scan-repair-preview-btn"
                    :loading="previewingRepair"
                    loading-text="生成预览中…"
                    :disabled="isLocked || applyingRepair || revertingRepair || inspectingFile || importingFile"
                    @click="handlePreviewMeshRepair"
                  >
                    {{ repairPreviewResp ? "重新生成修复预览" : "生成修复预览" }}
                  </ActionButton>
                </div>

                <!-- Explicit hint when option change invalidated previous preview -->
                <div
                  v-if="repairPreviewInvalidatedHint && !repairPreviewResp"
                  class="repair-warn-box"
                  data-testid="scan-repair-invalidated-hint"
                >
                  {{ repairPreviewInvalidatedHint }}
                </div>

                <!-- Stage A Preview Comparison Panel -->
                <div
                  v-if="repairPreviewResp"
                  class="repair-preview-panel"
                  data-testid="scan-repair-preview"
                >
                  <div class="repair-preview-head">
                    <strong>修复效果对比预览（未确认不生效）</strong>
                    <div class="segmented segmented-2 repair-view-toggle">
                      <button
                        type="button"
                        :class="['seg-btn', { active: repairPreviewMode === 'before' }]"
                        data-testid="scan-repair-view-before"
                        @click="repairPreviewMode = 'before'"
                      >
                        修复前
                      </button>
                      <button
                        type="button"
                        :class="['seg-btn', { active: repairPreviewMode === 'after' }]"
                        data-testid="scan-repair-view-after"
                        @click="repairPreviewMode = 'after'"
                      >
                        修复后（高亮改动）
                      </button>
                    </div>
                  </div>

                  <!-- 3D Before / After Viewer with Highlight Overlays -->
                  <div class="repair-3d-stage" data-testid="scan-repair-3d-viewer">
                    <ScanModel3DViewer
                      :preview-mesh="repairViewerMesh"
                      :bbox-mm="repairViewerBbox"
                      :model-label="repairPreviewMode === 'before' ? '修复前（原始）' : '修复后预览'"
                      :filled-holes-mesh="repairViewerFilledHoles"
                      :removed-fragments-mesh="repairViewerRemovedFragments"
                    />
                  </div>

                  <!-- Before vs After Quantified Comparison Table (mm) -->
                  <table class="compare-table repair-compare-table" data-testid="scan-repair-compare-table">
                    <thead>
                      <tr>
                        <th>检查项</th>
                        <th>修复前</th>
                        <th>修复后</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>顶点数 / 三角面数</td>
                        <td class="num-cell">
                          {{ repairPreviewResp.preview.before.vertex_count.toLocaleString() }} /
                          {{ repairPreviewResp.preview.before.face_count.toLocaleString() }}
                        </td>
                        <td class="num-cell">
                          {{ repairPreviewResp.preview.after.vertex_count.toLocaleString() }} /
                          {{ repairPreviewResp.preview.after.face_count.toLocaleString() }}
                        </td>
                      </tr>
                      <tr>
                        <td>外轮廓尺寸（mm）</td>
                        <td class="num-cell">
                          {{ repairPreviewResp.preview.before.bbox_mm.length_x_mm.toFixed(1) }} ×
                          {{ repairPreviewResp.preview.before.bbox_mm.width_y_mm.toFixed(1) }} ×
                          {{ repairPreviewResp.preview.before.bbox_mm.height_z_mm.toFixed(1) }}
                        </td>
                        <td class="num-cell">
                          {{ repairPreviewResp.preview.after.bbox_mm.length_x_mm.toFixed(1) }} ×
                          {{ repairPreviewResp.preview.after.bbox_mm.width_y_mm.toFixed(1) }} ×
                          {{ repairPreviewResp.preview.after.bbox_mm.height_z_mm.toFixed(1) }}
                        </td>
                      </tr>
                      <tr>
                        <td>模型封闭状态（水密性）</td>
                        <td class="num-cell">
                          <span :class="repairPreviewResp.preview.before.is_watertight ? 'pill-ok' : 'pill-warn'">
                            {{ repairPreviewResp.preview.before.is_watertight ? "已封闭" : "未封闭" }}
                          </span>
                        </td>
                        <td class="num-cell">
                          <span :class="repairPreviewResp.preview.after.is_watertight ? 'pill-ok' : 'pill-warn'">
                            {{ repairPreviewResp.preview.after.is_watertight ? "已封闭" : "未封闭" }}
                          </span>
                        </td>
                      </tr>
                      <tr>
                        <td>清理浮空碎片</td>
                        <td class="num-cell">—</td>
                        <td class="num-cell" data-testid="scan-repair-removed-frags">
                          {{ repairPreviewResp.preview.delta.removed_fragment_count }} 处（{{ repairPreviewResp.preview.delta.removed_fragment_faces }} 面）
                        </td>
                      </tr>
                      <tr>
                        <td>修补破洞数与面积</td>
                        <td class="num-cell">—</td>
                        <td class="num-cell" data-testid="scan-repair-filled-holes">
                          {{ repairPreviewResp.preview.delta.filled_hole_count }} 处 ·
                          {{ repairPreviewResp.preview.delta.filled_hole_area_mm2.toFixed(1) }} mm²
                        </td>
                      </tr>
                    </tbody>
                  </table>

                  <!-- Kept / Removed Component Report -->
                  <div
                    v-if="repairPreviewResp.preview.components.length > 1"
                    class="repair-detail-block"
                    data-testid="scan-repair-components"
                  >
                    <div class="repair-detail-title">
                      部件保留与清理清单（共 {{ repairPreviewResp.preview.components.length }} 块）
                    </div>
                    <ul class="repair-detail-list">
                      <li v-for="comp in repairPreviewResp.preview.components" :key="comp.index">
                        <span
                          :class="
                            comp.action === 'removed'
                              ? 'pill-err'
                              : comp.role === 'preserved_part'
                                ? 'pill-ok'
                                : 'pill-neutral'
                          "
                        >
                          {{
                            comp.action === "removed"
                              ? "已清理"
                              : comp.role === "preserved_part"
                                ? "已保护保留"
                                : "主体"
                          }}
                        </span>
                        <span class="detail-text">
                          部件 {{ comp.index }}（{{ comp.face_count }} 面，最大边 {{ comp.bbox_max_dim_mm.toFixed(1) }} mm）：{{ comp.reason }}
                        </span>
                      </li>
                    </ul>
                  </div>

                  <!-- Holes Filled / Skipped Report -->
                  <div
                    v-if="repairPreviewResp.preview.holes.length > 0"
                    class="repair-detail-block"
                    data-testid="scan-repair-holes"
                  >
                    <div class="repair-detail-title">
                      破洞处理清单（已修补 {{ repairPreviewResp.preview.delta.filled_hole_count }} 处 / 跳过 {{ repairPreviewResp.preview.delta.skipped_hole_count }} 处）
                    </div>
                    <ul class="repair-detail-list">
                      <li v-for="(hole, hIdx) in repairPreviewResp.preview.holes" :key="hole.index ?? hIdx">
                        <span :class="hole.status === 'filled' ? 'pill-ok' : 'pill-warn'">
                          {{ hole.status === "filled" ? "已修补" : "已跳过" }}
                        </span>
                        <span class="detail-text">
                          {{ hole.reason }}
                        </span>
                      </li>
                    </ul>
                  </div>

                  <!-- Warnings -->
                  <div
                    v-if="repairPreviewResp.preview.warnings.length > 0"
                    class="repair-warn-box"
                    data-testid="scan-repair-warnings"
                  >
                    <p v-for="(w, wIdx) in repairPreviewResp.preview.warnings" :key="wIdx">{{ w }}</p>
                  </div>

                  <!-- Downstream Invalidation Warning -->
                  <div
                    v-if="repairNeedsDownstreamWarning"
                    class="repair-downstream-warn"
                    data-testid="scan-repair-downstream-warn"
                  >
                    <strong>下游重做提醒：</strong>{{ repairDownstreamWarningText }}
                  </div>

                  <p class="repair-unconfirmed-hint" data-testid="scan-repair-unconfirmed-hint">
                    提示：当前预览未确认前不会进入摆正与分层；确认后将保存为新的修复版记录，可随时撤销恢复原始版。
                  </p>

                  <div class="btn-row">
                    <ActionButton
                      type="button"
                      class="btn btn-primary"
                      data-testid="scan-repair-apply-btn"
                      :loading="applyingRepair"
                      loading-text="应用保存中…"
                      :disabled="isLocked || previewingRepair"
                      @click="handleApplyMeshRepair"
                    >
                      确认应用修复
                    </ActionButton>
                    <button
                      type="button"
                      class="btn btn-subtle"
                      data-testid="scan-repair-discard-btn"
                      :disabled="applyingRepair"
                      @click="handleDiscardRepairPreview"
                    >
                      放弃预览
                    </button>
                  </div>
                </div>
              </section>
            </template>
          </div>

          <!-- Right Sidebar in Import Step (Equipment, Watch Status, Versions) -->
          <aside class="import-aside">
            <div class="capture-panel compact-card">
              <div class="aside-card-title">扫描仪与监听</div>
              <label class="inline-form-row" for="scan-scanner-select">
                <span class="capture-field">扫描仪</span>
                <select
                  id="scan-scanner-select"
                  v-model="scannerModelInput"
                  class="capture-select"
                  data-testid="scan-scanner-select"
                  :disabled="isLocked"
                >
                  <option v-for="name in scannerModelChoices" :key="name" :value="name">
                    {{ name }}
                  </option>
                </select>
              </label>
              <div class="watch-status-row" data-testid="scan-import-watch-status">
                <span class="watch-dot" :class="{ on: watchStatusLine.includes('正在监听') }"></span>
                <span>{{ watchStatusLine }}</span>
              </div>
            </div>

            <div v-if="models.length > 0" class="capture-panel compact-card">
              <div class="aside-card-title">已存模型版本（{{ models.length }}）</div>
              <div class="versions-list">
                <div
                  v-for="item in models"
                  :key="item.id"
                  :class="['version-row', { active: activeModel?.id === item.id }]"
                >
                  <button type="button" class="version-select" @click="handleSwitchVersion(item)">
                    <span class="ver-tag">v{{ item.version_no }}</span>
                    <span class="ver-name">{{ item.source_filename }}</span>
                    <span class="ver-dims">{{ versionDimsText(item) }}</span>
                    <span v-if="item.is_active" class="ver-active-dot">当前</span>
                  </button>
                  <button
                    v-if="!isLocked"
                    type="button"
                    class="ver-del-btn"
                    :data-testid="`scan-version-del-${item.id}`"
                    :disabled="deletingId === item.id || hasRepairedChildren(item)"
                    :title="
                      hasRepairedChildren(item)
                        ? '存在修复版子版本，禁止删除原始模型（请先删除修复版）'
                        : '删除此版本'
                    "
                    @click="handleDeleteModel(item)"
                  >
                    {{ hasRepairedChildren(item) ? "原始留底" : "删除" }}
                  </button>
                </div>
              </div>
            </div>
          </aside>
        </div>
      </section>

      <!-- STEP 2: POSE / ORIENTATION -->
      <section
        v-show="!isWorkbench || activeScanStep === 'pose'"
        class="scan-step-pane scan-pose-pane"
        data-testid="scan-step-card-pose"
      >
        <div v-if="displayedBboxMm" class="pose-workbench">
          <!-- Main 3D Stage -->
          <div class="pose-stage-main">
            <div v-if="loadingPreview" class="loading-inline">正在加载三维模型网格预览…</div>
            <ScanModel3DViewer
              v-else
              :preview-mesh="displayedPreviewMesh"
              :bbox-mm="displayedBboxMm"
              :model-label="displayedLabel"
              :rotation-deg="viewerRotationDeg"
              :saved-rotation-deg="viewerSavedRotationDeg"
              :pick-mode="threePointMode && !threePointConfirming && !pendingInspect && !suggestionPreview"
              :pick-points="pickedPoints"
              :view-preset="threePointConfirming ? 'iso' : threePointMode && !pendingInspect && !suggestionPreview ? 'bottom' : null"
              @pick="handleViewerPick"
            />
          </div>

          <!-- Side Pose Control Inspector -->
          <aside class="pose-stage-side">
            <div v-if="isWorkbench" class="pose-inspector-head">
              <div>
                <h3>2. 摆正模型</h3>
                <p class="capture-lead">放平底面并核对摆正前后的长宽高。</p>
              </div>
              <span :class="hasSavedPose ? 'pill-ok' : 'pill-warn'">{{ hasSavedPose ? "已摆正" : "未摆正" }}</span>
            </div>

            <!-- Prominent Before / After Dimensions Comparison -->
            <div v-if="isWorkbench && activeModel && !pendingInspect" class="before-after-card" data-testid="scan-before-after">
              <div class="ba-col">
                <span class="ba-label">摆正前（原始）</span>
                <strong class="ba-value">{{ rawBboxDimsText }}</strong>
              </div>
              <span class="ba-arrow" aria-hidden="true">→</span>
              <div class="ba-col">
                <span class="ba-label">{{ hasSavedPose ? "摆正后（已确认）" : "当前预览（高 Z）" }}</span>
                <strong class="ba-value ba-value-accent">{{ currentBboxDimsText }}</strong>
              </div>
            </div>

            <!-- Primary Smart Alignment Tools -->
            <div v-if="activeModel && !pendingInspect" class="pose-smart-bar">
              <ActionButton
                type="button"
                class="btn btn-secondary pose-tool-btn"
                data-testid="scan-auto-upright-btn"
                :loading="suggestingPose"
                loading-text="分析中…"
                :disabled="isLocked || !activeModel || inspectingFile || importingFile || importingDemo || savingPose || resettingPose || computingThreePoint"
                @click="handleSuggestAutoUpright"
              >
                自动摆正
              </ActionButton>
              <button
                type="button"
                class="btn pose-tool-btn"
                :class="threePointMode ? 'btn-primary' : 'btn-accent-outline'"
                data-testid="scan-three-point-btn"
                :disabled="isLocked || savingPose || resettingPose || suggestingPose || computingThreePoint"
                @click="handleToggleThreePointMode"
              >
                {{ threePointMode ? "退出三点定底面" : "三点定底面" }}
              </button>
            </div>

            <!-- Auto upright suggestion card -->
            <section
              v-if="suggestionPreview && !pendingInspect"
              class="pose-card suggestion-card"
              :class="{ 'suggestion-low-confidence': suggestionPreview.confidence === 'low' }"
              data-testid="scan-pose-suggestion"
            >
              <div class="pose-card-head">
                <h5>自动摆正建议</h5>
                <span
                  :class="[
                    'pill',
                    suggestionPreview.confidence === 'high'
                      ? 'pill-ok'
                      : suggestionPreview.confidence === 'medium'
                        ? 'pill-warn'
                        : 'pill-low',
                  ]"
                  data-testid="scan-pose-confidence"
                >
                  置信度：{{ suggestionPreview.confidence_label }}
                </span>
              </div>

              <div
                v-if="suggestionPreview.is_squat_wide"
                class="squat-warning"
                data-testid="scan-squat-warning"
              >
                矮宽器物提示：高明显小于长宽（如碗/盘），不会自动立起，请人工确认后再保存。
              </div>

              <div
                v-if="suggestionLowConfidence"
                class="three-point-guide"
                data-testid="scan-three-point-guidance"
              >
                <div class="guide-title">自动摆正置信度较低，建议改用「三点定底面」</div>
                <p class="guide-text">在模型底面点选 3 个不共线的点，软件自动放平底面，结果更可控。</p>
                <button
                  type="button"
                  class="btn btn-primary"
                  data-testid="scan-suggestion-three-point-btn"
                  :disabled="isLocked || savingPose || resettingPose"
                  @click="handleStartThreePointFromSuggestion"
                >
                  改用三点定底面（推荐）
                </button>
              </div>

              <div class="suggestion-compare" data-testid="scan-suggestion-compare">
                <div class="sugg-bbox">
                  <span class="sugg-label">摆正前</span>
                  <span class="sugg-dims" data-testid="scan-suggestion-before">
                    {{ suggestionPreview.before_bbox_mm.length_x_mm.toFixed(1) }} ×
                    {{ suggestionPreview.before_bbox_mm.width_y_mm.toFixed(1) }} ×
                    {{ suggestionPreview.before_bbox_mm.height_z_mm.toFixed(1) }} mm
                  </span>
                </div>
                <span class="sugg-arrow">→</span>
                <div class="sugg-bbox">
                  <span class="sugg-label">建议摆正后</span>
                  <span class="sugg-dims sugg-dims-strong" data-testid="scan-suggestion-after">
                    {{ suggestionPreview.after_bbox_mm.length_x_mm.toFixed(1) }} ×
                    {{ suggestionPreview.after_bbox_mm.width_y_mm.toFixed(1) }} ×
                    {{ suggestionPreview.after_bbox_mm.height_z_mm.toFixed(1) }} mm
                  </span>
                </div>
                <span
                  v-if="suggestionPreview.bbox_change.volume_reduction_percent > 0.05"
                  class="shrink-pill"
                  data-testid="scan-suggestion-shrink"
                >
                  包围盒体积缩小 {{ suggestionPreview.bbox_change.volume_reduction_percent.toFixed(1) }}%
                </span>
              </div>

              <div class="suggestion-angles" data-testid="scan-suggestion-angles">
                旋转角度：X {{ suggestionPreview.angles_deg[0].toFixed(1) }}° / Y
                {{ suggestionPreview.angles_deg[1].toFixed(1) }}° / Z
                {{ suggestionPreview.angles_deg[2].toFixed(1) }}°
              </div>

              <ul class="pose-notes" data-testid="scan-suggestion-notes">
                <li v-for="(note, idx) in suggestionPreview.notes" :key="idx">{{ note }}</li>
              </ul>

              <div class="pose-actions">
                <ActionButton
                  type="button"
                  :class="['btn', suggestionLowConfidence ? 'btn-subtle' : 'btn-primary']"
                  data-testid="scan-confirm-suggestion-btn"
                  :loading="savingPose"
                  loading-text="保存中…"
                  :disabled="isLocked || savingPose || resettingPose"
                  @click="handleConfirmSuggestion"
                >
                  {{ suggestionLowConfidence ? "仍采用自动建议（需人工确认）" : "确认采用" }}
                </ActionButton>
                <button
                  type="button"
                  class="btn btn-subtle"
                  data-testid="scan-cancel-suggestion-btn"
                  :disabled="savingPose"
                  @click="handleCancelSuggestion"
                >
                  取消
                </button>
              </div>
            </section>

            <!-- Three-point base plane picking card -->
            <section
              v-if="threePointMode && activeModel && !pendingInspect"
              class="pose-card three-point-card"
              data-testid="scan-three-point-panel"
            >
              <div class="pose-card-head">
                <h5>{{ threePointConfirming ? "确认扶正效果" : "三点定底面" }}</h5>
                <span class="pill pill-ok" data-testid="scan-three-point-count">
                  已选 {{ pickedPoints.length }} / 3
                </span>
              </div>
              <p class="pose-desc">
                {{
                  threePointConfirming
                    ? "请核对摆正前后尺寸，点「确认扶正」后保存。"
                    : "在底面点选三个不共线的点，拖动旋转不会误选。"
                }}
              </p>

              <div class="pick-progress-dots" aria-hidden="true">
                <span v-for="n in 3" :key="n" class="pick-dot" :class="{ filled: pickedPoints.length >= n }">
                  {{ n }}
                </span>
              </div>

              <div v-if="threePointPreview" class="suggestion-compare" data-testid="scan-three-point-compare">
                <div class="sugg-bbox">
                  <span class="sugg-label">摆正前</span>
                  <span class="sugg-dims">{{ threePointPreview.before }}</span>
                </div>
                <span class="sugg-arrow">→</span>
                <div class="sugg-bbox">
                  <span class="sugg-label">摆正后</span>
                  <span class="sugg-dims sugg-dims-strong">{{ threePointPreview.after }}</span>
                </div>
              </div>

              <ul v-if="pickedPoints.length > 0" class="picked-point-list" data-testid="scan-picked-points">
                <li v-for="(p, i) in pickedPoints" :key="i">
                  点 {{ i + 1 }}：{{ p[0].toFixed(1) }}, {{ p[1].toFixed(1) }}, {{ p[2].toFixed(1) }} mm
                </li>
              </ul>

              <div class="pose-actions">
                <ActionButton
                  v-if="threePointConfirming"
                  type="button"
                  class="btn btn-primary"
                  data-testid="scan-three-point-apply-btn"
                  :loading="computingThreePoint"
                  loading-text="保存中…"
                  :disabled="isLocked || computingThreePoint"
                  @click="handleComputeThreePointPose"
                >
                  确认扶正
                </ActionButton>
                <button
                  v-if="threePointConfirming"
                  type="button"
                  class="btn btn-secondary"
                  data-testid="scan-three-point-reselect"
                  :disabled="computingThreePoint"
                  @click="handleReselectThreePoint"
                >
                  重新选点
                </button>
                <button
                  type="button"
                  class="btn btn-subtle"
                  data-testid="scan-three-point-undo-btn"
                  :disabled="computingThreePoint || pickedPoints.length === 0"
                  @click="handleUndoPick"
                >
                  撤销上一点
                </button>
                <button
                  type="button"
                  class="btn btn-subtle"
                  data-testid="scan-three-point-clear-btn"
                  :disabled="computingThreePoint || pickedPoints.length === 0"
                  @click="handleClearPicks"
                >
                  清空重选
                </button>
                <button
                  type="button"
                  class="btn btn-subtle"
                  data-testid="scan-three-point-cancel-btn"
                  :disabled="computingThreePoint"
                  @click="handleCancelThreePoint"
                >
                  取消
                </button>
              </div>
            </section>

            <!-- Manual fine-tune controls (clean non-technical copy) -->
            <section
              v-if="activeModel && !pendingInspect"
              class="pose-card manual-pose-card"
              data-testid="scan-pose-controls"
            >
              <div class="pose-card-head">
                <h5>手动微调</h5>
                <span
                  :class="['pill', hasSavedPose ? 'pill-ok' : 'pill-neutral']"
                  data-testid="scan-pose-saved-badge"
                >
                  {{ poseSourceLabel }}
                </span>
              </div>
              <p class="pose-desc">调整模型朝向，确认后生效，不会改动原始模型文件。</p>

              <div class="angle-grid">
                <label class="angle-field">
                  <span>X 轴 (°)</span>
                  <div class="angle-input-row">
                    <input
                      type="number"
                      step="1"
                      min="-3600"
                      max="3600"
                      :value="draftAngles[0]"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      data-testid="scan-angle-x"
                      @input="handleAngleInput(0, $event)"
                    />
                    <button
                      type="button"
                      class="angle-step"
                      data-testid="scan-flip-x-minus"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      @click="rotateAxis90(0, -1)"
                    >
                      −90°
                    </button>
                    <button
                      type="button"
                      class="angle-step"
                      data-testid="scan-flip-x-plus"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      @click="rotateAxis90(0, 1)"
                    >
                      +90°
                    </button>
                  </div>
                </label>

                <label class="angle-field">
                  <span>Y 轴 (°)</span>
                  <div class="angle-input-row">
                    <input
                      type="number"
                      step="1"
                      min="-3600"
                      max="3600"
                      :value="draftAngles[1]"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      data-testid="scan-angle-y"
                      @input="handleAngleInput(1, $event)"
                    />
                    <button
                      type="button"
                      class="angle-step"
                      data-testid="scan-flip-y-minus"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      @click="rotateAxis90(1, -1)"
                    >
                      −90°
                    </button>
                    <button
                      type="button"
                      class="angle-step"
                      data-testid="scan-flip-y-plus"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      @click="rotateAxis90(1, 1)"
                    >
                      +90°
                    </button>
                  </div>
                </label>

                <label class="angle-field">
                  <span>Z 轴·高 (°)</span>
                  <div class="angle-input-row">
                    <input
                      type="number"
                      step="1"
                      min="-3600"
                      max="3600"
                      :value="draftAngles[2]"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      data-testid="scan-angle-z"
                      @input="handleAngleInput(2, $event)"
                    />
                    <button
                      type="button"
                      class="angle-step"
                      data-testid="scan-flip-z-minus"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      @click="rotateAxis90(2, -1)"
                    >
                      −90°
                    </button>
                    <button
                      type="button"
                      class="angle-step"
                      data-testid="scan-flip-z-plus"
                      :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                      @click="rotateAxis90(2, 1)"
                    >
                      +90°
                    </button>
                  </div>
                </label>
              </div>

              <div v-if="hasUnsavedDraft" class="draft-hint" data-testid="scan-pose-dirty-hint">
                当前为预览角度，点「保存姿态」后生效。
              </div>

              <div class="pose-actions">
                <ActionButton
                  type="button"
                  class="btn btn-primary"
                  data-testid="scan-save-manual-pose-btn"
                  :loading="savingPose"
                  loading-text="保存中…"
                  :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                  @click="handleSaveManualPose"
                >
                  保存姿态
                </ActionButton>
                <button
                  type="button"
                  class="btn btn-subtle"
                  data-testid="scan-discard-draft-btn"
                  :disabled="isLocked || savingPose || resettingPose || !hasUnsavedDraft"
                  @click="handleDiscardDraft"
                >
                  取消修改
                </button>
                <button
                  type="button"
                  class="btn btn-subtle"
                  data-testid="scan-reset-pose-btn"
                  :disabled="isLocked || savingPose || resettingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                  @click="handleResetPose"
                >
                  {{ resettingPose ? "重置中…" : "恢复原始方向" }}
                </button>
              </div>
            </section>

            <!-- Compact Task Dimension Reference Table -->
            <section v-if="dimComparison" class="compare-card" data-testid="scan-dim-compare">
              <div class="compare-head">
                <h5>与任务尺寸核对（mm）</h5>
                <span
                  v-if="dimComparison.has_deviation_warning"
                  class="pill pill-warn"
                  data-testid="scan-dim-warn-pill"
                >
                  偏差超 {{ SCAN_DIM_DEVIATION_WARN_MM }} mm
                </span>
                <span v-else-if="dimComparison.has_task_dims" class="pill pill-ok">
                  偏差 ≤ {{ SCAN_DIM_DEVIATION_WARN_MM }} mm
                </span>
                <span v-else class="pill pill-neutral">未录入参考尺寸</span>
              </div>

              <table class="compare-table">
                <thead>
                  <tr>
                    <th>维度</th>
                    <th>模型 (mm)</th>
                    <th>任务 (mm)</th>
                    <th>偏差</th>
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
                    <td class="num-cell">{{ row.task_mm !== null ? row.task_mm.toFixed(1) : "—" }}</td>
                    <td class="num-cell">
                      <template v-if="row.diff_mm !== null">
                        {{ row.diff_mm >= 0 ? "+" : "" }}{{ row.diff_mm.toFixed(1) }}
                      </template>
                      <template v-else>—</template>
                    </td>
                  </tr>
                </tbody>
              </table>

              <p v-if="dimComparison.axis_order_mismatch_hint" class="axis-hint">
                提示：三边尺寸接近但朝向不同，可用上方「自动摆正」或「三点定底面」放平。
              </p>
            </section>

            <!-- Workbench step navigation footer -->
            <div v-if="isWorkbench" class="pose-step-footer">
              <button type="button" class="btn btn-subtle" @click="selectScanStep('import')">
                ← 返回导入
              </button>
              <button
                type="button"
                class="btn"
                :class="hasSavedPose ? 'btn-primary' : 'btn-secondary'"
                data-testid="scan-next-to-layers-btn"
                @click="selectScanStep('layers')"
              >
                下一步：生成分层 →
              </button>
            </div>
          </aside>
        </div>

        <!-- Empty pose state (workbench when no model yet) -->
        <div v-else class="capture-panel step-empty-card">
          <h4>还没有导入扫描模型</h4>
          <p class="capture-lead">先在第 1 步导入模型文件，再来放平底面并核对尺寸。</p>
          <div>
            <button type="button" class="btn btn-primary" @click="selectScanStep('import')">
              前往第 1 步：导入模型
            </button>
          </div>
        </div>
      </section>

      <!-- Compact drawer metadata card (kept for TasksWorkspace drawer) -->
      <section
        v-if="!isWorkbench && activeModel && !pendingInspect"
        class="capture-panel meta-card"
        data-testid="scan-model-meta"
      >
        <div class="meta-title">已存档模型信息（{{ taskCode }} · {{ artifactName }}）</div>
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
            <span class="meta-k">姿态来源</span>
            <span class="meta-v" data-testid="scan-meta-pose-source">{{ poseSourceLabel }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">姿态角度</span>
            <span class="meta-v" data-testid="scan-meta-pose-angles">{{ savedPoseDisplayAngles }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">摆正后尺寸 (mm)</span>
            <span class="meta-v" data-testid="scan-meta-upright-dims">{{ savedUprightDimsText }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">姿态确认时间</span>
            <span class="meta-v" data-testid="scan-meta-pose-confirmed">{{ activeModel.pose_confirmed_at || "未确认" }}</span>
          </div>
        </div>
      </section>

      <!-- STEP 3: GENERATE LAYERS -->
      <section
        v-show="(!isWorkbench || activeScanStep === 'layers') && !pendingInspect"
        class="scan-step-pane scan-layers-pane"
      >
        <div class="capture-panel slice-card" data-testid="scan-slice-card">
          <div class="capture-panel-head">
            <div>
              <h3>3. 生成分层</h3>
              <p class="capture-lead">按材料层厚切出随型内衬，四周自动留出保护间隙。</p>
            </div>
            <span :class="hasSavedPose ? 'pill-ok' : 'pill-warn'">
              {{ hasSavedPose ? "按已摆正姿态切片" : "未摆正（按原始方向）" }}
            </span>
          </div>

          <div class="slice-form-grid">
            <label class="slice-field">
              <span class="capture-field">材料</span>
              <select
                class="capture-select"
                data-testid="scan-slice-material-select"
                :value="sliceMaterialId ?? ''"
                :disabled="isLocked || generatingSliceLayers"
                @change="onSliceMaterialChange"
              >
                <option value="">沿用任务绑定材料（默认）</option>
                <option
                  v-for="mat in sliceMaterials"
                  :key="mat.id"
                  :value="mat.id"
                  :disabled="mat.status === 'retired'"
                >
                  {{ mat.name }}（{{ mat.thickness_specs_mm.join("/") }} mm）
                </option>
              </select>
            </label>

            <div class="slice-field-col">
              <label class="slice-field">
                <span class="capture-field">层厚</span>
                <div class="unit-input">
                  <input
                    v-model.number="sliceThicknessMm"
                    type="number"
                    min="1"
                    max="500"
                    step="1"
                    data-testid="scan-slice-thickness-input"
                    :disabled="isLocked || generatingSliceLayers"
                  />
                  <span class="unit-suffix">mm</span>
                </div>
              </label>
              <div class="slice-chip-row">
                <button
                  v-for="specMm in sliceThicknessSpecs"
                  :key="`slice-thick-${specMm}`"
                  type="button"
                  class="chip-btn"
                  :class="{ active: Math.abs(Number(sliceThicknessMm) - specMm) < 1e-6 }"
                  :disabled="isLocked || generatingSliceLayers"
                  @click="sliceThicknessMm = specMm"
                >
                  {{ specMm }} mm
                </button>
              </div>
            </div>

            <label class="slice-field">
              <span class="capture-field">间隙</span>
              <div class="unit-input">
                <input
                  v-model.number="sliceGapMm"
                  type="number"
                  min="0"
                  max="200"
                  step="1"
                  data-testid="scan-slice-gap-input"
                  :disabled="isLocked || generatingSliceLayers"
                />
                <span class="unit-suffix">mm</span>
              </div>
            </label>
          </div>

          <div class="slice-action-bar">
            <div class="slice-summary-metrics" data-testid="scan-slice-hint">
              <span v-if="activeModel" class="slice-metric-pill">
                模型高 {{ effectiveModelDims(activeModel).height_z_mm.toFixed(1) }} mm
              </span>
              <span class="slice-metric-main">
                预计 <strong>{{ slicePredictedLayerCount }} 层</strong>，四周间隙 <strong>{{ Number(sliceGapMm) || 0 }} mm</strong>
              </span>
            </div>

            <div class="slice-cta-group">
              <button v-if="isWorkbench" type="button" class="btn btn-subtle" @click="selectScanStep('pose')">
                ← 返回摆正
              </button>
              <ActionButton
                type="button"
                class="btn btn-primary btn-generate-layers"
                data-testid="scan-generate-layer-plan-btn"
                :loading="generatingSliceLayers"
                loading-text="切片生成中…"
                :disabled="isLocked || !activeModel || generatingSliceLayers || Boolean(suggestionPreview) || threePointMode || hasUnconfirmedRepairPreview"
                @click="handleGenerateScanLayerPlan"
              >
                {{ stepLayersDone ? "重新生成分层" : "生成分层" }}
              </ActionButton>
            </div>
          </div>
        </div>

        <slot
          name="layers-result"
          :preview-mesh="displayedPreviewMesh"
          :bbox-mm="displayedBboxMm"
          :active-model="activeModel"
          :loading-preview="loadingPreview"
          :has-saved-pose="hasSavedPose"
        />
      </section>
    </div>
  </div>
</template>

<style scoped>
.scan-panel {
  display: flex;
  flex-direction: column;
  gap: 0;
  flex: 1;
  min-height: 0;
  height: 100%;
  container-type: inline-size;
  container-name: scan-panel;
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

/* Workbench Top 3-Step Horizontal Stepper */
.scan-stepper-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  padding: 10px var(--space-5);
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
  flex-wrap: wrap;
}

.scan-stepper {
  display: flex;
  align-items: center;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
  flex: 1;
  max-width: 780px;
}

.scan-stepper-item {
  display: flex;
  align-items: center;
  flex: 1;
  min-width: 0;
}

.scan-stepper-item:last-child {
  flex: 0 1 auto;
}

.scan-stepper-btn {
  appearance: none;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 6px 12px 6px 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-pill);
  background: transparent;
  color: var(--text-primary);
  cursor: pointer;
  text-align: left;
  transition: background-color 0.15s ease, border-color 0.15s ease;
  max-width: 100%;
}

.scan-stepper-btn:hover {
  background: var(--bg-subtle);
}

.scan-stepper-btn.active {
  background: var(--accent-soft);
  border-color: var(--accent-border);
}

.step-badge {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: var(--text-xs);
  font-weight: 700;
  flex-shrink: 0;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border-strong);
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}

.scan-stepper-btn.done .step-badge {
  background: var(--ok);
  border-color: var(--ok);
  color: var(--text-on-accent);
}

.scan-stepper-btn.active .step-badge {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.step-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
  line-height: 1.25;
}

.step-text strong {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
  white-space: nowrap;
}

.scan-stepper-btn.active .step-text strong {
  color: var(--accent);
}

.step-text small {
  font-size: 11px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 150px;
}

.step-connector {
  flex: 1;
  height: 2px;
  min-width: 20px;
  margin: 0 8px;
  border-radius: 2px;
  background: var(--border);
  transition: background-color 0.2s ease;
}

.step-connector.filled {
  background: var(--ok);
}

.active-model-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  font-size: var(--text-xs);
  color: var(--text-secondary);
  max-width: 440px;
  min-width: 0;
}

.model-pill-name {
  font-weight: 600;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 190px;
}

.model-pill-sep {
  color: var(--border-strong);
}

/* Global feedback banners */
.scan-feedback-stack {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px var(--space-5) 0;
  flex-shrink: 0;
}

.scan-panel:not(.is-workbench) .scan-feedback-stack {
  padding: 0 0 8px;
}

.banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
  line-height: 1.45;
}

.banner-neutral {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.banner-close {
  appearance: none;
  border: 0;
  background: transparent;
  color: inherit;
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  opacity: 0.7;
  padding: 0 4px;
}

.banner-close:hover {
  opacity: 1;
}

/* Stage Body */
.scan-stage-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: var(--space-4) var(--space-5) var(--space-6);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.scan-panel:not(.is-workbench) .scan-stage-body {
  padding: 0;
  overflow: visible;
  gap: var(--space-3);
}

.scan-stage-body.is-pose-step {
  overflow: hidden;
  padding: var(--space-3) var(--space-5) var(--space-4);
}

.scan-step-pane {
  width: 100%;
  min-width: 0;
}

.is-workbench .scan-import-pane,
.is-workbench .scan-layers-pane {
  max-width: 1200px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.is-workbench .scan-pose-pane {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

/* Step 1: Import 2-column layout */
.import-layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 340px;
  gap: var(--space-4);
  align-items: start;
}

.scan-panel:not(.is-workbench) .import-layout {
  grid-template-columns: 1fr;
}

.import-aside {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
}

.aside-card-title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.inline-form-row {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 10px;
}

.watch-status-row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
}

.watch-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--text-muted);
  flex-shrink: 0;
}

.watch-dot.on {
  background: var(--ok);
  box-shadow: 0 0 0 3px var(--ok-soft);
}

.import-dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 56px 28px;
  border: 1.5px dashed var(--border-strong);
  border-radius: var(--radius-lg);
  background: var(--bg-app);
  gap: 10px;
}

.dropzone-icon {
  width: 64px;
  height: 64px;
  border-radius: 16px;
  background: var(--accent-soft);
  color: var(--accent);
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 4px;
}

.import-dropzone h4 {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
  color: var(--text-primary);
}

.import-dropzone p {
  margin: 0 0 8px;
  max-width: 460px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.dropzone-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: var(--space-3);
}

.loaded-model-card {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
  padding: var(--space-4);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-app);
}

.loaded-model-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.loaded-model-title {
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--text-primary);
  word-break: break-all;
}

.loaded-model-sub {
  margin-top: 3px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.loaded-metrics-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3);
}

.loaded-metric {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--border);
}

.loaded-metric span {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.loaded-metric strong {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.loaded-metric strong.accent {
  color: var(--accent);
}

.loaded-model-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
}

.ml-auto {
  margin-left: auto;
}

.compact-import-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
}

/* Step 2: Pose Workbench Split */
.pose-workbench {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 420px;
  gap: var(--space-4);
  flex: 1;
  min-height: 0;
  height: 100%;
}

.scan-panel:not(.is-workbench) .pose-workbench {
  grid-template-columns: 1fr;
  height: auto;
}

.pose-stage-main {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.is-workbench .pose-stage-main {
  height: 100%;
  min-height: 480px;
}

.pose-stage-side {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow-y: auto;
  padding-right: 2px;
}

.is-workbench .pose-stage-side {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-4);
  box-shadow: var(--shadow-xs);
}

.pose-inspector-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.pose-inspector-head h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--text-primary);
}

.before-after-card {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-app);
  border: 1px solid var(--border);
}

.ba-col {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.ba-label {
  font-size: 11px;
  color: var(--text-secondary);
}

.ba-value {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.ba-value-accent {
  color: var(--accent);
}

.ba-arrow {
  color: var(--text-muted);
  font-weight: 700;
  font-size: var(--text-base);
}

.pose-smart-bar {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-2);
}

.pose-tool-btn {
  width: 100%;
}

.pick-progress-dots {
  display: flex;
  align-items: center;
  gap: 8px;
}

.pick-dot {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: var(--text-xs);
  font-weight: 700;
  background: var(--bg-surface);
  color: var(--text-secondary);
  border: 1px solid var(--warn-border);
}

.pick-dot.filled {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.pose-step-footer {
  margin-top: auto;
  padding-top: var(--space-3);
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.step-empty-card {
  align-items: center;
  text-align: center;
  padding: 56px 24px;
}

.step-empty-card h4 {
  margin: 0;
  font-size: var(--text-md);
  color: var(--text-primary);
}

/* Step 3: Slice Form & Action Bar */
.slice-field-col {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.slice-action-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
  padding-top: var(--space-3);
  border-top: 1px solid var(--border);
}

.slice-summary-metrics {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.slice-metric-pill {
  padding: 3px 10px;
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  color: var(--text-primary);
  font-weight: 500;
  font-size: var(--text-xs);
}

.slice-metric-main strong {
  color: var(--text-primary);
}

.slice-cta-group {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.btn-generate-layers {
  min-width: 168px;
}

.pending-card,
.pose-card,
.compare-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: var(--space-3);
  background: var(--bg-app);
}

.meta-card,
.versions-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-4);
  background: var(--bg-surface);
  box-shadow: var(--shadow-xs);
}

.scan-step-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.scan-step-title {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--text-primary);
  line-height: var(--leading-tight);
}

.scan-step-lead {
  margin: 4px 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: var(--leading-normal);
}

.scan-watch-note {
  margin: var(--space-2) 0 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  line-height: var(--leading-normal);
}

.scan-empty-inline {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--text-sm);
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
  margin-top: var(--space-3);
}

.scanner-input-wrap {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.scanner-select,
.scanner-input {
  min-width: 0;
  height: 32px;
  padding: 0 8px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
  box-sizing: border-box;
}

.lock-hint {
  margin: 10px 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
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

.banner-warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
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

.compare-card {
  overflow-x: auto;
}

.compare-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-xs);
}

.compare-table th,
.compare-table td {
  padding: 5px 8px;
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

.pose-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pose-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.pose-card-head h5 {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
}

.suggestion-card {
  border-color: var(--info-border);
  background: var(--info-soft);
}

.suggestion-card.suggestion-low-confidence {
  border-color: var(--warn-border);
  background: var(--warn-soft);
}

.squat-warning {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-sm);
  font-weight: 600;
  line-height: 1.5;
}

.suggestion-compare {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.sugg-bbox {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--border);
}

.sugg-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.sugg-dims {
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.sugg-dims-strong {
  color: var(--accent);
}

.sugg-arrow {
  font-size: var(--text-lg);
  font-weight: 700;
  color: var(--text-secondary);
}

.shrink-pill {
  font-size: var(--text-xs);
  font-weight: 700;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--ok-soft);
  color: var(--ok);
  border: 1px solid var(--ok-border);
}

.suggestion-angles {
  font-size: var(--text-sm);
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
}

.pose-notes {
  margin: 0;
  padding-left: 18px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.55;
}

.pose-desc {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.55;
}

.pose-saved-summary {
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
}

.angle-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: var(--space-2);
}

.angle-field {
  display: grid;
  grid-template-columns: 74px minmax(0, 1fr);
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-xs);
  font-weight: 500;
  color: var(--text-secondary);
}

.angle-input-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.angle-input-row input {
  flex: 1;
  min-width: 64px;
  height: 36px;
  padding: 0 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  text-align: center;
  box-sizing: border-box;
}

.angle-step {
  flex-shrink: 0;
  height: 36px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: var(--radius-md);
  padding: 0 10px;
  font-size: var(--text-xs);
  font-weight: 600;
  cursor: pointer;
  box-sizing: border-box;
  transition: background-color 0.12s ease;
}

.angle-step:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.angle-step:disabled,
.angle-input-row input:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.pose-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-btn-gap);
}

.draft-hint {
  font-size: var(--text-xs);
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  padding: 4px 8px;
}

.three-point-guide {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--warn-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.guide-title {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--warn-strong);
}

.guide-text {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.55;
}

.three-point-card {
  border-color: var(--warn-border);
  background: var(--warn-soft);
}

.picked-point-list {
  margin: 0;
  padding-left: 18px;
  font-size: var(--text-sm);
  color: var(--text-primary);
  font-variant-numeric: tabular-nums;
  line-height: 1.6;
}

.pick-empty-hint {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.slice-form-grid {
  display: grid;
  grid-template-columns: 1.4fr 1fr 0.9fr;
  gap: var(--space-4);
  align-items: start;
}

.slice-field {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 8px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  min-width: 0;
}

.slice-chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding-left: 34px;
  min-width: 0;
}

.slice-hint {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

/* Step 1 Mesh Repair Section (reuses capture-flow.css controls & tokens) */
.repair-section {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding-top: var(--space-3);
  border-top: 1px solid var(--border);
}

.repair-title {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text-primary);
}

.repair-health-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.repair-applied-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--space-2);
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--ok-soft);
  border: 1px solid var(--border);
  font-size: var(--text-sm);
  color: var(--text-primary);
}

.repair-applied-text {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  font-variant-numeric: tabular-nums;
}

.repair-options-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 14px;
  align-items: center;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-app);
}

.repair-check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  color: var(--text-primary);
  cursor: pointer;
}

.repair-limit-field {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  align-items: center;
  gap: 8px;
}

.repair-preview-panel {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-3);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--bg-app);
}

.repair-preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: var(--space-2);
  font-size: var(--text-sm);
  color: var(--text-primary);
}

.repair-view-toggle {
  max-width: 260px;
}

.repair-3d-stage {
  height: 320px;
  min-height: 280px;
}

.repair-compare-table {
  background: var(--bg-surface);
  border-radius: var(--radius-sm);
}

.repair-detail-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
}

.repair-detail-title {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-primary);
}

.repair-detail-list {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.repair-detail-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.detail-text {
  min-width: 0;
  line-height: 1.4;
}

.repair-warn-box,
.repair-downstream-warn {
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.repair-warn-box p {
  margin: 0;
}

.repair-warn-box p + p {
  margin-top: 4px;
}

.repair-unconfirmed-hint {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

@media (max-width: 720px) {
  .slice-form-grid,
  .repair-options-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 1080px) {
  .pose-workbench,
  .import-layout {
    grid-template-columns: 1fr;
  }

  .scan-stage-body.is-pose-step {
    overflow: auto;
  }

  .is-workbench .pose-stage-main {
    min-height: 380px;
  }
}

@container scan-panel (max-width: 820px) {
  .pose-workbench,
  .import-layout {
    grid-template-columns: 1fr;
  }

  .loaded-metrics-row {
    grid-template-columns: 1fr;
  }
}

@container scan-panel (max-width: 720px) {
  .slice-form-grid {
    grid-template-columns: 1fr;
  }

  .slice-chip-row {
    padding-left: 0;
  }
}
</style>
