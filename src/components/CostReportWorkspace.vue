<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import { isTaskRunning, runAsyncTask } from "../lib/asyncTask";
import {
  exportMonthlyCostReportCsv,
  getMonthlyCostReport,
  listCostReportMonths,
  pickCostReportCsvPath,
  type CostReportCsvExportResult,
  type CostReportMonthOption,
  type MonthlyCostReport,
  type MonthlyTaskCostItem,
} from "../lib/tauri";

const props = defineProps<{
  initialMonth?: string | null;
}>();

const emit = defineEmits<{
  (e: "open-task", taskId: number): void;
  (e: "open-batch", batchId: number): void;
}>();

const STATUS_LABELS: Record<string, string> = {
  draft: "草稿",
  designing: "设计中",
  trial_pending: "待试装",
  finalized: "已定稿",
  packed: "已装箱",
};

const monthOptions = ref<CostReportMonthOption[]>([]);
const selectedMonth = ref<string>("");
const report = ref<MonthlyCostReport | null>(null);
const filterMaterialKey = ref<string | null>(null);

const loading = ref<boolean>(false);
const errorMessage = ref<string | null>(null);
const noticeMessage = ref<string | null>(null);
const lastCsvExport = ref<CostReportCsvExportResult | null>(null);

const visibleTasks = computed<MonthlyTaskCostItem[]>(() => {
  if (!report.value) return [];
  if (!filterMaterialKey.value) return report.value.tasks;
  const matRow = report.value.materials.find((m) => m.material_key === filterMaterialKey.value);
  return matRow ? matRow.tasks : report.value.tasks;
});

const selectedMaterialLabel = computed<string | null>(() => {
  if (!filterMaterialKey.value || !report.value) return null;
  const matRow = report.value.materials.find((m) => m.material_key === filterMaterialKey.value);
  return matRow ? matRow.material_name : null;
});

async function loadMonthReport(month: string): Promise<void> {
  if (!month) return;
  loading.value = true;
  errorMessage.value = null;
  filterMaterialKey.value = null;
  try {
    report.value = await getMonthlyCostReport(month);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
    report.value = null;
  } finally {
    loading.value = false;
  }
}

async function loadMonthsAndReport(preferredMonth?: string | null): Promise<void> {
  loading.value = true;
  errorMessage.value = null;
  try {
    const months = await listCostReportMonths();
    monthOptions.value = months;

    const target =
      preferredMonth && /^\d{4}-\d{2}$/.test(preferredMonth)
        ? preferredMonth
        : selectedMonth.value && /^\d{4}-\d{2}$/.test(selectedMonth.value)
          ? selectedMonth.value
          : months.find((m) => m.is_current)?.month ?? months[0]?.month ?? "";

    selectedMonth.value = target;
    if (target) {
      report.value = await getMonthlyCostReport(target);
    }
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    loading.value = false;
  }
}

function handleSelectMonth(month: string): void {
  if (!month) return;
  selectedMonth.value = month;
  lastCsvExport.value = null;
  noticeMessage.value = null;
  void loadMonthReport(month);
}

function toggleMaterialFilter(materialKey: string): void {
  filterMaterialKey.value = filterMaterialKey.value === materialKey ? null : materialKey;
}

async function handleExportCsv(): Promise<void> {
  if (!selectedMonth.value || isTaskRunning("reports:csv")) return;
  errorMessage.value = null;
  noticeMessage.value = null;

  const defaultName = `PackStudio_耗材成本报表_${selectedMonth.value}.csv`;
  const savePath = await pickCostReportCsvPath(defaultName);
  if (!savePath) return;

  await runAsyncTask(
    {
      key: "reports:csv",
      label: `正在导出 ${selectedMonth.value} 月度耗材成本报表 CSV…`,
      errorTitle: "成本报表 CSV 导出失败",
      successToast: (res) =>
        `已导出 ${res.month} 成本报表 CSV（${res.task_count} 项任务，¥${res.total_cost_cny.toFixed(2)}）。`,
      onError: (msg) => {
        errorMessage.value = msg;
      },
    },
    async () => {
      const res = await exportMonthlyCostReportCsv(selectedMonth.value, savePath);
      lastCsvExport.value = res;
      noticeMessage.value = `已导出 CSV：${res.file_path}（${res.task_count} 项任务 · ${res.total_area_m2.toFixed(4)} ㎡ · ¥${res.total_cost_cny.toFixed(2)}）`;
      return res;
    }
  );
}

