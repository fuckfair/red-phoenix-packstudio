<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import ActionButton from "./ActionButton.vue";
import { listTasks, type PackagingTask } from "../lib/tauri";
import {
  createTaskAndImportScanModel,
  DEFAULT_SCANNER_MODEL,
  formatScanBytes,
  importTaskScanModel,
  inspectScanModelFile,
  listenScanWatchDetected,
  type ScanModelInspectResponse,
  type ScanWatchDetectedEvent,
} from "../lib/scanTauri";
import {
  listScannerEquipment,
  pickDefaultScannerModel,
  resolveScannerModelOptions,
} from "../lib/scannerEquipment";
import type { EquipmentProfile } from "../lib/tauri";

const props = defineProps<{
  selectedTaskId: number | null;
}>();

const emit = defineEmits<{
  (e: "open-task-scan", taskId: number): void;
  (e: "db-updated"): void;
}>();

const queue = ref<ScanWatchDetectedEvent[]>([]);
const activeEvent = computed<ScanWatchDetectedEvent | null>(() => queue.value[0] ?? null);

const availableTasks = ref<PackagingTask[]>([]);
const targetMode = ref<"existing" | "new_task">("existing");
const chosenTaskId = ref<number | null>(null);
const conflictMode = ref<"overwrite" | "new_version">("overwrite");
const scannerModel = ref<string>(DEFAULT_SCANNER_MODEL);
const scannerProfiles = ref<EquipmentProfile[]>([]);
const scannerModelChoices = computed<string[]>(() =>
  resolveScannerModelOptions(scannerProfiles.value, scannerModel.value)
);

async function loadScannerProfiles(): Promise<void> {
  const profiles = await listScannerEquipment();
  scannerProfiles.value = profiles;
  scannerModel.value = pickDefaultScannerModel(profiles, scannerModel.value);
}

// New task fields
const newArtifactName = ref<string>("");
const newTaskCode = ref<string>("");

// Inspection & unit confirmation state
const inspecting = ref<boolean>(false);
const inspectResult = ref<ScanModelInspectResponse | null>(null);
const inspectError = ref<string | null>(null);
const selectedScaleFactor = ref<number>(1.0);
const selectedUnitNote = ref<string>("mm (原值)");
const unitChoiceConfirmed = ref<boolean>(false);

const submitting = ref<boolean>(false);
const submitError = ref<string | null>(null);

let unlistenFn: (() => void) | null = null;

const hasSameNameConflict = computed<boolean>(() => {
  if (!activeEvent.value) return false;
  if (targetMode.value !== "existing" || chosenTaskId.value === null) return false;
  if (inspectResult.value?.has_same_name_in_task) return true;
  return activeEvent.value.matching_models.some((m) => m.task_id === chosenTaskId.value);
});

const isSameNameUpdateEvent = computed<boolean>(() => {
  if (!activeEvent.value) return false;
  return activeEvent.value.event_kind === "updated" || activeEvent.value.matching_models.length > 0;
});

const unitNeedsExplicitChoice = computed<boolean>(
  () => inspectResult.value?.inspect.unit_check.status === "warning"
);

function deriveArtifactStem(filename: string): string {
  const dot = filename.lastIndexOf(".");
  return dot > 0 ? filename.slice(0, dot) : filename;
}

