<script setup lang="ts">
import { onMounted, ref } from "vue";
import { getRulesThresholds, saveRulesThresholds, type RulesThresholds } from "../lib/tauri";

const form = ref<RulesThresholds | null>(null);
const sheetText = ref("");
const commonText = ref("");
const errorMessage = ref<string | null>(null);
const notice = ref<string | null>(null);
const busy = ref(false);

function specsToText(specs: [number, number][]): string {
  return specs.map(([length, width]) => `${length}x${width}`).join(", ");
}

function parseSpecs(text: string): [number, number][] {
  const specs: [number, number][] = [];
  for (const part of text.split(/[,，;\n]+/)) {
    const token = part.trim();
    if (!token) continue;
    const match = token.match(/^(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)$/);
    if (!match) {
      throw new Error(`板材规格「${token}」无法识别，请写成 2000x1200。`);
    }
    specs.push([Number(match[1]), Number(match[2])]);
  }
  if (specs.length === 0) {
    throw new Error("至少填写一种板材规格。");
  }
  return specs;
}

async function load(): Promise<void> {
  errorMessage.value = null;
  const loaded = await getRulesThresholds();
  form.value = loaded;
  sheetText.value = specsToText(loaded.sheet_specs_mm);
  commonText.value =
    loaded.common_edge_gap_mm === null || loaded.common_edge_gap_mm === undefined
      ? ""
      : String(loaded.common_edge_gap_mm);
}

async function save(): Promise<void> {
  if (!form.value || busy.value) return;
  busy.value = true;
  errorMessage.value = null;
  notice.value = null;
  try {
    const common = commonText.value.trim();
    const saved = await saveRulesThresholds({
      ...form.value,
      common_edge_gap_mm: common === "" ? null : Number(common),
      sheet_specs_mm: parseSpecs(sheetText.value),
    });
    form.value = saved;
    sheetText.value = specsToText(saved.sheet_specs_mm);
    notice.value = "规则阈值已保存。后续检查和余料检出按新阈值执行。";
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    busy.value = false;
  }
}

onMounted(() => {
  void load().catch((err) => {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  });
});
</script>

<template>
  <section class="card">
    <div class="card-head">
      <div>
        <h3>省料与合理性阈值</h3>
        <p class="card-sub">长度单位为毫米。留空的共边间距表示使用设备刀宽补偿。</p>
      </div>
    </div>
    <div v-if="form" class="form-stack">
      <label class="field">
        <span class="field-label">间隙过小（红色，小于此值阻断）</span>
        <input v-model.number="form.gap_min_mm" type="number" min="0" step="0.5" />
      </label>
      <label class="field">
        <span class="field-label">间隙过大（黄色，大于此值需确认）</span>
        <input v-model.number="form.gap_max_mm" type="number" min="0" step="0.5" />
      </label>
      <label class="field">
        <span class="field-label">余料最小边长</span>
        <input v-model.number="form.remnant_min_mm" type="number" min="1" step="1" />
      </label>
      <label class="field">
        <span class="field-label">分层总高与器物高度允差</span>
        <input v-model.number="form.height_mismatch_tolerance_mm" type="number" min="0" step="0.1" />
      </label>
      <label class="field">
        <span class="field-label">共边间距阈值（留空 = 刀宽补偿）</span>
        <input v-model="commonText" type="text" placeholder="留空" />
      </label>
      <label class="field">
        <span class="field-label">试算板材规格</span>
        <input v-model="sheetText" type="text" placeholder="2000x1200, 1200x1000, 600x400" />
      </label>
      <button type="button" class="btn" :disabled="busy" @click="save">
        {{ busy ? "保存中…" : "保存阈值" }}
      </button>
    </div>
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
  margin-bottom: 16px;
}
.card-head h3 {
  margin: 0;
  font-size: var(--text-md);
}
.card-sub {
  margin: var(--space-1) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}
.field-label {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}
.form-stack {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-3);
  margin-top: var(--space-text-to-actions);
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.field input {
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 7px 10px;
  min-height: 36px;
  background: var(--bg-input);
  color: var(--text-primary);
  font: inherit;
}
.btn {
  justify-self: start;
  align-self: end;
  border: none;
  background: var(--accent);
  color: var(--text-on-accent);
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 14px;
  font: inherit;
  font-weight: 600;
  cursor: pointer;
}
.btn:hover:not(:disabled) {
  background: var(--accent-hover);
}
.banner {
  margin: 10px 0 0;
  border-radius: 8px;
  padding: 8px 10px;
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
