<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import {
  createEquipment,
  deleteEquipment,
  listEquipment,
  updateEquipment,
  type EquipmentInput,
  type EquipmentOutputFormat,
  type EquipmentProfile,
  type EquipmentStatus,
  type EquipmentType,
} from "../lib/tauri";

const emit = defineEmits<{
  (e: "db-updated"): void;
}>();

const TYPE_LABELS: Record<EquipmentType, string> = {
  oscillating_knife: "振动刀",
  cnc_mill: "数控铣",
  laser: "激光",
  outsource: "外协",
  scanner: "三维扫描仪",
};

const OUTPUT_LABELS: Record<EquipmentOutputFormat, string> = {
  dxf: "DXF 输出",
  outsource_zip: "导出外协包 (ZIP)",
  none: "仅建档案（不生成刀路）",
};

const STATUS_LABELS: Record<EquipmentStatus, string> = {
  active: "在用",
  draft: "占位/未定版",
  retired: "停用",
};

const equipmentList = ref<EquipmentProfile[]>([]);
const loading = ref<boolean>(false);
const saving = ref<boolean>(false);
const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);

// Filters
const searchKeyword = ref<string>("");
const filterType = ref<"all" | EquipmentType>("all");
const filterStatus = ref<"all" | EquipmentStatus>("all");

// Active selection / editor state
const editingId = ref<number | null>(null);
const isCreatingNew = ref<boolean>(false);
const confirmDeleteId = ref<number | null>(null);

// Form fields (all physical dimensions in mm)
const formName = ref<string>("");
const formType = ref<EquipmentType>("oscillating_knife");
const formModel = ref<string>("");
const formBedLengthMm = ref<string | number | null>(2500);
const formBedWidthMm = ref<string | number | null>(1600);
const formMaxThicknessMm = ref<string | number | null>(50);
const formKerfMm = ref<string | number | null>(0.2);
const formOutputFormat = ref<EquipmentOutputFormat>("dxf");
const formStatus = ref<EquipmentStatus>("draft");

function toTrimmedString(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value).trim();
}

// Enforce equipment type constraints when type changes in form
watch(formType, (nextType, prevType) => {
  if (nextType === "scanner") {
    formOutputFormat.value = "none";
    formBedLengthMm.value = 0;
    formBedWidthMm.value = 0;
    formMaxThicknessMm.value = 0;
    formKerfMm.value = 0;
    return;
  }
  if (prevType === "scanner" && Number(formBedLengthMm.value) <= 0) {
    formBedLengthMm.value = 2500;
    formBedWidthMm.value = 1600;
    formMaxThicknessMm.value = 50;
    formKerfMm.value = 0.2;
  }
  if (nextType === "cnc_mill") {
    formOutputFormat.value = "none";
  } else if (nextType === "outsource" && formOutputFormat.value === "none") {
    formOutputFormat.value = "outsource_zip";
  } else if (
    (nextType === "oscillating_knife" || nextType === "laser") &&
    formOutputFormat.value === "none"
  ) {
    formOutputFormat.value = "dxf";
  }
});

const filteredEquipment = computed<EquipmentProfile[]>(() => {
  const kw = toTrimmedString(searchKeyword.value).toLowerCase();
  return equipmentList.value.filter((item) => {
    if (filterType.value !== "all" && item.equipment_type !== filterType.value) {
      return false;
    }
    if (filterStatus.value !== "all" && item.status !== filterStatus.value) {
      return false;
    }
    if (!kw) return true;
    const haystack = [
      item.name,
      item.model,
      TYPE_LABELS[item.equipment_type],
      OUTPUT_LABELS[item.output_format],
      STATUS_LABELS[item.status],
    ]
      .join(" ")
      .toLowerCase();
    return haystack.includes(kw);
  });
});

const activeEquipment = computed<EquipmentProfile | null>(() => {
  if (editingId.value === null) return null;
  return equipmentList.value.find((e) => e.id === editingId.value) ?? null;
});

function populateFormFromEquipment(item: EquipmentProfile): void {
  isCreatingNew.value = false;
  editingId.value = item.id;
  confirmDeleteId.value = null;
  formName.value = item.name ?? "";
  formType.value = item.equipment_type;
  formModel.value = item.model ?? "";
  formBedLengthMm.value = item.bed_length_mm;
  formBedWidthMm.value = item.bed_width_mm;
  formMaxThicknessMm.value = item.max_thickness_mm;
  formKerfMm.value = item.kerf_mm;
  formOutputFormat.value =
    item.equipment_type === "cnc_mill" || item.equipment_type === "scanner"
      ? "none"
      : item.output_format;
  formStatus.value = item.status;
  errorMessage.value = null;
  noticeMessage.value = null;
}

