<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import ActionButton from "./components/ActionButton.vue";
import BatchNestingWorkspace from "./components/BatchNestingWorkspace.vue";
import CaptureWorkspace from "./components/CaptureWorkspace.vue";
import CostReportWorkspace from "./components/CostReportWorkspace.vue";
import CrateLoadingWorkspace from "./components/CrateLoadingWorkspace.vue";
import EquipmentWorkspace from "./components/EquipmentWorkspace.vue";
import GlobalFeedbackOverlay from "./components/GlobalFeedbackOverlay.vue";
import MaterialsWorkspace from "./components/MaterialsWorkspace.vue";
import NewTaskWizardWorkspace from "./components/NewTaskWizardWorkspace.vue";
import ScanWatchPromptModal from "./components/ScanWatchPromptModal.vue";
import SettingsWorkspace from "./components/SettingsWorkspace.vue";
import TasksWorkspace from "./components/TasksWorkspace.vue";
import WorkflowGuideWorkspace from "./components/WorkflowGuideWorkspace.vue";
import {
  fetchAppInfo,
  fetchDatabaseStatus,
  fetchSidecarVersion,
  fetchWorkspaceSession,
  saveWorkspaceSession,
  type AppRuntimeInfo,
  type CaptureViewTab,
  type DatabaseStatus,
  type PackagingTask,
  type SidecarVersionInfo,
} from "./lib/tauri";

type TabKey =
  | "wizard"
  | "tasks"
  | "capture"
  | "batch_nesting"
  | "crate_loading"
  | "reports"
  | "materials"
  | "equipment"
  | "guide"
  | "settings";

type TaskSubTab = "info" | "box" | "trials" | "audit";

interface TabItem {
  key: TabKey;
  label: string;
}

const tabs: TabItem[] = [
  { key: "wizard", label: "新建向导" },
  { key: "tasks", label: "任务" },
  { key: "capture", label: "取型" },
  { key: "batch_nesting", label: "拼板批次" },
  { key: "crate_loading", label: "外箱装载" },
  { key: "reports", label: "成本报表" },
  { key: "materials", label: "材料库" },
  { key: "equipment", label: "设备库" },
  { key: "guide", label: "使用流程" },
  { key: "settings", label: "设置与关于" },
];

const activeTab = ref<TabKey>("wizard");
const selectedTaskId = ref<number | null>(null);
const activeTaskSubTab = ref<TaskSubTab | null>(null);
const activeCaptureProjectId = ref<number | null>(null);
const activeCaptureViewTab = ref<CaptureViewTab | null>(null);
const recoveredTaskDraftJson = ref<string | null>(null);
const recoveredWizardDraftJson = ref<string | null>(null);
const pendingBatchTaskIds = ref<number[]>([]);
const activeBatchRecallId = ref<number | null>(null);
const activeLoadingPlanId = ref<number | null>(null);
const activeReportMonth = ref<string | null>(null);
const sessionReady = ref<boolean>(false);
const restoreEpoch = ref<number>(0);
const scanFocusSignal = ref<{ taskId: number; token: number } | null>(null);

const appInfo = ref<AppRuntimeInfo | null>(null);
const sidecarLoading = ref<boolean>(false);
const sidecarInfo = ref<SidecarVersionInfo | null>(null);
const sidecarError = ref<string | null>(null);

const dbStatus = ref<DatabaseStatus | null>(null);
const dbError = ref<string | null>(null);

function persistSession(): void {
  if (!sessionReady.value) return;
  void saveWorkspaceSession({
    active_tab: activeTab.value,
    selected_task_id: selectedTaskId.value,
    active_capture_project_id: activeCaptureProjectId.value,
    task_draft_json: recoveredTaskDraftJson.value,
    wizard_draft_json: recoveredWizardDraftJson.value,
  }).catch(() => {
    // Non-fatal; next state transition will retry
  });
}

function handleOpenTaskDesign(task: PackagingTask, viewTab?: CaptureViewTab | null): void {
  selectedTaskId.value = task.id;
  activeCaptureProjectId.value = task.capture_project_id;
  activeCaptureViewTab.value = viewTab ?? null;
  activeTab.value = "capture";
}

