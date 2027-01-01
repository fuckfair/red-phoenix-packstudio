<script setup lang="ts">
import { computed } from "vue";
import ActionButton from "./ActionButton.vue";
import { isZoneAppliedInLayerPlan } from "../lib/noPressureZones";
import { isLegacySlicePolicyNote } from "../lib/slicingWarnings";
import type {
  CaptureViewTab,
  HeightProfileResult,
  LayerPlanResult,
  LayerScaleSource,
  LayerSliceMm,
  MaterialProfile,
  MaterialStatus,
  MaterialType,
  NoPressureZoneLayerScope,
  NoPressureZoneMm,
  NoPressureZoneShape,
  SupportBlockMm,
  SupportBlockShape,
} from "../lib/tauri";

export interface LayerDraftEntry {
  scaleXPct: number;
  scaleYPct: number;
  offsetMm: number;
  scaleSource: LayerScaleSource;
}

const MATERIAL_TYPE_LABELS: Record<MaterialType, string> = {
  surface: "表面",
  cushion: "缓冲",
  barrier: "阻隔",
  case: "箱体",
};

const MATERIAL_STATUS_LABELS: Record<MaterialStatus, string> = {
  active: "在用",
  draft: "未定版",
  retired: "停用",
};

const SCALE_SOURCE_LABELS: Record<LayerScaleSource, string> = {
  auto_profile: "自动剖面",
  manual: "手动",
  default: "默认",
  scan_slice: "扫描切片",
};

const SUPPORT_SHAPE_LABELS: Record<SupportBlockShape, string> = {
  rect: "矩形",
  circle: "圆形",
  polygon: "多边形",
};

const NO_PRESSURE_SHAPE_LABELS: Record<NoPressureZoneShape, string> = {
  rect: "矩形",
  polygon: "多边形",
};

const props = withDefaults(
  defineProps<{
    title?: string;
    subtitle?: string;
    materials: MaterialProfile[];
    selectedMaterial: MaterialProfile | null;
    isSelectedMaterialUnfinalized: boolean;
    artifactHeightMm: number;
    sheetThicknessMm: number;
    availableThicknessSpecsMm: number[];
    predictedLayerSummary: {
      valid: boolean;
      layerCount: number;
      totalHeightMm: number;
      excessMm: number;
    };
    useProfileForLayers: boolean;
    hasAnyProfileViewContour: boolean;
    extractingProfile: boolean;
    profileResult: HeightProfileResult | null;
    profileError: string | null;
    frontViewStatusText: string;
    sideViewStatusText: string;
    visualHullTabStatusText: string;
    isScanSlicePlan: boolean;
    generatingLayers: boolean;
    canGenerateLayers: boolean;
    isLayerPlanStale: boolean;
    layerError: string | null;
    isTaskLocked: boolean;
    layerPlan: LayerPlanResult | null;
    activeLayerSlice: LayerSliceMm | null;
    layerDraftValues: Record<number, LayerDraftEntry>;
    activeLayerSupportBlocks: SupportBlockMm[];
    selectedSupportId: string | null;
    noPressureZones?: NoPressureZoneMm[];
    selectedNoPressureZoneId?: string | null;
    noPressureDrawMode?: NoPressureZoneShape | null;
    noPressureRedrawZoneId?: string | null;
    noPressureDraftPolyPointCount?: number;
    isNoPressureZonesStale?: boolean;
    canDrawNoPressureZone?: boolean;
    showNoPressurePanel?: boolean;
  }>(),
  {
    title: "5. 分层内衬方案（mm）",
    subtitle: "",
    noPressureZones: () => [],
    selectedNoPressureZoneId: null,
    noPressureDrawMode: null,
    noPressureRedrawZoneId: null,
    noPressureDraftPolyPointCount: 0,
    isNoPressureZonesStale: false,
    canDrawNoPressureZone: false,
    showNoPressurePanel: true,
  }
);

const emit = defineEmits<{
  (e: "material-change", event: Event): void;
  (e: "update:artifactHeightMm", value: number): void;
  (e: "artifact-height-commit"): void;
  (e: "update:sheetThicknessMm", value: number): void;
  (e: "select-thickness-spec", specMm: number): void;
  (e: "schedule-auto-save"): void;
  (e: "update:useProfileForLayers", value: boolean): void;
  (e: "switch-view", view: CaptureViewTab): void;
  (e: "apply-measured-height"): void;
  (e: "generate-layers", options: { preserveOverrides: boolean }): void;
  (e: "reset-layers"): void;
  (e: "select-layer", layerIndex: number): void;
  (
    e: "layer-draft-input",
    payload: {
      layerIndex: number;
      field: "scaleXPct" | "scaleYPct" | "offsetMm";
      value: number;
      isScaleChange: boolean;
    }
  ): void;
  (e: "layer-draft-commit", payload: { layerIndex: number; isScaleChange: boolean }): void;
  (e: "add-support-block", shape: SupportBlockShape): void;
  (e: "select-support", supportId: string): void;
  (e: "remove-support-block", supportId: string): void;
  (
    e: "update-support-field",
    payload: {
      supportId: string;
      field: "label" | "assembly_order" | "center_x_mm" | "center_y_mm" | "radius_mm" | "width_mm" | "height_mm" | "notes";
      value: string | number;
    }
  ): void;
  (e: "add-polygon-vertex", supportId: string): void;
  (e: "start-draw-no-pressure", payload: { shape: NoPressureZoneShape; redrawZoneId?: string | null }): void;
  (e: "finish-draw-no-pressure-polygon"): void;
  (e: "cancel-draw-no-pressure"): void;
  (e: "select-no-pressure-zone", zoneId: string): void;
  (e: "remove-no-pressure-zone", zoneId: string): void;
  (
    e: "update-no-pressure-zone",
    payload: {
      zoneId: string;
      field: "name" | "notes" | "clearance_mm" | "layer_scope" | "layer_indices";
      value: string | number | NoPressureZoneLayerScope | number[];
    }
  ): void;
}>();