watch(
  () => props.initialMonth,
  (nextMonth) => {
    if (nextMonth && /^\d{4}-\d{2}$/.test(nextMonth)) {
      void loadMonthsAndReport(nextMonth);
    }
  }
);

onMounted(() => {
  void loadMonthsAndReport(props.initialMonth ?? null);
});
</script>

<template>
  <div class="reports-layout">
    <div class="reports-header">
      <div>
        <h2 class="page-title">月度耗材成本报表</h2>
        <p class="page-sub">
          按月汇总任务数、分摊耗材面积（㎡ / mm²）与材料成本（元），按材料分组统计 · 成本仅算材料、不算人工。
        </p>
      </div>

      <div class="header-tools">
        <label class="month-picker-label">
          <span>查询月份：</span>
          <input
            type="month"
            class="month-input"
            :value="selectedMonth"
            @change="handleSelectMonth(($event.target as HTMLInputElement).value)"
          />
        </label>
        <button
          type="button"
          class="btn-secondary"
          :disabled="loading"
          @click="loadMonthsAndReport(selectedMonth)"
        >
          刷新数据
        </button>
        <ActionButton
          type="button"
          class="btn-primary"
          task-key="reports:csv"
          :disabled="!selectedMonth || loading"
          loading-text="导出 CSV 中…"
          @click="handleExportCsv"
        >
          导出 CSV 报表
        </ActionButton>
      </div>
    </div>

    <!-- Quick Month History Pills (Current Month + Historical Months) -->
    <div v-if="monthOptions.length > 0" class="month-pills-bar">
      <span class="bar-label">当月与历史月份：</span>
      <button
        v-for="opt in monthOptions"
        :key="opt.month"
        type="button"
        :class="['month-pill', { active: selectedMonth === opt.month }]"
        @click="handleSelectMonth(opt.month)"
      >
        <strong>{{ opt.month }}</strong>
        <span v-if="opt.is_current" class="cur-badge">当月</span>
        <span class="pill-meta">
          {{ opt.task_count }}项 · ¥{{ opt.total_cost_cny.toFixed(2) }}
        </span>
      </button>
    </div>

    <div v-if="noticeMessage" class="banner banner-ok">{{ noticeMessage }}</div>
    <div v-if="errorMessage" class="banner banner-err">{{ errorMessage }}</div>

    <div v-if="loading && !report" class="empty-card">正在统计月度耗材成本报表…</div>

    <template v-else-if="report">
      <!-- Scope & Unpriced Notice -->
      <div class="scope-bar">
        <span>
          <strong>统计周期：</strong>{{ report.month
          }}{{ report.is_current_month ? "（当月）" : "（历史月份）" }}
        </span>
        <span><strong>核算口径：</strong>{{ report.cost_scope_note }}</span>
        <span v-if="report.unpriced_task_count > 0" class="warn-text">
          ⚠️ 有 {{ report.unpriced_task_count }} 项任务所用材料尚未设单价（元/㎡），成本暂按 ¥0.00 计入
        </span>
      </div>

      <!-- KPI Summary Cards -->
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">月度汇总任务数</div>
          <div class="kpi-value">{{ report.total_task_count }} 项</div>
          <div class="kpi-sub">涉及 {{ report.total_material_groups }} 种材料 · {{ report.total_batch_count }} 个生产批次</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">耗材分摊总面积</div>
          <div class="kpi-value">{{ report.total_area_m2.toFixed(4) }} ㎡</div>
          <div class="kpi-sub">{{ report.total_area_mm2.toFixed(0) }} mm²（按包围盒占比分摊整板）</div>
        </div>
        <div class="kpi-card kpi-highlight">
          <div class="kpi-label">材料总成本（仅材料 · 不含人工）</div>
          <div class="kpi-value cost-blue">¥{{ report.total_cost_cny.toFixed(2) }}</div>
          <div class="kpi-sub">等于各材料分组及各任务材料成本之和</div>
        </div>
      </div>

      <!-- Table 1: Grouped by Material -->
      <div class="card">
        <div class="card-head">
          <h3>一、按材料分组汇总（点击材料行可筛选下方任务明细）</h3>
          <span v-if="selectedMaterialLabel" class="filter-chip">
            已筛选材料：{{ selectedMaterialLabel }}
            <button type="button" class="chip-clear" @click="filterMaterialKey = null">✕</button>
          </span>
        </div>

        <div v-if="report.materials.length === 0" class="empty-inline">
          {{ report.month }} 暂无已核算的拼板耗材记录。请先在「拼板批次」保存生产批次，系统将自动写入每任务耗材面积与材料成本。
        </div>

        <div v-else class="table-wrap">
          <table class="report-table materials-report">
            <thead>
              <tr>
                <th>材料名称 / 牌号</th>
                <th class="num">单价 (元/㎡)</th>
                <th class="num">任务数</th>
                <th class="num">耗材面积 (㎡)</th>
                <th class="num">耗材面积 (mm²)</th>
                <th class="num">材料成本 (元)</th>
                <th>成本占比</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="mat in report.materials"
                :key="mat.material_key"
                :class="{ 'row-selected': filterMaterialKey === mat.material_key }"
                @click="toggleMaterialFilter(mat.material_key)"
              >
                <td>
                  <strong>{{ mat.material_name }}</strong>
                  <div class="sub-text">{{ mat.material_grade || "—" }}</div>
                </td>
                <td class="num mono">
                  {{ mat.unit_price_cny_m2 !== null ? `¥${mat.unit_price_cny_m2.toFixed(2)}` : "未设单价" }}
                </td>
                <td class="num">{{ mat.task_count }}</td>
                <td class="num mono"><strong>{{ mat.total_area_m2.toFixed(6) }}</strong></td>
                <td class="num mono">{{ mat.total_area_mm2.toFixed(0) }}</td>
                <td class="num mono cost-blue"><strong>¥{{ mat.total_cost_cny.toFixed(2) }}</strong></td>
                <td>
                  <div class="share-bar-wrap">
                    <div class="share-bar-bg">
                      <div
                        class="share-bar-fill"
                        :style="{ width: `${Math.min(100, Math.max(0, mat.cost_share_pct))}%` }"
                      />
                    </div>
                    <span class="share-pct mono">{{ mat.cost_share_pct.toFixed(1) }}%</span>
                  </div>
                </td>
              </tr>
            </tbody>
            <tfoot>
              <tr class="total-row">
                <td><strong>月度合计</strong></td>
                <td class="num">—</td>
                <td class="num"><strong>{{ report.total_task_count }}</strong></td>
                <td class="num mono"><strong>{{ report.total_area_m2.toFixed(6) }}</strong></td>
                <td class="num mono"><strong>{{ report.total_area_mm2.toFixed(0) }}</strong></td>
                <td class="num mono cost-blue"><strong>¥{{ report.total_cost_cny.toFixed(2) }}</strong></td>
                <td class="mono"><strong>{{ report.total_cost_cny > 0 ? "100.0%" : "0.0%" }}</strong></td>
              </tr>
            </tfoot>
          </table>
        </div>
      </div>

      <!-- Table 2: Task-level Breakdown -->
      <div class="card">
        <div class="card-head">
          <h3>
            二、任务耗材分摊明细（{{ visibleTasks.length }} 项）
            <template v-if="selectedMaterialLabel"> · 仅显示「{{ selectedMaterialLabel }}」</template>
          </h3>
        </div>

        <div v-if="visibleTasks.length === 0" class="empty-inline">
          当前筛选条件下暂无任务明细。
        </div>

        <div v-else class="table-wrap">
          <table class="report-table tasks-report">
            <thead>
              <tr>
                <th>任务编号 / 版本</th>
                <th>文物名称</th>
                <th>状态</th>
                <th>材料 / 板厚</th>
                <th class="num">分摊面积 (㎡)</th>
                <th class="num">分摊面积 (mm²)</th>
                <th class="num">单价 (元/㎡)</th>
                <th class="num">材料成本 (元)</th>
                <th>来源生产批次</th>
                <th>核算时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in visibleTasks" :key="item.task_id">
                <td>
                  <button type="button" class="link-btn mono" @click="emit('open-task', item.task_id)">
                    {{ item.task_code }} v{{ item.version_no }}
                  </button>
                </td>
                <td>{{ item.artifact_name }}</td>
                <td>
                  <span :class="['status-pill', `status-${item.status}`]">
                    {{ STATUS_LABELS[item.status] ?? item.status }}
                  </span>
                </td>
                <td>
                  {{ item.material_name }}
                  <span v-if="item.sheet_thickness_mm !== null" class="sub-inline">
                    ({{ item.sheet_thickness_mm.toFixed(1) }} mm)
                  </span>
                </td>
                <td class="num mono">{{ item.material_area_m2.toFixed(6) }}</td>
                <td class="num mono">{{ item.material_area_mm2.toFixed(0) }}</td>
                <td class="num mono">
                  {{ item.unit_price_cny_m2 !== null ? `¥${item.unit_price_cny_m2.toFixed(2)}` : "未设单价" }}
                </td>
                <td class="num mono cost-blue">
                  <strong>
                    {{ item.material_cost_cny !== null ? `¥${item.material_cost_cny.toFixed(2)}` : "—" }}
                  </strong>
                </td>
                <td>
                  <button
                    v-if="item.batch_id !== null"
                    type="button"
                    class="link-btn mono"
                    @click="emit('open-batch', item.batch_id)"
                  >
                    {{ item.batch_code || `#${item.batch_id}` }}
                  </button>
                  <span v-else class="sub-text">{{ item.batch_code || "—" }}</span>
                </td>
                <td class="sub-text mono">{{ item.cost_updated_at }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="lastCsvExport" class="csv-box">
        <strong>最近导出 CSV：</strong>
        <span class="mono">{{ lastCsvExport.file_path }}</span>
        <span class="sub-inline">（{{ lastCsvExport.file_size_bytes }} bytes · UTF-8 BOM）</span>
      </div>
    </template>
  </div>
</template>

<style scoped>
.reports-layout {
  width: 100%;
  max-width: var(--page-max-width);
  height: 100%;
  margin: 0 auto;
  overflow-y: auto;
  padding: 16px 22px 30px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  background: var(--bg-app);
}

.reports-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.page-title {
  margin: 0;
  font-size: var(--text-xl);
  font-weight: 700;
  color: var(--text-primary);
}

.page-sub {
  margin: var(--space-1) 0 0;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.header-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.month-picker-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--text-secondary);
}

