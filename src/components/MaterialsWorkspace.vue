<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import {
  createMaterial,
  deleteMaterial,
  listMaterials,
  updateMaterial,
  type MaterialInput,
  type MaterialProfile,
  type MaterialStatus,
  type MaterialType,
} from "../lib/tauri";

const emit = defineEmits<{
  (e: "db-updated"): void;
}>();

const TYPE_LABELS: Record<MaterialType, string> = {
  surface: "表面",
  cushion: "缓冲",
  barrier: "阻隔",
  case: "箱体",
};

const STATUS_LABELS: Record<MaterialStatus, string> = {
  active: "在用",
  draft: "未定版",
  retired: "停用",
};

const materials = ref<MaterialProfile[]>([]);
const loading = ref<boolean>(false);
const saving = ref<boolean>(false);
const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);

// Filters
const searchKeyword = ref<string>("");
const filterType = ref<"all" | MaterialType>("all");
const filterStatus = ref<"all" | MaterialStatus>("all");

// Active selection / editor state (null id means creating a new profile)
const editingId = ref<number | null>(null);
const isCreatingNew = ref<boolean>(false);
const confirmDeleteId = ref<number | null>(null);

// Form fields (numeric inputs in Vue 3 v-model may hold number, string, or null)
const formName = ref<string>("");
const formType = ref<MaterialType>("cushion");
const formGrade = ref<string>("");
const formSupplier = ref<string>("");
const formDensity = ref<string | number | null>("");
const formThicknessText = ref<string>("10, 20, 30, 50");
const formPh = ref<string | number | null>("");
const formReportNo = ref<string>("");
const formReportValidUntil = ref<string>("");
const formStatus = ref<MaterialStatus>("draft");
const formUnitPrice = ref<string | number | null>("");

function toTrimmedString(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value).trim();
}