const filteredScanPlanWarnings = computed<string[]>(() =>
  (props.layerPlan?.warnings ?? []).filter((w) => !isLegacySlicePolicyNote(w))
);

const availableNoPressureLayerIndices = computed<number[]>(() => {
  const count = props.layerPlan?.layer_count ?? (props.predictedLayerSummary.valid ? props.predictedLayerSummary.layerCount : 0);
  return Array.from({ length: Math.max(0, count) }, (_, i) => i + 1);
});

function toggleZoneLayerIndex(zone: NoPressureZoneMm, layerIndex: number): void {
  const current = new Set(zone.layer_indices ?? []);
  if (current.has(layerIndex)) {
    current.delete(layerIndex);
  } else {
    current.add(layerIndex);
  }
  emit("update-no-pressure-zone", {
    zoneId: zone.id,
    field: "layer_indices",
    value: Array.from(current).sort((a, b) => a - b),
  });
}

function onNumInput(
  layerIndex: number,
  field: "scaleXPct" | "scaleYPct" | "offsetMm",
  isScaleChange: boolean,
  event: Event
): void {
  const raw = (event.target as HTMLInputElement).value;
  const parsed = Number(raw);
  emit("layer-draft-input", {
    layerIndex,
    field,
    value: Number.isFinite(parsed) ? parsed : 0,
    isScaleChange,
  });
}
</script>

