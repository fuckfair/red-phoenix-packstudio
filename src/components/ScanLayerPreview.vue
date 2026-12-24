<script setup lang="ts">
import { computed } from "vue";
import type { LayerPlanResult, LayerSliceMm } from "../lib/tauri";
import {
  getLayerSlicingAlert,
  summarizePlanSlicingWarnings,
  type LayerSlicingAlertInfo,
} from "../lib/slicingWarnings";

const props = defineProps<{
  plan: LayerPlanResult | null;
  activeLayerIndex?: number | null;
}>();

const emit = defineEmits<{
  (e: "select", layerIndex: number): void;
}>();

const layers = computed<LayerSliceMm[]>(() => props.plan?.layers ?? []);

const activeLayer = computed<LayerSliceMm | null>(() => {
  const list = layers.value;
  if (list.length === 0) return null;
  if (props.activeLayerIndex !== null && props.activeLayerIndex !== undefined) {
    const found = list.find((l) => l.layer_index === props.activeLayerIndex);
    if (found) return found;
  }
  return list[0];
});

function toPath(points: [number, number][] | null | undefined): string {
  if (!points || points.length < 3) return "";
  const parts = [`M ${points[0][0].toFixed(3)} ${points[0][1].toFixed(3)}`];
  for (let i = 1; i < points.length; i++) {
    parts.push(`L ${points[i][0].toFixed(3)} ${points[i][1].toFixed(3)}`);
  }
  parts.push("Z");
  return parts.join(" ");
}

const sectionPath = computed<string>(() => {
  const layer = activeLayer.value;
  return toPath(layer?.section_polyline_mm ?? []);
});

const contourPath = computed<string>(() => {
  const layer = activeLayer.value;
  return toPath(layer?.polyline_mm ?? []);
});

const viewBox = computed<string>(() => {
  const layer = activeLayer.value;
  if (!layer) return "0 0 100 100";
  const pts: [number, number][] = [];
  for (const p of layer.section_polyline_mm ?? []) pts.push(p);
  for (const p of layer.polyline_mm ?? []) pts.push(p);
  if (pts.length === 0) {
    return `${layer.bbox_mm.min_x_mm} ${layer.bbox_mm.min_y_mm} ${Math.max(
      1,
      layer.bbox_mm.width_mm
    )} ${Math.max(1, layer.bbox_mm.height_mm)}`;
  }
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const [x, y] of pts) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  const span = Math.max(maxX - minX, maxY - minY, 1);
  const pad = Math.max(2, span * 0.08);
  return `${(minX - pad).toFixed(2)} ${(minY - pad).toFixed(2)} ${(maxX - minX + 2 * pad).toFixed(
    2
  )} ${(maxY - minY + 2 * pad).toFixed(2)}`;
});

const hasSection = computed<boolean>(() => (activeLayer.value?.section_polyline_mm?.length ?? 0) >= 3);

const planSummary = computed(() => summarizePlanSlicingWarnings(props.plan));

const layerAlertsByIndex = computed<Map<number, LayerSlicingAlertInfo>>(() => {
  const map = new Map<number, LayerSlicingAlertInfo>();
  for (const lyr of layers.value) {
    map.set(lyr.layer_index, getLayerSlicingAlert(lyr));
  }
  return map;
});

const activeLayerAlert = computed<LayerSlicingAlertInfo | null>(() => {
  const layer = activeLayer.value;
  if (!layer) return null;
  return layerAlertsByIndex.value.get(layer.layer_index) ?? getLayerSlicingAlert(layer);
});

// Uses the deduplicated helper so multi-component layers never render duplicate warnings
// from both is_multi_component and layer.warning.
const activeWarnings = computed<string[]>(() => activeLayerAlert.value?.warningMessages ?? []);
const activeMinorDiagnostic = computed<string | null>(
  () => activeLayerAlert.value?.minorDiagnosticMessage ?? null
);
</script>