const filteredMaterials = computed<MaterialProfile[]>(() => {
  const kw = toTrimmedString(searchKeyword.value).toLowerCase();
  return materials.value.filter((item) => {
    if (filterType.value !== "all" && item.material_type !== filterType.value) {
      return false;
    }
    if (filterStatus.value !== "all" && item.status !== filterStatus.value) {
      return false;
    }
    if (!kw) return true;
    const haystack = [
      item.name,
      item.grade,
      item.supplier,
      item.test_report_no,
      TYPE_LABELS[item.material_type],
      STATUS_LABELS[item.status],
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(kw);
  });
});

const parsedThicknessSpecs = computed<number[]>(() => {
  const tokens = toTrimmedString(formThicknessText.value)
    .split(/[,，/\s;；]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const nums: number[] = [];
  for (const tok of tokens) {
    const cleaned = tok.replace(/mm$/i, "");
    const val = Number(cleaned);
    if (Number.isFinite(val) && val > 0) {
      const rounded = Math.round(val * 1000) / 1000;
      if (!nums.some((existing) => Math.abs(existing - rounded) < 1e-6)) {
        nums.push(rounded);
      }
    }
  }
  return nums.sort((a, b) => a - b);
});

const activeMaterial = computed<MaterialProfile | null>(() => {
  if (editingId.value === null) return null;
  return materials.value.find((m) => m.id === editingId.value) ?? null;
});

function formatThicknessList(specs: number[]): string {
  if (!specs.length) return "—";
  return `${specs.join(" / ")} mm`;
}

function isReportExpired(validUntil: string | null | undefined): boolean {
  const trimmed = toTrimmedString(validUntil);
  if (!trimmed) return false;
  const parsed = Date.parse(trimmed);
  if (Number.isNaN(parsed)) return false;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return parsed < today.getTime();
}

function populateFormFromMaterial(mat: MaterialProfile): void {
  isCreatingNew.value = false;
  editingId.value = mat.id;
  confirmDeleteId.value = null;
  formName.value = mat.name ?? "";
  formType.value = mat.material_type;
  formGrade.value = mat.grade ?? "";
  formSupplier.value = mat.supplier ?? "";
  formDensity.value = mat.density_kg_m3 !== null ? mat.density_kg_m3 : "";
  formThicknessText.value = mat.thickness_specs_mm.join(", ");
  formPh.value = mat.ph_value !== null ? mat.ph_value : "";
  formReportNo.value = mat.test_report_no ?? "";
  formReportValidUntil.value = mat.test_report_valid_until ?? "";
  formStatus.value = mat.status;
  formUnitPrice.value = mat.unit_price_cny_m2 !== null ? mat.unit_price_cny_m2 : "";
  errorMessage.value = null;
  noticeMessage.value = null;
}

function startCreateNew(): void {
  isCreatingNew.value = true;
  editingId.value = null;
  confirmDeleteId.value = null;
  formName.value = "";
  formType.value = "cushion";
  formGrade.value = "";
  formSupplier.value = "";
  formDensity.value = "";
  formThicknessText.value = "10, 20, 30, 50";
  formPh.value = "7.0";
  formReportNo.value = "";
  formReportValidUntil.value = "";
  formStatus.value = "draft";
  formUnitPrice.value = "";
  errorMessage.value = null;
  noticeMessage.value = null;
}

function applyThicknessPreset(preset: string): void {
  formThicknessText.value = preset;
}

function buildPayload(): MaterialInput {
  const name = toTrimmedString(formName.value);
  if (!name) {
    throw new Error("请填写材料名称。");
  }
  const specs = parsedThicknessSpecs.value;
  if (specs.length === 0) {
    throw new Error("请至少填写一个大于 0 的板厚规格（mm），例如：10, 20, 30, 50。");
  }

  const densityRaw = toTrimmedString(formDensity.value);
  if (!densityRaw) {
    throw new Error("密度不能为空，请填写大于 0 的数值（kg/m³）。");
  }
  const density = Number(densityRaw);
  if (!Number.isFinite(density) || density <= 0) {
    throw new Error("密度必须为大于 0 的数值（kg/m³）。");
  }

  let ph: number | null = null;
  const phRaw = toTrimmedString(formPh.value);
  if (phRaw !== "") {
    const parsed = Number(phRaw);
    if (!Number.isFinite(parsed) || parsed < 0 || parsed > 14) {
      throw new Error("pH 值必须在 0 到 14 之间。");
    }
    ph = parsed;
  }

  let unitPrice: number | null = null;
  const priceRaw = toTrimmedString(formUnitPrice.value);
  if (priceRaw !== "") {
    const parsedPrice = Number(priceRaw);
    if (!Number.isFinite(parsedPrice) || parsedPrice < 0) {
      throw new Error("材料单价必须为大于等于 0 的数值（元/㎡）。");
    }
    unitPrice = Math.round(parsedPrice * 100) / 100;
  }

  return {
    name,
    material_type: formType.value,
    grade: toTrimmedString(formGrade.value),
    supplier: toTrimmedString(formSupplier.value),
    density_kg_m3: density,
    thickness_specs_mm: specs,
    ph_value: ph,
    test_report_no: toTrimmedString(formReportNo.value),
    test_report_valid_until: toTrimmedString(formReportValidUntil.value),
    status: formStatus.value,
    unit_price_cny_m2: unitPrice,
  };
}

async function loadMaterials(preserveSelectionId?: number | null): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  try {
    const list = await listMaterials();
    materials.value = list;
    const targetId = preserveSelectionId ?? editingId.value;
    if (targetId !== null) {
      const found = list.find((item) => item.id === targetId);
      if (found) {
        populateFormFromMaterial(found);
        return;
      }
    }
    if (list.length > 0 && !isCreatingNew.value) {
      populateFormFromMaterial(list[0]);
    } else if (list.length === 0) {
      startCreateNew();
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

async function handleSave(): Promise<void> {
  if (saving.value) return;
  errorMessage.value = null;
  noticeMessage.value = null;

  let payload: MaterialInput;
  try {
    payload = buildPayload();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
    return;
  }

  saving.value = true;
  try {
    let saved: MaterialProfile;
    let successMessage: string;
    if (isCreatingNew.value || editingId.value === null) {
      saved = await createMaterial(payload);
      successMessage = `已新增材料档案「${saved.name}」。`;
    } else {
      saved = await updateMaterial(editingId.value, payload);
      successMessage = `已保存材料档案「${saved.name}」。`;
    }
    await loadMaterials(saved.id);
    noticeMessage.value = successMessage;
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    saving.value = false;
  }
}

async function handleDeleteConfirmed(id: number): Promise<void> {
  if (saving.value) return;
  saving.value = true;
  errorMessage.value = null;
  noticeMessage.value = null;
  try {
    const target = materials.value.find((m) => m.id === id);
    await deleteMaterial(id);
    confirmDeleteId.value = null;
    editingId.value = null;
    isCreatingNew.value = false;
    await loadMaterials(null);
    noticeMessage.value = target ? `已删除材料档案「${target.name}」。` : "已删除材料档案。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  void loadMaterials();
});
</script>

<template>
  <div class="materials-layout">
    <!-- Left column: Material profiles list & filters -->
    <section class="list-column">
      <div class="toolbar">
        <div class="toolbar-title-group">
          <h2 class="section-title">材料档案库（单位：mm）</h2>
          <span class="count-pill">{{ materials.length }} 条档案</span>
        </div>

        <div class="toolbar-actions">
          <input
            v-model="searchKeyword"
            type="text"
            class="search-input"
            placeholder="搜索名称 / 牌号 / 供应商 / 报告号…"
            aria-label="搜索材料档案"
          />

          <select v-model="filterType" class="filter-select" aria-label="按类型筛选">
            <option value="all">全部类型</option>
            <option value="surface">表面</option>
            <option value="cushion">缓冲</option>
            <option value="barrier">阻隔</option>
            <option value="case">箱体</option>
          </select>

          <select v-model="filterStatus" class="filter-select" aria-label="按状态筛选">
            <option value="all">全部状态</option>
            <option value="active">在用</option>
            <option value="draft">未定版</option>
            <option value="retired">停用</option>
          </select>

          <button type="button" class="btn btn-primary" @click="startCreateNew">
            + 新建材料档案
          </button>
        </div>
      </div>

      <div class="table-wrap">
        <div v-if="loading && materials.length === 0" class="empty-state">
          正在加载材料档案…
        </div>
        <div v-else-if="filteredMaterials.length === 0" class="empty-state">
          当前筛选条件下暂无材料档案。
        </div>
        <table v-else class="mat-table">
          <thead>
            <tr>
              <th>名称 / 牌号</th>
              <th>类型</th>
              <th>供应商</th>
              <th>密度 (kg/m³)</th>
              <th>单价 (元/㎡)</th>
              <th>板厚规格 (mm)</th>
              <th>pH</th>
              <th>检测报告与有效期</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="item in filteredMaterials"
              :key="item.id"
              :class="{
                'is-selected': !isCreatingNew && editingId === item.id,
                'is-draft-row': item.status === 'draft',
              }"
              @click="populateFormFromMaterial(item)"
            >
              <td>
                <div class="cell-name">
                  <span>{{ item.name }}</span>
                  <span v-if="item.status === 'draft'" class="inline-warn-tag">材料未定版</span>
                </div>
                <div class="cell-sub">{{ item.grade || "未填牌号" }}</div>
              </td>
              <td>
                <span class="type-pill">{{ TYPE_LABELS[item.material_type] }}</span>
              </td>
              <td>{{ item.supplier || "—" }}</td>
              <td class="num-cell">
                {{ item.density_kg_m3 !== null ? item.density_kg_m3.toFixed(1) : "—" }}
              </td>
              <td class="num-cell">
                {{
                  item.unit_price_cny_m2 !== null
                    ? `¥${item.unit_price_cny_m2.toFixed(2)}`
                    : "未设置"
                }}
              </td>
              <td>
                <div class="spec-chips">
                  <span
                    v-for="thick in item.thickness_specs_mm"
                    :key="`${item.id}-${thick}`"
                    class="spec-chip"
                  >
                    {{ thick }}mm
                  </span>
                </div>
              </td>
              <td class="num-cell">
                {{ item.ph_value !== null ? item.ph_value.toFixed(1) : "—" }}
              </td>
              <td>
                <div class="cell-report">{{ item.test_report_no || "未录入报告编号" }}</div>
                <div
                  class="cell-sub"
                  :class="{ 'text-err': isReportExpired(item.test_report_valid_until) }"
                >
                  {{
                    item.test_report_valid_until
                      ? `有效期至 ${item.test_report_valid_until}${
                          isReportExpired(item.test_report_valid_until) ? "（已过期）" : ""
                        }`
                      : "未填有效期"
                  }}
                </div>
              </td>
              <td>
                <span :class="['status-pill', `status-${item.status}`]">
                  {{ STATUS_LABELS[item.status] }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Right column: Resizable & collapsible Create / Edit material profile form -->
    <ResizableRightPane
      storage-key="materials"
      title="材料档案编辑"
      :default-width="420"
      :min-width="320"
      :max-width="720"
    >
      <div class="editor-header">
        <div>
          <h3 class="editor-title">
            {{ isCreatingNew ? "新建材料档案" : `编辑材料档案 #${editingId ?? ""}` }}
          </h3>
          <p class="editor-sub">本地 SQLite 持久化存储 · 板厚规格统一以 mm 为单位</p>
        </div>
        <span :class="['status-pill', `status-${formStatus}`]">
          {{ STATUS_LABELS[formStatus] }}
        </span>
      </div>

      <div v-if="formStatus === 'draft'" class="draft-banner">
        <strong>提示（材料未定版）：</strong>
        选用「未定版」材料生成分层方案时，界面与导出 DXF 图纸将自动附带「材料未定版」警示标记。
      </div>

      <div v-if="errorMessage" class="alert-err">{{ errorMessage }}</div>
      <div v-if="noticeMessage" class="alert-ok">{{ noticeMessage }}</div>

      <form class="editor-form" novalidate @submit.prevent="handleSave">
        <div class="form-field">
          <label class="field-label" for="mat-name">名称 *</label>
          <input
            id="mat-name"
            v-model="formName"
            type="text"
            class="text-input"
            placeholder="例如 EPE-DEFAULT / 无酸聚乙烯缓冲板"
            required
          />
        </div>

        <div class="form-grid-2">
          <div class="form-field">
            <label class="field-label" for="mat-type">类型 *</label>
            <select id="mat-type" v-model="formType" class="text-input">
              <option value="surface">表面</option>
              <option value="cushion">缓冲</option>
              <option value="barrier">阻隔</option>
              <option value="case">箱体</option>
            </select>
          </div>

          <div class="form-field">
            <label class="field-label" for="mat-status">状态 *</label>
            <select id="mat-status" v-model="formStatus" class="text-input">
              <option value="active">在用</option>
              <option value="draft">未定版</option>
              <option value="retired">停用</option>
            </select>
          </div>
        </div>

        <div class="form-grid-2">
          <div class="form-field">
            <label class="field-label" for="mat-grade">牌号</label>
            <input
              id="mat-grade"
              v-model="formGrade"
              type="text"
              class="text-input"
              placeholder="例如 EPE-DEFAULT / ETH-220"
            />
          </div>

          <div class="form-field">
            <label class="field-label" for="mat-supplier">供应商</label>
            <input
              id="mat-supplier"
              v-model="formSupplier"
              type="text"
              class="text-input"
              placeholder="供应商名称"
            />
          </div>
        </div>

        <div class="form-grid-2">
          <div class="form-field">
            <label class="field-label" for="mat-density">密度 (kg/m³) *</label>
            <input
              id="mat-density"
              v-model="formDensity"
              type="number"
              min="0.1"
              step="any"
              class="text-input"
              placeholder="例如 25.0"
            />
          </div>

          <div class="form-field">
            <label class="field-label" for="mat-ph">pH 值 (0–14)</label>
            <input
              id="mat-ph"
              v-model="formPh"
              type="number"
              min="0"
              max="14"
              step="any"
              class="text-input"
              placeholder="例如 7.0"
            />
          </div>
        </div>

        <div class="form-field">
          <label class="field-label" for="mat-unit-price">材料单价 (元/㎡)</label>
          <input
            id="mat-unit-price"
            v-model="formUnitPrice"
            type="number"
            min="0"
            step="0.01"
            class="text-input"
            placeholder="例如 45.00（用于多任务拼板耗材成本核算，仅计材料费）"
          />
        </div>

        <div class="form-field">
          <label class="field-label" for="mat-thickness">板厚规格（mm，逗号或空格分隔）*</label>
          <input
            id="mat-thickness"
            v-model="formThicknessText"
            type="text"
            class="text-input"
            placeholder="例如 10, 20, 30, 50"
            required
          />
          <div class="preset-row">
            <button
              type="button"
              class="chip-btn"
              @click="applyThicknessPreset('10, 20, 30, 50')"
            >
              标准 EPE (10/20/30/50mm)
            </button>
            <button
              type="button"
              class="chip-btn"
              @click="applyThicknessPreset('5, 10, 15, 20')"
            >
              薄板 (5/10/15/20mm)
            </button>
          </div>
          <div class="parsed-preview">
            解析规格：
            <strong v-if="parsedThicknessSpecs.length > 0">
              {{ formatThicknessList(parsedThicknessSpecs) }}
            </strong>
            <span v-else class="text-err">请至少输入一个有效正数（mm）</span>
          </div>
        </div>

        <div class="form-grid-2">
          <div class="form-field">
            <label class="field-label" for="mat-report-no">检测报告编号</label>
            <input
              id="mat-report-no"
              v-model="formReportNo"
              type="text"
              class="text-input"
              placeholder="如 Oddy / PAT 编号"
            />
          </div>

          <div class="form-field">
            <label class="field-label" for="mat-report-date">检测报告有效期</label>
            <input
              id="mat-report-date"
              v-model="formReportValidUntil"
              type="date"
              class="text-input"
            />
          </div>
        </div>

        <div class="form-actions">
          <button type="submit" class="btn btn-primary btn-grow" :disabled="saving">
            {{ saving ? "保存中…" : isCreatingNew ? "创建材料档案" : "保存修改" }}
          </button>

          <button
            v-if="isCreatingNew && materials.length > 0"
            type="button"
            class="btn btn-subtle"
            :disabled="saving"
            @click="populateFormFromMaterial(materials[0])"
          >
            取消
          </button>
        </div>

        <!-- Inline delete confirmation for existing material -->
        <div v-if="!isCreatingNew && activeMaterial" class="danger-zone">
          <template v-if="confirmDeleteId === activeMaterial.id">
            <span class="danger-text">确认删除「{{ activeMaterial.name }}」？此操作不可撤销。</span>
            <div class="danger-btns">
              <button
                type="button"
                class="btn btn-danger"
                :disabled="saving"
                @click="handleDeleteConfirmed(activeMaterial.id)"
              >
                确认删除
              </button>
              <button
                type="button"
                class="btn btn-subtle"
                :disabled="saving"
                @click="confirmDeleteId = null"
              >
                取消
              </button>
            </div>
          </template>
          <template v-else>
            <span class="meta-time">更新于 {{ activeMaterial.updated_at }}</span>
            <button
              type="button"
              class="btn btn-subtle btn-danger-text"
              :disabled="saving"
              @click="confirmDeleteId = activeMaterial.id"
            >
              删除档案
            </button>
          </template>
        </div>
      </form>
    </ResizableRightPane>
  </div>
</template>

<style scoped>
.materials-layout {
  display: flex;
  flex: 1;
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  min-height: 0;
  margin: 0 auto;
  overflow: hidden;
  background: var(--bg-app);
}

.list-column {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-app);
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 18px;
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border);
}

.toolbar-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
}

.section-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 700;
}