<template>
  <section class="capture-panel">
    <div class="panel-header">
      <div>
        <h3>{{ title }}</h3>
        <p v-if="subtitle" class="card-subtitle">{{ subtitle }}</p>
      </div>
      <div class="panel-pills">
        <span v-if="isScanSlicePlan" class="pill-manual" data-testid="layer-source-scan-pill">
          来源：扫描切片
        </span>
        <span v-if="isSelectedMaterialUnfinalized" class="pill-unfinalized">材料未定版</span>
        <span v-if="generatingLayers" class="pill-neutral">计算中…</span>
        <span v-else-if="layerPlan" class="pill-ok">{{ layerPlan.layer_count }} 层</span>
        <span v-else class="pill-neutral">未生成</span>
      </div>
    </div>

    <div
      v-if="isScanSlicePlan"
      class="quality-alert quality-alert-ok"
      data-testid="scan-layer-plan-banner"
    >
      <span>
        当前分层方案来源：扫描模型 Z 轴切片（共 {{ layerPlan?.layer_count ?? 0 }} 层，总高
        {{ layerPlan ? layerPlan.total_liner_height_mm.toFixed(1) : "0.0" }} mm）。
        轮廓只取外包、不挖内腔；可直接逐层微调长/宽比例与外扩间隙（mm）。
      </span>
    </div>

    <div
      v-if="isScanSlicePlan && filteredScanPlanWarnings.length > 0"
      class="profile-warn-list"
      data-testid="scan-layer-plan-warnings"
    >
      <div v-for="(w, wi) in filteredScanPlanWarnings" :key="`scan-w-${wi}`">⚠ {{ w }}</div>
    </div>

    <div class="layer-form-field">
      <label class="field-label" for="layer-material-select">选用材料档案</label>
        <select
          id="layer-material-select"
          class="select-input"
          :value="selectedMaterial?.id ?? ''"
          :disabled="materials.length === 0 || generatingLayers"
          @change="emit('material-change', $event)"
        >
          <option
            v-for="mat in materials"
            :key="mat.id"
            :value="mat.id"
            :disabled="mat.status === 'retired'"
          >
            {{ mat.name }} [{{ MATERIAL_TYPE_LABELS[mat.material_type] }} ·
            {{ MATERIAL_STATUS_LABELS[mat.status] }}] ({{ mat.thickness_specs_mm.join("/") }}mm)
          </option>
        </select>
      </div>

      <div v-if="isSelectedMaterialUnfinalized && selectedMaterial" class="unfinalized-banner">
        <strong>【材料未定版】</strong>
        当前选用「{{ selectedMaterial.name }}」（未定版占位档案），界面与导出 DXF 文件均将自动附带「材料未定版」标记。
      </div>

      <div class="spacing-grid">
        <div class="spacing-field">
          <label class="field-label" for="artifact-height-mm">器物高度</label>
          <div class="unit-input unit-input-sm">
            <input
              id="artifact-height-mm"
              :value="artifactHeightMm"
              type="number"
              min="1"
              max="5000"
              step="1"
              :disabled="generatingLayers"
              @input="
                emit('update:artifactHeightMm', Number(($event.target as HTMLInputElement).value));
                emit('schedule-auto-save');
              "
              @change="emit('artifact-height-commit')"
            />
            <span class="unit-suffix">mm</span>
          </div>
        </div>

        <div class="spacing-field">
          <label class="field-label" for="sheet-thickness-mm">材料板厚</label>
          <div class="unit-input unit-input-sm">
            <input
              id="sheet-thickness-mm"
              :value="sheetThicknessMm"
              type="number"
              min="1"
              max="500"
              step="1"
              :disabled="generatingLayers"
              @input="
                emit('update:sheetThicknessMm', Number(($event.target as HTMLInputElement).value));
                emit('schedule-auto-save');
              "
              @change="emit('schedule-auto-save')"
            />
            <span class="unit-suffix">mm</span>
          </div>
        </div>
      </div>

      <div class="chip-row">
        <button
          v-for="specMm in availableThicknessSpecsMm"
          :key="`thick-${specMm}`"
          type="button"
          class="chip-btn"
          :class="{ active: Math.abs(sheetThicknessMm - specMm) < 1e-6 }"
          :disabled="generatingLayers"
          @click="emit('select-thickness-spec', specMm)"
        >
          {{ specMm }} mm
        </button>
      </div>

      <p v-if="predictedLayerSummary.valid" class="hint-line">
        自动算层：<strong>{{ artifactHeightMm }} mm ÷ {{ sheetThicknessMm }} mm = {{ predictedLayerSummary.layerCount }} 层</strong>
        （总内衬高 {{ predictedLayerSummary.totalHeightMm.toFixed(1) }} mm，余量
        +{{ predictedLayerSummary.excessMm.toFixed(1) }} mm）
      </p>

      <!-- Three-View Height Profile Auto-Scaling Card -->
      <div v-if="!isScanSlicePlan" class="profile-auto-card">
        <div class="profile-auto-head">
          <label class="profile-toggle-label">
            <input
              :checked="useProfileForLayers"
              type="checkbox"
              :disabled="!hasAnyProfileViewContour || generatingLayers || isTaskLocked"
              @change="
                emit('update:useProfileForLayers', ($event.target as HTMLInputElement).checked);
                emit('schedule-auto-save');
              "
            />
            <span>按三视图剖面自动分配每层长/宽缩放</span>
          </label>
          <span v-if="extractingProfile" class="pill-neutral">提剖面…</span>
          <span v-else-if="profileResult?.success" class="pill-ok">
            {{
              profileResult.mode === "dual_view"
                ? "正+侧双剖面"
                : profileResult.mode === "front_only"
                  ? "仅正面剖面"
                  : "仅侧面剖面"
            }}
          </span>
          <span v-else class="pill-neutral">未提取</span>
        </div>

        <div class="profile-view-links">
          <button type="button" class="btn btn-xs btn-subtle" @click="emit('switch-view', 'front')">
            正面图：{{ frontViewStatusText }}
          </button>
          <button type="button" class="btn btn-xs btn-subtle" @click="emit('switch-view', 'side')">
            侧面图：{{ sideViewStatusText }}
          </button>
          <button
            v-if="hasAnyProfileViewContour"
            type="button"
            class="btn btn-xs btn-subtle"
            :disabled="isTaskLocked"
            title="将正面/侧面测得的器物高度同步到器物高度输入框"
            @click="emit('apply-measured-height')"
          >
            同步测得高度
          </button>
          <button
            type="button"
            class="btn btn-xs btn-subtle"
            title="基于俯视/正面/侧面轮廓生成视觉外壳近似三维预览（非测量级）"
            @click="emit('switch-view', 'preview3d')"
          >
            近似 3D 预览（{{ visualHullTabStatusText }}）
          </button>
        </div>

        <div v-if="profileError" class="profile-fallback-alert">
          <strong>剖面提取失败（已回退手动缩放）：</strong>{{ profileError }}
        </div>
        <div
          v-else-if="profileResult?.success && profileResult.warnings.length > 0"
          class="profile-warn-list"
        >
          <div v-for="(w, wi) in profileResult.warnings" :key="`pw-${wi}`">⚠ {{ w }}</div>
        </div>
      </div>

      <!-- No-Pressure Zone Avoidance Designer (Photo mode only) -->
      <div
        v-if="showNoPressurePanel"
        class="npz-card"
        data-testid="no-pressure-zone-panel"
      >
        <div class="npz-head">
          <div>
            <strong>禁压区避让（保护易损部位）</strong>
            <span class="layer-table-sub">在俯视轮廓上框选不可受压区域，生成分层时自动留出避让间隙</span>
          </div>
          <span
            v-if="noPressureZones.length > 0"
            :class="isNoPressureZonesStale ? 'pill-warn' : 'pill-ok'"
            data-testid="npz-count-pill"
          >
            已标记 {{ noPressureZones.length }} 处
          </span>
          <span v-else class="pill-neutral">未设置</span>
        </div>

        <div class="npz-draw-row">
          <button
            type="button"
            class="btn btn-xs"
            :class="noPressureDrawMode === 'rect' && !noPressureRedrawZoneId ? 'btn-primary' : 'btn-subtle'"
            data-testid="npz-draw-rect-btn"
            :disabled="!canDrawNoPressureZone || isTaskLocked || generatingLayers"
            @click="
              noPressureDrawMode === 'rect' && !noPressureRedrawZoneId
                ? emit('cancel-draw-no-pressure')
                : emit('start-draw-no-pressure', { shape: 'rect', redrawZoneId: null })
            "
          >
            {{
              noPressureDrawMode === "rect" && !noPressureRedrawZoneId
                ? "正在矩形框选（点此取消）"
                : "+ 矩形框选禁压区"
            }}
          </button>
          <button
            type="button"
            class="btn btn-xs"
            :class="noPressureDrawMode === 'polygon' && !noPressureRedrawZoneId ? 'btn-primary' : 'btn-subtle'"
            data-testid="npz-draw-poly-btn"
            :disabled="!canDrawNoPressureZone || isTaskLocked || generatingLayers"
            @click="
              noPressureDrawMode === 'polygon' && !noPressureRedrawZoneId
                ? emit('cancel-draw-no-pressure')
                : emit('start-draw-no-pressure', { shape: 'polygon', redrawZoneId: null })
            "
          >
            {{
              noPressureDrawMode === "polygon" && !noPressureRedrawZoneId
                ? "正在绘制多边形（点此取消）"
                : "+ 多边形绘制禁压区"
            }}
          </button>
        </div>

        <div v-if="noPressureDrawMode" class="npz-drawing-tip" data-testid="npz-drawing-tip">
          <span v-if="noPressureDrawMode === 'rect'">
            {{
              noPressureRedrawZoneId
                ? "请在左侧俯视图上按住并拖动，重新框选该禁压区的矩形范围。"
                : "请在左侧俯视图上按住并拖动，框选不可受压的矩形范围。"
            }}
          </span>
          <span v-else>
            请在左侧俯视图上依次点击标出多边形各角点（已点 {{ noPressureDraftPolyPointCount }} 个），双击或点击下方按钮完成绘制。
          </span>
          <div class="npz-drawing-actions">
            <button
              v-if="noPressureDrawMode === 'polygon'"
              type="button"
              class="btn btn-xs btn-primary"
              data-testid="npz-finish-poly-btn"
              :disabled="noPressureDraftPolyPointCount < 3"
              @click="emit('finish-draw-no-pressure-polygon')"
            >
              完成绘制（{{ noPressureDraftPolyPointCount }} 点）
            </button>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              data-testid="npz-cancel-draw-btn"
              @click="emit('cancel-draw-no-pressure')"
            >
              取消绘制
            </button>
          </div>
        </div>

        <div
          v-if="isNoPressureZonesStale && noPressureZones.length > 0"
          class="quality-alert quality-alert-warn"
          data-testid="npz-stale-banner"
        >
          <span>禁压区设置已更新，尚未重新生成分层；生成后生效层将自动避让，否则导出前会提醒确认。</span>
        </div>

        <div v-if="noPressureZones.length === 0" class="npz-empty-hint">
          暂无禁压区。适用于易损彩绘、鎏金、薄胎口沿或突出耳饰等不可与泡棉直接接触的部位。
        </div>

        <div v-else class="npz-list" data-testid="npz-list">
          <div
            v-for="zone in noPressureZones"
            :key="zone.id"
            class="npz-item-card"
            :class="{ active: selectedNoPressureZoneId === zone.id }"
            :data-testid="`npz-item-${zone.id}`"
            @click="emit('select-no-pressure-zone', zone.id)"
          >
            <div class="npz-item-top">
              <div class="npz-item-id">
                <span class="npz-shape-pill">{{ NO_PRESSURE_SHAPE_LABELS[zone.shape] }}</span>
                <input
                  type="text"
                  class="npz-name-input"
                  :value="zone.name"
                  :disabled="isTaskLocked"
                  aria-label="禁压区名称"
                  :data-testid="`npz-name-${zone.id}`"
                  @click.stop
                  @input="
                    emit('update-no-pressure-zone', {
                      zoneId: zone.id,
                      field: 'name',
                      value: ($event.target as HTMLInputElement).value,
                    })
                  "
                />
              </div>
              <div class="npz-item-actions" @click.stop>
                <button
                  type="button"
                  class="btn btn-xs btn-subtle"
                  :disabled="!canDrawNoPressureZone || isTaskLocked || generatingLayers"
                  :data-testid="`npz-redraw-${zone.id}`"
                  @click="emit('start-draw-no-pressure', { shape: zone.shape, redrawZoneId: zone.id })"
                >
                  重新绘制
                </button>
                <button
                  type="button"
                  class="btn btn-xs btn-subtle btn-danger-text"
                  :disabled="isTaskLocked || generatingLayers"
                  :data-testid="`npz-delete-${zone.id}`"
                  @click="emit('remove-no-pressure-zone', zone.id)"
                >
                  删除
                </button>
              </div>
            </div>

            <div class="npz-item-status-row">
              <span class="npz-geom-summary">
                范围 {{ (zone.width_mm ?? 0).toFixed(1) }} × {{ (zone.height_mm ?? 0).toFixed(1) }} mm
                · 中心 ({{ (zone.center_x_mm ?? 0).toFixed(1) }}, {{ (zone.center_y_mm ?? 0).toFixed(1) }})
              </span>
              <span
                class="npz-status-tag"
                :class="`tone-${isZoneAppliedInLayerPlan(zone, layerPlan).tone}`"
                :data-testid="`npz-status-${zone.id}`"
              >
                {{ isZoneAppliedInLayerPlan(zone, layerPlan).label }}
              </span>
            </div>

            <div class="npz-item-controls" @click.stop>
              <label class="npz-field-inline">
                <span>避让间隙</span>
                <div class="mini-unit-box">
                  <input
                    type="number"
                    min="0"
                    max="100"
                    step="0.5"
                    :value="zone.clearance_mm"
                    :disabled="isTaskLocked"
                    :data-testid="`npz-clearance-${zone.id}`"
                    @input="
                      emit('update-no-pressure-zone', {
                        zoneId: zone.id,
                        field: 'clearance_mm',
                        value: Math.max(0, Math.min(100, Number(($event.target as HTMLInputElement).value) || 0)),
                      })
                    "
                  />
                  <span>mm</span>
                </div>
              </label>

              <div class="npz-scope-group" role="group" aria-label="禁压区生效层范围">
                <button
                  type="button"
                  class="npz-scope-btn"
                  :class="{ active: zone.layer_scope === 'all' }"
                  :disabled="isTaskLocked"
                  :data-testid="`npz-scope-all-${zone.id}`"
                  @click="
                    emit('update-no-pressure-zone', {
                      zoneId: zone.id,
                      field: 'layer_scope',
                      value: 'all',
                    })
                  "
                >
                  全部层生效
                </button>
                <button
                  type="button"
                  class="npz-scope-btn"
                  :class="{ active: zone.layer_scope === 'specific' }"
                  :disabled="isTaskLocked"
                  :data-testid="`npz-scope-specific-${zone.id}`"
                  @click="
                    emit('update-no-pressure-zone', {
                      zoneId: zone.id,
                      field: 'layer_scope',
                      value: 'specific',
                    })
                  "
                >
                  仅以下层生效
                </button>
              </div>
            </div>

            <div
              v-if="zone.layer_scope === 'specific'"
              class="npz-layer-picker"
              :data-testid="`npz-layer-picker-${zone.id}`"
              @click.stop
            >
              <span class="npz-layer-picker-label">选择生效层：</span>
              <div v-if="availableNoPressureLayerIndices.length > 0" class="npz-layer-chips">
                <label
                  v-for="lIdx in availableNoPressureLayerIndices"
                  :key="`${zone.id}-l-${lIdx}`"
                  class="npz-layer-chip"
                  :class="{ selected: (zone.layer_indices ?? []).includes(lIdx) }"
                >
                  <input
                    type="checkbox"
                    :checked="(zone.layer_indices ?? []).includes(lIdx)"
                    :disabled="isTaskLocked"
                    :data-testid="`npz-layer-check-${zone.id}-L${lIdx}`"
                    @change="toggleZoneLayerIndex(zone, lIdx)"
                  />
                  <span>L{{ lIdx }}</span>
                </label>
              </div>
              <span v-else class="layer-table-sub">请先输入有效的器物高度与板厚</span>
            </div>

            <input
              type="text"
              class="npz-note-input"
              placeholder="保护说明（例如：口沿彩绘易脱落，不可受压）"
              :value="zone.notes ?? ''"
              :disabled="isTaskLocked"
              :data-testid="`npz-note-${zone.id}`"
              @click.stop
              @input="
                emit('update-no-pressure-zone', {
                  zoneId: zone.id,
                  field: 'notes',
                  value: ($event.target as HTMLInputElement).value,
                })
              "
            />
          </div>
        </div>
      </div>

      <div class="btn-row">
        <ActionButton
          type="button"
          class="btn btn-primary btn-grow"
          :loading="generatingLayers"
          :disabled="!canGenerateLayers"
          loading-text="正在生成分层…"
          @click="emit('generate-layers', { preserveOverrides: false })"
        >
          {{
            useProfileForLayers && hasAnyProfileViewContour
              ? layerPlan
                ? "按三视图剖面重算分层"
                : "按三视图剖面生成分层"
              : layerPlan
                ? "重新生成分层方案"
                : "生成分层方案"
          }}
        </ActionButton>
        <button
          v-if="layerPlan && !isScanSlicePlan"
          type="button"
          class="btn btn-subtle"
          :disabled="!canGenerateLayers"
          title="将所有层恢复为 100% 缩放与当前全局外扩间隙"
          @click="emit('reset-layers')"
        >
          重置为100%
        </button>
      </div>

      <div v-if="isLayerPlanStale" class="quality-alert quality-alert-warn">
        <span>取型基准轮廓已更新，建议点击同步更新各层几何。</span>
        <button
          type="button"
          class="btn btn-xs btn-primary"
          :disabled="!canGenerateLayers"
          @click="emit('generate-layers', { preserveOverrides: true })"
        >
          同步最新取型轮廓（保留逐层参数）
        </button>
      </div>

    <div v-if="layerError" class="alert-err">
      分层计算失败：{{ layerError }}
    </div>

    <!-- Per-layer editable table -->
    <div v-if="layerPlan && layerPlan.layers.length > 0" class="layer-workspace-body">
      <div class="layer-table-box">
        <div class="layer-table-header">
          <span>分层表（L1为底→Ln为顶，点击高亮预览）</span>
          <span class="layer-table-sub">
            {{
              isScanSlicePlan
                ? "来源标记「扫描切片」，可逐层调整长X/宽Y比例与外扩间隙（mm）"
                : "手动改缩放自动标记「手动」"
            }}
          </span>
        </div>

        <div class="layer-rows">
          <div
            v-for="layer in layerPlan.layers"
            :key="layer.layer_index"
            class="layer-row-card"
            :class="{ 'is-active': activeLayerSlice?.layer_index === layer.layer_index }"
            :data-testid="`layer-row-${layer.layer_code}`"
            @click="emit('select-layer', layer.layer_index)"
          >
            <div class="layer-row-top">
              <div class="layer-row-id">
                <span class="layer-code-badge">{{ layer.layer_code }}</span>
                <span
                  class="scale-source-badge"
                  :class="`src-${layer.scale_source ?? 'default'}`"
                >
                  {{ SCALE_SOURCE_LABELS[layer.scale_source ?? "default"] }}
                </span>
                <span
                  v-if="layer.support_blocks && layer.support_blocks.length > 0"
                  class="support-count-badge"
                >
                  支撑 {{ layer.support_blocks.length }}
                </span>
                <span
                  v-if="layer.has_no_pressure_avoidance"
                  class="npz-layer-badge"
                  :data-testid="`layer-npz-badge-${layer.layer_code}`"
                >
                  禁压避让
                </span>
                <span class="layer-z-range">
                  Z {{ layer.z_start_mm.toFixed(0) }}–{{ layer.z_end_mm.toFixed(0) }}mm
                </span>
              </div>
              <span class="layer-dims-pill" :data-testid="`layer-dims-${layer.layer_code}`">
                {{ layer.bbox_mm.width_mm.toFixed(1) }} × {{ layer.bbox_mm.height_mm.toFixed(1) }} mm
              </span>
            </div>

            <div class="layer-row-controls layer-row-controls-3" @click.stop>
              <label class="layer-mini-field">
                <span>长X</span>
                <div class="mini-unit-box">
                  <input
                    v-if="layerDraftValues[layer.layer_index]"
                    :value="layerDraftValues[layer.layer_index].scaleXPct"
                    type="number"
                    min="10"
                    max="300"
                    step="1"
                    :data-testid="`layer-scale-x-${layer.layer_code}`"
                    :disabled="generatingLayers || isTaskLocked"
                    @input="onNumInput(layer.layer_index, 'scaleXPct', true, $event)"
                    @blur="emit('layer-draft-commit', { layerIndex: layer.layer_index, isScaleChange: true })"
                    @keydown.enter="emit('layer-draft-commit', { layerIndex: layer.layer_index, isScaleChange: true })"
                  />
                  <span>%</span>
                </div>
              </label>

              <label class="layer-mini-field">
                <span>宽Y</span>
                <div class="mini-unit-box">
                  <input
                    v-if="layerDraftValues[layer.layer_index]"
                    :value="layerDraftValues[layer.layer_index].scaleYPct"
                    type="number"
                    min="10"
                    max="300"
                    step="1"
                    :data-testid="`layer-scale-y-${layer.layer_code}`"
                    :disabled="generatingLayers || isTaskLocked"
                    @input="onNumInput(layer.layer_index, 'scaleYPct', true, $event)"
                    @blur="emit('layer-draft-commit', { layerIndex: layer.layer_index, isScaleChange: true })"
                    @keydown.enter="emit('layer-draft-commit', { layerIndex: layer.layer_index, isScaleChange: true })"
                  />
                  <span>%</span>
                </div>
              </label>

              <label class="layer-mini-field">
                <span>间隙</span>
                <div class="mini-unit-box">
                  <input
                    v-if="layerDraftValues[layer.layer_index]"
                    :value="layerDraftValues[layer.layer_index].offsetMm"
                    type="number"
                    min="0"
                    max="200"
                    step="0.5"
                    :data-testid="`layer-gap-${layer.layer_code}`"
                    :disabled="generatingLayers || isTaskLocked"
                    @input="onNumInput(layer.layer_index, 'offsetMm', false, $event)"
                    @blur="emit('layer-draft-commit', { layerIndex: layer.layer_index, isScaleChange: false })"
                    @keydown.enter="emit('layer-draft-commit', { layerIndex: layer.layer_index, isScaleChange: false })"
                  />
                  <span>mm</span>
                </div>
              </label>
            </div>
          </div>
        </div>

        <!-- Support Blocks Designer for Active Layer (DXF SUPPORT layer) -->
        <div v-if="activeLayerSlice" class="support-designer-box">
          <div class="support-designer-head">
            <strong>{{ activeLayerSlice.layer_code }} 支撑块（SUPPORT 图层 · mm）</strong>
            <span class="layer-table-sub">随该层 DXF 导出至 SUPPORT 图层</span>
          </div>

          <div class="support-add-row">
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              :disabled="isTaskLocked"
              @click="emit('add-support-block', 'rect')"
            >
              + 矩形支撑块
            </button>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              :disabled="isTaskLocked"
              @click="emit('add-support-block', 'circle')"
            >
              + 圆形支撑块
            </button>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              :disabled="isTaskLocked"
              @click="emit('add-support-block', 'polygon')"
            >
              + 自由多边形
            </button>
          </div>

          <div v-if="activeLayerSupportBlocks.length === 0" class="support-empty-hint">
            当前层暂无支撑块。添加后随该层 DXF 导出至 <code>SUPPORT</code> 图层，并在作业单标注位置与装配顺序。
          </div>

          <div v-else class="support-list">
            <div
              v-for="sb in activeLayerSupportBlocks"
              :key="sb.id"
              class="support-item-card"
              :class="{ active: selectedSupportId === sb.id }"
              @click="emit('select-support', sb.id)"
            >
              <div class="support-item-top">
                <div class="support-item-id">
                  <span class="support-shape-pill">{{ SUPPORT_SHAPE_LABELS[sb.shape] }}</span>
                  <input
                    type="text"
                    class="support-label-input"
                    :value="sb.label"
                    :disabled="isTaskLocked"
                    @input="
                      emit('update-support-field', {
                        supportId: sb.id,
                        field: 'label',
                        value: ($event.target as HTMLInputElement).value,
                      })
                    "
                  />
                  <label class="support-order-wrap" title="作业单装配顺序编号">
                    <span>装配 #</span>
                    <input
                      type="number"
                      min="1"
                      max="99"
                      step="1"
                      class="support-order-input"
                      :value="sb.assembly_order"
                      :disabled="isTaskLocked"
                      @input="
                        emit('update-support-field', {
                          supportId: sb.id,
                          field: 'assembly_order',
                          value: Math.max(1, Math.round(Number(($event.target as HTMLInputElement).value) || 1)),
                        })
                      "
                    />
                  </label>
                </div>
                <button
                  type="button"
                  class="btn btn-xs btn-subtle btn-danger-text"
                  :disabled="isTaskLocked"
                  @click.stop="emit('remove-support-block', sb.id)"
                >
                  删除
                </button>
              </div>

              <div class="support-dims-grid" @click.stop>
                <label class="support-dim-cell">
                  <span>中心X</span>
                  <input
                    type="number"
                    step="0.5"
                    :value="sb.center_x_mm"
                    :disabled="isTaskLocked || sb.shape === 'polygon'"
                    @input="
                      emit('update-support-field', {
                        supportId: sb.id,
                        field: 'center_x_mm',
                        value: Number(($event.target as HTMLInputElement).value) || 0,
                      })
                    "
                  />
                </label>
                <label class="support-dim-cell">
                  <span>中心Y</span>
                  <input
                    type="number"
                    step="0.5"
                    :value="sb.center_y_mm"
                    :disabled="isTaskLocked || sb.shape === 'polygon'"
                    @input="
                      emit('update-support-field', {
                        supportId: sb.id,
                        field: 'center_y_mm',
                        value: Number(($event.target as HTMLInputElement).value) || 0,
                      })
                    "
                  />
                </label>
                <label v-if="sb.shape === 'circle'" class="support-dim-cell">
                  <span>半径mm</span>
                  <input
                    type="number"
                    min="2"
                    step="0.5"
                    :value="sb.radius_mm ?? sb.width_mm / 2"
                    :disabled="isTaskLocked"
                    @input="
                      emit('update-support-field', {
                        supportId: sb.id,
                        field: 'radius_mm',
                        value: Number(($event.target as HTMLInputElement).value) || 5,
                      })
                    "
                  />
                </label>
                <template v-else-if="sb.shape === 'rect'">
                  <label class="support-dim-cell">
                    <span>宽mm</span>
                    <input
                      type="number"
                      min="2"
                      step="0.5"
                      :value="sb.width_mm"
                      :disabled="isTaskLocked"
                      @input="
                        emit('update-support-field', {
                          supportId: sb.id,
                          field: 'width_mm',
                          value: Number(($event.target as HTMLInputElement).value) || 10,
                        })
                      "
                    />
                  </label>
                  <label class="support-dim-cell">
                    <span>高mm</span>
                    <input
                      type="number"
                      min="2"
                      step="0.5"
                      :value="sb.height_mm"
                      :disabled="isTaskLocked"
                      @input="
                        emit('update-support-field', {
                          supportId: sb.id,
                          field: 'height_mm',
                          value: Number(($event.target as HTMLInputElement).value) || 10,
                        })
                      "
                    />
                  </label>
                </template>
                <div v-else class="support-poly-actions">
                  <span>{{ sb.points_mm?.length ?? 0 }} 顶点</span>
                  <button
                    type="button"
                    class="btn btn-xs btn-subtle"
                    :disabled="isTaskLocked"
                    @click="emit('add-polygon-vertex', sb.id)"
                  >
                    + 顶点
                  </button>
                </div>
              </div>

              <input
                type="text"
                class="support-note-input"
                placeholder="支撑部位备注（如：垫于瓶腹下方）"
                :value="sb.notes ?? ''"
                :disabled="isTaskLocked"
                @click.stop
                @input="
                  emit('update-support-field', {
                    supportId: sb.id,
                    field: 'notes',
                    value: ($event.target as HTMLInputElement).value,
                  })
                "
              />
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}

