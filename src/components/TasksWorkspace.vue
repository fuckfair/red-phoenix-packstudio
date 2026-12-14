<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import { isTaskRunning, runAsyncTask } from "../lib/asyncTask";
import {
  applyTrialGapAdjustment,
  createTask,
  createTaskVersion,
  createTrialFitting,
  deleteTask,
  deleteTrialFitting,
  exportTaskRppack,
  finalizeTask,
  getTaskDetail,
  importTaskRppack,
  listEquipment,
  listMaterials,
  listTasks,
  markTaskPacked,
  pickRppackOpenPath,
  pickRppackSavePath,
  readTrialFittingPhotoObjectUrl,
  saveTaskDraft,
  updateTask,
  uploadTrialFittingPhoto,
  type EquipmentProfile,
  type MaterialProfile,
  type MaterialStatus,
  type PackagingLevel,
  type PackagingTask,
  type RppackExportResult,
  type TaskDetail,
  type TaskInput,
  type TaskStatus,
  type TrialFitRating,
} from "../lib/tauri";

const props = defineProps<{
  selectedTaskId?: number | null;
  initialDraftJson?: string | null;
}>();

const emit = defineEmits<{
  (e: "db-updated"): void;
  (e: "open-task-design", task: PackagingTask): void;
  (e: "select-task", taskId: number | null): void;
  (e: "draft-changed", draftJson: string | null): void;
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
  trial_gap_applied: "应用间隙修正",
  finalized: "设计定稿锁定",
  finalized_forced_unfinalized_material: "未定版材料强制通过定稿",
  version_created: "新建设计版本",
  rppack_exported: "导出 .rppack",
  rppack_imported: "导入 .rppack",
};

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
const detailSubTab = ref<"info" | "trials" | "audit">("info");
const confirmDeleteId = ref<number | null>(null);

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
const formMaterialId = ref<number | null>(null);
const formEquipmentId = ref<number | null>(null);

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