function startCreateNew(): void {
  isCreatingNew.value = true;
  editingId.value = null;
  confirmDeleteId.value = null;
  formName.value = "";
  formType.value = "oscillating_knife";
  formModel.value = "";
  formBedLengthMm.value = 2500;
  formBedWidthMm.value = 1600;
  formMaxThicknessMm.value = 50;
  formKerfMm.value = 0.2;
  formOutputFormat.value = "dxf";
  formStatus.value = "active";
  errorMessage.value = null;
  noticeMessage.value = null;
}

function applyBedPreset(lengthMm: number, widthMm: number): void {
  formBedLengthMm.value = lengthMm;
  formBedWidthMm.value = widthMm;
}

function parsePositiveMm(raw: unknown, label: string): number {
  const s = toTrimmedString(raw);
  if (!s) throw new Error(`${label}不能为空（单位：mm）。`);
  const val = Number(s);
  if (!Number.isFinite(val) || val <= 0) {
    throw new Error(`${label}必须为大于 0 的毫米（mm）数值。`);
  }
  return val;
}

function parseNonNegativeMm(raw: unknown, label: string): number {
  const s = toTrimmedString(raw);
  if (!s) return 0;
  const val = Number(s);
  if (!Number.isFinite(val) || val < 0) {
    throw new Error(`${label}必须为大于等于 0 的毫米（mm）数值。`);
  }
  return val;
}

function buildPayload(): EquipmentInput {
  const name = toTrimmedString(formName.value);
  if (!name) {
    throw new Error("请填写设备名称。");
  }
  if (formType.value === "scanner") {
    return {
      name,
      equipment_type: "scanner",
      model: toTrimmedString(formModel.value),
      bed_length_mm: 0,
      bed_width_mm: 0,
      max_thickness_mm: 0,
      kerf_mm: 0,
      output_format: "none",
      status: formStatus.value,
    };
  }
  const bedLengthMm = parsePositiveMm(formBedLengthMm.value, "台面长度");
  const bedWidthMm = parsePositiveMm(formBedWidthMm.value, "台面宽度");
  const maxThicknessMm = parsePositiveMm(formMaxThicknessMm.value, "最大切厚");
  const kerfMm = parseNonNegativeMm(formKerfMm.value, "刀宽补偿");
  const outputFormat: EquipmentOutputFormat =
    formType.value === "cnc_mill" ? "none" : formOutputFormat.value;

  return {
    name,
    equipment_type: formType.value,
    model: toTrimmedString(formModel.value),
    bed_length_mm: bedLengthMm,
    bed_width_mm: bedWidthMm,
    max_thickness_mm: maxThicknessMm,
    kerf_mm: kerfMm,
    output_format: outputFormat,
    status: formStatus.value,
  };
}

