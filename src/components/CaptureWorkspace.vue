<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import CaptureExportCard from "./CaptureExportCard.vue";
import CaptureLayerPlanCard from "./CaptureLayerPlanCard.vue";
import CaptureNestingCard from "./CaptureNestingCard.vue";
import RulesCheckDialog from "./RulesCheckDialog.vue";
import {
  buildSlicingWarningsRulePayload,
  getLayerSlicingAlert,
  summarizePlanSlicingWarnings,
} from "../lib/slicingWarnings";
import Overall3DPreview, {
  type OverallPreviewLayer,
  type OverallPreviewMeshData,
} from "./Overall3DPreview.vue";
import ScanLayerPreview from "./ScanLayerPreview.vue";
import SideViewEditor from "./SideViewEditor.vue";
import TaskScanModelPanel from "./TaskScanModelPanel.vue";
import VisualHull3DPreview from "./VisualHull3DPreview.vue";
import { isTaskRunning, runAsyncTask } from "../lib/asyncTask";
import {
  computeZoneBoundsMm,
  hasStaleNoPressureZones,
  noPressureZonesForPlanArchive,
  normalizeRectPointsMm,
} from "../lib/noPressureZones";
import {
  autoCalibrateCapturePhoto,
  calibrateCaptureScale,
  createCalibrationPreset,
  createCaptureProject,
  createTaskVersion,
  deleteCalibrationPreset,
  deleteCaptureProject,
  exportCaptureDxf,
  exportLayeredDxf,
  exportNestedDxf,
  exportOutsourcePackage,
  exportTaskRppack,
  extractCaptureContour,
  extractHeightProfile,
  generateCalibrationBoardPdf,
  generateJobSheetPdf,
  generateMarkerPadsPdf,
  generateLayerPlan,
  getTaskByCaptureProject,
  setTaskCaptureMode,
  importCapturePhoto,
  inspectCapturePhoto,
  listCalibrationPresets,
  listCaptureProjects,
  listEquipment,
  listMaterials,
  nestLayers,
  pickCalibrationBoardPdfPath,
  pickDxfExportDirectory,
  pickDxfSavePath,
  pickJobSheetPdfPath,
  pickOutsourceZipPath,
  pickRppackSavePath,
  readCapturePhotoObjectUrl,
  readCaptureViewPhotoObjectUrl,
  refitCaptureManualContour,
  saveCaptureProject,
  updateCalibrationPreset,
  type BezierSegmentMm,
  type BoardPreset,
  type CalibrationBoardPdfResult,
  type CalibrationMode,
  type CalibrationPreset,
  type CalibrationPresetInput,
  type CaptureProject,
  type CaptureViewTab,
  type ContourExtractionResult,
  type DxfExportResult,
  type EquipmentProfile,
  type FittedContourMm,
  type ForegroundMode,
  type HeightProfileResult,
  type JobSheetPdfResult,
  type LayerExportMode,
  type LayerOverrideInput,
  type LayerPlanResult,
  type LayerScaleSource,
  type LayerSliceMm,
  type LayeredDxfExportResult,
  type NoPressureZoneLayerScope,
  type NoPressureZoneMm,
  type NoPressureZoneShape,
  type MarkerPadsPdfResult,
  type MaterialProfile,
  type NestedDxfExportResult,
  type NestedSheetMm,
  type MaterialScheme,
  type NestingResult,
  type OutsourcePackageResult,
  type PackagingTask,
  type PhotoQualityIssue,
  type PhotoQualityReport,
  type SideViewStateStored,
  type StoredCalibrationParams,
  type StoredLayerDesign,
  type StoredNestingDesign,
  type StoredThreeViewData,
  type SupportBlockMm,
  type SupportBlockShape,
  type TaskStatus,
} from "../lib/tauri";
import type { GenerateScanModelLayerPlanResponse, TaskScanModel } from "../lib/scanTauri";

const PREVIEW_MAX_DIM_PX = 1200;
const SLIDER_DEBOUNCE_MS = 150;
const NUMBER_FINALIZE_MS = 500;
const DOUBLE_CLICK_MS = 380;
const MAX_NODE_HISTORY = 50;
const DXF_CHORD_TOLERANCE_MM = 0.1;

const SHOOTING_DISTANCE_PRESETS: { code: string; label: string; distanceMm: number }[] = [
  { code: "1000", label: "低架 1000", distanceMm: 1000 },
  { code: "1500", label: "三脚架 1500", distanceMm: 1500 },
  { code: "1800", label: "高拍 1800", distanceMm: 1800 },
  { code: "2400", label: "大件 2400", distanceMm: 2400 },
];

const BOARD_PRESET_SPECS: Record<"A4" | "A3", { dxMm: number; dyMm: number }> = {
  A4: { dxMm: 240, dyMm: 150 },
  A3: { dxMm: 340, dyMm: 220 },
};

const TASK_STATUS_LABELS: Record<TaskStatus, string> = {
  draft: "草稿",
  designing: "设计中",
  trial_pending: "待试装",
  finalized: "已定稿",
  packed: "已装箱",
};

function makeDefaultSideViewState(): SideViewStateStored {
  return {
    p1_px: null,
    p2_px: null,
    calibration_length_mm: 200,
    px_per_mm: null,
    calibration_reference: "vertical_board",
    threshold_value: 128,
    foreground_mode: "auto",
    tolerance_mm: 0.5,
    contour_result: null,
    manual_control_points_mm: null,
    edit_nodes_mode: true,
  };
}

const props = defineProps<{
  initialProjectId?: number | null;
  initialViewTab?: CaptureViewTab | null;
}>();

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "back-to-task", taskId: number, subTab?: "info" | "box" | "trials" | "audit"): void;
  (e: "open-batch-nesting", taskIds: number[]): void;
  (e: "task-version-created", task: PackagingTask): void;
  (e: "project-selected", projectId: number | null): void;
}>();

// Bound task metadata & lock state
const boundTask = ref<PackagingTask | null>(null);
const isTaskLocked = computed<boolean>(() => Boolean(boundTask.value?.is_locked));
const taskActionBusy = ref<boolean>(false);
const taskNotice = ref<string | null>(null);

// Project list & active project state
const projects = ref<CaptureProject[]>([]);
const activeProjectId = ref<number | null>(null);
const projectName = ref<string>("默认取型项目");
const saveState = ref<"idle" | "saving" | "saved" | "error">("idle");
const saveError = ref<string | null>(null);

// Photo state (original photo + optional perspective-rectified orthophoto)
const photoFilename = ref<string | null>(null);
const origPhotoWidthPx = ref<number>(0);
const origPhotoHeightPx = ref<number>(0);
const rectifiedPhotoPath = ref<string | null>(null);
const rectifiedWidthPx = ref<number>(0);
const rectifiedHeightPx = ref<number>(0);
const photoUrl = ref<string | null>(null);
const photoLoading = ref<boolean>(false);
const fileInputRef = ref<HTMLInputElement | null>(null);
const dragOverCanvas = ref<boolean>(false);

// Calibration state: ArUco auto-calibration (default) + manual two-point fallback
const calibrationMode = ref<CalibrationMode>("auto");
const boardPreset = ref<BoardPreset>("A4");
const markerCenterDxMm = ref<number>(240);
const markerCenterDyMm = ref<number>(150);
const calibrationParams = ref<StoredCalibrationParams | null>(null);
const autoCalibratingBusy = ref<boolean>(false);
const markerPadSizeMm = ref<40 | 80>(40);
const calibrationPresets = ref<CalibrationPreset[]>([]);
const selectedPresetId = ref<number | null>(null);
const presetEditorOpen = ref<boolean>(false);
const presetDraft = ref<CalibrationPresetInput & { id: number | null }>({
  id: null,
  name: "",
  mat_spec: "",
  marker_size_mm: 40,
  marker_center_dx_mm: 400,
  marker_center_dy_mm: 300,
  notes: "",
});
const presetBusy = ref<boolean>(false);
const presetError = ref<string | null>(null);
const heightCompEnabled = ref<boolean>(false);
const shootingDistanceMm = ref<number>(1500);

// Printable ArUco calibration board PDF export state
const generatingBoardPdf = ref<boolean>(false);
const boardPdfError = ref<string | null>(null);
const lastBoardPdfResult = ref<CalibrationBoardPdfResult | null>(null);
const generatingPadsPdf = ref<boolean>(false);
const padsPdfError = ref<string | null>(null);
const lastPadsPdfResult = ref<MarkerPadsPdfResult | null>(null);

// Manual calibration state (pixel endpoints + actual length in mm -> px_per_mm from Python sidecar)
const calibratingMode = ref<boolean>(false);
const p1Px = ref<[number, number] | null>(null);
const p2Px = ref<[number, number] | null>(null);
const calibrationLengthMm = ref<number>(100);
const pxPerMm = ref<number | null>(null);
const calibrationPixelDist = ref<number | null>(null);
const calibratingBusy = ref<boolean>(false);

// OpenCV & geometry parameters (persisted with project)
const thresholdValue = ref<number>(128);
const foregroundMode = ref<ForegroundMode>("auto");
const offsetMm = ref<number>(0);
const toleranceMm = ref<number>(0.5);

// Contour extraction result from Python sidecar (all geometry in mm)
const contourResult = ref<ContourExtractionResult | null>(null);
const extracting = ref<boolean>(false);
const errorMessage = ref<string | null>(null);

// DXF export state (mm units, fixed layers CUT / MARK / DIM + layered export & 0.1mm decimation)
const exportPanelRef = ref<HTMLElement | null>(null);
const taskCode = ref<string>("PS-0001");
const exportingDxf = ref<boolean>(false);
const exportError = ref<string | null>(null);
const lastExportResult = ref<DxfExportResult | null>(null);
const lastExportSignature = ref<string | null>(null);
const lastLayeredExportResult = ref<LayeredDxfExportResult | null>(null);
const copiedExportPath = ref<boolean>(false);
let copiedPathTimer: ReturnType<typeof setTimeout> | null = null;

// Three-view orthophoto state (top view is primary; front/side provide height-width profiles in mm)
const activeView = ref<CaptureViewTab>("top");
type CaptureMode = "photo" | "scan";
const captureMode = ref<CaptureMode>("photo");
const modeSwitchPrompt = ref<{ target: CaptureMode; source: string } | null>(null);
const frontPhotoFilename = ref<string | null>(null);
const frontPhotoWidthPx = ref<number>(0);
const frontPhotoHeightPx = ref<number>(0);
const frontThumbUrl = ref<string | null>(null);
const sidePhotoFilename = ref<string | null>(null);
const sidePhotoWidthPx = ref<number>(0);
const sidePhotoHeightPx = ref<number>(0);
const sideThumbUrl = ref<string | null>(null);
const frontViewState = ref<SideViewStateStored>(makeDefaultSideViewState());
const sideViewState = ref<SideViewStateStored>(makeDefaultSideViewState());
const profileResult = ref<HeightProfileResult | null>(null);
const profileError = ref<string | null>(null);
const useProfileForLayers = ref<boolean>(true);
const extractingProfile = ref<boolean>(false);

// Support blocks interactive display state
const showSupportBlocks = ref<boolean>(true);
const selectedSupportId = ref<string | null>(null);

// Materials & layered liner design state (all dimensions in mm)
const materials = ref<MaterialProfile[]>([]);
const selectedMaterialId = ref<number | null>(null);
const artifactHeightMm = ref<number>(90);
const sheetThicknessMm = ref<number>(30);
const layerExportMode = ref<LayerExportMode>("multi_layer");
const layerPlan = ref<LayerPlanResult | null>(null);
const noPressureZones = ref<NoPressureZoneMm[]>([]);
const selectedNoPressureZoneId = ref<string | null>(null);
const noPressureDrawMode = ref<NoPressureZoneShape | null>(null);
const noPressureRedrawZoneId = ref<string | null>(null);
const noPressureDraftPointsMm = ref<[number, number][]>([]);
const noPressureRectStartMm = ref<[number, number] | null>(null);
const noPressureRectCurrentMm = ref<[number, number] | null>(null);
const selectedLayerIndex = ref<number | null>(null);
const showLayerPreview = ref<boolean>(true);
const generatingLayers = ref<boolean>(false);
const layerError = ref<string | null>(null);
const layerDraftValues = ref<
  Record<number, { scaleXPct: number; scaleYPct: number; offsetMm: number; scaleSource: LayerScaleSource }>
>({});
let layerEditTimer: ReturnType<typeof setTimeout> | null = null;
let layerPlanBaseSignature = ref<string | null>(null);

// Equipment, sheet nesting, job sheet PDF & outsource ZIP state (all dimensions in mm)
const equipmentList = ref<EquipmentProfile[]>([]);
const selectedEquipmentId = ref<number | null>(null);
const sheetLengthMm = ref<number>(1200);
const sheetWidthMm = ref<number>(1000);
const sheetMarginMm = ref<number>(10);
const sheetPartGapMm = ref<number>(10);
const allowNestingRotation = ref<boolean>(true);
const forcedNestingRotationDeg = ref<number | null>(null);
const rulesGate = ref<{
  confirm: (input: { taskIds?: number[]; payload?: unknown; actor?: string }) => Promise<boolean>;
} | null>(null);
const nestingResult = ref<NestingResult | null>(null);
const activeSheetIndex = ref<number>(1);
const nestingBusy = ref<boolean>(false);
const nestingError = ref<string | null>(null);

const exportingNestedDxf = ref<boolean>(false);
const lastNestedDxfResult = ref<NestedDxfExportResult | null>(null);
const generatingJobSheet = ref<boolean>(false);
const jobSheetError = ref<string | null>(null);
const lastJobSheetResult = ref<JobSheetPdfResult | null>(null);
const exportingOutsourceZip = ref<boolean>(false);
const outsourceZipError = ref<string | null>(null);
const lastOutsourceZipResult = ref<OutsourcePackageResult | null>(null);

// Manual contour node editing state (all coordinates in mm)
interface NodeHistoryEntry {
  manualNodes: [number, number][] | null;
}

const editNodesMode = ref<boolean>(true);
const manualControlPointsMm = ref<[number, number][] | null>(null);
const draggingNodePointsMm = ref<[number, number][] | null>(null);
const activeDragNodeIndex = ref<number | null>(null);
const nodeUndoStack = ref<NodeHistoryEntry[]>([]);
const nodeRedoStack = ref<NodeHistoryEntry[]>([]);

// Display toggles
const showBaseContour = ref<boolean>(true);
const showOffsetContour = ref<boolean>(true);
const showBbox = ref<boolean>(true);

// Canvas viewport zoom & pan state
const viewportRef = ref<HTMLDivElement | null>(null);
const zoomScale = ref<number>(1);
const panX = ref<number>(0);
const panY = ref<number>(0);
const cursorImgPx = ref<[number, number] | null>(null);

type DragState =
  | { kind: "none" }
  | {
      kind: "pan-or-click";
      pointerId: number;
      startClientX: number;
      startClientY: number;
      startPanX: number;
      startPanY: number;
      moved: boolean;
    }
  | {
      kind: "cal-handle";
      pointerId: number;
      handle: "p1" | "p2";
    }
  | {
      kind: "contour-node";
      pointerId: number;
      nodeIndex: number;
      moved: boolean;
      startClientX: number;
      startClientY: number;
      startNodes: [number, number][];
    }
  | {
      kind: "support-move";
      pointerId: number;
      supportId: string;
      startImgMm: [number, number];
      origCenter: [number, number];
      origPoints: [number, number][] | null;
    }
  | {
      kind: "support-resize";
      pointerId: number;
      supportId: string;
    }
  | {
      kind: "support-poly-vertex";
      pointerId: number;
      supportId: string;
      vertexIndex: number;
    }
  | {
      kind: "npz-rect";
      pointerId: number;
    };

const dragState = ref<DragState>({ kind: "none" });

// Timers, double-click tracking, request sequencing, and parameter deduplication keys
let previewTimer: ReturnType<typeof setTimeout> | null = null;
let finalizeTimer: ReturnType<typeof setTimeout> | null = null;
let calLengthTimer: ReturnType<typeof setTimeout> | null = null;
let saveTimer: ReturnType<typeof setTimeout> | null = null;
let lastNodeClick: { index: number; time: number } | null = null;
let computeSeq = 0;
let hydrating = false;

let lastPreviewKey: string | null = null;
let lastFullResKey: string | null = null;
let lastManualKey: string | null = null;

const isArucoMode = computed<boolean>(
  () => calibrationMode.value === "auto" || calibrationMode.value === "marker_pads"
);

const isUsingRectifiedPhoto = computed<boolean>(
  () =>
    isArucoMode.value &&
    rectifiedPhotoPath.value !== null &&
    rectifiedWidthPx.value > 0 &&
    rectifiedHeightPx.value > 0
);

const photoWidthPx = computed<number>(() =>
  isUsingRectifiedPhoto.value ? rectifiedWidthPx.value : origPhotoWidthPx.value
);

const photoHeightPx = computed<number>(() =>
  isUsingRectifiedPhoto.value ? rectifiedHeightPx.value : origPhotoHeightPx.value
);

const hasPhoto = computed<boolean>(
  () => photoUrl.value !== null && photoWidthPx.value > 0 && photoHeightPx.value > 0
);

const isCalibrated = computed<boolean>(
  () => pxPerMm.value !== null && Number.isFinite(pxPerMm.value) && pxPerMm.value > 0
);

const qualityReport = computed<PhotoQualityReport | null>(
  () => calibrationParams.value?.quality ?? null
);

const qualityIssues = computed<PhotoQualityIssue[]>(() => qualityReport.value?.issues ?? []);

const hasQualityWarning = computed<boolean>(() => qualityIssues.value.length > 0);

const autoCalibrationFailed = computed<boolean>(
  () => isArucoMode.value && calibrationParams.value?.success === false
);

const detectedMarkersOverlay = computed(() => {
  if (!isArucoMode.value || isUsingRectifiedPhoto.value) return [];
  return calibrationParams.value?.detected_markers ?? [];
});

const markerGuidance = computed(() => {
  const fromQuality = calibrationParams.value?.quality?.markers?.guidance ?? [];
  if (fromQuality.length > 0) return fromQuality;
  return calibrationParams.value?.shooting_guidance?.missing_markers ?? [];
});

const retakeTips = computed(() => {
  const fromQuality = calibrationParams.value?.quality?.retake_tips ?? [];
  if (fromQuality.length > 0) return fromQuality;
  return calibrationParams.value?.shooting_guidance?.retake_tips ?? [];
});

const nonMarkerQualityIssues = computed(() =>
  qualityIssues.value.filter((issue) => issue.code !== "missing_markers")
);

const selectedCalibrationPreset = computed(
  () => calibrationPresets.value.find((preset) => preset.id === selectedPresetId.value) ?? null
);

const calibrationMethodLabel = computed<string>(() => {
  if (calibrationMode.value === "marker_pads") return "独立标记板标定（透视校正）";
  if (calibrationMode.value === "auto") return "整板标定（透视校正）";
  return "手动两点标定";
});

const calibrationMethodShort = computed<string>(() => {
  if (calibrationMode.value === "marker_pads") return "独立标记板";
  if (calibrationMode.value === "auto") return "整板标定";
  return "手动两点";
});

const heightCompPreview = computed(() => {
  const h = Number(artifactHeightMm.value);
  const d = Number(shootingDistanceMm.value);
  if (!Number.isFinite(h) || h < 0 || !Number.isFinite(d) || d <= 0) return null;
  if (!heightCompEnabled.value || h <= 1e-9) {
    return {
      enabled: false,
      invalid: false,
      warning: false,
      factor: 1,
      expression: "k = (D - H) / D = 1.0000（未启用高度补偿）",
      explanation: "未启用高度补偿，轮廓按标定面（z = 0 mm）比例直接换算。",
      warningMessage: null as string | null,
    };
  }
  if (d <= h) {
    return {
      enabled: true,
      invalid: true,
      warning: true,
      factor: null as number | null,
      expression: "拍摄距离必须大于器物高度",
      explanation:
        "按针孔透视成像关系：标定面位于 z = 0，器物顶部高 H mm 距镜头 (D - H) mm，在标定面上被放大 D/(D - H) 倍；因此修正后真实尺寸 = 标定面投影尺寸 × (D - H) / D。",
      warningMessage: `拍摄距离（${d.toFixed(1)} mm）必须大于器物高度（${h.toFixed(1)} mm）。`,
    };
  }
  const factor = (d - h) / d;
  const ratio = d / h;
  const warning = ratio < 5;
  const reduction = (1 - factor) * 100;
  return {
    enabled: true,
    invalid: factor <= 0.05,
    warning,
    factor,
    expression: `k = (D - H) / D = (${d.toFixed(1)} - ${h.toFixed(1)}) / ${d.toFixed(1)} = ${factor.toFixed(4)}（放大倍率 ${(d / (d - h)).toFixed(4)}×，修正缩减 -${reduction.toFixed(2)}%）`,
    explanation:
      "按针孔透视成像关系：标定面位于 z = 0，器物顶部高 H mm 距镜头 (D - H) mm，在标定面上被放大 D/(D - H) 倍；因此修正后真实尺寸 = 标定面投影尺寸 × (D - H) / D。",
    warningMessage: warning
      ? `拍摄距离不足 5 倍器物高度：当前 ${d.toFixed(1)} mm / ${h.toFixed(1)} mm = ${ratio.toFixed(2)}×（建议 ≥ ${(5 * h).toFixed(0)} mm）。`
      : null,
  };
});

const mmPerPx = computed<number | null>(() => {
  if (!isCalibrated.value || pxPerMm.value === null) return null;
  return 1 / pxPerMm.value;
});

const zoomPercent = computed<number>(() => Math.round(zoomScale.value * 100));

const cursorMm = computed<[number, number] | null>(() => {
  if (!cursorImgPx.value || !isCalibrated.value || pxPerMm.value === null) return null;
  return [cursorImgPx.value[0] / pxPerMm.value, cursorImgPx.value[1] / pxPerMm.value];
});

const isManualEdited = computed<boolean>(() => manualControlPointsMm.value !== null);
const canUndoNode = computed<boolean>(() => nodeUndoStack.value.length > 0);
const canRedoNode = computed<boolean>(() => nodeRedoStack.value.length > 0);

function cloneNodes(nodes: [number, number][]): [number, number][] {
  return nodes.map((pt): [number, number] => [pt[0], pt[1]]);
}

function clearNodeHistory(): void {
  nodeUndoStack.value = [];
  nodeRedoStack.value = [];
  lastNodeClick = null;
}

function pushNodeUndoSnapshot(): void {
  const entry: NodeHistoryEntry = {
    manualNodes: manualControlPointsMm.value ? cloneNodes(manualControlPointsMm.value) : null,
  };
  nodeUndoStack.value = [...nodeUndoStack.value.slice(-(MAX_NODE_HISTORY - 1)), entry];
  nodeRedoStack.value = [];
}

const editableNodesMm = computed<[number, number][]>(() => {
  if (draggingNodePointsMm.value) return draggingNodePointsMm.value;
  if (manualControlPointsMm.value) return manualControlPointsMm.value;
  return contourResult.value?.base_contour.control_points_mm ?? [];
});

const showDraggableNodes = computed<boolean>(
  () =>
    hasPhoto.value &&
    isCalibrated.value &&
    editNodesMode.value &&
    !calibratingMode.value &&
    editableNodesMm.value.length >= 3
);

const offsetDeltaMm = computed<{ dw: number; dh: number } | null>(() => {
  const res = contourResult.value;
  if (!res || !res.offset_contour) return null;
  return {
    dw: res.offset_contour.bbox_mm.width_mm - res.base_contour.bbox_mm.width_mm,
    dh: res.offset_contour.bbox_mm.height_mm - res.base_contour.bbox_mm.height_mm,
  };
});

const activeExportContour = computed<FittedContourMm | null>(() => {
  const res = contourResult.value;
  if (!res) return null;
  return res.offset_contour ?? res.base_contour;
});

const canExportDxf = computed<boolean>(() => {
  const target = activeExportContour.value;
  return Boolean(
    target && target.polyline_mm.length >= 3 && !extracting.value && !exportingDxf.value
  );
});

const selectedMaterial = computed<MaterialProfile | null>(() => {
  if (selectedMaterialId.value !== null) {
    const exact = materials.value.find((m) => m.id === selectedMaterialId.value);
    if (exact) return exact;
  }
  return materials.value[0] ?? null;
});

const isSelectedMaterialUnfinalized = computed<boolean>(
  () => selectedMaterial.value?.status === "draft"
);

const selectedEquipment = computed<EquipmentProfile | null>(() => {
  if (selectedEquipmentId.value !== null) {
    const exact = equipmentList.value.find((e) => e.id === selectedEquipmentId.value);
    if (exact) return exact;
  }
  return equipmentList.value[0] ?? null;
});

const isSelectedMaterialEpe = computed<boolean>(() => {
  const mat = selectedMaterial.value;
  if (!mat) return false;
  const hay = `${mat.name} ${mat.grade} ${mat.supplier}`.toLowerCase();
  return (
    hay.includes("epe") ||
    hay.includes("聚乙烯") ||
    hay.includes("珍珠棉") ||
    hay.includes("polyethylene")
  );
});

const hasLaserEpeWarning = computed<boolean>(
  () => selectedEquipment.value?.equipment_type === "laser" && isSelectedMaterialEpe.value
);

const isSelectedEquipmentCnc = computed<boolean>(
  () => selectedEquipment.value?.equipment_type === "cnc_mill"
);

const exceedsEquipmentMaxThickness = computed<boolean>(() => {
  const eq = selectedEquipment.value;
  if (!eq) return false;
  const reqT = Number(sheetThicknessMm.value);
  return Number.isFinite(reqT) && reqT > eq.max_thickness_mm + 1e-6;
});

const canRunNesting = computed<boolean>(() =>
  Boolean(
    layerPlan.value &&
      layerPlan.value.layers.length > 0 &&
      Number(sheetLengthMm.value) > 0 &&
      Number(sheetWidthMm.value) > 0 &&
      !nestingBusy.value &&
      !generatingLayers.value
  )
);

const activeNestedSheet = computed<NestedSheetMm | null>(() => {
  const res = nestingResult.value;
  if (!res || res.sheets.length === 0) return null;
  return res.sheets.find((s) => s.sheet_index === activeSheetIndex.value) ?? res.sheets[0];
});

const canGenerateJobSheet = computed<boolean>(() =>
  Boolean((contourResult.value || layerPlan.value) && !generatingJobSheet.value && !extracting.value)
);

const canExportOutsourceZip = computed<boolean>(() =>
  Boolean(
    (contourResult.value || layerPlan.value) &&
      !exportingOutsourceZip.value &&
      !extracting.value &&
      !isSelectedEquipmentCnc.value
  )
);

const availableThicknessSpecsMm = computed<number[]>(() => {
  const specs = selectedMaterial.value?.thickness_specs_mm ?? [];
  return specs.length > 0 ? specs : [10, 20, 30, 50];
});

const predictedLayerSummary = computed<{
  valid: boolean;
  layerCount: number;
  totalHeightMm: number;
  excessMm: number;
}>(() => {
  const h = Number(artifactHeightMm.value);
  const t = Number(sheetThicknessMm.value);
  if (!Number.isFinite(h) || h <= 0 || !Number.isFinite(t) || t <= 0) {
    return { valid: false, layerCount: 0, totalHeightMm: 0, excessMm: 0 };
  }
  const layerCount = Math.max(1, Math.ceil(h / t - 1e-9));
  const totalHeightMm = Math.round(layerCount * t * 1000) / 1000;
  const excessMm = Math.max(0, Math.round((totalHeightMm - h) * 1000) / 1000);
  return { valid: true, layerCount, totalHeightMm, excessMm };
});

const activeLayerSlice = computed<LayerSliceMm | null>(() => {
  const plan = layerPlan.value;
  if (!plan || plan.layers.length === 0) return null;
  if (selectedLayerIndex.value !== null) {
    const found = plan.layers.find((l) => l.layer_index === selectedLayerIndex.value);
    if (found) return found;
  }
  return plan.layers[0];
});

const isScanSlicePlan = computed<boolean>(
  () =>
    layerPlan.value?.slice_source === "scan_slice" ||
    layerPlan.value?.layers.some((l) => l.scale_source === "scan_slice") === true
);

const canGenerateLayers = computed<boolean>(() =>
  Boolean(
    contourResult.value &&
      contourResult.value.base_contour.polyline_mm.length >= 3 &&
      predictedLayerSummary.value.valid &&
      !extracting.value &&
      !generatingLayers.value
  )
);

const canDrawNoPressureZone = computed<boolean>(() =>
  Boolean(
    captureMode.value === "photo" &&
      !isScanSlicePlan.value &&
      contourResult.value &&
      contourResult.value.base_contour.polyline_mm.length >= 3 &&
      pxPerMm.value &&
      pxPerMm.value > 0 &&
      !isTaskLocked.value
  )
);

const isNoPressureZonesStale = computed<boolean>(() =>
  hasStaleNoPressureZones(noPressureZones.value, layerPlan.value)
);

const noPressureOverlayPolys = computed(() => {
  const scale = contourResult.value?.px_per_mm ?? pxPerMm.value;
  if (!scale || scale <= 0) return [];
  return noPressureZones.value.map((zone) => ({
    id: zone.id,
    name: zone.name,
    selected: zone.id === selectedNoPressureZoneId.value,
    points: zone.points_mm.map(([x, y]) => `${(x * scale).toFixed(2)},${(y * scale).toFixed(2)}`).join(" "),
  }));
});

const noPressureDraftSvgPoints = computed<string>(() => {
  const scale = contourResult.value?.px_per_mm ?? pxPerMm.value;
  if (!scale || scale <= 0) return "";
  if (noPressureDrawMode.value === "rect" && noPressureRectStartMm.value && noPressureRectCurrentMm.value) {
    const rect = normalizeRectPointsMm(
      noPressureRectStartMm.value[0],
      noPressureRectStartMm.value[1],
      noPressureRectCurrentMm.value[0],
      noPressureRectCurrentMm.value[1]
    );
    return rect.points_mm.map(([x, y]) => `${(x * scale).toFixed(2)},${(y * scale).toFixed(2)}`).join(" ");
  }
  if (noPressureDrawMode.value === "polygon" && noPressureDraftPointsMm.value.length > 0) {
    return noPressureDraftPointsMm.value
      .map(([x, y]) => `${(x * scale).toFixed(2)},${(y * scale).toFixed(2)}`)
      .join(" ");
  }
  return "";
});

const canExportLayeredDxf = computed<boolean>(() =>
  Boolean(
    layerPlan.value &&
      layerPlan.value.layers.length > 0 &&
      !generatingLayers.value &&
      !extracting.value &&
      !exportingDxf.value
  )
);

const hasAnyProfileViewContour = computed<boolean>(
  () =>
    Boolean(frontViewState.value.contour_result?.base_contour.polyline_mm.length) ||
    Boolean(sideViewState.value.contour_result?.base_contour.polyline_mm.length)
);

const frontViewStatusText = computed<string>(() => {
  if (frontViewState.value.contour_result) {
    const h = frontViewState.value.contour_result.base_contour.bbox_mm.height_mm;
    return `已提轮廓 · 高 ${h.toFixed(1)}mm`;
  }
  if (frontViewState.value.px_per_mm) return "已标定";
  if (frontPhotoFilename.value) return "待标定";
  return "未导入";
});

const sideViewStatusText = computed<string>(() => {
  if (sideViewState.value.contour_result) {
    const h = sideViewState.value.contour_result.base_contour.bbox_mm.height_mm;
    return `已提轮廓 · 高 ${h.toFixed(1)}mm`;
  }
  if (sideViewState.value.px_per_mm) return "已标定";
  if (sidePhotoFilename.value) return "待标定";
  return "未导入";
});

const missingThreeViewsFor3D = computed<string[]>(() => {
  const missing: string[] = [];
  if (!contourResult.value?.base_contour.polyline_mm.length || !(pxPerMm.value && pxPerMm.value > 0)) {
    missing.push("俯视图");
  }
  if (
    !frontViewState.value.contour_result?.base_contour.polyline_mm.length ||
    !(frontViewState.value.px_per_mm && frontViewState.value.px_per_mm > 0)
  ) {
    missing.push("正面图");
  }
  if (
    !sideViewState.value.contour_result?.base_contour.polyline_mm.length ||
    !(sideViewState.value.px_per_mm && sideViewState.value.px_per_mm > 0)
  ) {
    missing.push("侧面图");
  }
  return missing;
});

const threeView3DReady = computed<boolean>(() => missingThreeViewsFor3D.value.length === 0);

const visualHullTabStatusText = computed<string>(() => {
  if (threeView3DReady.value) return "三视图齐全";
  return `缺${missingThreeViewsFor3D.value.join("/")}`;
});

const activeLayerSupportBlocks = computed<SupportBlockMm[]>(() => {
  const layer = activeLayerSlice.value;
  if (!layer) return [];
  return layer.support_blocks ?? [];
});

const totalSupportBlockCount = computed<number>(() => {
  const plan = layerPlan.value;
  if (!plan) return 0;
  return plan.layers.reduce((sum, l) => sum + (l.support_blocks?.length ?? 0), 0);
});

function supportBlockDisplayPointsMm(sb: SupportBlockMm): [number, number][] {
  if (sb.shape === "polygon" && sb.points_mm && sb.points_mm.length >= 3) {
    return sb.points_mm;
  }
  if (sb.shape === "circle") {
    const r = Math.max(1, sb.radius_mm ?? sb.width_mm / 2);
    const pts: [number, number][] = [];
    for (let i = 0; i < 32; i++) {
      const a = (2 * Math.PI * i) / 32;
      pts.push([sb.center_x_mm + r * Math.cos(a), sb.center_y_mm + r * Math.sin(a)]);
    }
    return pts;
  }
  const hw = Math.max(1, sb.width_mm) / 2;
  const hh = Math.max(1, sb.height_mm) / 2;
  return [
    [sb.center_x_mm - hw, sb.center_y_mm - hh],
    [sb.center_x_mm + hw, sb.center_y_mm - hh],
    [sb.center_x_mm + hw, sb.center_y_mm + hh],
    [sb.center_x_mm - hw, sb.center_y_mm + hh],
  ];
}

const activeSupportBlocksSvg = computed(() => {
  const res = contourResult.value;
  if (!res || !showLayerPreview.value || !showSupportBlocks.value || draggingNodePointsMm.value) {
    return [];
  }
  const scale = res.px_per_mm;
  return activeLayerSupportBlocks.value.map((sb) => {
    const pts = supportBlockDisplayPointsMm(sb);
    const svgPoints = pts.map(([x, y]) => `${(x * scale).toFixed(2)},${(y * scale).toFixed(2)}`).join(" ");
    const centerPos = imageToViewport(sb.center_x_mm * scale, sb.center_y_mm * scale);
    let resizeHandle: { left: number; top: number } | null = null;
    if (sb.shape === "rect") {
      resizeHandle = imageToViewport(
        (sb.center_x_mm + sb.width_mm / 2) * scale,
        (sb.center_y_mm + sb.height_mm / 2) * scale
      );
    } else if (sb.shape === "circle") {
      const r = sb.radius_mm ?? sb.width_mm / 2;
      resizeHandle = imageToViewport((sb.center_x_mm + r) * scale, sb.center_y_mm * scale);
    }
    const polyHandles =
      sb.shape === "polygon" && sb.points_mm
        ? sb.points_mm.map(([px, py], idx) => ({
            index: idx,
            ...imageToViewport(px * scale, py * scale),
          }))
        : [];
    return {
      block: sb,
      svgPoints,
      centerPos,
      resizeHandle,
      polyHandles,
      isSelected: selectedSupportId.value === sb.id,
    };
  });
});