function handleBackToTask(taskId: number, subTab?: TaskSubTab | null): void {
  selectedTaskId.value = taskId;
  activeTaskSubTab.value = subTab ?? null;
  activeTab.value = "tasks";
}

function handleOpenTaskScan(taskId: number): void {
  selectedTaskId.value = taskId;
  activeTaskSubTab.value = null;
  activeTab.value = "tasks";
  scanFocusSignal.value = {
    taskId,
    token: (scanFocusSignal.value?.token ?? 0) + 1,
  };
}

function handleOpenBatchNesting(taskIds: number[]): void {
  activeBatchRecallId.value = null;
  pendingBatchTaskIds.value = [...taskIds];
  activeTab.value = "batch_nesting";
}

function handleOpenBatchRecord(batchId: number): void {
  activeBatchRecallId.value = batchId;
  activeTab.value = "batch_nesting";
}

function handleOpenLoadingPlan(planId: number): void {
  activeLoadingPlanId.value = planId;
  activeTab.value = "crate_loading";
}

function handleOpenReports(month: string): void {
  activeReportMonth.value = month;
  activeTab.value = "reports";
}

function handleTaskVersionCreated(newTask: PackagingTask): void {
  selectedTaskId.value = newTask.id;
  activeCaptureProjectId.value = newTask.capture_project_id;
}

function handleCaptureProjectSelected(projectId: number | null): void {
  activeCaptureProjectId.value = projectId;
}

function handleTaskDraftChanged(draftJson: string | null): void {
  recoveredTaskDraftJson.value = draftJson;
}

function handleWizardDraftChanged(draftJson: string | null): void {
  recoveredWizardDraftJson.value = draftJson;
}

function handleDataRestored(): void {
  selectedTaskId.value = null;
  activeTaskSubTab.value = null;
  activeCaptureProjectId.value = null;
  activeCaptureViewTab.value = null;
  recoveredTaskDraftJson.value = null;
  recoveredWizardDraftJson.value = null;
  pendingBatchTaskIds.value = [];
  activeBatchRecallId.value = null;
  activeLoadingPlanId.value = null;
  activeReportMonth.value = null;
  restoreEpoch.value += 1;
  void loadDatabaseStatus();
  void loadAppInfo();
}

async function loadAppInfo(): Promise<void> {
  try {
    appInfo.value = await fetchAppInfo();
  } catch {
    // Non-fatal fallback
  }
}

async function loadSidecarVersion(): Promise<void> {
  sidecarLoading.value = true;
  sidecarError.value = null;
  try {
    sidecarInfo.value = await fetchSidecarVersion();
  } catch (err) {
    sidecarInfo.value = null;
    sidecarError.value = err instanceof Error ? err.message : String(err);
  } finally {
    sidecarLoading.value = false;
  }
}

async function loadDatabaseStatus(): Promise<void> {
  dbError.value = null;
  try {
    dbStatus.value = await fetchDatabaseStatus();
  } catch (err) {
    dbStatus.value = null;
    dbError.value = err instanceof Error ? err.message : String(err);
  }
}

async function restoreWorkspaceSession(): Promise<void> {
  try {
    const session = await fetchWorkspaceSession();
    activeTab.value = session.active_tab;
    selectedTaskId.value = session.selected_task_id;
    activeCaptureProjectId.value = session.active_capture_project_id;
    recoveredTaskDraftJson.value = session.task_draft_json;
    recoveredWizardDraftJson.value = session.wizard_draft_json ?? null;
  } catch {
    // Fallback to defaults if session table unavailable
  } finally {
    sessionReady.value = true;
  }
}

watch([activeTab, selectedTaskId, activeCaptureProjectId], () => {
  persistSession();
});

onMounted(() => {
  void restoreWorkspaceSession();
  void loadAppInfo();
  void loadSidecarVersion();
  void loadDatabaseStatus();
});
</script>

