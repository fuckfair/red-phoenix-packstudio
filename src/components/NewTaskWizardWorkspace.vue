<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import ActionButton from "./ActionButton.vue";
import ScanModel3DViewer from "./ScanModel3DViewer.vue";
import { computeBoxCalculationPreview, BOX_TYPE_META } from "../lib/boxCalc";
import {
  ARTIFACT_TYPE_PRESETS,
  findArtifactPreset,
  generateAutoTaskCode,
  generateSyntheticSampleFile,
  type ArtifactPresetKey,
  type ArtifactTypePreset,
  type WizardAdvancedParams,
  type WizardDraftState,
  type WizardViewKey,
} from "../lib/wizardPresets";
import {
  autoCalibrateCapturePhoto,
  calibrateCaptureScale,
  createTask,
  exportNestedDxf,
  extractCaptureContour,
  extractHeightProfile,
  extractViewContour,
  generateJobSheetPdf,
  generateLayerPlan,
  generateVisualHull3D,
  getTaskDetail,
  importCapturePhoto,
  importCaptureViewPhoto,
  listEquipment,
  listMaterials,
  nestLayers,
  pickDxfSavePath,
  pickJobSheetPdfPath,
  readCapturePhotoObjectUrl,
  readCaptureViewPhotoObjectUrl,
  saveCaptureProject,
  setTaskCaptureMode,
  saveTaskBoxDesign,
  saveWizardDraft,
  updateTask,
  type AutoCalibrationResult,
  type BoxCalculationResult,
  type BoxTypeCode,
  type CaptureProject,
  type CaptureViewTab,
  type ContourExtractionResult,
  type EquipmentProfile,
  type ForegroundMode,
  type HeightProfileResult,
  type JobSheetPdfResult,
  type LayerPlanResult,
  type MaterialProfile,
  type NestedDxfExportResult,
  type NestingResult,
  type PackagingTask,
  type SideViewStateStored,
  type StoredThreeViewData,
  type VisualHull3DResult,
} from "../lib/tauri";
import {
  createTaskAndImportScanModel,
  DEFAULT_SCANNER_MODEL,
  formatScanBytes,
  inspectScanModelFile,
  listTaskScanModels,
  loadScanModelPreview,
  pickScanModelFile,
  SCAN_DIM_DEVIATION_WARN_MM,
  type ScanModelBboxMm,
  type ScanModelInspectPayload,
  type ScanModelInspectResponse,
  type TaskScanModel,
} from "../lib/scanTauri";
import {
  listScannerEquipment,
  pickDefaultScannerModel,
  resolveScannerModelOptions,
} from "../lib/scannerEquipment";

const props = defineProps<{
  initialDraftJson?: string | null;
}>();

const emit = defineEmits<{
  (e: "draft-changed", draftJson: string | null): void;
  (e: "db-updated"): void;
  (e: "open-task", taskId: number): void;
  (e: "open-task-design", task: PackagingTask, viewTab?: CaptureViewTab): void;
  (e: "open-tab", tab: "tasks" | "capture" | "guide"): void;
}>();

type WizardCaptureMode = "photo" | "scan";

const PHOTO_WIZARD_STEPS = [
  { stage: 1, title: "类型与取型方式" },
  { stage: 2, title: "准备取型资料" },
  { stage: 3, title: "分层与排版" },
  { stage: 4, title: "预览与生成作业单" },
] as const;

const SCAN_WIZARD_STEPS = [
  { stage: 1, title: "类型与取型方式" },
  { stage: 2, title: "导入扫描模型" },
  { stage: 3, title: "核对尺寸并建档" },
] as const;

const RULER_CHOICES_MM = [50, 100, 200, 300];
const FOREGROUND_CHOICES: Array<{ value: ForegroundMode; label: string }> = [
  { value: "auto", label: "自动识别" },
  { value: "dark", label: "深色器物/浅色底" },
  { value: "light", label: "浅色器物/深色底" },
];
const BOX_TYPE_CHOICES: Array<{ value: BoxTypeCode; label: string }> = [
  { value: "clamshell_case", label: "囊匣" },
  { value: "wooden_crate", label: "木箱" },
  { value: "skid_wooden_crate", label: "滑木箱" },
];

// Master data
const materials = ref<MaterialProfile[]>([]);
const equipmentList = ref<EquipmentProfile[]>([]);
const loadingCatalog = ref<boolean>(false);

// Wizard progression & draft recovery
const currentStep = ref<number>(1);
const selectedPresetKey = ref<ArtifactPresetKey | null>(null);
const captureMode = ref<WizardCaptureMode>("photo");
const scanModel = ref<TaskScanModel | null>(null);
const scanScannerProfiles = ref<EquipmentProfile[]>([]);
const scanScannerModel = ref<string>(DEFAULT_SCANNER_MODEL);
const scanScannerChoices = computed<string[]>(() =>
  resolveScannerModelOptions(scanScannerProfiles.value, scanScannerModel.value)
);
const scanPendingInspect = ref<ScanModelInspectResponse | null>(null);
const scanPendingScaleFactor = ref<number>(1.0);
const scanPendingUnitNote = ref<string>("mm (原值)");
const scanUnitChoiceConfirmed = ref<boolean>(false);
const scanInspecting = ref<boolean>(false);
const scanImporting = ref<boolean>(false);
const scanInspectPayload = ref<ScanModelInspectPayload | null>(null);
const taskId = ref<number | null>(null);
const projectId = ref<number | null>(null);
const activeTask = ref<PackagingTask | null>(null);
const activeProject = ref<CaptureProject | null>(null);

const savedDraftBanner = ref<WizardDraftState | null>(null);
const showAdvanced = ref<boolean>(false);
const busy = ref<boolean>(false);
const busyText = ref<string>("");
const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);

// Photos (object URLs & metadata)
const viewPreviewUrls = ref<Record<WizardViewKey, string | null>>({
  top: null,
  front: null,
  side: null,
});
const viewFilenames = ref<Record<WizardViewKey, string | null>>({
  top: null,
  front: null,
  side: null,
});
const viewDimensionsPx = ref<Record<WizardViewKey, { w: number; h: number } | null>>({
  top: null,
  front: null,
  side: null,
});

// Processing states (Steps 3-6)
const autoCalibration = ref<AutoCalibrationResult | null>(null);
const topPxPerMm = ref<number | null>(null);
const topContour = ref<ContourExtractionResult | null>(null);
const frontPxPerMm = ref<number | null>(null);
const frontContour = ref<ContourExtractionResult | null>(null);
const sidePxPerMm = ref<number | null>(null);
const sideContour = ref<ContourExtractionResult | null>(null);
const heightProfile = ref<HeightProfileResult | null>(null);
const layerPlan = ref<LayerPlanResult | null>(null);
const nestingResult = ref<NestingResult | null>(null);
const hullResult = ref<VisualHull3DResult | null>(null);
const hullWarning = ref<string | null>(null);
const lastJobSheet = ref<JobSheetPdfResult | null>(null);
const lastDxfExport = ref<NestedDxfExportResult | null>(null);

// Step 3 failure -> manual correction state (ONLY shown when auto fails or user asks)
const needsManualFix = ref<boolean>(false);
const manualFixReason = ref<string | null>(null);
const manualP1Px = ref<[number, number] | null>(null);
const manualP2Px = ref<[number, number] | null>(null);
const manualRulerLengthMm = ref<number>(100);
const topImgEl = ref<HTMLImageElement | null>(null);

// Parameters (populated automatically from preset; editable ONLY in collapsible "高级设置")
const params = ref<WizardAdvancedParams>({
  artifactName: "",
  taskCode: "",
  materialId: null,
  equipmentId: null,
  sheetThicknessMm: 30,
  artifactHeightMm: 120,
  weightG: 2000,
  offsetMm: 4,
  toleranceMm: 0.5,
  thresholdValue: 128,
  foregroundMode: "auto",
  boardPreset: "A3",
  markerCenterDxMm: 600,
  markerCenterDyMm: 400,
  sheetLengthMm: 1200,
  sheetWidthMm: 1000,
  marginMm: 10,
  partGapMm: 10,
  boxType: "clamshell_case",
  sideBufferMm: 20,
  verticalBufferMm: 15,
  wallThicknessMm: 8,
  lidHeightPct: 25,
  orientation: "this_way_up",
  fragile: true,
});

// 3D Three.js handles for Step 5 approximate 3D preview
const preview3dHost = ref<HTMLDivElement | null>(null);
const webglUnavailable = ref<boolean>(false);
let threeRenderer: THREE.WebGLRenderer | null = null;
let threeControls: OrbitControls | null = null;
let threeRaf: number | null = null;
let recalcTimer: ReturnType<typeof setTimeout> | null = null;
let suppressAdvancedWatch = false;

const selectedPreset = computed<ArtifactTypePreset | null>(() =>
  findArtifactPreset(selectedPresetKey.value)
);

const wizardSteps = computed(() =>
  captureMode.value === "scan" ? SCAN_WIZARD_STEPS : PHOTO_WIZARD_STEPS
);
const totalStages = computed<number>(() => wizardSteps.value.length);
const currentStage = computed<number>(() => {
  if (captureMode.value === "scan") {
    if (currentStep.value <= 1) return 1;
    return scanModel.value ? 3 : 2;
  }
  if (currentStep.value <= 1) return 1;
  if (currentStep.value <= 3) return 2;
  if (currentStep.value === 4) return 3;
  return 4;
});
const currentStageTitle = computed<string>(
  () => wizardSteps.value.find((item) => item.stage === currentStage.value)?.title ?? ""
);
const progressPct = computed<number>(() =>
  Math.round((currentStage.value / Math.max(1, totalStages.value)) * 100)
);
const scanDisplayedInspect = computed<ScanModelInspectPayload | null>(
  () => scanPendingInspect.value?.inspect ?? scanInspectPayload.value
);
const scanDisplayedMesh = computed(() => scanDisplayedInspect.value?.preview_mesh ?? null);
const scanDisplayedBbox = computed<ScanModelBboxMm | null>(
  () => scanDisplayedInspect.value?.bbox_mm ?? null
);
const scanDisplayedLabel = computed<string>(() => {
  if (scanPendingInspect.value) return `待确认：${scanPendingInspect.value.inspect.filename}`;
  if (scanModel.value) {
    return `${scanModel.value.source_filename} (v${scanModel.value.version_no})`;
  }
  return "";
});
const scanUnitNeedsChoice = computed<boolean>(
  () => scanPendingInspect.value?.inspect?.unit_check?.status === "warning"
);
const scanDimComparison = computed(() => {
  const bb = scanDisplayedBbox.value;
  if (!bb) return null;
  const dims = [
    { key: "length", label: "长 (X)", model: bb.length_x_mm, task: activeTask.value?.length_mm ?? null },
    { key: "width", label: "宽 (Y)", model: bb.width_y_mm, task: activeTask.value?.width_mm ?? null },
    { key: "height", label: "高 (Z)", model: bb.height_z_mm, task: activeTask.value?.height_mm ?? null },
  ];
  return dims.map((row) => {
    const taskVal =
      row.task !== null && Number.isFinite(row.task) && row.task > 0 ? row.task : null;
    const diff = taskVal !== null ? Number((row.model - taskVal).toFixed(2)) : null;
    const absDiff = diff !== null ? Math.abs(diff) : null;
    return {
      ...row,
      taskVal,
      diff,
      exceeds: absDiff !== null && absDiff > SCAN_DIM_DEVIATION_WARN_MM,
    };
  });
});

const selectedMaterial = computed<MaterialProfile | null>(
  () => materials.value.find((m) => m.id === params.value.materialId) ?? null
);

const selectedEquipment = computed<EquipmentProfile | null>(
  () => equipmentList.value.find((e) => e.id === params.value.equipmentId) ?? null
);

const availableThicknessesMm = computed<number[]>(() => {
  const specs = selectedMaterial.value?.thickness_specs_mm ?? [];
  return specs.length > 0 ? specs : [10, 20, 30, 50];
});

const requiredViewsSatisfied = computed<boolean>(() => {
  const preset = selectedPreset.value;
  if (!preset) return false;
  return preset.requiredViews.every((v) => Boolean(viewFilenames.value[v]));
});

const hasAllThreeViewsContours = computed<boolean>(() => {
  return Boolean(
    topPxPerMm.value &&
      topContour.value?.base_contour?.polyline_mm?.length &&
      frontPxPerMm.value &&
      frontContour.value?.base_contour?.polyline_mm?.length &&
      sidePxPerMm.value &&
      sideContour.value?.base_contour?.polyline_mm?.length
  );
});

const linerDimsMm = computed<{ length: number; width: number; height: number }>(() => {
  if (layerPlan.value?.layers?.length) {
    let maxW = 0;
    let maxH = 0;
    for (const lyr of layerPlan.value.layers) {
      maxW = Math.max(maxW, lyr.bbox_mm.width_mm);
      maxH = Math.max(maxH, lyr.bbox_mm.height_mm);
    }
    return {
      length: Math.round(Math.max(maxW, maxH) * 10) / 10,
      width: Math.round(Math.min(maxW, maxH) * 10) / 10,
      height: Math.round(layerPlan.value.total_liner_height_mm * 10) / 10,
    };
  }
  const bb =
    topContour.value?.offset_contour?.bbox_mm ?? topContour.value?.base_contour?.bbox_mm;
  if (bb) {
    return {
      length: Math.round(Math.max(bb.width_mm, bb.height_mm) * 10) / 10,
      width: Math.round(Math.min(bb.width_mm, bb.height_mm) * 10) / 10,
      height: Math.round(params.value.artifactHeightMm * 10) / 10,
    };
  }
  return {
    length: 200,
    width: 150,
    height: params.value.artifactHeightMm,
  };
});

const liveBoxCalc = computed<BoxCalculationResult | null>(() => {
  return computeBoxCalculationPreview({
    linerLengthMm: linerDimsMm.value.length,
    linerWidthMm: linerDimsMm.value.width,
    linerHeightMm: linerDimsMm.value.height,
    sideBufferMm: Number(params.value.sideBufferMm),
    verticalBufferMm: Number(params.value.verticalBufferMm),
    wallThicknessMm: Number(params.value.wallThicknessMm),
    lidHeightRatio: Number(params.value.lidHeightPct) / 100,
    weightG: Number(params.value.weightG),
    selectedBoxType: params.value.boxType,
    linerSource: layerPlan.value ? "layer_plan" : "contour",
  });
});