function nextSupportAssemblyOrder(): number {
  const plan = layerPlan.value;
  if (!plan) return 1;
  let maxOrd = 0;
  for (const l of plan.layers) {
    for (const sb of l.support_blocks ?? []) {
      if (sb.assembly_order > maxOrd) maxOrd = sb.assembly_order;
    }
  }
  return maxOrd + 1;
}

function addSupportBlock(shape: SupportBlockShape): void {
  if (isTaskLocked.value) return;
  const layer = activeLayerSlice.value;
  if (!layer) return;
  const bb = layer.bbox_mm;
  const cx = Number(((bb.min_x_mm + bb.max_x_mm) / 2).toFixed(2));
  const cy = Number(((bb.min_y_mm + bb.max_y_mm) / 2).toFixed(2));
  const defaultW = Number(Math.max(10, Math.min(60, bb.width_mm * 0.3)).toFixed(1));
  const defaultH = Number(Math.max(10, Math.min(40, bb.height_mm * 0.22)).toFixed(1));
  const defaultR = Number(Math.max(6, Math.min(25, Math.min(bb.width_mm, bb.height_mm) * 0.14)).toFixed(1));

  const existing = layer.support_blocks ?? [];
  const nextIdx = existing.length + 1;
  const order = nextSupportAssemblyOrder();
  const id = `sup-${layer.layer_index}-${Date.now()}-${nextIdx}`;
  const label = `S${order}`;

  let newBlock: SupportBlockMm;
  if (shape === "circle") {
    newBlock = {
      id,
      label,
      shape: "circle",
      assembly_order: order,
      center_x_mm: cx,
      center_y_mm: cy,
      width_mm: Number((defaultR * 2).toFixed(1)),
      height_mm: Number((defaultR * 2).toFixed(1)),
      radius_mm: defaultR,
      points_mm: null,
      notes: "",
    };
  } else if (shape === "polygon") {
    const hw = defaultW / 2;
    const hh = defaultH / 2;
    const pts: [number, number][] = [
      [Number((cx - hw).toFixed(2)), Number((cy - hh * 0.7).toFixed(2))],
      [Number((cx + hw).toFixed(2)), Number((cy - hh).toFixed(2))],
      [Number((cx + hw * 0.85).toFixed(2)), Number((cy + hh).toFixed(2))],
      [Number((cx - hw * 0.85).toFixed(2)), Number((cy + hh).toFixed(2))],
    ];
    newBlock = {
      id,
      label,
      shape: "polygon",
      assembly_order: order,
      center_x_mm: cx,
      center_y_mm: cy,
      width_mm: defaultW,
      height_mm: defaultH,
      radius_mm: null,
      points_mm: pts,
      notes: "",
    };
  } else {
    newBlock = {
      id,
      label,
      shape: "rect",
      assembly_order: order,
      center_x_mm: cx,
      center_y_mm: cy,
      width_mm: defaultW,
      height_mm: defaultH,
      radius_mm: null,
      points_mm: null,
      notes: "",
    };
  }

  layer.support_blocks = [...existing, newBlock];
  selectedSupportId.value = newBlock.id;
  showLayerPreview.value = true;
  showSupportBlocks.value = true;
  scheduleAutoSave();
}

function updateSupportBlockField(
  supportId: string,
  updater: (sb: SupportBlockMm) => void
): void {
  if (isTaskLocked.value) return;
  const layer = activeLayerSlice.value;
  if (!layer || !layer.support_blocks) return;
  const target = layer.support_blocks.find((s) => s.id === supportId);
  if (!target) return;
  updater(target);
  if (target.shape === "circle") {
    const r = Math.max(1, Number(target.radius_mm) || target.width_mm / 2 || 10);
    target.radius_mm = Number(r.toFixed(2));
    target.width_mm = Number((r * 2).toFixed(2));
    target.height_mm = Number((r * 2).toFixed(2));
  } else if (target.shape === "rect") {
    target.width_mm = Number(Math.max(2, Number(target.width_mm) || 10).toFixed(2));
    target.height_mm = Number(Math.max(2, Number(target.height_mm) || 10).toFixed(2));
  } else if (target.shape === "polygon" && target.points_mm && target.points_mm.length >= 3) {
    const xs = target.points_mm.map((p) => p[0]);
    const ys = target.points_mm.map((p) => p[1]);
    const minX = Math.min(...xs);
    const maxX = Math.max(...xs);
    const minY = Math.min(...ys);
    const maxY = Math.max(...ys);
    target.center_x_mm = Number(((minX + maxX) / 2).toFixed(2));
    target.center_y_mm = Number(((minY + maxY) / 2).toFixed(2));
    target.width_mm = Number(Math.max(1, maxX - minX).toFixed(2));
    target.height_mm = Number(Math.max(1, maxY - minY).toFixed(2));
  }
  scheduleAutoSave();
}

function addPolygonSupportVertex(supportId: string): void {
  updateSupportBlockField(supportId, (sb) => {
    if (sb.shape !== "polygon" || !sb.points_mm || sb.points_mm.length < 3) return;
    const pts = sb.points_mm;
    const a = pts[0];
    const b = pts[1];
    const mid: [number, number] = [
      Number(((a[0] + b[0]) / 2).toFixed(2)),
      Number(((a[1] + b[1]) / 2).toFixed(2)),
    ];
    sb.points_mm = [a, mid, ...pts.slice(1)];
  });
}

function removeSupportBlock(supportId: string): void {
  if (isTaskLocked.value) return;
  const layer = activeLayerSlice.value;
  if (!layer || !layer.support_blocks) return;
  layer.support_blocks = layer.support_blocks.filter((s) => s.id !== supportId);
  if (selectedSupportId.value === supportId) selectedSupportId.value = null;
  scheduleAutoSave();
}

function onSupportMovePointerDown(sb: SupportBlockMm, event: PointerEvent): void {
  if (isTaskLocked.value || event.button !== 0 || !contourResult.value) return;
  event.stopPropagation();
  const imgPt = clientToImagePx(event.clientX, event.clientY);
  if (!imgPt) return;
  const scale = contourResult.value.px_per_mm;
  selectedSupportId.value = sb.id;
  viewportRef.value?.setPointerCapture(event.pointerId);
  dragState.value = {
    kind: "support-move",
    pointerId: event.pointerId,
    supportId: sb.id,
    startImgMm: [imgPt[0] / scale, imgPt[1] / scale],
    origCenter: [sb.center_x_mm, sb.center_y_mm],
    origPoints: sb.points_mm ? sb.points_mm.map(([x, y]): [number, number] => [x, y]) : null,
  };
}

function onSupportResizePointerDown(sb: SupportBlockMm, event: PointerEvent): void {
  if (isTaskLocked.value || event.button !== 0) return;
  event.stopPropagation();
  selectedSupportId.value = sb.id;
  viewportRef.value?.setPointerCapture(event.pointerId);
  dragState.value = {
    kind: "support-resize",
    pointerId: event.pointerId,
    supportId: sb.id,
  };
}

function onSupportPolyVertexPointerDown(
  sb: SupportBlockMm,
  vertexIndex: number,
  event: PointerEvent
): void {
  if (isTaskLocked.value || event.button !== 0) return;
  event.stopPropagation();
  selectedSupportId.value = sb.id;
  if (event.shiftKey && sb.points_mm && sb.points_mm.length > 3) {
    updateSupportBlockField(sb.id, (target) => {
      if (target.points_mm && target.points_mm.length > 3) {
        target.points_mm = target.points_mm.filter((_, idx) => idx !== vertexIndex);
      }
    });
    return;
  }
  viewportRef.value?.setPointerCapture(event.pointerId);
  dragState.value = {
    kind: "support-poly-vertex",
    pointerId: event.pointerId,
    supportId: sb.id,
    vertexIndex,
  };
}

function serializeThreeViewData(): string | null {
  const payload: StoredThreeViewData = {
    front: frontViewState.value,
    side: sideViewState.value,
    profile_result: profileResult.value,
    profile_error: profileError.value,
    use_profile_for_layers: useProfileForLayers.value,
  };
  return JSON.stringify(payload);
}

async function runExtractHeightProfile(options?: { silentIfEmpty?: boolean }): Promise<HeightProfileResult | null> {
  const frontPoly = frontViewState.value.contour_result?.base_contour.polyline_mm ?? null;
  const sidePoly = sideViewState.value.contour_result?.base_contour.polyline_mm ?? null;
  if (!frontPoly && !sidePoly) {
    profileResult.value = null;
    if (!options?.silentIfEmpty) {
      profileError.value = "尚未提取正面或侧面轮廓，已回退手动逐层缩放。";
    } else {
      profileError.value = null;
    }
    return null;
  }
  const hMm = Number(artifactHeightMm.value);
  const tMm = Number(sheetThicknessMm.value);
  if (!Number.isFinite(hMm) || hMm <= 0 || !Number.isFinite(tMm) || tMm <= 0) {
    return null;
  }
  extractingProfile.value = true;
  try {
    const res = await extractHeightProfile({
      artifactHeightMm: hMm,
      sheetThicknessMm: tMm,
      frontPolylineMm: frontPoly,
      sidePolylineMm: sidePoly,
      topBboxMm: contourResult.value?.base_contour.bbox_mm ?? null,
    });
    profileResult.value = res;
    if (res.success) {
      profileError.value = null;
    } else {
      profileError.value = res.failure_reason || "剖面提取失败，已回退手动缩放。";
    }
    scheduleAutoSave();
    return res;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    profileResult.value = null;
    profileError.value = `剖面提取失败，已回退手动缩放：${msg}`;
    scheduleAutoSave();
    return null;
  } finally {
    extractingProfile.value = false;
  }
}

function handleSideViewPhotoUpdated(viewKind: "front" | "side", project: CaptureProject): void {
  upsertProjectInList(project);
  if (viewKind === "front") {
    frontPhotoFilename.value = project.front_photo_filename;
    frontPhotoWidthPx.value = project.front_photo_width_px ?? 0;
    frontPhotoHeightPx.value = project.front_photo_height_px ?? 0;
  } else {
    sidePhotoFilename.value = project.side_photo_filename;
    sidePhotoWidthPx.value = project.side_photo_width_px ?? 0;
    sidePhotoHeightPx.value = project.side_photo_height_px ?? 0;
  }
  void refreshSideThumbUrls(project.id);
  emit("db-updated");
}

function handleSideViewStateUpdate(viewKind: "front" | "side", next: SideViewStateStored): void {
  if (viewKind === "front") {
    frontViewState.value = next;
  } else {
    sideViewState.value = next;
  }
  scheduleAutoSave();
}

function handleSideViewContourChanged(): void {
  void runExtractHeightProfile({ silentIfEmpty: true });
}

function applyMeasuredHeightFromProfile(): void {
  const h =
    profileResult.value?.measured_height_mm ??
    frontViewState.value.contour_result?.base_contour.bbox_mm.height_mm ??
    sideViewState.value.contour_result?.base_contour.bbox_mm.height_mm;
  if (h && Number.isFinite(h) && h > 0) {
    artifactHeightMm.value = Number(h.toFixed(1));
    scheduleAutoSave();
    void runExtractHeightProfile({ silentIfEmpty: true });
  }
}

function buildBaseContourSignature(res: ContourExtractionResult | null): string | null {
  if (!res) return null;
  const b = res.base_contour.bbox_mm;
  return JSON.stringify({
    w: b.width_mm,
    h: b.height_mm,
    a: res.base_contour.area_mm2,
    p: res.base_contour.perimeter_mm,
    n: res.base_contour.polyline_mm.length,
    manual: Boolean(res.is_manual_edited),
  });
}

const isLayerPlanStale = computed<boolean>(() => {
  if (!layerPlan.value || !layerPlanBaseSignature.value) return false;
  return buildBaseContourSignature(contourResult.value) !== layerPlanBaseSignature.value;
});

function defaultTaskCodeForProject(projectId: number | null): string {
  const id = projectId !== null && projectId > 0 ? projectId : 1;
  return `PS-${String(id).padStart(4, "0")}`;
}

function buildCurrentExportSignature(): string | null {
  const res = contourResult.value;
  const target = activeExportContour.value;
  if (!res || !target) return null;
  return JSON.stringify({
    projectId: activeProjectId.value,
    projectName: projectName.value.trim() || "未命名取型项目",
    taskCode: taskCode.value.trim() || defaultTaskCodeForProject(activeProjectId.value),
    offsetMm: res.offset_mm,
    toleranceMm: res.tolerance_mm,
    widthMm: target.bbox_mm.width_mm,
    heightMm: target.bbox_mm.height_mm,
    areaMm2: target.area_mm2,
    perimeterMm: target.perimeter_mm,
    vertices: target.polyline_mm.length,
  });
}

const isExportStale = computed<boolean>(() => {
  if (!lastExportResult.value || !lastExportSignature.value) return false;
  return buildCurrentExportSignature() !== lastExportSignature.value;
});

function normalizedThreshold(): number {
  return Math.max(0, Math.min(255, Math.round(Number(thresholdValue.value) || 0)));
}

function normalizedOffsetMm(): number {
  const val = Number(offsetMm.value);
  return Number.isFinite(val) && val >= 0 ? val : 0;
}

function normalizedToleranceMm(): number {
  const val = Number(toleranceMm.value);
  return Number.isFinite(val) && val >= 0.05 ? val : 0.5;
}

function normalizedShootingDistanceMm(): number {
  const val = Number(shootingDistanceMm.value);
  return Number.isFinite(val) && val > 0 ? val : 1500;
}

function heightCompensationArgs(): {
  heightCompensationEnabled: boolean;
  artifactHeightMm: number | null;
  shootingDistanceMm: number | null;
} {
  const enabled = heightCompEnabled.value;
  const h = Number(artifactHeightMm.value);
  const d = normalizedShootingDistanceMm();
  return {
    heightCompensationEnabled: enabled,
    artifactHeightMm: Number.isFinite(h) ? h : null,
    shootingDistanceMm: Number.isFinite(d) ? d : null,
  };
}

function buildAutoParamKey(): string {
  return JSON.stringify({
    projectId: activeProjectId.value,
    calibrationMode: calibrationMode.value,
    useRectified: isUsingRectifiedPhoto.value,
    rectifiedPhotoPath: rectifiedPhotoPath.value,
    pxPerMm: pxPerMm.value,
    threshold: normalizedThreshold(),
    foregroundMode: foregroundMode.value,
    offsetMm: normalizedOffsetMm(),
    toleranceMm: normalizedToleranceMm(),
    ...heightCompensationArgs(),
  });
}

function buildManualParamKey(nodes: [number, number][]): string {
  return JSON.stringify({
    projectId: activeProjectId.value,
    pxPerMm: pxPerMm.value,
    nodes,
    offsetMm: normalizedOffsetMm(),
    toleranceMm: normalizedToleranceMm(),
    ...heightCompensationArgs(),
  });
}

function resetComputeKeys(): void {
  lastPreviewKey = null;
  lastFullResKey = null;
  lastManualKey = null;
}

function bezierSegmentsToSvgPath(
  segments: BezierSegmentMm[],
  scalePxPerMm: number
): string {
  if (!segments.length) return "";
  const first = segments[0][0];
  const parts: string[] = [
    `M ${(first[0] * scalePxPerMm).toFixed(2)} ${(first[1] * scalePxPerMm).toFixed(2)}`,
  ];
  for (const [, c1, c2, p3] of segments) {
    parts.push(
      `C ${(c1[0] * scalePxPerMm).toFixed(2)} ${(c1[1] * scalePxPerMm).toFixed(2)}, ${(
        c2[0] * scalePxPerMm
      ).toFixed(2)} ${(c2[1] * scalePxPerMm).toFixed(2)}, ${(p3[0] * scalePxPerMm).toFixed(2)} ${(
        p3[1] * scalePxPerMm
      ).toFixed(2)}`
    );
  }
  parts.push("Z");
  return parts.join(" ");
}

const baseSvgPath = computed<string>(() => {
  const res = contourResult.value;
  if (!res) return "";
  return bezierSegmentsToSvgPath(res.base_contour.bezier_segments_mm, res.px_per_mm);
});

const offsetSvgPath = computed<string>(() => {
  const res = contourResult.value;
  if (!res || !res.offset_contour) return "";
  return bezierSegmentsToSvgPath(res.offset_contour.bezier_segments_mm, res.px_per_mm);
});

const layerSvgPaths = computed<
  { layerIndex: number; layerCode: string; path: string; isSelected: boolean }[]
>(() => {
  const res = contourResult.value;
  const plan = layerPlan.value;
  if (!res || !plan || !showLayerPreview.value) return [];
  const scale = res.px_per_mm;
  const activeIdx = activeLayerSlice.value?.layer_index ?? null;
  return plan.layers.map((layer) => ({
    layerIndex: layer.layer_index,
    layerCode: layer.layer_code,
    path: bezierSegmentsToSvgPath(layer.bezier_segments_mm, scale),
    isSelected: layer.layer_index === activeIdx,
  }));
});

const activeLayerCalloutScreen = computed(() => {
  const res = contourResult.value;
  const layer = activeLayerSlice.value;
  if (!res || !layer || !showLayerPreview.value) return null;
  const b = layer.bbox_mm;
  const s = res.px_per_mm;
  const topMid = imageToViewport(((b.min_x_mm + b.max_x_mm) / 2) * s, b.min_y_mm * s);
  return {
    left: topMid.left,
    top: topMid.top - 36,
    layerCode: layer.layer_code,
    widthMm: b.width_mm,
    heightMm: b.height_mm,
    offsetMm: layer.offset_mm,
    scalePct: Math.round(layer.scale_ratio * 1000) / 10,
  };
});

const draggingPolygonSvgPoints = computed<string>(() => {
  if (!draggingNodePointsMm.value || !pxPerMm.value) return "";
  const s = pxPerMm.value;
  return draggingNodePointsMm.value
    .map((pt) => `${(pt[0] * s).toFixed(2)},${(pt[1] * s).toFixed(2)}`)
    .join(" ");
});

function imageToViewport(imgX: number, imgY: number): { left: number; top: number } {
  return {
    left: panX.value + imgX * zoomScale.value,
    top: panY.value + imgY * zoomScale.value,
  };
}

const contourNodesScreen = computed(() => {
  if (!showDraggableNodes.value || !pxPerMm.value) return [];
  const s = pxPerMm.value;
  return editableNodesMm.value.map((pt, index) => {
    const pos = imageToViewport(pt[0] * s, pt[1] * s);
    return {
      index,
      left: pos.left,
      top: pos.top,
      xMm: pt[0],
      yMm: pt[1],
    };
  });
});

const baseBboxScreen = computed(() => {
  const res = contourResult.value;
  if (!res) return null;
  const b = res.base_contour.bbox_mm;
  const s = res.px_per_mm;
  const tl = imageToViewport(b.min_x_mm * s, b.min_y_mm * s);
  const br = imageToViewport(b.max_x_mm * s, b.max_y_mm * s);
  return {
    topCenter: { left: (tl.left + br.left) / 2, top: tl.top },
    leftCenter: { left: tl.left, top: (tl.top + br.top) / 2 },
    widthMm: b.width_mm,
    heightMm: b.height_mm,
  };
});

const offsetBboxScreen = computed(() => {
  const res = contourResult.value;
  if (!res || !res.offset_contour) return null;
  const b = res.offset_contour.bbox_mm;
  const s = res.px_per_mm;
  const tl = imageToViewport(b.min_x_mm * s, b.min_y_mm * s);
  const br = imageToViewport(b.max_x_mm * s, b.max_y_mm * s);
  return {
    bottomCenter: { left: (tl.left + br.left) / 2, top: br.top },
    rightCenter: { left: br.left, top: (tl.top + br.top) / 2 },
    widthMm: b.width_mm,
    heightMm: b.height_mm,
  };
});

const calibrationLabelScreen = computed(() => {
  if (calibrationMode.value !== "manual" || !p1Px.value || !p2Px.value) return null;
  const midX = (p1Px.value[0] + p2Px.value[0]) / 2;
  const midY = (p1Px.value[1] + p2Px.value[1]) / 2;
  return imageToViewport(midX, midY);
});

const p1Screen = computed(() =>
  calibrationMode.value === "manual" && p1Px.value
    ? imageToViewport(p1Px.value[0], p1Px.value[1])
    : null
);
const p2Screen = computed(() =>
  calibrationMode.value === "manual" && p2Px.value
    ? imageToViewport(p2Px.value[0], p2Px.value[1])
    : null
);

const detectedMarkersScreen = computed(() =>
  detectedMarkersOverlay.value.map((marker) => {
    const center = imageToViewport(marker.center_px[0], marker.center_px[1]);
    return {
      ...marker,
      left: center.left,
      top: center.top,
    };
  })
);

function revokeCurrentPhotoUrl(): void {
  if (photoUrl.value) {
    URL.revokeObjectURL(photoUrl.value);
    photoUrl.value = null;
  }
}

function revokeSideThumbUrls(): void {
  if (frontThumbUrl.value) {
    URL.revokeObjectURL(frontThumbUrl.value);
    frontThumbUrl.value = null;
  }
  if (sideThumbUrl.value) {
    URL.revokeObjectURL(sideThumbUrl.value);
    sideThumbUrl.value = null;
  }
}

async function refreshSideThumbUrls(projectId: number): Promise<void> {
  revokeSideThumbUrls();
  if (frontPhotoFilename.value && frontPhotoWidthPx.value > 0) {
    try {
      frontThumbUrl.value = await readCaptureViewPhotoObjectUrl(
        projectId,
        "front",
        frontPhotoFilename.value
      );
    } catch {
      frontThumbUrl.value = null;
    }
  }
  if (sidePhotoFilename.value && sidePhotoWidthPx.value > 0) {
    try {
      sideThumbUrl.value = await readCaptureViewPhotoObjectUrl(
        projectId,
        "side",
        sidePhotoFilename.value
      );
    } catch {
      sideThumbUrl.value = null;
    }
  }
}

function fitToViewport(): void {
  const el = viewportRef.value;
  if (!el || photoWidthPx.value <= 0 || photoHeightPx.value <= 0) return;
  const rect = el.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;
  const pad = 44;
  const availW = Math.max(100, rect.width - pad * 2);
  const availH = Math.max(100, rect.height - pad * 2);
  const scale = Math.min(availW / photoWidthPx.value, availH / photoHeightPx.value);
  zoomScale.value = Math.max(0.05, Math.min(8, scale));
  panX.value = (rect.width - photoWidthPx.value * zoomScale.value) / 2;
  panY.value = (rect.height - photoHeightPx.value * zoomScale.value) / 2;
}

function zoomByFactor(factor: number, centerClient?: { x: number; y: number }): void {
  const el = viewportRef.value;
  if (!el || !hasPhoto.value) return;
  const rect = el.getBoundingClientRect();
  const cx = centerClient ? centerClient.x - rect.left : rect.width / 2;
  const cy = centerClient ? centerClient.y - rect.top : rect.height / 2;

  const oldScale = zoomScale.value;
  const newScale = Math.max(0.1, Math.min(16, oldScale * factor));
  const imgX = (cx - panX.value) / oldScale;
  const imgY = (cy - panY.value) / oldScale;
  zoomScale.value = newScale;
  panX.value = cx - imgX * newScale;
  panY.value = cy - imgY * newScale;
}

function handleWheel(event: WheelEvent): void {
  if (!hasPhoto.value) return;
  event.preventDefault();
  const factor = event.deltaY < 0 ? 1.15 : 1 / 1.15;
  zoomByFactor(factor, { x: event.clientX, y: event.clientY });
}

function clientToImagePx(clientX: number, clientY: number): [number, number] | null {
  const el = viewportRef.value;
  if (!el || !hasPhoto.value) return null;
  const rect = el.getBoundingClientRect();
  const x = (clientX - rect.left - panX.value) / zoomScale.value;
  const y = (clientY - rect.top - panY.value) / zoomScale.value;
  return [x, y];
}

function clampToImage(pt: [number, number]): [number, number] {
  return [
    Math.max(0, Math.min(photoWidthPx.value, pt[0])),
    Math.max(0, Math.min(photoHeightPx.value, pt[1])),
  ];
}

function onViewportPointerDown(event: PointerEvent): void {
  if (!hasPhoto.value) return;
  if (event.button !== 0 && event.button !== 1) return;
  const el = viewportRef.value;
  if (!el) return;

  if (noPressureDrawMode.value && event.button === 0 && canDrawNoPressureZone.value) {
    const imgPt = clientToImagePx(event.clientX, event.clientY);
    const mmPt = imgPt ? imagePxToMm(clampToImage(imgPt)) : null;
    if (!mmPt) return;
    event.preventDefault();
    el.setPointerCapture(event.pointerId);
    if (noPressureDrawMode.value === "rect") {
      noPressureRectStartMm.value = mmPt;
      noPressureRectCurrentMm.value = mmPt;
      dragState.value = { kind: "npz-rect", pointerId: event.pointerId };
      return;
    }
    const last = noPressureDraftPointsMm.value[noPressureDraftPointsMm.value.length - 1];
    const isDouble =
      event.detail >= 2 ||
      (last !== undefined && Math.hypot(mmPt[0] - last[0], mmPt[1] - last[1]) < 0.4);
    if (isDouble && noPressureDraftPointsMm.value.length >= 3) {
      finishDrawNoPressurePolygon();
      dragState.value = { kind: "none" };
      return;
    }
    noPressureDraftPointsMm.value = [...noPressureDraftPointsMm.value, mmPt];
    dragState.value = { kind: "none" };
    return;
  }

  el.setPointerCapture(event.pointerId);
  dragState.value = {
    kind: "pan-or-click",
    pointerId: event.pointerId,
    startClientX: event.clientX,
    startClientY: event.clientY,
    startPanX: panX.value,
    startPanY: panY.value,
    moved: false,
  };
}

function onHandlePointerDown(handle: "p1" | "p2", event: PointerEvent): void {
  if (!hasPhoto.value || event.button !== 0) return;
  event.stopPropagation();
  const el = viewportRef.value;
  if (el) {
    el.setPointerCapture(event.pointerId);
  }
  dragState.value = {
    kind: "cal-handle",
    pointerId: event.pointerId,
    handle,
  };
}

function deleteContourNode(nodeIndex: number): void {
  if (!showDraggableNodes.value) return;
  const current = editableNodesMm.value;
  if (current.length <= 3) return;
  if (nodeIndex < 0 || nodeIndex >= current.length) return;

  cancelPendingCompute();
  pushNodeUndoSnapshot();
  const updated = current
    .filter((_, idx) => idx !== nodeIndex)
    .map((pt): [number, number] => [pt[0], pt[1]]);
  manualControlPointsMm.value = updated;
  lastManualKey = null;
  void runManualContourRefit(true);
}

function onContourNodePointerDown(nodeIndex: number, event: PointerEvent): void {
  if (!showDraggableNodes.value || event.button !== 0) return;
  event.stopPropagation();

  const now = performance.now();
  const isSecondClick =
    event.detail >= 2 ||
    (lastNodeClick !== null &&
      lastNodeClick.index === nodeIndex &&
      now - lastNodeClick.time <= DOUBLE_CLICK_MS);

  if (isSecondClick) {
    lastNodeClick = null;
    dragState.value = { kind: "none" };
    event.preventDefault();
    deleteContourNode(nodeIndex);
    return;
  }

  lastNodeClick = { index: nodeIndex, time: now };
  dragState.value = {
    kind: "contour-node",
    pointerId: event.pointerId,
    nodeIndex,
    moved: false,
    startClientX: event.clientX,
    startClientY: event.clientY,
    startNodes: cloneNodes(editableNodesMm.value),
  };
}

function onViewportPointerMove(event: PointerEvent): void {
  if (!hasPhoto.value) return;
  const imgPt = clientToImagePx(event.clientX, event.clientY);
  if (
    imgPt &&
    imgPt[0] >= 0 &&
    imgPt[0] <= photoWidthPx.value &&
    imgPt[1] >= 0 &&
    imgPt[1] <= photoHeightPx.value
  ) {
    cursorImgPx.value = imgPt;
  } else {
    cursorImgPx.value = null;
  }

  const drag = dragState.value;
  if (drag.kind === "pan-or-click") {
    const dx = event.clientX - drag.startClientX;
    const dy = event.clientY - drag.startClientY;
    if (!drag.moved && Math.hypot(dx, dy) >= 4) {
      drag.moved = true;
    }
    if (drag.moved) {
      panX.value = drag.startPanX + dx;
      panY.value = drag.startPanY + dy;
    }
  } else if (drag.kind === "cal-handle" && imgPt) {
    const clamped = clampToImage(imgPt);
    if (drag.handle === "p1") {
      p1Px.value = clamped;
    } else {
      p2Px.value = clamped;
    }
    if (p1Px.value && p2Px.value) {
      calibrationPixelDist.value = Math.hypot(
        p2Px.value[0] - p1Px.value[0],
        p2Px.value[1] - p1Px.value[1]
      );
    }
  } else if (drag.kind === "contour-node" && imgPt && pxPerMm.value) {
    const dx = event.clientX - drag.startClientX;
    const dy = event.clientY - drag.startClientY;
    if (!drag.moved && Math.hypot(dx, dy) >= 3) {
      drag.moved = true;
      lastNodeClick = null;
      const el = viewportRef.value;
      if (el) {
        try {
          el.setPointerCapture(drag.pointerId);
        } catch {
          // Ignore if pointer already released
        }
      }
      draggingNodePointsMm.value = cloneNodes(drag.startNodes);
      activeDragNodeIndex.value = drag.nodeIndex;
    }
    if (drag.moved && draggingNodePointsMm.value) {
      const clamped = clampToImage(imgPt);
      const xMm = Number((clamped[0] / pxPerMm.value).toFixed(3));
      const yMm = Number((clamped[1] / pxPerMm.value).toFixed(3));
      const nextNodes = draggingNodePointsMm.value.slice();
      nextNodes[drag.nodeIndex] = [xMm, yMm];
      draggingNodePointsMm.value = nextNodes;
    }
  } else if (drag.kind === "npz-rect" && imgPt) {
    const mmPt = imagePxToMm(clampToImage(imgPt));
    if (mmPt) noPressureRectCurrentMm.value = mmPt;
  } else if (drag.kind === "support-move" && imgPt && contourResult.value) {
    const scale = contourResult.value.px_per_mm;
    const curX = imgPt[0] / scale;
    const curY = imgPt[1] / scale;
    const dxMm = curX - drag.startImgMm[0];
    const dyMm = curY - drag.startImgMm[1];
    updateSupportBlockField(drag.supportId, (sb) => {
      sb.center_x_mm = Number((drag.origCenter[0] + dxMm).toFixed(2));
      sb.center_y_mm = Number((drag.origCenter[1] + dyMm).toFixed(2));
      if (sb.shape === "polygon" && drag.origPoints) {
        sb.points_mm = drag.origPoints.map(([px, py]): [number, number] => [
          Number((px + dxMm).toFixed(2)),
          Number((py + dyMm).toFixed(2)),
        ]);
      }
    });
  } else if (drag.kind === "support-resize" && imgPt && contourResult.value) {
    const scale = contourResult.value.px_per_mm;
    const curX = imgPt[0] / scale;
    const curY = imgPt[1] / scale;
    updateSupportBlockField(drag.supportId, (sb) => {
      if (sb.shape === "rect") {
        sb.width_mm = Number(Math.max(4, Math.abs(curX - sb.center_x_mm) * 2).toFixed(2));
        sb.height_mm = Number(Math.max(4, Math.abs(curY - sb.center_y_mm) * 2).toFixed(2));
      } else if (sb.shape === "circle") {
        const r = Math.max(2, Math.hypot(curX - sb.center_x_mm, curY - sb.center_y_mm));
        sb.radius_mm = Number(r.toFixed(2));
      }
    });
  } else if (drag.kind === "support-poly-vertex" && imgPt && contourResult.value) {
    const scale = contourResult.value.px_per_mm;
    const curX = Number((imgPt[0] / scale).toFixed(2));
    const curY = Number((imgPt[1] / scale).toFixed(2));
    updateSupportBlockField(drag.supportId, (sb) => {
      if (sb.shape === "polygon" && sb.points_mm && drag.vertexIndex < sb.points_mm.length) {
        const nextPts = sb.points_mm.slice();
        nextPts[drag.vertexIndex] = [curX, curY];
        sb.points_mm = nextPts;
      }
    });
  }
}

function onViewportPointerUp(event: PointerEvent): void {
  const drag = dragState.value;
  dragState.value = { kind: "none" };
  const el = viewportRef.value;
  if (el && el.hasPointerCapture(event.pointerId)) {
    el.releasePointerCapture(event.pointerId);
  }

  if (drag.kind === "npz-rect") {
    if (noPressureRectStartMm.value && noPressureRectCurrentMm.value) {
      const rect = normalizeRectPointsMm(
        noPressureRectStartMm.value[0],
        noPressureRectStartMm.value[1],
        noPressureRectCurrentMm.value[0],
        noPressureRectCurrentMm.value[1]
      );
      commitNoPressureZone("rect", rect.points_mm);
    } else {
      noPressureRectStartMm.value = null;
      noPressureRectCurrentMm.value = null;
    }
    return;
  }

  if (
    drag.kind === "support-move" ||
    drag.kind === "support-resize" ||
    drag.kind === "support-poly-vertex"
  ) {
    void persistProjectNow();
    return;
  }

  if (drag.kind === "cal-handle") {
    if (p1Px.value && p2Px.value && calibrationLengthMm.value > 0) {
      void runCalibrationAndExtract();
    } else {
      scheduleAutoSave();
    }
    return;
  }

  if (drag.kind === "contour-node") {
    const finalNodes = draggingNodePointsMm.value;
    draggingNodePointsMm.value = null;
    activeDragNodeIndex.value = null;
    if (drag.moved && finalNodes && finalNodes.length >= 3) {
      cancelPendingCompute();
      pushNodeUndoSnapshot();
      manualControlPointsMm.value = finalNodes;
      lastManualKey = null;
      void runManualContourRefit(true);
    }
    return;
  }

  if (drag.kind === "pan-or-click" && !drag.moved && calibratingMode.value) {
    const imgPt = clientToImagePx(event.clientX, event.clientY);
    if (
      !imgPt ||
      imgPt[0] < 0 ||
      imgPt[0] > photoWidthPx.value ||
      imgPt[1] < 0 ||
      imgPt[1] > photoHeightPx.value
    ) {
      return;
    }

    if (!p1Px.value || (p1Px.value && p2Px.value)) {
      p1Px.value = imgPt;
      p2Px.value = null;
      calibrationPixelDist.value = null;
      errorMessage.value = null;
      scheduleAutoSave();
    } else {
      p2Px.value = imgPt;
      calibrationPixelDist.value = Math.hypot(
        p2Px.value[0] - p1Px.value[0],
        p2Px.value[1] - p1Px.value[1]
      );
      if (calibrationLengthMm.value > 0) {
        void runCalibrationAndExtract();
      } else {
        scheduleAutoSave();
      }
    }
  }
}

function onViewportPointerLeave(): void {
  cursorImgPx.value = null;
}

