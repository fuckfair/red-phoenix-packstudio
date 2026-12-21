<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import RulesCheckDialog from "./RulesCheckDialog.vue";
import TaskScanModelPanel from "./TaskScanModelPanel.vue";
import { isTaskRunning, runAsyncTask } from "../lib/asyncTask";
import {
  BOX_TYPE_META,
  computeBoxCalculationPreview,
  deriveLinerDimsFromTaskDetail,
  evaluateGbt23862TierLocal,
} from "../lib/boxCalc";
import {
  applyTrialGapAdjustment,
  clearTaskOrientationPhoto,
  createTask,
  createTaskVersion,
  checkTaskRationality,
  createTrialFitting,
  deleteTask,
  deleteTrialFitting,
  exportTaskJobSheetPdf,
  exportTaskRppack,
  finalizeTask,
  generateTaskLabelsPdf,
  getTaskDetail,
  importTaskRppack,
  listEquipment,
  listMaterials,
  listTasks,
  markTaskPacked,
  pickJobSheetPdfPath,
  pickLabelPdfPath,
  pickRppackOpenPath,
  pickRppackSavePath,
  readTaskOrientationPhotoObjectUrl,
  readTrialFittingPhotoObjectUrl,
  saveTaskBoxDesign,
  saveTaskDraft,
  updateTask,
  uploadTaskOrientationPhoto,
  uploadTrialFittingPhoto,
  type BoxCalculationResult,
  type BoxTypeCode,
  type CaptureViewTab,
  type EquipmentProfile,
  type JobSheetPdfResult,
  type LabelA4Preset,
  type LabelLayoutMode,
  type LabelOrientation,
  type LabelsPdfResult,
  type MaterialProfile,
  type MaterialStatus,
  type PackagingLevel,
  type PackagingTask,
  type RationalityReport,
  type RppackExportResult,
  type TaskDetail,
  type TaskInput,
  type TaskStatus,
  type TrialFitRating,
} from "../lib/tauri";

const props = defineProps<{
  selectedTaskId?: number | null;
  initialDraftJson?: string | null;
  initialSubTab?: "info" | "scan" | "box" | "trials" | "audit" | null;
  focusScanSignal?: { taskId: number; token: number } | null;
}>();

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "open-task-design", task: PackagingTask, viewTab?: CaptureViewTab | null): void;
  (e: "open-batch-nesting", taskIds: number[]): void;
  (e: "open-batch-record", batchId: number): void;
  (e: "select-task", taskId: number | null): void;
  (e: "draft-changed", draftJson: string | null): void;
  (e: "open-wizard"): void;
}>();

const STATUS_LABELS: Record<TaskStatus, string> = {
  draft: "草稿",
  designing: "设计中",
  trial_pending: "待试装",
  finalized: "已定稿",
  packed: "已装箱",
};

const LEVEL_LABELS: Record<PackagingLevel, string> = {
  grade_1: "一级（珍贵文物）",
  grade_2: "二级（外展运输）",
  grade_3: "三级（馆内周转）",
  custom: "定制级",
};

const MATERIAL_STATUS_LABELS: Record<MaterialStatus, string> = {
  active: "在用（已定版）",
  draft: "未定版",
  retired: "停用",
};

const FIT_RATING_LABELS: Record<TrialFitRating, string> = {
  too_tight: "过紧",
  slightly_tight: "偏紧",
  good: "贴合良好",
  slightly_loose: "偏松",
  too_loose: "过松",
};

const AUDIT_ACTION_LABELS: Record<string, string> = {
  created: "创建任务",
  status_changed: "状态变更",
  trial_recorded: "登记试装",
  trial_gap_applied: "试装间隙修正",
  contour_manual_fixed: "轮廓识别漏边人工修正",
  calibration_fallback_fixed: "自动标定失败改人工修正",
  finalized: "设计定稿锁定",
  finalized_forced_unfinalized_material: "未定版材料强制通过定稿",
  version_created: "新建设计版本",
  box_design_saved: "保存箱体/囊匣计算",
  batch_nesting_allocated: "拼板耗材成本分摊",
  rppack_exported: "导出 .rppack",
  rppack_imported: "导入 .rppack",
  calibration_recorded: "现场标定留痕",
  rules_yellow_acknowledged: "黄色项确认后定稿",
  rules_yellow_acknowledged_export: "黄色项确认后导出",
  scan_model_imported: "导入三维扫描模型",
  scan_model_overwritten: "覆盖三维扫描模型",
  scan_pose_saved: "确认扫描模型摆正姿态",
  scan_pose_reset: "重置扫描模型姿态",
  scan_dims_backfilled: "摆正后尺寸回填任务",
};

interface ParsedFailureFix {
  stage: string;
  beforeLabel: string;
  beforeValue: string;
  afterLabel: string;
  afterValue: string;
  deltaLabel: string;
  deltaValue: string;
  fixSummary: string;
}

function parseFailureFixDetails(detailsJson: string | null): ParsedFailureFix | null {
  if (!detailsJson) return null;
  try {
    const obj = JSON.parse(detailsJson) as Record<string, unknown>;
    if (obj.failure_fix === true) {
      return {
        stage: String(obj.failure_stage ?? "异常修正"),
        beforeLabel: String(obj.before_label ?? "修正前"),
        beforeValue: String(obj.before_value ?? "—"),
        afterLabel: String(obj.after_label ?? "修正后"),
        afterValue: String(obj.after_value ?? "—"),
        deltaLabel: String(obj.delta_label ?? "变化"),
        deltaValue: String(obj.delta_value ?? "—"),
        fixSummary: String(obj.fix_summary ?? ""),
      };
    }
    if (
      typeof obj.previous_offset_mm === "number" &&
      typeof obj.new_offset_mm === "number"
    ) {
      const delta =
        typeof obj.gap_adjustment_mm === "number"
          ? `${obj.gap_adjustment_mm >= 0 ? "+" : ""}${obj.gap_adjustment_mm.toFixed(1)} mm`
          : `${(obj.new_offset_mm - obj.previous_offset_mm).toFixed(1)} mm`;
      return {
        stage: "试装间隙修正",
        beforeLabel: "修正前间隙",
        beforeValue: `${obj.previous_offset_mm.toFixed(1)} mm`,
        afterLabel: "修正后间隙",
        afterValue: `${obj.new_offset_mm.toFixed(1)} mm`,
        deltaLabel: "修正差值",
        deltaValue: delta,
        fixSummary: "已应用试装间隙修正并更新设计参数",
      };
    }
    return null;
  } catch {
    return null;
  }
}

const ORIENTATION_LABELS: Record<LabelOrientation, string> = {
  this_way_up: "此面朝上（向上）",
  keep_flat: "平放（禁侧放）",
  no_invert: "严禁倒置",
};

const BOX_TYPE_SHORT_LABELS: Record<string, string> = {
  clamshell_case: "囊匣",
  wooden_crate: "木箱",
  skid_wooden_crate: "滑木箱",
  over_limit: "超档(>500kg)",
};

const A4_PRESET_OPTIONS: Array<{
  code: LabelA4Preset;
  label: string;
  perPage: number;
  labelW: number;
  labelH: number;
}> = [
  { code: "a4_2x4", label: "A4 2×4（8枚/页 · 95×66 mm，推荐）", perPage: 8, labelW: 95, labelH: 66 },
  { code: "a4_2x3", label: "A4 2×3（6枚/页 · 95×87 mm，大尺寸）", perPage: 6, labelW: 95, labelH: 87 },
  { code: "a4_2x5", label: "A4 2×5（10枚/页 · 95×53 mm，紧凑）", perPage: 10, labelW: 95, labelH: 53 },
];

const THERMAL_QUICK_PRESETS: Array<{ label: string; widthMm: number; heightMm: number }> = [
  { label: "100×70 mm（标准）", widthMm: 100, heightMm: 70 },
  { label: "100×150 mm（竖版面单）", widthMm: 100, heightMm: 150 },
  { label: "80×60 mm（中型）", widthMm: 80, heightMm: 60 },
  { label: "70×50 mm（小型囊匣）", widthMm: 70, heightMm: 50 },
];

const ARTIFACT_TYPE_SUGGESTIONS = [
  "陶瓷器",
  "青铜器",
  "玉器",
  "书画",
  "漆木器",
  "金银器",
  "石刻",
  "织绣",
  "杂项",
];

const tasks = ref<PackagingTask[]>([]);
const materials = ref<MaterialProfile[]>([]);
const equipmentList = ref<EquipmentProfile[]>([]);
const selectedDetail = ref<TaskDetail | null>(null);

const selectedLayerDesignThicknessMm = computed<number | null>(() => {
  const raw = selectedDetail.value?.project.layer_design_json;
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as {
      sheet_thickness_mm?: number;
      plan?: { sheet_thickness_mm?: number } | null;
    };
    const val = parsed.plan?.sheet_thickness_mm ?? parsed.sheet_thickness_mm;
    return typeof val === "number" && Number.isFinite(val) && val > 0 ? val : null;
  } catch {
    return null;
  }
});

function handleScanLayerPlanGenerated(payload: {
  response: { plan: { layer_count: number; total_liner_height_mm: number } };
}): void {
  if (!selectedDetail.value) return;
  const plan = payload?.response?.plan;
  noticeMessage.value = plan
    ? `已由扫描模型切片生成 ${plan.layer_count} 层分层设计（总高 ${plan.total_liner_height_mm.toFixed(0)} mm），正在打开分层页…`
    : "已由扫描模型生成分层设计，正在打开分层页…";
  emit("open-task-design", selectedDetail.value.task, "top");
  emit("db-updated");
}

const loading = ref<boolean>(false);
const saving = ref<boolean>(false);
const busyAction = ref<boolean>(false);
const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);
const lastRppackExport = ref<RppackExportResult | null>(null);

// Filters
const searchKeyword = ref<string>("");
const filterStatus = ref<"all" | TaskStatus>("all");
const filterLevel = ref<"all" | PackagingLevel>("all");

// Right pane mode & sub-tab
const isCreatingNew = ref<boolean>(false);
const detailSubTab = ref<"info" | "scan" | "box" | "trials" | "audit">("info");
const confirmDeleteId = ref<number | null>(null);

// Box / Clamshell calculation form state (all dimensions strictly in mm)
const boxLinerLengthMm = ref<number>(200);
const boxLinerWidthMm = ref<number>(150);
const boxLinerHeightMm = ref<number>(100);
const boxLinerSource = ref<string>("manual");
const boxLinerSourceNote = ref<string>("");
const boxUniformBuffer = ref<boolean>(true);
const boxSideBufferMm = ref<number>(15);
const boxVerticalBufferMm = ref<number>(15);
const boxWallThicknessMm = ref<number>(8);
const boxLidHeightPct = ref<number>(25);
const boxSelectedType = ref<BoxTypeCode>("clamshell_case");
const boxLabelOrientation = ref<LabelOrientation>("this_way_up");
const boxLabelFragile = ref<boolean>(true);
const boxDirty = ref<boolean>(false);
const lastJobSheetExport = ref<JobSheetPdfResult | null>(null);
const lastLabelExport = ref<LabelsPdfResult | null>(null);

// Batch label printing selection & modal state
const batchSelectedIds = ref<number[]>([]);
const showLabelModal = ref<boolean>(false);
const labelModalTaskIds = ref<number[]>([]);
const labelLayoutMode = ref<LabelLayoutMode>("a4_grid");
const labelA4Preset = ref<LabelA4Preset>("a4_2x4");
const labelThermalWidthMm = ref<number>(100);
const labelThermalHeightMm = ref<number>(70);
const labelCopiesPerTask = ref<number>(1);
const labelShowCutGuides = ref<boolean>(true);
const labelModalError = ref<string | null>(null);

// Task form state
const formArtifactName = ref<string>("");
const formTaskCode = ref<string>("");
const formArtifactType = ref<string>("");
const formLengthMm = ref<string | number | null>("");
const formWidthMm = ref<string | number | null>("");
const formHeightMm = ref<string | number | null>("");
const formWeightG = ref<string | number | null>("");
const formLevel = ref<PackagingLevel>("grade_2");
const formStatus = ref<TaskStatus>("draft");
const formAssignee = ref<string>("");
const formNotes = ref<string>("");
const formOrientationNotes = ref<string>("");
const formOrientationDecidedBy = ref<string>("");
const formMaterialId = ref<number | null>(null);
const formEquipmentId = ref<number | null>(null);

// Placement orientation photo state (record only; decided by conservators)
const orientationPhotoUrl = ref<string | null>(null);
const orientationPendingFile = ref<File | null>(null);
const orientationPendingPreviewUrl = ref<string | null>(null);
const orientationFileInputRef = ref<HTMLInputElement | null>(null);
const orientationPhotoBusy = ref<boolean>(false);

// Trial fitting form state
const trialFitRating = ref<TrialFitRating>("good");
const trialGapAdjustmentMm = ref<number>(0);
const trialOperator = ref<string>("");
const trialNotes = ref<string>("");
const trialPendingFile = ref<File | null>(null);
const trialPendingPreviewUrl = ref<string | null>(null);
const trialFileInputRef = ref<HTMLInputElement | null>(null);
const trialPhotoUrls = ref<Record<number, string>>({});
const lightboxPhotoUrl = ref<string | null>(null);
const lightboxCaption = ref<string>("");

// Finalize modal state
const showFinalizeModal = ref<boolean>(false);
const finalizeActor = ref<string>("");
const finalizeForceUnfinalized = ref<boolean>(false);
const finalizeOverrideReason = ref<string>("");
const finalizeModalError = ref<string | null>(null);

// New version modal state
const showNewVersionModal = ref<boolean>(false);
const newVersionActor = ref<string>("");
const newVersionNote = ref<string>("");

function toTrimmedString(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value).trim();
}

function parseOptionalPositive(raw: unknown, label: string): number | null {
  const s = toTrimmedString(raw);
  if (!s) return null;
  const n = Number(s);
  if (!Number.isFinite(n) || n <= 0) {
    throw new Error(`${label}必须为大于 0 的数值。`);
  }
  return Math.round(n * 1000) / 1000;
}

const filteredTasks = computed<PackagingTask[]>(() => {
  const kw = toTrimmedString(searchKeyword.value).toLowerCase();
  return tasks.value.filter((item) => {
    if (filterStatus.value !== "all" && item.status !== filterStatus.value) return false;
    if (filterLevel.value !== "all" && item.packaging_level !== filterLevel.value) return false;
    if (!kw) return true;
    const haystack = [
      item.artifact_name,
      item.task_code,
      item.artifact_type,
      item.assignee,
      item.material_name ?? "",
      item.equipment_name ?? "",
      STATUS_LABELS[item.status],
      LEVEL_LABELS[item.packaging_level],
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(kw);
  });
});

const taskStats = computed(() => {
  let active = 0;
  let finalized = 0;
  let packed = 0;
  for (const t of tasks.value) {
    if (t.status === "packed") packed += 1;
    else if (t.status === "finalized") finalized += 1;
    else active += 1;
  }
  return { total: tasks.value.length, active, finalized, packed };
});

const selectedTask = computed<PackagingTask | null>(() => selectedDetail.value?.task ?? null);
const isSelectedLocked = computed<boolean>(() => Boolean(selectedTask.value?.is_locked));

const selectedFailureFixEntries = computed<
  Array<{ id: number; action: string; createdAt: string; reason: string; fix: ParsedFailureFix }>
>(() => {
  if (!selectedDetail.value) return [];
  const out: Array<{
    id: number;
    action: string;
    createdAt: string;
    reason: string;
    fix: ParsedFailureFix;
  }> = [];
  for (const log of selectedDetail.value.audit_logs) {
    const fix = parseFailureFixDetails(log.details_json);
    if (fix) {
      out.push({
        id: log.id,
        action: AUDIT_ACTION_LABELS[log.action] || log.action,
        createdAt: log.created_at,
        reason: log.reason,
        fix,
      });
    }
  }
  return out;
});

const boundMaterialForFinalize = computed<MaterialProfile | null>(() => {
  if (!selectedDetail.value) return null;
  if (selectedDetail.value.material) return selectedDetail.value.material;
  const mid = selectedDetail.value.task.material_id;
  if (mid === null) return null;
  return materials.value.find((m) => m.id === mid) ?? null;
});

const isBoundMaterialFinalized = computed<boolean>(
  () => boundMaterialForFinalize.value?.status === "active"
);

const finalizeReport = ref<RationalityReport | null>(null);
const finalizeChecking = ref(false);
const rulesGate = ref<{
  confirm: (input: { taskIds?: number[]; actor?: string }) => Promise<boolean>;
} | null>(null);

const canConfirmFinalize = computed<boolean>(() => {
  if (finalizeChecking.value || !finalizeReport.value) return false;
  if (finalizeReport.value.blocks_finalize || finalizeReport.value.red_count > 0) return false;
  const needsAck = finalizeReport.value.yellow_count > 0 || !isBoundMaterialFinalized.value;
  if (!needsAck) return true;
  return (
    finalizeForceUnfinalized.value &&
    toTrimmedString(finalizeOverrideReason.value).length >= 2
  );
});

const maxVersionInGroup = computed<number>(() => {
  if (!selectedDetail.value) return 1;
  return selectedDetail.value.versions.reduce(
    (max, item) => Math.max(max, item.version_no),
    selectedDetail.value.task.version_no
  );
});

const savedBoxDesign = computed<BoxCalculationResult | null>(() => {
  const detail = selectedDetail.value;
  const raw = detail?.task.box_design_json;
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<BoxCalculationResult>;
    const hasCompleteDims =
      typeof parsed?.outer_mm?.length_mm === "number" &&
      typeof parsed?.outer_mm?.width_mm === "number" &&
      typeof parsed?.outer_mm?.height_mm === "number" &&
      typeof parsed?.inner_mm?.length_mm === "number" &&
      typeof parsed?.inner_mm?.width_mm === "number" &&
      typeof parsed?.inner_mm?.height_mm === "number" &&
      typeof parsed?.lid_split_mm?.lid_outer_height_mm === "number" &&
      typeof parsed?.lid_split_mm?.base_outer_height_mm === "number" &&
      typeof parsed?.lid_split_mm?.lid_height_pct === "number";
    if (hasCompleteDims) {
      return parsed as BoxCalculationResult;
    }
    if (parsed?.inputs) {
      return computeBoxCalculationPreview({
        linerLengthMm: Number(parsed.inputs.liner_length_mm),
        linerWidthMm: Number(parsed.inputs.liner_width_mm),
        linerHeightMm: Number(parsed.inputs.liner_height_mm),
        sideBufferMm: Number(parsed.inputs.side_buffer_mm),
        verticalBufferMm: Number(parsed.inputs.vertical_buffer_mm),
        wallThicknessMm: Number(parsed.inputs.wall_thickness_mm),
        lidHeightRatio:
          typeof parsed.inputs.lid_height_ratio === "number"
            ? parsed.inputs.lid_height_ratio
            : Number(parsed.inputs.lid_height_pct ?? 25) / 100,
        weightG: detail?.task.weight_g ?? null,
        selectedBoxType: (parsed.selected_box_type ??
          parsed.recommended_box_type ??
          null) as BoxTypeCode | null,
        linerSource: parsed.liner_source || "manual",
      });
    }
    return null;
  } catch {
    return null;
  }
});