.count-pill {
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: 12px;
  font-weight: 500;
}

.toolbar-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.search-input,
.filter-select {
  height: 36px;
  padding: 0 11px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-base);
}

.search-input {
  width: 220px;
}

.table-wrap {
  flex: 1;
  overflow: auto;
  padding: 14px 18px;
}

.empty-state {
  padding: 48px 20px;
  text-align: center;
  color: var(--text-secondary);
  background: var(--bg-surface);
  border: 1px dashed var(--border);
  border-radius: 10px;
  font-size: 13px;
}

.mat-table {
  width: 100%;
  min-width: 1194px;
  table-layout: fixed;
  border-collapse: collapse;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  font-size: var(--text-base);
}

/* 固定列宽只防止宽屏拉伸，min-width 等于各列宽度之和，窄屏横向滚动不挤压内容 */
.mat-table th:nth-child(1) { width: 220px; }
.mat-table th:nth-child(2) { width: 88px; }
.mat-table th:nth-child(3) { width: 176px; }
.mat-table th:nth-child(4) { width: 104px; }
.mat-table th:nth-child(5) { width: 104px; }
.mat-table th:nth-child(6) { width: 160px; }
.mat-table th:nth-child(7) { width: 64px; }
.mat-table th:nth-child(8) { width: 190px; }
.mat-table th:nth-child(9) { width: 88px; }
.mat-table td { overflow-wrap: break-word; word-break: normal; }