async function persistProjectNow(): Promise<void> {
  if (activeProjectId.value === null) return;
  if (isTaskLocked.value) {
    saveState.value = "saved";
    return;
  }
  if (saveTimer !== null) {
    clearTimeout(saveTimer);
    saveTimer = null;
  }
  saveState.value = "saving";
  saveError.value = null;
  try {
    const saved = await saveCaptureProject({
      id: activeProjectId.value,
      name: projectName.value.trim() || "未命名取型项目",
      calibration_p1_x_px: p1Px.value ? p1Px.value[0] : null,
      calibration_p1_y_px: p1Px.value ? p1Px.value[1] : null,
      calibration_p2_x_px: p2Px.value ? p2Px.value[0] : null,
      calibration_p2_y_px: p2Px.value ? p2Px.value[1] : null,
      calibration_length_mm:
        Number.isFinite(calibrationLengthMm.value) && calibrationLengthMm.value > 0
          ? calibrationLengthMm.value
          : null,
      px_per_mm: pxPerMm.value,
      threshold_value: normalizedThreshold(),
      foreground_mode: foregroundMode.value,
      offset_mm: normalizedOffsetMm(),
      tolerance_mm: normalizedToleranceMm(),
      contour_result_json: contourResult.value ? JSON.stringify(contourResult.value) : null,
      manual_control_points_json: manualControlPointsMm.value
        ? JSON.stringify(manualControlPointsMm.value)
        : null,
      show_base_contour: showBaseContour.value,
      show_offset_contour: showOffsetContour.value,
      show_bbox: showBbox.value,
      edit_nodes_mode: editNodesMode.value,
      calibration_mode: calibrationMode.value,
      board_preset: boardPreset.value,
      marker_center_dx_mm: normalizedMarkerDxMm(),
      marker_center_dy_mm: normalizedMarkerDyMm(),
      calibration_params_json: buildCalibrationParamsForSave(),
      layer_design_json: serializeLayerDesign(),
      nesting_design_json: serializeNestingDesign(),
      three_view_json: serializeThreeViewData(),
    });
    upsertProjectInList(saved);
    saveState.value = "saved";
    emit("db-updated");
  } catch (err) {
    saveState.value = "error";
    saveError.value = err instanceof Error ? err.message : String(err);
  }
}

async function handleExplicitSave(): Promise<void> {
  if (isTaskLocked.value) return;
  cancelPendingCompute();
  // If the current contour is still a downsampled preview, finalize once on original image before saving.
  if (
    hasPhoto.value &&
    isCalibrated.value &&
    !manualControlPointsMm.value &&
    contourResult.value?.is_preview
  ) {
    await runContourExtraction({ preview: false, saveImmediately: true });
    return;
  }
  await persistProjectNow();
}

