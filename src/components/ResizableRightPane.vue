<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";

const props = withDefaults(
  defineProps<{
    storageKey: string;
    title?: string;
    defaultWidth?: number;
    minWidth?: number;
    maxWidth?: number;
  }>(),
  {
    title: "属性面板",
    defaultWidth: 400,
    minWidth: 320,
    maxWidth: 720,
  }
);

const emit = defineEmits<{
  (e: "resize", width: number): void;
  (e: "collapse-change", collapsed: boolean): void;
}>();

interface StoredPaneState {
  width: number;
  collapsed: boolean;
}

const fullStorageKey = computed(() => `packstudio.rightPane.${props.storageKey}`);

function clampWidth(raw: number): number {
  if (!Number.isFinite(raw)) return props.defaultWidth;
  return Math.round(Math.max(props.minWidth, Math.min(props.maxWidth, raw)));
}

function readStoredState(): StoredPaneState {
  try {
    const raw = window.localStorage.getItem(fullStorageKey.value);
    if (!raw) {
      return { width: clampWidth(props.defaultWidth), collapsed: false };
    }
    const parsed = JSON.parse(raw) as Partial<StoredPaneState>;
    return {
      width: clampWidth(typeof parsed.width === "number" ? parsed.width : props.defaultWidth),
      collapsed: Boolean(parsed.collapsed),
    };
  } catch {
    return { width: clampWidth(props.defaultWidth), collapsed: false };
  }
}

function persistState(nextWidth: number, nextCollapsed: boolean): void {
  try {
    const payload: StoredPaneState = {
      width: clampWidth(nextWidth),
      collapsed: nextCollapsed,
    };
    window.localStorage.setItem(fullStorageKey.value, JSON.stringify(payload));
  } catch {
    // Ignore storage quota or private-mode restrictions
  }
}

const initial = readStoredState();
const widthPx = ref<number>(initial.width);
const collapsed = ref<boolean>(initial.collapsed);
const dragging = ref<boolean>(false);

let activePointerId: number | null = null;
let dragStartX = 0;
let dragStartWidth = 0;
const handleRef = ref<HTMLDivElement | null>(null);

// Keep pane width usable even when the desktop window is resized narrow
const viewportWidth = ref<number>(typeof window !== "undefined" ? window.innerWidth : 1280);

const renderedWidthPx = computed<number>(() => {
  const maxAllowedByViewport = Math.max(props.minWidth, viewportWidth.value - 260);
  return Math.min(clampWidth(widthPx.value), maxAllowedByViewport);
});

function handleWindowResize(): void {
  viewportWidth.value = window.innerWidth;
}

function setCollapsed(next: boolean): void {
  collapsed.value = next;
  persistState(widthPx.value, next);
  emit("collapse-change", next);
}

function resetToDefaultWidth(): void {
  const reset = clampWidth(props.defaultWidth);
  widthPx.value = reset;
  if (collapsed.value) {
    collapsed.value = false;
    emit("collapse-change", false);
  }
  persistState(reset, false);
  emit("resize", reset);
}

function onHandlePointerDown(event: PointerEvent): void {
  if (event.button !== 0) return;
  event.preventDefault();
  activePointerId = event.pointerId;
  dragStartX = event.clientX;
  dragStartWidth = renderedWidthPx.value;
  dragging.value = true;
  handleRef.value?.setPointerCapture(event.pointerId);
  document.body.style.cursor = "col-resize";
  document.body.style.userSelect = "none";
}

function onHandlePointerMove(event: PointerEvent): void {
  if (!dragging.value || event.pointerId !== activePointerId) return;
  const deltaX = dragStartX - event.clientX;
  const next = clampWidth(dragStartWidth + deltaX);
  if (next !== widthPx.value) {
    widthPx.value = next;
    emit("resize", next);
  }
}

function finishDrag(event?: PointerEvent): void {
  if (!dragging.value) return;
  if (event && activePointerId !== null && event.pointerId !== activePointerId) return;
  if (activePointerId !== null && handleRef.value?.hasPointerCapture(activePointerId)) {
    handleRef.value.releasePointerCapture(activePointerId);
  }
  dragging.value = false;
  activePointerId = null;
  document.body.style.cursor = "";
  document.body.style.userSelect = "";
  persistState(widthPx.value, collapsed.value);
}

onMounted(() => {
  window.addEventListener("resize", handleWindowResize);
});

onBeforeUnmount(() => {
  window.removeEventListener("resize", handleWindowResize);
  finishDrag();
});
</script>

