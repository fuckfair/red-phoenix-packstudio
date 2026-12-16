<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import ScanModel3DViewer from "./ScanModel3DViewer.vue";
import { runAsyncTask } from "../lib/asyncTask";
import {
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
  importDemoBottleScanModel,
  importTaskScanModel,
  inspectScanModelFile,
  listTaskScanModels,
  loadScanModelPreview,
  pickScanModelFile,
  resetScanModelPose,
  saveScanModelPose,
  SCAN_DIM_DEVIATION_WARN_MM,
  setActiveTaskScanModel,
  suggestScanModelPose,
  type ScanModelBboxMm,
  type ScanModelInspectPayload,
  type ScanModelInspectResponse,
  type ScanModelPoseSuggestion,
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
import type { EquipmentProfile, LayerPlanResult, MaterialProfile } from "../lib/tauri";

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
}>();

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "model-updated", model?: TaskScanModel): void;
  (
    e: "layer-plan-generated",
    payload: { response: GenerateScanModelLayerPlanResponse; model: TaskScanModel }
  ): void;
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

// Scan-slice layered design state (all dimensions in mm)
const sliceMaterials = ref<MaterialProfile[]>([]);
const sliceMaterialId = ref<number | null>(props.taskMaterialId ?? null);
const sliceThicknessMm = ref<number>(30);
const sliceGapMm = ref<number>(
  props.defaultOffsetMm !== null && props.defaultOffsetMm !== undefined && Number.isFinite(props.defaultOffsetMm)
    ? Math.max(0, Number(props.defaultOffsetMm))
    : 2
);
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
  if (
    props.defaultOffsetMm !== null &&
    props.defaultOffsetMm !== undefined &&
    Number.isFinite(props.defaultOffsetMm)
  ) {
    sliceGapMm.value = Math.max(0, Number(props.defaultOffsetMm));
  }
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
    noticeMessage.value = `已生成扫描切片分层设计：共 ${plan.layer_count} 层，层高总和 ${plan.total_liner_height_mm.toFixed(0)} mm${maxText}。`;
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

// Non-destructive pose state
const draftAngles = ref<[number, number, number]>([0, 0, 0]);
const suggestionPreview = ref<ScanModelPoseSuggestion | null>(null);
const suggestingPose = ref<boolean>(false);
const savingPose = ref<boolean>(false);
const resettingPose = ref<boolean>(false);
const threePointMode = ref<boolean>(false);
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
      syncPoseStateFromModel(res.model);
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
    syncPoseStateFromModel(res.model);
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
    syncPoseStateFromModel(res.model);
    models.value = await listTaskScanModels(props.taskId);
    noticeMessage.value = `已一键导入合成瓶体演示模型：${res.model.source_filename}（预置 120.0 × 120.0 × 240.0 mm，实测包围盒 ${res.model.length_x_mm.toFixed(1)} × ${res.model.width_y_mm.toFixed(1)} × ${res.model.height_z_mm.toFixed(1)} mm，扫描仪 ${res.model.scanner_model}）。`;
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
  pickedPoints.value = [];
  suggestingPose.value = true;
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
  threePointMode.value = true;
  errorMessage.value = null;
  noticeMessage.value =
    "已进入三点定底面选点模式：请在 3D 视图模型底面依次点选 3 个不共线的点（可切换「仰视」视角查看底面）；选满 3 点后自动拟合平面并扶正，取消不修改数据。";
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

function handleCancelThreePoint(): void {
  if (computingThreePoint.value) return;
  threePointMode.value = false;
  pickedPoints.value = [];
  errorMessage.value = null;
  noticeMessage.value = "已取消三点定底面选点，未修改模型姿态或任务数据。";
}

function handleClearPicks(): void {
  if (computingThreePoint.value) return;
  pickedPoints.value = [];
}

function handleUndoPick(): void {
  if (computingThreePoint.value || pickedPoints.value.length === 0) return;
  pickedPoints.value = pickedPoints.value.slice(0, -1);
}