.panel-header h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
  min-width: 0;
  color: var(--text-primary);
}

.card-subtitle {
  margin: 4px 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: var(--leading-normal);
}

.panel-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.quality-alert {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.quality-alert-ok {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
}

.quality-alert-warn {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
}

.unfinalized-banner {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.alert-err {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.profile-warn-list {
  padding: 6px 10px;
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.layer-form-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  min-width: 0;
}

.field-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.spacing-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  width: 100%;
  min-width: 0;
}

.spacing-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.hint-line {
  margin: 0;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  color: var(--text-secondary);
}

.profile-auto-card {
  background: var(--bg-app);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
}

.profile-auto-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 6px;
}

.profile-toggle-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-primary);
  cursor: pointer;
}

.profile-view-links {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
}

.profile-fallback-alert {
  margin-top: 6px;
  padding: 6px 8px;
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  border-radius: var(--radius-xs);
  color: var(--err-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.layer-workspace-body {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  min-width: 0;
}

.layer-table-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: var(--radius-md);
  background: var(--bg-app);
  border: 1px solid var(--border);
  min-width: 0;
}

.layer-table-header {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-primary);
}

.layer-table-sub {
  font-size: 11px;
  font-weight: 400;
  color: var(--text-secondary);
}

.layer-rows {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 280px;
  overflow-y: auto;
}