.mat-table th {
  text-align: left;
  padding: 11px 12px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  font-weight: 600;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}

.mat-table td {
  padding: 11px 12px;
  border-bottom: 1px solid var(--border);
  vertical-align: middle;
}

.mat-table tbody tr {
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.mat-table tbody tr:hover {
  background: var(--bg-app);
}

.mat-table tbody tr.is-selected {
  background: var(--accent-soft);
}

.mat-table tbody tr.is-draft-row:not(.is-selected) {
  background: var(--warn-soft);
}

.cell-name {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-weight: 600;
  color: var(--text-primary);
}

.cell-sub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--text-secondary);
}

.cell-report {
  font-weight: 500;
}

.num-cell {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.type-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 3px 8px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  font-size: var(--text-xs);
  font-weight: 500;
  line-height: 1.2;
  white-space: nowrap;
}

.spec-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.spec-chip {
  padding: 2px 7px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
  font-size: var(--text-xs);
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.inline-warn-tag {
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
  font-size: 10px;
  font-weight: 600;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 3px 8px;
  border-radius: var(--radius-xs);
  font-size: var(--text-xs);
  font-weight: 600;
  line-height: 1.2;
  white-space: nowrap;
}

.status-active {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.status-draft {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.status-retired {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.editor-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
  min-width: 0;
  flex-wrap: wrap;
}

.editor-header > div {
  min-width: 0;
  flex: 1;
}

.editor-title {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
}

.editor-sub {
  margin: var(--space-1) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.draft-banner {
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-sm);
  line-height: 1.45;
}

.alert-err {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--err-soft);
  color: var(--err);
  font-size: 12px;
}

.alert-ok {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 12px;
}

.editor-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
  width: 100%;
  min-width: 0;
}

.form-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  width: 100%;
  min-width: 0;
}