<template>
  <div v-if="plan && layers.length > 0" class="scan-layer-preview" data-testid="scan-layer-preview">
    <div class="slp-head">
      <div>
        <div class="slp-title">扫描切片分层预览（每层轮廓 vs 模型截面）</div>
        <div class="slp-sub">
          来源模型：{{ plan.model_filename || "扫描模型" }} · 共 {{ plan.layer_count }} 层 · 总高
          {{ plan.total_liner_height_mm.toFixed(1) }} mm（器物高
          {{ plan.artifact_height_mm.toFixed(1) }} mm ÷ 层厚
          {{ plan.sheet_thickness_mm.toFixed(1) }} mm）
        </div>
      </div>
      <div class="slp-head-pills">
        <span
          v-if="planSummary.hasDiagnostics"
          :class="['slp-alert-pill', planSummary.hasWarnings ? 'is-warn' : 'is-info']"
          data-testid="scan-layer-plan-alert-pill"
          :title="planSummary.headline"
        >
          {{ planSummary.compactBadgeText }}
        </span>
        <span class="slp-source-pill">来源：扫描切片</span>
      </div>
    </div>

    <div class="slp-layer-strip" role="tablist" aria-label="逐层选择扫描切片层">
      <button
        v-for="layer in layers"
        :key="layer.layer_index"
        type="button"
        role="tab"
        :aria-selected="activeLayer?.layer_index === layer.layer_index"
        :class="[
          'slp-layer-chip',
          {
            active: activeLayer?.layer_index === layer.layer_index,
            'has-warn': Boolean(layerAlertsByIndex.get(layer.layer_index)?.hasWarning),
          },
        ]"
        :data-testid="`scan-layer-chip-${layer.layer_code}`"
        @click="emit('select', layer.layer_index)"
      >
        <span class="slp-chip-code">{{ layer.layer_code }}</span>
        <span class="slp-chip-z">Z {{ layer.z_start_mm.toFixed(0) }}–{{ layer.z_end_mm.toFixed(0) }}</span>
        <span class="slp-chip-dim">
          {{ layer.bbox_mm.width_mm.toFixed(1) }}×{{ layer.bbox_mm.height_mm.toFixed(1) }}
        </span>
        <span
          v-for="badge in layerAlertsByIndex.get(layer.layer_index)?.chipBadges ?? []"
          :key="badge.kind"
          :class="['slp-chip-badge', `is-${badge.kind}`]"
          :data-testid="`scan-layer-chip-badge-${badge.kind}-${layer.layer_code}`"
        >
          {{ badge.label }}
        </span>
      </button>
    </div>

    <div v-if="activeLayer" class="slp-body">
      <div class="slp-figure">
        <svg :viewBox="viewBox" class="slp-svg" role="img" :aria-label="`${activeLayer.layer_code} 截面与切片轮廓对比`">
          <path
            v-if="sectionPath"
            :d="sectionPath"
            class="slp-section-path"
            data-testid="scan-layer-preview-section"
            vector-effect="non-scaling-stroke"
          />
          <path
            v-if="contourPath"
            :d="contourPath"
            class="slp-contour-path"
            data-testid="scan-layer-preview-contour"
            vector-effect="non-scaling-stroke"
          />
        </svg>
      </div>

      <div class="slp-meta">
        <div class="slp-meta-head">
          <span class="layer-code-badge">{{ activeLayer.layer_code }}</span>
          <span class="slp-z-range">Z {{ activeLayer.z_start_mm.toFixed(1) }}–{{ activeLayer.z_end_mm.toFixed(1) }} mm</span>
          <span class="slp-source-tag">来源：扫描切片</span>
        </div>

        <div class="slp-legend">
          <span class="slp-legend-item">
            <i class="line-section"></i>
            {{ hasSection ? "模型截面（未外扩外包）" : "模型截面（未提供）" }}
          </span>
          <span class="slp-legend-item">
            <i class="line-contour"></i>
            切片轮廓（外扩 +{{ activeLayer.offset_mm.toFixed(1) }} mm）
          </span>
        </div>

        <div class="slp-dims">
          <div v-if="activeLayer.section_bbox_mm" class="slp-dim-row" data-testid="scan-layer-section-dims">
            <span>模型截面尺寸</span>
            <strong>
              {{ activeLayer.section_bbox_mm.width_mm.toFixed(2) }} ×
              {{ activeLayer.section_bbox_mm.height_mm.toFixed(2) }} mm
            </strong>
          </div>
          <div class="slp-dim-row" data-testid="scan-layer-contour-dims">
            <span>切片轮廓尺寸</span>
            <strong>
              {{ activeLayer.bbox_mm.width_mm.toFixed(2) }} ×
              {{ activeLayer.bbox_mm.height_mm.toFixed(2) }} mm
            </strong>
          </div>
          <div class="slp-dim-row">
            <span>区间采样截面数</span>
            <strong>{{ activeLayer.slice_sample_count ?? "—" }} 个</strong>
          </div>
          <div
            v-if="activeLayerAlert?.isEmptyFallback"
            class="slp-dim-row is-warn"
            data-testid="scan-layer-fallback-source"
          >
            <span>空层沿用来源</span>
            <strong>{{ activeLayerAlert.fallbackFromLayerCode ?? "相邻有效层" }}</strong>
          </div>
          <div
            v-if="activeLayerAlert?.isMultiComponent"
            class="slp-dim-row is-warn"
            data-testid="scan-layer-merge-strategy"
          >
            <span>分离轮廓合并</span>
            <strong>
              二维凸包外包{{
                activeLayerAlert.majorComponentCount
                  ? `（${activeLayerAlert.majorComponentCount} 个主区域）`
                  : ""
              }}
            </strong>
          </div>
        </div>

        <div v-if="activeLayer.section_bbox_mm" class="slp-delta" data-testid="scan-layer-offset-delta">
          外扩增量：Δ宽
          {{
            (activeLayer.bbox_mm.width_mm - activeLayer.section_bbox_mm.width_mm).toFixed(2)
          }}
          mm · Δ高
          {{
            (activeLayer.bbox_mm.height_mm - activeLayer.section_bbox_mm.height_mm).toFixed(2)
          }}
          mm
        </div>

        <ul v-if="activeWarnings.length > 0" class="slp-warnings" data-testid="scan-layer-warnings">
          <li v-for="(w, i) in activeWarnings" :key="i">⚠ {{ w }}</li>
        </ul>
        <div
          v-if="activeMinorDiagnostic"
          class="slp-minor-diagnostic"
          data-testid="scan-layer-minor-diagnostic"
        >
          ℹ {{ activeMinorDiagnostic }}
        </div>
        <p class="slp-note">
          轮廓只取截面外包、不挖内腔；点击上方层号可逐层切换查看并与模型截面对比。
        </p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.scan-layer-preview {
  display: flex;
  flex-direction: column;
  gap: 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  padding: 14px;
  height: 100%;
  box-sizing: border-box;
  overflow: auto;
}

