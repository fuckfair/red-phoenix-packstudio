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
  border-radius: 12px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.card-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.card-head h3 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
}

.card-sub {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--text-secondary);
  line-height: 1.5;
}

.pill {
  flex-shrink: 0;
  font-size: 11.5px;
  font-weight: 600;
  padding: 3px 10px;
  border-radius: 999px;
}

.pill-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.pill-warn {
  background: #fef3c7;
  color: #92400e;
}

.pill-neutral {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.form-stack {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.checkbox-label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: 12px;
  color: var(--text-secondary);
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
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 13px;
}

.action-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.btn {
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 6px 12px;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}

.btn-primary {
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
}

.btn-subtle {
  background: var(--bg-subtle);
  color: var(--text-primary);
}

.hint-text {
  font-size: 12px;
  color: var(--text-secondary);
}

.banner {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 12.5px;
}

.banner-ok {
  background: var(--ok-soft);
  color: var(--ok);
}

.banner-err {
  background: var(--err-soft);
  color: var(--err);
}
</style>