function buildDefaultDxfFilename(
  effectiveTask: string,
  effectiveProject: string,
  suffix = ""
): string {
  const safeTask = effectiveTask.replace(/[\\/:*?"<>|\r\n]+/g, "_").trim();
  const safeProj = effectiveProject.replace(/[\\/:*?"<>|\r\n]+/g, "_").trim();
  const unfinalizedSuffix = isSelectedMaterialUnfinalized.value ? "_材料未定版" : "";
  const stem = [safeTask, safeProj].filter(Boolean).join("_") || "packstudio_contour";
  return `${stem}${suffix}${unfinalizedSuffix}.dxf`;
}

function syncLayerDraftValues(plan: LayerPlanResult | null): void {
  const next: Record<
    number,
    { scaleXPct: number; scaleYPct: number; offsetMm: number; scaleSource: LayerScaleSource }
  > = {};
  if (plan) {
    for (const layer of plan.layers) {
      const sx = layer.scale_x_ratio ?? layer.scale_ratio;
      const sy = layer.scale_y_ratio ?? layer.scale_ratio;
      next[layer.layer_index] = {
        scaleXPct: Math.round(sx * 1000) / 10,
        scaleYPct: Math.round(sy * 1000) / 10,
        offsetMm: Math.round(layer.offset_mm * 100) / 100,
        scaleSource: layer.scale_source ?? "default",
      };
    }
  }
  layerDraftValues.value = next;
}

function serializeLayerDesign(): string | null {
  const payload: StoredLayerDesign = {
    artifact_height_mm:
      Number.isFinite(Number(artifactHeightMm.value)) && Number(artifactHeightMm.value) > 0
        ? Number(artifactHeightMm.value)
        : 90,
    material_id: selectedMaterial.value?.id ?? selectedMaterialId.value,
    sheet_thickness_mm:
      Number.isFinite(Number(sheetThicknessMm.value)) && Number(sheetThicknessMm.value) > 0
        ? Number(sheetThicknessMm.value)
        : 30,
    export_mode: layerExportMode.value,
    plan: layerPlan.value,
    selected_layer_index: selectedLayerIndex.value,
    show_layer_preview: showLayerPreview.value,
    no_pressure_zones: noPressureZonesForPlanArchive(layerPlan.value, noPressureZones.value),
  };
  return JSON.stringify(payload);
}

function imagePxToMm(imgPt: [number, number]): [number, number] | null {
  const scale = contourResult.value?.px_per_mm ?? pxPerMm.value;
  if (!scale || scale <= 0) return null;
  return [Number((imgPt[0] / scale).toFixed(3)), Number((imgPt[1] / scale).toFixed(3))];
}

function cancelNoPressureDrawing(): void {
  noPressureDrawMode.value = null;
  noPressureRedrawZoneId.value = null;
  noPressureDraftPointsMm.value = [];
  noPressureRectStartMm.value = null;
  noPressureRectCurrentMm.value = null;
}

function nextNoPressureZoneId(): string {
  return `npz-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
}

function commitNoPressureZone(shape: NoPressureZoneShape, points: [number, number][]): void {
  if (points.length < 3) return;
  const bounds = computeZoneBoundsMm(points);
  if (bounds.width_mm < 0.5 || bounds.height_mm < 0.5) return;
  const redrawId = noPressureRedrawZoneId.value;
  if (redrawId) {
    noPressureZones.value = noPressureZones.value.map((zone) =>
      zone.id === redrawId
        ? {
            ...zone,
            shape,
            points_mm: points,
            ...bounds,
          }
        : zone
    );
    selectedNoPressureZoneId.value = redrawId;
  } else {
    const zone: NoPressureZoneMm = {
      id: nextNoPressureZoneId(),
      name: `禁压区 ${noPressureZones.value.length + 1}`,
      notes: "",
      shape,
      clearance_mm: 5,
      layer_scope: "all",
      layer_indices: [],
      points_mm: points,
      ...bounds,
    };
    noPressureZones.value = [...noPressureZones.value, zone];
    selectedNoPressureZoneId.value = zone.id;
  }
  cancelNoPressureDrawing();
  scheduleAutoSave();
}

function startDrawNoPressure(payload: { shape: NoPressureZoneShape; redrawZoneId?: string | null }): void {
  if (!canDrawNoPressureZone.value) return;
  activeView.value = "top";
  noPressureDrawMode.value = payload.shape;
  noPressureRedrawZoneId.value = payload.redrawZoneId ?? null;
  noPressureDraftPointsMm.value = [];
  noPressureRectStartMm.value = null;
  noPressureRectCurrentMm.value = null;
}

function finishDrawNoPressurePolygon(): void {
  if (noPressureDrawMode.value !== "polygon") return;
  if (noPressureDraftPointsMm.value.length < 3) return;
  commitNoPressureZone("polygon", noPressureDraftPointsMm.value);
}

function selectNoPressureZone(zoneId: string): void {
  selectedNoPressureZoneId.value = zoneId;
}

function removeNoPressureZone(zoneId: string): void {
  noPressureZones.value = noPressureZones.value.filter((zone) => zone.id !== zoneId);
  if (selectedNoPressureZoneId.value === zoneId) {
    selectedNoPressureZoneId.value = noPressureZones.value[0]?.id ?? null;
  }
  if (noPressureRedrawZoneId.value === zoneId) {
    cancelNoPressureDrawing();
  }
  scheduleAutoSave();
}

function updateNoPressureZone(payload: {
  zoneId: string;
  field: "name" | "notes" | "clearance_mm" | "layer_scope" | "layer_indices";
  value: string | number | NoPressureZoneLayerScope | number[];
}): void {
  noPressureZones.value = noPressureZones.value.map((zone) => {
    if (zone.id !== payload.zoneId) return zone;
    if (payload.field === "name") {
      return { ...zone, name: String(payload.value || zone.name) };
    }
    if (payload.field === "notes") {
      return { ...zone, notes: String(payload.value ?? "") };
    }
    if (payload.field === "clearance_mm") {
      const clearance = Math.max(0, Math.min(100, Number(payload.value) || 0));
      return { ...zone, clearance_mm: clearance };
    }
    if (payload.field === "layer_scope") {
      const scope = payload.value === "specific" ? "specific" : "all";
      return {
        ...zone,
        layer_scope: scope,
        layer_indices: scope === "specific" ? zone.layer_indices : [],
      };
    }
    const indices = Array.isArray(payload.value)
      ? payload.value.filter((idx) => Number.isInteger(idx) && idx >= 1)
      : zone.layer_indices;
    return { ...zone, layer_scope: "specific", layer_indices: indices };
  });
  scheduleAutoSave();
}

function serializeNestingDesign(): string | null {
  const payload: StoredNestingDesign = {
    equipment_id: selectedEquipment.value?.id ?? selectedEquipmentId.value,
    sheet_length_mm:
      Number.isFinite(Number(sheetLengthMm.value)) && Number(sheetLengthMm.value) > 0
        ? Number(sheetLengthMm.value)
        : 1200,
    sheet_width_mm:
      Number.isFinite(Number(sheetWidthMm.value)) && Number(sheetWidthMm.value) > 0
        ? Number(sheetWidthMm.value)
        : 1000,
    margin_mm:
      Number.isFinite(Number(sheetMarginMm.value)) && Number(sheetMarginMm.value) >= 0
        ? Number(sheetMarginMm.value)
        : 10,
    part_gap_mm:
      Number.isFinite(Number(sheetPartGapMm.value)) && Number(sheetPartGapMm.value) >= 0
        ? Number(sheetPartGapMm.value)
        : 10,
    allow_rotation: allowNestingRotation.value,
    forced_rotation_deg: allowNestingRotation.value ? null : forcedNestingRotationDeg.value,
    result: nestingResult.value,
    active_sheet_index: activeSheetIndex.value,
  };
  return JSON.stringify(payload);
}

function chooseDefaultEquipment(list: EquipmentProfile[]): EquipmentProfile | null {
  if (list.length === 0) return null;
  const knife = list.find((e) => e.name === "振动刀-默认");
  if (knife) return knife;
  const active = list.find((e) => e.status !== "retired");
  return active ?? list[0];
}

async function loadEquipmentCatalog(): Promise<void> {
  try {
    const list = (await listEquipment()).filter((e) => e.equipment_type !== "scanner");
    equipmentList.value = list;
    if (
      selectedEquipmentId.value === null ||
      !list.some((e) => e.id === selectedEquipmentId.value)
    ) {
      const defEq = chooseDefaultEquipment(list);
      selectedEquipmentId.value = defEq ? defEq.id : null;
    }
  } catch (err) {
    nestingError.value = err instanceof Error ? err.message : String(err);
  }
}

function handleEquipmentChange(event: Event): void {
  const select = event.target as HTMLSelectElement;
  const nextId = Number(select.value);
  selectedEquipmentId.value = Number.isFinite(nextId) ? nextId : null;
  scheduleAutoSave();
}

async function handleCaptureScanModelUpdated(): Promise<void> {
  if (activeProjectId.value === null) return;
  try {
    boundTask.value = await getTaskByCaptureProject(activeProjectId.value);
  } catch {
    // Non-fatal refresh failure
  }
}

const scanOverallIsolateLayerIndex = ref<number | null>(null);
const scanSlicingDetailsExpanded = ref<boolean>(false);

const scanSlicingSummary = computed(() => summarizePlanSlicingWarnings(layerPlan.value));

function jumpToScanSlicingLayer(layerIndex: number): void {
  selectedLayerIndex.value = layerIndex;
  scanOverallIsolateLayerIndex.value = layerIndex;
}

const scanOverallLayers = computed<OverallPreviewLayer[]>(() => {
  const plan = layerPlan.value;
  if (!plan || !plan.layers.length) return [];
  return plan.layers.map((ly) => {
    const alert = getLayerSlicingAlert(ly);
    return {
      layerIndex: ly.layer_index,
      layerCode: ly.layer_code,
      zStartMm: ly.z_start_mm,
      zEndMm: ly.z_end_mm,
      thicknessMm: ly.thickness_mm,
      offsetMm: ly.offset_mm,
      contourCenteredMm: ly.polyline_mm ?? [],
      sectionCenteredMm: ly.section_polyline_mm ?? [],
      contourWidthMm: ly.bbox_mm.width_mm,
      contourDepthMm: ly.bbox_mm.height_mm,
      sectionWidthMm: ly.section_bbox_mm?.width_mm,
      sectionDepthMm: ly.section_bbox_mm?.height_mm,
      hasWarning: alert.hasWarning,
      warningMessage: alert.summaryWarning,
    };
  });
});

function buildScanOverallMesh(
  previewMesh: {
    vertices_f32_b64: string;
    indices_u32_b64: string;
    preview_triangle_count: number;
    is_decimated: boolean;
    decimation_method?: "none" | "voxel_clustering" | "stride_fallback";
    decimation_warning?: string | null;
  } | null,
  activeModel: {
    face_count: number;
    source_filename: string;
    file_format: string;
  } | null
): OverallPreviewMeshData | null {
  if (!previewMesh) return null;
  return {
    verticesF32B64: previewMesh.vertices_f32_b64,
    indicesU32B64: previewMesh.indices_u32_b64,
    originalTriangleCount: activeModel?.face_count ?? previewMesh.preview_triangle_count,
    previewTriangleCount: previewMesh.preview_triangle_count,
    isDecimated: previewMesh.is_decimated,
    decimationWarning: previewMesh.decimation_warning ?? null,
    metaNote: activeModel ? `${activeModel.file_format.toUpperCase()} 扫描网格` : undefined,
  };
}

function handleScanLayersInvalidated(): void {
  if (captureMode.value !== "scan") return;
  layerPlan.value = null;
  nestingResult.value = null;
  lastLayeredExportResult.value = null;
  lastNestedDxfResult.value = null;
  lastJobSheetResult.value = null;
  lastOutsourceZipResult.value = null;
  selectedLayerIndex.value = null;
  scanOverallIsolateLayerIndex.value = null;
  scanSlicingDetailsExpanded.value = false;
  if (boundTask.value) {
    boundTask.value = { ...boundTask.value, has_layer_plan: false, has_nesting: false };
  }
}

async function handleScanLayerPlanGenerated(payload: {
  response: GenerateScanModelLayerPlanResponse;
  model: TaskScanModel;
}): Promise<void> {
  const plan = payload.response.plan;
  layerPlan.value = plan;
  artifactHeightMm.value = plan.artifact_height_mm;
  sheetThicknessMm.value = plan.sheet_thickness_mm;
  offsetMm.value = plan.default_offset_mm;
  if (
    payload.response.material_id !== null &&
    payload.response.material_id !== undefined
  ) {
    selectedMaterialId.value = payload.response.material_id;
  }
  layerPlanBaseSignature.value = null;
  syncLayerDraftValues(plan);
  selectedLayerIndex.value = plan.layers[0]?.layer_index ?? null;
  scanOverallIsolateLayerIndex.value = null;
  scanSlicingDetailsExpanded.value = false;
  showLayerPreview.value = true;
  nestingResult.value = null;
  lastLayeredExportResult.value = null;
  lastNestedDxfResult.value = null;
  lastJobSheetResult.value = null;
  lastOutsourceZipResult.value = null;
  layerError.value = null;
  if (boundTask.value) {
    boundTask.value = { ...boundTask.value, has_layer_plan: true };
  }
  if (captureMode.value !== "scan") {
    activeView.value = "top";
  }
  await nextTick();
  await persistProjectNow();
}

function fillSheetSizeFromEquipment(): void {
  const eq = selectedEquipment.value;
  if (!eq) return;
  sheetLengthMm.value = eq.bed_length_mm;
  sheetWidthMm.value = eq.bed_width_mm;
  scheduleAutoSave();
}

function applySheetPreset(lengthMm: number, widthMm: number): void {
  sheetLengthMm.value = lengthMm;
  sheetWidthMm.value = widthMm;
  scheduleAutoSave();
}

async function runNestingLayout(): Promise<void> {
  if (nestingBusy.value || isTaskRunning("capture:nesting")) return;
  if (isTaskLocked.value) {
    nestingError.value = "任务已定稿锁定，不能修改排版；如需修改请先新建版本。";
    return;
  }
  if (!layerPlan.value || layerPlan.value.layers.length === 0) {
    nestingError.value = "请先在步骤 5 生成分层方案，再执行整板排版。";
    return;
  }
  const sLen = Number(sheetLengthMm.value);
  const sWid = Number(sheetWidthMm.value);
  const margin = Number(sheetMarginMm.value);
  const gap = Number(sheetPartGapMm.value);
  if (!Number.isFinite(sLen) || sLen <= 0 || !Number.isFinite(sWid) || sWid <= 0) {
    nestingError.value = "板材长宽必须为大于 0 的毫米（mm）数值。";
    return;
  }
  if (!Number.isFinite(margin) || margin < 0 || !Number.isFinite(gap) || gap < 0) {
    nestingError.value = "留边与件间间距必须为非负毫米（mm）数值。";
    return;
  }

  nestingBusy.value = true;
  nestingError.value = null;
  try {
    await runAsyncTask(
      {
        key: "capture:nesting",
        label: "正在排版与碰撞校验…",
        errorTitle: "排版与碰撞校验失败",
        onError: (msg) => {
          nestingError.value = msg;
        },
      },
      async () => {
        const kerf = selectedEquipment.value?.kerf_mm ?? 0;
        const res = await nestLayers({
          layers: layerPlan.value!.layers,
          sheetLengthMm: sLen,
          sheetWidthMm: sWid,
          marginMm: margin,
          partGapMm: gap,
          kerfMm: kerf,
          allowRotation: allowNestingRotation.value,
          forcedRotationDeg: allowNestingRotation.value ? null : forcedNestingRotationDeg.value,
        });
        nestingResult.value = res;
        activeSheetIndex.value = res.sheets[0]?.sheet_index ?? 1;
        await persistProjectNow();
      }
    );
  } finally {
    nestingBusy.value = false;
  }
}

function onAllowRotationChange(): void {
  if (allowNestingRotation.value) {
    forcedNestingRotationDeg.value = null;
  }
  scheduleAutoSave();
}

function buildRulesPayload(): Record<string, unknown> {
  const offset = Number(offsetMm.value);
  const gaps: Array<{ label: string; gap_mm: number }> = [
    { label: "外扩间隙", gap_mm: Number.isFinite(offset) ? offset : 0 },
  ];
  for (const layer of layerPlan.value?.layers ?? []) {
    if (Math.abs(layer.offset_mm - gaps[0].gap_mm) > 1e-6) {
      gaps.push({ label: `${layer.layer_code} 外扩间隙`, gap_mm: layer.offset_mm });
    }
  }
  const partGap = Number(sheetPartGapMm.value);
  if (Number.isFinite(partGap)) {
    gaps.push({ label: "件间间距", gap_mm: partGap });
  }
  return {
    gaps,
    offset_mm: gaps[0].gap_mm,
    artifact_height_mm: Number(artifactHeightMm.value),
    total_liner_height_mm: layerPlan.value?.total_liner_height_mm ?? null,
    material_name: selectedMaterial.value?.name ?? "未绑定材料",
    material_status: selectedMaterial.value?.status ?? "unassigned",
    kerf_mm: selectedEquipment.value?.kerf_mm ?? 0,
    contours: (layerPlan.value?.layers ?? [])
      .filter((layer) => layer.polyline_mm.length >= 3)
      .map((layer) => ({
        label: layer.layer_code,
        polyline_mm: layer.polyline_mm,
        support_blocks: layer.support_blocks ?? [],
        no_pressure_zones_applied: layer.no_pressure_zones_applied ?? [],
        layer_index: layer.layer_index,
        layer_code: layer.layer_code,
      })),
    no_pressure_zones: isScanSlicePlan.value ? [] : noPressureZones.value,
    no_pressure_layers: (layerPlan.value?.layers ?? []).map((layer) => ({
      layer_index: layer.layer_index,
      layer_code: layer.layer_code,
      polyline_mm: layer.polyline_mm,
      no_pressure_zones_applied: layer.no_pressure_zones_applied ?? [],
    })),
    slicing_warnings: buildSlicingWarningsRulePayload(layerPlan.value),
  };
}

async function guardRulesExport(): Promise<boolean> {
  try {
    return (
      (await rulesGate.value?.confirm({
        taskIds: boundTask.value ? [boundTask.value.id] : [],
        payload: buildRulesPayload(),
        actor: boundTask.value?.assignee ?? "",
      })) ?? false
    );
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    exportError.value = message;
    nestingError.value = message;
    jobSheetError.value = message;
    outsourceZipError.value = message;
    return false;
  }
}

async function adoptMaterialScheme(scheme: MaterialScheme): Promise<void> {
  if (scheme.sheet_thickness_mm && scheme.sheet_thickness_mm > 0) {
    sheetThicknessMm.value = scheme.sheet_thickness_mm;
  }
  sheetLengthMm.value = scheme.sheet_length_mm;
  sheetWidthMm.value = scheme.sheet_width_mm;
  if (scheme.rotation_mode === "auto") {
    allowNestingRotation.value = true;
    forcedNestingRotationDeg.value = null;
  } else {
    allowNestingRotation.value = false;
    forcedNestingRotationDeg.value = scheme.rotation_deg ?? 0;
  }
  await runGenerateLayerPlan({ ignoreProfile: true, preserveOverrides: false });
  await runNestingLayout();
}

async function persistRemnantNest(result: NestingResult): Promise<void> {
  nestingResult.value = result;
  activeSheetIndex.value = result.sheets[0]?.sheet_index ?? 1;
  await persistProjectNow();
}

async function handleExportNestedDxf(): Promise<void> {
  if (
    !nestingResult.value ||
    nestingResult.value.sheets.length === 0 ||
    exportingNestedDxf.value ||
    isTaskRunning("capture:export-nested-dxf")
  ) {
    return;
  }
  if (isSelectedEquipmentCnc.value) {
    nestingError.value = "数控铣设备当前仅建档案，不生成刀路/排版切割文件。";
    return;
  }
  nestingError.value = null;
  if (!(await guardRulesExport())) return;
  const effectiveProject = projectName.value.trim() || "未命名取型项目";
  const effectiveTask = taskCode.value.trim() || defaultTaskCodeForProject(activeProjectId.value);
  taskCode.value = effectiveTask;

  exportingNestedDxf.value = true;
  try {
    let chosenPath: string | null = null;
    if (nestingResult.value.sheet_count > 1) {
      chosenPath = await pickDxfExportDirectory();
    } else {
      const defName = buildDefaultDxfFilename(effectiveTask, effectiveProject, "_排版");
      chosenPath = await pickDxfSavePath(defName);
    }
    if (!chosenPath) return;

    await runAsyncTask(
      {
        key: "capture:export-nested-dxf",
        label: "正在导出整板排版 DXF 图纸…",
        errorTitle: "排版 DXF 导出失败",
        successToast: (res) => `已导出整板排版 DXF（共 ${res.sheet_count} 张板材）。`,
        onError: (msg) => {
          nestingError.value = msg;
        },
      },
      async () => {
        const res = await exportNestedDxf({
          outputPath: chosenPath!,
          nestingResult: nestingResult.value!,
          projectName: effectiveProject,
          taskCode: effectiveTask,
          materialName: selectedMaterial.value?.name ?? "EPE-DEFAULT",
          materialStatus: selectedMaterial.value?.status ?? "draft",
          equipmentName: selectedEquipment.value?.name ?? "",
          chordToleranceMm: DXF_CHORD_TOLERANCE_MM,
          bedLengthMm: selectedEquipment.value?.bed_length_mm ?? null,
          bedWidthMm: selectedEquipment.value?.bed_width_mm ?? null,
        });
        lastNestedDxfResult.value = res;
        return res;
      }
    );
  } finally {
    exportingNestedDxf.value = false;
  }
}

function buildDefaultNamedFile(
  effectiveTask: string,
  effectiveProject: string,
  suffix: string,
  ext: string
): string {
  const safeTask = effectiveTask.replace(/[\\/:*?"<>|\r\n]+/g, "_").trim();
  const safeProj = effectiveProject.replace(/[\\/:*?"<>|\r\n]+/g, "_").trim();
  const unfinalizedSuffix = isSelectedMaterialUnfinalized.value ? "_材料未定版" : "";
  const stem = [safeTask, safeProj].filter(Boolean).join("_") || "packstudio_task";
  return `${stem}${suffix}${unfinalizedSuffix}.${ext}`;
}

async function handleGenerateJobSheetPdf(): Promise<void> {
  if (
    (!contourResult.value && !layerPlan.value) ||
    generatingJobSheet.value ||
    isTaskRunning("capture:job-sheet-pdf")
  ) {
    return;
  }
  jobSheetError.value = null;
  if (!(await guardRulesExport())) return;
  const effectiveProject = projectName.value.trim() || "未命名取型项目";
  const effectiveTask = taskCode.value.trim() || defaultTaskCodeForProject(activeProjectId.value);
  taskCode.value = effectiveTask;

  generatingJobSheet.value = true;
  try {
    const defaultName = buildDefaultNamedFile(effectiveTask, effectiveProject, "_作业单", "pdf");
    const chosenPath = await pickJobSheetPdfPath(defaultName);
    if (!chosenPath) return;

    await runAsyncTask(
      {
        key: "capture:job-sheet-pdf",
        label: "正在生成作业单 PDF（嵌入中文字体与二维码）…",
        errorTitle: "作业单 PDF 生成失败",
        successToast: () => `作业单 PDF 已导出：${chosenPath}`,
        onError: (msg) => {
          jobSheetError.value = msg;
        },
      },
      async () => {
        const res = await generateJobSheetPdf({
          outputPath: chosenPath,
          projectId: activeProjectId.value,
          taskCode: effectiveTask,
          projectName: effectiveProject,
          contourSummary: contourResult.value,
          material: selectedMaterial.value,
          equipment: selectedEquipment.value,
          layerPlan: layerPlan.value,
          nestingResult: nestingResult.value,
          noPressureZones: noPressureZonesForPlanArchive(layerPlan.value, noPressureZones.value),
          offsetMm: normalizedOffsetMm(),
          toleranceMm: normalizedToleranceMm(),
          chordToleranceMm: DXF_CHORD_TOLERANCE_MM,
          calibrationMode: calibrationMode.value,
          pxPerMm: pxPerMm.value,
        });
        lastJobSheetResult.value = res;
        return res;
      }
    );
  } finally {
    generatingJobSheet.value = false;
  }
}

async function handleExportOutsourceZip(): Promise<void> {
  if (
    (!contourResult.value && !layerPlan.value) ||
    exportingOutsourceZip.value ||
    isTaskRunning("capture:outsource-zip")
  ) {
    return;
  }
  if (isSelectedEquipmentCnc.value) {
    outsourceZipError.value =
      "数控铣设备仅建档案、不生成刀路，请切换至「外协-默认」或「振动刀-默认」后导出外协包。";
    return;
  }
  outsourceZipError.value = null;
  if (!(await guardRulesExport())) return;
  const effectiveProject = projectName.value.trim() || "未命名取型项目";
  const effectiveTask = taskCode.value.trim() || defaultTaskCodeForProject(activeProjectId.value);
  taskCode.value = effectiveTask;

  exportingOutsourceZip.value = true;
  try {
    const defaultName = buildDefaultNamedFile(effectiveTask, effectiveProject, "_外协包", "zip");
    const chosenPath = await pickOutsourceZipPath(defaultName);
    if (!chosenPath) return;

    await runAsyncTask(
      {
        key: "capture:outsource-zip",
        label: "正在打包外协包 ZIP（DXF + 作业单 PDF + 材料表）…",
        errorTitle: "外协包导出失败",
        successToast: (res) => `外协包已导出（含 ${res.dxf_files.length} 份 DXF 与作业单 PDF）。`,
        onError: (msg) => {
          outsourceZipError.value = msg;
        },
      },
      async () => {
        const res = await exportOutsourcePackage({
          outputPath: chosenPath,
          projectId: activeProjectId.value,
          taskCode: effectiveTask,
          projectName: effectiveProject,
          contourSummary: contourResult.value,
          material: selectedMaterial.value,
          equipment: selectedEquipment.value,
          layerPlan: layerPlan.value,
          nestingResult: nestingResult.value,
          noPressureZones: noPressureZonesForPlanArchive(layerPlan.value, noPressureZones.value),
          offsetMm: normalizedOffsetMm(),
          toleranceMm: normalizedToleranceMm(),
          chordToleranceMm: DXF_CHORD_TOLERANCE_MM,
          calibrationMode: calibrationMode.value,
          pxPerMm: pxPerMm.value,
        });
        lastOutsourceZipResult.value = res;
        return res;
      }
    );
  } finally {
    exportingOutsourceZip.value = false;
  }
}

function chooseDefaultMaterial(list: MaterialProfile[]): MaterialProfile | null {
  if (list.length === 0) return null;
  const builtin = list.find((m) => m.name === "EPE-DEFAULT");
  if (builtin) return builtin;
  const activeCushion = list.find((m) => m.material_type === "cushion" && m.status !== "retired");
  return activeCushion ?? list[0];
}

function alignThicknessWithMaterial(mat: MaterialProfile | null, preferredMm?: number): void {
  const specs = mat?.thickness_specs_mm ?? [];
  if (specs.length === 0) return;
  if (
    preferredMm !== undefined &&
    specs.some((s) => Math.abs(s - preferredMm) < 1e-6)
  ) {
    sheetThicknessMm.value = preferredMm;
    return;
  }
  if (specs.some((s) => Math.abs(s - 30) < 1e-6)) {
    sheetThicknessMm.value = 30;
  } else {
    sheetThicknessMm.value = specs[0];
  }
}

async function loadMaterialsCatalog(): Promise<void> {
  try {
    const list = await listMaterials();
    materials.value = list;
    if (
      selectedMaterialId.value === null ||
      !list.some((m) => m.id === selectedMaterialId.value)
    ) {
      const def = chooseDefaultMaterial(list);
      selectedMaterialId.value = def ? def.id : null;
      alignThicknessWithMaterial(def, sheetThicknessMm.value);
    }
  } catch (err) {
    layerError.value = err instanceof Error ? err.message : String(err);
  }
}

function handleMaterialChange(event: Event): void {
  const select = event.target as HTMLSelectElement;
  const nextId = Number(select.value);
  selectedMaterialId.value = Number.isFinite(nextId) ? nextId : null;
  alignThicknessWithMaterial(selectedMaterial.value, sheetThicknessMm.value);
  scheduleAutoSave();
}

function selectSheetThicknessSpec(thickMm: number): void {
  sheetThicknessMm.value = thickMm;
  if (layerPlan.value && canGenerateLayers.value) {
    void runGenerateLayerPlan({ preserveOverrides: false });
  } else {
    scheduleAutoSave();
  }
}

async function runGenerateLayerPlan(options?: {
  preserveOverrides?: boolean;
  overrides?: LayerOverrideInput[];
  ignoreProfile?: boolean;
}): Promise<void> {
  if (generatingLayers.value || isTaskRunning("capture:layers")) return;
  if (isTaskLocked.value) {
    layerError.value = "任务已定稿锁定，不能修改分层方案；如需修改请先新建版本。";
    return;
  }
  const res = contourResult.value;
  if (!res || res.base_contour.polyline_mm.length < 3) {
    layerError.value = "请先完成取型轮廓提取，再生成分层方案。";
    return;
  }
  const hMm = Number(artifactHeightMm.value);
  const tMm = Number(sheetThicknessMm.value);
  if (!Number.isFinite(hMm) || hMm <= 0) {
    layerError.value = "请输入大于 0 的器物高度（mm）。";
    return;
  }
  if (!Number.isFinite(tMm) || tMm <= 0) {
    layerError.value = "请选择或输入大于 0 的材料板厚（mm）。";
    return;
  }

  generatingLayers.value = true;
  layerError.value = null;
  try {
    await runAsyncTask(
      {
        key: "capture:layers",
        label: "正在生成分层内衬方案…",
        errorTitle: "分层方案生成失败",
        onError: (msg) => {
          layerError.value = msg;
        },
      },
      async () => {
        // Snapshot existing support blocks per layer index so regenerating keeps user's support blocks
        const existingSupportsByLayer = new Map<number, SupportBlockMm[]>();
        if (layerPlan.value) {
          for (const l of layerPlan.value.layers) {
            if (l.support_blocks && l.support_blocks.length > 0) {
              existingSupportsByLayer.set(l.layer_index, l.support_blocks);
            }
          }
        }

        let overrides: LayerOverrideInput[] | null = null;
        let profileScales = null;
        let profileMode: "dual_view" | "front_only" | "side_only" | null = null;
        let profileFallbackReason: string | null = null;

        if (options?.overrides) {
          overrides = options.overrides.map((ov) => ({
            ...ov,
            support_blocks: ov.support_blocks ?? existingSupportsByLayer.get(ov.layer_index) ?? [],
          }));
        } else if (options?.preserveOverrides && layerPlan.value) {
          overrides = layerPlan.value.layers.map((l) => ({
            layer_index: l.layer_index,
            scale_ratio: l.scale_ratio,
            scale_x_ratio: l.scale_x_ratio ?? l.scale_ratio,
            scale_y_ratio: l.scale_y_ratio ?? l.scale_ratio,
            scale_source: l.scale_source ?? "default",
            offset_mm: l.offset_mm,
            support_blocks: l.support_blocks ?? [],
          }));
        } else if (!options?.ignoreProfile && useProfileForLayers.value && hasAnyProfileViewContour.value) {
          // Run fresh height profile extraction before generating layers; fail explicitly to manual fallback!
          const prof = await runExtractHeightProfile({ silentIfEmpty: false });
          if (prof && prof.success && prof.layer_scales.length > 0) {
            profileScales = prof.layer_scales;
            profileMode = prof.mode;
            profileError.value = null;
          } else {
            profileFallbackReason =
              prof?.failure_reason ??
              profileError.value ??
              "剖面提取失败，已回退至手动缩放（100%）。";
            profileError.value = profileFallbackReason;
          }
        }

        const plan = await generateLayerPlan({
          basePolylineMm: res.base_contour.polyline_mm,
          artifactHeightMm: hMm,
          sheetThicknessMm: tMm,
          defaultOffsetMm: normalizedOffsetMm(),
          toleranceMm: normalizedToleranceMm(),
          layerOverrides: overrides,
          profileLayerScales: profileScales,
          profileMode,
          profileFallbackReason,
          noPressureZones: noPressureZones.value,
        });

        // Re-attach preserved support blocks when generated from profile/defaults
        if (!overrides && existingSupportsByLayer.size > 0) {
          for (const l of plan.layers) {
            const kept = existingSupportsByLayer.get(l.layer_index);
            if (kept && kept.length > 0 && (!l.support_blocks || l.support_blocks.length === 0)) {
              l.support_blocks = kept;
            }
          }
        }

        layerPlan.value = plan;
        layerPlanBaseSignature.value = buildBaseContourSignature(res);
        syncLayerDraftValues(plan);
        if (
          selectedLayerIndex.value === null ||
          !plan.layers.some((l) => l.layer_index === selectedLayerIndex.value)
        ) {
          selectedLayerIndex.value = plan.layers[0]?.layer_index ?? null;
        }
        showLayerPreview.value = true;
        await persistProjectNow();
      }
    );
  } finally {
    generatingLayers.value = false;
  }
}

function collectCurrentLayerOverrides(markedManualLayerIndex?: number): LayerOverrideInput[] {
  const plan = layerPlan.value;
  if (!plan) return [];
  return plan.layers.map((l) => {
    const draft = layerDraftValues.value[l.layer_index];
    const origSx = l.scale_x_ratio ?? l.scale_ratio;
    const origSy = l.scale_y_ratio ?? l.scale_ratio;
    const scaleXPct = draft ? Number(draft.scaleXPct) : origSx * 100;
    const scaleYPct = draft ? Number(draft.scaleYPct) : origSy * 100;
    const offVal = draft ? Number(draft.offsetMm) : l.offset_mm;
    const safeScaleX =
      Number.isFinite(scaleXPct) && scaleXPct >= 10 && scaleXPct <= 500
        ? scaleXPct / 100
        : origSx;
    const safeScaleY =
      Number.isFinite(scaleYPct) && scaleYPct >= 10 && scaleYPct <= 500
        ? scaleYPct / 100
        : origSy;
    const safeOffset =
      Number.isFinite(offVal) && offVal >= 0 && offVal <= 200 ? offVal : l.offset_mm;
    const source: LayerScaleSource =
      markedManualLayerIndex === l.layer_index
        ? "manual"
        : (draft?.scaleSource ?? l.scale_source ?? "default");
    return {
      layer_index: l.layer_index,
      scale_ratio: Math.round(((safeScaleX + safeScaleY) / 2) * 10000) / 10000,
      scale_x_ratio: Math.round(safeScaleX * 10000) / 10000,
      scale_y_ratio: Math.round(safeScaleY * 10000) / 10000,
      scale_source: source,
      offset_mm: Math.round(safeOffset * 1000) / 1000,
      support_blocks: l.support_blocks ?? [],
    };
  });
}

function round3(n: number): number {
  return Math.round(n * 1000) / 1000;
}

function round4(n: number): number {
  return Math.round(n * 10000) / 10000;
}

function offsetClosedPolygonMm(pts: [number, number][], offsetMm: number): [number, number][] {
  const n = pts.length;
  if (n < 3 || Math.abs(offsetMm) < 1e-6) {
    return pts.map(([x, y]): [number, number] => [round3(x), round3(y)]);
  }
  let signedArea2 = 0;
  for (let i = 0; i < n; i++) {
    const [x1, y1] = pts[i];
    const [x2, y2] = pts[(i + 1) % n];
    signedArea2 += x1 * y2 - x2 * y1;
  }
  const ccw = signedArea2 >= 0;
  const edgeNormals: [number, number][] = [];
  for (let i = 0; i < n; i++) {
    const [x1, y1] = pts[i];
    const [x2, y2] = pts[(i + 1) % n];
    const dx = x2 - x1;
    const dy = y2 - y1;
    const len = Math.hypot(dx, dy);
    if (len < 1e-9) {
      edgeNormals.push([0, 0]);
    } else if (ccw) {
      edgeNormals.push([dy / len, -dx / len]);
    } else {
      edgeNormals.push([-dy / len, dx / len]);
    }
  }
  const out: [number, number][] = [];
  for (let i = 0; i < n; i++) {
    const nPrev = edgeNormals[(i - 1 + n) % n];
    const nCurr = edgeNormals[i];
    const bx = nPrev[0] + nCurr[0];
    const by = nPrev[1] + nCurr[1];
    const blen = Math.hypot(bx, by);
    let ux = nCurr[0];
    let uy = nCurr[1];
    let miter = 1;
    if (blen > 1e-6) {
      ux = bx / blen;
      uy = by / blen;
      const cosHalf = ux * nCurr[0] + uy * nCurr[1];
      miter = Math.min(2.0, 1 / Math.max(0.5, cosHalf));
    }
    out.push([round3(pts[i][0] + ux * offsetMm * miter), round3(pts[i][1] + uy * offsetMm * miter)]);
  }
  return out;
}

function transformScanSliceLayer(
  layer: LayerSliceMm,
  scaleX: number,
  scaleY: number,
  nextOffsetMm: number
): LayerSliceMm {
  const basePts =
    layer.section_polyline_mm && layer.section_polyline_mm.length >= 3
      ? layer.section_polyline_mm
      : layer.polyline_mm;
  if (basePts.length < 3) return layer;

  let minBx = Infinity;
  let maxBx = -Infinity;
  let minBy = Infinity;
  let maxBy = -Infinity;
  for (const [x, y] of basePts) {
    if (x < minBx) minBx = x;
    if (x > maxBx) maxBx = x;
    if (y < minBy) minBy = y;
    if (y > maxBy) maxBy = y;
  }
  const cx = (minBx + maxBx) / 2;
  const cy = (minBy + maxBy) / 2;
  const scaled: [number, number][] = basePts.map(([x, y]) => [
    cx + (x - cx) * scaleX,
    cy + (y - cy) * scaleY,
  ]);
  const outPts = offsetClosedPolygonMm(scaled, nextOffsetMm);

  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  let area2 = 0;
  let perim = 0;
  for (let i = 0; i < outPts.length; i++) {
    const [x1, y1] = outPts[i];
    const [x2, y2] = outPts[(i + 1) % outPts.length];
    if (x1 < minX) minX = x1;
    if (x1 > maxX) maxX = x1;
    if (y1 < minY) minY = y1;
    if (y1 > maxY) maxY = y1;
    area2 += x1 * y2 - x2 * y1;
    perim += Math.hypot(x2 - x1, y2 - y1);
  }
  return {
    ...layer,
    scale_ratio: round4((scaleX + scaleY) / 2),
    scale_x_ratio: round4(scaleX),
    scale_y_ratio: round4(scaleY),
    scale_source: "scan_slice",
    offset_mm: round3(nextOffsetMm),
    polyline_mm: outPts,
    bezier_segments_mm: [],
    raw_vertex_count: outPts.length,
    area_mm2: round3(Math.abs(area2) * 0.5),
    perimeter_mm: round3(perim),
    bbox_mm: {
      min_x_mm: round3(minX),
      min_y_mm: round3(minY),
      max_x_mm: round3(maxX),
      max_y_mm: round3(maxY),
      width_mm: round3(maxX - minX),
      height_mm: round3(maxY - minY),
    },
  };
}

function applyScanSliceLayerDraft(layerIndex: number, saveNow = false): void {
  const plan = layerPlan.value;
  if (!plan) return;
  const draft = layerDraftValues.value[layerIndex];
  if (!draft) return;
  const target = plan.layers.find((l) => l.layer_index === layerIndex);
  if (!target) return;

  const origSx = target.scale_x_ratio ?? target.scale_ratio;
  const origSy = target.scale_y_ratio ?? target.scale_ratio;
  const safeSx =
    Number.isFinite(draft.scaleXPct) && draft.scaleXPct >= 10 && draft.scaleXPct <= 300
      ? draft.scaleXPct / 100
      : origSx;
  const safeSy =
    Number.isFinite(draft.scaleYPct) && draft.scaleYPct >= 10 && draft.scaleYPct <= 300
      ? draft.scaleYPct / 100
      : origSy;
  const safeOff =
    Number.isFinite(draft.offsetMm) && draft.offsetMm >= 0 && draft.offsetMm <= 200
      ? draft.offsetMm
      : target.offset_mm;

  const nextLayers = plan.layers.map((l) =>
    l.layer_index === layerIndex ? transformScanSliceLayer(l, safeSx, safeSy, safeOff) : l
  );
  layerPlan.value = { ...plan, layers: nextLayers };
  if (saveNow) {
    void persistProjectNow();
  } else {
    scheduleAutoSave();
  }
}

function handleLayerDraftInput(payload: {
  layerIndex: number;
  field: "scaleXPct" | "scaleYPct" | "offsetMm";
  value: number;
  isScaleChange: boolean;
}): void {
  const draft = layerDraftValues.value[payload.layerIndex];
  if (draft) {
    draft[payload.field] = payload.value;
  }
  onLayerParamInput(payload.layerIndex, payload.isScaleChange);
}

function handleLayerDraftCommit(payload: {
  layerIndex: number;
  isScaleChange: boolean;
}): void {
  onLayerParamCommit(payload.layerIndex, payload.isScaleChange);
}

function handleSupportFieldUpdate(payload: {
  supportId: string;
  field:
    | "label"
    | "assembly_order"
    | "center_x_mm"
    | "center_y_mm"
    | "radius_mm"
    | "width_mm"
    | "height_mm"
    | "notes";
  value: string | number;
}): void {
  updateSupportBlockField(payload.supportId, (t) => {
    if (payload.field === "label") t.label = String(payload.value);
    else if (payload.field === "assembly_order") t.assembly_order = Number(payload.value) || 1;
    else if (payload.field === "center_x_mm") t.center_x_mm = Number(payload.value) || 0;
    else if (payload.field === "center_y_mm") t.center_y_mm = Number(payload.value) || 0;
    else if (payload.field === "radius_mm") t.radius_mm = Number(payload.value) || 5;
    else if (payload.field === "width_mm") t.width_mm = Number(payload.value) || 10;
    else if (payload.field === "height_mm") t.height_mm = Number(payload.value) || 10;
    else if (payload.field === "notes") t.notes = String(payload.value);
  });
}

function onLayerParamInput(layerIndex: number, isScaleChange = false): void {
  selectedLayerIndex.value = layerIndex;
  if (isScanSlicePlan.value) {
    if (layerEditTimer !== null) clearTimeout(layerEditTimer);
    layerEditTimer = setTimeout(() => {
      layerEditTimer = null;
      applyScanSliceLayerDraft(layerIndex, false);
    }, 150);
    return;
  }
  if (isScaleChange && layerDraftValues.value[layerIndex]) {
    layerDraftValues.value[layerIndex].scaleSource = "manual";
  }
  if (layerEditTimer !== null) {
    clearTimeout(layerEditTimer);
  }
  layerEditTimer = setTimeout(() => {
    layerEditTimer = null;
    void runGenerateLayerPlan({
      overrides: collectCurrentLayerOverrides(isScaleChange ? layerIndex : undefined),
    });
  }, 350);
}

function onLayerParamCommit(layerIndex: number, isScaleChange = false): void {
  selectedLayerIndex.value = layerIndex;
  if (isScanSlicePlan.value) {
    if (layerEditTimer !== null) {
      clearTimeout(layerEditTimer);
      layerEditTimer = null;
    }
    applyScanSliceLayerDraft(layerIndex, true);
    return;
  }
  if (isScaleChange && layerDraftValues.value[layerIndex]) {
    layerDraftValues.value[layerIndex].scaleSource = "manual";
  }
  if (layerEditTimer !== null) {
    clearTimeout(layerEditTimer);
    layerEditTimer = null;
  }
  void runGenerateLayerPlan({
    overrides: collectCurrentLayerOverrides(isScaleChange ? layerIndex : undefined),
  });
}

function resetLayersToDefaultOffset(): void {
  void runGenerateLayerPlan({ preserveOverrides: false, ignoreProfile: true });
}

async function handleExportDxf(): Promise<void> {
  if (!contourResult.value || exportingDxf.value || isTaskRunning("capture:export-dxf")) return;
  cancelPendingCompute();
  exportError.value = null;
  if (!(await guardRulesExport())) return;

  const effectiveProject = projectName.value.trim() || "未命名取型项目";
  const effectiveTask = taskCode.value.trim() || defaultTaskCodeForProject(activeProjectId.value);
  taskCode.value = effectiveTask;

  exportingDxf.value = true;
  try {
    const defaultFilename = buildDefaultDxfFilename(effectiveTask, effectiveProject);
    const chosenPath = await pickDxfSavePath(defaultFilename);
    if (!chosenPath) {
      return;
    }

    const needsFullRes = Boolean(
      hasPhoto.value &&
        isCalibrated.value &&
        !manualControlPointsMm.value &&
        contourResult.value?.is_preview
    );

    await runAsyncTask(
      {
        key: "capture:export-dxf",
        label: needsFullRes ? "正在精算原图轮廓并导出 DXF…" : "正在导出 DXF 图纸…",
        initialProgress: needsFullRes ? 20 : null,
        errorTitle: "DXF 导出失败",
        successToast: () => `DXF 图纸已导出：${chosenPath}`,
        onError: (msg) => {
          exportError.value = msg;
        },
      },
      async (ctx) => {
        if (needsFullRes) {
          await runContourExtraction({ preview: false, saveImmediately: true });
          ctx.setProgress(65, "正在写入 DXF 图纸…");
        }

        const res = contourResult.value;
        const target = res?.offset_contour ?? res?.base_contour ?? null;
        if (!res || !target || target.polyline_mm.length < 3) {
          throw new Error("当前暂无可导出的有效轮廓，请先完成标定与轮廓提取。");
        }

        const exported = await exportCaptureDxf({
          outputPath: chosenPath,
          polylineMm: target.polyline_mm,
          projectName: effectiveProject,
          taskCode: effectiveTask,
          offsetMm: res.offset_mm,
          toleranceMm: res.tolerance_mm,
          chordToleranceMm: DXF_CHORD_TOLERANCE_MM,
          materialName: selectedMaterial.value?.name ?? null,
          materialStatus: selectedMaterial.value?.status ?? null,
        });
        if (needsFullRes) ctx.setProgress(100);

        lastExportResult.value = exported;
        lastExportSignature.value = buildCurrentExportSignature();
        copiedExportPath.value = false;
        await nextTick();
        exportPanelRef.value?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        return exported;
      }
    );
  } finally {
    exportingDxf.value = false;
  }
}

async function handleExportLayeredDxf(): Promise<void> {
  if (
    !layerPlan.value ||
    layerPlan.value.layers.length === 0 ||
    exportingDxf.value ||
    isTaskRunning("capture:export-layered-dxf")
  ) {
    return;
  }
  if (layerEditTimer !== null) {
    clearTimeout(layerEditTimer);
    layerEditTimer = null;
    if (isScanSlicePlan.value && selectedLayerIndex.value !== null) {
      applyScanSliceLayerDraft(selectedLayerIndex.value, false);
    } else if (!isScanSlicePlan.value) {
      await runGenerateLayerPlan({ overrides: collectCurrentLayerOverrides() });
    }
  }

  const plan = layerPlan.value;
  if (!plan || plan.layers.length === 0) return;

  exportError.value = null;
  if (!(await guardRulesExport())) return;
  const effectiveProject = projectName.value.trim() || "未命名取型项目";
  const effectiveTask = taskCode.value.trim() || defaultTaskCodeForProject(activeProjectId.value);
  taskCode.value = effectiveTask;

  const matName = selectedMaterial.value?.name ?? "EPE-DEFAULT";
  const matStatus = selectedMaterial.value?.status ?? "draft";
  const safePrefix = `${effectiveTask}_${effectiveProject}`.replace(/[\\/:*?"<>|\r\n]+/g, "_");

  exportingDxf.value = true;
  try {
    let chosenPath: string | null = null;
    if (layerExportMode.value === "per_file") {
      chosenPath = await pickDxfExportDirectory();
    } else {
      const defaultFilename = buildDefaultDxfFilename(effectiveTask, effectiveProject, "_分层");
      chosenPath = await pickDxfSavePath(defaultFilename);
    }

    if (!chosenPath) return;

    await runAsyncTask(
      {
        key: "capture:export-layered-dxf",
        label: `正在导出分层 DXF 图纸（共 ${plan.layer_count} 层）…`,
        errorTitle: "分层 DXF 导出失败",
        successToast: (res) => `已导出分层 DXF（${res.output_files.length} 个文件）。`,
        onError: (msg) => {
          exportError.value = msg;
        },
      },
      async () => {
        const exported = await exportLayeredDxf({
          outputPath: chosenPath!,
          exportMode: layerExportMode.value,
          layers: plan.layers,
          projectName: effectiveProject,
          taskCode: effectiveTask,
          artifactHeightMm: plan.artifact_height_mm,
          sheetThicknessMm: plan.sheet_thickness_mm,
          toleranceMm: plan.tolerance_mm,
          chordToleranceMm: DXF_CHORD_TOLERANCE_MM,
          materialName: matName,
          materialStatus: matStatus,
          filenamePrefix: safePrefix,
        });

        lastLayeredExportResult.value = exported;
        copiedExportPath.value = false;
        await nextTick();
        exportPanelRef.value?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        return exported;
      }
    );
  } finally {
    exportingDxf.value = false;
  }
}

async function copyTextToClipboard(text: string | undefined): Promise<void> {
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    copiedExportPath.value = true;
    if (copiedPathTimer !== null) clearTimeout(copiedPathTimer);
    copiedPathTimer = setTimeout(() => {
      copiedExportPath.value = false;
      copiedPathTimer = null;
    }, 1800);
  } catch {
    // Clipboard API may be unavailable in restricted contexts; path remains selectable.
  }
}

async function copyExportedPath(): Promise<void> {
  await copyTextToClipboard(lastExportResult.value?.file_path);
}

async function copyLayeredExportPath(): Promise<void> {
  const res = lastLayeredExportResult.value;
  if (!res) return;
  const text = res.output_files.length > 1 ? res.output_files.join("\n") : res.primary_path;
  await copyTextToClipboard(text);
}

function scheduleAutoSave(): void {
  if (hydrating || activeProjectId.value === null || isTaskLocked.value) return;
  if (saveTimer !== null) {
    clearTimeout(saveTimer);
  }
  saveTimer = setTimeout(() => {
    void persistProjectNow();
  }, 200);
}

function upsertProjectInList(project: CaptureProject): void {
  const idx = projects.value.findIndex((p) => p.id === project.id);
  if (idx >= 0) {
    projects.value[idx] = project;
  } else {
    projects.value.unshift(project);
  }
}

function normalizedMarkerDxMm(): number {
  const val = Number(markerCenterDxMm.value);
  return Number.isFinite(val) && val > 0 ? val : 240;
}

function normalizedMarkerDyMm(): number {
  const val = Number(markerCenterDyMm.value);
  return Number.isFinite(val) && val > 0 ? val : 150;
}

function buildCalibrationParamsForSave(): string | null {
  const base = calibrationParams.value ? { ...calibrationParams.value } : {};
  const preset = selectedCalibrationPreset.value;
  const merged: StoredCalibrationParams = {
    ...base,
    calibration_mode: calibrationMode.value,
    marker_size_mm: markerPadSizeMm.value,
    preset_id: selectedPresetId.value,
    preset_name: preset?.name ?? base.preset_name ?? null,
    mat_spec: preset?.mat_spec ?? base.mat_spec ?? null,
    height_comp_enabled: heightCompEnabled.value,
    shooting_distance_mm: normalizedShootingDistanceMm(),
  };
  return JSON.stringify(merged);
}

function restoreFieldCalibrationUi(contour: ContourExtractionResult | null): void {
  const params = calibrationParams.value;
  const report = contour?.height_compensation ?? null;
  if (params?.marker_size_mm === 80 || params?.marker_size_mm === 40) {
    markerPadSizeMm.value = params.marker_size_mm;
  }
  if (typeof params?.preset_id === "number") {
    selectedPresetId.value = params.preset_id;
  } else {
    selectedPresetId.value = null;
  }
  if (typeof params?.height_comp_enabled === "boolean") {
    heightCompEnabled.value = params.height_comp_enabled;
  } else {
    heightCompEnabled.value = Boolean(report?.enabled);
  }
  const savedDistance = params?.shooting_distance_mm ?? report?.shooting_distance_mm;
  if (typeof savedDistance === "number" && Number.isFinite(savedDistance) && savedDistance > 0) {
    shootingDistanceMm.value = savedDistance;
  } else {
    shootingDistanceMm.value = 1500;
  }
}

function parseCalibrationParams(raw: string | null): StoredCalibrationParams | null {
  if (!raw) return null;
  try {
    return JSON.parse(raw) as StoredCalibrationParams;
  } catch {
    return null;
  }
}

async function loadActivePhotoUrl(projectId: number, useRectified: boolean): Promise<void> {
  revokeCurrentPhotoUrl();
  photoLoading.value = true;
  try {
    photoUrl.value = await readCapturePhotoObjectUrl(
      projectId,
      photoFilename.value,
      useRectified
    );
    await nextTick();
    fitToViewport();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    photoLoading.value = false;
  }
}

async function handleGenerateBoardPdf(paperSize: "A4" | "A3"): Promise<void> {
  if (generatingBoardPdf.value || isTaskRunning("capture:board-pdf")) return;
  boardPdfError.value = null;
  generatingBoardPdf.value = true;
  try {
    const defaultName = `PackStudio_ArUco_Board_${paperSize}.pdf`;
    const chosenPath = await pickCalibrationBoardPdfPath(defaultName);
    if (!chosenPath) return;
    await runAsyncTask(
      {
        key: "capture:board-pdf",
        label: `正在生成 ${paperSize} 自动标定板 PDF…`,
        errorTitle: "标定板 PDF 生成失败",
        successToast: () => `${paperSize} 标定板 PDF 已保存：${chosenPath}`,
        onError: (msg) => {
          boardPdfError.value = msg;
        },
      },
      async () => {
        const res = await generateCalibrationBoardPdf(chosenPath, paperSize);
        lastBoardPdfResult.value = res;
        return res;
      }
    );
  } finally {
    generatingBoardPdf.value = false;
  }
}

async function runAutoCalibrationAndExtract(): Promise<void> {
  if (autoCalibratingBusy.value || isTaskRunning("capture:auto-calibrate")) return;
  if (isTaskLocked.value) {
    errorMessage.value = "任务已定稿锁定，不能重新标定；如需修改请先新建版本。";
    return;
  }
  if (activeProjectId.value === null || origPhotoWidthPx.value <= 0) return;
  const dxMm = normalizedMarkerDxMm();
  const dyMm = normalizedMarkerDyMm();

  cancelPendingCompute();
  autoCalibratingBusy.value = true;
  errorMessage.value = null;
  calibratingMode.value = false;

  try {
    await runAsyncTask(
      {
        key: "capture:auto-calibrate",
        label:
          calibrationMode.value === "marker_pads"
            ? "正在识别四块独立标记板并透视校正…"
            : "正在识别整板定位标记并自动透视校正…",
        initialProgress: 25,
        errorTitle: "自动标定与透视校正失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async (ctx) => {
        const preset = selectedCalibrationPreset.value;
        const { project, calibration } = await autoCalibrateCapturePhoto({
          projectId: activeProjectId.value!,
          boardPreset: calibrationMode.value === "marker_pads" ? "custom" : boardPreset.value,
          markerCenterDxMm: dxMm,
          markerCenterDyMm: dyMm,
          calibrationMode: calibrationMode.value === "marker_pads" ? "marker_pads" : "auto",
          markerSizeMm: calibrationMode.value === "marker_pads" ? markerPadSizeMm.value : null,
          presetName:
            calibrationMode.value === "marker_pads"
              ? preset?.name ?? calibrationParams.value?.preset_name ?? null
              : null,
          matSpec:
            calibrationMode.value === "marker_pads"
              ? preset?.mat_spec ?? calibrationParams.value?.mat_spec ?? null
              : null,
        });
        ctx.setProgress(65, "正在加载校正图像并提取轮廓…");
        upsertProjectInList(project);
        calibrationMode.value =
          project.calibration_mode === "marker_pads" ? "marker_pads" : "auto";
        boardPreset.value = project.board_preset;
        markerCenterDxMm.value = project.marker_center_dx_mm;
        markerCenterDyMm.value = project.marker_center_dy_mm;
        rectifiedPhotoPath.value = project.rectified_photo_path;
        rectifiedWidthPx.value = project.rectified_width_px ?? 0;
        rectifiedHeightPx.value = project.rectified_height_px ?? 0;
        calibrationParams.value = parseCalibrationParams(project.calibration_params_json);
        manualControlPointsMm.value = null;
        clearNodeHistory();
        resetComputeKeys();
        contourResult.value = null;

        if (calibration.success && project.rectified_photo_path && project.px_per_mm) {
          pxPerMm.value = project.px_per_mm;
          thresholdValue.value = project.threshold_value;
          await loadActivePhotoUrl(project.id, true);
          await runContourExtraction({ preview: false, saveImmediately: true });
        } else {
          pxPerMm.value = null;
          await loadActivePhotoUrl(project.id, false);
        }
        ctx.setProgress(100);
        emit("db-updated");
      }
    );
  } finally {
    autoCalibratingBusy.value = false;
  }
}

async function switchCalibrationMode(nextMode: CalibrationMode): Promise<void> {
  if (calibrationMode.value === nextMode && nextMode === "manual") {
    if (hasPhoto.value && !isCalibrated.value) {
      calibratingMode.value = true;
    }
    return;
  }

  cancelPendingCompute();
  calibrationMode.value = nextMode;
  manualControlPointsMm.value = null;
  clearNodeHistory();
  resetComputeKeys();
  contourResult.value = null;
  errorMessage.value = null;

  if (nextMode === "manual") {
    if (activeProjectId.value !== null && origPhotoWidthPx.value > 0) {
      await loadActivePhotoUrl(activeProjectId.value, false);
      if (p1Px.value && p2Px.value && calibrationLengthMm.value > 0) {
        await runCalibrationAndExtract();
      } else {
        pxPerMm.value = null;
        calibratingMode.value = true;
        await persistProjectNow();
      }
    } else {
      pxPerMm.value = null;
      await persistProjectNow();
    }
    return;
  }

  // Switch to whole-board or standalone marker-pad ArUco calibration.
  calibratingMode.value = false;
  if (activeProjectId.value !== null && origPhotoWidthPx.value > 0) {
    await runAutoCalibrationAndExtract();
  } else {
    pxPerMm.value = null;
    await persistProjectNow();
  }
}

function selectBoardPreset(preset: BoardPreset): void {
  boardPreset.value = preset;
  if (preset === "A4" || preset === "A3") {
    markerCenterDxMm.value = BOARD_PRESET_SPECS[preset].dxMm;
    markerCenterDyMm.value = BOARD_PRESET_SPECS[preset].dyMm;
  }
  if (calibrationMode.value === "auto" && origPhotoWidthPx.value > 0) {
    void runAutoCalibrationAndExtract();
  } else {
    scheduleAutoSave();
  }
}

function onMarkerSpacingInput(): void {
  if (hydrating) return;
  const dx = Number(markerCenterDxMm.value);
  const dy = Number(markerCenterDyMm.value);
  if (calibrationMode.value === "marker_pads") {
    const size = markerPadSizeMm.value;
    const match = calibrationPresets.value.find(
      (preset) =>
        Math.abs(preset.marker_center_dx_mm - dx) < 0.05 &&
        Math.abs(preset.marker_center_dy_mm - dy) < 0.05 &&
        Math.abs(preset.marker_size_mm - size) < 0.05
    );
    selectedPresetId.value = match ? match.id : null;
    boardPreset.value = "custom";
  } else if (Math.abs(dx - 240) < 1e-6 && Math.abs(dy - 150) < 1e-6) {
    boardPreset.value = "A4";
  } else if (Math.abs(dx - 340) < 1e-6 && Math.abs(dy - 220) < 1e-6) {
    boardPreset.value = "A3";
  } else {
    boardPreset.value = "custom";
  }
  scheduleAutoSave();
}

function onMarkerSpacingCommit(): void {
  if (hydrating) return;
  onMarkerSpacingInput();
  const dx = Number(markerCenterDxMm.value);
  const dy = Number(markerCenterDyMm.value);
  if (
    isArucoMode.value &&
    origPhotoWidthPx.value > 0 &&
    Number.isFinite(dx) &&
    dx > 0 &&
    Number.isFinite(dy) &&
    dy > 0
  ) {
    void runAutoCalibrationAndExtract();
  }
}

async function runCalibrationAndExtract(): Promise<void> {
  if (calibratingBusy.value || isTaskRunning("capture:manual-calibrate")) return;
  if (isTaskLocked.value) {
    errorMessage.value = "任务已定稿锁定，不能修改标定；如需修改请先新建版本。";
    return;
  }
  if (!p1Px.value || !p2Px.value) {
    errorMessage.value = "请先在照片上点选标定尺的两个端点。";
    return;
  }
  const lenMm = Number(calibrationLengthMm.value);
  if (!Number.isFinite(lenMm) || lenMm <= 0) {
    errorMessage.value = "请输入大于 0 的标定尺实际长度（毫米）。";
    return;
  }

  calibrationMode.value = "manual";
  calibratingBusy.value = true;
  errorMessage.value = null;
  try {
    await runAsyncTask(
      {
        key: "capture:manual-calibrate",
        label: "正在计算标定比例并提取轮廓…",
        initialProgress: 30,
        errorTitle: "手动标定与轮廓提取失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async (ctx) => {
        const res = await calibrateCaptureScale(p1Px.value!, p2Px.value!, lenMm);
        const scaleChanged =
          pxPerMm.value === null || Math.abs(pxPerMm.value - res.px_per_mm) > 1e-6;
        pxPerMm.value = res.px_per_mm;
        calibrationPixelDist.value = res.pixel_distance_px;
        calibratingMode.value = false;
        if (scaleChanged) {
          manualControlPointsMm.value = null;
          clearNodeHistory();
          resetComputeKeys();
        }
        ctx.setProgress(65, "正在提取轮廓并拟合样条…");
        await runContourExtraction({ preview: false, saveImmediately: true });
        ctx.setProgress(100);
      }
    );
  } finally {
    calibratingBusy.value = false;
  }
}

function clearCalibrationPoints(): void {
  cancelPendingCompute();
  p1Px.value = null;
  p2Px.value = null;
  pxPerMm.value = null;
  calibrationPixelDist.value = null;
  contourResult.value = null;
  manualControlPointsMm.value = null;
  clearNodeHistory();
  resetComputeKeys();
  errorMessage.value = null;
  calibratingMode.value = true;
  scheduleAutoSave();
}

async function runContourExtraction(options: {
  preview: boolean;
  saveImmediately?: boolean;
}): Promise<void> {
  if (activeProjectId.value === null || !hasPhoto.value || !isCalibrated.value) return;
  const scale = pxPerMm.value;
  if (scale === null) return;

  const key = buildAutoParamKey();
  // Skip recomputation if parameters have not changed for this resolution tier.
  if (options.preview) {
    if (key === lastPreviewKey || key === lastFullResKey) {
      return;
    }
  } else if (key === lastFullResKey) {
    if (options.saveImmediately) {
      await persistProjectNow();
    }
    return;
  }

  const mySeq = ++computeSeq;
  extracting.value = true;
  errorMessage.value = null;

  try {
    await runAsyncTask(
      {
        key: "capture:contour",
        label: options.preview ? "正在预览轮廓提取…" : "正在提取原图轮廓与样条拟合…",
        allowConcurrent: true,
        errorTitle: "轮廓提取失败",
        onError: (msg) => {
          if (mySeq === computeSeq) {
            errorMessage.value = msg;
          }
        },
      },
      async () => {
        const comp = heightCompensationArgs();
        const res = await extractCaptureContour({
          projectId: activeProjectId.value!,
          pxPerMm: scale,
          threshold: normalizedThreshold(),
          foregroundMode: foregroundMode.value,
          offsetMm: normalizedOffsetMm(),
          toleranceMm: normalizedToleranceMm(),
          previewMaxDim: options.preview ? PREVIEW_MAX_DIM_PX : null,
          useRectified: isUsingRectifiedPhoto.value,
          ...comp,
        });

        if (mySeq !== computeSeq) return;
        contourResult.value = res;
        lastPreviewKey = key;
        if (!options.preview || !res.is_preview) {
          lastFullResKey = key;
        }

        if (options.saveImmediately) {
          await persistProjectNow();
        } else {
          scheduleAutoSave();
        }
      }
    );
  } finally {
    if (mySeq === computeSeq) {
      extracting.value = false;
    }
  }
}

async function runManualContourRefit(saveImmediately = false): Promise<void> {
  if (
    activeProjectId.value === null ||
    !hasPhoto.value ||
    !isCalibrated.value ||
    !manualControlPointsMm.value ||
    manualControlPointsMm.value.length < 3
  ) {
    return;
  }
  const scale = pxPerMm.value;
  if (scale === null) return;

  const nodes = manualControlPointsMm.value;
  const key = buildManualParamKey(nodes);
  if (key === lastManualKey) {
    if (saveImmediately) {
      await persistProjectNow();
    }
    return;
  }

  const mySeq = ++computeSeq;
  extracting.value = true;
  errorMessage.value = null;

  try {
    await runAsyncTask(
      {
        key: "capture:manual-refit",
        label: "正在重新拟合手工轮廓与外扩…",
        allowConcurrent: true,
        errorTitle: "轮廓重拟合失败",
        onError: (msg) => {
          if (mySeq === computeSeq) {
            errorMessage.value = msg;
          }
        },
      },
      async () => {
        const resolvedMode =
          contourResult.value?.resolved_foreground_mode ??
          (foregroundMode.value === "light" ? "light" : "dark");

        const comp = heightCompensationArgs();
        const res = await refitCaptureManualContour({
          controlPointsMm: nodes,
          pxPerMm: scale,
          imageWidthPx: photoWidthPx.value,
          imageHeightPx: photoHeightPx.value,
          threshold: normalizedThreshold(),
          foregroundMode: foregroundMode.value,
          resolvedForegroundMode: resolvedMode,
          offsetMm: normalizedOffsetMm(),
          toleranceMm: normalizedToleranceMm(),
          ...comp,
        });

        if (mySeq !== computeSeq) return;
        contourResult.value = res;
        manualControlPointsMm.value = res.base_contour.control_points_mm;
        lastManualKey = buildManualParamKey(res.base_contour.control_points_mm);

        if (saveImmediately) {
          await persistProjectNow();
        } else {
          scheduleAutoSave();
        }
      }
    );
  } finally {
    if (mySeq === computeSeq) {
      extracting.value = false;
    }
  }
}

type ParamKind = "threshold" | "offset" | "tolerance";

function cancelPendingCompute(): void {
  if (previewTimer !== null) {
    clearTimeout(previewTimer);
    previewTimer = null;
  }
  if (finalizeTimer !== null) {
    clearTimeout(finalizeTimer);
    finalizeTimer = null;
  }
  if (calLengthTimer !== null) {
    clearTimeout(calLengthTimer);
    calLengthTimer = null;
  }
}

// While dragging slider: update numeric value immediately, persist promptly for crash recovery,
// and compute 1200px preview after 150ms debounce.
function onSliderInput(kind: ParamKind): void {
  if (hydrating || !hasPhoto.value || !isCalibrated.value) return;
  cancelPendingCompute();
  scheduleAutoSave();

  if (kind === "threshold" && manualControlPointsMm.value) {
    manualControlPointsMm.value = null;
    lastManualKey = null;
    clearNodeHistory();
  }

  previewTimer = setTimeout(() => {
    previewTimer = null;
    if (manualControlPointsMm.value && kind !== "threshold") {
      void runManualContourRefit(false);
    } else {
      void runContourExtraction({ preview: true, saveImmediately: false });
    }
  }, SLIDER_DEBOUNCE_MS);
}

// Number input (including rapid spinner up/down clicks): persist promptly + 150ms preview + settle full-res recompute.
function onNumberInput(kind: ParamKind): void {
  if (hydrating) return;
  cancelPendingCompute();
  scheduleAutoSave();

  if (!hasPhoto.value || !isCalibrated.value) {
    return;
  }

  if (kind === "threshold" && manualControlPointsMm.value) {
    manualControlPointsMm.value = null;
    lastManualKey = null;
    clearNodeHistory();
  }

  previewTimer = setTimeout(() => {
    previewTimer = null;
    if (manualControlPointsMm.value && kind !== "threshold") {
      void runManualContourRefit(false);
    } else {
      void runContourExtraction({ preview: true, saveImmediately: false });
    }
  }, SLIDER_DEBOUNCE_MS);

  finalizeTimer = setTimeout(() => {
    finalizeTimer = null;
    if (manualControlPointsMm.value && kind !== "threshold") {
      void runManualContourRefit(true);
    } else {
      void runContourExtraction({ preview: false, saveImmediately: true });
    }
  }, NUMBER_FINALIZE_MS);
}

// On slider release / number blur / enter / preset click: finalize once on full-resolution original image.
function onSliderCommit(kind: ParamKind): void {
  if (hydrating) return;
  cancelPendingCompute();

  if (!hasPhoto.value || !isCalibrated.value) {
    scheduleAutoSave();
    return;
  }

  if (kind === "threshold" && manualControlPointsMm.value) {
    manualControlPointsMm.value = null;
    lastManualKey = null;
    clearNodeHistory();
  }

  if (manualControlPointsMm.value && kind !== "threshold") {
    void runManualContourRefit(true);
  } else {
    void runContourExtraction({ preview: false, saveImmediately: true });
  }
}

function onCalibrationLengthInput(): void {
  if (hydrating) return;
  if (calLengthTimer !== null) {
    clearTimeout(calLengthTimer);
    calLengthTimer = null;
  }
  if (!p1Px.value || !p2Px.value) {
    scheduleAutoSave();
    return;
  }
  const lenMm = Number(calibrationLengthMm.value);
  if (!Number.isFinite(lenMm) || lenMm <= 0) return;

  calLengthTimer = setTimeout(() => {
    calLengthTimer = null;
    void runCalibrationAndExtract();
  }, NUMBER_FINALIZE_MS);
}

function onCalibrationLengthCommit(): void {
  if (hydrating) return;
  if (calLengthTimer !== null) {
    clearTimeout(calLengthTimer);
    calLengthTimer = null;
  }
  if (!p1Px.value || !p2Px.value) {
    scheduleAutoSave();
    return;
  }
  const lenMm = Number(calibrationLengthMm.value);
  if (!Number.isFinite(lenMm) || lenMm <= 0) return;
  void runCalibrationAndExtract();
}

function selectForegroundMode(mode: ForegroundMode): void {
  if (foregroundMode.value === mode && !manualControlPointsMm.value) return;
  foregroundMode.value = mode;
  manualControlPointsMm.value = null;
  lastManualKey = null;
  clearNodeHistory();
  onSliderCommit("threshold");
}

function setOffsetPreset(val: number): void {
  offsetMm.value = val;
  onSliderCommit("offset");
}

async function applyNodeHistoryState(target: NodeHistoryEntry): Promise<void> {
  cancelPendingCompute();
  if (target.manualNodes && target.manualNodes.length >= 3) {
    manualControlPointsMm.value = cloneNodes(target.manualNodes);
    lastManualKey = null;
    await runManualContourRefit(true);
  } else {
    manualControlPointsMm.value = null;
    lastManualKey = null;
    lastFullResKey = null;
    lastPreviewKey = null;
    await runContourExtraction({ preview: false, saveImmediately: true });
  }
}

async function undoNodeEdit(): Promise<void> {
  if (nodeUndoStack.value.length === 0) return;
  const previous = nodeUndoStack.value[nodeUndoStack.value.length - 1];
  const current: NodeHistoryEntry = {
    manualNodes: manualControlPointsMm.value ? cloneNodes(manualControlPointsMm.value) : null,
  };
  nodeUndoStack.value = nodeUndoStack.value.slice(0, -1);
  nodeRedoStack.value = [...nodeRedoStack.value.slice(-(MAX_NODE_HISTORY - 1)), current];
  await applyNodeHistoryState(previous);
}

async function redoNodeEdit(): Promise<void> {
  if (nodeRedoStack.value.length === 0) return;
  const next = nodeRedoStack.value[nodeRedoStack.value.length - 1];
  const current: NodeHistoryEntry = {
    manualNodes: manualControlPointsMm.value ? cloneNodes(manualControlPointsMm.value) : null,
  };
  nodeRedoStack.value = nodeRedoStack.value.slice(0, -1);
  nodeUndoStack.value = [...nodeUndoStack.value.slice(-(MAX_NODE_HISTORY - 1)), current];
  await applyNodeHistoryState(next);
}

async function resetManualEdits(): Promise<void> {
  if (!manualControlPointsMm.value) return;
  pushNodeUndoSnapshot();
  await applyNodeHistoryState({ manualNodes: null });
}

function handleGlobalKeydown(event: KeyboardEvent): void {
  if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
  if (event.key.toLowerCase() !== "z") return;

  // Keep native undo/redo intact when typing inside inputs or textareas.
  const target = event.target as HTMLElement | null;
  if (
    target &&
    (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)
  ) {
    return;
  }

  if (event.shiftKey) {
    if (canRedoNode.value) {
      event.preventDefault();
      void redoNodeEdit();
    }
  } else if (canUndoNode.value) {
    event.preventDefault();
    void undoNodeEdit();
  }
}

async function applyOtsuThreshold(): Promise<void> {
  if (activeProjectId.value === null || !hasPhoto.value) return;
  cancelPendingCompute();
  errorMessage.value = null;
  try {
    const info = await inspectCapturePhoto(activeProjectId.value, isUsingRectifiedPhoto.value);
    thresholdValue.value = info.suggested_threshold;
    manualControlPointsMm.value = null;
    lastManualKey = null;
    clearNodeHistory();
    if (isCalibrated.value) {
      await runContourExtraction({ preview: false, saveImmediately: true });
    } else {
      scheduleAutoSave();
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

function triggerFilePicker(): void {
  if (isTaskLocked.value) {
    errorMessage.value = "当前任务已定稿锁定，不能更换照片；请先点击顶部「新建版本以修改」。";
    return;
  }
  fileInputRef.value?.click();
}

async function handleSelectedFile(file: File): Promise<void> {
  if (activeProjectId.value === null || photoLoading.value || isTaskRunning("capture:import-photo")) {
    return;
  }
  if (isTaskLocked.value) {
    errorMessage.value = "当前任务已定稿锁定，不能导入或更换照片；请先新建版本。";
    return;
  }
  const lower = file.name.toLowerCase();
  if (!lower.endsWith(".jpg") && !lower.endsWith(".jpeg") && !lower.endsWith(".png")) {
    errorMessage.value = "仅支持导入 JPG / PNG 格式的照片。";
    return;
  }

  photoLoading.value = true;
  errorMessage.value = null;
  try {
    await runAsyncTask(
      {
        key: "capture:import-photo",
        label: "正在导入并解析正射照片…",
        initialProgress: 20,
        errorTitle: "照片导入失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async (ctx) => {
        const { project } = await importCapturePhoto(activeProjectId.value!, file);
        upsertProjectInList(project);
        ctx.setProgress(50, "正在准备自动标定与透视校正…");
        await hydrateProject(project);
        ctx.setProgress(70, "正在识别标定板并提取轮廓…");
        // Requirement 2: automatically detect 4 ArUco markers & rectify right after photo import.
        await runAutoCalibrationAndExtract();
        ctx.setProgress(100);
        emit("db-updated");
      }
    );
  } finally {
    photoLoading.value = false;
  }
}

function onFileInputChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (file) {
    void handleSelectedFile(file);
  }
}

function onCanvasDrop(event: DragEvent): void {
  event.preventDefault();
  dragOverCanvas.value = false;
  if (isTaskLocked.value) {
    errorMessage.value = "当前任务已定稿锁定，不能替换照片；请先新建版本。";
    return;
  }
  const file = event.dataTransfer?.files?.[0];
  if (file) {
    void handleSelectedFile(file);
  }
}

async function handleCreateVersionFromCapture(): Promise<void> {
  if (!boundTask.value || taskActionBusy.value) return;
  taskActionBusy.value = true;
  errorMessage.value = null;
  taskNotice.value = null;
  try {
    const nextDetail = await createTaskVersion(
      boundTask.value.id,
      boundTask.value.assignee,
      "在取型工作区新建可编辑版本"
    );
    const list = await listCaptureProjects();
    projects.value = list;
    const nextProj = list.find((p) => p.id === nextDetail.project.id) ?? nextDetail.project;
    await hydrateProject(nextProj);
    taskNotice.value = `已新建可编辑版本 v${nextDetail.task.version_no}，现在可以继续修改设计。`;
    emit("task-version-created", nextDetail.task);
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    taskActionBusy.value = false;
  }
}

async function handleExportBoundTaskRppack(): Promise<void> {
  if (!boundTask.value || taskActionBusy.value || isTaskRunning("rppack:export")) return;
  errorMessage.value = null;
  taskNotice.value = null;
  if (!isTaskLocked.value) {
    await handleExplicitSave();
  }
  const t = boundTask.value;
  taskActionBusy.value = true;
  try {
    const savePath = await pickRppackSavePath(
      `${t.task_code}_${t.artifact_name}_v${t.version_no}.rppack`
    );
    if (!savePath) return;

    await runAsyncTask(
      {
        key: "rppack:export",
        label: "正在打包导出 .rppack 项目文件（含照片、图纸与作业单）…",
        errorTitle: ".rppack 项目文件导出失败",
        successToast: (res) =>
          `项目文件已导出（含 ${res.drawing_count} 份图纸、${res.has_job_sheet ? "作业单 PDF" : "无作业单"}）。`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res = await exportTaskRppack(t.id, savePath);
        taskNotice.value = `已导出项目文件：${res.file_path}（含 ${res.drawing_count} 份图纸、${res.has_job_sheet ? "作业单 PDF" : "无作业单"}）`;
        emit("db-updated");
        return res;
      }
    );
  } finally {
    taskActionBusy.value = false;
  }
}

async function hydrateProject(project: CaptureProject): Promise<void> {
  hydrating = true;
  cancelPendingCompute();
  errorMessage.value = null;
  saveError.value = null;
  revokeCurrentPhotoUrl();
  resetComputeKeys();
  clearNodeHistory();
  draggingNodePointsMm.value = null;
  activeDragNodeIndex.value = null;

  activeProjectId.value = project.id;
  emit("project-selected", project.id);
  projectName.value = project.name;
  taskNotice.value = null;
  try {
    boundTask.value = await getTaskByCaptureProject(project.id);
  } catch {
    boundTask.value = null;
  }
  taskCode.value = boundTask.value?.task_code || defaultTaskCodeForProject(project.id);
  exportError.value = null;
  lastExportResult.value = null;
  lastExportSignature.value = null;
  lastLayeredExportResult.value = null;
  lastNestedDxfResult.value = null;
  lastJobSheetResult.value = null;
  lastOutsourceZipResult.value = null;
  nestingError.value = null;
  jobSheetError.value = null;
  outsourceZipError.value = null;
  copiedExportPath.value = false;
  layerError.value = null;
  if (layerEditTimer !== null) {
    clearTimeout(layerEditTimer);
    layerEditTimer = null;
  }
  photoFilename.value = project.photo_filename;
  origPhotoWidthPx.value = project.photo_width_px ?? 0;
  origPhotoHeightPx.value = project.photo_height_px ?? 0;
  rectifiedPhotoPath.value = project.rectified_photo_path;
  rectifiedWidthPx.value = project.rectified_width_px ?? 0;
  rectifiedHeightPx.value = project.rectified_height_px ?? 0;
  frontPhotoFilename.value = project.front_photo_filename;
  frontPhotoWidthPx.value = project.front_photo_width_px ?? 0;
  frontPhotoHeightPx.value = project.front_photo_height_px ?? 0;
  sidePhotoFilename.value = project.side_photo_filename;
  sidePhotoWidthPx.value = project.side_photo_width_px ?? 0;
  sidePhotoHeightPx.value = project.side_photo_height_px ?? 0;
  void refreshSideThumbUrls(project.id);
  selectedSupportId.value = null;

  if (project.three_view_json) {
    try {
      const parsedTv = JSON.parse(project.three_view_json) as Partial<StoredThreeViewData>;
      frontViewState.value = { ...makeDefaultSideViewState(), ...(parsedTv.front ?? {}) };
      sideViewState.value = { ...makeDefaultSideViewState(), ...(parsedTv.side ?? {}) };
      profileResult.value = parsedTv.profile_result ?? null;
      profileError.value = parsedTv.profile_error ?? null;
      useProfileForLayers.value = parsedTv.use_profile_for_layers ?? true;
    } catch {
      frontViewState.value = makeDefaultSideViewState();
      sideViewState.value = makeDefaultSideViewState();
      profileResult.value = null;
      profileError.value = null;
      useProfileForLayers.value = true;
    }
  } else {
    frontViewState.value = makeDefaultSideViewState();
    sideViewState.value = makeDefaultSideViewState();
    profileResult.value = null;
    profileError.value = null;
    useProfileForLayers.value = true;
  }
  calibrationMode.value = project.calibration_mode ?? "auto";
  boardPreset.value = project.board_preset ?? "A4";
  markerCenterDxMm.value = project.marker_center_dx_mm ?? 240;
  markerCenterDyMm.value = project.marker_center_dy_mm ?? 150;
  calibrationParams.value = parseCalibrationParams(project.calibration_params_json);

  if (project.calibration_p1_x_px !== null && project.calibration_p1_y_px !== null) {
    p1Px.value = [project.calibration_p1_x_px, project.calibration_p1_y_px];
  } else {
    p1Px.value = null;
  }

  if (project.calibration_p2_x_px !== null && project.calibration_p2_y_px !== null) {
    p2Px.value = [project.calibration_p2_x_px, project.calibration_p2_y_px];
  } else {
    p2Px.value = null;
  }

  calibrationPixelDist.value =
    p1Px.value && p2Px.value
      ? Math.hypot(p2Px.value[0] - p1Px.value[0], p2Px.value[1] - p1Px.value[1])
      : null;

  calibrationLengthMm.value = project.calibration_length_mm ?? 100;
  pxPerMm.value = project.px_per_mm;
  thresholdValue.value = project.threshold_value;
  foregroundMode.value = project.foreground_mode;
  offsetMm.value = project.offset_mm;
  toleranceMm.value = project.tolerance_mm;
  showBaseContour.value = project.show_base_contour;
  showOffsetContour.value = project.show_offset_contour;
  showBbox.value = project.show_bbox;
  editNodesMode.value = project.edit_nodes_mode;

  if (project.manual_control_points_json) {
    try {
      const parsed = JSON.parse(project.manual_control_points_json);
      if (Array.isArray(parsed) && parsed.length >= 3) {
        manualControlPointsMm.value = parsed as [number, number][];
      } else {
        manualControlPointsMm.value = null;
      }
    } catch {
      manualControlPointsMm.value = null;
    }
  } else {
    manualControlPointsMm.value = null;
  }

  if (project.contour_result_json) {
    try {
      contourResult.value = JSON.parse(project.contour_result_json) as ContourExtractionResult;
    } catch {
      contourResult.value = null;
    }
  } else {
    contourResult.value = null;
  }

  // Restore persisted layered liner design if present.
  let restoredLayerDesign: StoredLayerDesign | null = null;
  if (project.layer_design_json) {
    try {
      restoredLayerDesign = JSON.parse(project.layer_design_json) as StoredLayerDesign;
    } catch {
      restoredLayerDesign = null;
    }
  }
  if (restoredLayerDesign) {
    artifactHeightMm.value =
      Number.isFinite(restoredLayerDesign.artifact_height_mm) &&
      restoredLayerDesign.artifact_height_mm > 0
        ? restoredLayerDesign.artifact_height_mm
        : 90;
    if (
      restoredLayerDesign.material_id !== null &&
      materials.value.some((m) => m.id === restoredLayerDesign.material_id)
    ) {
      selectedMaterialId.value = restoredLayerDesign.material_id;
    } else {
      const defMat = chooseDefaultMaterial(materials.value);
      selectedMaterialId.value = defMat ? defMat.id : null;
    }
    sheetThicknessMm.value =
      Number.isFinite(restoredLayerDesign.sheet_thickness_mm) &&
      restoredLayerDesign.sheet_thickness_mm > 0
        ? restoredLayerDesign.sheet_thickness_mm
        : 30;
    layerExportMode.value =
      restoredLayerDesign.export_mode === "per_file" ? "per_file" : "multi_layer";
    layerPlan.value = restoredLayerDesign.plan ?? null;
    layerPlanBaseSignature.value =
      layerPlan.value &&
      layerPlan.value.slice_source !== "scan_slice" &&
      contourResult.value
        ? buildBaseContourSignature(contourResult.value)
        : null;
    syncLayerDraftValues(layerPlan.value);
    const savedLayerIdx = restoredLayerDesign.selected_layer_index;
    selectedLayerIndex.value =
      savedLayerIdx !== undefined &&
      savedLayerIdx !== null &&
      layerPlan.value?.layers.some((l) => l.layer_index === savedLayerIdx)
        ? savedLayerIdx
        : layerPlan.value?.layers[0]?.layer_index ?? null;
    showLayerPreview.value = restoredLayerDesign.show_layer_preview ?? true;
    noPressureZones.value = Array.isArray(restoredLayerDesign.no_pressure_zones)
      ? restoredLayerDesign.no_pressure_zones
      : [];
    selectedNoPressureZoneId.value = noPressureZones.value[0]?.id ?? null;
    cancelNoPressureDrawing();
  } else {
    artifactHeightMm.value =
      boundTask.value?.height_mm && boundTask.value.height_mm > 0
        ? boundTask.value.height_mm
        : 90;
    const defMat = chooseDefaultMaterial(materials.value);
    selectedMaterialId.value = defMat ? defMat.id : null;
    alignThicknessWithMaterial(defMat, 30);
    layerExportMode.value = "multi_layer";
    layerPlan.value = null;
    layerPlanBaseSignature.value = null;
    syncLayerDraftValues(null);
    selectedLayerIndex.value = null;
    noPressureZones.value = [];
    selectedNoPressureZoneId.value = null;
    cancelNoPressureDrawing();
  }

  // Restore persisted equipment & nesting design if present.
  let restoredNestingDesign: StoredNestingDesign | null = null;
  if (project.nesting_design_json) {
    try {
      restoredNestingDesign = JSON.parse(project.nesting_design_json) as StoredNestingDesign;
    } catch {
      restoredNestingDesign = null;
    }
  }
  if (restoredNestingDesign) {
    if (
      restoredNestingDesign.equipment_id !== null &&
      equipmentList.value.some((e) => e.id === restoredNestingDesign!.equipment_id)
    ) {
      selectedEquipmentId.value = restoredNestingDesign.equipment_id;
    } else {
      const defEq = chooseDefaultEquipment(equipmentList.value);
      selectedEquipmentId.value = defEq ? defEq.id : null;
    }
    sheetLengthMm.value =
      Number.isFinite(restoredNestingDesign.sheet_length_mm) &&
      restoredNestingDesign.sheet_length_mm > 0
        ? restoredNestingDesign.sheet_length_mm
        : 1200;
    sheetWidthMm.value =
      Number.isFinite(restoredNestingDesign.sheet_width_mm) &&
      restoredNestingDesign.sheet_width_mm > 0
        ? restoredNestingDesign.sheet_width_mm
        : 1000;
    sheetMarginMm.value =
      Number.isFinite(restoredNestingDesign.margin_mm) && restoredNestingDesign.margin_mm >= 0
        ? restoredNestingDesign.margin_mm
        : 10;
    sheetPartGapMm.value =
      Number.isFinite(restoredNestingDesign.part_gap_mm) && restoredNestingDesign.part_gap_mm >= 0
        ? restoredNestingDesign.part_gap_mm
        : 10;
    allowNestingRotation.value = restoredNestingDesign.allow_rotation ?? true;
    forcedNestingRotationDeg.value = allowNestingRotation.value
      ? null
      : restoredNestingDesign.forced_rotation_deg ?? 0;
    nestingResult.value = restoredNestingDesign.result ?? null;
    const savedSheetIdx = restoredNestingDesign.active_sheet_index;
    activeSheetIndex.value =
      savedSheetIdx !== undefined &&
      restoredNestingDesign.result?.sheets.some((s) => s.sheet_index === savedSheetIdx)
        ? savedSheetIdx
        : restoredNestingDesign.result?.sheets[0]?.sheet_index ?? 1;
  } else {
    const defEq = chooseDefaultEquipment(equipmentList.value);
    selectedEquipmentId.value = defEq ? defEq.id : null;
    sheetLengthMm.value = 1200;
    sheetWidthMm.value = 1000;
    sheetMarginMm.value = 10;
    sheetPartGapMm.value = 10;
    allowNestingRotation.value = true;
    forcedNestingRotationDeg.value = null;
    nestingResult.value = null;
    activeSheetIndex.value = 1;
  }

  restoreFieldCalibrationUi(contourResult.value);

  calibratingMode.value =
    calibrationMode.value === "manual" &&
    Boolean(project.photo_path) &&
    project.px_per_mm === null;

  if (project.photo_path) {
    const useRectified =
      isArucoMode.value &&
      Boolean(project.rectified_photo_path) &&
      (project.rectified_width_px ?? 0) > 0 &&
      (project.rectified_height_px ?? 0) > 0;
    await loadActivePhotoUrl(project.id, useRectified);
  }

  // Seed dedup keys from restored result so opening a saved project does not recompute needlessly.
  if (contourResult.value && isCalibrated.value) {
    if (manualControlPointsMm.value) {
      lastManualKey = buildManualParamKey(manualControlPointsMm.value);
    } else {
      const key = buildAutoParamKey();
      lastPreviewKey = key;
      if (!contourResult.value.is_preview) {
        lastFullResKey = key;
      }
    }
  }

  saveState.value = "saved";
  if (boundTask.value?.is_locked) {
    editNodesMode.value = false;
  }
  hydrating = false;

  if (!isTaskLocked.value && hasPhoto.value && isCalibrated.value && !contourResult.value) {
    if (manualControlPointsMm.value) {
      void runManualContourRefit(true);
    } else {
      void runContourExtraction({ preview: false, saveImmediately: true });
    }
  }
}

async function handleSelectProject(event: Event): Promise<void> {
  const select = event.target as HTMLSelectElement;
  const nextId = Number(select.value);
  const found = projects.value.find((p) => p.id === nextId);
  if (found && found.id !== activeProjectId.value) {
    await handleExplicitSave();
    await hydrateProject(found);
  }
}

async function handleCreateProject(): Promise<void> {
  await handleExplicitSave();
  const nextIndex = projects.value.length + 1;
  const created = await createCaptureProject(`取型项目 ${nextIndex}`);
  projects.value.unshift(created);
  await hydrateProject(created);
  emit("db-updated");
}

async function handleDeleteProject(): Promise<void> {
  if (activeProjectId.value === null) return;
  if (isTaskLocked.value) {
    errorMessage.value = "已定稿锁定的任务请在「任务」页签执行管理操作。";
    return;
  }
  const currentId = activeProjectId.value;
  await deleteCaptureProject(currentId);
  projects.value = projects.value.filter((p) => p.id !== currentId);

  if (projects.value.length === 0) {
    const fallback = await createCaptureProject("默认取型项目");
    projects.value = [fallback];
  }
  await hydrateProject(projects.value[0]);
  emit("db-updated");
}

async function loadCalibrationPresets(): Promise<void> {
  try {
    calibrationPresets.value = await listCalibrationPresets();
    presetError.value = null;
  } catch (err) {
    presetError.value = err instanceof Error ? err.message : String(err);
  }
}

function applyCalibrationPreset(preset: CalibrationPreset, runNow: boolean): void {
  selectedPresetId.value = preset.id;
  markerPadSizeMm.value = Math.abs(preset.marker_size_mm - 80) < 0.1 ? 80 : 40;
  markerCenterDxMm.value = preset.marker_center_dx_mm;
  markerCenterDyMm.value = preset.marker_center_dy_mm;
  boardPreset.value = "custom";
  calibrationMode.value = "marker_pads";
  if (runNow && !hydrating && origPhotoWidthPx.value > 0) {
    void runAutoCalibrationAndExtract();
  } else if (!hydrating) {
    scheduleAutoSave();
  }
}

function onPresetSelectElement(event: Event): void {
  const value = (event.target as HTMLSelectElement).value;
  selectedPresetId.value = value ? Number(value) : null;
  onPresetSelectChange();
}

function onPresetSelectChange(): void {
  const preset = selectedCalibrationPreset.value;
  if (!preset) {
    scheduleAutoSave();
    return;
  }
  applyCalibrationPreset(preset, true);
}

function beginCreatePreset(): void {
  presetEditorOpen.value = true;
  presetError.value = null;
  presetDraft.value = {
    id: null,
    name: "",
    mat_spec: "",
    marker_size_mm: markerPadSizeMm.value,
    marker_center_dx_mm: normalizedMarkerDxMm(),
    marker_center_dy_mm: normalizedMarkerDyMm(),
    notes: "",
  };
}

function beginEditPreset(): void {
  const preset = selectedCalibrationPreset.value;
  if (!preset) {
    presetError.value = "请先选择要修改的背景垫预设。";
    return;
  }
  presetEditorOpen.value = true;
  presetError.value = null;
  presetDraft.value = {
    id: preset.id,
    name: preset.name,
    mat_spec: preset.mat_spec,
    marker_size_mm: preset.marker_size_mm,
    marker_center_dx_mm: preset.marker_center_dx_mm,
    marker_center_dy_mm: preset.marker_center_dy_mm,
    notes: preset.notes,
  };
}

async function savePresetDraft(): Promise<void> {
  if (presetBusy.value) return;
  const draft = presetDraft.value;
  const input: CalibrationPresetInput = {
    name: draft.name.trim(),
    mat_spec: draft.mat_spec.trim(),
    marker_size_mm: Math.abs(Number(draft.marker_size_mm) - 80) < 0.1 ? 80 : 40,
    marker_center_dx_mm: Number(draft.marker_center_dx_mm),
    marker_center_dy_mm: Number(draft.marker_center_dy_mm),
    notes: draft.notes.trim(),
  };
  presetBusy.value = true;
  presetError.value = null;
  try {
    const saved = draft.id
      ? await updateCalibrationPreset(draft.id, input)
      : await createCalibrationPreset(input);
    await loadCalibrationPresets();
    presetEditorOpen.value = false;
    applyCalibrationPreset(saved, false);
  } catch (err) {
    presetError.value = err instanceof Error ? err.message : String(err);
  } finally {
    presetBusy.value = false;
  }
}

async function deleteSelectedPreset(): Promise<void> {
  const preset = selectedCalibrationPreset.value;
  if (!preset || presetBusy.value) return;
  if (!window.confirm(`删除背景垫预设「${preset.name}」？已用该档标定的任务不会被改写。`)) return;
  presetBusy.value = true;
  presetError.value = null;
  try {
    await deleteCalibrationPreset(preset.id);
    selectedPresetId.value = null;
    presetEditorOpen.value = false;
    await loadCalibrationPresets();
    scheduleAutoSave();
  } catch (err) {
    presetError.value = err instanceof Error ? err.message : String(err);
  } finally {
    presetBusy.value = false;
  }
}

function selectMarkerPadSize(size: 40 | 80): void {
  markerPadSizeMm.value = size;
  onMarkerSpacingInput();
  if (origPhotoWidthPx.value > 0 && calibrationMode.value === "marker_pads") {
    void runAutoCalibrationAndExtract();
  }
}

function selectShootingDistance(distanceMm: number): void {
  shootingDistanceMm.value = distanceMm;
  onHeightCompensationChanged();
}

function onHeightCompensationChanged(): void {
  if (hydrating) return;
  if (heightCompEnabled.value && heightCompPreview.value?.invalid) {
    scheduleAutoSave();
    return;
  }
  manualControlPointsMm.value = null;
  clearNodeHistory();
  resetComputeKeys();
  if (isCalibrated.value && hasPhoto.value) {
    void runContourExtraction({ preview: false, saveImmediately: true });
  } else {
    scheduleAutoSave();
  }
}

function onArtifactHeightCommit(): void {
  scheduleAutoSave();
  if (heightCompEnabled.value) {
    onHeightCompensationChanged();
  }
}

async function handleGenerateMarkerPadsPdf(markerSizeMm: 40 | 80): Promise<void> {
  if (generatingPadsPdf.value || isTaskRunning("capture:pads-pdf")) return;
  padsPdfError.value = null;
  generatingPadsPdf.value = true;
  try {
    const defaultName = `PackStudio_ArUco_MarkerPads_${markerSizeMm}mm.pdf`;
    const chosenPath = await pickCalibrationBoardPdfPath(defaultName);
    if (!chosenPath) return;
    await runAsyncTask(
      {
        key: "capture:pads-pdf",
        label: `正在生成 ${markerSizeMm} mm 独立标记板 PDF…`,
        errorTitle: "标记板 PDF 生成失败",
        successToast: () => `${markerSizeMm} mm 标记板 PDF 已保存：${chosenPath}`,
        onError: (msg) => {
          padsPdfError.value = msg;
        },
      },
      async () => {
        const res = await generateMarkerPadsPdf(chosenPath, markerSizeMm);
        lastPadsPdfResult.value = res;
        return res;
      }
    );
  } finally {
    generatingPadsPdf.value = false;
  }
}

function inferCaptureMode(task: PackagingTask | null): CaptureMode {
  if (task?.capture_mode === "photo" || task?.capture_mode === "scan") {
    return task.capture_mode;
  }
  if (task?.has_scan_model) return "scan";
  return "photo";
}

function layerSourceLabel(): string {
  return isScanSlicePlan.value ? "三维扫描" : "拍照取型";
}

function hasExistingLayerDesign(): boolean {
  return Boolean(
    (layerPlan.value && layerPlan.value.layers.length > 0) || boundTask.value?.has_layer_plan
  );
}

async function commitCaptureMode(next: CaptureMode): Promise<void> {
  captureMode.value = next;
  modeSwitchPrompt.value = null;
  const task = boundTask.value;
  if (!task) return;
  task.capture_mode = next;
  try {
    const updated = await setTaskCaptureMode(task.id, next);
    if (updated) {
      boundTask.value = { ...task, ...updated, capture_mode: next };
    }
  } catch {
    // The page already switched. Photos, scan models, and layers stay as they were.
  }
}

async function requestCaptureMode(next: CaptureMode): Promise<void> {
  if (next === captureMode.value || modeSwitchPrompt.value) return;
  if (hasExistingLayerDesign()) {
    modeSwitchPrompt.value = { target: next, source: layerSourceLabel() };
    return;
  }
  await commitCaptureMode(next);
}

function applyOpeningCaptureMode(): void {
  if (props.initialViewTab) {
    captureMode.value = props.initialViewTab === "scan" ? "scan" : "photo";
    activeView.value = props.initialViewTab;
    return;
  }
  captureMode.value = inferCaptureMode(boundTask.value);
}

async function initProjects(): Promise<void> {
  try {
    await Promise.all([loadMaterialsCatalog(), loadEquipmentCatalog(), loadCalibrationPresets()]);
    let list = await listCaptureProjects();
    if (list.length === 0) {
      const created = await createCaptureProject("默认取型项目");
      list = [created];
    }
    projects.value = list;
    const preferred =
      props.initialProjectId !== null && props.initialProjectId !== undefined
        ? list.find((p) => p.id === props.initialProjectId)
        : null;
    await hydrateProject(preferred ?? list[0]);
    applyOpeningCaptureMode();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

watch(activeView, async (view) => {
  if (view !== "top") return;
  await nextTick();
  fitToViewport();
});

watch(
  () => props.initialViewTab,
  (nextView) => {
    if (nextView) {
      activeView.value = nextView;
      captureMode.value = nextView === "scan" ? "scan" : "photo";
    }
  }
);

watch(
  () => props.initialProjectId,
  async (nextId) => {
    if (nextId === null || nextId === undefined || nextId === activeProjectId.value) return;
    try {
      await Promise.all([loadMaterialsCatalog(), loadEquipmentCatalog()]);
      const list = await listCaptureProjects();
      projects.value = list;
      const found = list.find((p) => p.id === nextId);
      if (found) {
        await hydrateProject(found);
      }
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : String(err);
    }
  }
);

watch(projectName, () => {
  scheduleAutoSave();
});

watch(layerExportMode, () => {
  scheduleAutoSave();
});

watch([showBaseContour, showOffsetContour, showBbox, editNodesMode], () => {
  if (hydrating || activeProjectId.value === null) return;
  void persistProjectNow();
});

watch([selectedLayerIndex, showLayerPreview, activeSheetIndex], () => {
  scheduleAutoSave();
});

onMounted(() => {
  void initProjects();
  window.addEventListener("resize", fitToViewport);
  window.addEventListener("keydown", handleGlobalKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener("resize", fitToViewport);
  window.removeEventListener("keydown", handleGlobalKeydown);
  cancelPendingCompute();
  if (layerEditTimer !== null) clearTimeout(layerEditTimer);
  if (saveTimer !== null) {
    clearTimeout(saveTimer);
    saveTimer = null;
    void persistProjectNow();
  }
  if (copiedPathTimer !== null) clearTimeout(copiedPathTimer);
  revokeCurrentPhotoUrl();
  revokeSideThumbUrls();
});
</script>

<template>
  <div class="capture-shell">
    <RulesCheckDialog ref="rulesGate" />

    <!-- Top Mode Switcher Bar (Two-choice authoritative toggle + task context) -->
    <header class="capture-mode-header">
      <div class="capture-mode-left">
        <div class="capture-mode-bar" data-testid="capture-mode-bar" role="group" aria-label="取型方式">
          <button
            type="button"
            class="capture-mode-btn"
            :class="{ active: captureMode === 'photo' }"
            :aria-pressed="captureMode === 'photo'"
            data-testid="capture-mode-photo"
            @click="requestCaptureMode('photo')"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <rect x="3" y="6" width="18" height="13" rx="2.5" stroke="currentColor" stroke-width="1.8" />
              <circle cx="12" cy="12.5" r="3.2" stroke="currentColor" stroke-width="1.8" />
              <path d="M8.5 6L9.8 4H14.2L15.5 6" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
            </svg>
            <span>拍照取型</span>
          </button>
          <button
            type="button"
            class="capture-mode-btn"
            :class="{ active: captureMode === 'scan' }"
            :aria-pressed="captureMode === 'scan'"
            data-testid="capture-mode-scan"
            @click="requestCaptureMode('scan')"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M12 3L20 7.5V16.5L12 21L4 16.5V7.5L12 3Z" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
              <path d="M12 21V12M12 12L20 7.5M12 12L4 7.5" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" />
            </svg>
            <span>三维扫描</span>
          </button>
        </div>
        <span class="capture-mode-note">
          {{
            captureMode === "photo"
              ? "拍摄三视图校准尺寸，切换模式不删数据。"
              : "导入扫描模型、放平底面后直接生成分层。"
          }}
        </span>
      </div>

      <div v-if="boundTask" class="capture-mode-task">
        <span class="mode-task-code">{{ boundTask.task_code }}</span>
        <span class="mode-task-ver">v{{ boundTask.version_no }}</span>
        <strong class="mode-task-name" :title="boundTask.artifact_name">{{ boundTask.artifact_name }}</strong>
        <span class="mode-task-ver">{{ TASK_STATUS_LABELS[boundTask.status] }}</span>
        <span v-if="isTaskLocked" class="mode-task-lock">已锁定</span>
        <ActionButton
          type="button"
          class="btn btn-subtle"
          task-key="rppack:export"
          :disabled="taskActionBusy"
          loading-text="导出中…"
          @click="handleExportBoundTaskRppack"
        >
          导出 .rppack
        </ActionButton>
        <button
          type="button"
          class="btn btn-subtle"
          @click="emit('back-to-task', boundTask.id)"
        >
          返回任务详情
        </button>
      </div>
    </header>

    <!-- Mode Switch Guard Modal (when existing layer plan exists) -->
    <div v-if="modeSwitchPrompt" class="mode-switch-backdrop">
      <div
        class="mode-switch-dialog"
        role="dialog"
        aria-modal="true"
        data-testid="capture-mode-switch-dialog"
      >
        <div class="mode-switch-title">确认切换取型方式？</div>
        <p>
          已有分层来自「{{ modeSwitchPrompt.source }}」。切换取型方式不会删除照片、扫描模型，也不会覆盖这份分层。
        </p>
        <div class="mode-switch-actions">
          <button
            type="button"
            class="btn btn-secondary"
            data-testid="capture-mode-switch-cancel"
            @click="modeSwitchPrompt = null"
          >
            留在当前
          </button>
          <button
            type="button"
            class="btn btn-primary"
            data-testid="capture-mode-switch-confirm"
            @click="commitCaptureMode(modeSwitchPrompt.target)"
          >
            仍然切换
          </button>
        </div>
      </div>
    </div>

    <!-- Photo Mode Top Strip: 3-View Thumbnail Cards + Independent Approx-3D Zone -->
    <div v-show="captureMode === 'photo'" class="photo-mode-flow" data-testid="photo-mode-flow">
      <div class="view-card-row" data-testid="photo-view-cards">
        <button
          type="button"
          class="view-thumb-card"
          :class="{ active: activeView === 'top', ready: Boolean(contourResult) }"
          data-testid="card-view-top"
          @click="activeView = 'top'"
        >
          <span class="view-thumb-box">
            <img v-if="hasPhoto && photoUrl" :src="photoUrl" alt="俯视图缩略图" />
            <svg v-else width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <circle cx="12" cy="12" r="7" stroke="currentColor" stroke-width="1.6" />
              <circle cx="12" cy="12" r="2.2" stroke="currentColor" stroke-width="1.6" />
            </svg>
          </span>
          <span class="view-thumb-meta">
            <strong>俯视图</strong>
            <small>{{ contourResult ? "已提取轮廓" : hasPhoto ? "待标定" : "未导入照片" }}</small>
          </span>
          <span class="view-thumb-dot" :class="{ ok: Boolean(contourResult), pending: hasPhoto && !contourResult }"></span>
        </button>

        <button
          type="button"
          class="view-thumb-card"
          :class="{ active: activeView === 'front', ready: Boolean(frontViewState.contour_result) }"
          data-testid="card-view-front"
          @click="activeView = 'front'"
        >
          <span class="view-thumb-box">
            <img v-if="frontThumbUrl" :src="frontThumbUrl" alt="正面图缩略图" />
            <svg v-else width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M8 5H16L17.5 19H6.5L8 5Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
            </svg>
          </span>
          <span class="view-thumb-meta">
            <strong>正面图</strong>
            <small>{{ frontViewStatusText }}</small>
          </span>
          <span class="view-thumb-dot" :class="{ ok: Boolean(frontViewState.contour_result), pending: Boolean(frontPhotoFilename) && !frontViewState.contour_result }"></span>
        </button>

        <button
          type="button"
          class="view-thumb-card"
          :class="{ active: activeView === 'side', ready: Boolean(sideViewState.contour_result) }"
          data-testid="card-view-side"
          @click="activeView = 'side'"
        >
          <span class="view-thumb-box">
            <img v-if="sideThumbUrl" :src="sideThumbUrl" alt="侧面图缩略图" />
            <svg v-else width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M9.5 5H14.5L15.8 19H8.2L9.5 5Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
            </svg>
          </span>
          <span class="view-thumb-meta">
            <strong>侧面图</strong>
            <small>{{ sideViewStatusText }}</small>
          </span>
          <span class="view-thumb-dot" :class="{ ok: Boolean(sideViewState.contour_result), pending: Boolean(sidePhotoFilename) && !sideViewState.contour_result }"></span>
        </button>
      </div>

      <section class="approx-3d-section" data-testid="approx-3d-section">
        <button
          type="button"
          class="view-thumb-card approx-3d-card"
          :class="{ active: activeView === 'preview3d' }"
          data-testid="tab-visual-hull-3d"
          @click="activeView = 'preview3d'"
        >
          <span class="view-thumb-box approx-icon">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M12 3L19.5 7.25V16.75L12 21L4.5 16.75V7.25L12 3Z" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" />
              <path d="M12 21V12M12 12L19.5 7.25M12 12L4.5 7.25" stroke="currentColor" stroke-width="1.4" stroke-dasharray="2 2" />
            </svg>
          </span>
          <span class="view-thumb-meta">
            <strong>近似三维 <em class="approx-tag">仅核对</em></strong>
            <small>{{ visualHullTabStatusText }}</small>
          </span>
        </button>
      </section>
    </div>

    <!-- 3D Scan Focused 3-Step Workbench -->
    <section
      v-show="captureMode === 'scan'"
      class="capture-scan-view"
      data-testid="capture-scan-view"
    >
      <div v-if="boundTask" class="capture-scan-inner">
        <TaskScanModelPanel
          layout="workbench"
          :task-id="boundTask.id"
          :task-code="boundTask.task_code"
          :artifact-name="boundTask.artifact_name"
          :task-length-mm="boundTask.length_mm"
          :task-width-mm="boundTask.width_mm"
          :task-height-mm="boundTask.height_mm"
          :is-locked="isTaskLocked"
          :reload-token="boundTask.id"
          :task-material-id="boundTask.material_id ?? null"
          :default-offset-mm="normalizedOffsetMm()"
          :layer-design-thickness-mm="layerPlan?.sheet_thickness_mm ?? null"
          :has-layer-plan="Boolean(layerPlan && layerPlan.layers.length > 0) || Boolean(boundTask?.has_layer_plan)"
          :has-nesting="Boolean(nestingResult && nestingResult.sheets.length > 0) || Boolean(boundTask?.has_nesting)"
          :has-job-sheet="Boolean(lastJobSheetResult) || Boolean(boundTask?.has_box_design) || boundTask?.status === 'trial_pending' || boundTask?.status === 'finalized' || boundTask?.status === 'packed'"
          :task-status="boundTask?.status ?? null"
          @db-updated="emit('db-updated')"
          @model-updated="handleCaptureScanModelUpdated"
          @layers-invalidated="handleScanLayersInvalidated"
          @layer-plan-generated="handleScanLayerPlanGenerated"
          @open-batch-nesting="(ids) => emit('open-batch-nesting', ids)"
          @open-task="(id, subTab) => emit('back-to-task', id, subTab)"
        >
          <template #layers-result="slotProps">
            <div class="scan-layers-stack">
              <div
                v-if="captureMode === 'scan' && layerPlan && layerPlan.layers.length > 0"
                class="scan-layers-outcome"
                data-testid="scan-layers-outcome"
              >
                <div class="scan-next-steps-card" data-testid="scan-next-steps-card">
                  <div class="next-steps-info">
                    <span class="next-steps-check" aria-hidden="true">✓</span>
                    <div>
                      <strong>
                        已生成 {{ layerPlan.layer_count }} 层随型内衬（总高 {{ layerPlan.total_liner_height_mm.toFixed(0) }} mm）
                      </strong>
                      <p>可核对下方总体预览与每层截面轮廓，或直接前往整板排版与导出作业单。</p>
                    </div>
                  </div>
                  <div class="next-steps-actions">
                    <button
                      type="button"
                      class="btn btn-primary"
                      data-testid="scan-goto-nesting-btn"
                      @click="emit('open-batch-nesting', [boundTask.id])"
                    >
                      前往整板排版 →
                    </button>
                    <button
                      type="button"
                      class="btn btn-secondary"
                      data-testid="scan-goto-jobsheet-btn"
                      @click="emit('back-to-task', boundTask.id, 'box')"
                    >
                      去任务页导出作业单
                    </button>
                    <ActionButton
                      type="button"
                      class="btn btn-subtle"
                      data-testid="scan-quick-export-dxf-btn"
                      :loading="exportingDxf"
                      loading-text="导出中…"
                      :disabled="!canExportLayeredDxf"
                      @click="handleExportLayeredDxf"
                    >
                      导出分层 DXF
                    </ActionButton>
                  </div>
                </div>
              </div>

              <!-- Unified Overall 3D Preview Card (shared with Photo mode; guided empty state before layers) -->
              <Overall3DPreview
                mode="scan"
                title="总体预览"
                card-test-id="scan-overall-preview-card"
                canvas-test-id="scan-overall-3d-canvas"
                isolate-test-id-prefix="scan-overall"
                notice-test-id="scan-overall-notice"
                :notice-text="
                  slotProps.hasSavedPose
                    ? '真实扫描模型按已摆正姿态居中叠加各层 EPE 内衬；合拢时可检查包覆与间隙，拖动拉开滑杆可看清每层形状。'
                    : '真实扫描模型（尚未摆正，按当前导入方向）居中叠加各层 EPE 内衬；合拢时可检查包覆与间隙，拉开滑杆可逐层查看。'
                "
                :mesh="buildScanOverallMesh(slotProps.previewMesh, slotProps.activeModel)"
                :bbox-mm="layerPlan?.model_bbox_mm ?? slotProps.bboxMm"
                :layers="scanOverallLayers"
                :has-data="Boolean(layerPlan && layerPlan.layers.length > 0 && slotProps.previewMesh)"
                :loading="Boolean(layerPlan && layerPlan.layers.length > 0 && slotProps.loadingPreview)"
                loading-text="正在加载摆正后的真实扫描模型预览…"
                empty-title="生成分层后即可查看三维总体预览"
                :empty-description="
                  slotProps.activeModel
                    ? '点击上方「生成分层」后，将在此叠加展示摆正后的真实扫描模型与各层 EPE 内衬，支持旋转缩放、按层隔离与爆炸拉开查看。'
                    : '请先完成第 1 步导入扫描模型并生成分层，随后可在此查看模型与各层 EPE 内衬的三维装配关系。'
                "
                v-model:isolate-layer-index="scanOverallIsolateLayerIndex"
                :selected-layer-index="selectedLayerIndex"
                @select-layer="(idx) => (selectedLayerIndex = idx)"
              >
                <template #before-controls>
                  <!-- Converged 1-Line Scan Slicing Alert Banner + Expandable Details (matches Photo mode anti-spam pattern) -->
                  <div
                    v-if="layerPlan && layerPlan.layers.length > 0 && scanSlicingSummary.hasDiagnostics"
                    :class="[
                      'overall-deviation-bar',
                      scanSlicingSummary.hasWarnings ? 'is-warn' : 'is-info',
                    ]"
                    :role="scanSlicingSummary.hasWarnings ? 'alert' : 'status'"
                    data-testid="scan-slicing-warning-banner"
                  >
                    <div class="overall-deviation-head">
                      <span class="overall-deviation-summary">
                        {{ scanSlicingSummary.headline }}
                      </span>
                      <button
                        type="button"
                        class="overall-deviation-toggle"
                        data-testid="scan-slicing-details-toggle"
                        :aria-expanded="scanSlicingDetailsExpanded"
                        @click="scanSlicingDetailsExpanded = !scanSlicingDetailsExpanded"
                      >
                        {{
                          scanSlicingDetailsExpanded
                            ? "收起明细 ▴"
                            : `查看明细（${scanSlicingSummary.detailItems.length}）▾`
                        }}
                      </button>
                    </div>
                    <div
                      v-if="scanSlicingDetailsExpanded"
                      class="overall-deviation-details"
                      data-testid="scan-slicing-details"
                    >
                      <ul class="overall-deviation-list">
                        <li
                          v-for="item in scanSlicingSummary.detailItems"
                          :key="item.key"
                          class="overall-slicing-detail-row"
                        >
                          <button
                            v-if="item.layerIndex !== null && item.layerCode"
                            type="button"
                            class="overall-slicing-jump-btn"
                            :data-testid="`scan-slicing-jump-layer-${item.layerIndex}`"
                            @click="jumpToScanSlicingLayer(item.layerIndex)"
                          >
                            定位 {{ item.layerCode }}
                          </button>
                          <span>{{ item.text }}</span>
                        </li>
                      </ul>
                    </div>
                  </div>
                </template>
              </Overall3DPreview>

              <div
                v-if="captureMode === 'scan' && layerPlan && layerPlan.layers.length > 0"
                class="capture-panel scan-preview-panel"
              >
                <ScanLayerPreview
                  :plan="layerPlan"
                  :active-layer-index="selectedLayerIndex"
                  @select="
                    (idx) => {
                      selectedLayerIndex = idx;
                      scanOverallIsolateLayerIndex = idx;
                    }
                  "
                />
              </div>
            </div>
          </template>
        </TaskScanModelPanel>
      </div>
      <div v-else class="scan-unbound-wrap">
        <section class="capture-panel capture-scan-empty">
          <h3>还没有绑定包装任务</h3>
          <p class="capture-lead">先在新建向导里选好取型方式，或从任务页打开任务后再进行三维扫描。</p>
          <button type="button" class="btn btn-secondary" @click="requestCaptureMode('photo')">
            改用拍照取型
          </button>
        </section>
      </div>
    </section>

    <!-- Photo Mode Workbench: Full-height Canvas on Left + Scrollable Inspector on Right -->
    <section
      v-show="captureMode === 'photo'"
      class="capture-photo-view"
      data-testid="capture-photo-view"
    >
      <div v-if="activeView === 'preview3d'" class="photo-full-stage">
        <VisualHull3DPreview
          :project-id="activeProjectId"
          :project-name="projectName"
          :task-code="boundTask?.task_code ?? ''"
          :top-has-photo="hasPhoto"
          :top-px-per-mm="pxPerMm"
          :top-contour="contourResult"
          :front-has-photo="Boolean(frontPhotoFilename && frontPhotoWidthPx > 0)"
          :front-px-per-mm="frontViewState.px_per_mm"
          :front-contour="frontViewState.contour_result"
          :side-has-photo="Boolean(sidePhotoFilename && sidePhotoWidthPx > 0)"
          :side-px-per-mm="sideViewState.px_per_mm"
          :side-contour="sideViewState.contour_result"
          :layer-plan="layerPlan"
          @switch-view="(v) => (activeView = v)"
        />
      </div>

      <div v-else-if="activeView === 'front' || activeView === 'side'" class="photo-full-stage">
        <SideViewEditor
          :project-id="activeProjectId"
          :view-kind="activeView"
          :photo-filename="(activeView === 'front' ? frontPhotoFilename : sidePhotoFilename) ?? null"
          :photo-width-px="activeView === 'front' ? frontPhotoWidthPx : sidePhotoWidthPx"
          :photo-height-px="activeView === 'front' ? frontPhotoHeightPx : sidePhotoHeightPx"
          :state="activeView === 'front' ? frontViewState : sideViewState"
          :profile-result="profileResult"
          :is-task-locked="isTaskLocked"
          @update:state="handleSideViewStateUpdate(activeView, $event)"
          @photo-updated="handleSideViewPhotoUpdated(activeView, $event)"
          @contour-changed="handleSideViewContourChanged"
          @back-to-top="activeView = 'top'"
        />
      </div>

      <div v-show="activeView === 'top'" class="photo-workbench">
        <section class="canvas-column">
          <!-- Task Lock / Export Context Bar (compact, only when needed) -->
          <div v-if="boundTask && isTaskLocked" class="task-context-bar task-context-locked">
            <div class="task-context-left">
              <span class="task-ctx-lock">🔒 已定稿锁定（只读模式，修改须新建版本）</span>
            </div>
            <div class="task-context-actions">
              <ActionButton
                type="button"
                class="btn btn-primary"
                :loading="taskActionBusy"
                loading-text="创建中…"
                @click="handleCreateVersionFromCapture"
              >
                新建版本以修改
              </ActionButton>
            </div>
          </div>

          <div v-if="taskNotice" class="task-notice-bar">
            {{ taskNotice }}
          </div>

      <!-- Project & Canvas Toolbar -->
      <div class="toolbar">
        <div class="toolbar-group">
          <select
            class="project-select"
            :value="activeProjectId ?? ''"
            aria-label="选择取型项目"
            @change="handleSelectProject"
          >
            <option v-for="proj in projects" :key="proj.id" :value="proj.id">
              {{ proj.name }}
            </option>
          </select>

          <input
            v-model="projectName"
            type="text"
            class="project-name-input"
            placeholder="项目名称"
            aria-label="项目名称"
            :disabled="isTaskLocked"
            @blur="persistProjectNow"
          />

          <button type="button" class="btn btn-subtle" @click="handleCreateProject">
            + 新建
          </button>
          <button
            type="button"
            class="btn btn-subtle"
            :disabled="isTaskLocked || saveState === 'saving' || extracting"
            @click="handleExplicitSave"
          >
            {{ isTaskLocked ? "已锁定" : "保存" }}
          </button>
          <button
            v-if="projects.length > 1 && !boundTask"
            type="button"
            class="btn btn-subtle btn-danger-text"
            title="删除当前项目"
            @click="handleDeleteProject"
          >
            删除
          </button>

          <span
            class="save-pill"
            :class="{
              'save-ok': saveState === 'saved',
              'save-err': saveState === 'error',
            }"
            :title="saveError ?? ''"
          >
            {{
              saveState === "saving"
                ? "保存中…"
                : saveState === "saved"
                  ? "已保存"
                  : saveState === "error"
                    ? "保存失败"
                    : "就绪"
            }}
          </span>
        </div>

        <div class="toolbar-group">
          <input
            ref="fileInputRef"
            type="file"
            accept="image/jpeg,image/png,.jpg,.jpeg,.png"
            class="hidden-input"
            @change="onFileInputChange"
          />
          <ActionButton
            type="button"
            class="btn btn-primary"
            :loading="photoLoading"
            :disabled="isTaskLocked"
            loading-text="导入中…"
            @click="triggerFilePicker"
          >
            {{ hasPhoto ? "更换照片" : "导入照片 (JPG/PNG)" }}
          </ActionButton>

          <ActionButton
            type="button"
            class="btn btn-accent-outline"
            :loading="exportingDxf"
            :disabled="layerPlan ? !canExportLayeredDxf : !canExportDxf"
            loading-text="导出中…"
            :title="
              layerPlan
                ? '导出当前分层方案 DXF（毫米单位）'
                : '把当前外扩后的闭合轮廓导出为毫米单位 DXF'
            "
            @click="layerPlan ? handleExportLayeredDxf() : handleExportDxf()"
          >
            {{
              layerPlan
                ? `导出分层 DXF (${layerPlan.layer_count}层)`
                : "导出 DXF"
            }}
          </ActionButton>

          <div v-if="hasPhoto" class="zoom-controls">
            <button type="button" class="btn btn-icon" title="缩小" @click="zoomByFactor(1 / 1.25)">
              −
            </button>
            <span class="zoom-readout">{{ zoomPercent }}%</span>
            <button type="button" class="btn btn-icon" title="放大" @click="zoomByFactor(1.25)">
              +
            </button>
            <button type="button" class="btn btn-subtle" @click="fitToViewport">适应</button>
          </div>
        </div>
      </div>

      <!-- Interactive Canvas Viewport -->
      <div
        ref="viewportRef"
        class="viewport"
        data-testid="capture-viewport"
        :class="{
          'is-calibrating': hasPhoto && calibratingMode,
          'is-drawing-npz': Boolean(noPressureDrawMode),
          'is-dragover': dragOverCanvas,
        }"
        @wheel="handleWheel"
        @pointerdown="onViewportPointerDown"
        @pointermove="onViewportPointerMove"
        @pointerup="onViewportPointerUp"
        @pointerleave="onViewportPointerLeave"
        @dragover.prevent="dragOverCanvas = true"
        @dragleave="dragOverCanvas = false"
        @drop="onCanvasDrop"
      >
        <!-- Scan-slice layer preview (per-layer contour vs model cross-section) -->
        <div v-if="captureMode === 'photo' && isScanSlicePlan && layerPlan && layerPlan.layers.length > 0" class="scan-layer-canvas-wrap">
          <ScanLayerPreview
            :plan="layerPlan"
            :active-layer-index="selectedLayerIndex"
            @select="(idx) => (selectedLayerIndex = idx)"
          />
        </div>

        <!-- Empty state -->
        <div v-else-if="!hasPhoto" class="empty-canvas">
          <div class="empty-icon">⌖</div>
          <h3>导入正射样品照片开始取型</h3>
          <p>支持 JPG / PNG 格式，点击上方按钮或将照片拖拽到此画布。</p>
          <button type="button" class="btn btn-primary" @click="triggerFilePicker">
            选择照片文件
          </button>
        </div>

        <!-- Zoomed & panned photo + SVG contour overlay -->
        <template v-else>
          <div
            class="canvas-stage"
            :style="{
              width: `${photoWidthPx}px`,
              height: `${photoHeightPx}px`,
              transform: `translate(${panX}px, ${panY}px) scale(${zoomScale})`,
            }"
          >
            <img
              :src="photoUrl ?? ''"
              :width="photoWidthPx"
              :height="photoHeightPx"
              alt="正射样品照片"
              class="stage-image"
              draggable="false"
            />

            <svg
              class="stage-svg"
              :viewBox="`0 0 ${photoWidthPx} ${photoHeightPx}`"
              :width="photoWidthPx"
              :height="photoHeightPx"
            >
              <!-- Base contour bounding box -->
              <rect
                v-if="contourResult && showBbox && !draggingNodePointsMm"
                :x="contourResult.base_contour.bbox_mm.min_x_mm * contourResult.px_per_mm"
                :y="contourResult.base_contour.bbox_mm.min_y_mm * contourResult.px_per_mm"
                :width="contourResult.base_contour.bbox_mm.width_mm * contourResult.px_per_mm"
                :height="contourResult.base_contour.bbox_mm.height_mm * contourResult.px_per_mm"
                fill="none"
                stroke="#2563eb"
                stroke-width="1.3"
                stroke-dasharray="6 4"
                vector-effect="non-scaling-stroke"
              />

              <!-- Offset contour bounding box -->
              <rect
                v-if="
                  contourResult &&
                  contourResult.offset_contour &&
                  showBbox &&
                  !draggingNodePointsMm
                "
                :x="contourResult.offset_contour.bbox_mm.min_x_mm * contourResult.px_per_mm"
                :y="contourResult.offset_contour.bbox_mm.min_y_mm * contourResult.px_per_mm"
                :width="contourResult.offset_contour.bbox_mm.width_mm * contourResult.px_per_mm"
                :height="contourResult.offset_contour.bbox_mm.height_mm * contourResult.px_per_mm"
                fill="none"
                stroke="#dc2626"
                stroke-width="1.3"
                stroke-dasharray="4 4"
                vector-effect="non-scaling-stroke"
              />

              <!-- Base fitted spline contour (solid blue with white contrast halo) -->
              <g v-if="contourResult && showBaseContour && baseSvgPath">
                <path
                  :d="baseSvgPath"
                  fill="rgba(37, 99, 235, 0.08)"
                  stroke="rgba(255, 255, 255, 0.85)"
                  stroke-width="4.4"
                  :opacity="draggingNodePointsMm ? 0.35 : 1"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  :d="baseSvgPath"
                  fill="none"
                  stroke="#2563eb"
                  stroke-width="2.2"
                  :opacity="draggingNodePointsMm ? 0.35 : 1"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Live rubber-band polygon while dragging a contour node -->
              <g v-if="draggingPolygonSvgPoints">
                <polygon
                  :points="draggingPolygonSvgPoints"
                  fill="rgba(37, 99, 235, 0.1)"
                  stroke="rgba(255, 255, 255, 0.9)"
                  stroke-width="4.0"
                  vector-effect="non-scaling-stroke"
                />
                <polygon
                  :points="draggingPolygonSvgPoints"
                  fill="none"
                  stroke="#2563eb"
                  stroke-width="2.2"
                  stroke-dasharray="5 3"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Offset fitted spline contour (dashed crimson/red with white contrast halo) -->
              <g
                v-if="
                  contourResult &&
                  contourResult.offset_contour &&
                  showOffsetContour &&
                  offsetSvgPath &&
                  !draggingNodePointsMm
                "
              >
                <path
                  :d="offsetSvgPath"
                  fill="none"
                  stroke="rgba(255, 255, 255, 0.85)"
                  stroke-width="4.4"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  :d="offsetSvgPath"
                  fill="none"
                  stroke="#dc2626"
                  stroke-width="2.2"
                  stroke-dasharray="8 4"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Layered liner contours overlay (purple: selected layer highlighted, other layers faint) -->
              <g v-if="layerSvgPaths.length > 0 && !draggingNodePointsMm">
                <template v-for="item in layerSvgPaths" :key="`layer-svg-${item.layerIndex}`">
                  <path
                    v-if="!item.isSelected"
                    :d="item.path"
                    fill="none"
                    stroke="rgba(124, 58, 237, 0.35)"
                    stroke-width="1.5"
                    stroke-dasharray="4 3"
                    vector-effect="non-scaling-stroke"
                  />
                </template>
                <template v-for="item in layerSvgPaths" :key="`layer-svg-active-${item.layerIndex}`">
                  <g v-if="item.isSelected">
                    <path
                      :d="item.path"
                      fill="rgba(124, 58, 237, 0.08)"
                      stroke="rgba(255, 255, 255, 0.88)"
                      stroke-width="4.4"
                      vector-effect="non-scaling-stroke"
                    />
                    <path
                      :d="item.path"
                      fill="none"
                      stroke="#7c3aed"
                      stroke-width="2.4"
                      stroke-dasharray="9 4"
                      vector-effect="non-scaling-stroke"
                    />
                  </g>
                </template>
              </g>

              <!-- No-pressure zones on the top-view millimetre overlay -->
              <g v-if="captureMode === 'photo' && !isScanSlicePlan && noPressureOverlayPolys.length > 0">
                <polygon
                  v-for="item in noPressureOverlayPolys"
                  :key="`npz-svg-${item.id}`"
                  :points="item.points"
                  :fill="item.selected ? 'rgba(234, 88, 12, 0.28)' : 'rgba(234, 88, 12, 0.16)'"
                  stroke="#ea580c"
                  :stroke-width="item.selected ? '2.6' : '1.8'"
                  stroke-dasharray="7 3"
                  vector-effect="non-scaling-stroke"
                  :data-testid="`npz-overlay-${item.id}`"
                />
              </g>
              <g v-if="noPressureDraftSvgPoints">
                <polygon
                  v-if="noPressureDrawMode === 'rect'"
                  :points="noPressureDraftSvgPoints"
                  fill="rgba(234, 88, 12, 0.18)"
                  stroke="#c2410c"
                  stroke-width="2.2"
                  stroke-dasharray="5 3"
                  vector-effect="non-scaling-stroke"
                  data-testid="npz-draft-rect"
                />
                <polyline
                  v-else
                  :points="noPressureDraftSvgPoints"
                  fill="none"
                  stroke="#c2410c"
                  stroke-width="2.2"
                  stroke-dasharray="5 3"
                  vector-effect="non-scaling-stroke"
                  data-testid="npz-draft-poly"
                />
              </g>

              <!-- Support blocks overlay for active layer (magenta SUPPORT layer preview) -->
              <g v-if="activeSupportBlocksSvg.length > 0">
                <polygon
                  v-for="item in activeSupportBlocksSvg"
                  :key="`support-svg-${item.block.id}`"
                  :points="item.svgPoints"
                  :fill="item.isSelected ? 'rgba(192, 38, 211, 0.24)' : 'rgba(192, 38, 211, 0.14)'"
                  stroke="#c026d3"
                  :stroke-width="item.isSelected ? '2.6' : '1.9'"
                  stroke-dasharray="6 3"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Calibration ruler line (manual mode only) -->
              <g v-if="calibrationMode === 'manual' && p1Px && p2Px">
                <line
                  :x1="p1Px[0]"
                  :y1="p1Px[1]"
                  :x2="p2Px[0]"
                  :y2="p2Px[1]"
                  stroke="rgba(255, 255, 255, 0.9)"
                  stroke-width="4.2"
                  vector-effect="non-scaling-stroke"
                />
                <line
                  :x1="p1Px[0]"
                  :y1="p1Px[1]"
                  :x2="p2Px[0]"
                  :y2="p2Px[1]"
                  stroke="#d97706"
                  stroke-width="2.2"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Partially detected ArUco markers on original photo when auto calibration failed -->
              <g v-if="detectedMarkersOverlay.length > 0">
                <polygon
                  v-for="marker in detectedMarkersOverlay"
                  :key="`aruco-poly-${marker.id}`"
                  :points="marker.corners_px.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ')"
                  fill="rgba(22, 163, 74, 0.18)"
                  stroke="#16a34a"
                  stroke-width="2.4"
                  vector-effect="non-scaling-stroke"
                />
              </g>
            </svg>
          </div>

          <!-- Screen-space crisp interactive handles & dimension callouts -->
          <div class="screen-overlay">
            <!-- Detected ArUco marker ID tags (shown on original photo when auto calibration failed) -->
            <div
              v-for="marker in detectedMarkersScreen"
              :key="`aruco-tag-${marker.id}`"
              class="dim-pill dim-pill-aruco"
              :style="{ left: `${marker.left}px`, top: `${marker.top}px` }"
            >
              ID {{ marker.id }} ({{ marker.corner_label }})
            </div>
            <!-- Draggable contour control nodes -->
            <button
              v-for="node in contourNodesScreen"
              :key="`node-${node.index}`"
              type="button"
              class="node-handle"
              :class="{
                'is-active': activeDragNodeIndex === node.index,
                'is-manual': isManualEdited,
              }"
              :style="{ left: `${node.left}px`, top: `${node.top}px` }"
              :title="`节点 #${node.index + 1} (${node.xMm.toFixed(1)}, ${node.yMm.toFixed(1)} mm) · 拖动修正位置，双击删除`"
              @pointerdown="onContourNodePointerDown(node.index, $event)"
            ></button>

            <!-- Draggable P1 handle -->
            <button
              v-if="p1Screen"
              type="button"
              class="cal-handle"
              :style="{ left: `${p1Screen.left}px`, top: `${p1Screen.top}px` }"
              title="拖动微调标定端点 P1"
              @pointerdown="onHandlePointerDown('p1', $event)"
            >
              <span class="cal-tag">P1</span>
            </button>

            <!-- Draggable P2 handle -->
            <button
              v-if="p2Screen"
              type="button"
              class="cal-handle"
              :style="{ left: `${p2Screen.left}px`, top: `${p2Screen.top}px` }"
              title="拖动微调标定端点 P2"
              @pointerdown="onHandlePointerDown('p2', $event)"
            >
              <span class="cal-tag">P2</span>
            </button>

            <!-- Calibration ruler label -->
            <div
              v-if="calibrationLabelScreen && calibrationPixelDist !== null"
              class="dim-pill dim-pill-cal"
              :style="{
                left: `${calibrationLabelScreen.left}px`,
                top: `${calibrationLabelScreen.top - 16}px`,
              }"
            >
              标定尺：{{ calibrationLengthMm }} mm（{{ calibrationPixelDist.toFixed(1) }} px）
            </div>

            <!-- Base contour bbox dimension callouts -->
            <template v-if="baseBboxScreen && showBbox && !draggingNodePointsMm">
              <div
                class="dim-pill dim-pill-base"
                :style="{
                  left: `${baseBboxScreen.topCenter.left}px`,
                  top: `${baseBboxScreen.topCenter.top - 14}px`,
                }"
              >
                宽 {{ baseBboxScreen.widthMm.toFixed(2) }} mm
              </div>
              <div
                class="dim-pill dim-pill-base"
                :style="{
                  left: `${baseBboxScreen.leftCenter.left - 8}px`,
                  top: `${baseBboxScreen.leftCenter.top}px`,
                  transform: 'translate(-100%, -50%)',
                }"
              >
                高 {{ baseBboxScreen.heightMm.toFixed(2) }} mm
              </div>
            </template>

            <!-- Offset contour bbox dimension callouts -->
            <template v-if="offsetBboxScreen && showBbox && !draggingNodePointsMm">
              <div
                class="dim-pill dim-pill-offset"
                :style="{
                  left: `${offsetBboxScreen.bottomCenter.left}px`,
                  top: `${offsetBboxScreen.bottomCenter.top + 14}px`,
                }"
              >
                外扩宽 {{ offsetBboxScreen.widthMm.toFixed(2) }} mm
              </div>
              <div
                class="dim-pill dim-pill-offset"
                :style="{
                  left: `${offsetBboxScreen.rightCenter.left + 8}px`,
                  top: `${offsetBboxScreen.rightCenter.top}px`,
                  transform: 'translate(0, -50%)',
                }"
              >
                外扩高 {{ offsetBboxScreen.heightMm.toFixed(2) }} mm
              </div>
            </template>

            <!-- Active layer support block draggable handles (move, resize, polygon vertices) -->
            <template v-for="item in activeSupportBlocksSvg" :key="`support-handles-${item.block.id}`">
              <button
                type="button"
                class="support-move-pill"
                :class="{ 'is-selected': item.isSelected }"
                :style="{ left: `${item.centerPos.left}px`, top: `${item.centerPos.top}px` }"
                :title="`拖动移动支撑块 ${item.block.label}（装配顺序 #${item.block.assembly_order}，${item.block.width_mm.toFixed(1)}×${item.block.height_mm.toFixed(1)} mm）`"
                @pointerdown="onSupportMovePointerDown(item.block, $event)"
              >
                {{ item.block.label }} #{{ item.block.assembly_order }}
                <small>{{
                  item.block.shape === "circle"
                    ? `Ø${item.block.width_mm.toFixed(0)}`
                    : `${item.block.width_mm.toFixed(0)}×${item.block.height_mm.toFixed(0)}`
                }}mm</small>
              </button>

              <button
                v-if="item.resizeHandle && !isTaskLocked"
                type="button"
                class="support-resize-handle"
                :style="{ left: `${item.resizeHandle.left}px`, top: `${item.resizeHandle.top}px` }"
                :title="item.block.shape === 'circle' ? '拖动调整圆形半径 (mm)' : '拖动调整矩形宽高 (mm)'"
                @pointerdown="onSupportResizePointerDown(item.block, $event)"
              ></button>

              <button
                v-for="vh in item.polyHandles"
                :key="`sup-vh-${item.block.id}-${vh.index}`"
                type="button"
                class="support-vertex-handle"
                :style="{ left: `${vh.left}px`, top: `${vh.top}px` }"
                :title="`拖动修正多边形顶点 #${vh.index + 1}（按住 Shift 点击删除）`"
                @pointerdown="onSupportPolyVertexPointerDown(item.block, vh.index, $event)"
              ></button>
            </template>

            <!-- Active layer contour callout pill -->
            <div
              v-if="activeLayerCalloutScreen && !draggingNodePointsMm"
              class="dim-pill dim-pill-layer"
              :style="{
                left: `${activeLayerCalloutScreen.left}px`,
                top: `${activeLayerCalloutScreen.top}px`,
              }"
            >
              {{ activeLayerCalloutScreen.layerCode }} · {{ activeLayerCalloutScreen.widthMm.toFixed(2) }} ×
              {{ activeLayerCalloutScreen.heightMm.toFixed(2) }} mm (缩放
              {{ activeLayerCalloutScreen.scalePct }}% / 间隙 +{{ activeLayerCalloutScreen.offsetMm.toFixed(1) }}mm)
            </div>
          </div>

          <!-- Top-right unfinalized material watermark pill -->
          <div
            v-if="isSelectedMaterialUnfinalized && selectedMaterial"
            class="hud-material-warn"
            title="当前选用的材料档案为未定版状态，界面与导出 DXF 文件将自动携带「材料未定版」标记"
          >
            ⚠ 材料未定版 · {{ selectedMaterial.name }}
          </div>

          <!-- Top-left guidance & quality alert banner -->
          <div v-if="calibratingMode && calibrationMode === 'manual'" class="hud-banner">
            <span class="hud-dot"></span>
            <span v-if="!p1Px">手动标定模式：点击标定尺第 1 个端点（滚轮缩放，拖动画布平移）</span>
            <span v-else-if="!p2Px">手动标定模式：点击标定尺第 2 个端点完成选点</span>
            <span v-else>已选定两端点，可拖动端点微调或重新点击选点</span>
          </div>
          <div v-else-if="autoCalibratingBusy" class="hud-banner">
            <span class="hud-dot hud-dot-blue"></span>
            <span>正在识别四角定位标记并自动透视校正…</span>
          </div>
          <div
            v-else-if="isArucoMode && hasQualityWarning"
            class="hud-banner hud-banner-warn"
            @pointerdown.stop
            @pointerup.stop
            @click.stop
          >
            <span class="hud-dot hud-dot-err"></span>
            <span>
              拍摄质量不合格（{{ qualityIssues.map((i) => i.label).join(" / ") }}），建议重拍
            </span>
            <button
              v-if="autoCalibrationFailed"
              type="button"
              class="btn btn-xs btn-primary hud-action-btn"
              @click="switchCalibrationMode('manual')"
            >
              切回手动两点标定
            </button>
          </div>
          <div v-else-if="activeDragNodeIndex !== null && draggingNodePointsMm" class="hud-banner">
            <span class="hud-dot hud-dot-blue"></span>
            <span>
              正在拖动节点 #{{ activeDragNodeIndex + 1 }}：X
              {{ draggingNodePointsMm[activeDragNodeIndex][0].toFixed(2) }} mm · Y
              {{ draggingNodePointsMm[activeDragNodeIndex][1].toFixed(2) }} mm（松手重新拟合）
            </span>
          </div>

          <!-- Bottom HUD bar (legend + coordinate & image readout, flex-wrapped to prevent overlap) -->
          <div class="hud-bottom-bar">
            <div
              class="hud-legend"
              @pointerdown.stop
              @pointerup.stop
              @mousedown.stop
              @click.stop
            >
              <label class="legend-item">
                <input v-model="showBaseContour" type="checkbox" />
                <span class="swatch swatch-base"></span>
                <span>原始拟合轮廓</span>
              </label>
              <label class="legend-item">
                <input v-model="showOffsetContour" type="checkbox" />
                <span class="swatch swatch-offset"></span>
                <span>
                  外扩轮廓{{
                    contourResult?.offset_contour ? ` (+${contourResult.offset_mm} mm)` : ""
                  }}
                </span>
              </label>
              <label class="legend-item">
                <input v-model="showBbox" type="checkbox" />
                <span>包围盒</span>
              </label>
              <label class="legend-item">
                <input v-model="editNodesMode" type="checkbox" />
                <span>拖动节点</span>
              </label>
              <label v-if="layerPlan" class="legend-item">
                <input v-model="showLayerPreview" type="checkbox" />
                <span class="swatch swatch-layer"></span>
                <span>分层轮廓 ({{ activeLayerSlice?.layer_code ?? "L1" }})</span>
              </label>
              <label v-if="layerPlan && totalSupportBlockCount > 0" class="legend-item">
                <input v-model="showSupportBlocks" type="checkbox" />
                <span class="swatch swatch-support"></span>
                <span>支撑块 SUPPORT ({{ activeLayerSupportBlocks.length }})</span>
              </label>
            </div>

            <div class="hud-coords">
              <span v-if="isUsingRectifiedPhoto" class="coord-rectified">正射校正图</span>
              <span v-if="photoFilename">{{ photoFilename }} ({{ photoWidthPx }}×{{ photoHeightPx }} px)</span>
              <span v-if="cursorMm" class="coord-mm">
                X {{ cursorMm[0].toFixed(2) }} mm · Y {{ cursorMm[1].toFixed(2) }} mm
              </span>
              <span v-else-if="cursorImgPx">
                X {{ cursorImgPx[0].toFixed(0) }} px · Y {{ cursorImgPx[1].toFixed(0) }} px
              </span>
            </div>
          </div>
        </template>
      </div>
    </section>

    <!-- Right Scrollable Parameter Inspector (always side-by-side with Photo Canvas) -->
    <aside class="photo-inspector">
      <div v-if="errorMessage" class="alert-err">
        {{ errorMessage }}
      </div>

      <!-- Step 1: ArUco Auto Calibration & Manual Fallback -->
      <section class="capture-panel">
        <div class="panel-header">
          <h3>1. 标定与透视校正（mm）</h3>
          <span v-if="autoCalibratingBusy" class="pill-neutral">检测中…</span>
          <span v-else-if="isCalibrated && isArucoMode" class="pill-ok">已校正</span>
          <span v-else-if="isCalibrated" class="pill-ok">手动已标定</span>
          <span v-else-if="autoCalibrationFailed" class="pill-err">识别失败</span>
          <span v-else class="pill-warn">待标定</span>
        </div>
        <p class="capture-lead">先把照片校正到真实尺寸，后面的轮廓才按毫米计算。</p>

        <!-- Printable ArUco Calibration Board PDF generator -->
        <div class="board-pdf-box">
          <div class="board-pdf-title">可打印自动标定板 PDF（四角定位码）</div>
          <div class="btn-row">
            <ActionButton
              type="button"
              class="btn btn-subtle"
              :loading="generatingBoardPdf"
              loading-text="生成中…"
              @click="handleGenerateBoardPdf('A4')"
            >
              生成 A4 标定板
            </ActionButton>
            <ActionButton
              type="button"
              class="btn btn-subtle"
              :loading="generatingBoardPdf"
              loading-text="生成中…"
              @click="handleGenerateBoardPdf('A3')"
            >
              生成 A3 标定板
            </ActionButton>
          </div>
          <p v-if="boardPdfError" class="hint-line text-err">PDF 生成失败：{{ boardPdfError }}</p>
          <div v-else-if="lastBoardPdfResult" class="board-pdf-saved">
            <div>
              已保存 {{ lastBoardPdfResult.paper_size }} 标定板（中心距
              {{ lastBoardPdfResult.marker_center_dx_mm.toFixed(0) }} ×
              {{ lastBoardPdfResult.marker_center_dy_mm.toFixed(0) }} mm）
            </div>
            <div class="board-pdf-path" :title="lastBoardPdfResult.file_path">
              {{ lastBoardPdfResult.file_path }}
            </div>
            <div class="hint-line">请按 100% 实际大小打印，打完用钢尺实测 100 mm 校验尺。</div>
          </div>
        </div>

        <!-- Calibration mode: whole board, standalone pads, or manual two-point -->
        <div class="segmented" role="group" aria-label="标定方式">
          <button
            type="button"
            :class="['seg-btn', { active: calibrationMode === 'auto' }]"
            :disabled="autoCalibratingBusy || calibratingBusy"
            @click="switchCalibrationMode('auto')"
          >
            整板标定
          </button>
          <button
            type="button"
            :class="['seg-btn', { active: calibrationMode === 'marker_pads' }]"
            :disabled="autoCalibratingBusy || calibratingBusy"
            @click="switchCalibrationMode('marker_pads')"
          >
            标记板
          </button>
          <button
            type="button"
            :class="['seg-btn', { active: calibrationMode === 'manual' }]"
            :disabled="autoCalibratingBusy || calibratingBusy"
            @click="switchCalibrationMode('manual')"
          >
            手动两点
          </button>
        </div>

        <!-- ArUco calibration controls (whole board or four standalone pads) -->
        <template v-if="isArucoMode">
          <div v-if="calibrationMode === 'auto'" class="segmented" role="group" aria-label="标定板尺寸预设">
            <button
              type="button"
              :class="['seg-btn', { active: boardPreset === 'A4' }]"
              :disabled="autoCalibratingBusy"
              @click="selectBoardPreset('A4')"
            >
              A4 (240×150)
            </button>
            <button
              type="button"
              :class="['seg-btn', { active: boardPreset === 'A3' }]"
              :disabled="autoCalibratingBusy"
              @click="selectBoardPreset('A3')"
            >
              A3 (340×220)
            </button>
            <button
              type="button"
              :class="['seg-btn', { active: boardPreset === 'custom' }]"
              :disabled="autoCalibratingBusy"
              @click="selectBoardPreset('custom')"
            >
              自定义
            </button>
          </div>

          <template v-if="calibrationMode === 'marker_pads'">
            <p class="hint-line">
              四块独立标记板放在器物四角外。选背景垫预设即带入中心距，不必再填实测值；也可改水平/垂直中心距。
            </p>
            <div class="segmented segmented-2" role="group" aria-label="标记板边长">
              <button
                type="button"
                :class="['seg-btn', { active: markerPadSizeMm === 40 }]"
                :disabled="autoCalibratingBusy"
                @click="selectMarkerPadSize(40)"
              >
                小号 40 mm
              </button>
              <button
                type="button"
                :class="['seg-btn', { active: markerPadSizeMm === 80 }]"
                :disabled="autoCalibratingBusy"
                @click="selectMarkerPadSize(80)"
              >
                大号 80 mm
              </button>
            </div>
            <label class="field-label" for="mat-preset">背景垫预设</label>
            <select
              id="mat-preset"
              class="select-input"
              :value="selectedPresetId ?? ''"
              :disabled="autoCalibratingBusy || presetBusy"
              @change="onPresetSelectElement"
            >
              <option value="">不使用预设，手工输入中心距</option>
              <option v-for="preset in calibrationPresets" :key="preset.id" :value="String(preset.id)">
                {{ preset.name }} · {{ preset.marker_center_dx_mm.toFixed(0) }}×{{
                  preset.marker_center_dy_mm.toFixed(0)
                }}
                mm
              </option>
            </select>
            <p v-if="selectedCalibrationPreset" class="hint-line">
              {{ selectedCalibrationPreset.mat_spec || "未填垫子规格" }}
              <template v-if="selectedCalibrationPreset.notes"> · {{ selectedCalibrationPreset.notes }}</template>
            </p>
            <div class="btn-row">
              <button type="button" class="btn btn-subtle" :disabled="presetBusy" @click="beginCreatePreset">
                新增预设
              </button>
              <button
                type="button"
                class="btn btn-subtle"
                :disabled="presetBusy || !selectedCalibrationPreset"
                @click="beginEditPreset"
              >
                修改
              </button>
              <button
                type="button"
                class="btn btn-subtle"
                :disabled="presetBusy || !selectedCalibrationPreset"
                @click="deleteSelectedPreset"
              >
                删除
              </button>
            </div>
            <div v-if="presetEditorOpen" class="preset-editor">
              <label class="field-label" for="preset-name">预设名称</label>
              <input id="preset-name" v-model="presetDraft.name" class="select-input" type="text" maxlength="80" />
              <label class="field-label" for="preset-spec">垫子规格</label>
              <input
                id="preset-spec"
                v-model="presetDraft.mat_spec"
                class="select-input"
                type="text"
                maxlength="120"
                placeholder="例如 750×550 mm 哑光灰背景垫"
              />
              <div class="spacing-grid">
                <div class="spacing-field">
                  <label class="field-label" for="preset-size">标记边长</label>
                  <select id="preset-size" v-model.number="presetDraft.marker_size_mm" class="select-input">
                    <option :value="40">40 mm</option>
                    <option :value="80">80 mm</option>
                  </select>
                </div>
                <div class="spacing-field">
                  <label class="field-label" for="preset-notes">备注</label>
                  <input id="preset-notes" v-model="presetDraft.notes" class="select-input" type="text" maxlength="200" />
                </div>
              </div>
              <div class="spacing-grid">
                <div class="spacing-field">
                  <label class="field-label" for="preset-dx">水平中心距</label>
                  <div class="unit-input unit-input-sm">
                    <input id="preset-dx" v-model.number="presetDraft.marker_center_dx_mm" type="number" min="10" step="1" />
                    <span class="unit-suffix">mm</span>
                  </div>
                </div>
                <div class="spacing-field">
                  <label class="field-label" for="preset-dy">垂直中心距</label>
                  <div class="unit-input unit-input-sm">
                    <input id="preset-dy" v-model.number="presetDraft.marker_center_dy_mm" type="number" min="10" step="1" />
                    <span class="unit-suffix">mm</span>
                  </div>
                </div>
              </div>
              <div class="btn-row">
                <ActionButton type="button" class="btn btn-primary" :loading="presetBusy" @click="savePresetDraft">
                  保存预设
                </ActionButton>
                <button type="button" class="btn btn-subtle" :disabled="presetBusy" @click="presetEditorOpen = false">
                  取消
                </button>
              </div>
            </div>
            <p v-if="presetError" class="hint-line text-err">{{ presetError }}</p>
            <div class="btn-row">
              <ActionButton
                type="button"
                class="btn btn-subtle"
                :loading="generatingPadsPdf"
                loading-text="生成中…"
                @click="handleGenerateMarkerPadsPdf(40)"
              >
                导出 40 mm 标记板
              </ActionButton>
              <ActionButton
                type="button"
                class="btn btn-subtle"
                :loading="generatingPadsPdf"
                loading-text="生成中…"
                @click="handleGenerateMarkerPadsPdf(80)"
              >
                导出 80 mm 标记板
              </ActionButton>
            </div>
            <p v-if="padsPdfError" class="hint-line text-err">标记板 PDF 失败：{{ padsPdfError }}</p>
            <div v-else-if="lastPadsPdfResult" class="board-pdf-saved">
              <div>已保存 {{ lastPadsPdfResult.spec_label }}</div>
              <div class="board-pdf-path" :title="lastPadsPdfResult.file_path">
                {{ lastPadsPdfResult.file_path }}
              </div>
              <div class="hint-line">请按 100% 实际大小打印，打完用钢尺实测 100 mm 校验尺与标记黑框。</div>
            </div>
          </template>

          <div class="spacing-grid">
            <div class="spacing-field">
              <label class="field-label" for="marker-dx-mm">水平中心距</label>
              <div class="unit-input unit-input-sm">
                <input
                  id="marker-dx-mm"
                  v-model.number="markerCenterDxMm"
                  type="number"
                  min="10"
                  step="1"
                  :disabled="autoCalibratingBusy"
                  @input="onMarkerSpacingInput"
                  @blur="onMarkerSpacingCommit"
                  @keydown.enter="onMarkerSpacingCommit"
                />
                <span class="unit-suffix">mm</span>
              </div>
            </div>
            <div class="spacing-field">
              <label class="field-label" for="marker-dy-mm">垂直中心距</label>
              <div class="unit-input unit-input-sm">
                <input
                  id="marker-dy-mm"
                  v-model.number="markerCenterDyMm"
                  type="number"
                  min="10"
                  step="1"
                  :disabled="autoCalibratingBusy"
                  @input="onMarkerSpacingInput"
                  @blur="onMarkerSpacingCommit"
                  @keydown.enter="onMarkerSpacingCommit"
                />
                <span class="unit-suffix">mm</span>
              </div>
            </div>
          </div>

          <ActionButton
            type="button"
            class="btn btn-full btn-accent-outline"
            :loading="autoCalibratingBusy"
            :disabled="origPhotoWidthPx <= 0"
            loading-text="正在识别并正射校正…"
            @click="runAutoCalibrationAndExtract"
          >
            自动检测四角并透视校正
          </ActionButton>

          <!-- Photo Quality Alert / Failure Box -->
          <div
            v-if="autoCalibrationFailed || hasQualityWarning"
            :class="['quality-alert', autoCalibrationFailed ? 'quality-alert-err' : 'quality-alert-warn']"
          >
            <div class="quality-alert-title">
            {{
              autoCalibrationFailed
                ? "标定失败 · 请按缺失标记重拍，或切回手动标定"
                : "拍摄质量告警 · 建议重拍以保证精度"
            }}
            </div>
            <p
              v-if="
                autoCalibrationFailed &&
                calibrationParams?.failure_reason &&
                !qualityIssues.some((i) => i.code === 'missing_markers')
              "
              class="quality-alert-reason"
            >
              {{ calibrationParams.failure_reason }}
            </p>
            <ul v-if="markerGuidance.length > 0 || nonMarkerQualityIssues.length > 0" class="quality-issue-list">
              <li v-for="guide in markerGuidance" :key="`marker-${guide.marker_id}`">
                {{ guide.message }}
              </li>
              <li v-for="issue in nonMarkerQualityIssues" :key="issue.code">
                <strong>[{{ issue.label }}]</strong> {{ issue.message }}
              </li>
            </ul>
            <p v-if="retakeTips.length > 0" class="hint-line">重拍建议：{{ retakeTips.join("；") }}</p>
            <div v-if="autoCalibrationFailed" class="btn-row">
              <button
                type="button"
                class="btn btn-primary"
                @click="switchCalibrationMode('manual')"
              >
                切回手动两点标定
              </button>
              <button
                type="button"
                class="btn btn-subtle"
                :disabled="autoCalibratingBusy"
                @click="runAutoCalibrationAndExtract"
              >
                重新检测
              </button>
            </div>
          </div>

          <!-- Quality Check Breakdown -->
          <div v-if="qualityReport" class="kv-grid quality-grid">
            <div class="kv-item">
              <span class="kv-label">清晰度（拉普拉斯方差）</span>
              <span :class="['kv-val', qualityReport.blur.passed ? 'text-ok' : 'text-err']">
                {{ qualityReport.blur.passed ? "合格" : "过糊" }}
                ({{ qualityReport.blur.laplacian_var.toFixed(1) }} / ≥{{ qualityReport.blur.threshold }})
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">防反光（过曝像素占比）</span>
              <span :class="['kv-val', qualityReport.glare.passed ? 'text-ok' : 'text-err']">
                {{ qualityReport.glare.passed ? "合格" : "强反光" }}
                ({{ (qualityReport.glare.overexposed_ratio * 100).toFixed(1) }}% / ≤{{
                  (qualityReport.glare.threshold * 100).toFixed(0)
                }}%)
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">标记完整度（ID 0/1/2/3）</span>
              <span :class="['kv-val', qualityReport.markers.passed ? 'text-ok' : 'text-err']">
                {{ qualityReport.markers.passed ? "完整" : "缺角" }}
                ({{ qualityReport.markers.detected_count }}/{{ qualityReport.markers.required_count }})
              </span>
            </div>
          </div>

          <!-- Auto Calibration Readout -->
          <div class="kv-grid">
            <div class="kv-item">
              <span class="kv-label">标定方式</span>
              <span class="kv-val kv-strong">{{ calibrationMethodShort }}</span>
            </div>
            <div class="kv-item">
              <span class="kv-label">标记中心距</span>
              <span class="kv-val">
                {{ markerCenterDxMm.toFixed(1) }} × {{ markerCenterDyMm.toFixed(1) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">正射校正图</span>
              <span class="kv-val">
                {{
                  isUsingRectifiedPhoto
                    ? `${rectifiedWidthPx} × ${rectifiedHeightPx} px`
                    : "未生成"
                }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">换算比例 (px/mm)</span>
              <span class="kv-val kv-strong">
                {{ pxPerMm !== null ? `${pxPerMm.toFixed(4)} px/mm` : "未标定" }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">单像素尺寸</span>
              <span class="kv-val">
                {{ mmPerPx !== null ? `${mmPerPx.toFixed(4)} mm/px` : "—" }}
              </span>
            </div>
            <div v-if="calibrationParams?.preset_name" class="kv-item">
              <span class="kv-label">背景垫预设</span>
              <span class="kv-val">{{ calibrationParams.preset_name }}</span>
            </div>
            <div v-if="calibrationParams?.mat_spec" class="kv-item">
              <span class="kv-label">垫子规格</span>
              <span class="kv-val">{{ calibrationParams.mat_spec }}</span>
            </div>
            <p v-if="calibrationParams?.scale_check?.warning" class="hint-line text-err">
              {{ calibrationParams.scale_check.message }}
            </p>
            <div
              v-if="calibrationParams?.reprojection_error_px !== null && calibrationParams?.reprojection_error_px !== undefined"
              class="kv-item"
            >
              <span class="kv-label">四角重投影误差</span>
              <span class="kv-val">
                {{ calibrationParams.reprojection_error_px.toFixed(4) }} px
              </span>
            </div>
          </div>
        </template>

        <!-- Manual two-point fallback calibration controls (unchanged behavior) -->
        <template v-else>
          <div class="btn-row">
            <button
              type="button"
              class="btn"
              :class="calibratingMode ? 'btn-primary' : 'btn-subtle'"
              :disabled="!hasPhoto"
              @click="calibratingMode = !calibratingMode"
            >
              {{ calibratingMode ? "退出点选模式" : "点选标定尺端点" }}
            </button>
            <button
              type="button"
              class="btn btn-subtle"
              :disabled="!p1Px && !p2Px"
              @click="clearCalibrationPoints"
            >
              清除端点
            </button>
          </div>

          <div class="field-row">
            <label class="field-label" for="cal-length-mm">标定尺实际长度</label>
            <div class="unit-input">
              <input
                id="cal-length-mm"
                v-model.number="calibrationLengthMm"
                type="number"
                min="0.1"
                step="1"
                :disabled="!hasPhoto"
                @input="onCalibrationLengthInput"
                @blur="onCalibrationLengthCommit"
                @keydown.enter="onCalibrationLengthCommit"
              />
              <span class="unit-suffix">mm</span>
            </div>
          </div>

          <ActionButton
            type="button"
            class="btn btn-full btn-accent-outline"
            :loading="calibratingBusy"
            :disabled="!p1Px || !p2Px || calibrationLengthMm <= 0"
            loading-text="计算中…"
            @click="runCalibrationAndExtract"
          >
            计算换算比例并提取轮廓
          </ActionButton>

          <div class="kv-grid">
            <div class="kv-item">
              <span class="kv-label">标定像素距离</span>
              <span class="kv-val">
                {{ calibrationPixelDist !== null ? `${calibrationPixelDist.toFixed(2)} px` : "—" }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">换算比例 (px/mm)</span>
              <span class="kv-val kv-strong">
                {{ pxPerMm !== null ? `${pxPerMm.toFixed(4)} px/mm` : "未标定" }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">单像素尺寸</span>
              <span class="kv-val">
                {{ mmPerPx !== null ? `${mmPerPx.toFixed(4)} mm/px` : "—" }}
              </span>
            </div>
          </div>
        </template>

        <div class="height-comp-box">
          <div class="panel-header">
            <h3>高度补偿（俯视透视）</h3>
            <span v-if="heightCompEnabled && heightCompPreview?.warning" class="pill-warn">距离偏近</span>
            <span v-else-if="contourResult?.height_compensation?.enabled" class="pill-ok">已修正</span>
          </div>
          <label class="legend-item">
            <input
              v-model="heightCompEnabled"
              type="checkbox"
              @change="onHeightCompensationChanged"
            />
            <span>按器物高度修正俯视轮廓尺寸</span>
          </label>
          <div class="spacing-grid">
            <div class="spacing-field">
              <label class="field-label" for="comp-height-mm">器物高度 H</label>
              <div class="unit-input unit-input-sm">
                <input
                  id="comp-height-mm"
                  v-model.number="artifactHeightMm"
                  type="number"
                  min="0"
                  step="1"
                  @change="onArtifactHeightCommit"
                />
                <span class="unit-suffix">mm</span>
              </div>
            </div>
            <div class="spacing-field">
              <label class="field-label" for="comp-distance-mm">拍摄距离 D</label>
              <div class="unit-input unit-input-sm">
                <input
                  id="comp-distance-mm"
                  v-model.number="shootingDistanceMm"
                  type="number"
                  min="1"
                  step="10"
                  @change="onHeightCompensationChanged"
                />
                <span class="unit-suffix">mm</span>
              </div>
            </div>
          </div>
          <div class="btn-row shoot-gears" role="group" aria-label="拍摄高度档">
            <button
              v-for="gear in SHOOTING_DISTANCE_PRESETS"
              :key="gear.code"
              type="button"
              :class="['btn', 'btn-subtle', { 'btn-active': Math.abs(Number(shootingDistanceMm) - gear.distanceMm) < 0.5 }]"
              @click="selectShootingDistance(gear.distanceMm)"
            >
              {{ gear.label }}
            </button>
          </div>
          <p v-if="heightCompPreview" class="formula-line">{{ heightCompPreview.expression }}</p>
          <p v-if="heightCompPreview" class="hint-line">{{ heightCompPreview.explanation }}</p>
          <p v-if="heightCompPreview?.warningMessage" class="hint-line text-err">
            {{ heightCompPreview.warningMessage }}
          </p>
          <div v-if="contourResult?.height_compensation" class="kv-grid">
            <div class="kv-item">
              <span class="kv-label">修正前包围盒</span>
              <span class="kv-val">
                <template v-if="contourResult.height_compensation.raw_bbox_mm">
                  {{ contourResult.height_compensation.raw_bbox_mm.width_mm.toFixed(2) }} ×
                  {{ contourResult.height_compensation.raw_bbox_mm.height_mm.toFixed(2) }} mm
                </template>
                <template v-else>—</template>
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">修正后包围盒</span>
              <span class="kv-val kv-strong">
                <template v-if="contourResult.height_compensation.compensated_bbox_mm">
                  {{ contourResult.height_compensation.compensated_bbox_mm.width_mm.toFixed(2) }} ×
                  {{ contourResult.height_compensation.compensated_bbox_mm.height_mm.toFixed(2) }} mm
                </template>
                <template v-else>—</template>
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">修正比例 k</span>
              <span class="kv-val kv-strong">
                {{ contourResult.height_compensation.compensation_factor.toFixed(4) }}
                （{{ contourResult.height_compensation.size_reduction_pct.toFixed(2) }}%）
              </span>
            </div>
          </div>
          <p v-if="contourResult?.height_compensation" class="formula-line">
            {{ contourResult.height_compensation.formula_expression }}
          </p>
        </div>
      </section>

      <!-- Step 2: OpenCV Background Segmentation -->
      <section class="capture-panel">
        <div class="panel-header">
          <h3>2. 背景分割（OpenCV）</h3>
          <span v-if="extracting" class="pill-neutral">计算中…</span>
          <span v-else-if="contourResult" class="pill-ok">已分割</span>
          <span v-else-if="hasPhoto" class="pill-warn">待分割</span>
          <span v-else class="pill-warn">还没有照片</span>
        </div>
        <p class="capture-lead">把器物从背景里分出来，得到外轮廓。</p>

        <div class="segmented" role="group" aria-label="前景明暗模式">
          <button
            type="button"
            :class="['seg-btn', { active: foregroundMode === 'auto' }]"
            :disabled="!hasPhoto"
            @click="selectForegroundMode('auto')"
          >
            自动
          </button>
          <button
            type="button"
            :class="['seg-btn', { active: foregroundMode === 'dark' }]"
            :disabled="!hasPhoto"
            @click="selectForegroundMode('dark')"
          >
            暗主体
          </button>
          <button
            type="button"
            :class="['seg-btn', { active: foregroundMode === 'light' }]"
            :disabled="!hasPhoto"
            @click="selectForegroundMode('light')"
          >
            亮主体
          </button>
        </div>

        <p v-if="contourResult && foregroundMode === 'auto'" class="hint-line">
          自动识别极性：{{
            contourResult.resolved_foreground_mode === "dark" ? "暗主体 / 亮背景" : "亮主体 / 暗背景"
          }}（闭运算补缺口 · 仅最大外轮廓填洞）
        </p>

        <div class="slider-header">
          <label class="field-label" for="threshold-slider">分割阈值</label>
          <div class="slider-actions">
            <input
              v-model.number="thresholdValue"
              type="number"
              min="0"
              max="255"
              step="1"
              class="mini-number"
              :disabled="!hasPhoto"
              @input="onNumberInput('threshold')"
              @blur="onSliderCommit('threshold')"
              @keydown.enter="onSliderCommit('threshold')"
            />
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              :disabled="!hasPhoto"
              @click="applyOtsuThreshold"
            >
              自动识别阈值
            </button>
          </div>
        </div>
        <input
          id="threshold-slider"
          v-model.number="thresholdValue"
          type="range"
          min="0"
          max="255"
          step="1"
          class="range-input"
          :disabled="!hasPhoto"
          @input="onSliderInput('threshold')"
          @change="onSliderCommit('threshold')"
        />
      </section>

      <!-- Step 3: Quantitative Outward Offset & Spline Fitting -->
      <section class="capture-panel">
        <div class="panel-header">
          <h3>3. 外扩间隙、拟合与节点修正</h3>
          <span v-if="contourResult?.offset_contour" class="pill-ok">已外扩</span>
          <span v-else-if="contourResult" class="pill-warn">待外扩</span>
          <span v-else class="pill-warn">还没有轮廓</span>
        </div>
        <p class="capture-lead">在轮廓外留出间隙，并按需要修正节点。</p>

        <div class="slider-header">
          <label class="field-label" for="offset-input">外扩间隙</label>
          <div class="unit-input unit-input-sm">
            <input
              id="offset-input"
              v-model.number="offsetMm"
              type="number"
              min="0"
              max="100"
              step="0.5"
              :disabled="!hasPhoto"
              @input="onNumberInput('offset')"
              @blur="onSliderCommit('offset')"
              @keydown.enter="onSliderCommit('offset')"
            />
            <span class="unit-suffix">mm</span>
          </div>
        </div>
        <input
          v-model.number="offsetMm"
          type="range"
          min="0"
          max="30"
          step="0.5"
          class="range-input"
          :disabled="!hasPhoto"
          @input="onSliderInput('offset')"
          @change="onSliderCommit('offset')"
        />
        <div class="chip-row">
          <button
            v-for="preset in [0, 2, 5, 10]"
            :key="preset"
            type="button"
            class="chip-btn"
            :class="{ active: offsetMm === preset }"
            :disabled="!hasPhoto"
            @click="setOffsetPreset(preset)"
          >
            +{{ preset }} mm
          </button>
        </div>

        <div class="divider"></div>

        <div class="slider-header">
          <label class="field-label" for="tolerance-input">简化 / 样条容差</label>
          <div class="unit-input unit-input-sm">
            <input
              id="tolerance-input"
              v-model.number="toleranceMm"
              type="number"
              min="0.05"
              max="5"
              step="0.05"
              :disabled="!hasPhoto"
              @input="onNumberInput('tolerance')"
              @blur="onSliderCommit('tolerance')"
              @keydown.enter="onSliderCommit('tolerance')"
            />
            <span class="unit-suffix">mm</span>
          </div>
        </div>
        <input
          v-model.number="toleranceMm"
          type="range"
          min="0.05"
          max="2.5"
          step="0.05"
          class="range-input"
          :disabled="!hasPhoto"
          @input="onSliderInput('tolerance')"
          @change="onSliderCommit('tolerance')"
        />

        <div class="divider"></div>

        <div class="node-edit-block">
          <label class="checkbox-row">
            <input v-model="editNodesMode" type="checkbox" :disabled="!contourResult" />
            <span>允许拖动轮廓节点修正（双击可删点）</span>
          </label>
          <div class="node-action-row">
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              :disabled="!canUndoNode || extracting"
              title="撤销一步节点操作 (⌘Z)"
              @click="undoNodeEdit"
            >
              撤销 ⌘Z
            </button>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              :disabled="!canRedoNode || extracting"
              title="重做一步节点操作 (⇧⌘Z)"
              @click="redoNodeEdit"
            >
              重做 ⇧⌘Z
            </button>
            <button
              v-if="isManualEdited"
              type="button"
              class="btn btn-xs btn-subtle"
              :disabled="extracting"
              @click="resetManualEdits"
            >
              重置手动修正
            </button>
          </div>
        </div>
      </section>

      <!-- Step 4: Measurements in mm -->
      <section class="capture-panel">
        <div class="panel-header">
          <h3>4. 轮廓测量（mm）</h3>
          <span v-if="contourResult?.is_manual_edited" class="pill-manual">已手动修正</span>
          <span v-else-if="contourResult?.is_preview" class="pill-warn">预览 1200px</span>
          <span v-else-if="contourResult" class="pill-ok">原图精度</span>
        </div>
        <p class="capture-lead">查看校正后的长宽、面积和轮廓精度。</p>

        <div class="measurement-mode-row">
          <span class="kv-label">当前标定方式</span>
          <span
            :class="[
              'pill-mode',
              calibrationMode === 'manual' ? 'pill-mode-manual' : 'pill-mode-auto',
            ]"
          >
            {{ calibrationMethodLabel }}
          </span>
        </div>

        <div v-if="!contourResult" class="empty-metrics">
          导入照片后将自动识别四角定位码并校正尺寸，也可切回手动两点标定，以提取轮廓并计算外廓尺寸（mm）。
        </div>

        <div v-else class="metrics-stack">
          <div class="metric-card metric-base">
            <div class="metric-title">
              <span class="swatch swatch-base"></span>
              <span>{{ contourResult.is_manual_edited ? "手动修正轮廓" : "原始拟合轮廓" }}</span>
            </div>
            <div class="metric-primary">
              {{ contourResult.base_contour.bbox_mm.width_mm.toFixed(2) }} ×
              {{ contourResult.base_contour.bbox_mm.height_mm.toFixed(2) }} mm
            </div>
            <div class="metric-sub">
              <span>
                {{
                  contourResult.height_compensation?.enabled
                    ? "修正后包围盒（宽 × 高）"
                    : "包围盒（宽 × 高）"
                }}
              </span>
            </div>
            <div v-if="contourResult.height_compensation?.raw_bbox_mm" class="metric-delta">
              修正前 {{ contourResult.height_compensation.raw_bbox_mm.width_mm.toFixed(2) }} ×
              {{ contourResult.height_compensation.raw_bbox_mm.height_mm.toFixed(2) }} mm · 比例
              k={{ contourResult.height_compensation.compensation_factor.toFixed(4) }}
            </div>
            <div class="metric-meta">
              <span v-if="contourResult.is_manual_edited">
                手动节点：{{ contourResult.base_contour.simplified_point_count }} 个（已随项目保存）
              </span>
              <span v-else>
                点压缩：{{ contourResult.base_contour.raw_point_count }} →
                {{ contourResult.base_contour.simplified_point_count }} 节点
              </span>
              <span
                v-if="!contourResult.is_manual_edited"
                :class="
                  contourResult.base_contour.max_error_mm <= contourResult.tolerance_mm
                    ? 'text-ok'
                    : 'text-err'
                "
              >
                最大误差 {{ contourResult.base_contour.max_error_mm.toFixed(3) }} mm
              </span>
            </div>
          </div>

          <!-- Six core geometric & scale measurements -->
          <div class="kv-grid metric-kv-grid">
            <div class="kv-item">
              <span class="kv-label">轮廓面积</span>
              <span class="kv-val kv-strong">
                {{ contourResult.base_contour.area_mm2.toFixed(2) }} mm²
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">轮廓周长</span>
              <span class="kv-val kv-strong">
                {{ contourResult.base_contour.perimeter_mm.toFixed(2) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">最小外接矩形</span>
              <span class="kv-val kv-strong">
                {{ contourResult.base_contour.obb_mm.length_mm.toFixed(2) }} ×
                {{ contourResult.base_contour.obb_mm.width_mm.toFixed(2) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">当前间隙</span>
              <span class="kv-val kv-strong">
                {{ contourResult.offset_mm.toFixed(2) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">外扩后包围盒</span>
              <span class="kv-val kv-strong">
                <template v-if="contourResult.offset_contour">
                  {{ contourResult.offset_contour.bbox_mm.width_mm.toFixed(2) }} ×
                  {{ contourResult.offset_contour.bbox_mm.height_mm.toFixed(2) }} mm
                </template>
                <template v-else>
                  {{ contourResult.base_contour.bbox_mm.width_mm.toFixed(2) }} ×
                  {{ contourResult.base_contour.bbox_mm.height_mm.toFixed(2) }} mm（无外扩）
                </template>
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">标定方式</span>
              <span class="kv-val kv-strong">
                {{
                  calibrationMode === "manual"
                    ? "手动两点标定"
                    : `${calibrationMethodShort} (${markerCenterDxMm.toFixed(0)}×${markerCenterDyMm.toFixed(0)} mm)`
                }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">标定比例</span>
              <span class="kv-val kv-strong">
                {{ contourResult.px_per_mm.toFixed(4) }} px/mm
              </span>
            </div>
          </div>

          <div v-if="contourResult.offset_contour" class="metric-card metric-offset">
            <div class="metric-title">
              <span class="swatch swatch-offset"></span>
              <span>外扩轮廓（+{{ contourResult.offset_mm.toFixed(2) }} mm）</span>
            </div>
            <div class="metric-primary">
              {{ contourResult.offset_contour.bbox_mm.width_mm.toFixed(2) }} ×
              {{ contourResult.offset_contour.bbox_mm.height_mm.toFixed(2) }} mm
            </div>
            <div v-if="offsetDeltaMm" class="metric-delta">
              相对原始增量：Δ宽 +{{ offsetDeltaMm.dw.toFixed(2) }} mm · Δ高 +{{
                offsetDeltaMm.dh.toFixed(2)
              }}
              mm
            </div>
            <div class="metric-meta">
              <span>样条节点：{{ contourResult.offset_contour.simplified_point_count }}</span>
              <span
                :class="
                  contourResult.offset_contour.max_error_mm <= contourResult.tolerance_mm
                    ? 'text-ok'
                    : 'text-err'
                "
              >
                最大误差 {{ contourResult.offset_contour.max_error_mm.toFixed(3) }} mm
              </span>
            </div>
          </div>
        </div>
      </section>

      <!-- Step 5: Layered Liner Design (mm) -->
      <CaptureLayerPlanCard
        v-if="captureMode === 'photo'"
        title="5. 分层内衬方案（mm）"
        subtitle="按器物高度和板厚生成分层，生成后可再逐层调整。"
        :materials="materials"
        :selected-material="selectedMaterial"
        :is-selected-material-unfinalized="isSelectedMaterialUnfinalized"
        :artifact-height-mm="artifactHeightMm"
        :sheet-thickness-mm="sheetThicknessMm"
        :available-thickness-specs-mm="availableThicknessSpecsMm"
        :predicted-layer-summary="predictedLayerSummary"
        :use-profile-for-layers="useProfileForLayers"
        :has-any-profile-view-contour="hasAnyProfileViewContour"
        :extracting-profile="extractingProfile"
        :profile-result="profileResult"
        :profile-error="profileError"
        :front-view-status-text="frontViewStatusText"
        :side-view-status-text="sideViewStatusText"
        :visual-hull-tab-status-text="visualHullTabStatusText"
        :is-scan-slice-plan="isScanSlicePlan"
        :generating-layers="generatingLayers"
        :can-generate-layers="canGenerateLayers"
        :is-layer-plan-stale="isLayerPlanStale"
        :layer-error="layerError"
        :is-task-locked="isTaskLocked"
        :layer-plan="layerPlan"
        :active-layer-slice="activeLayerSlice"
        :layer-draft-values="layerDraftValues"
        :active-layer-support-blocks="activeLayerSupportBlocks"
        :selected-support-id="selectedSupportId"
        :no-pressure-zones="noPressureZones"
        :selected-no-pressure-zone-id="selectedNoPressureZoneId"
        :no-pressure-draw-mode="noPressureDrawMode"
        :no-pressure-redraw-zone-id="noPressureRedrawZoneId"
        :no-pressure-draft-poly-point-count="noPressureDraftPointsMm.length"
        :is-no-pressure-zones-stale="isNoPressureZonesStale"
        :can-draw-no-pressure-zone="canDrawNoPressureZone"
        :show-no-pressure-panel="captureMode === 'photo' && !isScanSlicePlan"
        @material-change="handleMaterialChange"
        @update:artifact-height-mm="(v) => (artifactHeightMm = v)"
        @artifact-height-commit="onArtifactHeightCommit"
        @update:sheet-thickness-mm="(v) => (sheetThicknessMm = v)"
        @select-thickness-spec="selectSheetThicknessSpec"
        @schedule-auto-save="scheduleAutoSave"
        @update:use-profile-for-layers="(v) => (useProfileForLayers = v)"
        @switch-view="(v) => (activeView = v)"
        @apply-measured-height="applyMeasuredHeightFromProfile"
        @generate-layers="runGenerateLayerPlan"
        @reset-layers="resetLayersToDefaultOffset"
        @select-layer="(idx) => (selectedLayerIndex = idx)"
        @layer-draft-input="handleLayerDraftInput"
        @layer-draft-commit="handleLayerDraftCommit"
        @add-support-block="addSupportBlock"
        @select-support="(id) => (selectedSupportId = id)"
        @remove-support-block="removeSupportBlock"
        @update-support-field="handleSupportFieldUpdate"
        @add-polygon-vertex="addPolygonSupportVertex"
        @start-draw-no-pressure="startDrawNoPressure"
        @finish-draw-no-pressure-polygon="finishDrawNoPressurePolygon"
        @cancel-draw-no-pressure="cancelNoPressureDrawing"
        @select-no-pressure-zone="selectNoPressureZone"
        @remove-no-pressure-zone="removeNoPressureZone"
        @update-no-pressure-zone="updateNoPressureZone"
      />

      <!-- Step 6: Equipment Selection & 2D Sheet Nesting (mm) -->
      <CaptureNestingCard
        v-if="captureMode === 'photo'"
        title="6. 设备与整板排版（mm）"
        subtitle="选择加工设备与板材尺寸，自动排版并检查轮廓是否重叠。"
        :equipment-list="equipmentList"
        :selected-equipment="selectedEquipment"
        :selected-material="selectedMaterial"
        :bound-task="boundTask"
        :is-task-locked="isTaskLocked"
        :has-laser-epe-warning="hasLaserEpeWarning"
        :is-selected-equipment-cnc="isSelectedEquipmentCnc"
        :exceeds-equipment-max-thickness="exceedsEquipmentMaxThickness"
        :artifact-height-mm="artifactHeightMm"
        :sheet-thickness-mm="sheetThicknessMm"
        :sheet-length-mm="sheetLengthMm"
        :sheet-width-mm="sheetWidthMm"
        :sheet-margin-mm="sheetMarginMm"
        :sheet-part-gap-mm="sheetPartGapMm"
        :allow-nesting-rotation="allowNestingRotation"
        :forced-nesting-rotation-deg="forcedNestingRotationDeg"
        :layer-plan="layerPlan"
        :nesting-busy="nestingBusy"
        :can-run-nesting="canRunNesting"
        :nesting-error="nestingError"
        :nesting-result="nestingResult"
        :active-nested-sheet="activeNestedSheet"
        :exporting-nested-dxf="exportingNestedDxf"
        :last-nested-dxf-result="lastNestedDxfResult"
        :persist-remnant-nest="persistRemnantNest"
        @equipment-change="handleEquipmentChange"
        @update:sheet-length-mm="(v) => (sheetLengthMm = v)"
        @update:sheet-width-mm="(v) => (sheetWidthMm = v)"
        @update:sheet-margin-mm="(v) => (sheetMarginMm = v)"
        @update:sheet-part-gap-mm="(v) => (sheetPartGapMm = v)"
        @update:allow-nesting-rotation="(v) => { allowNestingRotation = v; onAllowRotationChange(); }"
        @schedule-auto-save="scheduleAutoSave"
        @apply-sheet-preset="({ lengthMm, widthMm }) => applySheetPreset(lengthMm, widthMm)"
        @fill-sheet-from-equipment="fillSheetSizeFromEquipment"
        @run-nesting="runNestingLayout"
        @adopt-scheme="adoptMaterialScheme"
        @select-sheet="(idx) => (activeSheetIndex = idx)"
        @export-nested-dxf="handleExportNestedDxf"
      />

      <!-- Step 7: DXF, Job Sheet PDF & Outsource Package ZIP Export (mm) -->
      <div v-if="captureMode === 'photo'" ref="exportPanelRef">
        <CaptureExportCard
          title="7. 导出 DXF / 作业单 / 外协包（mm）"
          subtitle="导出分层图纸、作业单和外协包，不用离开取型页。"
          :is-selected-material-unfinalized="isSelectedMaterialUnfinalized"
          :is-scan-slice-plan="isScanSlicePlan"
          :is-export-stale="isExportStale"
          :contour-result="contourResult"
          :layer-plan="layerPlan"
          :task-code="taskCode"
          :layer-export-mode="layerExportMode"
          :dxf-chord-tolerance-mm="DXF_CHORD_TOLERANCE_MM"
          :exporting-dxf="exportingDxf"
          :can-export-layered-dxf="canExportLayeredDxf"
          :can-export-dxf="canExportDxf"
          :export-error="exportError"
          :last-layered-export-result="lastLayeredExportResult"
          :last-export-result="lastExportResult"
          :copied-export-path="copiedExportPath"
          :generating-job-sheet="generatingJobSheet"
          :can-generate-job-sheet="canGenerateJobSheet"
          :job-sheet-error="jobSheetError"
          :last-job-sheet-result="lastJobSheetResult"
          :exporting-outsource-zip="exportingOutsourceZip"
          :can-export-outsource-zip="canExportOutsourceZip"
          :is-selected-equipment-cnc="isSelectedEquipmentCnc"
          :outsource-zip-error="outsourceZipError"
          :last-outsource-zip-result="lastOutsourceZipResult"
          @update:task-code="(v) => (taskCode = v)"
          @update:layer-export-mode="(m) => (layerExportMode = m)"
          @export-layered-dxf="handleExportLayeredDxf"
          @export-dxf="handleExportDxf"
          @copy-layered-path="copyLayeredExportPath"
          @copy-export-path="copyExportedPath"
          @generate-job-sheet="handleGenerateJobSheetPdf"
          @export-outsource-zip="handleExportOutsourceZip"
          @copy-text="copyTextToClipboard"
        />
      </div>
    </aside>
      </div>
    </section>
  </div>
</template>

<style scoped>
.capture-shell {
  display: flex;
  flex-direction: column;
  flex: 1;
  width: 100%;
  max-width: var(--page-max-width);
  min-height: 0;
  margin: 0 auto;
  overflow: hidden;
}
.capture-mode-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
  padding: 10px var(--space-5);
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}
.capture-mode-left {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  flex-wrap: wrap;
}
.capture-mode-bar {
  display: inline-grid;
  grid-template-columns: repeat(2, minmax(136px, auto));
  gap: 4px;
  padding: 4px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  border: 1px solid var(--border-strong);
}
.capture-mode-btn {
  appearance: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 36px;
  padding: 0 18px;
  border: 0;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--text-primary);
  font-size: var(--text-base);
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
}
.capture-mode-btn:hover:not(.active) {
  background: var(--bg-hover);
}
.capture-mode-btn.active {
  background: var(--accent);
  color: var(--text-on-accent);
  box-shadow: var(--shadow-sm);
}
.capture-mode-note {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}
.capture-mode-task {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-sm);
  color: var(--text-primary);
  min-width: 0;
}
.mode-task-code {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--accent);
}
.mode-task-ver {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  color: var(--text-secondary);
}
.mode-task-name {
  font-weight: 600;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mode-task-lock {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: var(--radius-pill);
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-weight: 600;
}
.mode-switch-backdrop {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--overlay-backdrop);
  padding: var(--space-4);
}
.mode-switch-dialog {
  width: min(460px, 100%);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-5);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  box-shadow: var(--shadow-lg);
}
.mode-switch-title {
  font-size: var(--text-md);
  font-weight: 700;
  color: var(--text-primary);
}
.mode-switch-dialog p {
  margin: 0;
  font-size: var(--text-sm);
  line-height: 1.6;
  color: var(--text-secondary);
}
.mode-switch-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: var(--space-btn-gap);
  margin-top: var(--space-1);
}

/* Photo Mode Top 3-View Thumbnail Strip + Independent Approx-3D Zone */
.photo-mode-flow {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 260px;
  gap: var(--space-3);
  align-items: stretch;
  padding: 10px var(--space-5);
  background: var(--bg-app);
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}
.view-card-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--space-2);
  min-width: 0;
}
.approx-3d-section {
  display: flex;
  padding-left: var(--space-3);
  border-left: 1px solid var(--border);
  min-width: 0;
}
.view-thumb-card {
  appearance: none;
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  min-width: 0;
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  text-align: left;
  cursor: pointer;
  color: var(--text-primary);
  box-shadow: var(--shadow-xs);
  transition: border-color 0.15s ease, background-color 0.15s ease, box-shadow 0.15s ease;
}
.view-thumb-card:hover:not(.active) {
  border-color: var(--accent-border);
  background: var(--bg-elevated);
}
.view-thumb-card.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent);
}
.view-thumb-box {
  width: 42px;
  height: 42px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  flex-shrink: 0;
  color: var(--text-secondary);
}
.view-thumb-card.active .view-thumb-box {
  border-color: var(--accent-border);
  color: var(--accent);
  background: var(--bg-surface);
}
.view-thumb-box img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.view-thumb-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.view-thumb-meta strong {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
  display: flex;
  align-items: center;
  gap: 5px;
}
.view-thumb-card.active .view-thumb-meta strong {
  color: var(--accent);
}
.view-thumb-meta small {
  font-size: 11px;
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.view-thumb-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--border-strong);
  flex-shrink: 0;
}
.view-thumb-dot.ok {
  background: var(--ok);
}
.view-thumb-dot.pending {
  background: var(--warn);
}
.approx-3d-card {
  border-style: dashed;
}
.approx-3d-card.active {
  border-style: solid;
}
.approx-tag {
  font-style: normal;
  font-size: 10px;
  font-weight: 600;
  padding: 1px 5px;
  border-radius: var(--radius-xs);
  background: var(--warn-soft);
  color: var(--warn-strong);
}

/* Photo Mode Left-Canvas / Right-Inspector Desktop Workbench */
.capture-photo-view {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  background: var(--bg-app);
}
.photo-full-stage {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: auto;
  padding: var(--space-3) var(--space-5);
}
.photo-workbench {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) 420px;
  gap: 0;
  overflow: hidden;
}
.photo-workbench > .canvas-column {
  height: 100%;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--border);
  background: var(--bg-app);
}
.photo-workbench > .canvas-column > .viewport {
  flex: 1;
  min-height: 0;
}
.photo-inspector {
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  padding: var(--space-3) var(--space-4) var(--space-6);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  background: var(--bg-app);
}
.photo-inspector .segmented {
  width: 100%;
}