function handleViewerPick(point: [number, number, number]): void {
  if (!threePointMode.value || computingThreePoint.value || savingPose.value) return;
  if (pickedPoints.value.length >= 3) return;
  pickedPoints.value = [...pickedPoints.value, point];
  if (pickedPoints.value.length === 3) {
    void handleComputeThreePointPose();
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
    errorMessage.value = null;
    noticeMessage.value = null;
    syncSliceDefaults();
    void loadModelsAndActivePreview();
  }
);

onMounted(() => {
  void loadScannerProfiles().then(() => loadSliceMaterials()).then(() => loadModelsAndActivePreview());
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
            支持 POP 4 / Revo Scan 等设备导出的 STL、OBJ、网格 PLY（点云 PLY 将提示先建网）。扫描仪型号从设备库选择；原始模型文件永不改写，摆正姿态以旋转角度保存到数据库（Z 轴为高，尺寸单位 mm）。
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

        <ActionButton
          type="button"
          class="btn btn-accent-outline"
          data-testid="scan-auto-upright-btn"
          :loading="suggestingPose"
          loading-text="分析中…"
          :disabled="isLocked || !activeModel || inspectingFile || importingFile || importingDemo || savingPose || resettingPose || computingThreePoint"
          @click="handleSuggestAutoUpright"
        >
          自动摆正（仅建议预览）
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
        :rotation-deg="viewerRotationDeg"
        :saved-rotation-deg="viewerSavedRotationDeg"
        :pick-mode="threePointMode && !pendingInspect && !suggestionPreview"
        :pick-points="pickedPoints"
        @pick="handleViewerPick"
      />

      <!-- Auto upright suggestion (preview only; confirm to save & backfill) -->
      <section
        v-if="suggestionPreview && !pendingInspect"
        class="pose-card suggestion-card"
        :class="{ 'suggestion-low-confidence': suggestionPreview.confidence === 'low' }"
        data-testid="scan-pose-suggestion"
      >
        <div class="pose-card-head">
          <h5>自动摆正建议（仅建议预览，确认后才保存并回填任务）</h5>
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
          矮宽器物提示：检测到高明显小于长宽的矮宽器形（如碗/盘），已降低置信度；不会自动将器物立起，请人工确认或手动微调后再保存。
        </div>

        <div
          v-if="suggestionLowConfidence"
          class="three-point-guide"
          data-testid="scan-three-point-guidance"
        >
          <div class="guide-title">自动摆正置信度较低，建议改用「三点定底面」</div>
          <p class="guide-text">
            异形器物可旋转到模型底面（可使用「仰视」视角），在底面点选 3 个不共线的点；软件按三点拟合底面平面法线并扶正到水平，结果更可控。
          </p>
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
            <span class="sugg-label">摆正前（原始包围盒，长×宽×高）</span>
            <span class="sugg-dims" data-testid="scan-suggestion-before">
              {{ suggestionPreview.before_bbox_mm.length_x_mm.toFixed(1) }} ×
              {{ suggestionPreview.before_bbox_mm.width_y_mm.toFixed(1) }} ×
              {{ suggestionPreview.before_bbox_mm.height_z_mm.toFixed(1) }} mm
            </span>
          </div>
          <span class="sugg-arrow">→</span>
          <div class="sugg-bbox">
            <span class="sugg-label">建议摆正后（Z 轴为高，长×宽×高）</span>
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
          建议姿态旋转：X {{ suggestionPreview.angles_deg[0].toFixed(1) }}° / Y
          {{ suggestionPreview.angles_deg[1].toFixed(1) }}° / Z
          {{ suggestionPreview.angles_deg[2].toFixed(1) }}°
          <span v-if="suggestionPreview.base_plane.detected">
            · 底面拟合面积 {{ suggestionPreview.base_plane.area_mm2.toFixed(0) }} mm²
          </span>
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
            loading-text="确认保存中…"
            :disabled="isLocked || savingPose || resettingPose"
            @click="handleConfirmSuggestion"
          >
            {{ suggestionLowConfidence ? "仍采用自动建议并回填（需人工确认）" : "确认采用并回填任务尺寸" }}
          </ActionButton>
          <button
            type="button"
            class="btn btn-subtle"
            data-testid="scan-cancel-suggestion-btn"
            :disabled="savingPose"
            @click="handleCancelSuggestion"
          >
            取消（不保存）
          </button>
        </div>
      </section>

      <!-- Three-point base plane picking mode -->
      <section
        v-if="threePointMode && activeModel && !pendingInspect"
        class="pose-card three-point-card"
        data-testid="scan-three-point-panel"
      >
        <div class="pose-card-head">
          <h5>三点定底面（手动选点扶正，保存到数据库）</h5>
          <span class="pill pill-ok" data-testid="scan-three-point-count">
            已选 {{ pickedPoints.length }} / 3
          </span>
        </div>
        <p class="pose-desc">
          在 3D 视图中查看模型底面（可点击「仰视」并拖拽旋转查看视角），依次点击底面 3
          个不共线的点；选满 3 点后自动拟合平面法线并扶正到水平（Z 轴为高，单位
          mm），保存姿态并回填任务长宽高。取消选点不会修改数据。
        </p>
        <ul v-if="pickedPoints.length > 0" class="picked-point-list" data-testid="scan-picked-points">
          <li v-for="(p, i) in pickedPoints" :key="i">
            点 {{ i + 1 }}：X {{ p[0].toFixed(2) }} / Y {{ p[1].toFixed(2) }} / Z
            {{ p[2].toFixed(2) }} mm
          </li>
        </ul>
        <div v-else class="pick-empty-hint">
          尚未选点：请先在 3D 视图模型表面点击 3 个点（建议先切到「仰视」查看底面）。
        </div>
        <div class="pose-actions">
          <ActionButton
            type="button"
            class="btn btn-primary"
            data-testid="scan-three-point-apply-btn"
            :loading="computingThreePoint"
            loading-text="计算扶正中…"
            :disabled="isLocked || computingThreePoint || pickedPoints.length !== 3"
            @click="handleComputeThreePointPose"
          >
            按三点扶正并回填任务
          </ActionButton>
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
            class="btn btn-accent-outline"
            data-testid="scan-three-point-cancel-btn"
            :disabled="computingThreePoint"
            @click="handleCancelThreePoint"
          >
            取消三点选点
          </button>
          <span v-if="computingThreePoint" class="draft-hint">
            正在根据 3 点拟合底面平面法线并生成扶正预览…
          </span>
        </div>
      </section>

      <!-- Model pose manual fine-tuning (distinct from camera orbit) -->
      <section
        v-if="activeModel && !pendingInspect"
        class="pose-card"
        data-testid="scan-pose-controls"
      >
        <div class="pose-card-head">
          <h5>模型姿态（手动微调，写入数据库；非查看视角）</h5>
          <span
            :class="['pill', hasSavedPose ? 'pill-ok' : 'pill-neutral']"
            data-testid="scan-pose-saved-badge"
          >
            {{ poseSourceLabel }}
          </span>
        </div>

        <p class="pose-desc">
          3D 视图的鼠标拖拽 / 预设按钮只改变「查看视角」，不会修改模型；下方 XYZ 角度输入与 90°
          翻转快捷按钮改变的是「模型姿态」。保存后以旋转角度写入数据库，并回填任务长宽高（Z 轴为高，mm），原始模型文件保持不变。
        </p>

        <div v-if="hasSavedPose && activeModel" class="pose-saved-summary" data-testid="scan-pose-saved-summary">
          已保存姿态（{{ poseSourceLabel }}）：{{ savedPoseDisplayAngles }} · 摆正后
          {{ savedUprightDimsText }} · 确认时间 {{ activeModel.pose_confirmed_at || "—" }}
        </div>

        <div class="angle-grid">
          <label class="angle-field">
            <span>X 轴角度 (°)</span>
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
                title="绕 X 轴翻转 -90°"
                aria-label="绕 X 轴翻转 -90°"
                @click="rotateAxis90(0, -1)"
              >
                −90°
              </button>
              <button
                type="button"
                class="angle-step"
                data-testid="scan-flip-x-plus"
                :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                title="绕 X 轴翻转 +90°"
                aria-label="绕 X 轴翻转 +90°"
                @click="rotateAxis90(0, 1)"
              >
                +90°
              </button>
            </div>
          </label>

          <label class="angle-field">
            <span>Y 轴角度 (°)</span>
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
                title="绕 Y 轴翻转 -90°"
                aria-label="绕 Y 轴翻转 -90°"
                @click="rotateAxis90(1, -1)"
              >
                −90°
              </button>
              <button
                type="button"
                class="angle-step"
                data-testid="scan-flip-y-plus"
                :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                title="绕 Y 轴翻转 +90°"
                aria-label="绕 Y 轴翻转 +90°"
                @click="rotateAxis90(1, 1)"
              >
                +90°
              </button>
            </div>
          </label>

          <label class="angle-field">
            <span>Z 轴角度 (°，Z 为高)</span>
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
                title="绕 Z 轴翻转 -90°"
                aria-label="绕 Z 轴翻转 -90°"
                @click="rotateAxis90(2, -1)"
              >
                −90°
              </button>
              <button
                type="button"
                class="angle-step"
                data-testid="scan-flip-z-plus"
                :disabled="isLocked || savingPose || resettingPose || suggestingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
                title="绕 Z 轴翻转 +90°"
                aria-label="绕 Z 轴翻转 +90°"
                @click="rotateAxis90(2, 1)"
              >
                +90°
              </button>
            </div>
          </label>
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
            保存手动姿态并回填任务
          </ActionButton>
          <button
            type="button"
            class="btn btn-subtle"
            data-testid="scan-discard-draft-btn"
            :disabled="isLocked || savingPose || resettingPose || !hasUnsavedDraft"
            @click="handleDiscardDraft"
          >
            取消未保存修改
          </button>
          <button
            type="button"
            class="btn btn-accent-outline"
            data-testid="scan-reset-pose-btn"
            :disabled="isLocked || savingPose || resettingPose || Boolean(suggestionPreview) || threePointMode || computingThreePoint"
            @click="handleResetPose"
          >
            {{ resettingPose ? "重置中…" : "重置姿态（恢复原始方向）" }}
          </button>
          <button
            type="button"
            class="btn btn-accent-outline"
            data-testid="scan-three-point-btn"
            :disabled="isLocked || savingPose || resettingPose || suggestingPose || computingThreePoint"
            @click="handleToggleThreePointMode"
          >
            {{ threePointMode ? "退出三点定底面" : "三点定底面" }}
          </button>
          <span v-if="hasUnsavedDraft" class="draft-hint" data-testid="scan-pose-dirty-hint">
            当前角度仅作实时预览，尚未写入数据库；点击「保存手动姿态并回填任务」后生效
          </span>
          <span v-if="suggestionPreview" class="draft-hint">
            请先确认或取消上方自动摆正建议，再进行手动微调
          </span>
        </div>
      </section>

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
          提示：按三边长短排序后与任务尺寸偏差在 5 mm 内，可能是扫描坐标系朝向与录入长宽高顺序不同；可使用「自动摆正」建议预览或下方手动姿态微调，确认后回填任务尺寸。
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
          <div class="meta-item">
            <span class="meta-k">姿态来源</span>
            <span class="meta-v" data-testid="scan-meta-pose-source">{{ poseSourceLabel }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">姿态角度（X / Y / Z）</span>
            <span class="meta-v" data-testid="scan-meta-pose-angles">{{ savedPoseDisplayAngles }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">摆正后尺寸（长×宽×高 Z，mm）</span>
            <span class="meta-v" data-testid="scan-meta-upright-dims">{{ savedUprightDimsText }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">姿态确认时间</span>
            <span class="meta-v" data-testid="scan-meta-pose-confirmed">{{ activeModel.pose_confirmed_at || "未确认" }}</span>
          </div>
          <div class="meta-item">
            <span class="meta-k">导入原始包围盒（长×宽×高，mm）</span>
            <span class="meta-v">
              {{ activeModel.length_x_mm.toFixed(1) }} × {{ activeModel.width_y_mm.toFixed(1) }} ×
              {{ activeModel.height_z_mm.toFixed(1) }} mm
            </span>
          </div>
        </div>
      </section>

      <!-- Scan-slice layered design (mm) -->
      <section
        v-if="activeModel && !pendingInspect"
        class="pose-card slice-card"
        data-testid="scan-slice-card"
      >
        <div class="pose-card-head">
          <h5>生成分层设计（扫描切片，Z 轴为高，单位 mm）</h5>
          <span class="pill" :class="hasSavedPose ? 'pill-ok' : 'pill-warn'">
            {{ hasSavedPose ? "按已摆正姿态切片" : "未摆正（按原始方向）" }}
          </span>
        </div>
        <p class="pose-desc">
          摆正后的模型按所选材料层厚沿 Z 轴切片，每层取该高度区间内模型截面的最大外轮廓（多截面取并集外包）并外扩间隙；
          轮廓只取外包、不挖内腔；截面多连通域时取并集外轮廓并提示。顶层/底层按现有分层规则加盖层，生成后沿用现有排版、拼板、成本、作业单与 DXF 链路。
        </p>

        <div class="slice-form-grid">
          <label class="slice-field">
            <span>材料档案</span>
            <select
              class="scanner-select"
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

          <label class="slice-field">
            <span>层厚（板厚）</span>
            <div class="unit-input unit-input-sm">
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

          <label class="slice-field">
            <span>轮廓外扩间隙</span>
            <div class="unit-input unit-input-sm">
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

        <div class="chip-row slice-chip-row">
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

        <p class="slice-hint" data-testid="scan-slice-hint">
          预计层数：{{ slicePredictedLayerCount }} 层（摆正后高度
          {{ savedUprightDimsText }}
          ÷ {{ Number(sliceThicknessMm) || 0 }} mm，间隙 +{{ Number(sliceGapMm) || 0 }} mm）。
        </p>

        <div class="pose-actions">
          <ActionButton
            type="button"
            class="btn btn-primary"
            data-testid="scan-generate-layer-plan-btn"
            :loading="generatingSliceLayers"
            loading-text="切片生成中…"
            :disabled="isLocked || !activeModel || generatingSliceLayers || Boolean(suggestionPreview) || threePointMode"
            @click="handleGenerateScanLayerPlan"
          >
            生成分层设计
          </ActionButton>
          <span class="draft-hint">
            生成后自动跳转分层页，可逐层查看外扩轮廓并与模型原始截面对比。
          </span>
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
              <span class="ver-dims">{{ versionDimsText(item) }}</span>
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
.pose-card,
.compare-card,
.meta-card,
.versions-card,
.slice-card {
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

.pill-low {
  background: var(--err-soft);
  color: var(--err);
  border: 1px solid var(--err-border);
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
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.angle-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.angle-input-row {
  display: flex;
  align-items: center;
  gap: 3px;
}

.angle-input-row input {
  width: 100%;
  min-width: 0;
  padding: 5px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  text-align: center;
}

.angle-step {
  flex-shrink: 0;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  color: var(--text-primary);
  border-radius: var(--radius-sm);
  padding: 5px 5px;
  font-size: var(--text-xs);
  cursor: pointer;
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
</style>

.slice-form-grid {
  display: grid;
  grid-template-columns: minmax(180px, 1.4fr) repeat(2, minmax(110px, 1fr));
  gap: 10px;
  margin-top: 10px;
}

.slice-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.slice-chip-row {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.slice-hint {
  margin: 8px 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

@media (max-width: 720px) {
  .slice-form-grid {
    grid-template-columns: 1fr;
  }
}


.chip-btn {
  border: 1px solid var(--border);
  border-radius: var(--radius-pill);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: var(--text-xs);
  padding: 3px 10px;
  cursor: pointer;
}

.chip-btn.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.chip-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.unit-input {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  padding: 0 8px;
}

.unit-input input {
  border: 0;
  background: transparent;
  outline: none;
  width: 100%;
  min-width: 48px;
  padding: 6px 0;
  color: var(--text-primary);
  font-size: var(--text-sm);
}

.unit-suffix {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}
