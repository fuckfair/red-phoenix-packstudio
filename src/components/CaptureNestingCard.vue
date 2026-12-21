<script setup lang="ts">
import ActionButton from "./ActionButton.vue";
import RulesAssistPanel from "./RulesAssistPanel.vue";
import type {
  EquipmentOutputFormat,
  EquipmentProfile,
  EquipmentStatus,
  EquipmentType,
  LayerPlanResult,
  MaterialProfile,
  MaterialScheme,
  NestedDxfExportResult,
  NestedPartMm,
  NestedSheetMm,
  NestingResult,
  PackagingTask,
} from "../lib/tauri";

const EQUIPMENT_TYPE_LABELS: Record<EquipmentType, string> = {
  oscillating_knife: "振动刀",
  cnc_mill: "数控铣",
  laser: "激光",
  outsource: "外协",
  scanner: "三维扫描仪",
};

const EQUIPMENT_OUTPUT_LABELS: Record<EquipmentOutputFormat, string> = {
  dxf: "DXF 输出",
  outsource_zip: "导出外协包",
  none: "仅建档案（不生成刀路）",
};

const EQUIPMENT_STATUS_LABELS: Record<EquipmentStatus, string> = {
  active: "在用",
  draft: "占位",
  retired: "停用",
};

const NESTING_PART_COLORS = [
  { fill: "rgba(37, 99, 235, 0.16)", stroke: "#2563eb" },
  { fill: "rgba(124, 58, 237, 0.16)", stroke: "#7c3aed" },
  { fill: "rgba(5, 150, 105, 0.16)", stroke: "#059669" },
  { fill: "rgba(217, 119, 6, 0.16)", stroke: "#d97706" },
  { fill: "rgba(220, 38, 38, 0.16)", stroke: "#dc2626" },
  { fill: "rgba(8, 145, 178, 0.16)", stroke: "#0891b2" },
];

withDefaults(
  defineProps<{
    title?: string;
    subtitle?: string;
    equipmentList: EquipmentProfile[];
    selectedEquipment: EquipmentProfile | null;
    selectedMaterial: MaterialProfile | null;
    boundTask: PackagingTask | null;
    isTaskLocked: boolean;
    hasLaserEpeWarning: boolean;
    isSelectedEquipmentCnc: boolean;
    exceedsEquipmentMaxThickness: boolean;
    artifactHeightMm: number;
    sheetThicknessMm: number;
    sheetLengthMm: number;
    sheetWidthMm: number;
    sheetMarginMm: number;
    sheetPartGapMm: number;
    allowNestingRotation: boolean;
    forcedNestingRotationDeg: number | null;
    layerPlan: LayerPlanResult | null;
    nestingBusy: boolean;
    canRunNesting: boolean;
    nestingError: string | null;
    nestingResult: NestingResult | null;
    activeNestedSheet: NestedSheetMm | null;
    exportingNestedDxf: boolean;
    lastNestedDxfResult: NestedDxfExportResult | null;
    persistRemnantNest: (result: NestingResult) => Promise<void>;
  }>(),
  {
    title: "6. 设备与整板排版（mm）",
    subtitle: "",
  }
);

const emit = defineEmits<{
  (e: "equipment-change", event: Event): void;
  (e: "update:sheetLengthMm", value: number): void;
  (e: "update:sheetWidthMm", value: number): void;
  (e: "update:sheetMarginMm", value: number): void;
  (e: "update:sheetPartGapMm", value: number): void;
  (e: "update:allowNestingRotation", value: boolean): void;
  (e: "schedule-auto-save"): void;
  (e: "apply-sheet-preset", payload: { lengthMm: number; widthMm: number }): void;
  (e: "fill-sheet-from-equipment"): void;
  (e: "run-nesting"): void;
  (e: "adopt-scheme", scheme: MaterialScheme): void;
  (e: "select-sheet", sheetIndex: number): void;
  (e: "export-nested-dxf"): void;
}>();

function nestedPartSvgPoints(part: NestedPartMm, sheetWidth: number): string {
  return part.placed_polyline_mm
    .map(([x, y]) => `${x.toFixed(2)},${(sheetWidth - y).toFixed(2)}`)
    .join(" ");
}