/* Scan Mode Lightweight Next-Steps Banner & Slice Preview */
.scan-layers-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
.scan-layers-outcome {
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}
.scan-next-steps-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-4);
  flex-wrap: wrap;
  padding: var(--space-4);
  border-radius: var(--radius-lg);
  border: 1px solid var(--ok-border);
  background: var(--ok-soft);
}
.next-steps-info {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-width: 0;
}
.next-steps-check {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--ok);
  color: var(--text-on-accent);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  font-size: var(--text-sm);
  flex-shrink: 0;
  margin-top: 2px;
}
.next-steps-info strong {
  display: block;
  font-size: var(--text-base);
  color: var(--ok-strong);
}
.next-steps-info p {
  margin: 2px 0 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}
.next-steps-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--space-2);
}
.scan-preview-panel {
  padding: var(--space-4);
}
.scan-unbound-wrap {
  max-width: 640px;
  margin: 48px auto;
  padding: 0 var(--space-5);
}

@media (max-width: 1080px) {
  .photo-mode-flow {
    grid-template-columns: 1fr;
  }
  .approx-3d-section {
    padding-left: 0;
    border-left: 0;
  }
  .photo-workbench {
    grid-template-columns: 1fr;
    overflow: auto;
  }
  .photo-workbench > .canvas-column {
    height: 460px;
    border-right: 0;
    border-bottom: 1px solid var(--border);
  }
  .photo-inspector {
    height: auto;
    overflow: visible;
  }
}
.three-view-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 6px 12px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border);
}
.tv-tabs {
  display: inline-flex;
  gap: 6px;
}
.tv-tab {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 32px;
  padding: 0 11px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-secondary);
  font-size: var(--text-xs);
  font-weight: 600;
  line-height: 1;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}
