<script setup lang="ts">
import { computed } from "vue";
import { isTaskRunning } from "../lib/asyncTask";

defineOptions({
  inheritAttrs: true,
});

const props = withDefaults(
  defineProps<{
    type?: "button" | "submit" | "reset";
    /** Direct boolean loading state (combined with taskKey if both provided) */
    loading?: boolean;
    /** Async task key from src/lib/asyncTask.ts for automatic loading & deduplication state */
    taskKey?: string;
    /** Optional text shown while loading instead of default slot */
    loadingText?: string;
    disabled?: boolean;
  }>(),
  {
    type: "button",
    loading: false,
    disabled: false,
  }
);

const effectiveLoading = computed<boolean>(
  () => Boolean(props.loading) || (props.taskKey ? isTaskRunning(props.taskKey) : false)
);

const effectiveDisabled = computed<boolean>(() => Boolean(props.disabled) || effectiveLoading.value);
</script>

<template>
  <button
    :type="type"
    :disabled="effectiveDisabled"
    :aria-busy="effectiveLoading ? 'true' : undefined"
    :class="['ps-action-btn', { 'ps-action-btn-loading': effectiveLoading }]"
  >
    <span v-if="effectiveLoading" class="ps-btn-spinner" aria-hidden="true" />
    <span class="ps-action-btn-label">
      <template v-if="effectiveLoading && loadingText">{{ loadingText }}</template>
      <slot v-else />
    </span>
  </button>
</template>

<style scoped>
.ps-action-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
}

.ps-action-btn-loading {
  cursor: progress;
}

.ps-action-btn-label {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.ps-btn-spinner {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid currentColor;
  border-right-color: transparent;
  display: inline-block;
  flex-shrink: 0;
  animation: ps-spin 0.72s linear infinite;
}

@keyframes ps-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