const derivedLinerHint = computed(() => {
  if (!selectedDetail.value) return null;
  return deriveLinerDimsFromTaskDetail(selectedDetail.value);
});

const liveBoxTier = computed(() => {
  return evaluateGbt23862TierLocal(selectedDetail.value?.task.weight_g ?? null);
});

const liveBoxCalc = computed<BoxCalculationResult | null>(() => {
  if (!selectedDetail.value) return null;
  const effVert = boxUniformBuffer.value
    ? Number(boxSideBufferMm.value)
    : Number(boxVerticalBufferMm.value);
  return computeBoxCalculationPreview({
    linerLengthMm: Number(boxLinerLengthMm.value),
    linerWidthMm: Number(boxLinerWidthMm.value),
    linerHeightMm: Number(boxLinerHeightMm.value),
    sideBufferMm: Number(boxSideBufferMm.value),
    verticalBufferMm: effVert,
    wallThicknessMm: Number(boxWallThicknessMm.value),
    lidHeightRatio: Number(boxLidHeightPct.value) / 100,
    weightG: selectedDetail.value.task.weight_g,
    selectedBoxType: boxSelectedType.value,
    linerSource: boxLinerSource.value,
  });
});

const allFilteredChecked = computed<boolean>(() => {
  if (filteredTasks.value.length === 0) return false;
  const set = new Set(batchSelectedIds.value);
  return filteredTasks.value.every((t) => set.has(t.id));
});

const labelModalTasks = computed<PackagingTask[]>(() => {
  const idSet = new Set(labelModalTaskIds.value);
  return tasks.value.filter((t) => idSet.has(t.id));
});

const labelPrintSummary = computed(() => {
  const taskCnt = labelModalTasks.value.length;
  const copies = Math.max(1, Math.min(20, Math.floor(Number(labelCopiesPerTask.value) || 1)));
  const totalLabels = taskCnt * copies;
  if (labelLayoutMode.value === "a4_grid") {
    const preset =
      A4_PRESET_OPTIONS.find((p) => p.code === labelA4Preset.value) ?? A4_PRESET_OPTIONS[0];
    const pages = totalLabels > 0 ? Math.ceil(totalLabels / preset.perPage) : 0;
    return {
      totalLabels,
      pages,
      labelW: preset.labelW,
      labelH: preset.labelH,
      pageDesc: `A4 210×297 mm（${preset.perPage}枚/页）`,
    };
  }
  const tw = Number(labelThermalWidthMm.value) || 100;
  const th = Number(labelThermalHeightMm.value) || 70;
  return {
    totalLabels,
    pages: totalLabels,
    labelW: tw,
    labelH: th,
    pageDesc: `热敏单页 ${tw}×${th} mm`,
  };
});

function handleOpenMultiTaskNesting(): void {
  const ids =
    batchSelectedIds.value.length > 0
      ? [...batchSelectedIds.value]
      : selectedTask.value
        ? [selectedTask.value.id]
        : [];
  emit("open-batch-nesting", ids);
}

function handleOpenBatchRecord(batchId: number | null): void {
  if (batchId !== null) {
    emit("open-batch-record", batchId);
  }
}

function formatBoxOuterDims(task: PackagingTask): string {
  if (
    task.unit_outer_length_mm !== null &&
    task.unit_outer_width_mm !== null &&
    task.unit_outer_height_mm !== null
  ) {
    return `${Number(task.unit_outer_length_mm.toFixed(1))}×${Number(
      task.unit_outer_width_mm.toFixed(1)
    )}×${Number(task.unit_outer_height_mm.toFixed(1))} mm`;
  }
  return "未计算";
}

function populateBoxFormFromDetail(detail: TaskDetail): void {
  const t = detail.task;
  boxLabelOrientation.value = t.label_orientation || "this_way_up";
  boxLabelFragile.value = t.label_fragile ?? true;

  if (t.box_design_json) {
    try {
      const saved = JSON.parse(t.box_design_json) as BoxCalculationResult;
      if (saved?.inputs) {
        boxLinerLengthMm.value = saved.inputs.liner_length_mm;
        boxLinerWidthMm.value = saved.inputs.liner_width_mm;
        boxLinerHeightMm.value = saved.inputs.liner_height_mm;
        boxSideBufferMm.value = saved.inputs.side_buffer_mm;
        boxVerticalBufferMm.value = saved.inputs.vertical_buffer_mm;
        boxUniformBuffer.value =
          Math.abs(saved.inputs.side_buffer_mm - saved.inputs.vertical_buffer_mm) < 1e-6;
        boxWallThicknessMm.value = saved.inputs.wall_thickness_mm;
        boxLidHeightPct.value =
          saved.inputs.lid_height_pct ?? Math.round((saved.inputs.lid_height_ratio ?? 0.25) * 1000) / 10;
        boxSelectedType.value = (saved.selected_box_type ||
          saved.recommended_box_type ||
          "clamshell_case") as BoxTypeCode;
        boxLinerSource.value = saved.liner_source || "manual";
        boxLinerSourceNote.value =
          saved.liner_source === "layer_plan"
            ? "已保存（来自当前分层方案）"
            : saved.liner_source === "contour"
              ? "已保存（来自提取轮廓与高度）"
              : saved.liner_source === "task_dims"
                ? "已保存（来自任务器物尺寸）"
                : "已保存（手动输入内衬外尺寸）";
        boxDirty.value = false;
        return;
      }
    } catch {
      // Fallback below
    }
  }

  // No saved box calculation yet: initialize from derived liner dims + GB/T 23862 recommended defaults
  const derived = deriveLinerDimsFromTaskDetail(detail);
  if (derived) {
    boxLinerLengthMm.value = derived.length_mm;
    boxLinerWidthMm.value = derived.width_mm;
    boxLinerHeightMm.value = derived.height_mm;
    boxLinerSource.value = derived.source;
    boxLinerSourceNote.value = derived.sourceLabel;
  } else {
    boxLinerLengthMm.value = 200;
    boxLinerWidthMm.value = 150;
    boxLinerHeightMm.value = 100;
    boxLinerSource.value = "manual";
    boxLinerSourceNote.value = "默认示例内衬尺寸（可按实测直接修改）";
  }

  const tier = evaluateGbt23862TierLocal(t.weight_g);
  const meta = BOX_TYPE_META[tier.recommendedBoxType];
  boxSideBufferMm.value = meta.defaultSideBufferMm;
  boxVerticalBufferMm.value = meta.defaultVerticalBufferMm;
  boxUniformBuffer.value = true;
  boxWallThicknessMm.value = meta.defaultWallThicknessMm;
  boxLidHeightPct.value = Math.round(meta.defaultLidHeightRatio * 100);
  boxSelectedType.value = tier.recommendedBoxType;
  boxDirty.value = false;
}

function handleSyncLinerDimsFromTask(): void {
  if (!selectedDetail.value || isSelectedLocked.value) return;
  const derived = deriveLinerDimsFromTaskDetail(selectedDetail.value);
  if (!derived) {
    errorMessage.value = "当前任务暂无分层方案、轮廓或器物长宽高，请手动输入内衬外尺寸（mm）。";
    return;
  }
  boxLinerLengthMm.value = derived.length_mm;
  boxLinerWidthMm.value = derived.width_mm;
  boxLinerHeightMm.value = derived.height_mm;
  boxLinerSource.value = derived.source;
  boxLinerSourceNote.value = derived.sourceLabel;
  boxDirty.value = true;
  noticeMessage.value = `已同步内衬外尺寸：${derived.length_mm} × ${derived.width_mm} × ${derived.height_mm} mm（${derived.sourceLabel}）。`;
}

function handleApplyRecommendedBoxDefaults(): void {
  if (!selectedDetail.value || isSelectedLocked.value) return;
  const tier = liveBoxTier.value;
  const meta = BOX_TYPE_META[tier.recommendedBoxType];
  boxSideBufferMm.value = meta.defaultSideBufferMm;
  boxVerticalBufferMm.value = meta.defaultVerticalBufferMm;
  boxUniformBuffer.value = true;
  boxWallThicknessMm.value = meta.defaultWallThicknessMm;
  boxLidHeightPct.value = Math.round(meta.defaultLidHeightRatio * 100);
  boxSelectedType.value = tier.recommendedBoxType;
  boxDirty.value = true;
  noticeMessage.value = `已应用 GB/T 23862「${meta.label}」推荐参数（缓冲余量 ${meta.defaultSideBufferMm} mm、壁厚 ${meta.defaultWallThicknessMm} mm、盖高占比 ${Math.round(
    meta.defaultLidHeightRatio * 100
  )}%）。`;
}

async function handleSaveBoxDesign(): Promise<void> {
  if (!selectedDetail.value || busyAction.value || isSelectedLocked.value) return;
  if (!liveBoxCalc.value) {
    errorMessage.value = "请填写有效的内衬外尺寸（大于 0 mm）、缓冲余量（≥ 0）、壁厚（≥ 0）与盖高占比（5%–90%）。";
    return;
  }
  busyAction.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const taskId = selectedDetail.value.task.id;
    const effVert = boxUniformBuffer.value
      ? Number(boxSideBufferMm.value)
      : Number(boxVerticalBufferMm.value);
    const updated = await saveTaskBoxDesign({
      task_id: taskId,
      liner_length_mm: Number(boxLinerLengthMm.value),
      liner_width_mm: Number(boxLinerWidthMm.value),
      liner_height_mm: Number(boxLinerHeightMm.value),
      side_buffer_mm: Number(boxSideBufferMm.value),
      vertical_buffer_mm: effVert,
      wall_thickness_mm: Number(boxWallThicknessMm.value),
      lid_height_ratio: Number(boxLidHeightPct.value) / 100,
      selected_box_type: boxSelectedType.value,
      liner_source: boxLinerSource.value,
      label_orientation: boxLabelOrientation.value,
      label_fragile: boxLabelFragile.value,
      actor: selectedDetail.value.task.assignee,
    });
    await loadAll(updated.task.id);
    boxDirty.value = false;
    noticeMessage.value = `已保存箱体计算结果：包装单元外尺寸 ${formatBoxOuterDims(
      updated.task
    )}（已同步写入任务与后续作业单 PDF）。`;
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busyAction.value = false;
  }
}

async function handleExportTaskJobSheet(): Promise<void> {
  if (!selectedDetail.value || busyAction.value || isTaskRunning("tasks:jobsheet")) return;
  const t = selectedDetail.value.task;
  errorMessage.value = null;
  noticeMessage.value = null;
  lastJobSheetExport.value = null;
  busyAction.value = true;
  try {
    const defaultName = `${t.task_code}_${t.artifact_name}_v${t.version_no}_作业单.pdf`;
    try {
      const allowed = await rulesGate.value?.confirm({
        taskIds: [t.id],
        actor: t.assignee,
      });
      if (!allowed) return;
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : String(err);
      return;
    }
    const savePath = await pickJobSheetPdfPath(defaultName);
    if (!savePath) return;

    await runAsyncTask(
      {
        key: "tasks:jobsheet",
        label: "正在生成单页 A4 作业单 PDF（含箱体尺寸与二维码）…",
        errorTitle: "作业单 PDF 生成失败",
        successToast: (res) => `已导出作业单 PDF（${formatFileSize(res.file_size_bytes)}）。`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res = await exportTaskJobSheetPdf(t.id, savePath);
        lastJobSheetExport.value = res;
        const extras: string[] = [
          res.has_box_design ? "已含箱体/囊匣尺寸计算" : "未保存箱体计算",
        ];
        if (res.has_orientation_record) {
          extras.push(res.has_orientation_photo ? "含摆放朝向记录及照片" : "含摆放朝向记录");
        }
        if ((res.support_block_count ?? 0) > 0) {
          extras.push(`含 ${res.support_block_count} 处支撑块装配标注`);
        }
        noticeMessage.value = `已导出作业单 PDF：${res.file_path}（${extras.join("；")}）。`;
        return res;
      }
    );
  } finally {
    busyAction.value = false;
  }
}

function toggleBatchSelectTask(taskId: number): void {
  const idx = batchSelectedIds.value.indexOf(taskId);
  if (idx >= 0) {
    batchSelectedIds.value = batchSelectedIds.value.filter((id) => id !== taskId);
  } else {
    batchSelectedIds.value = [...batchSelectedIds.value, taskId];
  }
}

function toggleBatchSelectAll(): void {
  if (allFilteredChecked.value) {
    const filteredSet = new Set(filteredTasks.value.map((t) => t.id));
    batchSelectedIds.value = batchSelectedIds.value.filter((id) => !filteredSet.has(id));
  } else {
    const merged = new Set(batchSelectedIds.value);
    for (const t of filteredTasks.value) merged.add(t.id);
    batchSelectedIds.value = Array.from(merged);
  }
}

function openLabelPrintModal(explicitTaskIds?: number[]): void {
  labelModalError.value = null;
  lastLabelExport.value = null;
  if (explicitTaskIds && explicitTaskIds.length > 0) {
    labelModalTaskIds.value = [...explicitTaskIds];
  } else if (batchSelectedIds.value.length > 0) {
    labelModalTaskIds.value = [...batchSelectedIds.value];
  } else if (selectedDetail.value) {
    labelModalTaskIds.value = [selectedDetail.value.task.id];
  } else if (filteredTasks.value.length > 0) {
    labelModalTaskIds.value = [filteredTasks.value[0].id];
  } else {
    labelModalTaskIds.value = [];
  }
  showLabelModal.value = true;
}

function toggleModalTaskId(taskId: number): void {
  if (labelModalTaskIds.value.includes(taskId)) {
    labelModalTaskIds.value = labelModalTaskIds.value.filter((id) => id !== taskId);
  } else {
    labelModalTaskIds.value = [...labelModalTaskIds.value, taskId];
  }
}

function applyThermalPreset(widthMm: number, heightMm: number): void {
  labelThermalWidthMm.value = widthMm;
  labelThermalHeightMm.value = heightMm;
}

async function handleExportLabelsPdf(): Promise<void> {
  if (busyAction.value || isTaskRunning("tasks:labels-pdf")) return;
  labelModalError.value = null;

  if (labelModalTaskIds.value.length === 0) {
    labelModalError.value = "请至少勾选一个任务。";
    return;
  }
  const copies = Math.floor(Number(labelCopiesPerTask.value) || 0);
  if (copies < 1 || copies > 20) {
    labelModalError.value = "每项打印份数必须在 1–20 之间。";
    return;
  }
  if (labelLayoutMode.value === "thermal_single") {
    const tw = Number(labelThermalWidthMm.value);
    const th = Number(labelThermalHeightMm.value);
    if (!Number.isFinite(tw) || tw < 50 || tw > 210) {
      labelModalError.value = "热敏标签宽度必须在 50–210 mm 之间。";
      return;
    }
    if (!Number.isFinite(th) || th < 35 || th > 297) {
      labelModalError.value = "热敏标签高度必须在 35–297 mm 之间。";
      return;
    }
  }

  busyAction.value = true;
  try {
    const firstTask = labelModalTasks.value[0];
    const defaultName =
      labelModalTasks.value.length === 1 && firstTask
        ? `${firstTask.task_code}_${firstTask.artifact_name}_标签.pdf`
        : `PackStudio_批量包装单元标签_${labelModalTasks.value.length}项.pdf`;
    const savePath = await pickLabelPdfPath(defaultName);
    if (!savePath) return;

    await runAsyncTask(
      {
        key: "tasks:labels-pdf",
        label: `正在生成包装单元标签 PDF（共 ${labelPrintSummary.value.totalLabels} 枚）…`,
        errorTitle: "包装单元标签 PDF 生成失败",
        successToast: (res) =>
          `已导出标签 PDF（${res.label_count} 枚 · ${res.page_count} 页 · ${formatFileSize(
            res.file_size_bytes
          )}）。`,
        onError: (msg) => {
          labelModalError.value = msg;
        },
      },
      async () => {
        const res = await generateTaskLabelsPdf({
          outputPath: savePath,
          taskIds: labelModalTaskIds.value,
          layoutMode: labelLayoutMode.value,
          a4Preset: labelA4Preset.value,
          thermalWidthMm: Number(labelThermalWidthMm.value),
          thermalHeightMm: Number(labelThermalHeightMm.value),
          copiesPerTask: copies,
          showCutGuides: labelShowCutGuides.value,
        });
        lastLabelExport.value = res;
        noticeMessage.value = `已导出包装单元标签 PDF（${res.label_count} 枚，${res.page_count} 页，单枚 ${res.label_width_mm}×${res.label_height_mm} mm）：${res.file_path}`;
        return res;
      }
    );
  } finally {
    busyAction.value = false;
  }
}

function formatDims(task: PackagingTask): string {
  const parts = [task.length_mm, task.width_mm, task.height_mm];
  if (parts.every((v) => v === null || v === undefined)) return "—";
  const fmt = (v: number | null) => (v !== null && v !== undefined ? `${Number(v.toFixed(1))}` : "?");
  return `${fmt(task.length_mm)}×${fmt(task.width_mm)}×${fmt(task.height_mm)} mm`;
}

