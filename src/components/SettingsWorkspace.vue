<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import ActionButton from "./ActionButton.vue";
import BrandWordmark from "./BrandWordmark.vue";
import RulesThresholdCard from "./RulesThresholdCard.vue";
import ScanWatchSettingsCard from "./ScanWatchSettingsCard.vue";
import { isTaskRunning, runAsyncTask } from "../lib/asyncTask";
import {
  backupAndResetToStandard,
  backupCleanAndImportDemo,
  clearDemoDataset,
  createBackupNow,
  fetchAppInfo,
  importDemoDataset,
  fetchBackupConfig,
  inspectBackupDir,
  listBackups,
  pickBackupDirectory,
  previewCleanOldData,
  restoreFromBackup,
  saveBackupConfig,
  type AppRuntimeInfo,
  type BackupAndCleanReport,
  type BackupConfig,
  type BackupEntrySummary,
  type CleanupPreview,
  type DatabaseStatus,
  type RestorePreview,
  type RestoreResult,
  type SidecarVersionInfo,
} from "../lib/tauri";

const props = defineProps<{
  sidecarInfo: SidecarVersionInfo | null;
  dbStatus: DatabaseStatus | null;
}>();

const emit = defineEmits<{
  (e: "data-restored", result: RestoreResult): void;
  (e: "demo-data-changed"): void;
  (e: "db-updated"): void;
}>();

const appInfo = ref<AppRuntimeInfo | null>(null);
const config = ref<BackupConfig | null>(null);
const backups = ref<BackupEntrySummary[]>([]);

const formBackupDir = ref<string>("");
const formAutoEnabled = ref<boolean>(true);
const formRetainCount = ref<number>(7);

const loading = ref<boolean>(false);
const importingDemo = ref<boolean>(false);
const clearingDemo = ref<boolean>(false);
const confirmingClearDemo = ref<boolean>(false);
const previewingClean = ref<boolean>(false);
const runningCleanAction = ref<boolean>(false);
const pendingCleanMode = ref<"demo" | "factory" | null>(null);
const cleanPreview = ref<CleanupPreview | null>(null);
const lastCleanReport = ref<BackupAndCleanReport | null>(null);
const savingConfig = ref<boolean>(false);
const backingUp = ref<boolean>(false);
const inspectingRestore = ref<boolean>(false);
const restoring = ref<boolean>(false);

const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);
const lastRestoreResult = ref<RestoreResult | null>(null);

// Restore confirmation modal state
const restorePreview = ref<RestorePreview | null>(null);
const restoreConfirmedCheck = ref<boolean>(false);
const restoreModalError = ref<string | null>(null);

const KIND_LABELS: Record<string, string> = {
  manual: "手动备份",
  auto: "定时自动备份",
  pre_restore: "恢复前安全副本",
};

const regularBackups = computed<BackupEntrySummary[]>(() =>
  backups.value.filter((b) => !b.is_safety_copy)
);

const safetyBackups = computed<BackupEntrySummary[]>(() =>
  backups.value.filter((b) => b.is_safety_copy)
);

const platformDisplay = computed<string>(() => {
  if (!appInfo.value) return "—";
  const osMap: Record<string, string> = {
    macos: "macOS",
    windows: "Windows",
    linux: "Linux",
  };
  const osLabel = osMap[appInfo.value.target_os] ?? appInfo.value.target_os;
  return `${osLabel} (${appInfo.value.target_arch})`;
});

const sidecarModeDisplay = computed<string>(() => {
  if (!appInfo.value) return "—";
  return appInfo.value.sidecar_mode === "bundled_runtime"
    ? "随软件内置（免配置）"
    : "本地开发运行环境";
});

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