@container (max-width: 340px) {
  .form-grid-2 {
    grid-template-columns: minmax(0, 1fr);
  }
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
}

.field-label {
  font-size: var(--text-sm);
  font-weight: 500;
  color: var(--text-secondary);
}

.text-input {
  display: block;
  width: 100%;
  max-width: 100%;
  min-width: 0;
  height: 36px;
  padding: 0 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-base);
  box-sizing: border-box;
}

.text-input:focus {
  outline: none;
  border-color: var(--accent);
}

.preset-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 11px;
  cursor: pointer;
}

.chip-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
}

.parsed-preview {
  font-size: 11px;
  color: var(--text-secondary);
}

.text-err {
  color: var(--err);
}

.form-actions {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-btn-gap);
  margin-top: var(--space-text-to-actions);
}

.btn {
  appearance: none;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  padding: 8px 16px;
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}

.btn:disabled {
  opacity: 0.6;
  cursor: default;
}

.btn-grow {
  flex: 1;
}

.btn-primary {
  background: var(--accent);
  color: var(--text-on-accent);
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}

.btn-subtle {
  background: var(--bg-surface);
  border-color: var(--border);
  color: var(--text-primary);
}

.btn-subtle:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.btn-danger-text {
  color: var(--err);
}

.btn-danger {
  background: var(--err);
  color: var(--text-on-accent);
}

.danger-zone {
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.danger-text {
  font-size: 12px;
  color: var(--err);
  font-weight: 500;
}

.danger-btns {
  display: flex;
  gap: 6px;
}

.meta-time {
  font-size: 11px;
  color: var(--text-secondary);
}
</style>