function formatWeight(weightG: number | null): string {
  if (weightG === null || weightG === undefined) return "—";
  if (weightG >= 1000) {
    return `${(weightG / 1000).toFixed(2)} kg (${weightG.toFixed(0)} g)`;
  }
  return `${Number(weightG.toFixed(1))} g`;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function nextSuggestedTaskCode(): string {
  const nextNum = tasks.value.length + 1;
  return `RP-${String(nextNum).padStart(4, "0")}`;
}

function revokeTrialPhotoUrls(): void {
  for (const url of Object.values(trialPhotoUrls.value)) {
    URL.revokeObjectURL(url);
  }
  trialPhotoUrls.value = {};
}

function revokeOrientationPhotoUrl(): void {
  if (orientationPhotoUrl.value) {
    URL.revokeObjectURL(orientationPhotoUrl.value);
    orientationPhotoUrl.value = null;
  }
}

function clearPendingOrientationFile(): void {
  if (orientationPendingPreviewUrl.value) {
    URL.revokeObjectURL(orientationPendingPreviewUrl.value);
    orientationPendingPreviewUrl.value = null;
  }
  orientationPendingFile.value = null;
}

async function loadOrientationPhotoThumbnail(detail: TaskDetail): Promise<void> {
  revokeOrientationPhotoUrl();
  if (!detail.task.orientation_photo_path) return;
  try {
    orientationPhotoUrl.value = await readTaskOrientationPhotoObjectUrl(
      detail.task.id,
      detail.task.orientation_photo_filename
    );
  } catch {
    // Missing file on disk shouldn't break task view
  }
}

function clearPendingTrialFile(): void {
  if (trialPendingPreviewUrl.value) {
    URL.revokeObjectURL(trialPendingPreviewUrl.value);
    trialPendingPreviewUrl.value = null;
  }
  trialPendingFile.value = null;
}

async function loadTrialPhotoThumbnails(detail: TaskDetail): Promise<void> {
  revokeTrialPhotoUrls();
  const nextMap: Record<number, string> = {};
  for (const rec of detail.trial_fittings) {
    if (!rec.photo_path) continue;
    try {
      nextMap[rec.id] = await readTrialFittingPhotoObjectUrl(rec.id, rec.photo_filename);
    } catch {
      // Missing file on disk shouldn't break task view
    }
  }
  trialPhotoUrls.value = nextMap;
}

// Task form crash-recovery draft state
interface PersistedTaskFormDraft {
  mode: "new" | "edit";
  taskId: number | null;
  artifactName: string;
  taskCode: string;
  artifactType: string;
  lengthMm: string | number | null;
  widthMm: string | number | null;
  heightMm: string | number | null;
  weightG: string | number | null;
  level: PackagingLevel;
  status: TaskStatus;
  assignee: string;
  notes: string;
  orientationNotes?: string;
  orientationDecidedBy?: string;
  materialId: number | null;
  equipmentId: number | null;
}

const formDirtyDraft = ref<boolean>(false);
const draftRecoveredNotice = ref<boolean>(false);
let suppressDraftWatch = false;
let draftSaveTimer: ReturnType<typeof setTimeout> | null = null;
let initialDraftApplied = false;

function serializeTaskFormDraft(): string {
  const payload: PersistedTaskFormDraft = {
    mode: isCreatingNew.value ? "new" : "edit",
    taskId: isCreatingNew.value ? null : selectedDetail.value?.task.id ?? null,
    artifactName: toTrimmedString(formArtifactName.value),
    taskCode: toTrimmedString(formTaskCode.value),
    artifactType: toTrimmedString(formArtifactType.value),
    lengthMm: formLengthMm.value,
    widthMm: formWidthMm.value,
    heightMm: formHeightMm.value,
    weightG: formWeightG.value,
    level: formLevel.value,
    status: formStatus.value,
    assignee: toTrimmedString(formAssignee.value),
    notes: toTrimmedString(formNotes.value),
    orientationNotes: toTrimmedString(formOrientationNotes.value),
    orientationDecidedBy: toTrimmedString(formOrientationDecidedBy.value),
    materialId: formMaterialId.value,
    equipmentId: formEquipmentId.value,
  };
  return JSON.stringify(payload);
}

function clearTaskFormDraft(): void {
  if (draftSaveTimer !== null) {
    clearTimeout(draftSaveTimer);
    draftSaveTimer = null;
  }
  formDirtyDraft.value = false;
  draftRecoveredNotice.value = false;
  emit("draft-changed", null);
  void saveTaskDraft(null).catch(() => {});
}

function flushTaskFormDraftNow(): void {
  if (draftSaveTimer !== null) {
    clearTimeout(draftSaveTimer);
    draftSaveTimer = null;
  }
  if (!formDirtyDraft.value) return;
  const serialized = serializeTaskFormDraft();
  emit("draft-changed", serialized);
  void saveTaskDraft(serialized).catch(() => {});
}

function scheduleTaskFormDraftSave(): void {
  if (suppressDraftWatch || isSelectedLocked.value) return;
  // Don't persist an empty brand-new form before user types meaningful content
  if (
    isCreatingNew.value &&
    !toTrimmedString(formArtifactName.value) &&
    !toTrimmedString(formArtifactType.value) &&
    !toTrimmedString(formAssignee.value) &&
    !toTrimmedString(formNotes.value) &&
    !toTrimmedString(formOrientationNotes.value) &&
    !toTrimmedString(formOrientationDecidedBy.value) &&
    !toTrimmedString(formLengthMm.value) &&
    !toTrimmedString(formWidthMm.value) &&
    !toTrimmedString(formHeightMm.value)
  ) {
    return;
  }
  formDirtyDraft.value = true;
  if (draftSaveTimer !== null) {
    clearTimeout(draftSaveTimer);
  }
  draftSaveTimer = setTimeout(() => {
    draftSaveTimer = null;
    flushTaskFormDraftNow();
  }, 250);
}

function applyRecoveredTaskDraft(raw: string): boolean {
  try {
    const parsed = JSON.parse(raw) as PersistedTaskFormDraft;
    if (!parsed || (parsed.mode !== "new" && parsed.mode !== "edit")) return false;
    suppressDraftWatch = true;
    if (parsed.mode === "new") {
      isCreatingNew.value = true;
      selectedDetail.value = null;
    } else if (parsed.taskId !== null && selectedDetail.value?.task.id !== parsed.taskId) {
      suppressDraftWatch = false;
      return false;
    }
    formArtifactName.value = parsed.artifactName ?? "";
    formTaskCode.value = parsed.taskCode ?? "";
    formArtifactType.value = parsed.artifactType ?? "";
    formLengthMm.value = parsed.lengthMm ?? "";
    formWidthMm.value = parsed.widthMm ?? "";
    formHeightMm.value = parsed.heightMm ?? "";
    formWeightG.value = parsed.weightG ?? "";
    formLevel.value = parsed.level ?? "grade_2";
    formStatus.value = parsed.status ?? "draft";
    formAssignee.value = parsed.assignee ?? "";
    formNotes.value = parsed.notes ?? "";
    formOrientationNotes.value = parsed.orientationNotes ?? "";
    formOrientationDecidedBy.value = parsed.orientationDecidedBy ?? "";
    formMaterialId.value = parsed.materialId ?? null;
    formEquipmentId.value = parsed.equipmentId ?? null;
    formDirtyDraft.value = true;
    draftRecoveredNotice.value = true;
    suppressDraftWatch = false;
    return true;
  } catch {
    suppressDraftWatch = false;
    return false;
  }
}

function populateFormFromDetail(detail: TaskDetail): void {
  suppressDraftWatch = true;
  const t = detail.task;
  isCreatingNew.value = false;
  confirmDeleteId.value = null;
  formArtifactName.value = t.artifact_name;
  formTaskCode.value = t.task_code;
  formArtifactType.value = t.artifact_type;
  formLengthMm.value = t.length_mm ?? "";
  formWidthMm.value = t.width_mm ?? "";
  formHeightMm.value = t.height_mm ?? "";
  formWeightG.value = t.weight_g ?? "";
  formLevel.value = t.packaging_level;
  formStatus.value = t.status;
  formAssignee.value = t.assignee;
  formNotes.value = t.notes;
  formOrientationNotes.value = t.orientation_notes ?? "";
  formOrientationDecidedBy.value = t.orientation_decided_by ?? "";
  formMaterialId.value = t.material_id;
  formEquipmentId.value = t.equipment_id;
  trialOperator.value = t.assignee;
  populateBoxFormFromDetail(detail);
  suppressDraftWatch = false;
}

function startCreateNew(): void {
  clearTaskFormDraft();
  suppressDraftWatch = true;
  isCreatingNew.value = true;
  selectedDetail.value = null;
  confirmDeleteId.value = null;
  detailSubTab.value = "info";
  lastRppackExport.value = null;
  errorMessage.value = null;
  noticeMessage.value = null;
  revokeTrialPhotoUrls();
  revokeOrientationPhotoUrl();
  clearPendingOrientationFile();

  formArtifactName.value = "";
  formTaskCode.value = nextSuggestedTaskCode();
  formArtifactType.value = "";
  formLengthMm.value = "";
  formWidthMm.value = "";
  formHeightMm.value = "";
  formWeightG.value = "";
  formLevel.value = "grade_2";
  formStatus.value = "draft";
  formAssignee.value = "";
  formNotes.value = "";
  formOrientationNotes.value = "";
  formOrientationDecidedBy.value = "";

  const defaultMat =
    materials.value.find((m) => m.status === "active") ??
    materials.value.find((m) => m.name === "EPE-DEFAULT") ??
    materials.value[0] ??
    null;
  formMaterialId.value = defaultMat ? defaultMat.id : null;

  const defaultEq =
    equipmentList.value.find((e) => e.status === "active") ??
    equipmentList.value.find((e) => e.name === "振动刀-默认") ??
    equipmentList.value[0] ??
    null;
  formEquipmentId.value = defaultEq ? defaultEq.id : null;
  suppressDraftWatch = false;
  emit("select-task", null);
}

function buildTaskPayload(): TaskInput {
  const artifact_name = toTrimmedString(formArtifactName.value);
  if (!artifact_name) {
    throw new Error("请填写文物名称。");
  }
  const task_code = toTrimmedString(formTaskCode.value);
  if (!task_code) {
    throw new Error("请填写文物/任务编号。");
  }
  return {
    artifact_name,
    task_code,
    artifact_type: toTrimmedString(formArtifactType.value),
    length_mm: parseOptionalPositive(formLengthMm.value, "长度 (mm)"),
    width_mm: parseOptionalPositive(formWidthMm.value, "宽度 (mm)"),
    height_mm: parseOptionalPositive(formHeightMm.value, "高度 (mm)"),
    weight_g: parseOptionalPositive(formWeightG.value, "重量 (g)"),
    packaging_level: formLevel.value,
    status: isCreatingNew.value
      ? formStatus.value === "finalized" || formStatus.value === "packed"
        ? "draft"
        : formStatus.value
      : formStatus.value,
    assignee: toTrimmedString(formAssignee.value),
    notes: toTrimmedString(formNotes.value),
    orientation_notes: toTrimmedString(formOrientationNotes.value),
    orientation_decided_by: toTrimmedString(formOrientationDecidedBy.value),
    material_id: formMaterialId.value,
    equipment_id: formEquipmentId.value,
  };
}

async function selectTaskById(taskId: number): Promise<void> {
  if (selectedDetail.value?.task.id !== taskId) {
    clearTaskFormDraft();
  }
  errorMessage.value = null;
  lastRppackExport.value = null;
  lastJobSheetExport.value = null;
  try {
    const detail = await getTaskDetail(taskId);
    selectedDetail.value = detail;
    populateFormFromDetail(detail);
    clearPendingOrientationFile();
    emit("select-task", detail.task.id);
    await Promise.all([
      loadTrialPhotoThumbnails(detail),
      loadOrientationPhotoThumbnail(detail),
    ]);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function loadAll(preferredTaskId?: number | null): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  try {
    const [taskList, matList, eqList] = await Promise.all([
      listTasks(),
      listMaterials(),
      listEquipment(),
    ]);
    tasks.value = taskList;
    materials.value = matList;
    // Scanner profiles live in the equipment library for scan-model binding, not cutting device binding.
    equipmentList.value = eqList.filter((e) => e.equipment_type !== "scanner");
    const validIds = new Set(taskList.map((t) => t.id));
    batchSelectedIds.value = batchSelectedIds.value.filter((id) => validIds.has(id));

    const targetId =
      preferredTaskId ?? props.selectedTaskId ?? selectedDetail.value?.task.id ?? null;
    if (targetId !== null && taskList.some((t) => t.id === targetId)) {
      await selectTaskById(targetId);
    } else if (taskList.length > 0 && !isCreatingNew.value) {
      await selectTaskById(taskList[0].id);
    } else if (taskList.length === 0) {
      startCreateNew();
    }

    if (!initialDraftApplied && props.initialDraftJson) {
      initialDraftApplied = true;
      if (applyRecoveredTaskDraft(props.initialDraftJson)) {
        noticeMessage.value = "已自动恢复上次未保存的任务表单草稿，可继续编辑并保存。";
      }
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

async function handleSaveTask(openAfterCreate = false): Promise<void> {
  if (saving.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;

  let payload: TaskInput;
  try {
    payload = buildTaskPayload();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
    return;
  }

  saving.value = true;
  try {
    let savedDetail: TaskDetail;
    if (isCreatingNew.value || !selectedDetail.value) {
      savedDetail = await createTask(payload);
      if (orientationPendingFile.value) {
        savedDetail = await uploadTaskOrientationPhoto(
          savedDetail.task.id,
          orientationPendingFile.value
        );
        clearPendingOrientationFile();
      }
      clearTaskFormDraft();
      await loadAll(savedDetail.task.id);
      noticeMessage.value = `已创建任务「${savedDetail.task.task_code} ${savedDetail.task.artifact_name}」。`;
      emit("db-updated");
      if (openAfterCreate) {
        emit("open-task-design", savedDetail.task);
      }
    } else {
      savedDetail = await updateTask(selectedDetail.value.task.id, payload);
      if (orientationPendingFile.value) {
        savedDetail = await uploadTaskOrientationPhoto(
          savedDetail.task.id,
          orientationPendingFile.value
        );
        clearPendingOrientationFile();
      }
      clearTaskFormDraft();
      await loadAll(savedDetail.task.id);
      noticeMessage.value = `已保存任务「${savedDetail.task.task_code} ${savedDetail.task.artifact_name}」。`;
      emit("db-updated");
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    saving.value = false;
  }
}

async function handleDeleteConfirmed(taskId: number): Promise<void> {
  if (saving.value) return;
  saving.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const target = tasks.value.find((t) => t.id === taskId);
    await deleteTask(taskId);
    confirmDeleteId.value = null;
    selectedDetail.value = null;
    isCreatingNew.value = false;
    revokeTrialPhotoUrls();
    revokeOrientationPhotoUrl();
    clearPendingOrientationFile();
    await loadAll(null);
    noticeMessage.value = target
      ? `已删除任务「${target.task_code} ${target.artifact_name} (v${target.version_no})」及其本地照片。`
      : "已删除任务。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    saving.value = false;
  }
}

function handleOpenDesign(task: PackagingTask): void {
  emit("select-task", task.id);
  emit("open-task-design", task);
}

// Trial Fitting actions
function onTrialPhotoSelected(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  const lower = file.name.toLowerCase();
  if (!lower.endsWith(".jpg") && !lower.endsWith(".jpeg") && !lower.endsWith(".png")) {
    errorMessage.value = "试装照片仅支持 JPG / PNG 格式。";
    return;
  }
  clearPendingTrialFile();
  trialPendingFile.value = file;
  trialPendingPreviewUrl.value = URL.createObjectURL(file);
}

async function handleAddTrialFitting(): Promise<void> {
  if (!selectedDetail.value || busyAction.value || isTaskRunning("tasks:add-trial")) return;
  const gapVal = Number(trialGapAdjustmentMm.value);
  if (!Number.isFinite(gapVal) || gapVal < -50 || gapVal > 50) {
    errorMessage.value = "间隙修正值必须在 -50.0 到 +50.0 mm 之间。";
    return;
  }

  busyAction.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const taskId = selectedDetail.value.task.id;
    const defaultOperator = selectedDetail.value.task.assignee;
    const pendingFile = trialPendingFile.value;

    await runAsyncTask(
      {
        key: "tasks:add-trial",
        label: pendingFile ? "正在保存试装记录并上传试装照片…" : "正在保存试装记录…",
        initialProgress: pendingFile ? 30 : null,
        errorTitle: "试装记录保存失败",
        successToast: "试装记录已保存。",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async (ctx) => {
        const created = await createTrialFitting({
          task_id: taskId,
          fit_rating: trialFitRating.value,
          gap_adjustment_mm: gapVal,
          notes: toTrimmedString(trialNotes.value),
          operator: toTrimmedString(trialOperator.value) || defaultOperator,
        });
        if (pendingFile) {
          ctx.setProgress(65, "正在写入试装照片…");
          await uploadTrialFittingPhoto(created.id, pendingFile);
        }
        trialFitRating.value = "good";
        trialGapAdjustmentMm.value = 0;
        trialNotes.value = "";
        clearPendingTrialFile();
        await loadAll(taskId);
        detailSubTab.value = "trials";
        noticeMessage.value = "已保存试装记录。";
        if (pendingFile) ctx.setProgress(100);
        emit("db-updated");
      }
    );
  } finally {
    busyAction.value = false;
  }
}

async function handleDeleteTrial(trialId: number): Promise<void> {
  if (!selectedDetail.value || busyAction.value) return;
  busyAction.value = true;
  errorMessage.value = null;
  try {
    await deleteTrialFitting(trialId);
    await loadAll(selectedDetail.value.task.id);
    noticeMessage.value = "已删除该条试装记录。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busyAction.value = false;
  }
}

async function handleApplyGapAdjustment(trialId: number): Promise<void> {
  if (!selectedDetail.value || busyAction.value) return;
  busyAction.value = true;
  errorMessage.value = null;
  try {
    const updated = await applyTrialGapAdjustment(selectedDetail.value.task.id, trialId);
    await loadAll(updated.task.id);
    noticeMessage.value = `已将试装间隙修正值应用到设计（当前全局外扩 ${updated.project.offset_mm.toFixed(
      2
    )} mm），打开设计即可重新计算轮廓与分层。`;
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busyAction.value = false;
  }
}

function openTrialPhotoLightbox(trialId: number, caption: string): void {
  const url = trialPhotoUrls.value[trialId];
  if (!url) return;
  lightboxPhotoUrl.value = url;
  lightboxCaption.value = caption;
}

// Placement orientation photo handlers (record only; decided by conservators)
async function onOrientationPhotoSelected(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  const lower = file.name.toLowerCase();
  if (!lower.endsWith(".jpg") && !lower.endsWith(".jpeg") && !lower.endsWith(".png")) {
    errorMessage.value = "摆放朝向照片仅支持 JPG / PNG 格式。";
    return;
  }
  errorMessage.value = null;
  if (isCreatingNew.value || !selectedDetail.value) {
    clearPendingOrientationFile();
    orientationPendingFile.value = file;
    orientationPendingPreviewUrl.value = URL.createObjectURL(file);
    return;
  }
  if (isSelectedLocked.value || orientationPhotoBusy.value) return;
  orientationPhotoBusy.value = true;
  try {
    const updated = await uploadTaskOrientationPhoto(selectedDetail.value.task.id, file);
    selectedDetail.value = updated;
    await loadOrientationPhotoThumbnail(updated);
    const idx = tasks.value.findIndex((t) => t.id === updated.task.id);
    if (idx >= 0) tasks.value[idx] = updated.task;
    noticeMessage.value = `已上传摆放朝向照片「${updated.task.orientation_photo_filename || file.name}」（将随作业单 PDF 一并带出）。`;
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    orientationPhotoBusy.value = false;
  }
}

async function handleClearOrientationPhoto(): Promise<void> {
  if (orientationPendingFile.value) {
    clearPendingOrientationFile();
    return;
  }
  if (!selectedDetail.value || isSelectedLocked.value || orientationPhotoBusy.value) return;
  orientationPhotoBusy.value = true;
  errorMessage.value = null;
  try {
    const updated = await clearTaskOrientationPhoto(selectedDetail.value.task.id);
    selectedDetail.value = updated;
    revokeOrientationPhotoUrl();
    const idx = tasks.value.findIndex((t) => t.id === updated.task.id);
    if (idx >= 0) tasks.value[idx] = updated.task;
    noticeMessage.value = "已清除摆放朝向照片。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    orientationPhotoBusy.value = false;
  }
}

function openOrientationPhotoLightbox(): void {
  const url = orientationPendingPreviewUrl.value ?? orientationPhotoUrl.value;
  if (!url) return;
  lightboxPhotoUrl.value = url;
  const decidedBy = toTrimmedString(formOrientationDecidedBy.value);
  lightboxCaption.value = decidedBy
    ? `摆放朝向参考照片 · 决定人：${decidedBy}（由文物保护人员决定）`
    : "摆放朝向参考照片（由文物保护人员决定）";
}

// Finalization workflow (with strict material status validation & audit trail)
async function openFinalizeModal(): Promise<void> {
  if (!selectedDetail.value) return;
  finalizeActor.value = selectedDetail.value.task.assignee;
  finalizeForceUnfinalized.value = false;
  finalizeOverrideReason.value = "";
  finalizeModalError.value = null;
  finalizeReport.value = null;
  showFinalizeModal.value = true;
  finalizeChecking.value = true;
  try {
    finalizeReport.value = await checkTaskRationality(selectedDetail.value.task.id);
  } catch (err) {
    finalizeModalError.value = err instanceof Error ? err.message : String(err);
  } finally {
    finalizeChecking.value = false;
  }
}

async function handleConfirmFinalize(): Promise<void> {
  if (!selectedDetail.value || busyAction.value) return;
  finalizeModalError.value = null;
  busyAction.value = true;
  try {
    const updated = await finalizeTask({
      task_id: selectedDetail.value.task.id,
      actor: toTrimmedString(finalizeActor.value),
      force_unfinalized: !isBoundMaterialFinalized.value && finalizeForceUnfinalized.value,
      override_reason: toTrimmedString(finalizeOverrideReason.value),
      acknowledge_yellow:
        (finalizeReport.value?.yellow_count ?? 0) > 0 && finalizeForceUnfinalized.value,
    });
    showFinalizeModal.value = false;
    await loadAll(updated.task.id);
    detailSubTab.value = "audit";
    noticeMessage.value = updated.task.finalize_forced
      ? `任务「${updated.task.task_code}」已强制通过未定版材料校验并定稿锁定（理由已永久留痕）。`
      : `任务「${updated.task.task_code}」已通过材料校验并定稿锁定。`;
    emit("db-updated");
  } catch (err) {
    finalizeModalError.value = err instanceof Error ? err.message : String(err);
  } finally {
    busyAction.value = false;
  }
}

async function handleMarkPacked(): Promise<void> {
  if (!selectedDetail.value || busyAction.value) return;
  busyAction.value = true;
  errorMessage.value = null;
  try {
    const updated = await markTaskPacked(
      selectedDetail.value.task.id,
      selectedDetail.value.task.assignee
    );
    await loadAll(updated.task.id);
    noticeMessage.value = `任务「${updated.task.task_code}」已标记为「已装箱」。`;
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busyAction.value = false;
  }
}

// Create new version from locked task
function openNewVersionModal(): void {
  if (!selectedDetail.value) return;
  newVersionActor.value = selectedDetail.value.task.assignee;
  newVersionNote.value = "";
  showNewVersionModal.value = true;
}

async function handleConfirmNewVersion(): Promise<void> {
  if (!selectedDetail.value || busyAction.value || isTaskRunning("tasks:new-version")) return;
  busyAction.value = true;
  errorMessage.value = null;
  try {
    const sourceId = selectedDetail.value.task.id;
    await runAsyncTask(
      {
        key: "tasks:new-version",
        label: "正在复制照片与设计参数并创建新版本…",
        errorTitle: "新建版本失败",
        successToast: (nextDetail) => `已新建可编辑版本 v${nextDetail.task.version_no}。`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const nextDetail = await createTaskVersion(
          sourceId,
          toTrimmedString(newVersionActor.value),
          toTrimmedString(newVersionNote.value)
        );
        showNewVersionModal.value = false;
        await loadAll(nextDetail.task.id);
        detailSubTab.value = "info";
        noticeMessage.value = `已新建可编辑版本 v${nextDetail.task.version_no}（继承全部取型、分层与排版设计状态）。`;
        emit("db-updated");
        return nextDetail;
      }
    );
  } finally {
    busyAction.value = false;
  }
}

// .rppack Export & Import
async function handleExportRppack(): Promise<void> {
  if (!selectedDetail.value || busyAction.value || isTaskRunning("rppack:export")) return;
  const t = selectedDetail.value.task;
  errorMessage.value = null;
  noticeMessage.value = null;
  lastRppackExport.value = null;

  busyAction.value = true;
  try {
    const defaultName = `${t.task_code}_${t.artifact_name}_v${t.version_no}.rppack`;
    const savePath = await pickRppackSavePath(defaultName);
    if (!savePath) return;

    await runAsyncTask(
      {
        key: "rppack:export",
        label: "正在打包导出 .rppack 项目文件（含照片、图纸与作业单）…",
        errorTitle: ".rppack 项目文件导出失败",
        successToast: (res) =>
          `已导出项目文件（${formatFileSize(res.file_size_bytes)}，含 ${res.drawing_count} 份图纸）。`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res = await exportTaskRppack(t.id, savePath);
        lastRppackExport.value = res;
        await loadAll(t.id);
        noticeMessage.value = `已导出项目文件 .rppack（${formatFileSize(
          res.file_size_bytes
        )}，含 ${res.drawing_count} 份图纸、${res.has_job_sheet ? "1 份作业单 PDF" : "无作业单"}、${
          res.trial_count
        } 条试装记录）。`;
        emit("db-updated");
        return res;
      }
    );
  } finally {
    busyAction.value = false;
  }
}

async function handleImportRppack(): Promise<void> {
  if (busyAction.value || isTaskRunning("rppack:import")) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  lastRppackExport.value = null;

  busyAction.value = true;
  try {
    const openPath = await pickRppackOpenPath();
    if (!openPath) return;

    await runAsyncTask(
      {
        key: "rppack:import",
        label: "正在核验文件完整性并导入 .rppack 项目包…",
        errorTitle: ".rppack 项目文件导入失败",
        successToast: (res) =>
          `已恢复任务「${res.detail.task.task_code} ${res.detail.task.artifact_name} v${res.detail.task.version_no}」。`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res = await importTaskRppack(openPath);
        await loadAll(res.detail.task.id);
        detailSubTab.value = "info";
        const extras: string[] = [];
        if (res.material_created) extras.push("已自动补建绑定材料档案");
        if (res.equipment_created) extras.push("已自动补建绑定设备档案");
        if (res.uid_reassigned) extras.push("已生成新本地 UID 以避免冲突");
        const extraText = extras.length ? `（${extras.join("；")}）` : "";
        noticeMessage.value = `已从「${res.source_filename}」完整恢复任务「${res.detail.task.task_code} ${res.detail.task.artifact_name} v${res.detail.task.version_no}」${extraText}。`;
        emit("db-updated");
        return res;
      }
    );
  } finally {
    busyAction.value = false;
  }
}

watch(
  () => props.selectedTaskId,
  (nextId) => {
    if (nextId !== null && nextId !== undefined && nextId !== selectedDetail.value?.task.id) {
      if (tasks.value.some((t) => t.id === nextId)) {
        void selectTaskById(nextId);
      }
    }
  }
);

watch(
  () => props.initialSubTab,
  (nextSub) => {
    if (nextSub) {
      detailSubTab.value = nextSub;
    }
  },
  { immediate: true }
);

watch(
  [
    formArtifactName,
    formTaskCode,
    formArtifactType,
    formLengthMm,
    formWidthMm,
    formHeightMm,
    formWeightG,
    formLevel,
    formStatus,
    formAssignee,
    formNotes,
    formOrientationNotes,
    formOrientationDecidedBy,
    formMaterialId,
    formEquipmentId,
  ],
  () => {
    scheduleTaskFormDraftSave();
  }
);

watch(boxUniformBuffer, (isUniform) => {
  if (isUniform) {
    boxVerticalBufferMm.value = boxSideBufferMm.value;
  }
});

watch(boxSideBufferMm, (val) => {
  if (boxUniformBuffer.value) {
    boxVerticalBufferMm.value = val;
  }
});

watch(
  [
    boxLinerLengthMm,
    boxLinerWidthMm,
    boxLinerHeightMm,
    boxSideBufferMm,
    boxVerticalBufferMm,
    boxWallThicknessMm,
    boxLidHeightPct,
    boxSelectedType,
    boxLabelOrientation,
    boxLabelFragile,
  ],
  () => {
    if (!suppressDraftWatch) {
      boxDirty.value = true;
    }
  }
);

onMounted(() => {
  const focus = props.focusScanSignal;
  if (focus && focus.taskId) {
    void loadAll(focus.taskId).then(() => {
      detailSubTab.value = "scan";
    });
  } else {
    void loadAll(props.selectedTaskId ?? null);
  }
});

watch(
  () => props.focusScanSignal?.token,
  () => {
    const focus = props.focusScanSignal;
    if (focus && focus.taskId) {
      void loadAll(focus.taskId).then(() => {
        detailSubTab.value = "scan";
      });
    }
  }
);

onBeforeUnmount(() => {
  flushTaskFormDraftNow();
  revokeTrialPhotoUrls();
  clearPendingTrialFile();
  revokeOrientationPhotoUrl();
  clearPendingOrientationFile();
});
</script>

<template>
  <div class="tasks-layout">
    <!-- Left column: Tasks list, filters, and .rppack import -->
    <section class="list-column">
      <div class="column-header">
        <div>
          <h2 class="column-title">包装设计任务</h2>
          <p class="column-sub">
            管理文物包装任务全流程、绑定取型/分层/材料/设备设计状态、试装记录与本地 .rppack 项目文件（单位 mm）
          </p>
        </div>
        <div class="header-actions">
          <button
            type="button"
            :class="batchSelectedIds.length > 0 ? 'btn-batch-nest active' : 'btn-secondary'"
            :disabled="busyAction || tasks.length === 0"
            title="勾选多个任务后按材料与板厚拼板排版、分摊耗材成本并导出 DXF"
            @click="handleOpenMultiTaskNesting"
          >
            {{
              batchSelectedIds.length > 0
                ? `多任务拼板 (${batchSelectedIds.length})`
                : "多任务拼板"
            }}
          </button>
          <button
            type="button"
            class="btn-secondary"
            :disabled="busyAction || tasks.length === 0"
            @click="openLabelPrintModal()"
          >
            {{
              batchSelectedIds.length > 0
                ? `批量打印标签 (${batchSelectedIds.length})`
                : "打印标签 PDF"
            }}
          </button>
          <ActionButton
            type="button"
            class="btn-secondary"
            task-key="rppack:import"
            :disabled="busyAction"
            loading-text="导入中…"
            @click="handleImportRppack"
          >
            导入 .rppack
          </ActionButton>
          <button
            type="button"
            class="btn-secondary"
            @click="emit('open-wizard')"
          >
            向导建任务
          </button>
          <button type="button" class="btn-primary" @click="startCreateNew">
            + 新建任务
          </button>
        </div>
      </div>

      <div class="filter-bar">
        <input
          v-model="searchKeyword"
          type="search"
          class="search-input"
          placeholder="搜索文物名称、编号、类型、负责人、材料或设备…"
        />
        <select v-model="filterStatus" class="filter-select" aria-label="按任务状态筛选">
          <option value="all">全部状态</option>
          <option value="draft">草稿</option>
          <option value="designing">设计中</option>
          <option value="trial_pending">待试装</option>
          <option value="finalized">已定稿</option>
          <option value="packed">已装箱</option>
        </select>
        <select v-model="filterLevel" class="filter-select" aria-label="按包装等级筛选">
          <option value="all">全部等级</option>
          <option value="grade_1">一级（珍贵文物）</option>
          <option value="grade_2">二级（外展运输）</option>
          <option value="grade_3">三级（馆内周转）</option>
          <option value="custom">定制级</option>
        </select>
        <span class="stats-pill">
          共 {{ taskStats.total }} 项 · 进行中 {{ taskStats.active }} · 已定稿 {{ taskStats.finalized }} · 已装箱 {{ taskStats.packed }}
        </span>
      </div>

      <div v-if="noticeMessage" class="banner banner-ok">
        {{ noticeMessage }}
      </div>
      <div v-if="errorMessage" class="banner banner-err">
        {{ errorMessage }}
      </div>

      <div class="table-wrap">
        <div v-if="loading" class="empty-state">正在加载任务列表…</div>
        <div v-else-if="filteredTasks.length === 0" class="empty-state">
          <p class="empty-state-title">暂无匹配的包装设计任务</p>
          <p class="empty-state-desc">
            点击右上角「+ 新建任务」开始，或点击「导入 .rppack」恢复其他机器导出的项目文件。
          </p>
        </div>
        <table v-else class="data-table">
          <thead>
            <tr>
              <th class="col-check">
                <input
                  type="checkbox"
                  :checked="allFilteredChecked"
                  aria-label="全选当前任务用于批量标签打印"
                  title="全选/取消全选用于批量打印标签"
                  @change="toggleBatchSelectAll"
                />
              </th>
              <th>编号 / 版本</th>
              <th>文物名称 / 类型</th>
              <th>器物尺寸 / 重量</th>
              <th>箱体 / 单元外尺寸</th>
              <th>包装等级</th>
              <th>状态</th>
              <th>设计进度</th>
              <th>绑定材料 / 设备</th>
              <th>负责人</th>
              <th class="col-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="task in filteredTasks"
              :key="task.id"
              :class="[
                'data-row',
                { active: !isCreatingNew && selectedTask?.id === task.id },
              ]"
              @click="selectTaskById(task.id)"
            >
              <td class="col-check" @click.stop>
                <input
                  type="checkbox"
                  :checked="batchSelectedIds.includes(task.id)"
                  :aria-label="`选择任务 ${task.task_code} 打印标签`"
                  @change="toggleBatchSelectTask(task.id)"
                />
              </td>
              <td class="cell-code">
                <div class="code-line">
                  <span class="mono-code">{{ task.task_code }}</span>
                  <span class="version-chip">v{{ task.version_no }}</span>
                  <span v-if="task.is_locked" class="lock-chip" title="已定稿锁定">🔒</span>
                </div>
              </td>
              <td>
                <div class="artifact-name" :title="task.artifact_name">{{ task.artifact_name }}</div>
                <div class="sub-text">{{ task.artifact_type || "未填类型" }}</div>
              </td>
              <td>
                <div class="mono-dim">{{ formatDims(task) }}</div>
                <div class="sub-text">{{ formatWeight(task.weight_g) }}</div>
              </td>
              <td>
                <template v-if="task.has_box_design">
                  <div class="mono-dim">{{ formatBoxOuterDims(task) }}</div>
                  <div class="sub-text">
                    <span :class="['box-type-mini', { 'box-over': task.box_type === 'over_limit' || (task.weight_g ?? 0) > 500000 }]">
                      {{ BOX_TYPE_SHORT_LABELS[task.box_type] || "已算箱" }}
                    </span>
                  </div>
                </template>
                <span v-else class="sub-text">未计算</span>
              </td>
              <td>
                <span :class="['level-pill', `level-${task.packaging_level}`]">
                  {{ LEVEL_LABELS[task.packaging_level] }}
                </span>
              </td>
              <td>
                <span :class="['status-pill', `status-${task.status}`]">
                  {{ STATUS_LABELS[task.status] }}
                </span>
                <div v-if="task.finalize_forced" class="forced-mini">强制通过</div>
              </td>
              <td>
                <div class="progress-dots">
                  <span :class="['dot', { on: task.has_photo }]" title="原始照片">照</span>
                  <span :class="['dot', { on: task.has_contour }]" title="轮廓提取">廓</span>
                  <span :class="['dot', { on: task.has_layer_plan }]" title="分层内衬">层</span>
                  <span :class="['dot', { on: task.has_nesting }]" title="整板排版">排</span>
                  <span :class="['dot', { on: task.has_box_design }]" title="箱体/囊匣尺寸">箱</span>
                  <span v-if="task.trial_count > 0" class="trial-count-chip">
                    试装 {{ task.trial_count }}
                  </span>
                </div>
              </td>
              <td>
                <div class="binding-line">
                  <span>{{ task.material_name || "未绑定材料" }}</span>
                  <span
                    v-if="task.material_status && task.material_status !== 'active'"
                    class="warn-tag"
                  >
                    {{ task.material_status === "draft" ? "未定版" : "停用" }}
                  </span>
                </div>
                <div class="sub-text">{{ task.equipment_name || "未绑定设备" }}</div>
                <div v-if="task.material_area_mm2 !== null" class="sub-text cost-inline-tag">
                  耗材 {{ (task.material_area_mm2 / 1_000_000).toFixed(4) }} ㎡
                  <template v-if="task.material_cost_cny !== null">
                    · ¥{{ task.material_cost_cny.toFixed(2) }}
                  </template>
                </div>
              </td>
              <td>{{ task.assignee || "—" }}</td>
              <td class="col-actions" @click.stop>
                <button
                  type="button"
                  class="btn-link"
                  @click="handleOpenDesign(task)"
                >
                  打开设计
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Right resizable detail pane -->
    <ResizableRightPane
      storage-key="tasks"
      :title="isCreatingNew ? '新建包装任务' : selectedTask ? `${selectedTask.task_code} · v${selectedTask.version_no}` : '任务详情'"
      :default-width="420"
      :min-width="360"
      :max-width="720"
    >
      <div class="pane-content">
        <!-- Existing Task Header & Quick Workflow Actions -->
        <div v-if="!isCreatingNew && selectedDetail" class="detail-header-card">
          <div class="detail-title-row">
            <div>
              <div class="detail-code-row">
                <span class="mono-code">{{ selectedDetail.task.task_code }}</span>
                <span class="version-chip">v{{ selectedDetail.task.version_no }}</span>
                <span :class="['status-pill', `status-${selectedDetail.task.status}`]">
                  {{ STATUS_LABELS[selectedDetail.task.status] }}
                </span>
              </div>
              <h3 class="detail-name">{{ selectedDetail.task.artifact_name }}</h3>
            </div>
          </div>

          <div v-if="isSelectedLocked" class="lock-banner">
            <strong>🔒 设计已定稿锁定</strong>
            <span>
              当前版本不可直接修改设计参数或任务信息；如需调整，请点击下方「新建版本」。
            </span>
          </div>

          <div class="action-grid">
            <button
              type="button"
              class="btn-primary"
              @click="handleOpenDesign(selectedDetail.task)"
            >
              {{ isSelectedLocked ? "查看设计（只读）" : "打开设计（取型/分层/排版）" }}
            </button>
            <ActionButton
              type="button"
              class="btn-secondary"
              task-key="rppack:export"
              :disabled="busyAction"
              loading-text="导出中…"
              @click="handleExportRppack"
            >
              导出 .rppack
            </ActionButton>
            <button
              type="button"
              class="btn-secondary"
              :disabled="busyAction"
              @click="openLabelPrintModal([selectedDetail.task.id])"
            >
              打印标签 PDF
            </button>
            <ActionButton
              type="button"
              class="btn-secondary"
              task-key="tasks:jobsheet"
              :disabled="busyAction"
              loading-text="生成中…"
              @click="handleExportTaskJobSheet"
            >
              导出作业单 PDF
            </ActionButton>

            <button
              v-if="!isSelectedLocked"
              type="button"
              class="btn-finalize"
              :disabled="busyAction"
              @click="openFinalizeModal"
            >
              定稿并锁定设计
            </button>
            <button
              v-else
              type="button"
              class="btn-version"
              :disabled="busyAction"
              @click="openNewVersionModal"
            >
              新建版本（v{{ maxVersionInGroup + 1 }}）
            </button>

            <button
              v-if="selectedDetail.task.status === 'finalized'"
              type="button"
              class="btn-packed"
              :disabled="busyAction"
              @click="handleMarkPacked"
            >
              标记已装箱
            </button>
          </div>

          <div v-if="lastRppackExport" class="export-summary-box">
            <div class="export-summary-title">已导出项目文件 (.rppack)</div>
            <div class="export-summary-path">{{ lastRppackExport.file_path }}</div>
            <div class="export-summary-meta">
              {{ formatFileSize(lastRppackExport.file_size_bytes) }} ·
              照片 {{ lastRppackExport.has_original_photo ? "已打包" : "无" }} ·
              图纸 {{ lastRppackExport.drawing_count }} 份 ·
              作业单 {{ lastRppackExport.has_job_sheet ? "已含 PDF" : "无" }} ·
              试装 {{ lastRppackExport.trial_count }} 条
            </div>
          </div>

          <!-- Version Switcher if multiple versions exist -->
          <div v-if="selectedDetail.versions.length > 1" class="version-bar">
            <span class="version-bar-label">版本历史：</span>
            <div class="version-pills">
              <button
                v-for="ver in selectedDetail.versions"
                :key="ver.id"
                type="button"
                :class="[
                  'ver-switch-btn',
                  { active: ver.id === selectedDetail.task.id },
                ]"
                @click="selectTaskById(ver.id)"
              >
                v{{ ver.version_no }} · {{ STATUS_LABELS[ver.status] }}
              </button>
            </div>
          </div>

          <!-- Sub-tabs -->
          <div class="subtabs">
            <button
              type="button"
              :class="['subtab-btn', { active: detailSubTab === 'info' }]"
              @click="detailSubTab = 'info'"
            >
              基本信息
            </button>
            <button
              type="button"
              :class="['subtab-btn', { active: detailSubTab === 'scan' }]"
              @click="detailSubTab = 'scan'"
            >
              三维扫描
            </button>
            <button
              type="button"
              :class="['subtab-btn', { active: detailSubTab === 'box' }]"
              @click="detailSubTab = 'box'"
            >
              箱体 / 囊匣{{ selectedDetail.task.has_box_design ? " ✓" : "" }}
            </button>
            <button
              type="button"
              :class="['subtab-btn', { active: detailSubTab === 'trials' }]"
              @click="detailSubTab = 'trials'"
            >
              试装 ({{ selectedDetail.trial_fittings.length }})
            </button>
            <button
              type="button"
              :class="['subtab-btn', { active: detailSubTab === 'audit' }]"
              @click="detailSubTab = 'audit'"
            >
              留痕 ({{ selectedDetail.audit_logs.length }})
            </button>
          </div>
        </div>

        <!-- SUB-TAB 1: Create / Edit Task Info & Design Binding -->
        <form
          v-if="isCreatingNew || detailSubTab === 'info'"
          class="task-form"
          @submit.prevent="handleSaveTask(false)"
        >
          <fieldset :disabled="isSelectedLocked || saving" class="form-fieldset">
            <div class="form-row-2">
              <label class="field">
                <span class="field-label">文物名称 <em class="req">*</em></span>
                <input
                  v-model="formArtifactName"
                  type="text"
                  class="input"
                  placeholder="例如：西周青铜鼎"
                  required
                />
              </label>
              <label class="field">
                <span class="field-label">文物/任务编号 <em class="req">*</em></span>
                <input
                  v-model="formTaskCode"
                  type="text"
                  class="input"
                  placeholder="例如：RP-2026-001"
                  required
                />
              </label>
            </div>

            <div class="form-row-2">
              <label class="field">
                <span class="field-label">文物类型</span>
                <input
                  v-model="formArtifactType"
                  type="text"
                  class="input"
                  list="artifact-type-list"
                  placeholder="如：青铜器、陶瓷器、玉器"
                />
                <datalist id="artifact-type-list">
                  <option v-for="opt in ARTIFACT_TYPE_SUGGESTIONS" :key="opt" :value="opt" />
                </datalist>
              </label>
              <label class="field">
                <span class="field-label">负责人</span>
                <input
                  v-model="formAssignee"
                  type="text"
                  class="input"
                  placeholder="例如：张工"
                />
              </label>
            </div>

            <div class="form-row-3">
              <label class="field">
                <span class="field-label">长 (mm)</span>
                <input
                  v-model="formLengthMm"
                  type="number"
                  step="0.1"
                  min="0"
                  class="input"
                  placeholder="mm"
                />
              </label>
              <label class="field">
                <span class="field-label">宽 (mm)</span>
                <input
                  v-model="formWidthMm"
                  type="number"
                  step="0.1"
                  min="0"
                  class="input"
                  placeholder="mm"
                />
              </label>
              <label class="field">
                <span class="field-label">高 (mm)</span>
                <input
                  v-model="formHeightMm"
                  type="number"
                  step="0.1"
                  min="0"
                  class="input"
                  placeholder="mm"
                />
              </label>
            </div>

            <div class="form-row-2">
              <label class="field">
                <span class="field-label">重量 (g)</span>
                <input
                  v-model="formWeightG"
                  type="number"
                  step="0.1"
                  min="0"
                  class="input"
                  placeholder="单位：克 (g)"
                />
              </label>
              <label class="field">
                <span class="field-label">包装等级</span>
                <select v-model="formLevel" class="input">
                  <option value="grade_1">一级（珍贵文物/特级防震）</option>
                  <option value="grade_2">二级（外展长途运输）</option>
                  <option value="grade_3">三级（馆内/常规周转）</option>
                  <option value="custom">定制级</option>
                </select>
              </label>
            </div>

            <div class="form-row-2">
              <label class="field">
                <span class="field-label">任务状态</span>
                <select v-model="formStatus" class="input">
                  <option value="draft">草稿</option>
                  <option value="designing">设计中</option>
                  <option value="trial_pending">待试装</option>
                  <option v-if="formStatus === 'finalized'" value="finalized" disabled>
                    已定稿（通过定稿流程）
                  </option>
                  <option v-if="formStatus === 'packed'" value="packed" disabled>
                    已装箱（已定稿锁定）
                  </option>
                </select>
              </label>
              <label class="field">
                <span class="field-label">绑定设备</span>
                <select v-model="formEquipmentId" class="input">
                  <option :value="null">未指定设备</option>
                  <option v-for="eq in equipmentList" :key="eq.id" :value="eq.id">
                    {{ eq.name }}（{{ eq.bed_length_mm }}×{{ eq.bed_width_mm }} mm）
                  </option>
                </select>
              </label>
            </div>

            <label class="field">
              <span class="field-label">绑定内衬材料</span>
              <select v-model="formMaterialId" class="input">
                <option :value="null">未指定材料</option>
                <option v-for="mat in materials" :key="mat.id" :value="mat.id">
                  {{ mat.name }} — {{ MATERIAL_STATUS_LABELS[mat.status] }}（板厚 {{ mat.thickness_specs_mm.join("/") }} mm）
                </option>
              </select>
              <span
                v-if="
                  formMaterialId !== null &&
                  materials.find((m) => m.id === formMaterialId)?.status !== 'active'
                "
                class="field-warn"
              >
                提示：该材料当前为「未定版/停用」状态，定稿时将被拦截（强制通过须填理由并留痕）。
              </span>
            </label>

            <label class="field">
              <span class="field-label">任务备注</span>
              <textarea
                v-model="formNotes"
                rows="2"
                class="input textarea"
                placeholder="记录文物脆弱部位、温湿度/防震特殊要求等…"
              />
            </label>

            <!-- Placement Orientation Record (Record only, never recommend; decided by conservators) -->
            <div class="orientation-record-card">
              <div class="orientation-card-head">
                <span class="orientation-card-title">摆放朝向记录（随作业单带出）</span>
                <span class="orientation-policy-badge">仅记录不建议 · 由文物保护人员决定</span>
              </div>
              <p class="orientation-disclaimer">
                本软件仅如实记录文物装箱摆放朝向，<strong>不提供任何朝向建议</strong>；摆放朝向须由文物保护人员根据文物保存状况、病害分布与受力特征评估决定。
              </p>

              <label class="field">
                <span class="field-label">摆放朝向说明</span>
                <textarea
                  v-model="formOrientationNotes"
                  rows="2"
                  class="input textarea"
                  placeholder="例如：正立摆放、器口朝上，彩绘剥落面朝向箱体正面（+Y 方向），避免受压…"
                />
              </label>

              <label class="field">
                <span class="field-label">朝向决定人（文物保护人员）</span>
                <input
                  v-model="formOrientationDecidedBy"
                  type="text"
                  class="input"
                  placeholder="填写决定摆放朝向的文物保护人员姓名/部门"
                />
              </label>

              <div class="field">
                <span class="field-label">摆放朝向参考照片（JPG / PNG）</span>
                <input
                  ref="orientationFileInputRef"
                  type="file"
                  accept="image/jpeg,image/png,.jpg,.jpeg,.png"
                  class="hidden-file-input"
                  @change="onOrientationPhotoSelected"
                />
                <div class="orientation-photo-row">
                  <button
                    type="button"
                    class="btn-secondary btn-sm"
                    :disabled="isSelectedLocked || saving || orientationPhotoBusy"
                    @click="orientationFileInputRef?.click()"
                  >
                    {{
                      orientationPhotoBusy
                        ? "上传中…"
                        : orientationPendingPreviewUrl || orientationPhotoUrl
                          ? "更换朝向照片"
                          : "上传朝向照片"
                    }}
                  </button>
                  <button
                    v-if="orientationPendingPreviewUrl || orientationPhotoUrl"
                    type="button"
                    class="btn-link btn-danger-link"
                    :disabled="isSelectedLocked || saving || orientationPhotoBusy"
                    @click="handleClearOrientationPhoto"
                  >
                    移除照片
                  </button>
                  <span class="orientation-photo-name">
                    {{
                      orientationPendingFile
                        ? `${orientationPendingFile.name}（保存任务后写入）`
                        : selectedDetail?.task.orientation_photo_filename || "未上传照片"
                    }}
                  </span>
                </div>

                <div
                  v-if="orientationPendingPreviewUrl || orientationPhotoUrl"
                  class="orientation-thumb-wrap"
                >
                  <img
                    :src="orientationPendingPreviewUrl || orientationPhotoUrl || ''"
                    alt="摆放朝向参考照片"
                    class="orientation-thumb"
                    title="点击放大查看朝向照片"
                    @click="openOrientationPhotoLightbox"
                  />
                  <span class="orientation-thumb-hint">点击照片可放大预览 · 导出作业单 PDF 时自动附带</span>
                </div>
              </div>
            </div>
          </fieldset>

          <!-- Bound Design State Summary -->
          <div v-if="!isCreatingNew && selectedDetail" class="design-summary-card">
            <div class="card-section-title">已绑定的设计状态快照（mm）</div>
            <div class="kv-grid">
              <div class="kv-item">
                <span class="kv-label">原始照片</span>
                <span class="kv-val">{{ selectedDetail.project.photo_filename || "未导入" }}</span>
              </div>
              <div class="kv-item">
                <span class="kv-label">标定比例</span>
                <span class="kv-val">
                  {{
                    selectedDetail.project.px_per_mm
                      ? `${selectedDetail.project.px_per_mm.toFixed(3)} px/mm (${
                          selectedDetail.project.calibration_mode === "marker_pads"
                            ? "独立标记板"
                            : selectedDetail.project.calibration_mode === "auto"
                              ? "整板标定"
                              : "手动两点"
                        })`
                      : "未标定"
                  }}
                </span>
              </div>
              <div class="kv-item">
                <span class="kv-label">全局外扩 / 容差</span>
                <span class="kv-val">
                  {{ selectedDetail.project.offset_mm.toFixed(2) }} mm / ±{{
                    selectedDetail.project.tolerance_mm.toFixed(2)
                  }} mm
                </span>
              </div>
              <div class="kv-item">
                <span class="kv-label">轮廓与分层</span>
                <span class="kv-val">
                  {{ selectedDetail.task.has_contour ? "已提轮廓" : "无轮廓" }} ·
                  {{ selectedDetail.task.has_layer_plan ? "已分层" : "未分层" }} ·
                  {{ selectedDetail.task.has_nesting ? "已排版" : "未排版" }}
                </span>
              </div>
            </div>
          </div>

          <!-- Saved Box / Clamshell Result Summary inside Info Tab -->
          <div v-if="!isCreatingNew && selectedDetail" class="design-summary-card box-summary-card">
            <div class="box-summary-head">
              <div class="card-section-title" style="margin: 0;">箱体 / 囊匣计算结果（GB/T 23862 · mm）</div>
              <button type="button" class="btn-link" @click="detailSubTab = 'box'">
                {{ isSelectedLocked ? "查看计算公式 →" : "配置 / 编辑箱体 →" }}
              </button>
            </div>
            <template v-if="savedBoxDesign">
              <div class="kv-grid" style="margin-top: 8px;">
                <div class="kv-item">
                  <span class="kv-label">包装单元外尺寸（供外箱装载）</span>
                  <span class="kv-val mono-val">
                    {{ savedBoxDesign.outer_mm.length_mm.toFixed(1) }} ×
                    {{ savedBoxDesign.outer_mm.width_mm.toFixed(1) }} ×
                    {{ savedBoxDesign.outer_mm.height_mm.toFixed(1) }} mm
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">箱体内尺寸</span>
                  <span class="kv-val mono-val">
                    {{ savedBoxDesign.inner_mm.length_mm.toFixed(1) }} ×
                    {{ savedBoxDesign.inner_mm.width_mm.toFixed(1) }} ×
                    {{ savedBoxDesign.inner_mm.height_mm.toFixed(1) }} mm
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">箱型 / 分档</span>
                  <span class="kv-val">
                    {{ savedBoxDesign.selected_box_label }}（{{ savedBoxDesign.tier_range_label }}）
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">箱盖 / 箱身外高</span>
                  <span class="kv-val mono-val">
                    {{ savedBoxDesign.lid_split_mm.lid_outer_height_mm.toFixed(1) }} /
                    {{ savedBoxDesign.lid_split_mm.base_outer_height_mm.toFixed(1) }} mm（{{
                      savedBoxDesign.lid_split_mm.lid_height_pct.toFixed(1)
                    }}%）
                  </span>
                </div>
              </div>
              <div v-if="savedBoxDesign.over_limit" class="box-alert-danger" style="margin-top: 8px;">
                ⚠️ 超档警告：任务重量超过 GB/T 23862 滑木箱上限（500 kg），请采用专项重型结构箱并校核吊装承重。
              </div>
            </template>
            <div v-else class="sub-text" style="margin-top: 6px;">
              尚未保存箱体/囊匣计算结果。点击右上角「配置 / 编辑箱体」计算内外尺寸并写入任务与作业单 PDF。
            </div>
          </div>

          <!-- Material Cost Allocation Summary (material cost only, no labor) -->
          <div v-if="!isCreatingNew && selectedDetail" class="design-summary-card cost-summary-card">
            <div class="box-summary-head">
              <div class="card-section-title" style="margin: 0;">
                耗材分摊与材料成本（仅材料费 · 不含人工）
              </div>
              <button
                v-if="selectedDetail.task.cost_source_batch_id !== null"
                type="button"
                class="btn-link"
                @click="handleOpenBatchRecord(selectedDetail.task.cost_source_batch_id)"
              >
                回看批次 {{ selectedDetail.task.cost_source_batch_code || `#${selectedDetail.task.cost_source_batch_id}` }} →
              </button>
              <button
                v-else
                type="button"
                class="btn-link"
                @click="emit('open-batch-nesting', [selectedDetail.task.id])"
              >
                去多任务拼板 →
              </button>
            </div>
            <template v-if="selectedDetail.task.material_area_mm2 !== null">
              <div class="kv-grid" style="margin-top: 8px;">
                <div class="kv-item">
                  <span class="kv-label">分摊耗材面积</span>
                  <span class="kv-val mono-val">
                    {{ (selectedDetail.task.material_area_mm2 / 1_000_000).toFixed(4) }} ㎡
                    ({{ selectedDetail.task.material_area_mm2.toFixed(0) }} mm²)
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">材料成本（不含人工）</span>
                  <span class="kv-val mono-val cost-highlight">
                    {{
                      selectedDetail.task.material_cost_cny !== null
                        ? `¥${selectedDetail.task.material_cost_cny.toFixed(2)}`
                        : "未设材料单价"
                    }}
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">核算材料 / 单价</span>
                  <span class="kv-val">
                    {{ selectedDetail.task.cost_material_name || selectedDetail.task.material_name || "—" }}
                    <template v-if="selectedDetail.task.cost_sheet_thickness_mm !== null">
                      ({{ selectedDetail.task.cost_sheet_thickness_mm.toFixed(1) }} mm)
                    </template>
                    ·
                    {{
                      selectedDetail.task.material_unit_price_cny_m2 !== null
                        ? `¥${selectedDetail.task.material_unit_price_cny_m2.toFixed(2)}/㎡`
                        : "未设单价"
                    }}
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">来源生产批次 / 核算时间</span>
                  <span class="kv-val">
                    {{ selectedDetail.task.cost_source_batch_code || "—" }}
                    <template v-if="selectedDetail.task.cost_updated_at">
                      · {{ selectedDetail.task.cost_updated_at }}
                    </template>
                  </span>
                </div>
              </div>
            </template>
            <div v-else class="sub-text" style="margin-top: 6px;">
              尚未参与多任务拼板成本分摊。勾选多个任务点击顶部「多任务拼板」并保存生产批次后，将自动写入任务与作业单 PDF。
            </div>
          </div>

          <div class="form-actions">
            <template v-if="isCreatingNew">
              <button type="submit" class="btn-secondary" :disabled="saving">
                {{ saving ? "创建中…" : "仅创建任务" }}
              </button>
              <button
                type="button"
                class="btn-primary"
                :disabled="saving"
                @click="handleSaveTask(true)"
              >
                {{ saving ? "创建中…" : "创建并打开设计" }}
              </button>
            </template>
            <template v-else-if="selectedDetail">
              <button
                v-if="!isSelectedLocked"
                type="submit"
                class="btn-primary"
                :disabled="saving"
              >
                {{ saving ? "保存中…" : "保存修改" }}
              </button>

              <div class="delete-zone">
                <template v-if="confirmDeleteId === selectedDetail.task.id">
                  <span class="delete-confirm-text">确认删除该任务及本地照片？</span>
                  <button
                    type="button"
                    class="btn-danger"
                    :disabled="saving"
                    @click="handleDeleteConfirmed(selectedDetail.task.id)"
                  >
                    确认删除
                  </button>
                  <button
                    type="button"
                    class="btn-secondary"
                    @click="confirmDeleteId = null"
                  >
                    取消
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="btn-danger-outline"
                  @click="confirmDeleteId = selectedDetail.task.id"
                >
                  删除任务
                </button>
              </div>
            </template>
          </div>
        </form>

        <!-- SUB-TAB: 3D Scan Model Import & Verification -->
        <TaskScanModelPanel
          v-else-if="selectedDetail && detailSubTab === 'scan'"
          :task-id="selectedDetail.task.id"
          :task-code="selectedDetail.task.task_code"
          :artifact-name="selectedDetail.task.artifact_name"
          :task-length-mm="selectedDetail.task.length_mm"
          :task-width-mm="selectedDetail.task.width_mm"
          :task-height-mm="selectedDetail.task.height_mm"
          :is-locked="isSelectedLocked"
          :reload-token="props.focusScanSignal?.token ?? 0"
          :task-material-id="selectedDetail.task.material_id"
          :default-offset-mm="selectedDetail.project.offset_mm"
          :layer-design-thickness-mm="selectedLayerDesignThicknessMm"
          :has-layer-plan="selectedDetail.task.has_layer_plan"
          :has-nesting="selectedDetail.task.has_nesting"
          :has-job-sheet="Boolean(lastJobSheetExport) || selectedDetail.task.has_box_design || selectedDetail.task.status === 'trial_pending' || selectedDetail.task.status === 'finalized' || selectedDetail.task.status === 'packed'"
          :task-status="selectedDetail.task.status"
          @db-updated="emit('db-updated')"
          @model-updated="loadAll(selectedDetail.task.id)"
          @layer-plan-generated="handleScanLayerPlanGenerated"
          @open-batch-nesting="(ids) => emit('open-batch-nesting', ids)"
          @open-task="(_id, subTab) => (detailSubTab = subTab ?? 'info')"
        />

        <!-- SUB-TAB 2: Box / Clamshell Dimension Calculator (mm, GB/T 23862) -->
        <div v-else-if="selectedDetail && detailSubTab === 'box'" class="box-section">
          <!-- GB/T 23862 Weight Tier Banner -->
          <div class="gbt-card">
            <div class="gbt-head">
              <div>
                <div class="card-section-title" style="margin: 0;">GB/T 23862 按重分档箱型建议</div>
                <div class="sub-text">
                  任务重量：<strong>{{ formatWeight(selectedDetail.task.weight_g) }}</strong>
                  · 建议箱型：<strong>{{ liveBoxTier.recommendedBoxLabel }}</strong>（{{ liveBoxTier.tierRangeLabel }}）
                </div>
              </div>
              <button
                v-if="!isSelectedLocked"
                type="button"
                class="btn-secondary btn-sm"
                @click="handleApplyRecommendedBoxDefaults"
              >
                应用推荐默认参数
              </button>
            </div>

            <div class="tier-strip">
              <div :class="['tier-cell', { active: liveBoxTier.tierCode === 'tier_1_clamshell' || liveBoxTier.tierCode === 'unspecified' }]">
                <span class="tier-range">≤ 30 kg</span>
                <span class="tier-name">囊匣</span>
              </div>
              <div :class="['tier-cell', { active: liveBoxTier.tierCode === 'tier_2_wooden_crate' }]">
                <span class="tier-range">30–200 kg</span>
                <span class="tier-name">木箱</span>
              </div>
              <div :class="['tier-cell', { active: liveBoxTier.tierCode === 'tier_3_skid_crate' }]">
                <span class="tier-range">200–500 kg</span>
                <span class="tier-name">滑木箱</span>
              </div>
              <div :class="['tier-cell tier-cell-danger', { active: liveBoxTier.overLimit }]">
                <span class="tier-range">&gt; 500 kg</span>
                <span class="tier-name">超档警告</span>
              </div>
            </div>

            <div
              v-for="warn in liveBoxCalc?.warnings ?? liveBoxTier.warnings"
              :key="warn.code"
              :class="warn.level === 'danger' ? 'box-alert-danger' : 'box-alert-warn'"
            >
              <strong>{{ warn.level === "danger" ? "⚠️" : "提示：" }} {{ warn.title }}</strong>
              <div>{{ warn.message }}</div>
            </div>
          </div>

          <fieldset :disabled="isSelectedLocked || busyAction" class="form-fieldset">
            <!-- Liner Outer Dimensions -->
            <div class="box-param-card">
              <div class="box-summary-head">
                <span class="card-section-title" style="margin: 0;">1. 内衬外尺寸（mm）</span>
                <button
                  v-if="!isSelectedLocked"
                  type="button"
                  class="btn-link"
                  :disabled="!derivedLinerHint"
                  @click="handleSyncLinerDimsFromTask"
                >
                  从当前任务内衬/轮廓同步
                </button>
              </div>
              <div v-if="boxLinerSourceNote" class="sub-text" style="margin-bottom: 6px;">
                数据来源：{{ boxLinerSourceNote }}
              </div>
              <div class="form-row-3">
                <label class="field">
                  <span class="field-label">内衬长 (mm)</span>
                  <input
                    v-model.number="boxLinerLengthMm"
                    type="number"
                    step="0.5"
                    min="1"
                    class="input"
                    @input="boxLinerSource = 'manual'"
                  />
                </label>
                <label class="field">
                  <span class="field-label">内衬宽 (mm)</span>
                  <input
                    v-model.number="boxLinerWidthMm"
                    type="number"
                    step="0.5"
                    min="1"
                    class="input"
                    @input="boxLinerSource = 'manual'"
                  />
                </label>
                <label class="field">
                  <span class="field-label">内衬高 (mm)</span>
                  <input
                    v-model.number="boxLinerHeightMm"
                    type="number"
                    step="0.5"
                    min="1"
                    class="input"
                    @input="boxLinerSource = 'manual'"
                  />
                </label>
              </div>
            </div>

            <!-- Adjustable Box Parameters -->
            <div class="box-param-card">
              <div class="card-section-title">2. 缓冲余量、壁厚与盖高占比（可调 · 单位 mm）</div>

              <label class="inline-check-row">
                <input v-model="boxUniformBuffer" type="checkbox" />
                <span>六面统一缓冲余量（上下与四周余量相同）</span>
              </label>

              <div class="form-row-2" style="margin-top: 6px;">
                <label class="field">
                  <span class="field-label">
                    {{ boxUniformBuffer ? "四周缓冲余量 (单侧, mm)" : "四周侧向余量 (单侧, mm)" }}
                  </span>
                  <input
                    v-model.number="boxSideBufferMm"
                    type="number"
                    step="1"
                    min="0"
                    class="input"
                  />
                </label>
                <label v-if="!boxUniformBuffer" class="field">
                  <span class="field-label">上下缓冲余量 (单侧, mm)</span>
                  <input
                    v-model.number="boxVerticalBufferMm"
                    type="number"
                    step="1"
                    min="0"
                    class="input"
                  />
                </label>
                <label class="field">
                  <span class="field-label">箱壁厚度 (单壁, mm)</span>
                  <input
                    v-model.number="boxWallThicknessMm"
                    type="number"
                    step="0.5"
                    min="0"
                    class="input"
                  />
                </label>
                <label class="field">
                  <span class="field-label">盖高占比 ({{ boxLidHeightPct }}%)</span>
                  <div class="ratio-input-row">
                    <input
                      v-model.number="boxLidHeightPct"
                      type="range"
                      min="10"
                      max="50"
                      step="1"
                      class="range-slider"
                    />
                    <input
                      v-model.number="boxLidHeightPct"
                      type="number"
                      min="5"
                      max="90"
                      step="1"
                      class="input ratio-num-input"
                    />
                  </div>
                </label>
              </div>

              <div class="form-row-2" style="margin-top: 8px;">
                <label class="field">
                  <span class="field-label">选定箱型</span>
                  <select v-model="boxSelectedType" class="input">
                    <option value="clamshell_case">囊匣（≤ 30 kg）</option>
                    <option value="wooden_crate">木箱（30–200 kg）</option>
                    <option value="skid_wooden_crate">滑木箱（200–500 kg）</option>
                    <option value="over_limit">超档专项重型箱（&gt; 500 kg）</option>
                  </select>
                </label>
                <label class="field">
                  <span class="field-label">标签朝向标记</span>
                  <select v-model="boxLabelOrientation" class="input">
                    <option value="this_way_up">此面朝上（向上）</option>
                    <option value="keep_flat">平放（禁侧放）</option>
                    <option value="no_invert">严禁倒置</option>
                  </select>
                </label>
              </div>

              <label class="inline-check-row" style="margin-top: 8px;">
                <input v-model="boxLabelFragile" type="checkbox" />
                <span>标签印制「易碎轻放」破损玻璃杯标记（文物包装默认开启）</span>
              </label>
            </div>
          </fieldset>

          <!-- Real-Time Transparent Results & Formula Breakdown -->
          <div v-if="liveBoxCalc" class="box-result-card">
            <div class="box-summary-head">
              <span class="card-section-title" style="margin: 0;">3. 实时计算结果与透明公式（单位：mm）</span>
              <span v-if="boxDirty && !isSelectedLocked" class="unsaved-pill">未保存修改</span>
              <span v-else-if="selectedDetail.task.has_box_design" class="saved-pill">已写入任务</span>
            </div>

            <div class="box-kpi-grid">
              <div class="box-kpi">
                <span class="box-kpi-label">箱体内尺寸 (L×W×H)</span>
                <span class="box-kpi-val">
                  {{ liveBoxCalc.inner_mm.length_mm.toFixed(1) }} ×
                  {{ liveBoxCalc.inner_mm.width_mm.toFixed(1) }} ×
                  {{ liveBoxCalc.inner_mm.height_mm.toFixed(1) }} mm
                </span>
              </div>
              <div class="box-kpi box-kpi-accent">
                <span class="box-kpi-label">包装单元外尺寸（供外箱装载）</span>
                <span class="box-kpi-val">
                  {{ liveBoxCalc.outer_mm.length_mm.toFixed(1) }} ×
                  {{ liveBoxCalc.outer_mm.width_mm.toFixed(1) }} ×
                  {{ liveBoxCalc.outer_mm.height_mm.toFixed(1) }} mm
                </span>
              </div>
              <div class="box-kpi">
                <span class="box-kpi-label">箱盖 / 箱身外高</span>
                <span class="box-kpi-val">
                  盖 {{ liveBoxCalc.lid_split_mm.lid_outer_height_mm.toFixed(1) }} / 身
                  {{ liveBoxCalc.lid_split_mm.base_outer_height_mm.toFixed(1) }} mm
                </span>
              </div>
            </div>

            <div class="formula-box">
              <div class="formula-title">逐项计算公式明示（内衬 + 余量 + 壁厚）</div>
              <div
                v-for="item in liveBoxCalc.formulas"
                :key="item.key"
                class="formula-row"
              >
                <span class="formula-label">{{ item.label }}</span>
                <span class="formula-expr">{{ item.expression }}</span>
              </div>
            </div>
          </div>

          <div class="box-actions-bar">
            <button
              v-if="!isSelectedLocked"
              type="button"
              class="btn-primary"
              :disabled="busyAction || !liveBoxCalc"
              @click="handleSaveBoxDesign"
            >
              {{ busyAction ? "保存中…" : "保存箱体计算结果到任务" }}
            </button>
            <button
              type="button"
              class="btn-secondary"
              :disabled="busyAction"
              @click="openLabelPrintModal([selectedDetail.task.id])"
            >
              打印本任务标签 PDF
            </button>
            <ActionButton
              type="button"
              class="btn-secondary"
              task-key="tasks:jobsheet"
              :disabled="busyAction"
              loading-text="导出中…"
              @click="handleExportTaskJobSheet"
            >
              导出作业单 PDF
            </ActionButton>
          </div>

          <div v-if="lastJobSheetExport" class="export-summary-box">
            <div class="export-summary-title">已导出单页作业单 PDF</div>
            <div class="export-summary-path">{{ lastJobSheetExport.file_path }}</div>
            <div class="export-summary-meta">
              {{ formatFileSize(lastJobSheetExport.file_size_bytes) }} ·
              {{ lastJobSheetExport.has_box_design ? "已包含箱体/囊匣计算" : "无箱体计算" }} ·
              二维码 {{ lastJobSheetExport.qr_content }}
            </div>
          </div>
        </div>

        <!-- SUB-TAB 3: Trial Fitting Records -->
        <div v-else-if="selectedDetail && detailSubTab === 'trials'" class="trials-section">
          <div
            v-if="selectedFailureFixEntries.length > 0"
            class="failure-fix-summary"
            data-testid="trials-failure-fix-summary"
          >
            <div class="failure-fix-title">
              本任务含「失败 → 修正」前后数值记录（{{ selectedFailureFixEntries.length }} 条）
            </div>
            <div
              v-for="item in selectedFailureFixEntries"
              :key="`tfix-${item.id}`"
              class="failure-fix-card"
            >
              <div class="ff-head">
                <span class="ff-stage">{{ item.fix.stage }}</span>
                <span class="ff-action">{{ item.action }}</span>
              </div>
              <div class="ff-compare-grid">
                <div class="ff-col ff-before">
                  <span class="ff-col-label">{{ item.fix.beforeLabel }}</span>
                  <strong>{{ item.fix.beforeValue }}</strong>
                </div>
                <div class="ff-arrow" aria-hidden="true">→</div>
                <div class="ff-col ff-after">
                  <span class="ff-col-label">{{ item.fix.afterLabel }}</span>
                  <strong>{{ item.fix.afterValue }}</strong>
                </div>
                <div class="ff-col ff-delta">
                  <span class="ff-col-label">{{ item.fix.deltaLabel }}</span>
                  <strong>{{ item.fix.deltaValue }}</strong>
                </div>
              </div>
            </div>
          </div>

          <div v-if="!isSelectedLocked" class="trial-form-card">
            <div class="card-section-title">登记试装记录</div>
            <div class="form-row-2">
              <label class="field">
                <span class="field-label">贴合评价</span>
                <select v-model="trialFitRating" class="input">
                  <option value="too_tight">过紧（无法放入/局部挤压）</option>
                  <option value="slightly_tight">偏紧（阻力偏大）</option>
                  <option value="good">贴合良好（可定稿）</option>
                  <option value="slightly_loose">偏松（略有晃动）</option>
                  <option value="too_loose">过松（间隙过大）</option>
                </select>
              </label>
              <label class="field">
                <span class="field-label">间隙修正值 (mm)</span>
                <input
                  v-model.number="trialGapAdjustmentMm"
                  type="number"
                  step="0.5"
                  min="-50"
                  max="50"
                  class="input"
                />
                <span class="field-hint">正值加大外扩（如 +1.5），负值收紧（如 -0.5）</span>
              </label>
            </div>

            <div class="form-row-2">
              <label class="field">
                <span class="field-label">试装人员</span>
                <input v-model="trialOperator" type="text" class="input" placeholder="姓名" />
              </label>
              <div class="field">
                <span class="field-label">试装照片 (JPG/PNG)</span>
                <input
                  ref="trialFileInputRef"
                  type="file"
                  accept=".jpg,.jpeg,.png,image/jpeg,image/png"
                  class="hidden-file-input"
                  @change="onTrialPhotoSelected"
                />
                <div class="photo-pick-row">
                  <button
                    type="button"
                    class="btn-secondary btn-sm"
                    @click="trialFileInputRef?.click()"
                  >
                    {{ trialPendingFile ? "更换照片" : "上传试装照片" }}
                  </button>
                  <span v-if="trialPendingFile" class="file-chip">
                    {{ trialPendingFile.name }}
                  </span>
                </div>
              </div>
            </div>

            <div v-if="trialPendingPreviewUrl" class="pending-thumb-wrap">
              <img :src="trialPendingPreviewUrl" alt="试装照片预览" class="pending-thumb" />
              <button type="button" class="btn-link" @click="clearPendingTrialFile">移除</button>
            </div>

            <label class="field">
              <span class="field-label">试装记录说明</span>
              <textarea
                v-model="trialNotes"
                rows="2"
                class="input textarea"
                placeholder="记录耳部/底足贴合情况、局部压迫点或修正建议…"
              />
            </label>

            <ActionButton
              type="button"
              class="btn-primary"
              task-key="tasks:add-trial"
              :disabled="busyAction"
              loading-text="保存中…"
              @click="handleAddTrialFitting"
            >
              保存试装记录
            </ActionButton>
          </div>
          <div v-else class="info-note">
            当前任务已定稿锁定，试装记录以只读方式归档展示。如需新一轮试装调整，请先点击上方「新建版本」。
          </div>

          <div v-if="selectedDetail.trial_fittings.length === 0" class="empty-inline">
            暂无试装记录。试装完成后可在此上传照片、记录贴合评价与间隙修正值（mm）。
          </div>
          <div v-else class="trial-list">
            <article
              v-for="rec in selectedDetail.trial_fittings"
              :key="rec.id"
              class="trial-card"
            >
              <div class="trial-card-head">
                <span :class="['rating-pill', `rating-${rec.fit_rating}`]">
                  {{ FIT_RATING_LABELS[rec.fit_rating] }}
                </span>
                <span class="gap-chip">
                  间隙修正：{{ rec.gap_adjustment_mm >= 0 ? "+" : "" }}{{ rec.gap_adjustment_mm.toFixed(2) }} mm
                </span>
                <span class="trial-meta">
                  {{ rec.operator || "未填人员" }} · {{ rec.recorded_at }}
                </span>
              </div>

              <p v-if="rec.notes" class="trial-notes">{{ rec.notes }}</p>

              <div v-if="trialPhotoUrls[rec.id]" class="trial-photo-box">
                <img
                  :src="trialPhotoUrls[rec.id]"
                  :alt="rec.photo_filename || '试装照片'"
                  class="trial-thumb"
                  @click="
                    openTrialPhotoLightbox(
                      rec.id,
                      `${FIT_RATING_LABELS[rec.fit_rating]} · 间隙修正 ${rec.gap_adjustment_mm >= 0 ? '+' : ''}${rec.gap_adjustment_mm.toFixed(2)} mm`
                    )
                  "
                />
                <span class="sub-text">{{ rec.photo_filename }}（点击查看大图）</span>
              </div>

              <div v-if="!isSelectedLocked" class="trial-card-actions">
                <button
                  v-if="Math.abs(rec.gap_adjustment_mm) > 1e-6"
                  type="button"
                  class="btn-secondary btn-sm"
                  :disabled="busyAction"
                  @click="handleApplyGapAdjustment(rec.id)"
                >
                  应用间隙修正 ({{ rec.gap_adjustment_mm >= 0 ? "+" : "" }}{{ rec.gap_adjustment_mm.toFixed(2) }} mm) 到设计
                </button>
                <button
                  type="button"
                  class="btn-link btn-link-danger"
                  :disabled="busyAction"
                  @click="handleDeleteTrial(rec.id)"
                >
                  删除记录
                </button>
              </div>
            </article>
          </div>
        </div>

        <!-- SUB-TAB 3: Finalization & Audit Trail -->
        <div v-else-if="selectedDetail && detailSubTab === 'audit'" class="audit-section">
          <div class="finalize-status-card">
            <div class="card-section-title">定稿与材料校验状态</div>
            <template v-if="selectedDetail.task.is_locked">
              <div class="kv-grid">
                <div class="kv-item">
                  <span class="kv-label">定稿时间</span>
                  <span class="kv-val">{{ selectedDetail.task.finalized_at || "—" }}</span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">定稿人</span>
                  <span class="kv-val">{{ selectedDetail.task.finalized_by || "—" }}</span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">定稿材料快照</span>
                  <span class="kv-val">
                    {{ selectedDetail.task.finalized_material_name || "—" }}
                    ({{ selectedDetail.task.finalized_material_status || "—" }})
                  </span>
                </div>
                <div class="kv-item">
                  <span class="kv-label">校验方式</span>
                  <span class="kv-val">
                    {{
                      selectedDetail.task.finalize_forced
                        ? "⚠️ 未定版材料强制通过（已留痕）"
                        : "✅ 材料已定版正常通过"
                    }}
                  </span>
                </div>
              </div>
              <div v-if="selectedDetail.task.finalize_forced" class="forced-reason-box">
                <strong>强制通过理由留痕：</strong>
                <span>{{ selectedDetail.task.finalize_override_reason }}</span>
              </div>
            </template>
            <div v-else class="info-note">
              当前任务尚未定稿。定稿时系统将自动校验绑定材料的状态，未定版材料不允许直接定稿，强制通过须填写理由并永久留痕。
            </div>
          </div>

          <div
            v-if="selectedFailureFixEntries.length > 0"
            class="failure-fix-summary"
            data-testid="task-failure-fix-summary"
          >
            <div class="failure-fix-title">
              「失败 → 修正」前后数值对照（共 {{ selectedFailureFixEntries.length }} 条）
            </div>
            <div
              v-for="item in selectedFailureFixEntries"
              :key="`fix-${item.id}`"
              class="failure-fix-card"
              data-testid="failure-fix-card"
            >
              <div class="ff-head">
                <span class="ff-stage">{{ item.fix.stage }}</span>
                <span class="ff-action">{{ item.action }}</span>
              </div>
              <div class="ff-compare-grid">
                <div class="ff-col ff-before">
                  <span class="ff-col-label">{{ item.fix.beforeLabel }}</span>
                  <strong>{{ item.fix.beforeValue }}</strong>
                </div>
                <div class="ff-arrow" aria-hidden="true">→</div>
                <div class="ff-col ff-after">
                  <span class="ff-col-label">{{ item.fix.afterLabel }}</span>
                  <strong>{{ item.fix.afterValue }}</strong>
                </div>
                <div class="ff-col ff-delta">
                  <span class="ff-col-label">{{ item.fix.deltaLabel }}</span>
                  <strong>{{ item.fix.deltaValue }}</strong>
                </div>
              </div>
              <div v-if="item.fix.fixSummary" class="ff-note">{{ item.fix.fixSummary }}</div>
            </div>
          </div>

          <div class="card-section-title" style="margin-top: 12px;">操作与留痕日志</div>
          <div v-if="selectedDetail.audit_logs.length === 0" class="empty-inline">
            暂无留痕日志。
          </div>
          <div v-else class="audit-list">
            <div
              v-for="log in selectedDetail.audit_logs"
              :key="log.id"
              :class="[
                'audit-item',
                {
                  'audit-item-warn':
                    log.action === 'finalized_forced_unfinalized_material' ||
                    Boolean(parseFailureFixDetails(log.details_json)),
                },
              ]"
            >
              <div class="audit-head">
                <span class="audit-action">{{ AUDIT_ACTION_LABELS[log.action] || log.action }}</span>
                <span class="audit-time">{{ log.created_at }}</span>
              </div>
              <div v-if="log.reason" class="audit-reason">{{ log.reason }}</div>
              <div v-if="parseFailureFixDetails(log.details_json)" class="audit-diff-pill">
                修正前：{{ parseFailureFixDetails(log.details_json)!.beforeValue }} →
                修正后：{{ parseFailureFixDetails(log.details_json)!.afterValue }}
              </div>
              <div class="audit-meta">
                <span>操作人：{{ log.actor || "—" }}</span>
                <span v-if="log.material_name">
                  · 材料：{{ log.material_name }} ({{ log.material_status }})
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </ResizableRightPane>

    <!-- Finalize Modal -->
    <div v-if="showFinalizeModal && selectedDetail" class="modal-backdrop" @click.self="showFinalizeModal = false">
      <div class="modal-card">
        <h3 class="modal-title">定稿并锁定设计 — {{ selectedDetail.task.task_code }} (v{{ selectedDetail.task.version_no }})</h3>
        <p class="modal-desc">
          定稿后当前版本的取型、分层、排版与任务信息将被锁定；后续如需修改必须新建版本。
        </p>

        <div class="readiness-box">
          <div class="readiness-row">
            <span>设计完整度</span>
            <span>
              照片 {{ selectedDetail.task.has_photo ? "✅" : "⚠️ 未导入" }} ·
              轮廓 {{ selectedDetail.task.has_contour ? "✅" : "⚠️ 未提取" }} ·
              分层 {{ selectedDetail.task.has_layer_plan ? "✅" : "⚠️ 未分层" }} ·
              试装 {{ selectedDetail.trial_fittings.length }} 条
            </span>
          </div>
          <div class="readiness-row">
            <span>绑定材料状态</span>
            <span v-if="boundMaterialForFinalize">
              <strong>{{ boundMaterialForFinalize.name }}</strong>
              <span
                :class="[
                  'mat-status-chip',
                  boundMaterialForFinalize.status === 'active' ? 'chip-ok' : 'chip-err',
                ]"
              >
                {{ MATERIAL_STATUS_LABELS[boundMaterialForFinalize.status] }}
              </span>
            </span>
            <span v-else class="mat-status-chip chip-err">未绑定材料</span>
          </div>
        </div>

        <div class="unfinalized-gate">
          <div class="gate-title">合理性检查</div>
          <p v-if="finalizeChecking" class="gate-desc">正在检查间隙、分层高度、材料和轮廓…</p>
          <p v-else-if="finalizeReport" class="gate-desc">{{ finalizeReport.summary }} 红色项不能定稿。黄色项确认并填写理由后放行，理由写入留痕。默认外扩间隙 0 mm 小于 2 mm，会显示为红色。</p>
          <ul v-if="finalizeReport && finalizeReport.items.length" class="rules-check-list">
            <li
              v-for="(item, index) in finalizeReport.items"
              :key="`${item.code}-${index}`"
              :class="item.severity === 'red' ? 'rules-red' : 'rules-yellow'"
            >
              <strong>{{ item.severity === "red" ? "红色" : "黄色" }} · {{ item.title }}</strong>
              <span>{{ item.message }}</span>
            </li>
          </ul>
          <template v-if="finalizeReport && (finalizeReport.yellow_count > 0 || !isBoundMaterialFinalized) && !finalizeReport.blocks_finalize">
            <label class="checkbox-row">
              <input v-model="finalizeForceUnfinalized" type="checkbox" />
              <span>确认黄色项后放行（含未定版材料时按原强制通过路径留痕）</span>
            </label>
            <label v-if="finalizeForceUnfinalized" class="field" style="margin-top: 8px;">
              <span class="field-label">放行理由 <em class="req">*</em></span>
              <textarea
                v-model="finalizeOverrideReason"
                rows="3"
                class="input textarea"
                placeholder="请填写确认理由（至少 2 个字）…"
              />
            </label>
          </template>
        </div>

        <label class="field" style="margin-top: 10px;">
          <span class="field-label">定稿人</span>
          <input v-model="finalizeActor" type="text" class="input" placeholder="负责人/审核人姓名" />
        </label>

        <div v-if="finalizeModalError" class="banner banner-err" style="margin-top: 10px;">
          {{ finalizeModalError }}
        </div>

        <div class="modal-actions">
          <button type="button" class="btn-secondary" @click="showFinalizeModal = false">
            取消
          </button>
          <button
            type="button"
            :class="isBoundMaterialFinalized ? 'btn-primary' : 'btn-danger'"
            :disabled="busyAction || !canConfirmFinalize"
            @click="handleConfirmFinalize"
          >
            {{
              busyAction
                ? "处理中…"
                : isBoundMaterialFinalized
                  ? "确认定稿并锁定"
                  : "强制通过并定稿锁定"
            }}
          </button>
        </div>
      </div>
    </div>
    <RulesCheckDialog ref="rulesGate" />

    <!-- Create New Version Modal -->
    <div v-if="showNewVersionModal && selectedDetail" class="modal-backdrop" @click.self="showNewVersionModal = false">
      <div class="modal-card">
        <h3 class="modal-title">
          新建设计版本 — {{ selectedDetail.task.task_code }} (v{{ maxVersionInGroup + 1 }})
        </h3>
        <p class="modal-desc">
          将完整复制 v{{ selectedDetail.task.version_no }} 的原始照片、标定参数、轮廓节点、分层与排版方案至可编辑的「设计中」新版本，原已定稿版本保持锁定归档。
        </p>

        <label class="field">
          <span class="field-label">操作人</span>
          <input v-model="newVersionActor" type="text" class="input" placeholder="负责人姓名" />
        </label>
        <label class="field" style="margin-top: 10px;">
          <span class="field-label">变更说明（选填）</span>
          <textarea
            v-model="newVersionNote"
            rows="3"
            class="input textarea"
            placeholder="例如：根据试装反馈增加外扩间隙 +1.5mm，更换已定版无酸缓冲材料…"
          />
        </label>

        <div class="modal-actions">
          <button type="button" class="btn-secondary" @click="showNewVersionModal = false">
            取消
          </button>
          <ActionButton
            type="button"
            class="btn-primary"
            task-key="tasks:new-version"
            :disabled="busyAction"
            loading-text="创建中…"
            @click="handleConfirmNewVersion"
          >
            创建 v{{ maxVersionInGroup + 1 }}
          </ActionButton>
        </div>
      </div>
    </div>

    <!-- Batch Packaging Unit Label PDF Modal -->
    <div v-if="showLabelModal" class="modal-backdrop" @click.self="showLabelModal = false">
      <div class="modal-card modal-card-wide">
        <h3 class="modal-title">打印包装单元标签 PDF（单位 mm）</h3>
        <p class="modal-desc">
          导出标准矢量 PDF（内嵌中文字体与任务编号二维码、朝向与易碎标记、重量及包装单元外尺寸），不直接连接打印机驱动。
        </p>

        <!-- Task Batch Selector -->
        <div class="label-modal-section">
          <div class="box-summary-head">
            <span class="field-label">已选待打印任务（{{ labelModalTasks.length }} / {{ tasks.length }}）</span>
            <div class="mini-btn-row">
              <button
                type="button"
                class="btn-link"
                @click="labelModalTaskIds = tasks.map((t) => t.id)"
              >
                全选全部
              </button>
              <button
                type="button"
                class="btn-link"
                @click="labelModalTaskIds = selectedDetail ? [selectedDetail.task.id] : []"
              >
                仅当前任务
              </button>
            </div>
          </div>
          <div class="label-task-checklist">
            <label
              v-for="t in tasks"
              :key="t.id"
              class="label-task-row"
            >
              <input
                type="checkbox"
                :checked="labelModalTaskIds.includes(t.id)"
                @change="toggleModalTaskId(t.id)"
              />
              <span class="mono-code">{{ t.task_code }}</span>
              <span class="label-task-name">{{ t.artifact_name }}</span>
              <span class="label-task-dims">{{ formatBoxOuterDims(t) }}</span>
              <span class="sub-text">
                {{ formatWeight(t.weight_g) }} · {{ ORIENTATION_LABELS[t.label_orientation || "this_way_up"].slice(0, 4)
                }}{{ t.label_fragile ? " · 易碎" : "" }}
              </span>
            </label>
          </div>
        </div>

        <!-- Paper Layout Selector -->
        <div class="label-modal-section">
          <span class="field-label">标签纸版式</span>
          <div class="layout-mode-tabs">
            <button
              type="button"
              :class="['mode-pill-btn', { active: labelLayoutMode === 'a4_grid' }]"
              @click="labelLayoutMode = 'a4_grid'"
            >
              A4 多枚拼版（210×297 mm）
            </button>
            <button
              type="button"
              :class="['mode-pill-btn', { active: labelLayoutMode === 'thermal_single' }]"
              @click="labelLayoutMode = 'thermal_single'"
            >
              单枚热敏标签（尺寸可配）
            </button>
          </div>

          <div v-if="labelLayoutMode === 'a4_grid'" class="layout-config-box">
            <label class="field">
              <span class="field-label">A4 拼版规格</span>
              <select v-model="labelA4Preset" class="input">
                <option v-for="opt in A4_PRESET_OPTIONS" :key="opt.code" :value="opt.code">
                  {{ opt.label }}
                </option>
              </select>
            </label>
            <label class="inline-check-row" style="margin-top: 8px;">
              <input v-model="labelShowCutGuides" type="checkbox" />
              <span>显示虚线裁切辅助框</span>
            </label>
          </div>

          <div v-else class="layout-config-box">
            <div class="thermal-presets-row">
              <button
                v-for="tp in THERMAL_QUICK_PRESETS"
                :key="tp.label"
                type="button"
                :class="[
                  'thermal-preset-btn',
                  {
                    active:
                      Number(labelThermalWidthMm) === tp.widthMm &&
                      Number(labelThermalHeightMm) === tp.heightMm,
                  },
                ]"
                @click="applyThermalPreset(tp.widthMm, tp.heightMm)"
              >
                {{ tp.label }}
              </button>
            </div>
            <div class="form-row-2" style="margin-top: 8px;">
              <label class="field">
                <span class="field-label">热敏纸宽 (mm, 50–210)</span>
                <input
                  v-model.number="labelThermalWidthMm"
                  type="number"
                  min="50"
                  max="210"
                  step="1"
                  class="input"
                />
              </label>
              <label class="field">
                <span class="field-label">热敏纸高 (mm, 35–297)</span>
                <input
                  v-model.number="labelThermalHeightMm"
                  type="number"
                  min="35"
                  max="297"
                  step="1"
                  class="input"
                />
              </label>
            </div>
          </div>
        </div>

        <!-- Copies & Preview Summary -->
        <div class="form-row-2" style="align-items: end;">
          <label class="field">
            <span class="field-label">每个任务打印份数（1–20）</span>
            <input
              v-model.number="labelCopiesPerTask"
              type="number"
              min="1"
              max="20"
              step="1"
              class="input"
            />
          </label>
          <div class="label-summary-pill">
            共 <strong>{{ labelPrintSummary.totalLabels }}</strong> 枚标签 ·
            预计 <strong>{{ labelPrintSummary.pages }}</strong> 页 PDF ·
            单枚 {{ labelPrintSummary.labelW }}×{{ labelPrintSummary.labelH }} mm
          </div>
        </div>

        <div v-if="labelModalError" class="banner banner-err" style="margin-top: 8px;">
          {{ labelModalError }}
        </div>

        <div v-if="lastLabelExport" class="export-summary-box" style="margin-top: 8px;">
          <div class="export-summary-title">已导出包装单元标签 PDF</div>
          <div class="export-summary-path">{{ lastLabelExport.file_path }}</div>
          <div class="export-summary-meta">
            {{ formatFileSize(lastLabelExport.file_size_bytes) }} ·
            {{ lastLabelExport.label_count }} 枚标签 / {{ lastLabelExport.page_count }} 页 ·
            单枚 {{ lastLabelExport.label_width_mm }}×{{ lastLabelExport.label_height_mm }} mm ·
            {{ lastLabelExport.overflow_detected ? "存在溢出提示" : "版式校验无溢出" }}
          </div>
        </div>

        <div class="modal-actions">
          <button type="button" class="btn-secondary" @click="showLabelModal = false">
            关闭
          </button>
          <ActionButton
            type="button"
            class="btn-primary"
            task-key="tasks:labels-pdf"
            :disabled="busyAction || labelModalTasks.length === 0"
            loading-text="正在生成标签 PDF…"
            @click="handleExportLabelsPdf"
          >
            选择保存路径并导出标签 PDF
          </ActionButton>
        </div>
      </div>
    </div>

    <!-- Trial Photo Lightbox -->
    <div v-if="lightboxPhotoUrl" class="modal-backdrop" @click="lightboxPhotoUrl = null">
      <div class="lightbox-card" @click.stop>
        <img :src="lightboxPhotoUrl" alt="试装照片大图" class="lightbox-img" />
        <div class="lightbox-footer">
          <span>{{ lightboxCaption }}</span>
          <button type="button" class="btn-secondary btn-sm" @click="lightboxPhotoUrl = null">
            关闭
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.rules-check-list {
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.rules-check-list li {
  border-radius: 8px;
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.rules-red {
  background: var(--err-soft);
  color: var(--err);
}
.rules-yellow {
  background: var(--warn-soft);
  color: var(--warn-strong);
}
.tasks-layout {
  display: flex;
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  min-height: 0;
  margin: 0 auto;
  overflow: hidden;
  background: var(--bg-app);
}

.list-column {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 18px 20px;
  gap: 12px;
  overflow: hidden;
}

.column-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 12px;
}

.column-header > div:first-child {
  flex: 1 1 260px;
  min-width: 0;
}

.column-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 700;
}

.column-sub {
  margin: var(--space-1) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.header-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.search-input {
  flex: 1;
  min-width: 220px;
  height: 36px;
  padding: 0 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-input);
  font-size: var(--text-base);
}

.filter-select {
  height: 36px;
  padding: 0 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-input);
  font-size: var(--text-base);
}