.month-input {
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 5px 9px;
  font-size: 12.5px;
  background: var(--bg-surface);
  color: var(--text-primary);
}

.month-pills-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 9px 12px;
}

.bar-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
}

.month-pill {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-app);
  color: var(--text-primary);
  border-radius: var(--radius-md);
  min-height: 34px;
  padding: 0 12px;
  font-size: var(--text-sm);
  line-height: 1;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  transition: background-color 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.month-pill:hover:not(.active) {
  border-color: var(--accent-border);
  background: var(--bg-subtle);
}

.month-pill.active {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--text-on-accent);
}

.cur-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 18px;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1;
  padding: 0 6px;
  border-radius: var(--radius-xs);
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.month-pill.active .cur-badge {
  background: var(--bg-app);
  color: var(--accent);
  border-color: transparent;
}

.pill-meta {
  font-size: var(--text-xs);
  line-height: 1;
  opacity: 0.9;
}

.scope-bar {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--text-secondary);
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 8px 12px;
}

.warn-text {
  color: var(--warn);
  font-weight: 600;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: var(--space-3);
}

.kpi-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-4);
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.kpi-card.kpi-highlight {
  border-color: var(--accent-border);
  background: var(--accent-soft);
}

.kpi-label {
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.kpi-value {
  font-size: var(--text-kpi);
  font-weight: 700;
  line-height: var(--leading-tight);
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}

.kpi-sub {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.cost-blue {
  color: var(--accent);
}

.card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: var(--space-card-pad);
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  flex-wrap: wrap;
}

.card-head h3 {
  margin: 0;
  font-size: var(--text-md);
  font-weight: 600;
}

.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  padding: 3px 10px;
  border-radius: var(--radius-pill);
  background: var(--accent-soft);
  border: 1px solid var(--accent-border);
  color: var(--accent);
}