function generateDefaultTaskCode(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `RP-SCAN-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(
    now.getHours()
  )}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}

async function prepareForActiveEvent(): Promise<void> {
  const ev = activeEvent.value;
  if (!ev) return;

  inspectResult.value = null;
  inspectError.value = null;
  submitError.value = null;
  selectedScaleFactor.value = 1.0;
  selectedUnitNote.value = "mm (原值)";
  unitChoiceConfirmed.value = false;
  scannerModel.value = pickDefaultScannerModel(scannerProfiles.value, DEFAULT_SCANNER_MODEL);
  newArtifactName.value = deriveArtifactStem(ev.filename);
  newTaskCode.value = generateDefaultTaskCode();

  try {
    const tasks = await listTasks();
    availableTasks.value = Array.isArray(tasks) ? tasks : [];
  } catch {
    availableTasks.value = [];
  }

  const unlockedTasks = availableTasks.value.filter((t) => !t.is_locked);
  const matchingUnlocked = ev.matching_models.find((m) =>
    unlockedTasks.some((t) => t.id === m.task_id)
  );
  const currentUnlocked =
    props.selectedTaskId !== null
      ? unlockedTasks.find((t) => t.id === props.selectedTaskId) ?? null
      : null;

  if (currentUnlocked) {
    targetMode.value = "existing";
    chosenTaskId.value = currentUnlocked.id;
  } else if (matchingUnlocked) {
    targetMode.value = "existing";
    chosenTaskId.value = matchingUnlocked.task_id;
  } else if (unlockedTasks.length > 0) {
    targetMode.value = "existing";
    chosenTaskId.value = unlockedTasks[0].id;
  } else {
    targetMode.value = "new_task";
    chosenTaskId.value = null;
  }

  conflictMode.value =
    ev.event_kind === "updated" || ev.matching_models.some((m) => m.task_id === chosenTaskId.value)
      ? "overwrite"
      : "new_version";

  await runInspect(ev.file_path, 1.0, "mm (原值)", false);
}

async function runInspect(
  filePath: string,
  scaleFactor: number,
  unitNote: string,
  confirmedUnit: boolean
): Promise<void> {
  inspecting.value = true;
  inspectError.value = null;
  try {
    const res = await inspectScanModelFile({
      filePath,
      scaleFactor,
      taskId: targetMode.value === "existing" ? chosenTaskId.value : null,
      includePreview: false,
    });
    inspectResult.value = res;
    selectedScaleFactor.value = scaleFactor;
    selectedUnitNote.value = unitNote;
    unitChoiceConfirmed.value = confirmedUnit || res.inspect.unit_check.status === "ok";
  } catch (err) {
    inspectResult.value = null;
    inspectError.value = err instanceof Error ? err.message : String(err);
  } finally {
    inspecting.value = false;
  }
}

async function handleSelectUnitOption(scaleFactor: number, label: string): Promise<void> {
  if (!activeEvent.value || inspecting.value) return;
  await runInspect(activeEvent.value.file_path, scaleFactor, label, true);
}

function dismissCurrent(): void {
  if (submitting.value) return;
  queue.value = queue.value.slice(1);
  if (queue.value.length > 0) {
    void prepareForActiveEvent();
  }
}

async function handleConfirmImport(): Promise<void> {
  const ev = activeEvent.value;
  if (!ev || submitting.value || !inspectResult.value) return;
  if (unitNeedsExplicitChoice.value && !unitChoiceConfirmed.value) {
    submitError.value = "模型单位存在异常，请先点击选择一个换算倍率（或保持原值）后再导入。";
    return;
  }

  submitting.value = true;
  submitError.value = null;
  try {
    if (targetMode.value === "existing") {
      if (chosenTaskId.value === null) {
        submitError.value = "请选择目标任务，或切换为「新建任务并导入」。";
        return;
      }
      const res = await importTaskScanModel({
        task_id: chosenTaskId.value,
        file_path: ev.file_path,
        scale_factor: selectedScaleFactor.value,
        unit_note: selectedUnitNote.value,
        scanner_model: scannerModel.value.trim() || DEFAULT_SCANNER_MODEL,
        conflict_mode: hasSameNameConflict.value ? conflictMode.value : "new_version",
      });
      const targetId = res.model.task_id;
      queue.value = queue.value.slice(1);
      emit("db-updated");
      emit("open-task-scan", targetId);
      if (queue.value.length > 0) {
        void prepareForActiveEvent();
      }
    } else {
      const name = newArtifactName.value.trim();
      const code = newTaskCode.value.trim();
      if (!name || !code) {
        submitError.value = "新建任务时请填写文物名称和任务编号。";
        return;
      }
      const res = await createTaskAndImportScanModel({
        file_path: ev.file_path,
        artifact_name: name,
        task_code: code,
        scale_factor: selectedScaleFactor.value,
        unit_note: selectedUnitNote.value,
        scanner_model: scannerModel.value.trim() || DEFAULT_SCANNER_MODEL,
      });
      const createdId = res.detail.task.id;
      queue.value = queue.value.slice(1);
      emit("db-updated");
      emit("open-task-scan", createdId);
      if (queue.value.length > 0) {
        void prepareForActiveEvent();
      }
    }
  } catch (err) {
    submitError.value = err instanceof Error ? err.message : String(err);
  } finally {
    submitting.value = false;
  }
}

onMounted(async () => {
  void loadScannerProfiles();
  unlistenFn = await listenScanWatchDetected((ev) => {
    // Deduplicate same file_path already queued
    const already = queue.value.some((q) => q.file_path === ev.file_path);
    if (!already) {
      queue.value = [...queue.value, ev];
      if (queue.value.length === 1) {
        void prepareForActiveEvent();
      }
    }
  });
});

onBeforeUnmount(() => {
  if (unlistenFn) {
    unlistenFn();
    unlistenFn = null;
  }
});
</script>

<template>
  <div v-if="activeEvent" class="watch-backdrop" role="dialog" aria-modal="true" data-testid="scan-watch-modal">
    <div class="watch-dialog">
      <div class="watch-head">
        <div>
          <span :class="['event-pill', isSameNameUpdateEvent ? 'pill-update' : 'pill-new']">
            {{ isSameNameUpdateEvent ? "同名模型文件已更新" : "监听目录发现新三维模型" }}
          </span>
          <h3 class="watch-title">{{ activeEvent.filename }}</h3>
          <p class="watch-path">
            {{ activeEvent.file_path }} · {{ activeEvent.file_format.toUpperCase() }} ·
            {{ formatScanBytes(activeEvent.file_size_bytes) }}
          </p>
        </div>
        <button type="button" class="close-btn" :disabled="submitting" @click="dismissCurrent">
          ✕
        </button>
      </div>

      <!-- Inspect status / point-cloud error / unit check -->
      <div v-if="inspecting" class="inspect-loading">正在解析模型几何与单位校验…</div>

      <div v-else-if="inspectError" class="banner banner-err" data-testid="watch-inspect-error">
        {{ inspectError }}
      </div>

      <template v-else-if="inspectResult">
        <div class="inspect-summary">
          <span>
            顶点 {{ inspectResult.inspect.vertex_count.toLocaleString() }} · 三角面
            {{ inspectResult.inspect.face_count.toLocaleString() }}
          </span>
          <strong>
            包围盒：{{ inspectResult.inspect.bbox_mm.length_x_mm.toFixed(1) }} ×
            {{ inspectResult.inspect.bbox_mm.width_y_mm.toFixed(1) }} ×
            {{ inspectResult.inspect.bbox_mm.height_z_mm.toFixed(1) }} mm
          </strong>
        </div>

        <div
          v-if="inspectResult.inspect.unit_check.status === 'warning'"
          class="unit-warn-box"
          data-testid="watch-unit-warning"
        >
          <div class="unit-warn-title">{{ inspectResult.inspect.unit_check.title }}</div>
          <p class="unit-warn-msg">{{ inspectResult.inspect.unit_check.message }}</p>
          <div class="unit-opts">
            <button
              v-for="opt in inspectResult.inspect.unit_check.options"
              :key="opt.scale_factor"
              type="button"
              :class="[
                'unit-opt-btn',
                {
                  selected:
                    unitChoiceConfirmed &&
                    Math.abs(selectedScaleFactor - opt.scale_factor) < 1e-6,
                },
              ]"
              @click="handleSelectUnitOption(opt.scale_factor, opt.label)"
            >
              <span>{{ opt.label }}</span>
              <small>
                {{ opt.preview_bbox_mm.length_x_mm.toFixed(1) }}×{{
                  opt.preview_bbox_mm.width_y_mm.toFixed(1)
                }}×{{ opt.preview_bbox_mm.height_z_mm.toFixed(1) }} mm
              </small>
            </button>
          </div>
        </div>

        <!-- Import destination: Current/Existing Task vs New Task -->
        <div class="mode-switch">
          <label class="mode-option">
            <input v-model="targetMode" type="radio" value="existing" />
            <span>导入到当前 / 已有任务</span>
          </label>
          <label class="mode-option">
            <input v-model="targetMode" type="radio" value="new_task" />
            <span>新建任务并导入</span>
          </label>
        </div>

        <div v-if="targetMode === 'existing'" class="target-box">
          <label class="field">
            <span class="field-label">目标包装任务</span>
            <select v-model="chosenTaskId" class="select-input">
              <option v-if="availableTasks.filter((t) => !t.is_locked).length === 0" :value="null">
                暂无可编辑任务（请切换为新建任务）
              </option>
              <option
                v-for="t in availableTasks.filter((x) => !x.is_locked)"
                :key="t.id"
                :value="t.id"
              >
                {{ t.task_code }} · {{ t.artifact_name
                }}{{ t.id === selectedTaskId ? "（当前任务）" : "" }}
              </option>
            </select>
          </label>

          <!-- Same-name file update: overwrite vs save new version -->
          <div
            v-if="hasSameNameConflict || isSameNameUpdateEvent"
            class="conflict-choice"
            data-testid="watch-conflict-choice"
          >
            <div class="conflict-label">同名文件更新处理方式：</div>
            <div class="conflict-radios">
              <label class="mode-option">
                <input v-model="conflictMode" type="radio" value="overwrite" />
                <span>覆盖原模型</span>
              </label>
              <label class="mode-option">
                <input v-model="conflictMode" type="radio" value="new_version" />
                <span>另存为新版本</span>
              </label>
            </div>
          </div>
        </div>

        <div v-else class="target-box">
          <div class="form-row-2">
            <label class="field">
              <span class="field-label">文物名称 *</span>
              <input v-model="newArtifactName" type="text" class="text-input" />
            </label>
            <label class="field">
              <span class="field-label">任务编号 *</span>
              <input v-model="newTaskCode" type="text" class="text-input" />
            </label>
          </div>
          <p class="field-hint">
            新建任务将自动填入本次扫描包围盒尺寸（{{
              inspectResult.inspect.bbox_mm.length_x_mm.toFixed(1)
            }}
            × {{ inspectResult.inspect.bbox_mm.width_y_mm.toFixed(1) }} ×
            {{ inspectResult.inspect.bbox_mm.height_z_mm.toFixed(1) }} mm）。
          </p>
        </div>

        <label class="field inline-scanner">
          <span class="field-label">绑定扫描仪型号（设备库）</span>
          <select
            v-model="scannerModel"
            class="text-input scanner-short"
            data-testid="watch-scanner-select"
          >
            <option v-for="name in scannerModelChoices" :key="name" :value="name">
              {{ name }}
            </option>
          </select>
        </label>
      </template>

      <div v-if="submitError" class="banner banner-err">{{ submitError }}</div>

      <div class="watch-footer">
        <span v-if="queue.length > 1" class="queue-hint">队列中还有 {{ queue.length - 1 }} 个待处理文件</span>
        <div class="footer-btns">
          <button type="button" class="btn btn-subtle" :disabled="submitting" @click="dismissCurrent">
            暂不导入
          </button>
          <ActionButton
            v-if="inspectResult && !inspectError"
            type="button"
            class="btn btn-primary"
            :loading="submitting"
            loading-text="导入中…"
            :disabled="inspecting || (unitNeedsExplicitChoice && !unitChoiceConfirmed)"
            @click="handleConfirmImport"
          >
            {{
              targetMode === "existing"
                ? hasSameNameConflict && conflictMode === "overwrite"
                  ? "覆盖导入到任务"
                  : hasSameNameConflict
                    ? "另存新版本并导入"
                    : "导入到所选任务"
                : "新建任务并导入"
            }}
          </ActionButton>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.watch-backdrop {
  position: fixed;
  inset: 0;
  z-index: 1200;
  background: var(--overlay-backdrop);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}

.watch-dialog {
  width: min(560px, 95vw);
  max-height: 90vh;
  overflow-y: auto;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-card-pad);
  box-shadow: var(--shadow-lg);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.watch-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.event-pill {
  display: inline-block;
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  margin-bottom: 6px;
}

.pill-new {
  background: var(--info-soft);
  color: var(--info-strong);
}

.pill-update {
  background: var(--warn-soft);
  color: var(--warn-strong);
}

.watch-title {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  word-break: break-all;
}

.watch-path {
  margin: 4px 0 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  word-break: break-all;
}

.close-btn {
  border: 0;
  background: transparent;
  font-size: var(--text-md);
  color: var(--text-secondary);
  cursor: pointer;
}

.inspect-loading {
  padding: 14px;
  text-align: center;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  background: var(--bg-subtle);
  border-radius: var(--radius-md);
}

.inspect-summary {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
}

.unit-warn-box {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-md);
  padding: 12px;
}

.unit-warn-title {
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--warn-strong);
}

.unit-warn-msg {
  margin: 4px 0 10px;
  font-size: var(--text-sm);
  color: var(--warn-strong);
  line-height: 1.5;
}

.unit-opts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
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
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.unit-opt-btn small {
  font-weight: 400;
  color: var(--text-secondary);
}

.unit-opt-btn.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: 0 0 0 1px var(--accent);
}

.mode-switch {
  display: flex;
  gap: 16px;
  padding: 4px 0;
}

.mode-option {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-base);
  font-weight: 500;
  cursor: pointer;
}

.target-box {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.field-label {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.text-input,
.select-input {
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-base);
}

.inline-scanner {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}

.scanner-short {
  width: 140px;
}

.field-hint {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.conflict-choice {
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
}

.conflict-label {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--info-strong);
  margin-bottom: 6px;
}

.conflict-radios {
  display: flex;
  gap: 14px;
}

.banner-err {
  padding: 8px 12px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  color: var(--err);
  border: 1px solid var(--err-border);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.watch-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding-top: var(--space-2);
}

.queue-hint {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.footer-btns {
  display: flex;
  gap: var(--space-btn-gap);
  margin-left: auto;
}

.btn {
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 8px 14px;
  font-size: var(--text-base);
  font-weight: 500;
  cursor: pointer;
}

.btn-primary {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.btn-subtle {
  background: var(--bg-subtle);
  color: var(--text-primary);
}
</style>