.stats-pill {
  font-size: 12px;
  color: var(--text-secondary);
  background: var(--bg-subtle);
  padding: 4px 10px;
  border-radius: 999px;
  white-space: nowrap;
}

.banner {
  padding: 8px 12px;
  border-radius: 8px;
  font-size: 12.5px;
  line-height: 1.45;
  word-break: break-word;
}

.banner-ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.banner-err {
  background: var(--err-soft);
  color: var(--err-strong);
  border: 1px solid var(--err-border);
}

.table-wrap {
  flex: 1;
  min-height: 0;
  overflow: auto;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-xs);
}

.empty-state {
  padding: 56px 24px;
  text-align: center;
  color: var(--text-secondary);
}

.empty-state-title {
  margin: 0 0 6px;
  font-size: 15px;
  font-weight: 600;
  color: var(--text-primary);
}

.empty-state-desc {
  margin: 0;
  font-size: 13px;
}

.data-table {
  width: 100%;
  min-width: 1342px;
  table-layout: fixed;
  border-collapse: collapse;
  font-size: var(--text-base);
}

/* 固定列宽只防止宽屏拉伸，min-width 不小于各列宽度之和，窄屏改为横向滚动而非挤压内容 */
.data-table th:nth-child(1) { width: 32px; }
.data-table th:nth-child(2) { width: 136px; }
.data-table th:nth-child(3) { width: 220px; }
.data-table th:nth-child(4) { width: 140px; }
.data-table th:nth-child(5) { width: 132px; }
.data-table th:nth-child(6) { width: 136px; }
.data-table th:nth-child(7) { width: 76px; }
.data-table th:nth-child(8) { width: 138px; }
.data-table th:nth-child(9) { width: 164px; }
.data-table th:nth-child(10) { width: 80px; }
.data-table th:nth-child(11) { width: 88px; }
.data-table td { overflow-wrap: break-word; word-break: normal; }

