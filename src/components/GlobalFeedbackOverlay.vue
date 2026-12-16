<script setup lang="ts">
import { dismissToast, feedbackToasts, visibleProgressTasks } from "../lib/asyncTask";

function formatElapsed(ms: number): string {
  return `${(ms / 1000).toFixed(1)}s`;
}
</script>

<template>
  <!-- Non-blocking floating progress indicator (shown automatically after ~1s) -->
  <div
    v-if="visibleProgressTasks.length > 0"
    class="ps-progress-dock"
    role="status"
    aria-live="polite"
  >
    <div
      v-for="task in visibleProgressTasks"
      :key="task.id"
      class="ps-progress-card"
    >
      <div class="ps-progress-head">
        <span class="ps-progress-spinner" aria-hidden="true" />
        <div class="ps-progress-text">
          <div class="ps-progress-label">{{ task.label }}</div>
          <div v-if="task.subLabel" class="ps-progress-sub">{{ task.subLabel }}</div>
        </div>
        <div class="ps-progress-meta">
          <span v-if="task.progress !== null" class="ps-progress-pct">{{ task.progress }}%</span>
          <span class="ps-progress-time">{{ formatElapsed(task.elapsedMs) }}</span>
        </div>
      </div>

      <div class="ps-progress-track">
        <div
          v-if="task.progress !== null"
          class="ps-progress-fill"
          :style="{ width: `${task.progress}%` }"
        />
        <div v-else class="ps-progress-indeterminate" />
      </div>
    </div>
  </div>

  <!-- Global toast notification stack (errors & confirmations, never silent) -->
  <div
    v-if="feedbackToasts.length > 0"
    class="ps-toast-stack"
    role="region"
    aria-label="操作反馈通知"
  >
    <div
      v-for="toast in feedbackToasts"
      :key="toast.id"
      :class="['ps-toast', `ps-toast-${toast.level}`]"
      :role="toast.level === 'error' ? 'alert' : 'status'"
    >
      <div class="ps-toast-body">
        <div class="ps-toast-title">
          {{ toast.level === "error" ? "⚠️ " : toast.level === "success" ? "✓ " : "ℹ " }}
          {{ toast.title }}
        </div>
        <div class="ps-toast-msg">{{ toast.message }}</div>
      </div>
      <button
        type="button"
        class="ps-toast-close"
        aria-label="关闭提示"
        @click="dismissToast(toast.id)"
      >
        ×
      </button>
    </div>
  </div>
</template>

<style scoped>
/* Non-blocking container: other areas of the workspace remain scrollable & interactive */
.ps-progress-dock {
  position: fixed;
  left: 50%;
  bottom: 42px;
  transform: translateX(-50%);
  z-index: 90;
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: min(440px, calc(100vw - 32px));
  pointer-events: none;
}

.ps-progress-card {
  pointer-events: auto;
  background: var(--overlay-surface);
  color: var(--text-on-dark);
  border: 1px solid var(--border-topbar);
  border-radius: var(--radius-lg);
  padding: 11px 14px;
  box-shadow: var(--shadow-lg);
  backdrop-filter: blur(8px);
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
}

.ps-progress-head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.ps-progress-spinner {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  border: 2px solid var(--border-topbar);
  border-top-color: var(--accent-bright);
  flex-shrink: 0;
  animation: ps-overlay-spin 0.75s linear infinite;
}

.ps-progress-text {
  flex: 1;
  min-width: 0;
}

.ps-progress-label {
  font-size: var(--text-sm);
  font-weight: 600;
  line-height: 1.3;
}

.ps-progress-sub {
  font-size: var(--text-xs);
  color: var(--text-topbar-muted);
  margin-top: 2px;
}

.ps-progress-meta {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  color: var(--text-topbar-muted);
  flex-shrink: 0;
}

.ps-progress-pct {
  font-weight: 700;
  color: var(--accent-bright);
}

.ps-progress-track {
  position: relative;
  width: 100%;
  height: 4px;
  border-radius: var(--radius-pill);
  background: var(--bg-topbar-hover);
  overflow: hidden;
}

.ps-progress-fill {
  height: 100%;
  border-radius: var(--radius-pill);
  background: linear-gradient(90deg, var(--accent), var(--accent-bright));
  transition: width 0.2s ease;
}

.ps-progress-indeterminate {
  position: absolute;
  top: 0;
  left: 0;
  width: 38%;
  height: 100%;
  border-radius: var(--radius-pill);
  background: linear-gradient(90deg, transparent, var(--accent), var(--accent-bright), transparent);
  animation: ps-indeterminate 1.25s ease-in-out infinite;
}

@keyframes ps-overlay-spin {
  to {
    transform: rotate(360deg);
  }
}

@keyframes ps-indeterminate {
  0% {
    transform: translateX(-110%);
  }
  100% {
    transform: translateX(320%);
  }
}

/* Global Toast Stack */
.ps-toast-stack {
  position: fixed;
  top: 64px;
  right: 18px;
  z-index: 95;
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: min(400px, calc(100vw - 32px));
  pointer-events: none;
}

.ps-toast {
  pointer-events: auto;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-md);
  border: 1px solid transparent;
  font-size: var(--text-sm);
  line-height: 1.45;
  background: var(--bg-surface);
}

.ps-toast-error {
  background: var(--err-soft);
  border-color: var(--err-border);
  color: var(--err-strong);
}

.ps-toast-success {
  background: var(--ok-soft);
  border-color: var(--ok-border);
  color: var(--ok-strong);
}

.ps-toast-info {
  background: var(--info-soft);
  border-color: var(--info-border);
  color: var(--info-strong);
}

.ps-toast-body {
  flex: 1;
  min-width: 0;
}

.ps-toast-title {
  font-weight: 700;
  margin-bottom: 2px;
}

.ps-toast-msg {
  word-break: break-word;
}

.ps-toast-close {
  appearance: none;
  border: 0;
  background: transparent;
  color: inherit;
  opacity: 0.7;
  font-size: 16px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
}

.ps-toast-close:hover {
  opacity: 1;
}
</style>