const canConfirmFinalize = computed<boolean>(() => {
  if (isBoundMaterialFinalized.value) return true;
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
  formMaterialId.value = t.material_id;
  formEquipmentId.value = t.equipment_id;
  trialOperator.value = t.assignee;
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
  try {
    const detail = await getTaskDetail(taskId);
    selectedDetail.value = detail;
    populateFormFromDetail(detail);
    emit("select-task", detail.task.id);
    await loadTrialPhotoThumbnails(detail);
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
    equipmentList.value = eqList;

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
      clearTaskFormDraft();
      await loadAll(savedDetail.task.id);
      noticeMessage.value = `已创建任务「${savedDetail.task.task_code} ${savedDetail.task.artifact_name}」。`;
      emit("db-updated");
      if (openAfterCreate) {
        emit("open-task-design", savedDetail.task);
      }
    } else {
      savedDetail = await updateTask(selectedDetail.value.task.id, payload);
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

// Finalization workflow (with strict material status validation & audit trail)
function openFinalizeModal(): void {
  if (!selectedDetail.value) return;
  finalizeActor.value = selectedDetail.value.task.assignee;
  finalizeForceUnfinalized.value = false;
  finalizeOverrideReason.value = "";
  finalizeModalError.value = null;
  showFinalizeModal.value = true;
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
        label: "正在校验 SHA-256 并导入 .rppack 项目文件…",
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
    formMaterialId,
    formEquipmentId,
  ],
  () => {
    scheduleTaskFormDraftSave();
  }
);

onMounted(() => {
  void loadAll(props.selectedTaskId ?? null);
});

onBeforeUnmount(() => {
  flushTaskFormDraftNow();
  revokeTrialPhotoUrls();
  clearPendingTrialFile();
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
              <th>编号 / 版本</th>
              <th>文物名称 / 类型</th>
              <th>尺寸 (mm) / 重量</th>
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
              <td class="cell-code">
                <div class="code-line">
                  <span class="mono-code">{{ task.task_code }}</span>
                  <span class="version-chip">v{{ task.version_no }}</span>
                  <span v-if="task.is_locked" class="lock-chip" title="已定稿锁定">🔒</span>
                </div>
              </td>
              <td>
                <div class="artifact-name">{{ task.artifact_name }}</div>
                <div class="sub-text">{{ task.artifact_type || "未填类型" }}</div>
              </td>
              <td>
                <div class="mono-dim">{{ formatDims(task) }}</div>
                <div class="sub-text">{{ formatWeight(task.weight_g) }}</div>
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
      :default-width="480"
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
              基本信息与绑定
            </button>
            <button
              type="button"
              :class="['subtab-btn', { active: detailSubTab === 'trials' }]"
              @click="detailSubTab = 'trials'"
            >
              试装记录 ({{ selectedDetail.trial_fittings.length }})
            </button>
            <button
              type="button"
              :class="['subtab-btn', { active: detailSubTab === 'audit' }]"
              @click="detailSubTab = 'audit'"
            >
              定稿与留痕 ({{ selectedDetail.audit_logs.length }})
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
                          selectedDetail.project.calibration_mode === "auto" ? "ArUco 自动" : "手动两点"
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

        <!-- SUB-TAB 2: Trial Fitting Records -->
        <div v-else-if="selectedDetail && detailSubTab === 'trials'" class="trials-section">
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
                { 'audit-item-warn': log.action === 'finalized_forced_unfinalized_material' },
              ]"
            >
              <div class="audit-head">
                <span class="audit-action">{{ AUDIT_ACTION_LABELS[log.action] || log.action }}</span>
                <span class="audit-time">{{ log.created_at }}</span>
              </div>
              <div v-if="log.reason" class="audit-reason">{{ log.reason }}</div>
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

        <div v-if="!isBoundMaterialFinalized" class="unfinalized-gate">
          <div class="gate-title">⚠️ 未定版材料拦截</div>
          <p class="gate-desc">
            当前绑定材料未处于「在用（已定版）」状态，按规范不允许直接定稿。请先前往材料库定版或更换已定版材料；如确需特批放行，请勾选下方强制通过并填写理由（永久留痕）。
          </p>
          <label class="checkbox-row">
            <input v-model="finalizeForceUnfinalized" type="checkbox" />
            <span>确认以未定版材料强制通过定稿（将永久记入审计日志与 .rppack 文件）</span>
          </label>
          <label v-if="finalizeForceUnfinalized" class="field" style="margin-top: 8px;">
            <span class="field-label">强制通过理由 <em class="req">*</em></span>
            <textarea
              v-model="finalizeOverrideReason"
              rows="3"
              class="input textarea"
              placeholder="请填写特批原因、审批人或应急运输说明（至少 2 个字）…"
            />
          </label>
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
.tasks-layout {
  display: flex;
  width: 100%;
  height: 100%;
  min-height: 0;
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
  gap: 12px;
}

.column-title {
  margin: 0;
  font-size: 17px;
  font-weight: 600;
}

.column-sub {
  margin: 2px 0 0;
  font-size: 12px;
  color: var(--text-secondary);
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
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
  height: 34px;
  padding: 0 10px;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  font-size: 13px;
}

.filter-select {
  height: 34px;
  padding: 0 10px;
  border-radius: 7px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  font-size: 13px;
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
  color: var(--ok);
  border: 1px solid rgba(31, 122, 76, 0.2);
}

.banner-err {
  background: var(--err-soft);
  color: var(--err);
  border: 1px solid rgba(180, 35, 24, 0.22);
}

.table-wrap {
  flex: 1;
  min-height: 0;
  overflow: auto;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 10px;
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
  border-collapse: collapse;
  font-size: 12.5px;
}

.data-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  text-align: left;
  padding: 10px 10px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border);
  color: var(--text-secondary);
  font-weight: 600;
  white-space: nowrap;
}

.data-table td {
  padding: 10px 10px;
  border-bottom: 1px solid var(--border);
  vertical-align: middle;
}

.data-row {
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.data-row:hover {
  background: #f8f9fb;
}

.data-row.active {
  background: var(--accent-soft);
}

.code-line {
  display: flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
}

.mono-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-weight: 600;
  font-size: 12.5px;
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
}

.sub-text {
  font-size: 11.5px;
  color: var(--text-secondary);
}

.level-pill,
.status-pill {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}

.level-grade_1 {
  background: #fef3c7;
  color: #92400e;
}
.level-grade_2 {
  background: #e0f2fe;
  color: #075985;
}
.level-grade_3 {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}
.level-custom {
  background: #f3e8ff;
  color: #6b21a8;
}

.status-draft {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}
.status-designing {
  background: #dbeafe;
  color: #1d4ed8;
}
.status-trial_pending {
  background: #fef3c7;
  color: #b45309;
}
.status-finalized {
  background: var(--ok-soft);
  color: var(--ok);
}
.status-packed {
  background: #e0e7ff;
  color: #3730a3;
}

.forced-mini {
  margin-top: 2px;
  font-size: 10.5px;
  color: #b45309;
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
  font-size: 11px;
  background: var(--bg-subtle);
  color: #9ca3af;
}

.dot.on {
  background: var(--ok-soft);
  color: var(--ok);
  font-weight: 600;
}

.trial-count-chip {
  padding: 1px 6px;
  border-radius: 5px;
  background: #fef3c7;
  color: #92400e;
  font-size: 11px;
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
  border-radius: 4px;
  background: #fef3c7;
  color: #b45309;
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
  margin: 4px 0 0;
  font-size: 16px;
  font-weight: 600;
}

.lock-banner {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fef3c7;
  color: #92400e;
  font-size: 12px;
  border: 1px solid #fde68a;
}

.action-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.export-summary-box {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 12px;
  border: 1px solid rgba(31, 122, 76, 0.22);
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
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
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
  font-size: 12px;
  font-weight: 500;
  color: var(--text-secondary);
}

.req {
  color: var(--err);
  font-style: normal;
}

.input {
  width: 100%;
  height: 32px;
  padding: 4px 8px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 13px;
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
  font-size: 11.5px;
  color: #b45309;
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
  gap: 8px;
  flex-wrap: wrap;
  padding-top: 6px;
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
  background: #fef3c7;
  color: #b45309;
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
  border-radius: 6px;
  background: #fef3c7;
  color: #92400e;
  font-size: 12.5px;
  border: 1px solid #fde68a;
}

.audit-item {
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.audit-item-warn {
  border-color: #f59e0b;
  background: #fffbeb;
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
  border-radius: 7px;
  padding: 7px 12px;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  border: 1px solid transparent;
  transition: opacity 0.12s ease, background-color 0.12s ease;
}

.btn-sm {
  padding: 4px 9px;
  font-size: 12px;
}

.btn-primary {
  background: var(--accent);
  color: #ffffff;
}

.btn-secondary {
  background: var(--bg-surface);
  color: var(--text-primary);
  border-color: var(--border);
}

.btn-finalize {
  background: var(--ok);
  color: #ffffff;
}

.btn-version {
  background: #1d4ed8;
  color: #ffffff;
}

.btn-packed {
  background: #4338ca;
  color: #ffffff;
}

.btn-danger {
  background: var(--err);
  color: #ffffff;
}

.btn-danger-outline {
  background: var(--bg-surface);
  color: var(--err);
  border-color: rgba(180, 35, 24, 0.35);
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
  background: rgba(15, 23, 42, 0.45);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  z-index: 50;
}

.modal-card {
  width: 100%;
  max-width: 520px;
  background: var(--bg-surface);
  border-radius: 12px;
  padding: 20px;
  box-shadow: 0 20px 50px rgba(0, 0, 0, 0.22);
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
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #fecaca;
}

.gate-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--err);
}

.gate-desc {
  margin: 4px 0 8px;
  font-size: 12px;
  color: #7f1d1d;
}

.checkbox-row {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: #991b1b;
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
</style>