const materialUsageSummary = computed(() => {
  const nest = nestingResult.value;
  const mat = selectedMaterial.value;
  const sheetCount = nest?.sheet_count ?? 1;
  const sheetAreaMm2 =
    nest?.total_sheet_area_mm2 ?? params.value.sheetLengthMm * params.value.sheetWidthMm;
  const areaM2 = Math.round((sheetAreaMm2 / 1_000_000) * 1000) / 1000;
  const utilPct = nest?.overall_utilization_pct ?? 0;
  const unitPrice = mat?.unit_price_cny_m2 ?? null;
  const estCost = unitPrice !== null ? Math.round(areaM2 * unitPrice * 100) / 100 : null;
  return {
    materialName: mat?.name ?? selectedPreset.value?.materialPreferredName ?? "无酸 EPE 珍珠棉",
    thicknessMm: params.value.sheetThicknessMm,
    layerCount: layerPlan.value?.layer_count ?? 1,
    sheetCount,
    sheetSpecLabel: `${params.value.sheetLengthMm} × ${params.value.sheetWidthMm} mm`,
    areaM2,
    utilPct,
    unitPrice,
    estCost,
    equipmentName:
      selectedEquipment.value?.name ?? selectedPreset.value?.equipmentPreferredName ?? "振动刀-默认",
  };
});

function resolveMaterialIdForPreset(preset: ArtifactTypePreset): number | null {
  const byName = materials.value.find((m) => m.name === preset.materialPreferredName);
  if (byName) return byName.id;
  const active = materials.value.find((m) => m.status === "active");
  return active?.id ?? materials.value[0]?.id ?? null;
}

function resolveEquipmentIdForPreset(preset: ArtifactTypePreset): number | null {
  const byName = equipmentList.value.find((e) => e.name === preset.equipmentPreferredName);
  if (byName) return byName.id;
  const active = equipmentList.value.find((e) => e.status === "active");
  return active?.id ?? equipmentList.value[0]?.id ?? null;
}

function applyPresetDefaults(preset: ArtifactTypePreset): void {
  suppressAdvancedWatch = true;
  selectedPresetKey.value = preset.key;
  params.value = {
    artifactName: `${preset.label}包装任务`,
    taskCode: generateAutoTaskCode(preset.key),
    materialId: resolveMaterialIdForPreset(preset),
    equipmentId: resolveEquipmentIdForPreset(preset),
    sheetThicknessMm: preset.sheetThicknessMm,
    artifactHeightMm: preset.defaultArtifactHeightMm,
    weightG: preset.defaultWeightG,
    offsetMm: preset.offsetMm,
    toleranceMm: preset.toleranceMm,
    thresholdValue: 128,
    foregroundMode: "auto",
    boardPreset: preset.boardPreset,
    markerCenterDxMm: preset.markerCenterDxMm,
    markerCenterDyMm: preset.markerCenterDyMm,
    sheetLengthMm: preset.sheetLengthMm,
    sheetWidthMm: preset.sheetWidthMm,
    marginMm: preset.marginMm,
    partGapMm: preset.partGapMm,
    boxType: preset.boxType,
    sideBufferMm: preset.sideBufferMm,
    verticalBufferMm: preset.verticalBufferMm,
    wallThicknessMm: preset.wallThicknessMm,
    lidHeightPct: Math.round(preset.lidHeightRatio * 100),
    orientation: preset.orientation,
    fragile: preset.fragile,
  };
  suppressAdvancedWatch = false;
}

function selectPresetCard(preset: ArtifactTypePreset): void {
  errorMessage.value = null;
  noticeMessage.value = null;
  // Reset downstream state when switching type before task creation or starting fresh
  if (selectedPresetKey.value !== preset.key && !taskId.value) {
    applyPresetDefaults(preset);
  } else if (!selectedPresetKey.value) {
    applyPresetDefaults(preset);
  } else if (selectedPresetKey.value !== preset.key) {
    // Switching type for an in-progress draft resets preset defaults cleanly
    const prevName = params.value.artifactName;
    const prevCode = params.value.taskCode;
    applyPresetDefaults(preset);
    if (taskId.value && prevCode) {
      params.value.taskCode = prevCode;
      params.value.artifactName = prevName || `${preset.label}包装任务`;
    }
  }
  void persistDraft();
}

function buildDraftPayload(): WizardDraftState {
  return {
    version: 1,
    savedAt: new Date().toLocaleString("zh-CN", { hour12: false }),
    step: currentStep.value,
    presetKey: selectedPresetKey.value,
    captureMode: captureMode.value,
    taskId: taskId.value,
    projectId: projectId.value,
    params: { ...params.value },
  };
}

async function persistDraft(): Promise<void> {
  if (!selectedPresetKey.value) return;
  const serialized = JSON.stringify(buildDraftPayload());
  emit("draft-changed", serialized);
  try {
    await saveWizardDraft(serialized);
  } catch {
    // Non-fatal
  }
}

async function clearDraft(): Promise<void> {
  savedDraftBanner.value = null;
  emit("draft-changed", null);
  try {
    await saveWizardDraft(null);
  } catch {
    // Non-fatal
  }
}

async function handleSaveDraftAndExit(): Promise<void> {
  errorMessage.value = null;
  if (selectedPresetKey.value) {
    await persistDraft();
    await persistProjectSnapshot();
    noticeMessage.value = `已保存向导草稿（第 ${currentStep.value} 步 · ${selectedPreset.value?.label ?? ""}），下次进入「新建向导」可直接续做。`;
  }
  emit("open-tab", "tasks");
}

function resetWizardState(): void {
  revokePreviewUrls();
  currentStep.value = 1;
  selectedPresetKey.value = null;
  captureMode.value = "photo";
  scanModel.value = null;
  taskId.value = null;
  projectId.value = null;
  activeTask.value = null;
  activeProject.value = null;
  autoCalibration.value = null;
  topPxPerMm.value = null;
  topContour.value = null;
  frontPxPerMm.value = null;
  frontContour.value = null;
  sidePxPerMm.value = null;
  sideContour.value = null;
  heightProfile.value = null;
  layerPlan.value = null;
  nestingResult.value = null;
  hullResult.value = null;
  hullWarning.value = null;
  lastJobSheet.value = null;
  lastDxfExport.value = null;
  needsManualFix.value = false;
  manualFixReason.value = null;
  manualP1Px.value = null;
  manualP2Px.value = null;
  showAdvanced.value = false;
  errorMessage.value = null;
  noticeMessage.value = null;
  dispose3DScene();
}

async function handleStartFresh(): Promise<void> {
  await clearDraft();
  resetWizardState();
}