async function loadAll(): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  try {
    const [info, cfg, list] = await Promise.all([
      fetchAppInfo(),
      fetchBackupConfig(),
      listBackups(),
    ]);
    appInfo.value = info;
    config.value = cfg;
    backups.value = list;
    formBackupDir.value = cfg.backup_dir;
    formAutoEnabled.value = cfg.auto_backup_enabled;
    formRetainCount.value = cfg.retain_count;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

async function handleBrowseBackupDir(): Promise<void> {
  errorMessage.value = null;
  try {
    const selected = await pickBackupDirectory(
      "选择备份目录（支持本地磁盘或已挂载 NAS 共享目录）"
    );
    if (selected) {
      formBackupDir.value = selected;
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function handleSaveConfig(): Promise<void> {
  if (savingConfig.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  const retain = Math.max(1, Math.min(90, Math.round(Number(formRetainCount.value) || 7)));
  formRetainCount.value = retain;

  savingConfig.value = true;
  try {
    const updated = await saveBackupConfig({
      backup_dir: formBackupDir.value.trim(),
      auto_backup_enabled: formAutoEnabled.value,
      retain_count: retain,
    });
    config.value = updated;
    formBackupDir.value = updated.backup_dir;
    backups.value = await listBackups();
    noticeMessage.value = `备份设置已保存，生效备份目录：${updated.effective_backup_dir}`;
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    savingConfig.value = false;
  }
}

async function handleBackupNow(chooseCustomFolder: boolean): Promise<void> {
  if (backingUp.value || isTaskRunning("settings:backup-now")) return;
  errorMessage.value = null;
  noticeMessage.value = null;

  let targetDir: string | null = null;
  if (chooseCustomFolder) {
    try {
      const picked = await pickBackupDirectory("选择本次备份的目标文件夹（可指向 NAS 或移动盘）");
      if (!picked) return;
      targetDir = picked;
    } catch (err) {
      errorMessage.value = err instanceof Error ? err.message : String(err);
      return;
    }
  }

  backingUp.value = true;
  try {
    await runAsyncTask(
      {
        key: "settings:backup-now",
        label: "正在打包本地数据与照片目录…",
        errorTitle: "数据备份失败",
        successToast: (res) => `备份完成：${res.entry.folder_name}`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res = await createBackupNow({ targetDir, kind: "manual" });
        config.value = await fetchBackupConfig();
        backups.value = await listBackups();
        noticeMessage.value = `已完成完整备份：${res.entry.backup_path}（任务 ${res.entry.counts.tasks}、原图/校正图 ${res.entry.counts.capture_photos}、试装图 ${res.entry.counts.trial_photos}，共 ${formatBytes(res.entry.total_size_bytes)}）。`;
        emit("db-updated");
        return res;
      }
    );
  } finally {
    backingUp.value = false;
  }
}

async function openRestorePreviewForPath(backupPath: string): Promise<void> {
  if (inspectingRestore.value || isTaskRunning("settings:inspect-backup")) return;
  errorMessage.value = null;
  restoreModalError.value = null;
  restoreConfirmedCheck.value = false;
  inspectingRestore.value = true;
  try {
    await runAsyncTask(
      {
        key: "settings:inspect-backup",
        label: "正在核验备份文件完整性…",
        errorTitle: "备份校验失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const preview = await inspectBackupDir(backupPath);
        restorePreview.value = preview;
        return preview;
      }
    );
  } finally {
    inspectingRestore.value = false;
  }
}

async function handlePickFolderToRestore(): Promise<void> {
  errorMessage.value = null;
  try {
    const picked = await pickBackupDirectory(
      "选择要恢复的 PackStudio 备份文件夹（含 backup_manifest.json）"
    );
    if (!picked) return;
    await openRestorePreviewForPath(picked);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

function closeRestoreModal(): void {
  if (restoring.value) return;
  restorePreview.value = null;
  restoreConfirmedCheck.value = false;
  restoreModalError.value = null;
}

async function handleConfirmRestore(): Promise<void> {
  if (!restorePreview.value || !restorePreview.value.verified || !restoreConfirmedCheck.value) {
    return;
  }
  if (restoring.value || isTaskRunning("settings:restore-backup")) return;

  const targetPath = restorePreview.value.backup_path;
  restoreModalError.value = null;
  restoring.value = true;
  try {
    await runAsyncTask(
      {
        key: "settings:restore-backup",
        label: "正在自动留存当前数据安全副本并恢复备份…",
        errorTitle: "备份恢复失败",
        successToast: "数据与照片已完整恢复。",
        onError: (msg) => {
          restoreModalError.value = msg;
        },
      },
      async () => {
        const res = await restoreFromBackup(targetPath, true);
        lastRestoreResult.value = res;
        restorePreview.value = null;
        restoreConfirmedCheck.value = false;
        noticeMessage.value = `恢复成功！共恢复 ${res.restored_counts.tasks} 个任务、${res.restored_counts.capture_photos} 张取型照片、${res.restored_counts.trial_photos} 张试装照片。恢复前自动留存的安全副本位于：${res.safety_backup_path}`;
        await loadAll();
        emit("data-restored", res);
        return res;
      }
    );
  } finally {
    restoring.value = false;
  }
}

async function openCleanConfirm(mode: "demo" | "factory"): Promise<void> {
  if (previewingClean.value || runningCleanAction.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  confirmingClearDemo.value = false;
  previewingClean.value = true;
  try {
    cleanPreview.value = await previewCleanOldData();
    pendingCleanMode.value = mode;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    previewingClean.value = false;
  }
}

function cancelCleanConfirm(): void {
  pendingCleanMode.value = null;
  cleanPreview.value = null;
}

async function handleConfirmBackupAndClean(): Promise<void> {
  const mode = pendingCleanMode.value;
  if (!mode || runningCleanAction.value || isTaskRunning("settings:backup-clean")) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  runningCleanAction.value = true;
  try {
    await runAsyncTask(
      {
        key: "settings:backup-clean",
        label:
          mode === "demo"
            ? "正在先做完整备份、清理旧数据并导入完整演示链…"
            : "正在先做完整备份、清空旧数据并恢复出厂标准数据…",
        errorTitle: mode === "demo" ? "备份清旧并导入演示失败" : "恢复出厂标准数据失败",
        successToast: (res) =>
          mode === "demo"
            ? `已完成备份并导入 ${res.demo_import?.demo_task_count ?? 5} 项完整演示任务。`
            : "已完成备份并恢复出厂标准数据。",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res =
          mode === "demo"
            ? await backupCleanAndImportDemo()
            : await backupAndResetToStandard();
        lastCleanReport.value = res;
        noticeMessage.value = res.message;
        pendingCleanMode.value = null;
        cleanPreview.value = null;
        await loadAll();
        emit("demo-data-changed");
        emit("db-updated");
        return res;
      }
    );
  } finally {
    runningCleanAction.value = false;
  }
}

async function handleImportDemo(): Promise<void> {
  if (importingDemo.value || clearingDemo.value || runningCleanAction.value || isTaskRunning("settings:import-demo")) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  importingDemo.value = true;
  try {
    await runAsyncTask(
      {
        key: "settings:import-demo",
        label: "正在导入完整流程演示数据…",
        errorTitle: "导入演示数据失败",
        successToast: (res) => res.message,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res = await importDemoDataset();
        noticeMessage.value = res.message;
        emit("demo-data-changed");
        emit("db-updated");
        return res;
      }
    );
  } finally {
    importingDemo.value = false;
  }
}

async function handleClearDemo(): Promise<void> {
  if (clearingDemo.value || importingDemo.value || runningCleanAction.value || isTaskRunning("settings:clear-demo")) return;
  errorMessage.value = null;
  noticeMessage.value = null;
  clearingDemo.value = true;
  try {
    await runAsyncTask(
      {
        key: "settings:clear-demo",
        label: "正在清除带「演示」标记的数据…",
        errorTitle: "清除演示数据失败",
        successToast: (res) => res.message,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const res = await clearDemoDataset();
        noticeMessage.value = res.message;
        confirmingClearDemo.value = false;
        emit("demo-data-changed");
        emit("db-updated");
        return res;
      }
    );
  } finally {
    clearingDemo.value = false;
  }
}

onMounted(() => {
  void loadAll();
});
</script>

<template>
  <div class="settings-page">
    <div class="settings-container">
      <!-- Page header -->
      <header class="page-head">
        <div>
          <h2 class="page-title">系统设置、数据备份与关于</h2>
          <p class="page-sub">
            管理本地数据与照片目录的一键备份和恢复、每日自动备份（保留 7 份，可指向 NAS 共享目录）、验收演示数据以及版本与运行环境信息。
          </p>
        </div>
        <button type="button" class="btn btn-subtle" :disabled="loading" @click="loadAll">
          {{ loading ? "刷新中…" : "刷新状态" }}
        </button>
      </header>

      <div v-if="errorMessage" class="banner banner-err">
        {{ errorMessage }}
      </div>
      <div v-if="noticeMessage" class="banner banner-ok">
        {{ noticeMessage }}
      </div>

      <section class="card">
        <div class="card-head">
          <div>
            <h3>标准内置数据与完整流程演示数据</h3>
            <p class="card-sub">
              标准内置档案（无酸 EPE 在用、EPE 未定版占位、EVA、酸性纸板禁用示例、振动刀/数控铣/激光/外协 4 类设备、木箱小/中/大与航空箱、4 档背景垫预设及默认规则阈值）长期保留、可编辑且不随演示清除。
            </p>
          </div>
        </div>
        <p class="field-hint">
          完整流程演示链覆盖 5 种状态（草稿/设计中/待试装/已定稿/已装箱）：平面书画、三视图瓶体（俯视+正面+侧面合成图、上小下大缩放）、低矮瓷器（含试装）、异形摆件、大件青铜鼎（超台面分板），以及当月/上月拼板批次 2 个、余料 2 块、多件多层装载单 2 个。名称带「演示」，重复导入幂等。
        </p>

        <div class="action-bar">
          <ActionButton
            type="button"
            class="btn btn-primary"
            :loading="previewingClean || (runningCleanAction && pendingCleanMode === 'demo')"
            loading-text="准备中…"
            :disabled="importingDemo || clearingDemo || runningCleanAction"
            @click="openCleanConfirm('demo')"
          >
            先备份清旧并导入演示数据
          </ActionButton>
          <ActionButton
            type="button"
            class="btn btn-subtle"
            :loading="importingDemo"
            loading-text="导入中…"
            :disabled="clearingDemo || runningCleanAction"
            @click="handleImportDemo"
          >
            导入演示数据（保留现有任务）
          </ActionButton>
          <button
            v-if="!confirmingClearDemo"
            type="button"
            class="btn btn-subtle"
            :disabled="importingDemo || clearingDemo || runningCleanAction"
            @click="confirmingClearDemo = true"
          >
            清除演示数据
          </button>
          <template v-else>
            <span class="field-hint">只删除「演示」标记数据，标准内置档案与真实任务不受影响。</span>
            <ActionButton
              type="button"
              class="btn btn-accent-outline"
              :loading="clearingDemo"
              loading-text="清除中…"
              @click="handleClearDemo"
            >
              确认清除演示
            </ActionButton>
            <button
              type="button"
              class="btn btn-subtle"
              :disabled="clearingDemo"
              @click="confirmingClearDemo = false"
            >
              取消
            </button>
          </template>
          <button
            type="button"
            class="btn btn-subtle"
            :disabled="importingDemo || clearingDemo || runningCleanAction || previewingClean"
            @click="openCleanConfirm('factory')"
          >
            恢复出厂标准数据（先备份清旧）
          </button>
        </div>

        <!-- Secondary confirmation panel showing exact counts before backup + clean -->
        <div v-if="pendingCleanMode && cleanPreview" class="clean-confirm-box">
          <div class="clean-confirm-title">
            {{
              pendingCleanMode === "demo"
                ? "二次确认：先完整备份，再清空以下旧数据并导入完整流程演示链"
                : "二次确认：先完整备份，再清空以下旧数据并恢复出厂标准数据"
            }}
          </div>
          <p class="field-hint" style="margin: 6px 0 12px;">
            执行前将自动完成一次完整备份（本地数据 + 照片目录 + 完整性校验）并报告备份路径，后续随时可在下方「可用备份记录」一键恢复。系统标准内置档案（不带「演示」）将保留/恢复至出厂规格。
          </p>
          <div class="clean-counts-grid">
            <div class="clean-count-item">
              <span>旧任务（含演示）</span>
              <strong>{{ cleanPreview.total_tasks }} 条（非演示 {{ cleanPreview.non_demo_tasks }} / 演示 {{ cleanPreview.demo_tasks }}）</strong>
            </div>
            <div class="clean-count-item">
              <span>独立取型项目</span>
              <strong>{{ cleanPreview.orphan_capture_projects }} 条</strong>
            </div>
            <div class="clean-count-item">
              <span>拼板批次</span>
              <strong>{{ cleanPreview.nesting_batches }} 条</strong>
            </div>
            <div class="clean-count-item">
              <span>外箱装载单</span>
              <strong>{{ cleanPreview.loading_plans }} 条</strong>
            </div>
            <div class="clean-count-item">
              <span>余料库存</span>
              <strong>{{ cleanPreview.remnant_stock }} 条</strong>
            </div>
            <div class="clean-count-item">
              <span>自定义材料/设备/外箱/标定预设</span>
              <strong>
                {{ cleanPreview.custom_materials }} / {{ cleanPreview.custom_equipment }} /
                {{ cleanPreview.custom_crates }} / {{ cleanPreview.custom_calibration_presets }} 条
              </strong>
            </div>
            <div class="clean-count-item">
              <span>本地照片文件（已先备份）</span>
              <strong>{{ cleanPreview.photo_files }} 个</strong>
            </div>
          </div>
          <div class="action-bar" style="margin-top: 10px;">
            <ActionButton
              type="button"
              class="btn btn-primary"
              :loading="runningCleanAction"
              :loading-text="pendingCleanMode === 'demo' ? '正在备份、清旧并导入…' : '正在备份并恢复出厂…'"
              @click="handleConfirmBackupAndClean"
            >
              {{
                pendingCleanMode === "demo"
                  ? "确认：先备份再清旧并导入演示"
                  : "确认：先备份再清旧恢复出厂"
              }}
            </ActionButton>
            <button
              type="button"
              class="btn btn-subtle"
              :disabled="runningCleanAction"
              @click="cancelCleanConfirm"
            >
              取消
            </button>
          </div>
        </div>

        <div v-if="lastCleanReport" class="clean-receipt-box">
          <div class="clean-receipt-head">最近一次先备份后清旧回执（备份可随时在下方恢复）</div>
          <div class="clean-receipt-path">
            备份路径：<code>{{ lastCleanReport.backup_path }}</code>
          </div>
          <div class="field-hint" style="margin: 4px 0 0;">
            已清理：任务 {{ lastCleanReport.deleted_tasks }} · 批次 {{ lastCleanReport.deleted_batches }} ·
            装载单 {{ lastCleanReport.deleted_loading_plans }} · 余料 {{ lastCleanReport.deleted_remnants }} ·
            照片 {{ lastCleanReport.deleted_photos }}；已保障标准档案：材料 {{ lastCleanReport.restored_standard_materials }} ·
            设备 {{ lastCleanReport.restored_standard_equipment }} · 外箱 {{ lastCleanReport.restored_standard_crates }} ·
            标定预设 {{ lastCleanReport.restored_standard_presets }}。
          </div>
        </div>
      </section>

      <RulesThresholdCard />

      <ScanWatchSettingsCard />

      <div class="settings-grid">
        <!-- Left column: Backup & Restore -->
        <section class="card">
          <div class="card-head">
            <div>
              <h3>数据备份与定时自动备份</h3>
              <p class="card-sub">
                完整打包本地数据（SQLite）与全部照片并自动做完整性校验，确保备份随时可无损恢复。
              </p>
            </div>
            <span :class="['pill', formAutoEnabled ? 'pill-ok' : 'pill-neutral']">
              {{ formAutoEnabled ? `自动备份已开启 · 保留 ${formRetainCount} 份` : "自动备份已关闭" }}
            </span>
          </div>

          <div class="form-stack">
            <div class="field">
              <label class="field-label" for="backup-dir-input">
                备份目标目录（支持本地路径或 NAS 共享目录，如 <code>\\NAS\packstudio</code> 或 <code>/Volumes/NAS/packstudio</code>）
              </label>
              <div class="input-row">
                <input
                  id="backup-dir-input"
                  v-model="formBackupDir"
                  type="text"
                  class="text-input"
                  :placeholder="`留空则使用默认目录：${config?.default_backup_dir ?? ''}`"
                />
                <button
                  type="button"
                  class="btn btn-subtle"
                  @click="handleBrowseBackupDir"
                >
                  浏览目录…
                </button>
              </div>
              <p class="field-hint">
                当前生效目录：<code>{{ config?.effective_backup_dir ?? "加载中…" }}</code>
              </p>
            </div>

            <div class="inline-settings">
              <label class="checkbox-label">
                <input v-model="formAutoEnabled" type="checkbox" />
                <span>启用定时自动备份（每天自动备份一次）</span>
              </label>

              <label class="retain-field">
                <span>保留最近自动备份份数：</span>
                <input
                  v-model.number="formRetainCount"
                  type="number"
                  min="1"
                  max="90"
                  step="1"
                  class="num-input"
                />
                <span>份（仅清理过期自动备份，绝不删除手动备份）</span>
              </label>
            </div>

            <div class="action-bar">
              <ActionButton
                type="button"
                class="btn btn-primary"
                :loading="savingConfig"
                loading-text="保存中…"
                @click="handleSaveConfig"
              >
                保存备份设置
              </ActionButton>
              <ActionButton
                type="button"
                class="btn btn-accent-outline"
                :loading="backingUp"
                loading-text="备份中…"
                @click="handleBackupNow(false)"
              >
                一键立即备份
              </ActionButton>
              <button
                type="button"
                class="btn btn-subtle"
                :disabled="backingUp"
                @click="handleBackupNow(true)"
              >
                备份到指定文件夹…
              </button>
              <button
                type="button"
                class="btn btn-subtle"
                :disabled="inspectingRestore || restoring"
                @click="handlePickFolderToRestore"
              >
                从指定文件夹恢复…
              </button>
            </div>

            <div v-if="config" class="status-kv">
              <div class="kv-item">
                <span class="kv-k">最近备份时间</span>
                <span class="kv-v">{{ config.last_backup_at ?? "尚未执行备份" }}</span>
              </div>
              <div class="kv-item">
                <span class="kv-k">最近自动备份</span>
                <span class="kv-v">{{ config.last_auto_backup_at ?? "尚未执行（应用运行时每日自动触发）" }}</span>
              </div>
              <div class="kv-item kv-wide">
                <span class="kv-k">恢复前安全副本目录（自动留底）</span>
                <span class="kv-v mono">{{ config.pre_restore_dir }}</span>
              </div>
              <div v-if="config.last_backup_error" class="kv-item kv-wide">
                <span class="kv-k text-err">上次备份错误</span>
                <span class="kv-v text-err">{{ config.last_backup_error }}</span>
              </div>
            </div>
          </div>

          <div class="divider"></div>

          <!-- Backup list -->
          <div class="list-header">
            <h4>可用备份记录（{{ regularBackups.length }} 份）</h4>
            <span class="list-hint">按时间倒序排列 · 恢复前自动核验文件完整性并为现有数据留底</span>
          </div>

          <div v-if="regularBackups.length === 0" class="empty-box">
            当前备份目录暂无备份记录。点击上方「一键立即备份」可立即创建带时间戳的完整备份。
          </div>

          <div v-else class="backup-list">
            <div
              v-for="item in regularBackups"
              :key="item.backup_path"
              class="backup-row"
            >
              <div class="backup-main">
                <div class="backup-title-row">
                  <span :class="['kind-tag', `kind-${item.kind}`]">
                    {{ KIND_LABELS[item.kind] ?? item.kind }}
                  </span>
                  <strong class="backup-name">{{ item.folder_name }}</strong>
                  <span class="backup-size">{{ formatBytes(item.total_size_bytes) }}</span>
                </div>
                <div class="backup-meta">
                  <span>时间：{{ item.created_at }}</span>
                  <span>版本：v{{ item.app_version }}</span>
                  <span>
                    数据：{{ item.counts.tasks }} 任务 · {{ item.counts.projects }} 取型 ·
                    {{ item.counts.capture_photos }} 原图/校正图 · {{ item.counts.trial_photos }} 试装图
                  </span>
                </div>
                <div class="backup-path mono" :title="item.backup_path">
                  {{ item.backup_path }}
                </div>
              </div>
              <div class="backup-actions">
                <button
                  type="button"
                  class="btn btn-subtle btn-sm"
                  :disabled="inspectingRestore || restoring"
                  @click="openRestorePreviewForPath(item.backup_path)"
                >
                  校验并恢复
                </button>
              </div>
            </div>
          </div>

          <!-- Safety pre-restore copies -->
          <template v-if="safetyBackups.length > 0">
            <div class="divider"></div>
            <div class="list-header">
              <h4>恢复前自动留底副本（{{ safetyBackups.length }} 份）</h4>
              <span class="list-hint">每次执行恢复前系统自动保存的当前数据副本，可随时回滚</span>
            </div>
            <div class="backup-list">
              <div
                v-for="item in safetyBackups"
                :key="item.backup_path"
                class="backup-row backup-row-safety"
              >
                <div class="backup-main">
                  <div class="backup-title-row">
                    <span class="kind-tag kind-pre_restore">恢复前安全副本</span>
                    <strong class="backup-name">{{ item.folder_name }}</strong>
                    <span class="backup-size">{{ formatBytes(item.total_size_bytes) }}</span>
                  </div>
                  <div class="backup-meta">
                    <span>时间：{{ item.created_at }}</span>
                    <span>
                      数据：{{ item.counts.tasks }} 任务 · {{ item.counts.capture_photos }} 原图 ·
                      {{ item.counts.trial_photos }} 试装图
                    </span>
                  </div>
                </div>
                <div class="backup-actions">
                  <button
                    type="button"
                    class="btn btn-subtle btn-sm"
                    :disabled="inspectingRestore || restoring"
                    @click="openRestorePreviewForPath(item.backup_path)"
                  >
                    回滚到此副本
                  </button>
                </div>
              </div>
            </div>
          </template>
        </section>

        <!-- Right column: About & Runtime Info -->
        <aside class="about-col">
          <section class="card about-card">
            <div class="about-brand">
              <BrandWordmark
                variant="light"
                size="md"
                heading-tag="h3"
                :version="appInfo?.version ?? '1.0.0'"
                :subtitle="`统一单位：${appInfo?.unit ?? 'mm'}`"
              />
            </div>

            <p class="about-desc">
              Red Phoenix 文物随型包装设计工具：正射照片自动标定与轮廓提取、EPE 随型内衬分层、整板排版、作业单 PDF、外协包 ZIP 与本地项目文件 <code>.rppack</code>。
            </p>

            <dl class="about-dl">
              <div class="dl-row">
                <dt>发行方</dt>
                <dd>{{ appInfo?.publisher ?? "Red Phoenix" }}</dd>
              </div>
              <div class="dl-row">
                <dt>应用标识</dt>
                <dd class="mono">{{ appInfo?.identifier ?? "com.redphoenix.packstudio" }}</dd>
              </div>
              <div class="dl-row">
                <dt>语义化版本</dt>
                <dd class="mono">{{ appInfo?.version ?? "1.0.0" }}</dd>
              </div>
              <div class="dl-row">
                <dt>运行平台</dt>
                <dd>{{ platformDisplay }}</dd>
              </div>
              <div class="dl-row">
                <dt>计算服务模式</dt>
                <dd>{{ sidecarModeDisplay }}</dd>
              </div>
              <div class="dl-row">
                <dt>计算服务版本</dt>
                <dd>
                  <template v-if="props.sidecarInfo">
                    v{{ props.sidecarInfo.version }}（运行正常 · Python {{ props.sidecarInfo.python_version }}）
                  </template>
                  <template v-else>未连接</template>
                </dd>
              </div>
              <div class="dl-row">
                <dt>本地 SQLite</dt>
                <dd>
                  <template v-if="props.dbStatus">
                    SQLite {{ props.dbStatus.sqlite_version }} · 数据版本 v{{ props.dbStatus.schema_version }}
                  </template>
                  <template v-else>—</template>
                </dd>
              </div>
              <div class="dl-row">
                <dt>软件升级方式</dt>
                <dd>
                  手动下载新版本安装包覆盖升级（离线单机运行，不连接外部更新服务器）
                </dd>
              </div>
            </dl>

            <div class="divider"></div>

            <div class="paths-box">
              <div class="path-label">本地数据库文件</div>
              <div class="path-val mono">{{ appInfo?.db_path ?? "—" }}</div>
              <div class="path-label">取型照片目录</div>
              <div class="path-val mono">{{ appInfo?.photos_dir ?? "—" }}</div>
              <div class="path-label">试装照片目录</div>
              <div class="path-val mono">{{ appInfo?.trial_photos_dir ?? "—" }}</div>
              <div class="path-label">计算服务路径</div>
              <div class="path-val mono">{{ appInfo?.sidecar_path ?? "—" }}</div>
            </div>
          </section>

          <section v-if="lastRestoreResult" class="card safety-summary-card">
            <h4>最近一次恢复留底路径</h4>
            <p class="card-sub">
              恢复操作前系统已自动将当时的本地数据保存至以下安全副本目录：
            </p>
            <div class="path-val mono">{{ lastRestoreResult.safety_backup_path }}</div>
          </section>
        </aside>
      </div>
    </div>

    <!-- Restore Confirmation Modal -->
    <div v-if="restorePreview" class="modal-backdrop" @click.self="closeRestoreModal">
      <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="restore-modal-title">
        <div class="modal-head">
          <h3 id="restore-modal-title">确认从备份恢复数据</h3>
          <button
            type="button"
            class="icon-close"
            :disabled="restoring"
            @click="closeRestoreModal"
          >
            ✕
          </button>
        </div>

        <div
          :class="[
            'verify-box',
            restorePreview.verified ? 'verify-ok' : 'verify-err',
          ]"
        >
          <strong>{{ restorePreview.verified ? "✓ 备份完整性校验通过" : "✕ 备份校验未通过（已禁止恢复）" }}</strong>
          <div>{{ restorePreview.verification_message }}</div>
        </div>

        <div class="modal-meta">
          <div><strong>备份目录：</strong><span class="mono">{{ restorePreview.backup_path }}</span></div>
          <div>
            <strong>备份时间：</strong>{{ restorePreview.created_at }} ·
            <strong>类型：</strong>{{ KIND_LABELS[restorePreview.kind] ?? restorePreview.kind }} ·
            <strong>应用版本：</strong>v{{ restorePreview.app_version }} ·
            <strong>大小：</strong>{{ formatBytes(restorePreview.total_size_bytes) }}
          </div>
        </div>

        <table class="compare-table">
          <thead>
            <tr>
              <th>数据项</th>
              <th>当前本地数据（将被替换）</th>
              <th>待恢复备份数据</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>包装任务</td>
              <td>{{ restorePreview.current_counts.tasks }}</td>
              <td><strong>{{ restorePreview.backup_counts.tasks }}</strong></td>
            </tr>
            <tr>
              <td>取型设计项目</td>
              <td>{{ restorePreview.current_counts.projects }}</td>
              <td><strong>{{ restorePreview.backup_counts.projects }}</strong></td>
            </tr>
            <tr>
              <td>材料档案 / 设备档案</td>
              <td>{{ restorePreview.current_counts.materials }} / {{ restorePreview.current_counts.equipment }}</td>
              <td><strong>{{ restorePreview.backup_counts.materials }} / {{ restorePreview.backup_counts.equipment }}</strong></td>
            </tr>
            <tr>
              <td>试装记录</td>
              <td>{{ restorePreview.current_counts.trial_fittings }}</td>
              <td><strong>{{ restorePreview.backup_counts.trial_fittings }}</strong></td>
            </tr>
            <tr>
              <td>取型原图 / 校正图</td>
              <td>{{ restorePreview.current_counts.capture_photos }} 张</td>
              <td><strong>{{ restorePreview.backup_counts.capture_photos }} 张</strong></td>
            </tr>
            <tr>
              <td>试装照片</td>
              <td>{{ restorePreview.current_counts.trial_photos }} 张</td>
              <td><strong>{{ restorePreview.backup_counts.trial_photos }} 张</strong></td>
            </tr>
          </tbody>
        </table>

        <div class="safety-callout">
          <strong>安全保护说明：</strong>
          确认恢复后，系统会先自动将当前本地 SQLite 与所有照片完整备份到
          <code>pre_restore_backups/</code> 目录，再写入备份内容，并自动将照片路径重定位到本机数据目录。
        </div>

        <label v-if="restorePreview.verified" class="confirm-check">
          <input v-model="restoreConfirmedCheck" type="checkbox" :disabled="restoring" />
          <span>我已核对上方数据对比，确认使用该备份替换当前本地数据（恢复前将自动保留当前数据副本）。</span>
        </label>

        <div v-if="restoreModalError" class="banner banner-err">
          {{ restoreModalError }}
        </div>

        <div class="modal-actions">
          <button
            type="button"
            class="btn btn-subtle"
            :disabled="restoring"
            @click="closeRestoreModal"
          >
            取消
          </button>
          <ActionButton
            type="button"
            class="btn btn-danger"
            :loading="restoring"
            :disabled="!restorePreview.verified || !restoreConfirmedCheck"
            loading-text="正在留底并恢复…"
            @click="handleConfirmRestore"
          >
            确认恢复数据
          </ActionButton>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.settings-page {
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  margin: 0 auto;
  overflow: auto;
  padding: 20px 24px 32px;
  background: var(--bg-app);
}

.settings-container {
  max-width: 1320px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.page-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 700;
  line-height: var(--leading-tight);
}

.page-sub {
  margin: var(--space-2) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: var(--leading-normal);
}

.banner {
  padding: 10px 14px;
  border-radius: 8px;
  font-size: 13px;
  word-break: break-word;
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

.settings-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.45fr) minmax(320px, 1fr);
  gap: var(--space-4);
  align-items: start;
}

@media (max-width: 980px) {
  .settings-grid {
    grid-template-columns: 1fr;
  }
}

.card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-card-pad);
  box-shadow: var(--shadow-xs);
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
  margin-bottom: var(--space-3);
}

.card-head h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
}

.card-sub {
  margin: var(--space-1) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: var(--leading-normal);
}

.pill {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}

.pill-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.pill-neutral {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.form-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-primary);
}

.input-row {
  display: flex;
  gap: 8px;
}

.text-input {
  flex: 1;
  min-width: 0;
  padding: 7px 10px;
  border: 1px solid var(--border);
  border-radius: 7px;
  font-size: 13px;
  color: var(--text-primary);
  background: var(--bg-surface);
}

.text-input:focus {
  outline: 2px solid var(--accent-soft);
  border-color: var(--accent);
}

.field-hint {
  margin: 0;
  font-size: var(--text-base);
  color: var(--text-secondary);
  line-height: var(--leading-relaxed);
  word-break: break-word;
}

.inline-settings {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: var(--space-4);
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
}

.checkbox-label {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-base);
  font-weight: 500;
  cursor: pointer;
}

.retain-field {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.num-input {
  width: 72px;
  padding: 5px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: var(--text-base);
  text-align: center;
  background: var(--bg-input);
}

.action-bar {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-btn-gap);
  margin-top: var(--space-text-to-actions);
}

.btn {
  appearance: none;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 16px;
  font-size: var(--text-base);
  font-weight: 500;
  cursor: pointer;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-sm {
  min-height: 30px;
  padding: 5px 11px;
  font-size: var(--text-xs);
}

.btn-primary {
  background: var(--accent);
  color: var(--text-on-accent);
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}

.btn-accent-outline {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: var(--accent-border);
}

.btn-accent-outline:hover:not(:disabled) {
  background: var(--accent-soft-hover);
}

.btn-subtle {
  background: var(--bg-surface);
  color: var(--text-primary);
  border-color: var(--border);
}

.btn-subtle:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.btn-danger {
  background: var(--err);
  color: var(--text-on-accent);
}

.btn-danger:hover:not(:disabled) {
  background: var(--err-strong);
}

.status-kv {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-2) var(--space-3);
  padding: 10px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg-app);
}

