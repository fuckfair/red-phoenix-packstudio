<script setup lang="ts">
import { ref } from "vue";
import {
  compareBatchSchemes,
  compareMaterialSchemes,
  consumeRemnants,
  detectRemnantRectangles,
  listRemnantStock,
  planNestingWithRemnants,
  registerRemnant,
  type DetectedRemnant,
  type LayerSliceMm,
  type MaterialScheme,
  type NestingResult,
  type RemnantStock,
  type SchemeComparison,
} from "../lib/tauri";

const props = defineProps<{
  mode: "task" | "batch";
  disabled?: boolean;
  taskId?: number | null;
  cutPolyline?: [number, number][];
  artifactHeightMm?: number;
  thicknessSpecsMm?: number[];
  currentThicknessMm?: number | null;
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  kerfMm?: number;
  unitPriceCnyM2?: number | null;
  materialId?: number | null;
  materialName?: string;
  maxThicknessMm?: number | null;
  allowRotation: boolean;
  forcedRotationDeg?: number | null;
  nestingResult?: unknown | null;
  layers?: LayerSliceMm[];
  sourceBatchCode?: string;
  taskIds?: number[];
  equipmentId?: number | null;
  persistNestResult?: (result: NestingResult) => Promise<void>;
}>();

const emit = defineEmits<{
  (e: "adopt", scheme: MaterialScheme): void;
}>();

const busy = ref(false);
const errorMessage = ref<string | null>(null);
const notice = ref<string | null>(null);
const comparison = ref<SchemeComparison | null>(null);
const detected = ref<DetectedRemnant[]>([]);
const inventory = ref<RemnantStock[]>([]);
const pendingRemnantIds = ref<number[]>([]);

function flattenNesting(result: unknown): unknown {
  if (!result || typeof result !== "object") return result;
  const record = result as { sheets?: unknown; groups?: Array<{ sheets?: unknown[] }> };
  if (Array.isArray(record.sheets)) return result;
  const sheets = (record.groups ?? []).flatMap((group) => group.sheets ?? []);
  return { ...(result as object), sheets };
}