async function loadEquipment(preserveSelectionId?: number | null): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  try {
    const list = await listEquipment();
    equipmentList.value = list;
    const targetId = preserveSelectionId ?? editingId.value;
    if (targetId !== null) {
      const found = list.find((item) => item.id === targetId);
      if (found) {
        populateFormFromEquipment(found);
        return;
      }
    }
    if (list.length > 0 && !isCreatingNew.value) {
      populateFormFromEquipment(list[0]);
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

  let payload: EquipmentInput;
  try {
    payload = buildPayload();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
    return;
  }

  saving.value = true;
  try {
    let saved: EquipmentProfile;
    let successMessage: string;
    if (isCreatingNew.value || editingId.value === null) {
      saved = await createEquipment(payload);
      successMessage = `已新增设备档案「${saved.name}」。`;
    } else {
      saved = await updateEquipment(editingId.value, payload);
      successMessage = `已保存设备档案「${saved.name}」。`;
    }
    await loadEquipment(saved.id);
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
    const target = equipmentList.value.find((e) => e.id === id);
    await deleteEquipment(id);
    confirmDeleteId.value = null;
    editingId.value = null;
    isCreatingNew.value = false;
    await loadEquipment(null);
    noticeMessage.value = target ? `已删除设备档案「${target.name}」。` : "已删除设备档案。";
    emit("db-updated");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    saving.value = false;
  }
}

onMounted(() => {
  void loadEquipment();
});
</script>

<template>
  <div class="equipment-layout">
    <!-- Left column: Equipment list & filters -->
    <section class="list-column">
      <div class="toolbar">
        <div class="toolbar-title-group">
          <h2 class="section-title">设备档案库（单位：mm）</h2>
          <span class="count-pill">{{ equipmentList.length }} 条档案</span>
        </div>

        <div class="toolbar-actions">
          <input
            v-model="searchKeyword"
            type="text"
            class="search-input"
            placeholder="搜索名称 / 型号 / 类型 / 输出格式…"
            aria-label="搜索设备档案"
          />

          <select v-model="filterType" class="filter-select" aria-label="按设备类型筛选">
            <option value="all">全部类型</option>
            <option value="oscillating_knife">振动刀</option>
            <option value="cnc_mill">数控铣</option>
            <option value="laser">激光</option>
            <option value="outsource">外协</option>
            <option value="scanner">三维扫描仪</option>
          </select>

          <select v-model="filterStatus" class="filter-select" aria-label="按设备状态筛选">
            <option value="all">全部状态</option>
            <option value="active">在用</option>
            <option value="draft">占位/未定版</option>
            <option value="retired">停用</option>
          </select>

          <button type="button" class="btn btn-primary" @click="startCreateNew">
            + 新建设备档案
          </button>
        </div>
      </div>

      <div class="table-wrap">
        <div v-if="loading && equipmentList.length === 0" class="empty-state">
          正在加载设备档案…
        </div>
        <div v-else-if="filteredEquipment.length === 0" class="empty-state">
          当前筛选条件下暂无设备档案。
        </div>
        <table v-else class="eq-table">
          <thead>
            <tr>
              <th>设备名称 / 型号</th>
              <th>类型</th>
              <th>台面尺寸 (mm)</th>
              <th>最大切厚 (mm)</th>
              <th>刀宽补偿 (mm)</th>
              <th>输出格式</th>
              <th>状态</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="item in filteredEquipment"
              :key="item.id"
              :class="{
                'is-selected': !isCreatingNew && editingId === item.id,
                'is-draft-row': item.status === 'draft',
              }"
              @click="populateFormFromEquipment(item)"
            >
              <td>
                <div class="cell-name">
                  <span>{{ item.name }}</span>
                  <span v-if="item.equipment_type === 'laser'" class="inline-danger-tag">
                    禁切EPE警告
                  </span>
                  <span v-if="item.equipment_type === 'cnc_mill'" class="inline-info-tag">
                    不生成刀路
                  </span>
                  <span v-if="item.equipment_type === 'scanner'" class="inline-info-tag">
                    扫描仪档案
                  </span>
                </div>
                <div class="cell-sub">{{ item.model || "未填型号" }}</div>
              </td>
              <td>
                <span class="type-pill">{{ TYPE_LABELS[item.equipment_type] }}</span>
              </td>
              <td class="num-cell">
                <template v-if="item.equipment_type === 'scanner'">—</template>
                <template v-else>
                  {{ item.bed_length_mm.toFixed(0) }} × {{ item.bed_width_mm.toFixed(0) }} mm
                </template>
              </td>
              <td class="num-cell">
                <template v-if="item.equipment_type === 'scanner'">—</template>
                <template v-else>{{ item.max_thickness_mm.toFixed(1) }} mm</template>
              </td>
              <td class="num-cell">
                <template v-if="item.equipment_type === 'scanner'">—</template>
                <template v-else>{{ item.kerf_mm.toFixed(2) }} mm</template>
              </td>
              <td>
                <span class="fmt-pill">{{ OUTPUT_LABELS[item.output_format] }}</span>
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

    <!-- Right column: Resizable & collapsible Create / Edit equipment form -->
    <ResizableRightPane
      storage-key="equipment"
      title="设备档案编辑"
      :default-width="420"
      :min-width="320"
      :max-width="720"
    >
      <div class="editor-header">
        <div>
          <h3 class="editor-title">
            {{ isCreatingNew ? "新建设备档案" : `编辑设备档案 #${editingId ?? ""}` }}
          </h3>
          <p class="editor-sub">内置占位档案：振动刀-默认（DXF）、外协-默认（外协包）及 POP 4 / POP 3 Plus / 创想 Otter / 创想 Raptor / 先临 EinScan 扫描仪档案 · 单位 mm</p>
        </div>
        <span :class="['status-pill', `status-${formStatus}`]">
          {{ STATUS_LABELS[formStatus] }}
        </span>
      </div>

      <div v-if="formType === 'laser'" class="danger-banner">
        <strong>安全警告（激光类型）：</strong>
        在取型/排版工作区中，若激光设备选用 <strong>EPE（发泡聚乙烯）</strong> 材料，系统将自动触发熔边与起火风险警告。
      </div>

      <div v-if="formType === 'cnc_mill'" class="info-banner">
        <strong>约束说明（数控铣）：</strong>
        数控铣设备当前<strong>仅建档案、不生成刀路（G-code）</strong>，输出格式已锁定为「仅建档案（不生成刀路）」。
      </div>

      <div v-if="formType === 'scanner'" class="info-banner">
        <strong>三维扫描仪档案：</strong>
        仅用于新建向导 / 任务三维扫描面板 / 监听目录导入时选择绑定扫描仪型号，不参与排版与刀路计算，也无需填写台面尺寸。
      </div>

      <div v-if="errorMessage" class="alert-err">{{ errorMessage }}</div>
      <div v-if="noticeMessage" class="alert-ok">{{ noticeMessage }}</div>

      <form class="editor-form" novalidate @submit.prevent="handleSave">
        <div class="form-field">
          <label class="field-label" for="eq-name">设备名称 *</label>
          <input
            id="eq-name"
            v-model="formName"
            type="text"
            class="text-input"
            placeholder="例如 振动刀-默认 / 外协-默认 / 激光机-1号"
            required
          />
        </div>

        <div class="form-grid-2">
          <div class="form-field">
            <label class="field-label" for="eq-type">设备类型 *</label>
            <select id="eq-type" v-model="formType" class="text-input">
              <option value="oscillating_knife">振动刀</option>
              <option value="cnc_mill">数控铣</option>
              <option value="laser">激光</option>
              <option value="outsource">外协</option>
              <option value="scanner">三维扫描仪</option>
            </select>
          </div>

          <div class="form-field">
            <label class="field-label" for="eq-status">状态 *</label>
            <select id="eq-status" v-model="formStatus" class="text-input">
              <option value="active">在用</option>
              <option value="draft">占位/未定版</option>
              <option value="retired">停用</option>
            </select>
          </div>
        </div>

        <div class="form-field">
          <label class="field-label" for="eq-model">
            {{ formType === "scanner" ? "扫描仪型号 / 品牌" : "型号 / 备注" }}
          </label>
          <input
            id="eq-model"
            v-model="formModel"
            type="text"
            class="text-input"
            :placeholder="
              formType === 'scanner'
                ? '例如 POP 4 / Otter / EinScan'
                : '例如 Zünd G3 / 经纬 CB03 / 外协加工厂 A'
            "
          />
        </div>

        <template v-if="formType !== 'scanner'">
        <div class="form-grid-2">
          <div class="form-field">
            <label class="field-label" for="eq-bed-len">台面长度 (X, mm) *</label>
            <input
              id="eq-bed-len"
              v-model="formBedLengthMm"
              type="number"
              min="1"
              step="any"
              class="text-input"
              placeholder="例如 2500"
            />
          </div>

          <div class="form-field">
            <label class="field-label" for="eq-bed-wid">台面宽度 (Y, mm) *</label>
            <input
              id="eq-bed-wid"
              v-model="formBedWidthMm"
              type="number"
              min="1"
              step="any"
              class="text-input"
              placeholder="例如 1600"
            />
          </div>
        </div>

        <div class="preset-row">
          <button type="button" class="chip-btn" @click="applyBedPreset(2500, 1600)">
            标准振动刀 2500×1600 mm
          </button>
          <button type="button" class="chip-btn" @click="applyBedPreset(2000, 1200)">
            EPE 整板 2000×1200 mm
          </button>
          <button type="button" class="chip-btn" @click="applyBedPreset(1300, 900)">
            激光机 1300×900 mm
          </button>
        </div>

        <div class="form-grid-2">
          <div class="form-field">
            <label class="field-label" for="eq-max-thick">最大切厚 (mm) *</label>
            <input
              id="eq-max-thick"
              v-model="formMaxThicknessMm"
              type="number"
              min="0.5"
              step="any"
              class="text-input"
              placeholder="例如 50"
            />
          </div>

          <div class="form-field">
            <label class="field-label" for="eq-kerf">刀宽补偿 (mm) *</label>
            <input
              id="eq-kerf"
              v-model="formKerfMm"
              type="number"
              min="0"
              step="0.05"
              class="text-input"
              placeholder="例如 0.2"
            />
          </div>
        </div>

        <div class="form-field">
          <label class="field-label" for="eq-output">输出格式 *</label>
          <select
            id="eq-output"
            v-model="formOutputFormat"
            class="text-input"
            :disabled="formType === 'cnc_mill'"
          >
            <option value="dxf" :disabled="formType === 'cnc_mill'">DXF 输出</option>
            <option value="outsource_zip" :disabled="formType === 'cnc_mill'">
              导出外协包 (ZIP)
            </option>
            <option value="none">仅建档案（不生成刀路）</option>
          </select>
        </div>
        </template>

        <div class="form-actions">
          <button type="submit" class="btn btn-primary btn-grow" :disabled="saving">
            {{ saving ? "保存中…" : isCreatingNew ? "创建设备档案" : "保存修改" }}
          </button>

          <button
            v-if="isCreatingNew && equipmentList.length > 0"
            type="button"
            class="btn btn-subtle"
            :disabled="saving"
            @click="populateFormFromEquipment(equipmentList[0])"
          >
            取消
          </button>
        </div>

        <!-- Inline delete confirmation -->
        <div v-if="!isCreatingNew && activeEquipment" class="danger-zone">
          <template v-if="confirmDeleteId === activeEquipment.id">
            <span class="danger-text">确认删除「{{ activeEquipment.name }}」？此操作不可撤销。</span>
            <div class="danger-btns">
              <button
                type="button"
                class="btn btn-danger"
                :disabled="saving"
                @click="handleDeleteConfirmed(activeEquipment.id)"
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
            <span class="meta-time">更新于 {{ activeEquipment.updated_at }}</span>
            <button
              type="button"
              class="btn btn-subtle btn-danger-text"
              :disabled="saving"
              @click="confirmDeleteId = activeEquipment.id"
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
.equipment-layout {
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
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--text-xs);
  font-weight: 500;
}