async function handleResumeSavedDraft(): Promise<void> {
  const draft = savedDraftBanner.value;
  if (!draft) return;
  errorMessage.value = null;
  busy.value = true;
  busyText.value = "正在恢复向导草稿…";
  try {
    suppressAdvancedWatch = true;
    selectedPresetKey.value = draft.presetKey;
    captureMode.value = draft.captureMode === "scan" ? "scan" : "photo";
    params.value = { ...params.value, ...draft.params };
    taskId.value = draft.taskId;
    projectId.value = draft.projectId;
    currentStep.value = Math.max(1, Math.min(6, draft.step || 1));
    savedDraftBanner.value = null;
    suppressAdvancedWatch = false;

    if (taskId.value) {
      try {
        const detail = await getTaskDetail(taskId.value);
        activeTask.value = detail.task;
        activeProject.value = detail.project;
        projectId.value = detail.project.id;
        await hydrateFromProject(detail.project);
        if (captureMode.value === "scan") {
          await loadActiveScanModel();
        }
      } catch {
        // Underlying task may have been deleted; stay on step 1 or 2 safely
        taskId.value = null;
        projectId.value = null;
        scanModel.value = null;
        if (currentStep.value > 2) currentStep.value = 2;
      }
    }
    noticeMessage.value = `已恢复向导草稿，继续第 ${currentStep.value} 步。`;
    if (currentStep.value === 5) {
      await nextTick();
      await maybeGenerate3DPreview();
    }
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function hydrateFromProject(proj: CaptureProject): Promise<void> {
  revokePreviewUrls();
  if (proj.photo_path && proj.photo_filename) {
    viewFilenames.value.top = proj.photo_filename;
    if (proj.photo_width_px && proj.photo_height_px) {
      viewDimensionsPx.value.top = { w: proj.photo_width_px, h: proj.photo_height_px };
    }
    try {
      viewPreviewUrls.value.top = await readCapturePhotoObjectUrl(
        proj.id,
        proj.photo_filename,
        Boolean(proj.rectified_photo_path)
      );
    } catch {
      // ignore thumbnail load error
    }
  }
  if (proj.front_photo_path && proj.front_photo_filename) {
    viewFilenames.value.front = proj.front_photo_filename;
    if (proj.front_photo_width_px && proj.front_photo_height_px) {
      viewDimensionsPx.value.front = {
        w: proj.front_photo_width_px,
        h: proj.front_photo_height_px,
      };
    }
    try {
      viewPreviewUrls.value.front = await readCaptureViewPhotoObjectUrl(
        proj.id,
        "front",
        proj.front_photo_filename
      );
    } catch {
      // ignore
    }
  }
  if (proj.side_photo_path && proj.side_photo_filename) {
    viewFilenames.value.side = proj.side_photo_filename;
    if (proj.side_photo_width_px && proj.side_photo_height_px) {
      viewDimensionsPx.value.side = {
        w: proj.side_photo_width_px,
        h: proj.side_photo_height_px,
      };
    }
    try {
      viewPreviewUrls.value.side = await readCaptureViewPhotoObjectUrl(
        proj.id,
        "side",
        proj.side_photo_filename
      );
    } catch {
      // ignore
    }
  }
  topPxPerMm.value = proj.px_per_mm;
  if (proj.contour_result_json) {
    try {
      topContour.value = JSON.parse(proj.contour_result_json) as ContourExtractionResult;
    } catch {
      topContour.value = null;
    }
  }
  if (proj.three_view_json) {
    try {
      const tv = JSON.parse(proj.three_view_json) as StoredThreeViewData;
      frontPxPerMm.value = tv.front?.px_per_mm ?? null;
      frontContour.value = tv.front?.contour_result ?? null;
      sidePxPerMm.value = tv.side?.px_per_mm ?? null;
      sideContour.value = tv.side?.contour_result ?? null;
      heightProfile.value = tv.profile_result ?? null;
    } catch {
      // ignore
    }
  }
  if (proj.layer_design_json) {
    try {
      const ld = JSON.parse(proj.layer_design_json) as { plan?: LayerPlanResult | null };
      layerPlan.value = ld.plan ?? null;
    } catch {
      layerPlan.value = null;
    }
  }
  if (proj.nesting_design_json) {
    try {
      const nd = JSON.parse(proj.nesting_design_json) as { result?: NestingResult | null };
      nestingResult.value = nd.result ?? null;
    } catch {
      nestingResult.value = null;
    }
  }
}

async function ensureTaskCreated(): Promise<{ tId: number; pId: number }> {
  if (taskId.value && projectId.value) {
    return { tId: taskId.value, pId: projectId.value };
  }
  const preset = selectedPreset.value;
  if (!preset) {
    throw new Error("请先选择器物类型。");
  }
  const detail = await createTask({
    artifact_name: params.value.artifactName.trim() || `${preset.label}包装任务`,
    task_code: params.value.taskCode.trim() || generateAutoTaskCode(preset.key),
    artifact_type: preset.artifactType,
    length_mm: null,
    width_mm: null,
    height_mm: params.value.artifactHeightMm,
    weight_g: params.value.weightG,
    packaging_level: preset.packagingLevel,
    status: "designing",
    assignee: "向导建档",
    notes:
      captureMode.value === "scan"
        ? `通过新建向导（${preset.label}预设 · 三维扫描取型）自动创建。`
        : `通过新建向导（${preset.label}预设）自动创建。`,
    orientation_notes: `${preset.label}默认摆放朝向记录（请文保人员现场复核）。`,
    orientation_decided_by: "待文保复核",
    material_id: params.value.materialId,
    equipment_id: params.value.equipmentId,
  });
  taskId.value = detail.task.id;
  projectId.value = detail.project.id;
  try {
    const saved = await setTaskCaptureMode(detail.task.id, captureMode.value);
    if (saved) detail.task.capture_mode = saved.capture_mode ?? captureMode.value;
    else detail.task.capture_mode = captureMode.value;
  } catch {
    detail.task.capture_mode = captureMode.value;
  }
  activeTask.value = detail.task;
  activeProject.value = detail.project;
  emit("db-updated");
  await persistDraft();
  return { tId: detail.task.id, pId: detail.project.id };
}

async function uploadPhotoForView(view: WizardViewKey, file: File): Promise<void> {
  errorMessage.value = null;
  busy.value = true;
  busyText.value = `正在导入${view === "top" ? "俯视图" : view === "front" ? "正面图" : "侧面图"}…`;
  try {
    const { pId } = await ensureTaskCreated();
    const res =
      view === "top"
        ? await importCapturePhoto(pId, file)
        : await importCaptureViewPhoto(pId, view, file);
    activeProject.value = res.project;
    if (viewPreviewUrls.value[view]) {
      URL.revokeObjectURL(viewPreviewUrls.value[view]!);
    }
    viewPreviewUrls.value[view] = URL.createObjectURL(file);
    viewFilenames.value[view] = file.name;
    viewDimensionsPx.value[view] = {
      w: res.inspect.width_px,
      h: res.inspect.height_px,
    };
    if (view === "top") {
      params.value.thresholdValue = res.inspect.suggested_threshold || 128;
    }
    await persistDraft();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function handleFileInputChange(view: WizardViewKey, event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  await uploadPhotoForView(view, file);
  input.value = "";
}

async function handleLoadSamplePhotos(): Promise<void> {
  const preset = selectedPreset.value;
  if (!preset || busy.value) return;
  errorMessage.value = null;
  busy.value = true;
  busyText.value = `正在载入「${preset.label}」示例三视图…`;
  try {
    const viewsToLoad: WizardViewKey[] =
      preset.requiredViews.length >= 3 ? ["top", "front", "side"] : [...preset.recommendedViews];
    for (const v of viewsToLoad) {
      const sampleFile = await generateSyntheticSampleFile(preset.key, v);
      await uploadPhotoForView(v, sampleFile);
    }
    noticeMessage.value = `已载入「${preset.label}」示例照片（${viewsToLoad.length} 张），可直接点击下一步自动标定与识别轮廓。`;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function goStep2(): Promise<void> {
  if (!selectedPreset.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  currentStep.value = 2;
  await persistDraft();
  if (captureMode.value === "scan" && taskId.value) {
    await loadActiveScanModel();
  }
}

async function loadActiveScanModel(): Promise<void> {
  if (!taskId.value) {
    scanModel.value = null;
    scanInspectPayload.value = null;
    return;
  }
  try {
    const list = await listTaskScanModels(taskId.value);
    const chosen = list.find((item) => item.is_active) ?? list[0] ?? null;
    scanModel.value = chosen;
    if (chosen) {
      params.value.artifactHeightMm = Math.round(chosen.height_z_mm * 10) / 10;
      try {
        const preview = await loadScanModelPreview(chosen.id);
        if (preview?.model) scanModel.value = preview.model;
        scanInspectPayload.value = preview?.inspect ?? null;
      } catch {
        scanInspectPayload.value = null;
      }
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function handlePickScanModelFile(): Promise<void> {
  if (scanInspecting.value || scanImporting.value || busy.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const picked = await pickScanModelFile();
    if (!picked) return;
    await inspectScanCandidateFile(picked, 1.0, "mm (原值)", false);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function inspectScanCandidateFile(
  filePath: string,
  scaleFactor: number,
  unitNote: string,
  confirmedUnit: boolean
): Promise<void> {
  scanInspecting.value = true;
  errorMessage.value = null;
  try {
    const res = await inspectScanModelFile({
      filePath,
      scaleFactor,
      taskId: taskId.value,
      includePreview: true,
    });
    scanPendingInspect.value = res;
    scanPendingScaleFactor.value = scaleFactor;
    scanPendingUnitNote.value = unitNote;
    scanUnitChoiceConfirmed.value =
      confirmedUnit || res.inspect.unit_check.status === "ok";
  } catch (err) {
    scanPendingInspect.value = null;
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    scanInspecting.value = false;
  }
}

async function handleScanUnitChoice(scaleFactor: number, label: string): Promise<void> {
  if (!scanPendingInspect.value || scanInspecting.value) return;
  await inspectScanCandidateFile(
    scanPendingInspect.value.inspect.file_path,
    scaleFactor,
    label,
    true
  );
}

function handleCancelScanPending(): void {
  scanPendingInspect.value = null;
  scanPendingScaleFactor.value = 1.0;
  scanPendingUnitNote.value = "mm (原值)";
  scanUnitChoiceConfirmed.value = false;
  errorMessage.value = null;
}

async function handleConfirmScanImport(): Promise<void> {
  const preset = selectedPreset.value;
  const pending = scanPendingInspect.value;
  if (!preset || !pending || scanImporting.value) return;
  if (scanUnitNeedsChoice.value && !scanUnitChoiceConfirmed.value) {
    errorMessage.value = "检测到单位异常，请先点击一个换算倍率（或保持原值）确认后再导入。";
    return;
  }
  scanImporting.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const res = await createTaskAndImportScanModel({
      file_path: pending.inspect.file_path,
      artifact_name: params.value.artifactName.trim() || `${preset.label}包装任务`,
      task_code: params.value.taskCode.trim() || generateAutoTaskCode(preset.key),
      artifact_type: preset.artifactType,
      scale_factor: scanPendingScaleFactor.value,
      unit_note: scanPendingUnitNote.value,
      scanner_model: scanScannerModel.value.trim() || DEFAULT_SCANNER_MODEL,
      notes: `通过新建向导（${preset.label}预设 · 三维扫描取型）自动创建。`,
    });
    taskId.value = res.detail.task.id;
    projectId.value = res.detail.project.id;
    activeTask.value = res.detail.task;
    activeProject.value = res.detail.project;
    scanModel.value = res.model;
    scanInspectPayload.value = res.inspect;
    scanPendingInspect.value = null;
    scanUnitChoiceConfirmed.value = false;
    params.value.artifactHeightMm = Math.round(res.model.height_z_mm * 10) / 10;
    emit("db-updated");
    await persistDraft();
    // Preserve preset bindings (material / cutting equipment / weight) on the newly created task.
    try {
      const updated = await updateTask(res.detail.task.id, {
        artifact_name: res.detail.task.artifact_name,
        task_code: res.detail.task.task_code,
        artifact_type: preset.artifactType,
        length_mm: res.model.length_x_mm,
        width_mm: res.model.width_y_mm,
        height_mm: res.model.height_z_mm,
        weight_g: params.value.weightG,
        packaging_level: preset.packagingLevel,
        status: res.detail.task.status === "draft" ? "designing" : res.detail.task.status,
        assignee: res.detail.task.assignee || "向导建档",
        notes: res.detail.task.notes,
        orientation_notes: res.detail.task.orientation_notes,
        orientation_decided_by: res.detail.task.orientation_decided_by,
        material_id: params.value.materialId,
        equipment_id: params.value.equipmentId,
      });
      if (updated && updated.task) {
        activeTask.value = updated.task;
      }
    } catch {
      // Task dimensions were already stored by create_task_and_import_scan_model; preset enrichment is best-effort.
    }
    noticeMessage.value = `已按扫描模型包围盒自动填入任务长宽高：${res.model.length_x_mm.toFixed(1)} × ${res.model.width_y_mm.toFixed(1)} × ${res.model.height_z_mm.toFixed(1)} mm。`;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    scanImporting.value = false;
  }
}

function selectCaptureMode(mode: WizardCaptureMode): void {
  if (captureMode.value === mode) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  captureMode.value = mode;
  if (mode === "photo") {
    scanModel.value = null;
    scanInspectPayload.value = null;
    scanPendingInspect.value = null;
  }
}

async function goStep3(): Promise<void> {
  if (!requiredViewsSatisfied.value) {
    errorMessage.value = "请先导入本类型所需的必填视图照片。";
    return;
  }
  errorMessage.value = null;
  currentStep.value = 3;
  await persistDraft();
  await runAutoCalibrateAndContour();
}

async function runSideViewAutoExtract(
  pId: number,
  view: "front" | "side",
  fallbackPxPerMm: number
): Promise<{ pxPerMm: number; contour: ContourExtractionResult } | null> {
  if (!viewFilenames.value[view]) return null;
  try {
    // Use standard vertical 100 mm ruler calibration or inherit top scale
    const dims = viewDimensionsPx.value[view] ?? { w: 480, h: 360 };
    const p1: [number, number] = [36, Math.round(dims.h * 0.86)];
    const p2: [number, number] = [36, Math.round(dims.h * 0.86 - 100 * fallbackPxPerMm)];
    let pxPerMm = fallbackPxPerMm;
    if (p2[1] > 10 && Math.abs(p1[1] - p2[1]) >= 20) {
      const cal = await calibrateCaptureScale(p1, p2, 100);
      if (cal && cal.px_per_mm > 0) {
        pxPerMm = cal.px_per_mm;
      }
    }
    const contour = await extractViewContour({
      projectId: pId,
      viewKind: view,
      pxPerMm,
      threshold: params.value.thresholdValue,
      foregroundMode: params.value.foregroundMode,
      toleranceMm: params.value.toleranceMm,
    });
    return { pxPerMm, contour };
  } catch {
    return null;
  }
}

async function runAutoCalibrateAndContour(): Promise<void> {
  if (!projectId.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  needsManualFix.value = false;
  manualFixReason.value = null;
  busy.value = true;
  busyText.value = "正在自动标定并识别器物轮廓…";
  try {
    const pId = projectId.value;
    const calRes = await autoCalibrateCapturePhoto({
      projectId: pId,
      boardPreset: params.value.boardPreset,
      markerCenterDxMm: params.value.markerCenterDxMm,
      markerCenterDyMm: params.value.markerCenterDyMm,
      calibrationMode: "auto",
    });
    activeProject.value = calRes.project;
    autoCalibration.value = calRes.calibration;

    if (!calRes.calibration.success || !calRes.calibration.px_per_mm) {
      needsManualFix.value = true;
      manualFixReason.value =
        calRes.calibration.failure_reason ||
        "未完整识别到四角 ArUco 标记，请在下方照片上点击钢尺两端完成人工两点标定。";
      topPxPerMm.value = null;
      topContour.value = null;
      return;
    }

    topPxPerMm.value = calRes.calibration.px_per_mm;
    if (calRes.project.rectified_photo_path) {
      try {
        const rectUrl = await readCapturePhotoObjectUrl(pId, viewFilenames.value.top, true);
        if (viewPreviewUrls.value.top) URL.revokeObjectURL(viewPreviewUrls.value.top);
        viewPreviewUrls.value.top = rectUrl;
      } catch {
        // Keep existing preview URL
      }
    }

    await runContourExtractionWithCurrentScale();
  } catch (err) {
    needsManualFix.value = true;
    manualFixReason.value =
      err instanceof Error
        ? `自动标定未成功：${err.message}。请改用下方手动两点标定修正。`
        : "自动标定未成功，请改用下方手动两点标定修正。";
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function runContourExtractionWithCurrentScale(): Promise<void> {
  if (!projectId.value || !topPxPerMm.value) return;
  const pId = projectId.value;
  try {
    const res = await extractCaptureContour({
      projectId: pId,
      pxPerMm: topPxPerMm.value,
      threshold: params.value.thresholdValue,
      foregroundMode: params.value.foregroundMode,
      offsetMm: params.value.offsetMm,
      toleranceMm: params.value.toleranceMm,
      useRectified: Boolean(activeProject.value?.rectified_photo_path),
    });
    topContour.value = res;
    needsManualFix.value = false;
    manualFixReason.value = null;

    // Extract front & side contours automatically when uploaded
    if (viewFilenames.value.front) {
      const f = await runSideViewAutoExtract(pId, "front", topPxPerMm.value);
      if (f) {
        frontPxPerMm.value = f.pxPerMm;
        frontContour.value = f.contour;
      }
    }
    if (viewFilenames.value.side) {
      const s = await runSideViewAutoExtract(pId, "side", topPxPerMm.value);
      if (s) {
        sidePxPerMm.value = s.pxPerMm;
        sideContour.value = s.contour;
      }
    }

    await persistProjectSnapshot();
  } catch (err) {
    needsManualFix.value = true;
    manualFixReason.value =
      err instanceof Error
        ? `自动轮廓识别失败：${err.message}。请切换前景明暗模式或调整后重试。`
        : "自动轮廓识别失败，请人工修正。";
  }
}

function handleManualImageClick(event: MouseEvent): void {
  if (!needsManualFix.value) return;
  const img = topImgEl.value;
  if (!img) return;
  const rect = img.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;
  const dims = viewDimensionsPx.value.top ?? {
    w: img.naturalWidth || 480,
    h: img.naturalHeight || 360,
  };
  const px = ((event.clientX - rect.left) / rect.width) * dims.w;
  const py = ((event.clientY - rect.top) / rect.height) * dims.h;
  const pt: [number, number] = [Math.round(px * 10) / 10, Math.round(py * 10) / 10];
  if (!manualP1Px.value || (manualP1Px.value && manualP2Px.value)) {
    manualP1Px.value = pt;
    manualP2Px.value = null;
  } else {
    manualP2Px.value = pt;
  }
}

async function handleApplyManualCalibration(): Promise<void> {
  if (!projectId.value || !manualP1Px.value || !manualP2Px.value) {
    errorMessage.value = "请先在照片上依次点击标定尺的两个端点（P1 与 P2）。";
    return;
  }
  errorMessage.value = null;
  busy.value = true;
  busyText.value = "正在应用人工两点标定并重新识别轮廓…";
  try {
    const cal = await calibrateCaptureScale(
      manualP1Px.value,
      manualP2Px.value,
      manualRulerLengthMm.value
    );
    topPxPerMm.value = cal.px_per_mm;
    await runContourExtractionWithCurrentScale();
    if (!needsManualFix.value) {
      noticeMessage.value = `人工两点标定成功（${cal.px_per_mm.toFixed(3)} px/mm），轮廓已自动提取。`;
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function handleSwitchForegroundAndRetry(mode: ForegroundMode): Promise<void> {
  params.value.foregroundMode = mode;
  if (!topPxPerMm.value) return;
  busy.value = true;
  busyText.value = "正在重新提取轮廓…";
  try {
    await runContourExtractionWithCurrentScale();
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function goStep4(): Promise<void> {
  if (!topContour.value) {
    errorMessage.value = "请先完成标定与轮廓识别。";
    return;
  }
  errorMessage.value = null;
  currentStep.value = 4;
  await persistDraft();
  await runAutoLayerAndNesting();
}

async function runAutoLayerAndNesting(): Promise<void> {
  if (!topContour.value) return;
  errorMessage.value = null;
  busy.value = true;
  busyText.value = "正在按类型预设自动分层并排版…";
  try {
    let profileScales = null;
    let profileMode: "dual_view" | "front_only" | "side_only" | null = null;
    const frontPoly = frontContour.value?.base_contour?.polyline_mm ?? null;
    const sidePoly = sideContour.value?.base_contour?.polyline_mm ?? null;

    if ((frontPoly && frontPoly.length >= 3) || (sidePoly && sidePoly.length >= 3)) {
      try {
        const prof = await extractHeightProfile({
          artifactHeightMm: params.value.artifactHeightMm,
          sheetThicknessMm: params.value.sheetThicknessMm,
          frontPolylineMm: frontPoly,
          sidePolylineMm: sidePoly,
          topBboxMm: topContour.value.base_contour.bbox_mm,
        });
        heightProfile.value = prof;
        if (prof.success && prof.layer_scales.length > 0) {
          profileScales = prof.layer_scales;
          profileMode = prof.mode;
        }
      } catch {
        heightProfile.value = null;
      }
    }

    const plan = await generateLayerPlan({
      basePolylineMm: topContour.value.base_contour.polyline_mm,
      artifactHeightMm: params.value.artifactHeightMm,
      sheetThicknessMm: params.value.sheetThicknessMm,
      defaultOffsetMm: params.value.offsetMm,
      toleranceMm: params.value.toleranceMm,
      profileLayerScales: profileScales,
      profileMode,
    });
    layerPlan.value = plan;

    const nest = await nestLayers({
      layers: plan.layers,
      sheetLengthMm: params.value.sheetLengthMm,
      sheetWidthMm: params.value.sheetWidthMm,
      marginMm: params.value.marginMm,
      partGapMm: params.value.partGapMm,
      kerfMm: selectedEquipment.value?.kerf_mm ?? 0.2,
      allowRotation: true,
    });
    nestingResult.value = nest;

    await persistProjectSnapshot();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function handlePickThicknessChoice(thicknessMm: number): Promise<void> {
  params.value.sheetThicknessMm = thicknessMm;
  await runAutoLayerAndNesting();
  if (currentStep.value === 5) {
    await maybeGenerate3DPreview();
  }
}

async function goStep5(): Promise<void> {
  if (!layerPlan.value) {
    await runAutoLayerAndNesting();
  }
  if (!layerPlan.value) return;
  errorMessage.value = null;
  currentStep.value = 5;
  await persistDraft();
  await nextTick();
  await maybeGenerate3DPreview();
}

async function maybeGenerate3DPreview(): Promise<void> {
  hullWarning.value = null;
  if (!hasAllThreeViewsContours.value) {
    hullResult.value = null;
    dispose3DScene();
    return;
  }
  busy.value = true;
  busyText.value = "正在生成三视图近似 3D 预览…";
  try {
    const res = await generateVisualHull3D({
      topPolylineMm: topContour.value!.base_contour.polyline_mm,
      frontPolylineMm: frontContour.value!.base_contour.polyline_mm,
      sidePolylineMm: sideContour.value!.base_contour.polyline_mm,
      voxelSizeMm: 2.0,
      topPxPerMm: topPxPerMm.value,
      frontPxPerMm: frontPxPerMm.value,
      sidePxPerMm: sidePxPerMm.value,
      topCalibrated: true,
      frontCalibrated: true,
      sideCalibrated: true,
      layerPlan: layerPlan.value,
    });
    hullResult.value = res;
    await nextTick();
    renderVisualHullInThree(res);
  } catch (err) {
    hullResult.value = null;
    hullWarning.value =
      err instanceof Error ? err.message : "近似 3D 生成暂不可用，已自动展示分层二维示意。";
    dispose3DScene();
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

function decodeFloat32Base64(b64: string): Float32Array {
  const binary = window.atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Float32Array(bytes.buffer);
}

function decodeUint32Base64(b64: string): Uint32Array {
  const binary = window.atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Uint32Array(bytes.buffer);
}

function dispose3DScene(): void {
  if (threeRaf !== null) {
    cancelAnimationFrame(threeRaf);
    threeRaf = null;
  }
  if (threeControls) {
    threeControls.dispose();
    threeControls = null;
  }
  if (threeRenderer) {
    threeRenderer.dispose();
    if (threeRenderer.domElement.parentNode) {
      threeRenderer.domElement.parentNode.removeChild(threeRenderer.domElement);
    }
    threeRenderer = null;
  }
}

function renderVisualHullInThree(res: VisualHull3DResult): void {
  dispose3DScene();
  const host = preview3dHost.value;
  if (!host) return;
  try {
    const testCanvas = document.createElement("canvas");
    const gl =
      testCanvas.getContext("webgl2", { failIfMajorPerformanceCaveat: false }) ||
      testCanvas.getContext("webgl", { failIfMajorPerformanceCaveat: false });
    if (!gl) {
      webglUnavailable.value = true;
      return;
    }
    webglUnavailable.value = false;

    const w = Math.max(host.clientWidth, 320);
    const h = Math.max(host.clientHeight, 240);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    renderer.setSize(w, h);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    host.innerHTML = "";
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#f8fafc");

    const bbox = res.model_bbox_mm;
    const maxDim = Math.max(bbox.length_x_mm, bbox.width_y_mm, bbox.height_z_mm, 80);
    const camera = new THREE.PerspectiveCamera(42, w / h, 0.5, maxDim * 20);
    camera.position.set(maxDim * 1.45, maxDim * 1.25, maxDim * 1.45);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.target.set(0, bbox.height_z_mm * 0.45, 0);
    controls.update();

    scene.add(new THREE.AmbientLight(0xffffff, 0.72));
    const dirLight = new THREE.DirectionalLight(0xffffff, 0.85);
    dirLight.position.set(maxDim * 1.6, maxDim * 2.2, maxDim * 1.2);
    scene.add(dirLight);

    const rawVerts = decodeFloat32Base64(res.mesh.vertices_f32_b64);
    // Map Z-up sidecar coords (x, y, z) -> Three.js Y-up (x, z, -y)
    const verts = new Float32Array(rawVerts.length);
    for (let i = 0; i < rawVerts.length; i += 3) {
      verts[i] = rawVerts[i];
      verts[i + 1] = rawVerts[i + 2];
      verts[i + 2] = -rawVerts[i + 1];
    }
    const indices = decodeUint32Base64(res.mesh.indices_u32_b64);
    const geom = new THREE.BufferGeometry();
    geom.setAttribute("position", new THREE.BufferAttribute(verts, 3));
    geom.setIndex(new THREE.BufferAttribute(indices, 1));
    geom.computeVertexNormals();

    const mat = new THREE.MeshStandardMaterial({
      color: "#2563eb",
      transparent: true,
      opacity: 0.62,
      roughness: 0.45,
      metalness: 0.08,
      side: THREE.DoubleSide,
    });
    scene.add(new THREE.Mesh(geom, mat));

    const grid = new THREE.GridHelper(maxDim * 1.8, 12, "#94a3b8", "#e2e8f0");
    scene.add(grid);

    threeRenderer = renderer;
    threeControls = controls;

    const animate = () => {
      threeRaf = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();
  } catch {
    webglUnavailable.value = true;
    dispose3DScene();
  }
}

function buildSideState(
  pxPerMm: number | null,
  contour: ContourExtractionResult | null
): SideViewStateStored {
  return {
    p1_px: null,
    p2_px: null,
    calibration_length_mm: 100,
    px_per_mm: pxPerMm,
    calibration_reference: "vertical_board",
    threshold_value: params.value.thresholdValue,
    foreground_mode: params.value.foregroundMode,
    tolerance_mm: params.value.toleranceMm,
    contour_result: contour,
    manual_control_points_mm: null,
    edit_nodes_mode: false,
  };
}

async function persistProjectSnapshot(): Promise<void> {
  if (!projectId.value || !activeProject.value) return;
  const threeView: StoredThreeViewData = {
    front: buildSideState(frontPxPerMm.value, frontContour.value),
    side: buildSideState(sidePxPerMm.value, sideContour.value),
    profile_result: heightProfile.value,
    profile_error: null,
    use_profile_for_layers: Boolean(heightProfile.value?.success),
  };
  try {
    activeProject.value = await saveCaptureProject({
      id: projectId.value,
      name: `${params.value.taskCode} ${params.value.artifactName}`,
      calibration_p1_x_px: manualP1Px.value?.[0] ?? activeProject.value.calibration_p1_x_px,
      calibration_p1_y_px: manualP1Px.value?.[1] ?? activeProject.value.calibration_p1_y_px,
      calibration_p2_x_px: manualP2Px.value?.[0] ?? activeProject.value.calibration_p2_x_px,
      calibration_p2_y_px: manualP2Px.value?.[1] ?? activeProject.value.calibration_p2_y_px,
      calibration_length_mm: manualRulerLengthMm.value,
      px_per_mm: topPxPerMm.value,
      threshold_value: params.value.thresholdValue,
      foreground_mode: params.value.foregroundMode,
      offset_mm: params.value.offsetMm,
      tolerance_mm: params.value.toleranceMm,
      contour_result_json: topContour.value ? JSON.stringify(topContour.value) : null,
      manual_control_points_json: null,
      show_base_contour: true,
      show_offset_contour: true,
      show_bbox: true,
      edit_nodes_mode: false,
      calibration_mode: autoCalibration.value?.success ? "auto" : "manual",
      board_preset: params.value.boardPreset,
      marker_center_dx_mm: params.value.markerCenterDxMm,
      marker_center_dy_mm: params.value.markerCenterDyMm,
      calibration_params_json: autoCalibration.value ? JSON.stringify(autoCalibration.value) : null,
      layer_design_json: layerPlan.value
        ? JSON.stringify({
            artifact_height_mm: params.value.artifactHeightMm,
            material_id: params.value.materialId,
            sheet_thickness_mm: params.value.sheetThicknessMm,
            export_mode: "multi_layer",
            selected_layer_index: 1,
            show_layer_preview: true,
            plan: layerPlan.value,
          })
        : null,
      nesting_design_json: nestingResult.value
        ? JSON.stringify({
            equipment_id: params.value.equipmentId,
            sheet_length_mm: params.value.sheetLengthMm,
            sheet_width_mm: params.value.sheetWidthMm,
            margin_mm: params.value.marginMm,
            part_gap_mm: params.value.partGapMm,
            allow_rotation: true,
            forced_rotation_deg: null,
            active_sheet_index: 1,
            result: nestingResult.value,
          })
        : null,
      three_view_json: JSON.stringify(threeView),
    });
  } catch {
    // Non-fatal
  }
}

async function goStep6(): Promise<void> {
  if (!taskId.value || !liveBoxCalc.value) return;
  errorMessage.value = null;
  busy.value = true;
  busyText.value = "正在保存方案与箱体尺寸…";
  try {
    await persistProjectSnapshot();
    const preset = selectedPreset.value;
    if (activeTask.value && preset) {
      const updated = await updateTask(taskId.value, {
        artifact_name: params.value.artifactName.trim() || `${preset.label}包装任务`,
        task_code: params.value.taskCode.trim() || activeTask.value.task_code,
        artifact_type: preset.artifactType,
        length_mm: linerDimsMm.value.length,
        width_mm: linerDimsMm.value.width,
        height_mm: params.value.artifactHeightMm,
        weight_g: params.value.weightG,
        packaging_level: preset.packagingLevel,
        status: "designing",
        assignee: activeTask.value.assignee || "向导建档",
        notes: activeTask.value.notes,
        orientation_notes: activeTask.value.orientation_notes,
        orientation_decided_by: activeTask.value.orientation_decided_by,
        material_id: params.value.materialId,
        equipment_id: params.value.equipmentId,
      });
      activeTask.value = updated.task;
    }

    const boxSaved = await saveTaskBoxDesign({
      task_id: taskId.value,
      liner_length_mm: linerDimsMm.value.length,
      liner_width_mm: linerDimsMm.value.width,
      liner_height_mm: linerDimsMm.value.height,
      side_buffer_mm: Number(params.value.sideBufferMm),
      vertical_buffer_mm: Number(params.value.verticalBufferMm),
      wall_thickness_mm: Number(params.value.wallThicknessMm),
      lid_height_ratio: Number(params.value.lidHeightPct) / 100,
      selected_box_type: params.value.boxType,
      liner_source: layerPlan.value ? "layer_plan" : "contour",
      label_orientation: params.value.orientation,
      label_fragile: params.value.fragile,
      actor: "向导建档",
    });
    activeTask.value = boxSaved.task;
    emit("db-updated");
    currentStep.value = 6;
    await persistDraft();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function handleGenerateJobSheet(): Promise<void> {
  if (!projectId.value || busy.value) return;
  errorMessage.value = null;
  busy.value = true;
  busyText.value = "正在生成单页 A4 生产作业单 PDF…";
  try {
    const defaultName = `${params.value.taskCode}_${params.value.artifactName}_作业单.pdf`;
    const savePath = await pickJobSheetPdfPath(defaultName);
    if (!savePath) return;
    const res = await generateJobSheetPdf({
      outputPath: savePath,
      projectId: projectId.value,
      taskCode: params.value.taskCode,
      projectName: params.value.artifactName,
      contourSummary: topContour.value,
      material: selectedMaterial.value,
      equipment: selectedEquipment.value,
      layerPlan: layerPlan.value,
      nestingResult: nestingResult.value,
      boxDesign: liveBoxCalc.value,
      offsetMm: params.value.offsetMm,
      toleranceMm: params.value.toleranceMm,
      calibrationMode: autoCalibration.value?.success ? "auto" : "manual",
      pxPerMm: topPxPerMm.value,
    });
    lastJobSheet.value = res;
    noticeMessage.value = `作业单已生成：${res.file_path}（A4 ${res.page_width_mm}×${res.page_height_mm} mm，含箱体尺寸与二维码）。`;
    await clearDraft();
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

async function handleExportDxf(): Promise<void> {
  if (!nestingResult.value || busy.value) return;
  errorMessage.value = null;
  busy.value = true;
  busyText.value = "正在导出排版切割 DXF…";
  try {
    const savePath = await pickDxfSavePath(`${params.value.taskCode}_排版切割.dxf`);
    if (!savePath) return;
    lastDxfExport.value = await exportNestedDxf({
      outputPath: savePath,
      nestingResult: nestingResult.value,
      projectName: params.value.artifactName,
      taskCode: params.value.taskCode,
      materialName: selectedMaterial.value?.name ?? "",
      materialStatus: selectedMaterial.value?.status ?? "active",
      equipmentName: selectedEquipment.value?.name ?? "",
    });
    noticeMessage.value = `已导出排版 DXF：${lastDxfExport.value.primary_path}`;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
    busyText.value = "";
  }
}

function polylinePointsAttr(pts: [number, number][] | undefined): string {
  if (!pts?.length) return "";
  return pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
}

function revokePreviewUrls(): void {
  for (const key of ["top", "front", "side"] as WizardViewKey[]) {
    if (viewPreviewUrls.value[key]) {
      URL.revokeObjectURL(viewPreviewUrls.value[key]!);
      viewPreviewUrls.value[key] = null;
    }
    viewFilenames.value[key] = null;
    viewDimensionsPx.value[key] = null;
  }
}

// Live preview recalculation whenever Advanced Settings change
watch(
  () => ({
    offsetMm: params.value.offsetMm,
    toleranceMm: params.value.toleranceMm,
    thresholdValue: params.value.thresholdValue,
    foregroundMode: params.value.foregroundMode,
    sheetThicknessMm: params.value.sheetThicknessMm,
    artifactHeightMm: params.value.artifactHeightMm,
    sheetLengthMm: params.value.sheetLengthMm,
    sheetWidthMm: params.value.sheetWidthMm,
    marginMm: params.value.marginMm,
    partGapMm: params.value.partGapMm,
    materialId: params.value.materialId,
    equipmentId: params.value.equipmentId,
  }),
  (nextVal, prevVal) => {
    if (suppressAdvancedWatch || !selectedPresetKey.value) return;
    if (recalcTimer) clearTimeout(recalcTimer);
    recalcTimer = setTimeout(async () => {
      await persistDraft();
      const contourChanged =
        nextVal.offsetMm !== prevVal.offsetMm ||
        nextVal.toleranceMm !== prevVal.toleranceMm ||
        nextVal.thresholdValue !== prevVal.thresholdValue ||
        nextVal.foregroundMode !== prevVal.foregroundMode;
      if (currentStep.value >= 3 && topPxPerMm.value && contourChanged) {
        await runContourExtractionWithCurrentScale();
      }
      if (currentStep.value >= 4 && topContour.value) {
        await runAutoLayerAndNesting();
      }
      if (currentStep.value === 5 && hasAllThreeViewsContours.value) {
        await maybeGenerate3DPreview();
      }
    }, 220);
  }
);

watch(
  () => [
    params.value.sideBufferMm,
    params.value.verticalBufferMm,
    params.value.wallThicknessMm,
    params.value.lidHeightPct,
    params.value.boxType,
    params.value.weightG,
    params.value.artifactName,
    params.value.taskCode,
  ],
  () => {
    if (!suppressAdvancedWatch && selectedPresetKey.value) {
      void persistDraft();
    }
  }
);

onMounted(async () => {
  loadingCatalog.value = true;
  try {
    const [mats, eqs, scanProfiles] = await Promise.all([
      listMaterials(),
      listEquipment(),
      listScannerEquipment(),
    ]);
    materials.value = mats;
    // Scanner profiles are bound via the 3D scan import panel, not the cutting equipment preset.
    equipmentList.value = eqs.filter((e) => e.equipment_type !== "scanner");
    scanScannerProfiles.value = scanProfiles;
    scanScannerModel.value = pickDefaultScannerModel(scanProfiles, scanScannerModel.value);
  } catch {
    // Non-fatal
  } finally {
    loadingCatalog.value = false;
  }

  if (props.initialDraftJson) {
    try {
      const parsed = JSON.parse(props.initialDraftJson) as WizardDraftState;
      if (parsed && parsed.version === 1 && parsed.presetKey) {
        savedDraftBanner.value = parsed;
      }
    } catch {
      savedDraftBanner.value = null;
    }
  }
});

onBeforeUnmount(() => {
  if (recalcTimer) clearTimeout(recalcTimer);
  dispose3DScene();
  revokePreviewUrls();
});
</script>

<template>
  <div class="wizard-page" data-testid="wizard-workspace">
    <div class="wizard-shell">
      <!-- Top header with linear stepper & draft-exit button -->
      <header class="wizard-header">
        <div>
          <h2 class="wizard-title">新建包装任务向导</h2>
          <p class="wizard-sub">
            少步骤向导：选类型与取型方式后一路自动推进，每步一句话说明，进度实时可见（单位 mm）。
          </p>
        </div>
        <div class="wizard-header-actions">
          <button
            v-if="selectedPresetKey && currentStep < 6"
            type="button"
            class="btn-secondary"
            data-testid="wizard-save-draft-btn"
            @click="handleSaveDraftAndExit"
          >
            保存草稿稍后续做
          </button>
          <button
            type="button"
            class="btn-ghost"
            @click="emit('open-tab', 'tasks')"
          >
            切换到熟手工作区 →
          </button>
        </div>
      </header>

      <!-- Compact stage stepper + visible numeric progress -->
      <ol
        class="stepper"
        aria-label="向导进度"
        :data-total="totalStages"
        :data-current="currentStage"
      >
        <li
          v-for="s in wizardSteps"
          :key="s.stage"
          :class="[
            'step-node',
            {
              active: currentStage === s.stage,
              done: currentStage > s.stage,
            },
          ]"
        >
          <span class="step-dot">{{ currentStage > s.stage ? "✓" : s.stage }}</span>
          <span class="step-label">{{ s.title }}</span>
        </li>
      </ol>
      <div class="wizard-progress" data-testid="wizard-progress">
        <div class="wizard-progress-meta">
          <span>第 {{ currentStage }} / {{ totalStages }} 步 · {{ currentStageTitle }}</span>
          <strong>{{ progressPct }}%</strong>
        </div>
        <div
          class="wizard-progress-track"
          role="progressbar"
          :aria-valuenow="progressPct"
          aria-valuemin="0"
          aria-valuemax="100"
        >
          <span class="wizard-progress-fill" :style="{ width: `${progressPct}%` }" />
        </div>
      </div>

      <!-- Resume saved draft banner -->
      <div
        v-if="savedDraftBanner && currentStep === 1"
        class="draft-banner"
        data-testid="wizard-draft-banner"
      >
        <div>
          <strong>检测到未完成的向导草稿：</strong>
          <span>
            {{ findArtifactPreset(savedDraftBanner.presetKey)?.label ?? "包装任务" }} ·
            {{ savedDraftBanner.params.taskCode }} · 停在第 {{ savedDraftBanner.step }} 步（保存于
            {{ savedDraftBanner.savedAt }}）
          </span>
        </div>
        <div class="draft-banner-actions">
          <button
            type="button"
            class="btn-primary btn-sm"
            data-testid="wizard-resume-draft-btn"
            @click="handleResumeSavedDraft"
          >
            继续上次草稿
          </button>
          <button type="button" class="btn-secondary btn-sm" @click="handleStartFresh">
            丢弃并重新开始
          </button>
        </div>
      </div>

      <div v-if="errorMessage" class="alert alert-err" role="alert">
        {{ errorMessage }}
      </div>
      <div v-if="noticeMessage" class="alert alert-ok">
        {{ noticeMessage }}
      </div>
      <div v-if="busy" class="busy-bar">
        <span class="spinner" aria-hidden="true" />
        <span>{{ busyText || "处理中…" }}</span>
      </div>

      <!-- STEP 1: 选器物类型 -->
      <section v-if="currentStep === 1" class="step-card" data-testid="wizard-step-1">
        <div class="step-head">
          <h3>第 1 步 / 共 {{ totalStages }} 步：选择器物类型与取型方式</h3>
          <p class="step-desc">先点选最接近当前文物的类型，再决定「拍照三视图」或「三维扫描模型」取型；其余预设自动带出。</p>
        </div>

        <div class="preset-grid">
          <button
            v-for="preset in ARTIFACT_TYPE_PRESETS"
            :key="preset.key"
            type="button"
            :class="['preset-card', { selected: selectedPresetKey === preset.key }]"
            :data-testid="`wizard-type-${preset.key}`"
            @click="selectPresetCard(preset)"
          >
            <div class="preset-card-top">
              <span class="preset-icon" aria-hidden="true">
                <svg viewBox="0 0 44 44" width="36" height="36">
                  <rect
                    v-if="preset.key === 'flat_painting'"
                    x="5"
                    y="12"
                    width="34"
                    height="20"
                    rx="3"
                    fill="#dbeafe"
                    stroke="#2563eb"
                    stroke-width="2"
                  />
                  <path
                    v-else-if="preset.key === 'low_porcelain'"
                    d="M6 18 L38 18 L32 30 L12 30 Z"
                    fill="#d1fae5"
                    stroke="#059669"
                    stroke-width="2"
                  />
                  <path
                    v-else-if="preset.key === 'vase'"
                    d="M17 7 L27 7 L29 14 L34 25 L31 37 L13 37 L10 25 L15 14 Z"
                    fill="#e0f2fe"
                    stroke="#0284c7"
                    stroke-width="2"
                  />
                  <path
                    v-else-if="preset.key === 'bronze_large'"
                    d="M10 10 L15 10 L16 15 L28 15 L29 10 L34 10 L36 26 L31 36 L26 36 L25 29 L19 29 L18 36 L13 36 L8 26 Z"
                    fill="#fef3c7"
                    stroke="#b45309"
                    stroke-width="2"
                  />
                  <polygon
                    v-else
                    points="10,15 26,9 36,18 33,34 15,36 7,25"
                    fill="#fee2e2"
                    stroke="#b83b2a"
                    stroke-width="2"
                  />
                </svg>
              </span>
              <div class="preset-head-text">
                <strong>{{ preset.label }}</strong>
                <span class="view-count-tag">
                  {{
                    preset.requiredViews.length === 1
                      ? preset.recommendedViews.length > 1
                        ? "俯视必拍 · 正面建议"
                        : "仅需俯视图"
                      : "需俯 + 正 + 侧三视图"
                  }}
                </span>
              </div>
            </div>
            <p class="preset-tagline">{{ preset.tagline }}</p>
            <div class="preset-meta-pills">
              <span>{{ preset.materialPreferredName }}</span>
              <span>{{ preset.thicknessComboLabel }}</span>
              <span>间隙 {{ preset.offsetMm }} mm</span>
              <span>{{ preset.equipmentPreferredName }}</span>
              <span>
                {{ BOX_TYPE_META[preset.boxType].label }} · 余量 {{ preset.sideBufferMm }}/{{
                  preset.verticalBufferMm
                }}
                mm
              </span>
            </div>
          </button>
        </div>

        <div v-if="selectedPreset" class="preset-summary-bar">
          <div>
            已选<strong>「{{ selectedPreset.label }}」</strong>：已自动填好材料（{{
              selectedPreset.materialPreferredName
            }}）、板厚（{{ selectedPreset.sheetThicknessMm }} mm）、留边间隙（{{
              selectedPreset.offsetMm
            }}
            mm）、设备（{{ selectedPreset.equipmentPreferredName }}）与箱体余量（四周
            {{ selectedPreset.sideBufferMm }} mm / 上下 {{ selectedPreset.verticalBufferMm }} mm）。
          </div>
          <ActionButton
            type="button"
            class="btn-primary"
            data-testid="wizard-next-step1"
            :disabled="!selectedPreset || loadingCatalog"
            @click="goStep2"
          >
            {{ captureMode === "scan" ? "下一步：导入扫描模型 →" : "下一步：拍/导入三视图 →" }}
          </ActionButton>
        </div>

        <div
          v-if="selectedPreset"
          class="capture-mode-block"
          data-testid="wizard-capture-mode"
        >
          <div class="capture-mode-title">取型方式（选类型后二选一）</div>
          <div class="capture-mode-grid">
            <button
              type="button"
              :class="['capture-mode-card', { active: captureMode === 'photo' }]"
              data-testid="wizard-mode-photo"
              @click="selectCaptureMode('photo')"
            >
              <strong>拍照三视图</strong>
              <span>拍/导入正俯、正面、侧面照片，自动标定、提取轮廓并逐层排版。</span>
            </button>
            <button
              type="button"
              :class="['capture-mode-card', { active: captureMode === 'scan' }]"
              data-testid="wizard-mode-scan"
              @click="selectCaptureMode('scan')"
            >
              <strong>三维扫描（导入扫描模型）</strong>
              <span>导入 STL / OBJ / PLY 模型，自动用包围盒长宽高回填任务尺寸。</span>
            </button>
          </div>
        </div>
      </section>

      <!-- STEP 2: 取型资料（拍照三视图 或 三维扫描模型导入） -->
      <section v-else-if="currentStep === 2 && selectedPreset" class="step-card" data-testid="wizard-step-2">
        <div class="step-head">
          <div>
            <h3 v-if="captureMode === 'scan'">
              {{
                scanModel
                  ? `第 ${currentStage} 步 / 共 ${totalStages} 步：核对扫描模型尺寸并建档`
                  : `第 ${currentStage} 步 / 共 ${totalStages} 步：导入三维扫描模型（${selectedPreset.label}）`
              }}
            </h3>
            <h3 v-else>第 2 步 / 共 {{ totalStages }} 步：拍 / 导入三视图（{{ selectedPreset.label }}）</h3>
            <p v-if="captureMode === 'scan'" class="step-desc">
              从设备库选择扫描仪型号后导入 STL / OBJ / PLY，包围盒长宽高会自动写入任务。
            </p>
            <p v-else class="step-desc">{{ selectedPreset.viewGuidance }}</p>
          </div>
          <ActionButton
            v-if="captureMode === 'photo'"
            type="button"
            class="btn-secondary"
            data-testid="wizard-load-sample-photos"
            :loading="busy"
            @click="handleLoadSamplePhotos"
          >
            载入本类型示例图（快速体验）
          </ActionButton>
        </div>

        <template v-if="captureMode === 'photo'">
        <div class="views-grid">
          <div
            v-for="view in (['top', 'front', 'side'] as WizardViewKey[])"
            :key="view"
            :class="[
              'view-upload-card',
              {
                required: selectedPreset.requiredViews.includes(view),
                uploaded: Boolean(viewFilenames[view]),
              },
            ]"
            :data-testid="`wizard-view-card-${view}`"
          >
            <div class="view-card-head">
              <strong>
                {{ view === "top" ? "俯视图（Top）" : view === "front" ? "正面图（Front）" : "侧面图（Side）" }}
              </strong>
              <span
                :class="[
                  'req-badge',
                  selectedPreset.requiredViews.includes(view)
                    ? 'req-must'
                    : selectedPreset.recommendedViews.includes(view)
                      ? 'req-rec'
                      : 'req-opt',
                ]"
              >
                {{
                  selectedPreset.requiredViews.includes(view)
                    ? "必传"
                    : selectedPreset.recommendedViews.includes(view)
                      ? "建议"
                      : "可选"
                }}
              </span>
            </div>
            <p class="view-tip">{{ selectedPreset.photoTips[view] }}</p>

            <div class="view-thumb-box">
              <img
                v-if="viewPreviewUrls[view]"
                :src="viewPreviewUrls[view]!"
                :alt="view"
                class="view-thumb-img"
              />
              <div v-else class="view-thumb-placeholder">尚未导入照片</div>
            </div>

            <div class="view-upload-footer">
              <span v-if="viewFilenames[view]" class="file-ok">✓ {{ viewFilenames[view] }}</span>
              <label class="file-pick-btn">
                <input
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  class="sr-only"
                  :data-testid="`wizard-file-input-${view}`"
                  @change="(e) => handleFileInputChange(view, e)"
                />
                {{ viewFilenames[view] ? "重新选择照片" : "选择 / 导入照片" }}
              </label>
            </div>
          </div>
        </div>

        <div class="step-footer">
          <button type="button" class="btn-secondary" @click="currentStep = 1">← 上一步</button>
          <ActionButton
            type="button"
            class="btn-primary"
            data-testid="wizard-next-step2"
            :disabled="!requiredViewsSatisfied || busy"
            @click="goStep3"
          >
            下一步：自动标定与轮廓识别 →
          </ActionButton>
        </div>
        </template>

        <template v-else>
          <div class="wizard-scan-block" data-testid="wizard-scan-import">
            <div class="wizard-scan-controls">
              <label class="wizard-scan-scanner">
                <span>绑定扫描仪型号（设备库）</span>
                <select
                  v-model="scanScannerModel"
                  class="wizard-select"
                  data-testid="wizard-scan-scanner-select"
                  :disabled="scanImporting"
                >
                  <option v-for="name in scanScannerChoices" :key="name" :value="name">
                    {{ name }}
                  </option>
                </select>
              </label>
              <ActionButton
                type="button"
                class="btn-primary"
                data-testid="wizard-scan-import-btn"
                :loading="scanInspecting"
                loading-text="解析中…"
                :disabled="scanImporting"
                @click="handlePickScanModelFile"
              >
                导入 STL / OBJ / PLY
              </ActionButton>
            </div>
            <p class="wizard-scan-hint">
              复用任务三维扫描的解析与单位校验逻辑：导入前需确认单位，导入后自动建档并回填长宽高（mm）。
            </p>

            <section
              v-if="scanPendingInspect"
              class="wizard-scan-pending"
              :class="{ 'pending-warn': scanUnitNeedsChoice }"
              data-testid="wizard-scan-pending-import"
            >
              <div class="pending-head">
                <div>
                  <strong>待确认导入：{{ scanPendingInspect.inspect.filename }}</strong>
                  <span class="pending-meta">
                    {{ scanPendingInspect.inspect.file_format.toUpperCase() }} ·
                    {{ scanPendingInspect.inspect.vertex_count.toLocaleString() }} 顶点 ·
                    {{ scanPendingInspect.inspect.face_count.toLocaleString() }} 三角面 ·
                    {{ formatScanBytes(scanPendingInspect.inspect.file_size_bytes) }}
                  </span>
                </div>
                <button type="button" class="btn-ghost btn-sm" @click="handleCancelScanPending">取消</button>
              </div>

              <div
                v-if="scanPendingInspect.inspect.unit_check.status === 'warning'"
                class="wizard-unit-warning"
                data-testid="wizard-scan-unit-warning"
              >
                <strong>{{ scanPendingInspect.inspect.unit_check.title }}</strong>
                <p>{{ scanPendingInspect.inspect.unit_check.message }}</p>
                <div class="wizard-unit-options">
                  <button
                    v-for="opt in scanPendingInspect.inspect.unit_check.options"
                    :key="opt.scale_factor"
                    type="button"
                    :class="[
                      'wizard-unit-opt',
                      {
                        selected:
                          scanUnitChoiceConfirmed &&
                          Math.abs(scanPendingScaleFactor - opt.scale_factor) < 1e-6,
                      },
                    ]"
                    :disabled="scanInspecting"
                    @click="handleScanUnitChoice(opt.scale_factor, opt.label)"
                  >
                    <strong>{{ opt.label }}{{ opt.recommended ? "（推荐）" : "" }}</strong>
                    <span>
                      {{ opt.preview_bbox_mm.length_x_mm.toFixed(1) }} ×
                      {{ opt.preview_bbox_mm.width_y_mm.toFixed(1) }} ×
                      {{ opt.preview_bbox_mm.height_z_mm.toFixed(1) }} mm
                    </span>
                  </button>
                </div>
              </div>
              <div v-else class="wizard-unit-ok">
                ✓ 单位校验正常（mm）：包围盒
                {{ scanPendingInspect.inspect.bbox_mm.length_x_mm.toFixed(1) }} ×
                {{ scanPendingInspect.inspect.bbox_mm.width_y_mm.toFixed(1) }} ×
                {{ scanPendingInspect.inspect.bbox_mm.height_z_mm.toFixed(1) }} mm
              </div>

              <div class="pending-actions">
                <ActionButton
                  type="button"
                  class="btn-primary"
                  data-testid="wizard-scan-confirm-import"
                  :loading="scanImporting"
                  loading-text="导入建档中…"
                  :disabled="scanInspecting || (scanUnitNeedsChoice && !scanUnitChoiceConfirmed)"
                  @click="handleConfirmScanImport"
                >
                  {{
                    scanUnitNeedsChoice && !scanUnitChoiceConfirmed
                      ? "请先点击上方换算选项确认单位"
                      : `确认导入并存入任务（${scanPendingUnitNote}）`
                  }}
                </ActionButton>
                <button
                  type="button"
                  class="btn-secondary"
                  :disabled="scanImporting"
                  @click="handleCancelScanPending"
                >
                  取消
                </button>
              </div>
            </section>

            <div
              v-if="scanDisplayedBbox && scanDisplayedInspect"
              class="wizard-scan-preview"
              data-testid="wizard-scan-preview"
            >
              <ScanModel3DViewer
                :preview-mesh="scanDisplayedMesh"
                :bbox-mm="scanDisplayedBbox"
                :model-label="scanDisplayedLabel"
              />
              <div v-if="scanDimComparison" class="wizard-scan-compare" data-testid="wizard-scan-dim-compare">
                <div class="wizard-scan-compare-title">包围盒尺寸与任务尺寸核对（mm）</div>
                <div
                  v-for="row in scanDimComparison"
                  :key="row.key"
                  :class="['wizard-scan-compare-row', { warn: row.exceeds }]"
                >
                  <span>{{ row.label }}</span>
                  <strong>{{ row.model.toFixed(1) }}</strong>
                  <span>任务：{{ row.taskVal !== null ? row.taskVal.toFixed(1) : "待写入" }}</span>
                  <span v-if="row.exceeds" class="warn-tag">偏差超 {{ SCAN_DIM_DEVIATION_WARN_MM }} mm</span>
                </div>
              </div>
            </div>

            <div
              v-if="scanModel"
              class="wizard-scan-dims"
              data-testid="wizard-scan-dims-summary"
            >
              <strong>✓ 已按扫描模型包围盒自动填入任务长宽高</strong>
              <span>
                长 X {{ (activeTask?.length_mm ?? scanModel.length_x_mm).toFixed(1) }} × 宽 Y
                {{ (activeTask?.width_mm ?? scanModel.width_y_mm).toFixed(1) }} × 高 Z
                {{ (activeTask?.height_mm ?? scanModel.height_z_mm).toFixed(1) }} mm · 扫描仪：{{ scanModel.scanner_model }}
              </span>
            </div>
          </div>

          <div class="step-footer">
            <button type="button" class="btn-secondary" @click="currentStep = 1">
              ← 上一步：重选取型方式
            </button>
            <div class="footer-right-actions">
              <button
                v-if="taskId"
                type="button"
                class="btn-secondary"
                data-testid="wizard-scan-open-task"
                @click="emit('open-task', taskId!)"
              >
                打开任务详情
              </button>
              <button
                v-if="activeTask"
                type="button"
                class="btn-primary"
                data-testid="wizard-scan-open-capture"
                @click="emit('open-task-design', activeTask!, 'scan')"
              >
                去取型页查看扫描模型 →
              </button>
            </div>
          </div>
        </template>
      </section>

      <!-- STEP 3 (same stage 2 as above): 自动标定与轮廓识别 -->
      <section v-else-if="currentStep === 3 && selectedPreset" class="step-card" data-testid="wizard-step-3">
        <div class="step-head">
          <div>
            <h3>自动标定与轮廓识别</h3>
            <p class="step-desc">
              自动完成标定与轮廓提取；仅在识别失败时才展开人工修正。
            </p>
          </div>
          <div class="head-inline-actions">
            <button
              v-if="!needsManualFix && topContour"
              type="button"
              class="btn-ghost btn-sm"
              @click="needsManualFix = true"
            >
              需要手动微调？
            </button>
            <ActionButton
              type="button"
              class="btn-secondary btn-sm"
              :loading="busy"
              @click="runAutoCalibrateAndContour"
            >
              重新自动识别
            </ActionButton>
          </div>
        </div>

        <div class="calib-layout">
          <div class="calib-stage">
            <div class="stage-canvas-wrap" @click="handleManualImageClick">
              <img
                v-if="viewPreviewUrls.top"
                ref="topImgEl"
                :src="viewPreviewUrls.top"
                alt="俯视图预览"
                class="stage-photo"
              />
              <svg
                v-if="topContour && !needsManualFix"
                class="stage-overlay"
                :viewBox="`0 0 ${topContour.image_width_mm} ${topContour.image_height_mm}`"
                preserveAspectRatio="none"
              >
                <polygon
                  :points="polylinePointsAttr(topContour.base_contour.polyline_mm)"
                  fill="rgba(37, 99, 235, 0.14)"
                  stroke="#2563eb"
                  stroke-width="1.6"
                />
                <polygon
                  v-if="topContour.offset_contour"
                  :points="polylinePointsAttr(topContour.offset_contour.polyline_mm)"
                  fill="none"
                  stroke="#dc2626"
                  stroke-width="1.6"
                  stroke-dasharray="4 3"
                />
              </svg>
              <!-- Manual 2-point markers when fixing -->
              <svg
                v-if="needsManualFix && viewDimensionsPx.top"
                class="stage-overlay"
                :viewBox="`0 0 ${viewDimensionsPx.top.w} ${viewDimensionsPx.top.h}`"
                preserveAspectRatio="none"
              >
                <line
                  v-if="manualP1Px && manualP2Px"
                  :x1="manualP1Px[0]"
                  :y1="manualP1Px[1]"
                  :x2="manualP2Px[0]"
                  :y2="manualP2Px[1]"
                  stroke="#dc2626"
                  stroke-width="2.5"
                />
                <circle v-if="manualP1Px" :cx="manualP1Px[0]" :cy="manualP1Px[1]" r="6" fill="#dc2626" />
                <circle v-if="manualP2Px" :cx="manualP2Px[0]" :cy="manualP2Px[1]" r="6" fill="#2563eb" />
              </svg>
            </div>
            <div class="stage-legend">
              <span><i class="swatch swatch-blue" /> 实测外廓</span>
              <span><i class="swatch swatch-red" /> 切割外扩（+{{ params.offsetMm }} mm）</span>
              <span v-if="frontContour">✓ 正面轮廓已提取</span>
              <span v-if="sideContour">✓ 侧面轮廓已提取</span>
            </div>
          </div>

          <div class="calib-info-col">
            <!-- Success state -->
            <div v-if="!needsManualFix && topContour" class="status-panel status-ok" data-testid="wizard-calib-success">
              <h4>✓ 自动标定与轮廓识别完成</h4>
              <dl class="kv-list">
                <dt>标定比例</dt>
                <dd>{{ topPxPerMm?.toFixed(3) }} px/mm</dd>
                <dt>器物外廓</dt>
                <dd>
                  {{ topContour.base_contour.bbox_mm.width_mm.toFixed(1) }} ×
                  {{ topContour.base_contour.bbox_mm.height_mm.toFixed(1) }} mm
                </dd>
                <dt>含间隙槽口</dt>
                <dd>
                  {{
                    (
                      topContour.offset_contour?.bbox_mm.width_mm ??
                      topContour.base_contour.bbox_mm.width_mm
                    ).toFixed(1)
                  }}
                  ×
                  {{
                    (
                      topContour.offset_contour?.bbox_mm.height_mm ??
                      topContour.base_contour.bbox_mm.height_mm
                    ).toFixed(1)
                  }}
                  mm（外扩 {{ params.offsetMm }} mm）
                </dd>
                <dt>已识别视图</dt>
                <dd>
                  俯视图{{ frontContour ? " + 正面图" : "" }}{{ sideContour ? " + 侧面图" : "" }}
                </dd>
              </dl>
            </div>

            <!-- Failure-only manual correction panel (choice-driven, zero required inputs) -->
            <div v-else-if="needsManualFix" class="status-panel status-warn" data-testid="wizard-manual-fix-panel">
              <h4>需要人工修正标定或轮廓</h4>
              <p class="fix-reason">{{ manualFixReason || "自动标定或轮廓识别未达到置信度，请按以下步骤修正。" }}</p>

              <div class="fix-block">
                <div class="fix-label">1. 点击左侧照片上标定尺两端（P1 / P2）并选择尺长</div>
                <div class="choice-row">
                  <button
                    v-for="len in RULER_CHOICES_MM"
                    :key="len"
                    type="button"
                    :class="['choice-chip', { active: manualRulerLengthMm === len }]"
                    @click="manualRulerLengthMm = len"
                  >
                    {{ len }} mm
                  </button>
                </div>
                <div class="fix-status">
                  点选状态：P1 {{ manualP1Px ? "✓" : "待点选" }} · P2 {{ manualP2Px ? "✓" : "待点选" }}
                </div>
                <ActionButton
                  type="button"
                  class="btn-primary btn-sm"
                  data-testid="wizard-apply-manual-calib"
                  :disabled="!manualP1Px || !manualP2Px || busy"
                  @click="handleApplyManualCalibration"
                >
                  应用两点标定并重新识别
                </ActionButton>
              </div>

              <div v-if="topPxPerMm" class="fix-block">
                <div class="fix-label">2. 若前景与背景对比偏弱，可切换识别模式</div>
                <div class="choice-row">
                  <button
                    v-for="fg in FOREGROUND_CHOICES"
                    :key="fg.value"
                    type="button"
                    :class="['choice-chip', { active: params.foregroundMode === fg.value }]"
                    @click="handleSwitchForegroundAndRetry(fg.value)"
                  >
                    {{ fg.label }}
                  </button>
                </div>
              </div>

              <div v-if="activeTask" class="fix-block">
                <button
                  type="button"
                  class="btn-secondary btn-sm"
                  @click="emit('open-task-design', activeTask!)"
                >
                  去「取型」工作区拖点精修 →
                </button>
              </div>
            </div>
          </div>
        </div>

        <div class="step-footer">
          <button type="button" class="btn-secondary" @click="currentStep = 2">← 上一步</button>
          <ActionButton
            type="button"
            class="btn-primary"
            data-testid="wizard-next-step3"
            :disabled="!topContour || busy"
            @click="goStep4"
          >
            下一步：自动分层与排版 →
          </ActionButton>
        </div>
      </section>

      <!-- STEP 4: 自动分层与排版 -->
      <section v-else-if="currentStep === 4 && selectedPreset" class="step-card" data-testid="wizard-step-4">
        <div class="step-head">
          <div>
            <h3>第 3 步 / 共 {{ totalStages }} 步：自动分层与排版（按「{{ selectedPreset.label }}」预设）</h3>
            <p class="step-desc">
              已按预设材料与设备自动配层排版，点选板厚即可切换方案并即时生效。
            </p>
          </div>
          <div class="choice-row" aria-label="快速切换板厚规格">
            <span class="choice-prefix">板厚选择：</span>
            <button
              v-for="th in availableThicknessesMm"
              :key="th"
              type="button"
              :class="['choice-chip', { active: params.sheetThicknessMm === th }]"
              :data-testid="`wizard-thickness-chip-${th}`"
              @click="handlePickThicknessChoice(th)"
            >
              {{ th }} mm
            </button>
          </div>
        </div>

        <div v-if="layerPlan && nestingResult" class="layer-nest-grid">
          <!-- Layer stack visual cards -->
          <div class="panel-box">
            <div class="panel-title">
              内衬分层方案（共 {{ layerPlan.layer_count }} 层 · 总高
              {{ layerPlan.total_liner_height_mm.toFixed(1) }} mm）
            </div>
            <div class="layer-stack-list">
              <div
                v-for="lyr in [...layerPlan.layers].reverse()"
                :key="lyr.layer_index"
                class="layer-pill-row"
              >
                <span class="layer-code-tag">{{ lyr.layer_code }}</span>
                <div class="layer-bar-wrap">
                  <div
                    class="layer-bar-fill"
                    :style="{ width: `${Math.max(24, Math.round((lyr.scale_ratio || 1) * 100))}%` }"
                  >
                    {{ Math.round((lyr.scale_ratio || 1) * 100) }}%
                  </div>
                </div>
                <span class="layer-dim-text">
                  Z {{ lyr.z_start_mm }}–{{ lyr.z_end_mm }} mm · {{ lyr.bbox_mm.width_mm.toFixed(0) }}×{{
                    lyr.bbox_mm.height_mm.toFixed(0)
                  }}
                  mm
                </span>
              </div>
            </div>
          </div>

          <!-- Nesting SVG preview -->
          <div class="panel-box">
            <div class="panel-title">
              板材排版预览（{{ nestingResult.sheet_count }} 张 ·
              {{ nestingResult.sheet_length_mm }}×{{ nestingResult.sheet_width_mm }} mm · 利用率
              {{ nestingResult.overall_utilization_pct.toFixed(1) }}%）
            </div>
            <div v-if="nestingResult.sheets[0]" class="nest-svg-wrap">
              <svg
                class="nest-svg"
                :viewBox="`0 0 ${nestingResult.sheets[0].sheet_length_mm} ${nestingResult.sheets[0].sheet_width_mm}`"
              >
                <rect
                  x="0"
                  y="0"
                  :width="nestingResult.sheets[0].sheet_length_mm"
                  :height="nestingResult.sheets[0].sheet_width_mm"
                  fill="#ffffff"
                  stroke="#334155"
                  stroke-width="6"
                />
                <g v-for="part in nestingResult.sheets[0].parts" :key="part.layer_index">
                  <polygon
                    :points="polylinePointsAttr(part.placed_polyline_mm)"
                    fill="rgba(37, 99, 235, 0.22)"
                    stroke="#1d4ed8"
                    stroke-width="4"
                  />
                  <text
                    :x="part.x_mm + part.placed_width_mm / 2"
                    :y="part.y_mm + part.placed_height_mm / 2"
                    text-anchor="middle"
                    dominant-baseline="middle"
                    font-size="36"
                    font-weight="700"
                    fill="#1e3a8a"
                  >
                    {{ part.layer_code }}
                  </text>
                </g>
              </svg>
            </div>
            <div class="nest-meta-row">
              <span class="ok-chip">
                {{ nestingResult.collision_check.passed ? "✓ 零重叠零越界校验通过" : "⚠ 存在越界项" }}
              </span>
              <span>刀宽补偿 {{ nestingResult.kerf_mm }} mm · 间隙 {{ params.offsetMm }} mm</span>
            </div>
          </div>
        </div>

        <div class="step-footer">
          <button type="button" class="btn-secondary" @click="currentStep = 3">← 上一步</button>
          <ActionButton
            type="button"
            class="btn-primary"
            data-testid="wizard-next-step4"
            :disabled="!layerPlan || busy"
            @click="goStep5"
          >
            下一步：预览确认 →
          </ActionButton>
        </div>
      </section>

      <!-- STEP 5: 预览确认（近似3D + 箱体尺寸 + 材料用量） -->
      <section v-else-if="currentStep === 5 && selectedPreset" class="step-card" data-testid="wizard-step-5">
        <div class="step-head">
          <div>
            <h3>第 4 步 / 共 {{ totalStages }} 步：预览确认（近似 3D + 箱体尺寸 + 材料用量）</h3>
            <p class="step-desc">
              一眼确认近似三维形态、GB/T 23862 箱体尺寸与材料耗用，需要微调时展开「高级设置」即可。
            </p>
          </div>
        </div>

        <div class="confirm-grid">
          <!-- Card 1: Approximate 3D / 2.5D Preview -->
          <div class="panel-box" data-testid="wizard-preview-3d">
            <div class="panel-title">近似三维预览（非测量级）</div>
            <div class="disclaimer-mini">
              仅用于直观核对器物形态与分层包络，非测量级，严禁作为切割依据。
            </div>

            <div v-if="hullResult && !webglUnavailable" ref="preview3dHost" class="preview-3d-canvas" />
            <div v-else class="preview-25d-fallback">
              <svg viewBox="0 0 280 180" class="iso-svg" aria-label="分层立体示意">
                <g
                  v-for="(lyr, idx) in (layerPlan?.layers ?? []).slice(0, 6)"
                  :key="lyr.layer_index"
                >
                  <rect
                    :x="140 - Math.max(36, 92 * (lyr.scale_ratio || 1))"
                    :y="136 - idx * 22"
                    :width="Math.max(72, 184 * (lyr.scale_ratio || 1))"
                    height="18"
                    rx="4"
                    fill="#dbeafe"
                    stroke="#2563eb"
                    stroke-width="1.5"
                  />
                  <text
                    x="140"
                    :y="148 - idx * 22"
                    text-anchor="middle"
                    font-size="10"
                    font-weight="700"
                    fill="#1e3a8a"
                  >
                    {{ lyr.layer_code }} · {{ lyr.thickness_mm }} mm ({{
                      Math.round((lyr.scale_ratio || 1) * 100)
                    }}%)
                  </text>
                </g>
              </svg>
              <p class="fallback-note">
                {{
                  hullWarning
                    ? hullWarning
                    : webglUnavailable
                      ? "当前图形环境暂不支持 3D 硬件加速，已自动回退为分层立体示意。"
                      : "当前为俯视图等截面分层示意（导入俯+正+侧三视图可查看体素 3D 外壳）。"
                }}
              </p>
            </div>

            <div v-if="hullResult" class="hull-metrics">
              <span>
                近似外廓 {{ hullResult.model_bbox_mm.length_x_mm.toFixed(1) }}×{{
                  hullResult.model_bbox_mm.width_y_mm.toFixed(1)
                }}×{{ hullResult.model_bbox_mm.height_z_mm.toFixed(1) }} mm
              </span>
              <span class="ok-chip">
                最大偏差 {{ hullResult.bbox_deviation_mm.max_abs_deviation_mm.toFixed(1) }} mm
              </span>
            </div>
          </div>

          <!-- Card 2: Box Dimensions (GB/T 23862) -->
          <div class="panel-box" data-testid="wizard-preview-box">
            <div class="panel-title">箱体尺寸（GB/T 23862）</div>
            <div class="choice-row" style="margin-bottom: 10px">
              <button
                v-for="bt in BOX_TYPE_CHOICES"
                :key="bt.value"
                type="button"
                :class="['choice-chip', { active: params.boxType === bt.value }]"
                :data-testid="`wizard-boxtype-${bt.value}`"
                @click="params.boxType = bt.value"
              >
                {{ bt.label }}
              </button>
            </div>
            <dl v-if="liveBoxCalc" class="kv-list">
              <dt>选用箱型</dt>
              <dd>
                <strong>{{ liveBoxCalc.selected_box_label }}</strong>（推荐：{{
                  liveBoxCalc.recommended_box_label
                }}）
              </dd>
              <dt>内衬外尺寸</dt>
              <dd>
                {{ liveBoxCalc.inputs.liner_length_mm.toFixed(1) }} ×
                {{ liveBoxCalc.inputs.liner_width_mm.toFixed(1) }} ×
                {{ liveBoxCalc.inputs.liner_height_mm.toFixed(1) }} mm
              </dd>
              <dt>箱体内尺寸</dt>
              <dd>
                {{ liveBoxCalc.inner_mm.length_mm.toFixed(1) }} ×
                {{ liveBoxCalc.inner_mm.width_mm.toFixed(1) }} ×
                {{ liveBoxCalc.inner_mm.height_mm.toFixed(1) }} mm
              </dd>
              <dt>包装单元外尺寸</dt>
              <dd class="highlight-val" data-testid="wizard-box-outer-dims">
                {{ liveBoxCalc.outer_mm.length_mm.toFixed(1) }} ×
                {{ liveBoxCalc.outer_mm.width_mm.toFixed(1) }} ×
                {{ liveBoxCalc.outer_mm.height_mm.toFixed(1) }} mm
              </dd>
              <dt>箱盖 / 箱身外高</dt>
              <dd>
                盖 {{ liveBoxCalc.lid_split_mm.lid_outer_height_mm.toFixed(1) }} mm / 身
                {{ liveBoxCalc.lid_split_mm.base_outer_height_mm.toFixed(1) }} mm
              </dd>
              <dt>余量与壁厚</dt>
              <dd>
                四周 {{ params.sideBufferMm }} mm · 上下 {{ params.verticalBufferMm }} mm · 壁厚
                {{ params.wallThicknessMm }} mm
              </dd>
            </dl>
          </div>

          <!-- Card 3: Material Usage & Cost -->
          <div class="panel-box" data-testid="wizard-preview-material">
            <div class="panel-title">材料用量与加工概览</div>
            <dl class="kv-list">
              <dt>内衬材料</dt>
              <dd data-testid="wizard-summary-material">{{ materialUsageSummary.materialName }}</dd>
              <dt>板厚与层数</dt>
              <dd data-testid="wizard-summary-layers">
                {{ materialUsageSummary.thicknessMm }} mm × {{ materialUsageSummary.layerCount }} 层（间隙
                {{ params.offsetMm }} mm）
              </dd>
              <dt>加工设备</dt>
              <dd>{{ materialUsageSummary.equipmentName }}</dd>
              <dt>排版用板</dt>
              <dd>
                {{ materialUsageSummary.sheetCount }} 张（{{ materialUsageSummary.sheetSpecLabel }}）
              </dd>
              <dt>消耗面积与利用率</dt>
              <dd>
                {{ materialUsageSummary.areaM2.toFixed(3) }} m² · 利用率
                {{ materialUsageSummary.utilPct.toFixed(1) }}%
              </dd>
              <dt>材料费估算</dt>
              <dd class="highlight-val">
                {{
                  materialUsageSummary.estCost !== null
                    ? `¥ ${materialUsageSummary.estCost.toFixed(2)}（仅材料费，不含人工）`
                    : "未定价（材料库补充单价后自动核算）"
                }}
              </dd>
            </dl>
          </div>
        </div>

        <div class="step-footer">
          <button type="button" class="btn-secondary" @click="currentStep = 4">← 上一步</button>
          <ActionButton
            type="button"
            class="btn-primary"
            data-testid="wizard-next-step5"
            :loading="busy"
            @click="goStep6"
          >
            确认方案，生成作业单 →
          </ActionButton>
        </div>
      </section>

      <!-- STEP 6: 生成作业单 -->
      <section v-else-if="currentStep === 6 && selectedPreset" class="step-card" data-testid="wizard-step-6">
        <div class="step-head">
          <div>
            <h3>第 4 步 / 共 {{ totalStages }} 步：生成作业单与交付图纸</h3>
            <p class="step-desc">
              任务「{{ params.taskCode }} · {{ params.artifactName }}」已建档保存，一键生成 A4 作业单或导出排版 DXF 即可交付。
            </p>
          </div>
        </div>

        <div class="final-summary-grid">
          <div class="summary-chip-card">
            <span class="sc-label">器物类型</span>
            <strong>{{ selectedPreset.label }}</strong>
          </div>
          <div class="summary-chip-card">
            <span class="sc-label">内衬方案</span>
            <strong>
              {{ materialUsageSummary.materialName }} · {{ materialUsageSummary.thicknessMm }} mm ×
              {{ materialUsageSummary.layerCount }} 层
            </strong>
          </div>
          <div class="summary-chip-card">
            <span class="sc-label">包装单元外尺寸</span>
            <strong>
              {{
                liveBoxCalc
                  ? `${liveBoxCalc.outer_mm.length_mm.toFixed(1)}×${liveBoxCalc.outer_mm.width_mm.toFixed(
                      1
                    )}×${liveBoxCalc.outer_mm.height_mm.toFixed(1)} mm`
                  : "—"
              }}
            </strong>
          </div>
          <div class="summary-chip-card">
            <span class="sc-label">用板量</span>
            <strong>
              {{ materialUsageSummary.sheetCount }} 张（{{ materialUsageSummary.areaM2.toFixed(3) }} m²）
            </strong>
          </div>
        </div>

        <div class="primary-export-box">
          <ActionButton
            type="button"
            class="btn-primary btn-lg"
            data-testid="wizard-generate-jobsheet-btn"
            :loading="busy"
            @click="handleGenerateJobSheet"
          >
            生成并导出作业单 PDF（一页 A4）
          </ActionButton>
          <ActionButton
            type="button"
            class="btn-secondary"
            :disabled="!nestingResult || busy"
            @click="handleExportDxf"
          >
            导出排版切割 DXF
          </ActionButton>
        </div>

        <div
          v-if="lastJobSheet"
          class="receipt-card"
          data-testid="wizard-jobsheet-receipt"
        >
          <strong>✓ 作业单 PDF 已生成</strong>
          <div>文件路径：<code>{{ lastJobSheet.file_path }}</code></div>
          <div>
            规格：A4 {{ lastJobSheet.page_width_mm }}×{{ lastJobSheet.page_height_mm }} mm ·
            {{ lastJobSheet.layer_count }} 层 / {{ lastJobSheet.sheet_count }} 张板 ·
            {{ lastJobSheet.has_box_design ? "已含箱体尺寸" : "无箱体尺寸" }} · 二维码已嵌入
          </div>
        </div>

        <div v-if="lastDxfExport" class="receipt-card">
          <strong>✓ 排版 DXF 已导出</strong>
          <div>文件路径：<code>{{ lastDxfExport.primary_path }}</code></div>
        </div>

        <div class="step-footer">
          <button type="button" class="btn-secondary" @click="currentStep = 5">← 返回预览确认</button>
          <div class="footer-right-actions">
            <button
              v-if="taskId"
              type="button"
              class="btn-secondary"
              @click="emit('open-task', taskId!)"
            >
              打开任务详情页
            </button>
            <button
              v-if="activeTask"
              type="button"
              class="btn-secondary"
              @click="emit('open-task-design', activeTask!)"
            >
              进入「取型」工作区精修
            </button>
            <button type="button" class="btn-primary" @click="handleStartFresh">
              再建一个新任务
            </button>
          </div>
        </div>
      </section>

      <!-- Collapsible Advanced Settings (collapsed by default; ONLY place with parameter inputs) -->
      <section
        v-if="selectedPreset && currentStep >= 3 && currentStep <= 5"
        class="advanced-section"
        data-testid="wizard-advanced-section"
      >
        <button
          type="button"
          class="advanced-toggle"
          data-testid="wizard-advanced-toggle"
          :aria-expanded="showAdvanced"
          @click="showAdvanced = !showAdvanced"
        >
          <span>{{ showAdvanced ? "▾ 收起" : "▸ 展开" }}「高级设置」（全部参数 · 改动即时反映到预览）</span>
          <span class="advanced-hint">默认已按「{{ selectedPreset.label }}」预设自动填好，新人无需展开</span>
        </button>

        <div v-if="showAdvanced" class="advanced-body" data-testid="wizard-advanced-body">
          <div class="adv-group">
            <h4>任务与文物信息</h4>
            <div class="adv-grid">
              <label>
                <span>文物名称</span>
                <input v-model="params.artifactName" type="text" data-testid="adv-artifact-name" />
              </label>
              <label>
                <span>任务编号</span>
                <input v-model="params.taskCode" type="text" data-testid="adv-task-code" />
              </label>
              <label>
                <span>器物高度 (mm)</span>
                <input
                  v-model.number="params.artifactHeightMm"
                  type="number"
                  min="1"
                  step="1"
                  data-testid="adv-artifact-height"
                />
              </label>
              <label>
                <span>器物重量 (g)</span>
                <input
                  v-model.number="params.weightG"
                  type="number"
                  min="1"
                  step="10"
                  data-testid="adv-weight-g"
                />
              </label>
            </div>
          </div>

          <div class="adv-group">
            <h4>材料、板厚与轮廓间隙（mm）</h4>
            <div class="adv-grid">
              <label>
                <span>内衬材料</span>
                <select v-model.number="params.materialId" data-testid="adv-material-id">
                  <option v-for="m in materials" :key="m.id" :value="m.id">
                    {{ m.name }}（{{ m.status === "active" ? "在用" : m.status === "draft" ? "未定版" : "停用" }}）
                  </option>
                </select>
              </label>
              <label>
                <span>单层板厚 (mm)</span>
                <input
                  v-model.number="params.sheetThicknessMm"
                  type="number"
                  min="5"
                  step="5"
                  data-testid="adv-sheet-thickness"
                />
              </label>
              <label>
                <span>外扩间隙 (mm)</span>
                <input
                  v-model.number="params.offsetMm"
                  type="number"
                  min="0"
                  step="0.5"
                  data-testid="adv-offset-mm"
                />
              </label>
              <label>
                <span>拟合容差 (mm)</span>
                <input
                  v-model.number="params.toleranceMm"
                  type="number"
                  min="0.1"
                  step="0.1"
                />
              </label>
              <label>
                <span>分割灰度阈值</span>
                <input v-model.number="params.thresholdValue" type="number" min="1" max="254" />
              </label>
              <label>
                <span>前景明暗模式</span>
                <select v-model="params.foregroundMode">
                  <option value="auto">自动</option>
                  <option value="dark">暗主体</option>
                  <option value="light">亮主体</option>
                </select>
              </label>
            </div>
          </div>

          <div class="adv-group">
            <h4>设备与排版板材（mm）</h4>
            <div class="adv-grid">
              <label>
                <span>加工设备</span>
                <select v-model.number="params.equipmentId">
                  <option v-for="eq in equipmentList" :key="eq.id" :value="eq.id">
                    {{ eq.name }}
                  </option>
                </select>
              </label>
              <label>
                <span>板材长 (mm)</span>
                <input v-model.number="params.sheetLengthMm" type="number" min="200" step="50" />
              </label>
              <label>
                <span>板材宽 (mm)</span>
                <input v-model.number="params.sheetWidthMm" type="number" min="200" step="50" />
              </label>
              <label>
                <span>板材留边 (mm)</span>
                <input v-model.number="params.marginMm" type="number" min="0" step="1" />
              </label>
              <label>
                <span>件间间距 (mm)</span>
                <input v-model.number="params.partGapMm" type="number" min="0" step="1" />
              </label>
            </div>
          </div>

          <div class="adv-group">
            <h4>箱体余量与标签属性（mm）</h4>
            <div class="adv-grid">
              <label>
                <span>四周缓冲余量 (mm)</span>
                <input
                  v-model.number="params.sideBufferMm"
                  type="number"
                  min="0"
                  step="1"
                  data-testid="adv-side-buffer-mm"
                />
              </label>
              <label>
                <span>上下缓冲余量 (mm)</span>
                <input
                  v-model.number="params.verticalBufferMm"
                  type="number"
                  min="0"
                  step="1"
                  data-testid="adv-vertical-buffer-mm"
                />
              </label>
              <label>
                <span>箱壁厚度 (mm)</span>
                <input
                  v-model.number="params.wallThicknessMm"
                  type="number"
                  min="0"
                  step="1"
                  data-testid="adv-wall-thickness-mm"
                />
              </label>
              <label>
                <span>箱盖高度占比 (%)</span>
                <input v-model.number="params.lidHeightPct" type="number" min="5" max="90" step="1" />
              </label>
              <label>
                <span>摆放朝向标签</span>
                <select v-model="params.orientation">
                  <option value="this_way_up">此面朝上</option>
                  <option value="keep_flat">平放</option>
                  <option value="no_invert">严禁倒置</option>
                </select>
              </label>
              <label class="checkbox-label">
                <input v-model="params.fragile" type="checkbox" />
                <span>易碎警示标签</span>
              </label>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.wizard-page {
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  margin: 0 auto;
  overflow-y: auto;
  background: var(--bg-app);
  padding: 18px 24px 36px;
}

.wizard-shell {
  max-width: 1180px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.wizard-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.wizard-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 700;
}

.wizard-sub {
  margin: 6px 0 0;
  font-size: var(--text-base);
  color: var(--text-secondary);
}

.wizard-header-actions {
  display: flex;
  align-items: center;
  gap: var(--space-btn-gap);
}

.wizard-progress {
  margin: 0 0 12px;
  padding: 10px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
}
.wizard-progress-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  margin-bottom: 6px;
}
.wizard-progress-meta strong {
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}
.wizard-progress-track {
  height: 6px;
  border-radius: 999px;
  background: var(--bg-subtle);
  overflow: hidden;
}
.wizard-progress-fill {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--accent);
  transition: width 0.2s ease;
}
.capture-mode-block {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.capture-mode-title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-secondary);
}
.capture-mode-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.capture-mode-card {
  appearance: none;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  color: var(--text-primary);
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}
.capture-mode-card strong {
  font-size: var(--text-md);
}
.capture-mode-card span {
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.5;
}
.capture-mode-card:hover {
  border-color: var(--accent-border);
}
.capture-mode-card.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent);
}
.wizard-scan-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.wizard-scan-dims {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--ok-border);
  background: var(--ok-soft);
  color: var(--ok-strong);
  font-size: var(--text-sm);
}

.wizard-scan-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.wizard-scan-scanner {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}
.wizard-select {
  height: 34px;
  padding: 0 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-sm);
}
.wizard-scan-hint {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}
.wizard-scan-pending {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
}
.wizard-scan-pending.pending-warn {
  border-color: var(--warn-border);
  background: var(--warn-soft);
}
.pending-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--text-sm);
}
.pending-meta {
  display: block;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  margin-top: 2px;
}
.wizard-unit-warning {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  font-size: var(--text-sm);
  color: var(--warn-strong);
}
.wizard-unit-warning p {
  margin: 0;
  line-height: 1.5;
}
.wizard-unit-options {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
}
.wizard-unit-opt {
  appearance: none;
  text-align: left;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  color: var(--text-primary);
  cursor: pointer;
  font-size: var(--text-xs);
}
.wizard-unit-opt.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent);
}
.wizard-unit-ok {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
  font-size: var(--text-sm);
}
.pending-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.wizard-scan-preview {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(220px, 1fr);
  gap: 12px;
  align-items: stretch;
}
.wizard-scan-compare {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  font-size: var(--text-sm);
}
.wizard-scan-compare-title {
  font-weight: 600;
  color: var(--text-primary);
}
.wizard-scan-compare-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: var(--radius-xs);
  background: var(--bg-subtle);
  font-variant-numeric: tabular-nums;
}
.wizard-scan-compare-row.warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
}
.warn-tag {
  font-size: var(--text-xs);
  font-weight: 600;
}
@media (max-width: 760px) {
  .wizard-scan-preview {
    grid-template-columns: minmax(0, 1fr);
  }
}

.stepper {
  list-style: none;
  margin: 0;
  padding: 12px 16px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: var(--space-2);
}

.step-node {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.step-dot {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: var(--text-xs);
  font-weight: 700;
  flex-shrink: 0;
}

.step-node.active {
  color: var(--accent);
  font-weight: 600;
}

.step-node.active .step-dot {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.step-node.done {
  color: var(--ok);
}

.step-node.done .step-dot {
  background: var(--ok-soft);
  border-color: var(--ok);
  color: var(--ok);
}

.draft-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding: 12px 16px;
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-md);
  font-size: var(--text-base);
  color: var(--warn-strong);
}

.draft-banner-actions {
  display: flex;
  gap: var(--space-btn-gap);
}

.alert {
  padding: 10px 14px;
  border-radius: var(--radius-md);
  font-size: var(--text-base);
}

.alert-err {
  background: var(--err-soft);
  color: var(--err);
  border: 1px solid var(--err-border);
}

.alert-ok {
  background: var(--ok-soft);
  color: var(--ok);
  border: 1px solid var(--ok-border);
}

.busy-bar {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  padding: 10px 14px;
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  border-radius: var(--radius-md);
  color: var(--info-strong);
  font-size: var(--text-base);
}

.spinner {
  width: 14px;
  height: 14px;
  border: 2px solid var(--info-border);
  border-top-color: var(--info);
  border-radius: 50%;
  animation: spin 0.8s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

.step-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-card-pad);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.step-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.step-head h3 {
  margin: 0;
  font-size: var(--text-md);
}

.step-desc {
  margin: 6px 0 0;
  font-size: var(--text-base);
  color: var(--text-secondary);
}

.preset-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
  gap: var(--space-3);
}

.preset-card {
  appearance: none;
  text-align: left;
  background: var(--bg-surface);
  border: 1.5px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-4);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background-color 0.15s ease;
}

.preset-card:hover {
  border-color: var(--accent);
}

.preset-card.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: var(--shadow-focus);
}

.preset-card-top {
  display: flex;
  align-items: center;
  gap: 10px;
}

.preset-head-text {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.preset-head-text strong {
  font-size: var(--text-md);
  color: var(--text-primary);
}

.view-count-tag {
  display: inline-block;
  width: fit-content;
  font-size: var(--text-xs);
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--info-soft);
  color: var(--info-strong);
}

.preset-tagline {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.preset-meta-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.preset-meta-pills span {
  font-size: var(--text-xs);
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  background: var(--bg-subtle);
  color: var(--text-primary);
}

.preset-summary-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding: 12px 16px;
  border-radius: var(--radius-md);
  background: var(--bg-app);
  border: 1px solid var(--border);
  font-size: var(--text-base);
}

.views-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-3);
}

.view-upload-card {
  border: 1.5px dashed var(--border);
  border-radius: var(--radius-lg);
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  background: var(--bg-app);
}

.view-upload-card.required {
  border-color: var(--info-border);
  background: var(--info-soft);
}

.view-upload-card.uploaded {
  border-style: solid;
  border-color: var(--ok-border);
  background: var(--ok-soft);
}

.view-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.req-badge {
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
}

.req-must {
  background: var(--accent-soft);
  color: var(--accent);
}

.req-rec {
  background: var(--warn-soft);
  color: var(--warn-strong);
}

.req-opt {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.view-tip {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  min-height: 40px;
}

.view-thumb-box {
  height: 150px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
}

.view-thumb-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.view-thumb-placeholder {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.view-upload-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  flex-wrap: wrap;
}

.file-ok {
  font-size: var(--text-sm);
  color: var(--ok);
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-pick-btn {
  display: inline-flex;
  align-items: center;
  padding: 6px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  font-size: var(--text-sm);
  font-weight: 500;
  cursor: pointer;
}

.file-pick-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
}

.calib-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
  gap: var(--space-4);
}

.calib-stage {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.stage-canvas-wrap {
  position: relative;
  width: 100%;
  aspect-ratio: 4 / 3;
  background: var(--bg-subtle);
  border-radius: var(--radius-md);
  overflow: hidden;
  border: 1px solid var(--border);
  cursor: crosshair;
}

.stage-photo {
  width: 100%;
  height: 100%;
  object-fit: fill;
  display: block;
}

.stage-overlay {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
}

.stage-legend {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-3);
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.swatch {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 2px;
  margin-right: 4px;
}

.swatch-blue {
  background: var(--info);
}

.swatch-red {
  background: var(--accent);
}

.status-panel {
  border-radius: var(--radius-lg);
  padding: var(--space-4);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.status-panel h4 {
  margin: 0;
  font-size: var(--text-md);
}

.status-ok {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
}

.status-warn {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
}

.fix-reason {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--warn-strong);
}

.fix-block {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  padding-top: var(--space-2);
  border-top: 1px solid var(--warn-border);
}

.fix-label {
  font-size: var(--text-sm);
  font-weight: 600;
}

.fix-status {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.kv-list {
  display: grid;
  grid-template-columns: 112px 1fr;
  gap: 6px 10px;
  margin: 0;
  font-size: var(--text-base);
}

.kv-list dt {
  color: var(--text-secondary);
}

.kv-list dd {
  margin: 0;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.highlight-val {
  color: var(--accent);
  font-weight: 700 !important;
}

.choice-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
  margin-top: var(--space-1);
}

.choice-prefix {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.choice-chip {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: var(--radius-pill);
  padding: 5px 14px;
  font-size: var(--text-sm);
  cursor: pointer;
}

.choice-chip.active {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
  font-weight: 600;
}

.layer-nest-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.25fr);
  gap: var(--space-4);
}

.confirm-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-4);
}

.panel-box {
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-4);
  background: var(--bg-app);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.panel-title {
  font-size: var(--text-base);
  font-weight: 700;
  color: var(--text-primary);
}

.layer-stack-list {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.layer-pill-row {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-sm);
}

.layer-code-tag {
  width: 30px;
  font-weight: 700;
  color: var(--info-strong);
}

.layer-bar-wrap {
  flex: 1;
  background: var(--bg-subtle);
  border-radius: var(--radius-sm);
  overflow: hidden;
  height: 24px;
}

.layer-bar-fill {
  height: 100%;
  background: var(--info);
  color: var(--text-on-accent);
  font-size: var(--text-xs);
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: center;
}

.layer-dim-text {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.nest-svg-wrap {
  background: var(--bg-subtle);
  border-radius: var(--radius-md);
  padding: var(--space-2);
}

.nest-svg {
  width: 100%;
  height: 185px;
  display: block;
}

.nest-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  flex-wrap: wrap;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.ok-chip {
  display: inline-block;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--ok-soft);
  color: var(--ok);
  font-size: var(--text-xs);
  font-weight: 600;
}

.disclaimer-mini {
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-size: var(--text-xs);
}

.preview-3d-canvas {
  width: 100%;
  height: 210px;
  border-radius: var(--radius-md);
  overflow: hidden;
  border: 1px solid var(--border);
}

.preview-25d-fallback {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}

.iso-svg {
  width: 100%;
  height: 165px;
  background: var(--bg-surface);
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
}

.fallback-note {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.hull-metrics {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  flex-wrap: wrap;
  font-size: var(--text-sm);
}

.final-summary-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: var(--space-3);
}

.summary-chip-card {
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: var(--bg-app);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sc-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.primary-export-box {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding: var(--space-4);
  border-radius: var(--radius-lg);
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
}

.receipt-card {
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
  font-size: var(--text-base);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.step-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
  padding-top: var(--space-3);
  margin-top: var(--space-1);
  border-top: 1px solid var(--border);
}

.footer-right-actions,
.head-inline-actions {
  display: flex;
  align-items: center;
  gap: var(--space-btn-gap);
  flex-wrap: wrap;
}

.advanced-section {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
}

.advanced-toggle {
  width: 100%;
  appearance: none;
  border: 0;
  background: var(--bg-app);
  padding: 12px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--text-primary);
  cursor: pointer;
}

.advanced-hint {
  font-size: var(--text-sm);
  font-weight: 400;
  color: var(--text-secondary);
}

.advanced-body {
  padding: 16px 18px 20px;
  border-top: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.adv-group h4 {
  margin: 0 0 8px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.adv-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(175px, 1fr));
  gap: 10px;
}

.adv-grid label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.adv-grid input[type="text"],
.adv-grid input[type="number"],
.adv-grid select {
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-base);
}

.checkbox-label {
  flex-direction: row !important;
  align-items: center;
  gap: 6px !important;
  align-self: end;
  padding-bottom: 6px;
}

.btn-primary,
.btn-secondary,
.btn-ghost {
  appearance: none;
  border-radius: var(--radius-md);
  padding: 8px 16px;
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
}

.btn-lg {
  padding: 11px 20px;
  font-size: var(--text-md);
}

.btn-sm {
  padding: 6px 12px;
  font-size: var(--text-sm);
}

.btn-primary {
  border: 1px solid var(--accent);
  background: var(--accent);
  color: var(--text-on-accent);
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}

.btn-primary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-secondary {
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
}

.btn-secondary:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.btn-ghost {
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
}

.btn-ghost:hover {
  color: var(--accent);
}
</style>
