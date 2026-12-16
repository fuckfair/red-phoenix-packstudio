<script setup lang="ts">
import { onMounted, ref } from "vue";
import ActionButton from "./ActionButton.vue";
import {
  getScanWatchConfig,
  pickScanWatchDirectory,
  saveScanWatchConfig,
  type ScanWatchConfig,
} from "../lib/scanTauri";

const config = ref<ScanWatchConfig | null>(null);
const enabled = ref<boolean>(false);
const watchDir = ref<string>("");
const saving = ref<boolean>(false);
const notice = ref<string | null>(null);
const errorMessage = ref<string | null>(null);

async function loadConfig(): Promise<void> {
  errorMessage.value = null;
  try {
    const loaded = await getScanWatchConfig();
    if (!loaded) return;
    config.value = loaded;
    enabled.value = loaded.enabled;
    watchDir.value = loaded.watch_dir;
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function handleBrowseDir(): Promise<void> {
  errorMessage.value = null;
  try {
    const picked = await pickScanWatchDirectory();
    if (picked) {
      watchDir.value = picked;
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function handleSave(): Promise<void> {
  if (saving.value) return;
  saving.value = true;
  errorMessage.value = null;
  notice.value = null;
  try {
    const saved = await saveScanWatchConfig({
      enabled: enabled.value,
      watch_dir: watchDir.value.trim(),
    });
    config.value = saved;
    enabled.value = saved.enabled;
    watchDir.value = saved.watch_dir;
    notice.value = saved.enabled
      ? `三维扫描监听已开启，正在监听目录：${saved.watch_dir}`
      : "三维扫描文件夹监听已关闭（目录路径已持久化保存）。";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  void loadConfig();
});
</script>

<template>
  <section class="card" data-testid="scan-watch-settings-card">
    <div class="card-head">
      <div>
        <h3>POP 4 / Revo Scan 导出目录监听</h3>
        <p class="card-sub">
          指定 Revo Scan 导出目录后，新出现或更新的 STL / OBJ / PLY 模型文件将自动弹窗提示导入到当前任务或新建任务。
        </p>
      </div>
      <span
        :class="[
          'pill',
          config?.is_running ? 'pill-ok' : enabled ? 'pill-warn' : 'pill-neutral',
        ]"
        data-testid="scan-watch-status-pill"
      >
        {{
          config?.is_running
            ? "监听中 · STL/OBJ/PLY"
            : enabled
              ? "待生效 / 目录未就绪"
              : "监听已关闭"
        }}
      </span>
    </div>

    <div class="form-stack">
      <label class="checkbox-label">
        <input
          v-model="enabled"
          type="checkbox"
          data-testid="scan-watch-enabled-toggle"
        />
        <span>启用 Revo Scan 导出目录监听</span>
      </label>

      <div class="field">
        <label class="field-label" for="scan-watch-dir-input">
          监听目录路径（自动持久化，支持本地目录）
        </label>
        <div class="input-row">
          <input
            id="scan-watch-dir-input"
            v-model="watchDir"
            type="text"
            class="text-input"
            placeholder="例如：/Users/studio/RevoScan_Exports 或 D:\RevoScan\Exports"
          />
          <button type="button" class="btn btn-subtle" @click="handleBrowseDir">
            浏览目录…
          </button>
        </div>
      </div>

      <div class="action-bar">
        <ActionButton
          type="button"
          class="btn btn-primary"
          :loading="saving"
          loading-text="保存中…"
          @click="handleSave"
        >
          保存监听设置
        </ActionButton>
        <span v-if="config?.last_detected_filename" class="hint-text">
          最近检测到文件：<code>{{ config.last_detected_filename }}</code>
        </span>
      </div>
    </div>

    <p v-if="config?.last_error" class="banner banner-err">{{ config.last_error }}</p>
    <p v-if="notice" class="banner banner-ok">{{ notice }}</p>
    <p v-if="errorMessage" class="banner banner-err">{{ errorMessage }}</p>
  </section>
</template>

<style scoped>
.card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-card-pad);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--space-3);
}

.card-head h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
}

.card-sub {
  margin: 6px 0 0;
  font-size: var(--text-base);
  color: var(--text-secondary);
  line-height: 1.55;
}

.pill {
  flex-shrink: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 3px 10px;
  border-radius: var(--radius-pill);
}

.pill-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.pill-warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
}

.pill-neutral {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.form-stack {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  margin-top: var(--space-1);
}

.checkbox-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: var(--text-base);
  font-weight: 500;
  cursor: pointer;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.input-row {
  display: flex;
  gap: var(--space-btn-gap);
}

.text-input {
  flex: 1;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-base);
}

.action-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-btn-gap);
  margin-top: var(--space-text-to-actions);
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

.hint-text {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.banner {
  margin: 0;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
}

.banner-ok {
  background: var(--ok-soft);
  color: var(--ok);
  border: 1px solid var(--ok-border);
}

.banner-err {
  background: var(--err-soft);
  color: var(--err);
  border: 1px solid var(--err-border);
}
</style>