.toolbar-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--space-2);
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

.eq-table {
  width: 100%;
  min-width: 1012px;
  table-layout: fixed;
  border-collapse: collapse;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  font-size: var(--text-base);
}

/* 固定列宽只防止宽屏拉伸，min-width 等于各列宽度之和，窄屏横向滚动不挤压内容 */
.eq-table th:nth-child(1) { width: 220px; }
.eq-table th:nth-child(2) { width: 112px; }
.eq-table th:nth-child(3) { width: 148px; }
.eq-table th:nth-child(4) { width: 112px; }
.eq-table th:nth-child(5) { width: 112px; }
.eq-table th:nth-child(6) { width: 196px; }
.eq-table th:nth-child(7) { width: 112px; }
.eq-table td { overflow-wrap: break-word; word-break: normal; }

.eq-table th {
  text-align: left;
  padding: 11px 12px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--text-sm);
  font-weight: 600;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}

.eq-table td {
  padding: 11px 12px;
  border-bottom: 1px solid var(--border);
  vertical-align: middle;
}

.eq-table tbody tr {
  cursor: pointer;
  transition: background-color 0.12s ease;
}

.eq-table tbody tr:hover {
  background: var(--bg-app);
}

.eq-table tbody tr.is-selected {
  background: var(--accent-soft);
}