<template>
  <div class="shell">
    <header class="topbar">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">PS</span>
        <div>
          <h1 class="brand-title">
            PackStudio
            <span v-if="appInfo" class="brand-version">v{{ appInfo.version }}</span>
          </h1>
          <p class="brand-sub">文物随型包装设计工具 · 尺寸单位 mm</p>
        </div>
      </div>

      <nav class="tabs" role="tablist" aria-label="主工作区页签">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          type="button"
          role="tab"
          :aria-selected="activeTab === tab.key"
          :class="['tab-btn', { active: activeTab === tab.key }]"
          @click="activeTab = tab.key"
        >
          {{ tab.label }}
        </button>
      </nav>

      <div class="sidecar-box">
        <span
          v-if="sidecarLoading"
          class="badge badge-neutral"
        >
          正在连接侧车…
        </span>
        <span
          v-else-if="sidecarInfo"
          class="badge badge-ok"
          :title="`${sidecarInfo.service} (PID ${sidecarInfo.pid})`"
        >
          Python 侧车 v{{ sidecarInfo.version }} (Python {{ sidecarInfo.python_version }})
        </span>
        <span
          v-else
          class="badge badge-err"
          :title="sidecarError ?? ''"
        >
          侧车未连接
        </span>
        <ActionButton
          type="button"
          class="refresh-btn"
          :loading="sidecarLoading"
          loading-text="检测中…"
          @click="loadSidecarVersion"
        >
          检测侧车
        </ActionButton>
      </div>
    </header>

    <main
      class="workspace workspace-capture"
      role="tabpanel"
    >
      <template v-if="sessionReady">
        <NewTaskWizardWorkspace
          v-if="activeTab === 'wizard'"
          :key="`wizard-${restoreEpoch}`"
          :initial-draft-json="recoveredWizardDraftJson"
          @draft-changed="handleWizardDraftChanged"
          @db-updated="loadDatabaseStatus"
          @open-task="(id) => handleBackToTask(id)"
          @open-task-design="(task) => handleOpenTaskDesign(task)"
          @open-tab="(tab) => (activeTab = tab)"
        />
        <TasksWorkspace
          v-else-if="activeTab === 'tasks'"
          :key="`tasks-${restoreEpoch}`"
          :selected-task-id="selectedTaskId"
          :initial-draft-json="recoveredTaskDraftJson"
          :initial-sub-tab="activeTaskSubTab"
          :focus-scan-signal="scanFocusSignal"
          @select-task="(id) => (selectedTaskId = id)"
          @open-task-design="(task) => handleOpenTaskDesign(task)"
          @open-batch-nesting="handleOpenBatchNesting"
          @open-batch-record="handleOpenBatchRecord"
          @draft-changed="handleTaskDraftChanged"
          @open-wizard="activeTab = 'wizard'"
          @db-updated="loadDatabaseStatus"
        />
        <CaptureWorkspace
          v-else-if="activeTab === 'capture'"
          :key="`capture-${restoreEpoch}`"
          :initial-project-id="activeCaptureProjectId"
          :initial-view-tab="activeCaptureViewTab"
          @project-selected="handleCaptureProjectSelected"
          @back-to-task="(id) => handleBackToTask(id)"
          @task-version-created="handleTaskVersionCreated"
          @db-updated="loadDatabaseStatus"
        />
        <BatchNestingWorkspace
          v-else-if="activeTab === 'batch_nesting'"
          :key="`batch-${restoreEpoch}`"
          :initial-task-ids="pendingBatchTaskIds"
          :initial-batch-id="activeBatchRecallId"
          @open-task="(id) => handleBackToTask(id)"
          @open-reports="handleOpenReports"
          @db-updated="loadDatabaseStatus"
        />
        <CrateLoadingWorkspace
          v-else-if="activeTab === 'crate_loading'"
          :key="`crate-${restoreEpoch}`"
          :initial-plan-id="activeLoadingPlanId"
          @open-task="(id) => handleBackToTask(id)"
          @db-updated="loadDatabaseStatus"
        />
        <CostReportWorkspace
          v-else-if="activeTab === 'reports'"
          :key="`reports-${restoreEpoch}`"
          :initial-month="activeReportMonth"
          @open-task="(id) => handleBackToTask(id)"
          @open-batch="handleOpenBatchRecord"
        />
        <MaterialsWorkspace
          v-else-if="activeTab === 'materials'"
          :key="`materials-${restoreEpoch}`"
          @db-updated="loadDatabaseStatus"
        />
        <EquipmentWorkspace
          v-else-if="activeTab === 'equipment'"
          :key="`equipment-${restoreEpoch}`"
          @db-updated="loadDatabaseStatus"
        />
        <WorkflowGuideWorkspace
          v-else-if="activeTab === 'guide'"
          :key="`guide-${restoreEpoch}`"
          @open-tab="(tab) => (activeTab = tab)"
          @open-task="(id, subTab) => handleBackToTask(id, subTab)"
          @open-task-design="(task, viewTab) => handleOpenTaskDesign(task, viewTab)"
          @open-batch-record="handleOpenBatchRecord"
          @open-loading-plan="handleOpenLoadingPlan"
        />
        <SettingsWorkspace
          v-else-if="activeTab === 'settings'"
          :sidecar-info="sidecarInfo"
          :db-status="dbStatus"
          @data-restored="handleDataRestored"
          @demo-data-changed="handleDataRestored"
          @db-updated="loadDatabaseStatus"
        />
      </template>
    </main>

    <footer class="statusbar">
      <div class="status-item">
        <span class="status-label">几何计算侧车：</span>
        <span v-if="sidecarInfo">
          {{ sidecarInfo.service }} v{{ sidecarInfo.version }} · 协议 v{{
            sidecarInfo.protocol_version
          }}
          · PID {{ sidecarInfo.pid }} · 单位 {{ sidecarInfo.unit }}
        </span>
        <span v-else-if="sidecarLoading">检测中…</span>
        <span v-else class="status-err">{{ sidecarError ?? "不可用" }}</span>
      </div>

      <div class="status-item">
        <span class="status-label">本地 SQLite：</span>
        <span v-if="dbStatus" :title="dbStatus.db_path">
          SQLite {{ dbStatus.sqlite_version }} · 迁移 v{{ dbStatus.schema_version }}（已应用
          {{ dbStatus.applied_migrations }} 项）
        </span>
        <span v-else-if="dbError" class="status-err">{{ dbError }}</span>
        <span v-else>初始化中…</span>
      </div>
    </footer>

    <GlobalFeedbackOverlay />
    <ScanWatchPromptModal
      :selected-task-id="selectedTaskId"
      @open-task-scan="handleOpenTaskScan"
      @db-updated="loadDatabaseStatus"
    />
  </div>