.tv-tab:hover:not(.active) {
  border-color: var(--accent-border);
  color: var(--text-primary);
}
.tv-tab.active {
  background: var(--bg-app);
  border-color: var(--accent);
  color: var(--accent);
}
.tv-tab-status {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 18px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1;
  padding: 0 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  white-space: nowrap;
}
.tv-tab.active .tv-tab-status {
  background: var(--info-soft);
  color: var(--info-strong);
  border-color: var(--info-border);
}
.tv-tab-status.ok {
  background: var(--info-soft);
  color: var(--info-strong);
  border-color: var(--info-border);
}
.tv-tab.active .tv-tab-status.ok {
  background: var(--info-soft);
  color: var(--info-strong);
  border-color: var(--info-border);
}
.tv-boundary-pill {
  font-size: var(--text-xs);
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-pill);
  padding: 3px 10px;
}
.capture-scan-view {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  padding: 0;
  background: var(--bg-app);
}
.capture-scan-inner {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  min-height: 0;
}
.capture-scan-empty {
  text-align: center;
  align-items: center;
}
.capture-scan-empty .btn {
  align-self: center;
}

.task-ctx-orient {
  font-size: var(--text-xs);
  color: var(--ok-strong);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  padding: 1px 7px;
  border-radius: var(--radius-xs);
  max-width: 280px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.swatch-support {
  background: var(--info);
}
.support-move-pill {
  position: absolute;
  transform: translate(-50%, -50%);
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1.5px solid var(--info);
  font-size: var(--text-xs);
  font-weight: 700;
  white-space: nowrap;
  cursor: move;
  pointer-events: auto;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  box-shadow: var(--shadow-xs);
}
.support-move-pill.is-selected {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}
.support-move-pill small {
  font-weight: 500;
  opacity: 0.9;
}
.support-resize-handle {
  position: absolute;
  width: 12px;
  height: 12px;
  transform: translate(-50%, -50%);
  border-radius: 2px;
  background: var(--bg-surface);
  border: 2px solid var(--info);
  cursor: nwse-resize;
  pointer-events: auto;
  padding: 0;
}
.support-vertex-handle {
  position: absolute;
  width: 10px;
  height: 10px;
  transform: translate(-50%, -50%);
  border-radius: 50%;
  background: var(--info-soft);
  border: 2px solid var(--info);
  cursor: grab;
  pointer-events: auto;
  padding: 0;
}
.profile-auto-card {
  background: var(--bg-app);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
  margin-bottom: 8px;
}
.profile-auto-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 6px;
}
.profile-toggle-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-primary);
  cursor: pointer;
}
.profile-view-links {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}
.profile-fallback-alert {
  margin-top: 6px;
  padding: 6px 8px;
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  border-radius: var(--radius-xs);
  color: var(--err-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}
.profile-warn-list {
  margin-top: 6px;
  padding: 5px 8px;
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-xs);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}
.scale-source-badge {
  font-size: 10px;
  padding: 1px 5px;
  border-radius: var(--radius-pill);
  font-weight: 600;
}
.scale-source-badge.src-auto_profile {
  background: var(--info-soft);
  color: var(--info-strong);
}
.scale-source-badge.src-manual {
  background: var(--warn-soft);
  color: var(--warn-strong);
}
.scale-source-badge.src-default {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}
.scale-source-badge.src-scan_slice {
  background: var(--info-soft);
  color: var(--info-strong);
}
.scan-layer-canvas-wrap {
  flex: 1;
  min-height: 0;
  width: 100%;
  height: 100%;
  padding: 10px;
  box-sizing: border-box;
}
.support-count-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  font-weight: 600;
}
.layer-row-controls-3 {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 5px;
}
.support-designer-box {
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px dashed var(--border-strong);
}
.support-designer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--text-xs);
  color: var(--info-strong);
  margin-bottom: 6px;
}
.support-add-row {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}
.support-empty-hint {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  background: var(--info-soft);
  border: 1px dashed var(--info-border);
  border-radius: var(--radius-xs);
  padding: 6px 8px;
  line-height: 1.45;
}
.support-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.support-item-card {
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  border-radius: var(--radius-sm);
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.support-item-card.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: var(--shadow-xs);
}
.support-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.support-item-id {
  display: flex;
  align-items: center;
  gap: 5px;
}
.support-shape-pill {
  font-size: 10px;
  font-weight: 700;
  color: var(--info-strong);
  background: var(--bg-surface);
  border: 1px solid var(--info-border);
  padding: 1px 5px;
  border-radius: var(--radius-xs);
}
.support-label-input {
  width: 54px;
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 5px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}
.support-order-wrap {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: var(--text-xs);
  color: var(--info-strong);
}
.support-order-input {
  width: 38px;
  font-size: var(--text-xs);
  padding: 2px 4px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
  text-align: center;
}
.support-dims-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  align-items: center;
}
.support-dim-cell {
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: 10px;
  color: var(--info-strong);
}
.support-dim-cell input {
  width: 100%;
  font-size: var(--text-xs);
  padding: 2px 4px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}