async function runCompare(): Promise<void> {
  errorMessage.value = null;
  notice.value = null;
  busy.value = true;
  try {
    if (props.mode === "batch") {
      comparison.value = await compareBatchSchemes({
        taskIds: props.taskIds ?? [],
        sheetLengthMm: props.sheetLengthMm,
        sheetWidthMm: props.sheetWidthMm,
        marginMm: props.marginMm,
        partGapMm: props.partGapMm,
        allowRotation: props.allowRotation,
        equipmentId: props.equipmentId ?? null,
      });
    } else {
      const poly = props.cutPolyline ?? [];
      if (poly.length < 3) {
        throw new Error("请先生成分层切割轮廓，再试算省料方案。");
      }
      comparison.value = await compareMaterialSchemes({
        cutPolylineMm: poly,
        artifactHeightMm: props.artifactHeightMm ?? 0,
        thicknessSpecsMm: props.thicknessSpecsMm ?? [],
        currentThicknessMm: props.currentThicknessMm ?? 0,
        sheetLengthMm: props.sheetLengthMm,
        sheetWidthMm: props.sheetWidthMm,
        marginMm: props.marginMm,
        partGapMm: props.partGapMm,
        kerfMm: props.kerfMm ?? 0,
        unitPriceCnyM2: props.unitPriceCnyM2 ?? null,
        maxThicknessMm: props.maxThicknessMm ?? null,
        currentRotationMode: props.allowRotation ? "auto" : "fixed",
        currentRotationDeg: props.allowRotation ? null : props.forcedRotationDeg ?? 0,
      });
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

function adopt(scheme: MaterialScheme): void {
  if (!scheme.feasible || props.disabled) return;
  emit("adopt", scheme);
}

async function refreshInventory(): Promise<void> {
  inventory.value = await listRemnantStock("available");
}

async function detectRemnants(): Promise<void> {
  if (!props.nestingResult) {
    errorMessage.value = "请先完成排版，再登记余料。";
    return;
  }
  errorMessage.value = null;
  busy.value = true;
  try {
    const found = await detectRemnantRectangles({
      nestingResult: flattenNesting(props.nestingResult),
      materialId: props.materialId ?? null,
      materialName: props.materialName ?? "",
      thicknessMm: props.currentThicknessMm ?? null,
      sourceBatchCode: props.sourceBatchCode ?? "",
      sourceTaskId: props.taskId ?? null,
    });
    detected.value = found.remnants ?? [];
    await refreshInventory();
    notice.value =
      detected.value.length > 0
        ? `检出 ${detected.value.length} 块宽高都不少于阈值的余料，可登记。规则引擎不改图纸。`
        : "没有宽高都达到余料阈值的整块余料。";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

async function registerDetected(): Promise<void> {
  if (detected.value.length === 0) return;
  busy.value = true;
  errorMessage.value = null;
  try {
    for (const item of detected.value) {
      await registerRemnant({
        material_id: item.material_id,
        material_name: item.material_name || props.materialName || "",
        thickness_mm: item.thickness_mm ?? props.currentThicknessMm ?? 0,
        length_mm: item.length_mm,
        width_mm: item.width_mm,
        source_batch_code: item.source_batch_code || props.sourceBatchCode || "",
        source_task_id: item.source_task_id ?? props.taskId ?? null,
        source_sheet_index: item.source_sheet_index ?? null,
        notes: "",
      });
    }
    await refreshInventory();
    notice.value = "余料已登记。相同来源和尺寸不会重复入库。下次排版可优先使用。";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

async function nestWithRemnants(): Promise<void> {
  const layers = props.layers ?? [];
  if (layers.length === 0 || !props.persistNestResult) {
    errorMessage.value = "余料优先排版在已有分层的单任务上执行。";
    return;
  }
  busy.value = true;
  errorMessage.value = null;
  try {
    const planned = await planNestingWithRemnants({
      layers,
      sheetLengthMm: props.sheetLengthMm,
      sheetWidthMm: props.sheetWidthMm,
      marginMm: props.marginMm,
      partGapMm: props.partGapMm,
      kerfMm: props.kerfMm ?? 0,
      allowRotation: props.allowRotation,
      forcedRotationDeg: props.allowRotation ? null : props.forcedRotationDeg ?? 0,
      requiredThicknessMm: props.currentThicknessMm ?? null,
      materialId: props.materialId ?? null,
    });
    pendingRemnantIds.value = planned.used_remnant_ids ?? [];
    if (pendingRemnantIds.value.length === 0) {
      notice.value = planned.messages?.[0] ?? "没有能排下零件的可用余料。";
      return;
    }
    await props.persistNestResult(planned);
    await consumeRemnants({
      remnantIds: pendingRemnantIds.value,
      consumedByTaskId: props.taskId ?? null,
      consumedByBatchCode: props.sourceBatchCode ?? "",
    });
    pendingRemnantIds.value = [];
    await refreshInventory();
    notice.value = "已按余料板排版并销账。切割轮廓没有被改写。";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

function money(value: number | null): string {
  return value === null || value === undefined ? "未定价" : `¥${value.toFixed(2)}`;
}
</script>

<template>
  <section class="rules-panel">
    <header>
      <h3>省料规则</h3>
      <p>
        试算只给建议，不改图纸。采纳后按现有板厚、板材和旋转参数保存并重算。试算重复当前切割轮廓，便于手算核对。
      </p>
    </header>
    <div class="rules-actions">
      <button type="button" :disabled="disabled || busy" @click="runCompare">
        {{ busy ? "试算中…" : "试算省料方案" }}
      </button>
      <button type="button" :disabled="disabled || busy || !nestingResult" @click="detectRemnants">
        检出余料
      </button>
      <button type="button" :disabled="disabled || busy || detected.length === 0" @click="registerDetected">
        登记余料
      </button>
      <button
        v-if="mode === 'task'"
        type="button"
        :disabled="disabled || busy || !layers?.length"
        @click="nestWithRemnants"
      >
        用余料排版并销账
      </button>
    </div>
    <p v-if="comparison" class="rules-reason">{{ comparison.recommendation_reason }}</p>
    <div v-if="comparison" class="scheme-table">
      <div
        v-for="scheme in comparison.schemes"
        :key="scheme.scheme_id"
        :class="['scheme-row', { recommended: scheme.is_recommended, current: scheme.is_current }]"
      >
        <div class="scheme-head">
          <strong>{{ scheme.stack_label }}</strong>
          <span>{{ scheme.rotation_label }} · {{ scheme.sheet_label }}</span>
          <span v-if="scheme.is_current" class="scheme-tag">当前</span>
          <span v-if="scheme.is_recommended" class="scheme-tag is-rec">推荐</span>
        </div>
        <div class="scheme-metrics">
          <span>{{ scheme.feasible ? `${scheme.sheet_count} 张` : `不可行 · 未排入 ${scheme.unplaced_count}` }}</span>
          <span>利用率 {{ scheme.utilization_pct.toFixed(2) }}%</span>
          <span>耗材 {{ scheme.consumable_area_m2.toFixed(4) }} ㎡</span>
          <span>{{ money(scheme.material_cost_cny) }}</span>
        </div>
        <p class="formula">{{ scheme.formula }}</p>
        <button type="button" :disabled="!scheme.feasible || disabled || scheme.is_current" @click="adopt(scheme)">
          {{ scheme.is_current ? "保持当前方案" : "采纳此方案" }}
        </button>
      </div>
    </div>
    <ul v-if="detected.length" class="remnant-list">
      <li v-for="(item, index) in detected" :key="`${item.length_mm}-${item.width_mm}-${index}`">
        {{ item.length_mm }} × {{ item.width_mm }} mm · {{ item.thickness_mm ?? currentThicknessMm }} mm
      </li>
    </ul>
    <p v-if="inventory.length" class="inventory-note">可用余料 {{ inventory.length }} 块。</p>
    <p v-if="notice" class="ok">{{ notice }}</p>
    <p v-if="errorMessage" class="err">{{ errorMessage }}</p>
  </section>
</template>

<style scoped>
.rules-panel {
  margin-top: 14px;
  padding: 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-subtle);
}
.rules-panel h3 {
  margin: 0 0 var(--space-2);
  font-size: var(--text-md);
}
.rules-panel header p,
.formula,
.inventory-note {
  margin: 0;
  color: var(--text-secondary);
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
}
.rules-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-btn-gap);
  margin: var(--space-text-to-actions) 0 var(--space-3);
}
.rules-actions button,
.scheme-row button {
  border: 1px solid var(--border);
  background: var(--bg-surface);
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 6px 12px;
  font: inherit;
  font-size: var(--text-base);
  cursor: pointer;
}
.rules-actions button:disabled,
.scheme-row button:disabled {
  opacity: 0.55;
  cursor: default;
}
.rules-reason {
  margin: 0 0 8px;
}
.scheme-table {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.scheme-row {
  background: var(--bg-surface);
  border-radius: 8px;
  padding: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.scheme-row.recommended {
  outline: 1px solid var(--ok);
}
.scheme-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}
.scheme-tag {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
}
.scheme-tag.is-rec {
  background: var(--ok-soft);
  color: var(--ok);
}
.scheme-metrics {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
}
.remnant-list {
  margin: 8px 0 0;
  padding-left: 18px;
}
.ok {
  color: var(--ok);
}
.err {
  color: var(--err);
}
</style>