.layer-row-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  cursor: pointer;
  transition: border-color 0.12s ease, background-color 0.12s ease;
}

.layer-row-card:hover {
  border-color: var(--accent-border);
}

.layer-row-card.is-active {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.layer-row-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}

.layer-row-id {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.layer-code-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 26px;
  padding: 2px 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  font-size: var(--text-xs);
  font-weight: 700;
}

.layer-row-card.is-active .layer-code-badge {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.scale-source-badge {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  font-weight: 600;
}

.scale-source-badge.src-auto_profile,
.scale-source-badge.src-scan_slice {
  background: var(--info-soft);
  color: var(--info-strong);
}

.scale-source-badge.src-manual {
  background: var(--warn-soft);
  color: var(--warn-strong);
}

.scale-source-badge.src-default {
  background: var(--bg-subtle);
  color: var(--text-secondary);
}

.support-count-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  font-weight: 600;
}

.layer-z-range {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.layer-dims-pill {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--info-strong);
  font-variant-numeric: tabular-nums;
}

.layer-row-controls-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
  width: 100%;
  min-width: 0;
}

.layer-mini-field {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  font-size: 11px;
  color: var(--text-secondary);
  min-width: 0;
}

.mini-unit-box {
  display: flex;
  align-items: center;
  gap: 3px;
  flex: 1;
  min-width: 0;
  max-width: 100%;
  padding: 3px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  box-sizing: border-box;
}