.eq-table tbody tr.is-draft-row:not(.is-selected) {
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

.num-cell {
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.type-pill,
.fmt-pill {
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

.inline-danger-tag {
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--err-soft);
  color: var(--err-strong);
  border: 1px solid var(--err-border);
  font-size: 10px;
  font-weight: 600;
}

.inline-info-tag {
  padding: 1px 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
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

.danger-banner {
  padding: 9px 11px;
  border-radius: var(--radius-md);
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.info-banner {
  padding: 9px 11px;
  border-radius: var(--radius-md);
  background: var(--info-soft);
  border: 1px solid var(--info-border);
  color: var(--info-strong);
  font-size: var(--text-sm);
  line-height: 1.5;
}

.alert-err {
  padding: 8px 10px;
  border-radius: 7px;
  background: var(--err-soft);
  color: var(--err);
  font-size: 12px;
}

.alert-ok {
  padding: 8px 10px;
  border-radius: 7px;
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
  gap: 4px;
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

.text-input:disabled {
  background: var(--bg-subtle);
  color: var(--text-secondary);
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
  border-radius: 999px;
  padding: 3px 9px;
  font-size: 11px;
  cursor: pointer;
}

.chip-btn:hover {
  border-color: var(--accent);
  color: var(--accent);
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
  background: var(--bg-subtle);
  border-color: var(--border);
  color: var(--text-primary);
}

.btn-danger {
  background: var(--err);
  color: var(--text-on-accent);
}

.btn-danger-text {
  color: var(--err);
}

.danger-zone {
  margin-top: 6px;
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