function partColorForLayer(layerIndex: number): { fill: string; stroke: string } {
  return NESTING_PART_COLORS[(Math.max(1, layerIndex) - 1) % NESTING_PART_COLORS.length];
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
        <span v-if="hasLaserEpeWarning" class="pill-err">激光+EPE警告</span>
        <span v-if="nestingBusy" class="pill-neutral">排版中…</span>
        <span
          v-else-if="nestingResult && nestingResult.collision_check.passed"
          class="pill-ok"
        >
          {{ nestingResult.sheet_count }} 板 · {{ nestingResult.overall_utilization_pct.toFixed(1) }}%
        </span>
        <span v-else-if="nestingResult" class="pill-warn">待调整</span>
        <span v-else class="pill-neutral">未排版</span>
      </div>
    </div>

    <div class="nesting-layout">
      <div class="nesting-config-col">
        <div class="layer-form-field">
          <label class="field-label" for="workshop-equipment-select">选用设备档案</label>
          <select
            id="workshop-equipment-select"
            class="select-input"
            data-testid="nesting-equipment-select"
            :value="selectedEquipment?.id ?? ''"
            :disabled="equipmentList.length === 0 || nestingBusy"
            @change="emit('equipment-change', $event)"
          >
            <option v-if="equipmentList.length === 0" value="">默认切割参数（设备库未配置）</option>
            <option
              v-for="eq in equipmentList"
              :key="eq.id"
              :value="eq.id"
              :disabled="eq.status === 'retired'"
            >
              {{ eq.name }} [{{ EQUIPMENT_TYPE_LABELS[eq.equipment_type] }} ·
              {{ EQUIPMENT_OUTPUT_LABELS[eq.output_format] }} ·
              {{ EQUIPMENT_STATUS_LABELS[eq.status] }}]
            </option>
          </select>
        </div>

        <div v-if="selectedEquipment" class="kv-grid">
          <div class="kv-item">
            <span class="kv-label">台面尺寸</span>
            <span class="kv-val">
              {{ selectedEquipment.bed_length_mm.toFixed(0) }} ×
              {{ selectedEquipment.bed_width_mm.toFixed(0) }} mm
            </span>
          </div>
          <div class="kv-item">
            <span class="kv-label">最大切厚 / 刀宽补偿</span>
            <span class="kv-val">
              {{ selectedEquipment.max_thickness_mm.toFixed(1) }} mm /
              {{ selectedEquipment.kerf_mm.toFixed(2) }} mm
            </span>
          </div>
        </div>

        <!-- Mandatory safety & craft warnings -->
        <div v-if="hasLaserEpeWarning" class="laser-epe-banner">
          <strong>【激光切割 EPE 安全警告】</strong>
          当前选用激光设备「{{ selectedEquipment?.name }}」切割 EPE 材料「{{
            selectedMaterial?.name
          }}」，热切割 EPE 易产生熔边变形、烟尘与起火风险，请改用振动刀或外协加工！
        </div>

        <div v-if="isSelectedEquipmentCnc" class="cnc-info-banner">
          <strong>【数控铣仅建档案】</strong>
          数控铣设备当前只维护档案及排版/作业单参考，不生成 CNC 刀路（G-code）。
        </div>

        <div v-if="exceedsEquipmentMaxThickness && selectedEquipment" class="unfinalized-banner">
          <strong>【超出最大切厚】</strong>
          当前板厚 {{ sheetThicknessMm }} mm 大于设备「{{ selectedEquipment.name }}」最大切厚
          {{ selectedEquipment.max_thickness_mm }} mm。
        </div>

        <div class="divider"></div>

        <!-- Sheet dimensions & spacing inputs (mm) -->
        <div class="spacing-grid">
          <div class="spacing-field">
            <label class="field-label" for="sheet-length-mm">板材长 (X)</label>
            <div class="unit-input unit-input-sm">
              <input
                id="sheet-length-mm"
                :value="sheetLengthMm"
                type="number"
                min="50"
                max="10000"
                step="10"
                :disabled="nestingBusy"
                @input="
                  emit('update:sheetLengthMm', Number(($event.target as HTMLInputElement).value));
                  emit('schedule-auto-save');
                "
                @change="emit('schedule-auto-save')"
              />
              <span class="unit-suffix">mm</span>
            </div>
          </div>

          <div class="spacing-field">
            <label class="field-label" for="sheet-width-mm">板材宽 (Y)</label>
            <div class="unit-input unit-input-sm">
              <input
                id="sheet-width-mm"
                :value="sheetWidthMm"
                type="number"
                min="50"
                max="10000"
                step="10"
                :disabled="nestingBusy"
                @input="
                  emit('update:sheetWidthMm', Number(($event.target as HTMLInputElement).value));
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
            type="button"
            class="chip-btn"
            :disabled="nestingBusy"
            @click="emit('apply-sheet-preset', { lengthMm: 2000, widthMm: 1200 })"
          >
            2000×1200 mm
          </button>
          <button
            type="button"
            class="chip-btn"
            :disabled="nestingBusy"
            @click="emit('apply-sheet-preset', { lengthMm: 1200, widthMm: 1000 })"
          >
            1200×1000 mm
          </button>
          <button
            type="button"
            class="chip-btn"
            :disabled="nestingBusy"
            @click="emit('apply-sheet-preset', { lengthMm: 600, widthMm: 400 })"
          >
            600×400 mm
          </button>
          <button
            v-if="selectedEquipment"
            type="button"
            class="chip-btn"
            :disabled="nestingBusy"
            @click="emit('fill-sheet-from-equipment')"
          >
            按设备台面填入
          </button>
        </div>

        <div class="spacing-grid">
          <div class="spacing-field">
            <label class="field-label" for="sheet-margin-mm">板材留边</label>
            <div class="unit-input unit-input-sm">
              <input
                id="sheet-margin-mm"
                :value="sheetMarginMm"
                type="number"
                min="0"
                max="200"
                step="1"
                :disabled="nestingBusy"
                @input="
                  emit('update:sheetMarginMm', Number(($event.target as HTMLInputElement).value));
                  emit('schedule-auto-save');
                "
                @change="emit('schedule-auto-save')"
              />
              <span class="unit-suffix">mm</span>
            </div>
          </div>

          <div class="spacing-field">
            <label class="field-label" for="sheet-gap-mm">件间间距</label>
            <div class="unit-input unit-input-sm">
              <input
                id="sheet-gap-mm"
                :value="sheetPartGapMm"
                type="number"
                min="0"
                max="200"
                step="1"
                :disabled="nestingBusy"
                @input="
                  emit('update:sheetPartGapMm', Number(($event.target as HTMLInputElement).value));
                  emit('schedule-auto-save');
                "
                @change="emit('schedule-auto-save')"
              />
              <span class="unit-suffix">mm</span>
            </div>
          </div>
        </div>

        <label class="checkbox-row">
          <input
            :checked="allowNestingRotation"
            type="checkbox"
            :disabled="nestingBusy"
            @change="emit('update:allowNestingRotation', ($event.target as HTMLInputElement).checked)"
          />
          <span>
            允许 90° 旋转排版（自动叠加刀宽补偿 +{{
              (selectedEquipment?.kerf_mm ?? 0).toFixed(2)
            }} mm）
          </span>
        </label>

        <ActionButton
          type="button"
          class="btn btn-full btn-primary"
          data-testid="run-nesting-btn"
          :loading="nestingBusy"
          :disabled="!canRunNesting"
          loading-text="正在排版并执行轮廓碰撞校验…"
          @click="emit('run-nesting')"
        >
          {{
            nestingResult
              ? "重新排版与碰撞校验"
              : "执行整板排版（包围盒 + 轮廓碰撞校验）"
          }}
        </ActionButton>

        <RulesAssistPanel
          mode="task"
          :disabled="isTaskLocked"
          :task-id="boundTask?.id ?? null"
          :cut-polyline="layerPlan?.layers[0]?.polyline_mm ?? []"
          :artifact-height-mm="Number(artifactHeightMm)"
          :thickness-specs-mm="selectedMaterial?.thickness_specs_mm ?? []"
          :current-thickness-mm="Number(sheetThicknessMm)"
          :sheet-length-mm="Number(sheetLengthMm)"
          :sheet-width-mm="Number(sheetWidthMm)"
          :margin-mm="Number(sheetMarginMm)"
          :part-gap-mm="Number(sheetPartGapMm)"
          :kerf-mm="selectedEquipment?.kerf_mm ?? 0"
          :unit-price-cny-m2="selectedMaterial?.unit_price_cny_m2 ?? null"
          :material-id="selectedMaterial?.id ?? null"
          :material-name="selectedMaterial?.name ?? ''"
          :max-thickness-mm="selectedEquipment?.max_thickness_mm ?? null"
          :allow-rotation="allowNestingRotation"
          :forced-rotation-deg="forcedNestingRotationDeg"
          :nesting-result="nestingResult"
          :layers="layerPlan?.layers ?? []"
          :source-batch-code="boundTask?.task_code ?? ''"
          :persist-nest-result="persistRemnantNest"
          @adopt="emit('adopt-scheme', $event)"
        />

        <div v-if="nestingError" class="alert-err">
          排版失败：{{ nestingError }}
        </div>
      </div>

      <!-- Nesting result readout, split alerts & interactive SVG sheet preview -->
      <div v-if="nestingResult" class="nesting-result-box">
        <div
          v-for="(msg, idx) in nestingResult.messages"
          :key="`nest-msg-${idx}`"
          :class="[
            'nesting-msg',
            nestingResult.has_unplaced
              ? 'nesting-msg-err'
              : nestingResult.split_required
                ? 'nesting-msg-warn'
                : 'nesting-msg-ok',
          ]"
        >
          {{ msg }}
        </div>

        <div class="kv-grid metric-kv-grid">
          <div class="kv-item">
            <span class="kv-label">板数 / 已排件数</span>
            <span class="kv-val kv-strong">
              {{ nestingResult.sheet_count }} 张板 · {{ nestingResult.placed_count }}/{{
                nestingResult.total_layers
              }}
              层
            </span>
          </div>
          <div class="kv-item">
            <span class="kv-label">材料利用率（净轮廓 / 包围盒）</span>
            <span class="kv-val kv-strong">
              {{ nestingResult.overall_utilization_pct.toFixed(2) }}% /
              {{ nestingResult.overall_bbox_utilization_pct.toFixed(2) }}%
            </span>
          </div>
          <div class="kv-item">
            <span class="kv-label">轮廓碰撞校验</span>
            <span
              :class="[
                'kv-val kv-strong',
                nestingResult.collision_check.passed ? 'text-ok' : 'text-err',
              ]"
            >
              {{
                nestingResult.collision_check.passed
                  ? "通过（0 重叠 · 0 越界）"
                  : `异常（重叠 ${nestingResult.collision_check.overlap_pair_count} / 越界 ${nestingResult.collision_check.out_of_bounds_count}）`
              }}
            </span>
          </div>
          <div class="kv-item">
            <span class="kv-label">实测最小轮廓间距</span>
            <span class="kv-val">
              {{
                nestingResult.collision_check.min_clearance_mm !== null
                  ? `${nestingResult.collision_check.min_clearance_mm.toFixed(2)} mm`
                  : "单件"
              }}
            </span>
          </div>
        </div>

        <!-- Sheet switcher when split into multiple sheets -->
        <div v-if="nestingResult.sheets.length > 1" class="sheet-tabs">
          <button
            v-for="sheet in nestingResult.sheets"
            :key="`sheet-tab-${sheet.sheet_index}`"
            type="button"
            :class="[
              'chip-btn',
              { active: activeNestedSheet?.sheet_index === sheet.sheet_index },
            ]"
            @click="emit('select-sheet', sheet.sheet_index)"
          >
            {{ sheet.sheet_code }}（{{ sheet.part_count }}件 · {{ sheet.utilization_pct.toFixed(1) }}%）
          </button>
        </div>

        <!-- Vector SVG Sheet Preview -->
        <div v-if="activeNestedSheet" class="sheet-preview-card">
          <div class="sheet-preview-meta">
            <span>
              {{ activeNestedSheet.sheet_code }} ·
              {{ activeNestedSheet.sheet_length_mm.toFixed(0) }} ×
              {{ activeNestedSheet.sheet_width_mm.toFixed(0) }} mm
            </span>
            <span>利用率 {{ activeNestedSheet.utilization_pct.toFixed(2) }}%</span>
          </div>

          <svg
            class="sheet-preview-svg"
            :viewBox="`0 0 ${activeNestedSheet.sheet_length_mm} ${activeNestedSheet.sheet_width_mm}`"
            preserveAspectRatio="xMidYMid meet"
          >
            <rect
              x="0"
              y="0"
              :width="activeNestedSheet.sheet_length_mm"
              :height="activeNestedSheet.sheet_width_mm"
              fill="#ffffff"
              stroke="#64748b"
              :stroke-width="Math.max(2, activeNestedSheet.sheet_length_mm * 0.004)"
            />
            <rect
              v-if="nestingResult.margin_mm > 0"
              :x="nestingResult.margin_mm"
              :y="nestingResult.margin_mm"
              :width="Math.max(0, activeNestedSheet.sheet_length_mm - 2 * nestingResult.margin_mm)"
              :height="Math.max(0, activeNestedSheet.sheet_width_mm - 2 * nestingResult.margin_mm)"
              fill="none"
              stroke="#cbd5e1"
              :stroke-width="Math.max(1, activeNestedSheet.sheet_length_mm * 0.002)"
              stroke-dasharray="10 6"
            />

            <g
              v-for="part in activeNestedSheet.parts"
              :key="`svg-part-${activeNestedSheet.sheet_index}-${part.layer_index}`"
            >
              <rect
                :x="part.bbox_mm.min_x_mm"
                :y="activeNestedSheet.sheet_width_mm - part.bbox_mm.max_y_mm"
                :width="part.placed_width_mm"
                :height="part.placed_height_mm"
                fill="none"
                stroke="#94a3b8"
                :stroke-width="Math.max(1, activeNestedSheet.sheet_length_mm * 0.0018)"
                stroke-dasharray="6 4"
              />
              <polygon
                :points="nestedPartSvgPoints(part, activeNestedSheet.sheet_width_mm)"
                :fill="partColorForLayer(part.layer_index).fill"
                :stroke="partColorForLayer(part.layer_index).stroke"
                :stroke-width="Math.max(1.5, activeNestedSheet.sheet_length_mm * 0.003)"
              />
              <text
                :x="part.bbox_mm.min_x_mm + part.placed_width_mm * 0.5"
                :y="activeNestedSheet.sheet_width_mm - (part.bbox_mm.min_y_mm + part.placed_height_mm * 0.5)"
                text-anchor="middle"
                dominant-baseline="middle"
                :font-size="Math.max(12, Math.min(40, Math.min(part.placed_width_mm, part.placed_height_mm) * 0.22))"
                font-weight="700"
                :fill="partColorForLayer(part.layer_index).stroke"
              >
                {{ part.layer_code }}{{ part.rotation_deg ? ` R${part.rotation_deg}°` : "" }}
              </text>
            </g>
          </svg>
        </div>

        <ActionButton
          v-if="nestingResult.sheets.length > 0 && !isSelectedEquipmentCnc"
          type="button"
          class="btn btn-full btn-subtle"
          data-testid="export-nested-dxf-btn"
          :loading="exportingNestedDxf"
          loading-text="正在导出排版 DXF…"
          @click="emit('export-nested-dxf')"
        >
          {{
            nestingResult.sheet_count > 1
              ? `导出整板排版 DXF（${nestingResult.sheet_count} 张板材）…`
              : "导出整板排版 DXF…"
          }}
        </ActionButton>

        <div v-if="lastNestedDxfResult" class="board-pdf-saved" data-testid="nested-dxf-saved">
          <div>已导出排版 DXF（{{ lastNestedDxfResult.sheet_count }} 张板）</div>
          <div class="board-pdf-path" :title="lastNestedDxfResult.primary_path">
            {{ lastNestedDxfResult.output_files.join("\n") }}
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