.data-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  text-align: left;
  padding: 11px 10px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  font-weight: 600;
  white-space: nowrap;
}

.data-table td {
  padding: 11px 10px;
  border-bottom: 1px solid var(--border);
  vertical-align: middle;
}

.data-row {
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.data-row:hover {
  background: var(--bg-app);
}

.data-row.active {
  background: var(--accent-soft);
}

.code-line {
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.mono-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-weight: 600;
  font-size: 12.5px;
}

.code-line .version-chip,
.code-line .lock-chip {
  margin-left: 4px;
  vertical-align: middle;
}

.mono-dim {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  white-space: nowrap;
}

.version-chip {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-primary);
  font-size: 11px;
  font-weight: 600;
}

.lock-chip {
  font-size: 12px;
}

.artifact-name {
  font-weight: 600;
  color: var(--text-primary);
  line-height: 1.4;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}

.sub-text {
  font-size: 11.5px;
  color: var(--text-secondary);
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.level-pill,
.status-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  font-size: var(--text-xs);
  font-weight: 600;
  line-height: 1.2;
  white-space: nowrap;
}

.level-grade_1 {
  background: var(--accent-soft);
  color: var(--accent);
  border: 1px solid var(--accent-border);
}
.level-grade_2 {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}
.level-grade_3 {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}
.level-custom {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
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

.forced-mini {
  margin-top: 2px;
  font-size: 10.5px;
  color: var(--warn);
  font-weight: 600;
}

.progress-dots {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}

.dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 5px;
  font-size: var(--text-xs);
  background: var(--bg-subtle);
  color: var(--text-muted);
}

