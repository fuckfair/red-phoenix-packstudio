<script setup lang="ts">
import { ref } from "vue";
import {
  acknowledgeRulesExport,
  checkDesignRationality,
  checkTasksRationality,
  type RationalityReport,
} from "../lib/tauri";

const open = ref(false);
const report = ref<RationalityReport | null>(null);
const reason = ref("");
const acknowledged = ref(false);
const errorMessage = ref<string | null>(null);
const busy = ref(false);
let pendingTaskIds: number[] = [];
let pendingActor = "";
let resolver: ((allowed: boolean) => void) | null = null;

function finish(allowed: boolean): void {
  open.value = false;
  const done = resolver;
  resolver = null;
  done?.(allowed);
}

async function confirm(input: {
  taskIds?: number[];
  payload?: unknown;
  actor?: string;
}): Promise<boolean> {
  pendingTaskIds = (input.taskIds ?? []).filter((id) => Number.isFinite(id));
  pendingActor = input.actor ?? "";
  reason.value = "";
  acknowledged.value = false;
  errorMessage.value = null;
  const loaded = input.payload
    ? await checkDesignRationality(input.payload)
    : await checkTasksRationality(pendingTaskIds);
  report.value = loaded;
  if (!loaded.blocks_finalize && loaded.yellow_count === 0) {
    return true;
  }
  open.value = true;
  return new Promise((resolve) => {
    resolver = resolve;
  });
}

async function confirmYellow(): Promise<void> {
  if (!report.value || report.value.blocks_finalize || busy.value) return;
  if (!acknowledged.value || reason.value.trim().length < 2) {
    errorMessage.value = "黄色项需要勾选确认，并填写至少 2 个字的理由。";
    return;
  }
  busy.value = true;
  errorMessage.value = null;
  try {
    if (pendingTaskIds.length > 0) {
      await acknowledgeRulesExport({
        taskIds: pendingTaskIds,
        actor: pendingActor,
        reason: reason.value.trim(),
      });
    }
    finish(true);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

defineExpose({ confirm });
</script>

<template>
  <div v-if="open && report" class="rules-backdrop" @click.self="finish(false)">
    <div class="rules-dialog">
      <h3>{{ report.blocks_finalize ? "合理性检查未通过" : "黄色项需要确认" }}</h3>
      <p class="rules-summary">{{ report.summary }} 规则引擎只做检查，不会改图纸。</p>
      <ul class="rules-items">
        <li
          v-for="(item, index) in report.items"
          :key="`${item.code}-${index}`"
          :class="item.severity === 'red' ? 'is-red' : 'is-yellow'"
        >
          <strong>{{ item.severity === "red" ? "红色" : "黄色" }} · {{ item.title }}</strong>
          <span>{{ item.message }}</span>
        </li>
      </ul>
      <label v-if="!report.blocks_finalize" class="rules-ack">
        <input v-model="acknowledged" type="checkbox" />
        <span>我已确认上述黄色项，同意放行并留痕</span>
      </label>
      <label v-if="!report.blocks_finalize && acknowledged" class="rules-reason">
        <span>放行理由</span>
        <textarea v-model="reason" rows="3" placeholder="至少 2 个字，写入任务留痕" />
      </label>
      <p v-if="!report.blocks_finalize && pendingTaskIds.length === 0" class="rules-note">
        当前没有绑定任务，确认只对本次导出生效，不会写入任务留痕。
      </p>
      <p v-if="errorMessage" class="rules-error">{{ errorMessage }}</p>
      <div class="rules-actions">
        <button type="button" class="btn-secondary" @click="finish(false)">取消</button>
        <button
          v-if="!report.blocks_finalize"
          type="button"
          class="btn-primary"
          :disabled="busy"
          @click="confirmYellow"
        >
          {{ busy ? "写入留痕…" : "确认后继续" }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.rules-backdrop {
  position: fixed;
  inset: 0;
  background: var(--overlay-backdrop);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 70;
  padding: var(--space-6);
}
.rules-dialog {
  width: min(560px, 100%);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-5) var(--space-5) var(--space-4);
  box-shadow: var(--shadow-lg);
}
.rules-summary,
.rules-note {
  color: var(--text-secondary);
  margin: 6px 0 10px;
}
.rules-items {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 280px;
  overflow: auto;
}
.rules-items li {
  border-radius: 8px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.is-red {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
}
.is-yellow {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
}
.rules-ack,
.rules-reason {
  display: flex;
  gap: 8px;
  margin-top: 12px;
}
.rules-reason {
  flex-direction: column;
}
.rules-reason textarea {
  width: 100%;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px;
  font: inherit;
}
.rules-error {
  color: var(--err);
  margin: 8px 0 0;
}
.rules-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 14px;
}
.btn-secondary,
.btn-primary {
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 14px;
  font: inherit;
  font-weight: 500;
  cursor: pointer;
}
.btn-secondary {
  background: var(--bg-subtle);
  color: var(--text-primary);
  border: 1px solid var(--border);
}
.btn-primary {
  background: var(--accent);
  color: var(--text-on-accent);
  border: none;
}
.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}
.btn-primary:disabled {
  opacity: 0.6;
  cursor: default;
}
</style>