.slp-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.slp-title {
  font-size: var(--text-base);
  font-weight: 700;
  color: var(--text-primary);
}

.slp-sub {
  margin-top: 3px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.slp-head-pills {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  justify-content: flex-end;
  flex-shrink: 0;
}

.slp-alert-pill {
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
}

.slp-alert-pill.is-warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.slp-alert-pill.is-info {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.slp-source-pill {
  flex-shrink: 0;
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 9px;
  border-radius: var(--radius-pill);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.slp-layer-strip {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.slp-layer-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  padding: 5px 9px;
  cursor: pointer;
  font-size: var(--text-xs);
}

.slp-layer-chip.has-warn {
  border-color: var(--warn-border);
  background: var(--warn-soft);
}

.slp-layer-chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--text-primary);
  box-shadow: 0 0 0 1px var(--accent);
}

.slp-chip-badge {
  padding: 1px 5px;
  border-radius: var(--radius-pill);
  font-size: 10px;
  font-weight: 700;
  line-height: 1.3;
  white-space: nowrap;
}

.slp-chip-badge.is-empty,
.slp-chip-badge.is-multi {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.slp-chip-badge.is-minor {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.slp-chip-code {
  font-weight: 700;
  color: var(--accent);
}

.slp-chip-dim {
  color: var(--text-secondary);
}

.slp-body {
  display: grid;
  grid-template-columns: minmax(220px, 1fr) minmax(240px, 1fr);
  gap: 12px;
  min-height: 260px;
}

.slp-figure {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-app);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 8px;
  min-height: 240px;
}

.slp-svg {
  width: 100%;
  height: 100%;
  max-height: 360px;
}

.slp-section-path {
  fill: rgba(148, 163, 184, 0.18);
  stroke: #64748b;
  stroke-width: 1.6;
  stroke-dasharray: 5 4;
}

.slp-contour-path {
  fill: rgba(37, 99, 235, 0.12);
  stroke: #2563eb;
  stroke-width: 2;
}

.slp-meta {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.slp-meta-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.layer-code-badge {
  font-weight: 700;
  color: var(--accent);
  background: var(--accent-soft);
  border-radius: var(--radius-sm);
  padding: 2px 7px;
  font-size: var(--text-sm);
}

.slp-z-range,
.slp-source-tag {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.slp-legend {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.slp-legend-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.slp-legend-item i {
  display: inline-block;
  width: 20px;
  height: 0;
  border-top: 2px solid #2563eb;
}

.slp-legend-item i.line-section {
  border-top: 2px dashed #64748b;
}

.slp-dims {
  display: flex;
  flex-direction: column;
  gap: 4px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
  background: var(--bg-subtle);
}

.slp-dim-row {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.slp-dim-row strong {
  color: var(--text-primary);
}

.slp-dim-row.is-warn strong {
  color: var(--warn-strong);
}

.slp-delta {
  font-size: var(--text-sm);
  color: var(--ok);
  font-weight: 600;
}

.slp-warnings {
  margin: 0;
  padding-left: 16px;
  color: var(--warn-strong);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.slp-minor-diagnostic {
  padding: 6px 9px;
  border-radius: var(--radius-sm);
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  color: var(--info-strong);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.slp-note {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  line-height: 1.5;
}

@media (max-width: 920px) {
  .slp-body {
    grid-template-columns: 1fr;
  }
}
</style>