.support-poly-actions {
  grid-column: span 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--text-xs);
  color: var(--info-strong);
}
.support-note-input {
  width: 100%;
  font-size: var(--text-xs);
  padding: 3px 6px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}
.capture-layout {
  display: flex;
  flex: 1;
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
}

.canvas-column {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  background: var(--bg-app);
}

.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 14px;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
  flex-wrap: wrap;
}

.toolbar-group {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.project-select,
.project-name-input {
  height: 30px;
  padding: 0 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
}

.project-select {
  max-width: 160px;
}

.project-name-input {
  width: 140px;
}

.save-pill {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.save-pill.save-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.save-pill.save-err {
  background: var(--err-soft);
  color: var(--err);
}

.hidden-input {
  display: none;
}

.zoom-controls {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding-left: 4px;
  border-left: 1px solid var(--border);
}

.zoom-readout {
  min-width: 44px;
  text-align: center;
  font-size: 12px;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.viewport {
  position: relative;
  flex: 1;
  min-height: 0;
  overflow: hidden;
  background-color: var(--canvas-bg);
  background-image: radial-gradient(var(--canvas-border) 1px, transparent 1px);
  background-size: 20px 20px;
  user-select: none;
  cursor: grab;
}

.viewport:active {
  cursor: grabbing;
}

.viewport.is-drawing-npz {
  cursor: crosshair;
}
.viewport.is-calibrating {
  cursor: crosshair;
}

.viewport.is-dragover {
  outline: 2px dashed var(--accent);
  outline-offset: -8px;
}

.empty-canvas {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: var(--canvas-text);
  text-align: center;
  padding: 24px;
}

.empty-icon {
  font-size: 38px;
  line-height: 1;
  opacity: 0.7;
}

.empty-canvas h3 {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 600;
}

.empty-canvas p {
  margin: 0 0 6px;
  font-size: var(--text-sm);
  color: var(--canvas-text-muted);
}

.canvas-stage {
  position: absolute;
  top: 0;
  left: 0;
  transform-origin: 0 0;
  box-shadow: var(--shadow-lg);
}

.stage-image {
  display: block;
  pointer-events: none;
}

.stage-svg {
  position: absolute;
  top: 0;
  left: 0;
  pointer-events: none;
  overflow: visible;
}

.screen-overlay {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
}

.node-handle {
  position: absolute;
  width: 11px;
  height: 11px;
  margin-left: -5.5px;
  margin-top: -5.5px;
  border-radius: 50%;
  border: 2px solid var(--info);
  background: var(--bg-surface);
  box-shadow: var(--shadow-sm);
  cursor: move;
  pointer-events: auto;
  padding: 0;
  transition: transform 0.1s ease, background-color 0.1s ease;
}

.node-handle:hover,
.node-handle.is-active {
  transform: scale(1.38);
  background: var(--accent);
  border-color: var(--bg-surface);
  z-index: 4;
}

.node-handle.is-manual {
  border-color: var(--warn);
}

.node-handle.is-manual:hover,
.node-handle.is-manual.is-active {
  background: var(--warn);
  border-color: var(--bg-surface);
}

.cal-handle {
  position: absolute;
  width: 18px;
  height: 18px;
  margin-left: -9px;
  margin-top: -9px;
  border-radius: 50%;
  border: 2px solid var(--bg-surface);
  background: var(--warn);
  box-shadow: var(--shadow-sm);
  cursor: move;
  pointer-events: auto;
  padding: 0;
  z-index: 5;
}

.cal-tag {
  position: absolute;
  top: -20px;
  left: 50%;
  transform: translateX(-50%);
  padding: 1px 5px;
  border-radius: var(--radius-xs);
  background: var(--overlay-surface);
  color: var(--warn-soft);
  font-size: 10px;
  font-weight: 600;
  white-space: nowrap;
}

.dim-pill {
  position: absolute;
  transform: translate(-50%, -50%);
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  font-size: var(--text-xs);
  font-weight: 600;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
  box-shadow: var(--shadow-sm);
}

.dim-pill-cal {
  background: var(--warn);
  color: var(--text-on-accent);
}

.dim-pill-base {
  background: var(--info);
  color: var(--text-on-accent);
}

.dim-pill-offset {
  background: var(--accent);
  color: var(--text-on-accent);
}

.hud-banner {
  position: absolute;
  top: 12px;
  left: 12px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  border-radius: var(--radius-md);
  background: var(--overlay-surface);
  color: var(--warn-soft);
  font-size: var(--text-xs);
  pointer-events: none;
}

.hud-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent-bright);
}

.hud-dot-blue {
  background: var(--info-border);
}

.hud-bottom-bar {
  position: absolute;
  left: 12px;
  right: 12px;
  bottom: 12px;
  z-index: 10;
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  justify-content: space-between;
  gap: 8px;
  pointer-events: none;
}

.hud-legend {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 6px;
  padding: 5px 8px;
  border-radius: var(--radius-md);
  background: var(--overlay-surface);
  color: var(--canvas-text);
  font-size: var(--text-xs);
  pointer-events: auto;
  cursor: default;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 7px;
  border-radius: 5px;
  cursor: pointer;
  user-select: none;
  transition: background-color 0.12s ease;
}

.legend-item:hover {
  background: var(--canvas-elevated);
}

.legend-item input[type="checkbox"] {
  margin: 0;
  cursor: pointer;
  accent-color: var(--accent);
}

.hud-coords {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-left: auto;
  padding: 6px 10px;
  border-radius: var(--radius-md);
  background: var(--overlay-surface);
  color: var(--canvas-text-muted);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
  pointer-events: none;
}

.coord-mm {
  color: var(--accent-bright);
  font-weight: 600;
}

.swatch {
  display: inline-block;
  width: 14px;
  height: 3px;
  border-radius: 2px;
}

.swatch-base {
  background: var(--info);
}

.swatch-offset {
  border-top: 2.5px dashed var(--accent);
  height: 0;
}

/* Right inspector panel cards (hosted inside ResizableRightPane) */
.alert-err {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--err-soft);
  color: var(--err);
  font-size: 12px;
  word-break: break-word;
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.panel-header h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  min-width: 0;
}