.dot.on {
  background: var(--ok-soft);
  color: var(--ok-strong);
  font-weight: 600;
}

.trial-count-chip {
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  font-weight: 600;
}

.binding-line {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.warn-tag {
  padding: 1px 5px;
  border-radius: var(--radius-xs);
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-size: 10.5px;
  font-weight: 600;
}

.col-actions {
  text-align: right;
  white-space: nowrap;
}

/* Right Pane */
.pane-content {
  padding: 14px 16px 24px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.detail-header-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.detail-code-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.detail-name {
  margin: var(--space-1) 0 0;
  font-size: var(--text-lg);
  font-weight: 700;
}

.lock-banner {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  border: 1px solid var(--warn-border);
}

.action-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-btn-gap);
  margin-top: var(--space-2);
}

.export-summary-box {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--ok-soft);
  color: var(--ok-strong);
  font-size: var(--text-xs);
  border: 1px solid var(--ok-border);
}

.export-summary-title {
  font-weight: 600;
}

.export-summary-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  word-break: break-all;
  margin-top: 2px;
}

.export-summary-meta {
  margin-top: 3px;
  font-size: 11.5px;
}

.version-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.version-bar-label {
  font-size: 12px;
  color: var(--text-secondary);
}

.version-pills {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.ver-switch-btn {
  border: 1px solid var(--border);
  background: var(--bg-surface);
  border-radius: 999px;
  padding: 2px 8px;
  font-size: 11.5px;
  cursor: pointer;
}

.ver-switch-btn.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.subtabs {
  display: flex;
  gap: 4px;
  padding: 3px;
  border-radius: 8px;
  background: var(--bg-subtle);
}

.subtab-btn {
  flex: 1;
  border: 0;
  background: transparent;
  padding: 6px 8px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
  cursor: pointer;
}

.subtab-btn.active {
  background: var(--bg-surface);
  color: var(--accent);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.task-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.form-fieldset {
  border: 0;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.form-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.field-label {
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--text-secondary);
}

.req {
  color: var(--err);
  font-style: normal;
}

.input {
  width: 100%;
  height: 36px;
  padding: 5px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-base);
}

.input:disabled {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.textarea {
  height: auto;
  resize: vertical;
  font-family: inherit;
}

.field-hint {
  font-size: 11px;
  color: var(--text-secondary);
}

.field-warn {
  font-size: var(--text-xs);
  color: var(--warn);
}

.design-summary-card,
.trial-form-card,
.finalize-status-card {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.card-section-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-primary);
}

.kv-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.kv-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.kv-label {
  font-size: 11px;
  color: var(--text-secondary);
}

.kv-val {
  font-size: 12px;
  font-weight: 500;
  word-break: break-word;
}

.form-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-btn-gap);
  flex-wrap: wrap;
  margin-top: var(--space-text-to-actions);
  padding-top: var(--space-3);
  border-top: 1px solid var(--border);
}