<template>
  <!-- Collapsed narrow rail on right edge -->
  <aside
    v-if="collapsed"
    class="right-pane-collapsed"
    :aria-label="`${title}（已收起）`"
  >
    <button
      type="button"
      class="expand-rail-btn"
      :title="`展开${title}`"
      @click="setCollapsed(false)"
    >
      <span class="rail-chevron" aria-hidden="true">‹</span>
      <span class="rail-label">展开{{ title }}</span>
    </button>
  </aside>

  <!-- Expanded resizable right pane -->
  <aside
    v-else
    class="right-pane"
    :class="{ 'is-dragging': dragging }"
    :style="{ width: `${renderedWidthPx}px` }"
  >
    <!-- Left-edge drag handle (drag to resize 320-720px, double-click to reset) -->
    <div
      ref="handleRef"
      class="resize-handle"
      role="separator"
      aria-orientation="vertical"
      :aria-label="`拖动调整${title}宽度（${minWidth}–${maxWidth}px），双击恢复默认宽度`"
      :aria-valuemin="minWidth"
      :aria-valuemax="maxWidth"
      :aria-valuenow="renderedWidthPx"
      :title="`拖动调整宽度（${minWidth}–${maxWidth}px），双击恢复默认（${defaultWidth}px）`"
      @pointerdown="onHandlePointerDown"
      @pointermove="onHandlePointerMove"
      @pointerup="finishDrag"
      @pointercancel="finishDrag"
      @dblclick="resetToDefaultWidth"
    >
      <span class="resize-grip" aria-hidden="true"></span>
    </div>

    <div class="right-pane-inner">
      <div class="right-pane-chrome">
        <span class="chrome-title">{{ title }}</span>
        <div class="chrome-actions">
          <span v-if="dragging" class="chrome-width-pill">{{ renderedWidthPx }} px</span>
          <button
            type="button"
            class="chrome-btn"
            :title="`恢复默认宽度（${defaultWidth}px）`"
            @click="resetToDefaultWidth"
          >
            默认宽
          </button>
          <button
            type="button"
            class="chrome-btn"
            :title="`收起${title}`"
            @click="setCollapsed(true)"
          >
            收起 ›
          </button>
        </div>
      </div>

      <div class="right-pane-scroll">
        <div class="right-pane-content">
          <slot />
        </div>
      </div>
    </div>
  </aside>
</template>

<style scoped>
.right-pane {
  position: relative;
  display: flex;
  flex-shrink: 0;
  height: 100%;
  min-height: 0;
  background: var(--bg-surface);
  border-left: 1px solid var(--border);
  box-sizing: border-box;
}

.right-pane.is-dragging {
  border-left-color: var(--accent);
}

.resize-handle {
  position: relative;
  width: 8px;
  flex-shrink: 0;
  margin-left: -4px;
  cursor: col-resize;
  z-index: 12;
  display: flex;
  align-items: center;
  justify-content: center;
  touch-action: none;
  background: transparent;
  transition: background-color 0.15s ease;
}

.resize-handle:hover,
.right-pane.is-dragging .resize-handle {
  background: var(--accent-soft);
}

.resize-grip {
  width: 3px;
  height: 36px;
  border-radius: var(--radius-pill);
  background: var(--border-strong);
  transition: background-color 0.15s ease, height 0.15s ease;
}

.resize-handle:hover .resize-grip,
.right-pane.is-dragging .resize-grip {
  background: var(--accent);
  height: 52px;
}

.right-pane-inner {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.right-pane-chrome {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 14px 7px 12px;
  border-bottom: 1px solid var(--border);
  background: var(--bg-subtle);
  flex-shrink: 0;
}

.chrome-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.chrome-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.chrome-width-pill {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.chrome-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-secondary);
  border-radius: 5px;
  padding: 2px 7px;
  font-size: 11px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  transition: border-color 0.15s ease, color 0.15s ease, background-color 0.15s ease;
}

.chrome-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--accent-soft);
}

.right-pane-scroll {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  scrollbar-gutter: stable;
  container-type: inline-size;
  container-name: right-pane;
}

.right-pane-content {
  width: 100%;
  min-width: 0;
  padding: 14px 16px 24px 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  box-sizing: border-box;
}

.right-pane-collapsed {
  width: 34px;
  flex-shrink: 0;
  height: 100%;
  min-height: 0;
  background: var(--bg-surface);
  border-left: 1px solid var(--border);
  display: flex;
  align-items: stretch;
  justify-content: center;
}

.expand-rail-btn {
  appearance: none;
  border: 0;
  width: 100%;
  height: 100%;
  padding: 12px 4px;
  background: transparent;
  color: var(--text-secondary);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-start;
  gap: 10px;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.expand-rail-btn:hover {
  background: var(--accent-soft);
  color: var(--accent);
}

.rail-chevron {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  font-size: 15px;
  font-weight: 700;
  line-height: 1;
}

.expand-rail-btn:hover .rail-chevron {
  border-color: var(--accent);
  color: var(--accent);
}

.rail-label {
  writing-mode: vertical-rl;
  text-orientation: mixed;
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.12em;
}
</style>