.nesting-layout {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.nesting-config-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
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

.kv-grid {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--bg-subtle);
  min-width: 0;
}

.metric-kv-grid {
  gap: 6px;
  padding: 9px 10px;
}

.kv-item {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  min-width: 0;
}

.kv-label {
  color: var(--text-secondary);
}

.kv-val {
  font-variant-numeric: tabular-nums;
  min-width: 0;
  word-break: break-word;
  text-align: right;
}

.kv-strong {
  font-weight: 600;
  color: var(--text-primary);
}

.text-ok {
  color: var(--ok);
}

.text-err {
  color: var(--err);
}

.laser-epe-banner {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  font-size: var(--text-xs);
  line-height: 1.5;
}

.cnc-info-banner {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  color: var(--info-strong);
  font-size: var(--text-xs);
  line-height: 1.5;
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

.divider {
  height: 1px;
  background: var(--border);
  margin: 2px 0;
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

.checkbox-row {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  cursor: pointer;
}

.nesting-result-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.nesting-msg {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  font-size: var(--text-xs);
  line-height: 1.45;
}

.nesting-msg-ok {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
}

.nesting-msg-warn {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
}

.nesting-msg-err {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
}

.sheet-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sheet-preview-card {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-app);
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.sheet-preview-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.sheet-preview-svg {
  width: 100%;
  max-height: 190px;
  display: block;
  background: var(--bg-surface);
  border-radius: var(--radius-xs);
}

.board-pdf-saved {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  font-size: var(--text-xs);
  color: var(--ok-strong);
}

.board-pdf-path {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--text-primary);
  word-break: break-all;
  user-select: all;
}
</style>