.chip-clear {
  appearance: none;
  border: 0;
  background: transparent;
  color: var(--accent);
  cursor: pointer;
  font-weight: 700;
}

.table-wrap {
  overflow-x: auto;
}

.report-table {
  width: 100%;
  min-width: 980px;
  table-layout: fixed;
  border-collapse: collapse;
  font-size: var(--text-base);
}

/* 固定列宽只防止宽屏拉伸，min-width 等于各列宽度之和，窄屏横向滚动不挤压内容 */
.report-table.materials-report { min-width: 1010px; }
.report-table.materials-report th:nth-child(1) { width: 220px; }
.report-table.materials-report th:nth-child(2) { width: 120px; }
.report-table.materials-report th:nth-child(3) { width: 88px; }
.report-table.materials-report th:nth-child(4) { width: 132px; }
.report-table.materials-report th:nth-child(5) { width: 140px; }
.report-table.materials-report th:nth-child(6) { width: 140px; }
.report-table.materials-report th:nth-child(7) { width: 170px; }
.report-table.tasks-report { min-width: 1438px; }
.report-table.tasks-report th:nth-child(1) { width: 210px; }
.report-table.tasks-report th:nth-child(2) { width: 170px; }
.report-table.tasks-report th:nth-child(3) { width: 88px; }
.report-table.tasks-report th:nth-child(4) { width: 150px; }
.report-table.tasks-report th:nth-child(5) { width: 118px; }
.report-table.tasks-report th:nth-child(6) { width: 126px; }
.report-table.tasks-report th:nth-child(7) { width: 108px; }
.report-table.tasks-report th:nth-child(8) { width: 118px; }
.report-table.tasks-report th:nth-child(9) { width: 190px; }
.report-table.tasks-report th:nth-child(10) { width: 160px; }
.report-table td { overflow-wrap: break-word; word-break: normal; }