.kv-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.kv-wide {
  grid-column: 1 / -1;
}

.kv-k {
  font-size: 11px;
  color: var(--text-secondary);
}

.kv-v {
  font-size: 12px;
  color: var(--text-primary);
  word-break: break-all;
}

.text-err {
  color: var(--err);
}

.divider {
  height: 1px;
  background: var(--border);
  margin: 16px 0;
}

.list-header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.list-header h4 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.list-hint {
  font-size: 11px;
  color: var(--text-secondary);
}

.empty-box {
  padding: 18px;
  border-radius: 8px;
  border: 1px dashed var(--border);
  text-align: center;
  font-size: 12px;
  color: var(--text-secondary);
}

.backup-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.backup-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-surface);
}

.backup-row-safety {
  background: var(--bg-app);
  border-style: dashed;
}

.backup-main {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.backup-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.backup-name {
  font-size: 13px;
  font-weight: 600;
}

.backup-size {
  font-size: 11px;
  color: var(--text-secondary);
}

.kind-tag {
  display: inline-block;
  padding: 2px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
}

.kind-manual {
  background: var(--accent-soft);
  color: var(--accent);
}

.kind-auto {
  background: var(--ok-soft);
  color: var(--ok);
}

.kind-pre_restore {
  background: var(--warn-soft);
  color: var(--warn);
}

.backup-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 12px;
  color: var(--text-secondary);
}