.field-row,
.slider-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.field-label {
  font-size: 12px;
  color: var(--text-secondary);
}

.kv-grid {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px;
  border-radius: 8px;
  background: var(--bg-subtle);
  min-width: 0;
}

.kv-item {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  min-width: 0;
}

.kv-label {
  color: var(--text-secondary);
}

.kv-val {
  font-variant-numeric: tabular-nums;
  min-width: 0;
  word-break: break-word;
  text-align: right;
}

.kv-strong {
  font-weight: 600;
  color: var(--text-primary);
}

.hint-line {
  margin: 0;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  color: var(--text-secondary);
}

.slider-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.mini-number {
  width: 58px;
  height: 26px;
  padding: 0 6px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 12px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.range-input {
  width: 100%;
  accent-color: var(--accent);
}

.divider {
  height: 1px;
  background: var(--border);
  margin: 2px 0;
}

.node-edit-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.node-action-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.metric-kv-grid {
  gap: 6px;
  padding: 9px 10px;
}

.checkbox-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary);
  cursor: pointer;
}

.empty-metrics {
  font-size: 12px;
  color: var(--text-secondary);
  padding: 6px 0;
}

.metrics-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.metric-card {
  border-radius: 8px;
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.metric-base {
  background: var(--info-soft);
  border: 1px solid var(--info-border);
}

.metric-offset {
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
}

.metric-title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  font-weight: 600;
}

.metric-primary {
  font-size: var(--text-xl);
  font-weight: 700;
  line-height: var(--leading-tight);
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}

.metric-sub {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.metric-delta {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}

.metric-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--text-secondary);
  margin-top: 2px;
  font-variant-numeric: tabular-nums;
}

.text-ok {
  color: var(--ok);
  font-weight: 600;
}

.text-err {
  color: var(--err);
  font-weight: 600;
}

.task-code-input {
  flex: 1 1 110px;
  max-width: 170px;
  min-width: 0;
  height: 28px;
  padding: 0 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  box-sizing: border-box;
}

.export-result-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 9px;
  border-radius: var(--radius-md);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
}

.export-result-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.export-result-title {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--ok-strong);
}

.export-path-box {
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--ok-border);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  line-height: 1.4;
  color: var(--text-primary);
  word-break: break-all;
  user-select: all;
}

.dim-pill-aruco {
  background: var(--ok);
  color: var(--text-on-accent);
}

.hud-banner-warn {
  pointer-events: auto;
  background: var(--err-strong);
  color: var(--err-soft);
  max-width: calc(100% - 24px);
  flex-wrap: wrap;
}

.hud-dot-err {
  background: var(--err-border);
}

.hud-action-btn {
  margin-left: 4px;
}

.coord-rectified {
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--ok-strong);
  color: var(--ok-soft);
  font-weight: 600;
}

.board-pdf-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  border: 1px solid var(--border);
}

.board-pdf-title {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-primary);
}

.board-pdf-saved {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  font-size: var(--text-xs);
  color: var(--ok-strong);
}

.board-pdf-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 10.5px;
  color: var(--text-primary);
  word-break: break-all;
  user-select: all;
}

.spacing-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  width: 100%;
  min-width: 0;
}

@container (max-width: 300px) {
  .spacing-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

.spacing-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.spacing-field .unit-input {
  width: 100%;
}

.spacing-field .unit-input input {
  flex: 1;
  width: 0;
  min-width: 0;
}

.height-comp-box,
.preset-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-subtle);
}

.formula-line {
  margin: 0;
  font-size: 11.5px;
  line-height: 1.45;
  color: var(--text-primary);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.btn-active {
  background: var(--bg-surface);
  color: var(--text-primary);
  box-shadow: inset 0 0 0 1px var(--border-strong, var(--border));
}

.quality-alert {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px 10px;
  border-radius: 8px;
  font-size: 11.5px;
  line-height: 1.45;
}

.quality-alert-err {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
}

.quality-alert-ok {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok);
}
.quality-alert-warn {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
}

.quality-alert-title {
  font-weight: 600;
  font-size: 12px;
}

.quality-alert-reason {
  margin: 0;
  font-weight: 500;
}

.quality-issue-list {
  margin: 0;
  padding-left: 16px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.quality-grid {
  background: var(--bg-surface);
  border: 1px solid var(--border);
}

.measurement-mode-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--bg-subtle);
  font-size: 12px;
}

.pill-mode {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}

.pill-mode-auto {
  background: var(--ok-soft);
  color: var(--ok-strong);
}

.pill-mode-manual {
  background: var(--warn-soft);
  color: var(--warn-strong);
}

.panel-pills {
  display: flex;
  align-items: center;
  gap: 5px;
}

.unfinalized-banner {
  padding: 7px 9px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.hud-material-warn {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 6;
  padding: 5px 10px;
  border-radius: var(--radius-pill);
  background: var(--warn-strong);
  color: var(--warn-soft);
  border: 1px solid var(--warn-border);
  font-size: var(--text-xs);
  font-weight: 600;
  box-shadow: var(--shadow-sm);
  pointer-events: none;
}

.dim-pill-layer {
  background: var(--accent);
  color: var(--text-on-accent);
}

.swatch-layer {
  background: var(--accent);
}

.layer-form-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  min-width: 0;
}

.layer-table-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px;
  border-radius: 8px;
  background: var(--bg-subtle);
  border: 1px solid var(--border);
}

.layer-table-header {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.layer-table-sub {
  font-size: 10.5px;
  font-weight: 400;
  color: var(--text-secondary);
}

.layer-rows {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 280px;
  overflow-y: auto;
}

.layer-row-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 7px 8px;
  border-radius: 7px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  cursor: pointer;
  transition: border-color 0.12s ease, background-color 0.12s ease;
}

.layer-row-card:hover {
  border-color: var(--accent-border);
}

.layer-row-card.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.layer-row-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}

.layer-row-id {
  display: flex;
  align-items: center;
  gap: 6px;
}

.layer-code-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 26px;
  padding: 2px 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  font-size: var(--text-xs);
  font-weight: 700;
}

.layer-row-card.is-active .layer-code-badge {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.layer-z-range {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.layer-dims-pill {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--info-strong);
  font-variant-numeric: tabular-nums;
}

.layer-row-controls {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  width: 100%;
  min-width: 0;
}

@container (max-width: 310px) {
  .layer-row-controls {
    grid-template-columns: minmax(0, 1fr);
  }
}

.layer-mini-field {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  font-size: 11px;
  color: var(--text-secondary);
  min-width: 0;
}

.mini-unit-box {
  display: flex;
  align-items: center;
  gap: 3px;
  flex: 1;
  min-width: 0;
  max-width: 100%;
  padding: 2px 6px;
  border: 1px solid var(--border);
  border-radius: 5px;
  background: var(--bg-surface);
  box-sizing: border-box;
}

.mini-unit-box input {
  width: 0;
  flex: 1;
  min-width: 28px;
  border: 0;
  outline: none;
  font-size: 11.5px;
  text-align: right;
  color: var(--text-primary);
  background: transparent;
  font-variant-numeric: tabular-nums;
}

.export-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.layered-summary-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 4px;
  border-top: 1px solid var(--ok-border);
}

.layered-summary-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.layered-summary-dims {
  font-weight: 600;
  color: var(--text-primary);
}

.layered-summary-meta {
  color: var(--text-secondary);
}

.layered-summary-verts {
  color: var(--ok-strong);
  font-weight: 600;
}

.laser-epe-banner {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.cnc-info-banner {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  color: var(--info-strong);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.nesting-result-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.nesting-msg {
  padding: 7px 9px;
  border-radius: var(--radius-md);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.nesting-msg-ok {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
}

.nesting-msg-warn {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
}

.nesting-msg-err {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
}

.sheet-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sheet-preview-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-app);
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sheet-preview-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.sheet-preview-svg {
  width: 100%;
  max-height: 190px;
  display: block;
  background: var(--bg-surface);
  border-radius: var(--radius-xs);
}

.workshop-export-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.workshop-export-title {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-primary);
}

.zip-entries-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: 4px;
  border-top: 1px solid var(--ok-border);
  font-family: var(--font-mono);
  font-size: 10.5px;
  color: var(--text-secondary);
}

.zip-entry-item {
  word-break: break-all;
}

.task-context-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 7px 14px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border);
  font-size: var(--text-xs);
  flex-wrap: wrap;
}

.task-context-locked {
  background: var(--warn-soft);
  border-bottom-color: var(--warn-border);
}

.task-context-left {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.task-ctx-code {
  font-family: var(--font-mono);
  font-weight: 700;
  color: var(--accent);
}

.task-ctx-ver {
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  font-size: var(--text-xs);
  font-weight: 600;
}

.task-ctx-name {
  font-size: var(--text-sm);
  color: var(--text-primary);
}

.task-ctx-status {
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  background: var(--info-soft);
  color: var(--info-strong);
  font-size: var(--text-xs);
  font-weight: 600;
}

.task-ctx-meta {
  color: var(--text-secondary);
}

.task-ctx-lock {
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-weight: 600;
}

.task-context-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.task-notice-bar {
  padding: 6px 14px;
  background: var(--ok-soft);
  color: var(--ok-strong);
  border-bottom: 1px solid var(--ok-border);
  font-size: var(--text-xs);
}
</style>