.mini-unit-box input {
  width: 0;
  flex: 1;
  min-width: 28px;
  border: 0;
  outline: none;
  font-size: var(--text-xs);
  text-align: right;
  color: var(--text-primary);
  background: transparent;
  font-variant-numeric: tabular-nums;
}

.support-designer-box {
  margin-top: 8px;
  padding-top: 10px;
  border-top: 1px dashed var(--border-strong);
}

.support-designer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--info-strong);
  margin-bottom: 6px;
}

.support-add-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.support-empty-hint {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  background: var(--info-soft);
  border: 1px dashed var(--info-border);
  border-radius: var(--radius-xs);
  padding: 6px 8px;
  line-height: 1.45;
}

.support-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.support-item-card {
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  border-radius: var(--radius-sm);
  padding: 6px 8px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.support-item-card.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  box-shadow: var(--shadow-xs);
}

.support-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.support-item-id {
  display: flex;
  align-items: center;
  gap: 5px;
}

.support-shape-pill {
  font-size: 10px;
  font-weight: 700;
  color: var(--info-strong);
  background: var(--bg-surface);
  border: 1px solid var(--info-border);
  padding: 1px 5px;
  border-radius: var(--radius-xs);
}

.support-label-input {
  width: 54px;
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 5px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}

.support-order-wrap {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  font-size: var(--text-xs);
  color: var(--info-strong);
}