.delete-zone {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

.delete-confirm-text {
  font-size: 12px;
  color: var(--err);
  font-weight: 500;
}

/* Trial fittings */
.trials-section,
.audit-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hidden-file-input {
  display: none;
}

.photo-pick-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.file-chip {
  font-size: 11.5px;
  color: var(--text-secondary);
  max-width: 160px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.pending-thumb-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.pending-thumb,
.trial-thumb {
  width: 84px;
  height: 64px;
  object-fit: cover;
  border-radius: 6px;
  border: 1px solid var(--border);
}

.trial-thumb {
  cursor: pointer;
}

.trial-list,
.audit-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.trial-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.trial-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.rating-pill {
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
}

.rating-too_tight,
.rating-too_loose {
  background: var(--err-soft);
  color: var(--err);
}
.rating-slightly_tight,
.rating-slightly_loose {
  background: var(--warn-soft);
  color: var(--warn-strong);
}
.rating-good {
  background: var(--ok-soft);
  color: var(--ok);
}

.gap-chip {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  font-weight: 600;
  background: var(--bg-subtle);
  padding: 2px 6px;
  border-radius: 4px;
}

.trial-meta {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-secondary);
}

.trial-notes {
  margin: 0;
  font-size: 12.5px;
  color: var(--text-primary);
  white-space: pre-wrap;
}

.trial-photo-box {
  display: flex;
  align-items: center;
  gap: 8px;
}

.trial-card-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 4px;
  border-top: 1px dashed var(--border);
}