.backup-path {
  font-size: 11px;
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.backup-actions {
  flex-shrink: 0;
}

.about-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.about-brand {
  display: flex;
  align-items: center;
  gap: var(--space-3);
  margin-bottom: var(--space-4);
  padding-bottom: var(--space-3);
  border-bottom: 1px solid var(--border-subtle);
}

.about-desc {
  margin: 0 0 var(--space-4);
  font-size: var(--text-base);
  color: var(--text-secondary);
  line-height: var(--leading-relaxed);
}

.about-dl {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.dl-row {
  display: grid;
  grid-template-columns: 112px minmax(0, 1fr);
  gap: var(--space-2);
  font-size: var(--text-sm);
}

.dl-row dt {
  color: var(--text-secondary);
}

.dl-row dd {
  margin: 0;
  color: var(--text-primary);
  word-break: break-word;
}

.paths-box {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.path-label {
  font-size: 11px;
  color: var(--text-secondary);
  margin-top: 6px;
}

.path-label:first-child {
  margin-top: 0;
}

.path-val {
  font-size: 11px;
  padding: 5px 8px;
  border-radius: 6px;
  background: var(--bg-subtle);
  color: var(--text-primary);
  word-break: break-all;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.safety-summary-card h4 {
  margin: 0 0 4px;
  font-size: 13px;
}

/* Modal */
.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 900;
  background: var(--overlay-backdrop);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--space-5);
}

.modal-card {
  width: 100%;
  max-width: 640px;
  max-height: 90vh;
  overflow: auto;
  background: var(--bg-surface);
  border-radius: var(--radius-lg);
  border: 1px solid var(--border);
  padding: var(--space-5) var(--space-6);
  box-shadow: var(--shadow-lg);
  display: flex;
  flex-direction: column;
  gap: var(--space-4);
}

.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.modal-head h3 {
  margin: 0;
  font-size: 16px;
}

.icon-close {
  appearance: none;
  border: 0;
  background: transparent;
  font-size: 16px;
  cursor: pointer;
  color: var(--text-secondary);
}

.verify-box {
  padding: 10px 12px;
  border-radius: 8px;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.verify-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.verify-err {
  background: var(--err-soft);
  color: var(--err);
}

.modal-meta {
  font-size: 12px;
  color: var(--text-secondary);
  display: flex;
  flex-direction: column;
  gap: 4px;
  word-break: break-all;
}

.compare-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.compare-table th,
.compare-table td {
  padding: 7px 10px;
  border: 1px solid var(--border);
  text-align: left;
}

.compare-table th {
  background: var(--bg-subtle);
  font-weight: 600;
}

.safety-callout {
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.confirm-check {
  display: flex;
  align-items: flex-start;
  gap: var(--space-2);
  font-size: var(--text-sm);
  cursor: pointer;
}

.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--space-3);
}

.clean-confirm-box {
  margin-top: var(--space-3);
  padding: var(--space-3) var(--space-4);
  border-radius: var(--radius-lg);
  border: 1px solid var(--warn-border);
  background: var(--warn-soft);
}

.clean-confirm-title {
  font-size: var(--text-base);
  font-weight: 700;
  color: var(--warn-strong);
}

.clean-counts-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: var(--space-2);
  margin-top: var(--space-2);
}

.clean-count-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: var(--space-2) 10px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1px solid var(--warn-border);
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.clean-count-item strong {
  color: var(--text-primary);
  font-size: var(--text-sm);
}

.clean-receipt-box {
  margin-top: var(--space-3);
  padding: 10px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--ok-border);
  background: var(--ok-soft);
  font-size: var(--text-sm);
}

.clean-receipt-head {
  font-weight: 700;
  color: var(--ok-strong);
  margin-bottom: var(--space-1);
}

.clean-receipt-path {
  word-break: break-all;
  color: var(--text-primary);
}
</style>
