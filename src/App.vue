<script setup lang="ts">
import { onMounted, ref, watch } from "vue";
import ActionButton from "./components/ActionButton.vue";
import BatchNestingWorkspace from "./components/BatchNestingWorkspace.vue";
import BrandWordmark from "./components/BrandWordmark.vue";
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
    <Transition name="splash-fade">
      <div v-if="!sessionReady" class="startup-splash" role="status" aria-live="polite">
        <div class="startup-splash__card">
          <BrandWordmark
            variant="light"
            size="lg"
            stacked
            :version="appInfo?.version ?? null"
            subtitle="尺寸单位统一 mm · 正在加载本地工作区…"
          />
          <div class="startup-splash__bar" aria-hidden="true">
            <span class="startup-splash__bar-fill"></span>
          </div>
        </div>
      </div>
    </Transition>

    <header class="topbar">
      <div class="brand">
        <BrandWordmark
          variant="dark"
          size="sm"
          heading-tag="h1"
          :version="appInfo?.version ?? null"
          subtitle="尺寸单位 mm"
        />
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
          正在连接计算服务…
        </span>
        <span
          v-else-if="sidecarInfo"
          class="badge badge-ok"
          :title="`${sidecarInfo.service} · Python ${sidecarInfo.python_version} (PID ${sidecarInfo.pid})`"
        >
          计算服务 v{{ sidecarInfo.version }}
        </span>
        <span
          v-else
          class="badge badge-err"
          :title="sidecarError ?? ''"
        >
          计算服务未连接
        </span>
        <ActionButton
          type="button"
          class="refresh-btn"
          :loading="sidecarLoading"
          loading-text="检测中…"
          @click="loadSidecarVersion"
        >
          检测服务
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
          @open-task-design="(task, viewTab) => handleOpenTaskDesign(task, viewTab)"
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
          @open-task-design="(task, viewTab) => handleOpenTaskDesign(task, viewTab)"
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
          @back-to-task="(id, subTab) => handleBackToTask(id, subTab)"
          @open-batch-nesting="handleOpenBatchNesting"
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
        <span class="status-label">计算服务：</span>
        <span
          v-if="sidecarInfo"
          :title="`${sidecarInfo.service} · 协议 v${sidecarInfo.protocol_version} · PID ${sidecarInfo.pid}`"
        >
          运行正常 v{{ sidecarInfo.version }} · 单位 {{ sidecarInfo.unit }}
        </span>
        <span v-else-if="sidecarLoading">检测中…</span>
        <span v-else class="status-err">{{ sidecarError ?? "不可用" }}</span>
      </div>

      <div class="status-item">
        <span class="status-label">本地数据：</span>
        <span v-if="dbStatus" :title="dbStatus.db_path">
          SQLite {{ dbStatus.sqlite_version }} · 数据版本 v{{ dbStatus.schema_version }}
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
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--bg-app);
}

/* Startup Splash Transition (Xuan Paper + Light Logo + Wordmark) */
.startup-splash {
  position: fixed;
  inset: 0;
  z-index: 9500;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--bg-app);
}

.startup-splash__card {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--space-5);
  padding: var(--space-8);
}

.startup-splash__bar {
  width: 168px;
  height: 3px;
  border-radius: var(--radius-pill);
  background: var(--border);
  overflow: hidden;
}

.startup-splash__bar-fill {
  display: block;
  width: 48%;
  height: 100%;
  border-radius: var(--radius-pill);
  background: var(--accent);
  animation: splash-slide 1.1s ease-in-out infinite;
}

@keyframes splash-slide {
  0% {
    transform: translateX(-100%);
  }
  100% {
    transform: translateX(310%);
  }
}

.splash-fade-leave-active {
  transition: opacity 0.24s ease;
}

.splash-fade-leave-to {
  opacity: 0;
}

/* Warm Charcoal Topbar */
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: 9px var(--space-3);
  background: var(--bg-topbar);
  border-bottom: 1px solid var(--border-topbar);
  color: var(--text-topbar);
  min-width: 0;
}

.brand {
  display: flex;
  align-items: center;
  min-width: 0;
  flex-shrink: 0;
}

.tabs {
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: var(--radius-md);
  background: var(--bg-topbar-elevated);
  border: 1px solid var(--border-topbar);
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
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  border: 0;
  background: transparent;
  color: var(--text-topbar-muted);
  padding: 0 9px;
  border-radius: var(--radius-sm);
  font-size: var(--text-sm);
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
}

.tab-btn:hover {
  color: var(--text-topbar);
  background: var(--bg-topbar-hover);
}

.tab-btn.active {
  background: var(--accent);
  color: var(--text-on-accent);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.sidecar-box {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  flex-shrink: 0;
  min-width: 0;
}

.badge {
  display: inline-flex;
  align-items: center;
  height: 26px;
  padding: 0 9px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.badge-neutral {
  background: var(--bg-topbar-elevated);
  color: var(--text-topbar-muted);
  border: 1px solid var(--border-topbar);
}

.badge-ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.badge-err {
  background: var(--err-soft);
  color: var(--err-strong);
  border: 1px solid var(--err-border);
}

.refresh-btn {
  appearance: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 30px;
  border: 1px solid var(--border-topbar);
  background: var(--bg-topbar-elevated);
  color: var(--text-topbar);
  border-radius: var(--radius-sm);
  padding: 0 12px;
  font-size: var(--text-sm);
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.refresh-btn:hover:not(:disabled) {
  background: var(--bg-topbar-hover);
  border-color: var(--accent-bright);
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
  padding: var(--space-8);
  overflow: auto;
  background: var(--bg-app);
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
  gap: var(--space-4);
  padding: 7px var(--space-5);
  background: var(--bg-surface);
  border-top: 1px solid var(--border);
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.status-item {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.status-label {
  font-weight: 600;
  color: var(--text-primary);
}

.status-err {
  color: var(--err);
}
</style>