.report-table th,
.report-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
  text-align: left;
}

.report-table th {
  background: var(--bg-subtle);
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-secondary);
  white-space: nowrap;
}

.report-table tbody tr {
  cursor: pointer;
}

.report-table tbody tr:hover {
  background: var(--bg-app);
}

.report-table tbody tr.row-selected {
  background: var(--accent-soft);
}

.total-row td {
  background: var(--bg-subtle);
  border-top: 2px solid var(--border);
}

.num {
  text-align: right !important;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.sub-text {
  font-size: 11px;
  color: var(--text-secondary);
}

.sub-inline {
  font-size: 11px;
  color: var(--text-secondary);
}

.share-bar-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.share-bar-bg {
  flex: 1;
  height: 7px;
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  overflow: hidden;
}

.share-bar-fill {
  height: 100%;
  border-radius: var(--radius-pill);
  background: var(--accent);
}

.share-pct {
  font-size: 11.5px;
  width: 44px;
  text-align: right;
  color: var(--text-secondary);
}

.link-btn {
  appearance: none;
  border: 0;
  background: transparent;
  padding: 0;
  color: var(--accent);
  font-weight: 600;
  cursor: pointer;
}

.link-btn:hover {
  text-decoration: underline;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: var(--text-xs);
  line-height: 1.2;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  font-weight: 600;
  white-space: nowrap;
}

.status-draft {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  border: 1px solid var(--border);
}

.status-designing {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}

.status-trial_pending {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.status-finalized {
  background: var(--ok-soft);
  color: var(--ok-strong);
  border: 1px solid var(--ok-border);
}

.status-packed {
  background: var(--ok);
  color: var(--text-on-accent);
  border: 1px solid var(--ok);
}

.banner {
  padding: 9px 12px;
  border-radius: var(--radius-md);
  font-size: var(--text-sm);
}

.banner-ok {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
}

.banner-err {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
}

.empty-card,
.empty-inline {
  padding: 24px 14px;
  text-align: center;
  font-size: var(--text-sm);
  color: var(--text-secondary);
}

.csv-box {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  font-size: var(--text-sm);
  color: var(--ok-strong);
  word-break: break-all;
}

.btn-primary,
.btn-secondary {
  appearance: none;
  border-radius: var(--radius-md);
  min-height: var(--control-height-sm);
  font-size: var(--text-base);
  font-weight: 600;
  cursor: pointer;
}

.btn-primary {
  border: 1px solid var(--accent);
  background: var(--accent);
  color: var(--text-on-accent);
  padding: 8px 15px;
}

.btn-primary:hover:not(:disabled) {
  background: var(--accent-hover);
}

.btn-primary:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.btn-secondary {
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  padding: 8px 13px;
}

.btn-secondary:hover:not(:disabled) {
  background: var(--bg-subtle);
}
</style>