.support-order-input {
  width: 38px;
  font-size: var(--text-xs);
  padding: 2px 4px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
  text-align: center;
}

.support-dims-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 4px;
  align-items: center;
}

.support-dim-cell {
  display: flex;
  flex-direction: column;
  gap: 1px;
  font-size: 10px;
  color: var(--info-strong);
}

.support-dim-cell input {
  width: 100%;
  font-size: var(--text-xs);
  padding: 2px 4px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}

.support-poly-actions {
  grid-column: span 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--text-xs);
  color: var(--info-strong);
}

.support-note-input {
  width: 100%;
  font-size: var(--text-xs);
  padding: 3px 6px;
  border: 1px solid var(--info-border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}

.npz-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: var(--radius-md);
  background: var(--bg-app);
  border: 1px solid var(--border);
}

.npz-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.npz-head strong {
  display: block;
  font-size: var(--text-xs);
  color: var(--text-primary);
}

.npz-draw-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.npz-drawing-tip {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.npz-drawing-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.npz-empty-hint {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  background: var(--bg-surface);
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-xs);
  padding: 7px 9px;
  line-height: 1.45;
}

.npz-list {
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.npz-item-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px 9px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--warn-border);
  cursor: pointer;
}

.npz-item-card.active {
  border-color: #ea580c;
  box-shadow: 0 0 0 1px rgba(234, 88, 12, 0.25);
}