/* Audit trail */
.forced-reason-box {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-size: var(--text-sm);
  border: 1px solid var(--warn-border);
}

.audit-item {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.audit-item-warn {
  border-color: var(--warn-border);
  background: var(--warn-soft);
}

.audit-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
}

.audit-action {
  font-size: 12.5px;
  font-weight: 600;
}

.audit-time {
  font-size: 11px;
  color: var(--text-secondary);
}

.audit-reason {
  font-size: 12px;
  color: var(--text-primary);
  white-space: pre-wrap;
}

.audit-meta {
  font-size: 11px;
  color: var(--text-secondary);
}

.info-note,
.empty-inline {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: 12px;
}

/* Buttons */
.btn-primary,
.btn-secondary,
.btn-finalize,
.btn-version,
.btn-packed,
.btn-danger,
.btn-danger-outline {
  appearance: none;
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 15px;
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
  border: 1px solid transparent;
  transition: opacity 0.12s ease, background-color 0.12s ease, border-color 0.12s ease;
}

.btn-sm {
  min-height: 30px;
  padding: 4px 10px;
  font-size: var(--text-xs);
}

.btn-primary {
  background: var(--accent);
  color: var(--text-on-accent);
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}

.btn-secondary {
  background: var(--bg-surface);
  color: var(--text-primary);
  border-color: var(--border);
}

.btn-secondary:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.btn-finalize {
  background: var(--ok);
  color: var(--text-on-accent);
}

.btn-version {
  background: var(--info);
  color: var(--text-on-accent);
}

.btn-packed {
  background: var(--ok);
  color: var(--text-on-accent);
}

.btn-danger {
  background: var(--err);
  color: var(--text-on-accent);
}

.btn-danger-outline {
  background: var(--bg-surface);
  color: var(--err);
  border-color: var(--err-border);
}

button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-link {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--accent);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  padding: 2px 4px;
}

.btn-link-danger {
  color: var(--err);
}

/* Modals */
.modal-backdrop {
  position: fixed;
  inset: 0;
  background: var(--overlay-backdrop);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-5);
  z-index: 50;
}

.modal-card {
  width: 100%;
  max-width: 520px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-5);
  box-shadow: var(--shadow-lg);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.modal-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
}

.modal-desc {
  margin: 0;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.readiness-box {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-subtle);
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
}

.readiness-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
}

.mat-status-chip {
  margin-left: 6px;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.chip-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.chip-err {
  background: var(--err-soft);
  color: var(--err);
}

.unfinalized-gate {
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  border: 1px solid var(--err-border);
}

.gate-title {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--err);
}

.gate-desc {
  margin: 4px 0 8px;
  font-size: var(--text-xs);
  color: var(--err-strong);
}

.checkbox-row {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--err-strong);
  cursor: pointer;
}

.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 12px;
}

.lightbox-card {
  max-width: 90vw;
  max-height: 90vh;
  background: var(--bg-surface);
  border-radius: 10px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.lightbox-img {
  max-width: 82vw;
  max-height: 76vh;
  object-fit: contain;
  border-radius: 6px;
}

.lightbox-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12.5px;
}

.col-check {
  width: 30px;
  text-align: center;
}

.box-type-mini {
  display: inline-block;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  font-size: var(--text-xs);
  font-weight: 600;
}

.box-type-mini.box-over {
  background: var(--err-soft);
  color: var(--err-strong);
}

.box-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.gbt-card,
.box-param-card,
.box-result-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.box-summary-head,
.gbt-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.tier-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
}

.tier-cell {
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  font-size: 11px;
  color: var(--text-secondary);
}

.tier-cell.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 700;
}

.tier-cell-danger.active {
  border-color: var(--err);
  background: var(--err-soft);
  color: var(--err-strong);
}

.tier-range {
  font-family: var(--font-mono);
  font-size: 10.5px;
}

.tier-name {
  font-size: var(--text-xs);
  font-weight: 600;
}

.box-alert-danger {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.box-alert-warn {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.inline-check-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--text-primary);
  cursor: pointer;
}

.ratio-input-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.range-slider {
  flex: 1;
  min-width: 0;
}

.ratio-num-input {
  width: 66px;
  flex-shrink: 0;
}

.box-kpi-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 6px;
}

.box-kpi {
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.box-kpi-accent {
  background: var(--accent-soft);
  border-color: var(--accent-border);
}

.box-kpi-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.box-kpi-val,
.mono-val {
  font-family: var(--font-mono);
  font-size: var(--text-md);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}

.formula-box {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--bg-app);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.formula-title {
  font-size: var(--text-xs);
  font-weight: 700;
  color: var(--text-secondary);
  margin-bottom: 2px;
}

.formula-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--text-xs);
  padding: 2px 0;
  border-bottom: 1px dashed var(--border);
}

.formula-row:last-child {
  border-bottom: 0;
}

.formula-label {
  font-weight: 600;
  color: var(--text-primary);
  white-space: nowrap;
}

.formula-expr {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--text-secondary);
  text-align: right;
  word-break: break-word;
}

.unsaved-pill {
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  font-weight: 600;
}

.saved-pill {
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 11px;
  font-weight: 600;
}

.box-actions-bar {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-btn-gap);
  margin-top: var(--space-text-to-actions);
}

.modal-card-wide {
  width: 620px;
  max-width: 94vw;
}

.label-modal-section {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}

.mini-btn-row {
  display: flex;
  gap: 10px;
}

.label-task-checklist {
  max-height: 170px;
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-surface);
}

.label-task-row {
  display: grid;
  grid-template-columns: 20px auto 1fr auto auto;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border-bottom: 1px solid var(--border);
  font-size: 12px;
  cursor: pointer;
}

.label-task-row:last-child {
  border-bottom: 0;
}

.label-task-row:hover {
  background: var(--bg-app);
}

.label-task-name {
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.label-task-dims {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11.5px;
  color: var(--text-primary);
  white-space: nowrap;
}

.layout-mode-tabs {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
}

.mode-pill-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}

.mode-pill-btn.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}

.layout-config-box {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-subtle);
  border: 1px solid var(--border);
}

.thermal-presets-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.thermal-preset-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  padding: 4px 9px;
  border-radius: 6px;
  font-size: 11.5px;
  cursor: pointer;
}

.thermal-preset-btn.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.label-summary-pill {
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--accent-soft);
  color: var(--text-primary);
  font-size: 12px;
  line-height: 1.4;
}

.btn-batch-nest.active {
  appearance: none;
  border: 1px solid var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  min-height: var(--control-height-sm);
  padding: 8px 14px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
  font-weight: 600;
  cursor: pointer;
}

.btn-batch-nest.active:hover:not(:disabled) {
  background: var(--accent-soft-hover);
}

.cost-inline-tag {
  color: var(--accent);
  font-weight: 600;
}

.cost-summary-card {
  border-color: var(--accent-border);
  background: var(--accent-soft);
}

.cost-highlight {
  color: var(--accent);
  font-size: var(--text-lg);
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.orientation-record-card {
  margin-top: 6px;
  padding: 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-app);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.orientation-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.orientation-card-title {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--text-primary);
}

.orientation-policy-badge {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-pill);
  padding: 2px 8px;
}

.orientation-disclaimer {
  margin: 0;
  font-size: var(--text-xs);
  line-height: 1.5;
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  padding: 7px 9px;
}

.orientation-photo-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.orientation-photo-name {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  word-break: break-all;
}

.orientation-thumb-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 4px;
}

.orientation-thumb {
  width: 96px;
  height: 72px;
  object-fit: cover;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  cursor: zoom-in;
  background: var(--bg-surface);
}

.orientation-thumb-hint {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.btn-danger-link {
  color: var(--err);
}

.failure-fix-summary {
  margin-bottom: 14px;
  padding: 14px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.failure-fix-title {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--warn-strong);
}

.failure-fix-card {
  padding: 12px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1px solid var(--warn-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ff-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--text-sm);
}

.ff-stage {
  font-weight: 700;
  color: var(--warn-strong);
}

.ff-action {
  color: var(--text-secondary);
}

.ff-compare-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr) minmax(0, 0.9fr);
  gap: 8px;
  align-items: center;
}

.ff-col {
  padding: 7px 9px;
  border-radius: var(--radius-sm);
  font-size: var(--text-sm);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ff-before {
  background: var(--err-soft);
  color: var(--err-strong);
}

.ff-after {
  background: var(--ok-soft);
  color: var(--ok-strong);
}

.ff-delta {
  background: var(--info-soft);
  color: var(--info-strong);
}

.ff-col-label {
  font-size: var(--text-xs);
  opacity: 0.85;
}

.ff-arrow {
  font-weight: 700;
  color: var(--warn-strong);
}

.ff-note {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.audit-diff-pill {
  margin-top: 4px;
  padding: 5px 9px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--warn-strong);
}
</style>