</template>

<style scoped>
.shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--bg-app);
}

.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 9px 12px;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
  min-width: 0;
}

.brand {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-shrink: 0;
}

.brand-mark {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  flex-shrink: 0;
  border-radius: 8px;
  background: var(--accent);
  color: #ffffff;
  font-weight: 700;
  font-size: 13px;
  letter-spacing: 0.04em;
}

.brand-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.2;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}

.brand-version {
  font-size: 11px;
  font-weight: 500;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.brand-sub {
  margin: 2px 0 0;
  font-size: 11px;
  color: var(--text-secondary);
  white-space: nowrap;
}

.tabs {
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: 10px;
  background: var(--bg-subtle);
  min-width: 0;
  flex: 0 1 auto;
  overflow-x: auto;
  scrollbar-width: none;
}

.tabs::-webkit-scrollbar {
  display: none;
}

.tab-btn {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  padding: 5px 7px;
  border-radius: 7px;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.tab-btn:hover {
  color: var(--text-primary);
}

.tab-btn.active {
  background: var(--bg-surface);
  color: var(--accent);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.sidecar-box {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  min-width: 0;
}

.badge {
  display: inline-block;
  padding: 4px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.3;
  white-space: nowrap;
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.badge-neutral {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.badge-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.badge-err {
  background: var(--err-soft);
  color: var(--err);
}

.refresh-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: 6px;
  padding: 4px 10px;
  font-size: 12px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}

.refresh-btn:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.refresh-btn:disabled {
  opacity: 0.6;
  cursor: default;
}

.workspace {
  flex: 1;
  min-height: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
  overflow: auto;
}

.workspace-capture {
  padding: 0;
  align-items: stretch;
  justify-content: stretch;
  overflow: hidden;
}

.statusbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 8px 20px;
  background: var(--bg-surface);
  border-top: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-secondary);
}

.status-item {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.status-label {
  font-weight: 500;
  color: var(--text-primary);
}

.status-err {
  color: var(--err);
}
</style>