.npz-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}

.npz-item-id {
  display: flex;
  align-items: center;
  gap: 5px;
  flex: 1;
  min-width: 110px;
}

.npz-item-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.npz-shape-pill {
  font-size: 10px;
  font-weight: 700;
  color: #c2410c;
  background: #ffedd5;
  border: 1px solid #fdba74;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  white-space: nowrap;
}

.npz-name-input {
  flex: 1;
  min-width: 72px;
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}

.npz-item-status-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11px;
}

.npz-geom-summary {
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.npz-status-tag {
  padding: 1px 6px;
  border-radius: var(--radius-pill);
  font-size: 10.5px;
  font-weight: 600;
}

.npz-status-tag.tone-ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.npz-status-tag.tone-warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.npz-item-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.npz-field-inline {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--text-secondary);
}

.npz-field-inline .mini-unit-box {
  width: 82px;
}

.npz-scope-group {
  display: inline-flex;
  border: 1px solid var(--border);
  border-radius: var(--radius-xs);
  overflow: hidden;
}

.npz-scope-btn {
  appearance: none;
  border: 0;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: 11px;
  padding: 3px 8px;
  cursor: pointer;
}

.npz-scope-btn.active {
  background: #ea580c;
  color: #fff;
  font-weight: 600;
}

.npz-layer-picker {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.npz-layer-picker-label {
  font-size: 11px;
  color: var(--text-secondary);
}

.npz-layer-chips {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.npz-layer-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 6px;
  border-radius: var(--radius-xs);
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  font-size: 11px;
  color: var(--text-secondary);
  cursor: pointer;
}

.npz-layer-chip.selected {
  border-color: #ea580c;
  background: #ffedd5;
  color: #9a3412;
  font-weight: 600;
}

.npz-note-input {
  width: 100%;
  font-size: var(--text-xs);
  padding: 3px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-xs);
  background: var(--bg-input);
  color: var(--text-primary);
  box-sizing: border-box;
}

.npz-layer-badge {
  font-size: 10px;
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: #ffedd5;
  color: #9a3412;
  border: 1px solid #fdba74;
  font-weight: 600;
}
</style>
