<script setup lang="ts">
import ActionButton from "./ActionButton.vue";
import type {
  ContourExtractionResult,
  DxfExportResult,
  JobSheetPdfResult,
  LayerExportMode,
  LayerPlanResult,
  LayeredDxfExportResult,
  OutsourcePackageResult,
} from "../lib/tauri";

withDefaults(
  defineProps<{
    title?: string;
    subtitle?: string;
    isSelectedMaterialUnfinalized: boolean;
    isScanSlicePlan: boolean;
    isExportStale: boolean;
    contourResult: ContourExtractionResult | null;
    layerPlan: LayerPlanResult | null;
    taskCode: string;
    layerExportMode: LayerExportMode;
    dxfChordToleranceMm: number;
    exportingDxf: boolean;
    canExportLayeredDxf: boolean;
    canExportDxf: boolean;
    exportError: string | null;
    lastLayeredExportResult: LayeredDxfExportResult | null;
    lastExportResult: DxfExportResult | null;
    copiedExportPath: boolean;
    generatingJobSheet: boolean;
    canGenerateJobSheet: boolean;
    jobSheetError: string | null;
    lastJobSheetResult: JobSheetPdfResult | null;
    exportingOutsourceZip: boolean;
    canExportOutsourceZip: boolean;
    isSelectedEquipmentCnc: boolean;
    outsourceZipError: string | null;
    lastOutsourceZipResult: OutsourcePackageResult | null;
  }>(),
  {
    title: "7. 导出 DXF / 作业单 / 外协包（mm）",
    subtitle: "",
  }
);

const emit = defineEmits<{
  (e: "update:taskCode", value: string): void;
  (e: "update:layerExportMode", mode: LayerExportMode): void;
  (e: "export-layered-dxf"): void;
  (e: "export-dxf"): void;
  (e: "copy-layered-path"): void;
  (e: "copy-export-path"): void;
  (e: "generate-job-sheet"): void;
  (e: "export-outsource-zip"): void;
  (e: "copy-text", text: string): void;
}>();
</script>

<template>
  <section class="capture-panel">
    <div class="panel-header">
      <div>
        <h3>{{ title }}</h3>
        <p v-if="subtitle" class="card-subtitle">{{ subtitle }}</p>
      </div>
      <div class="panel-pills">
        <span v-if="isSelectedMaterialUnfinalized" class="pill-unfinalized">材料未定版</span>
        <span v-if="lastExportResult && isExportStale" class="pill-warn">参数已变更</span>
        <span
          v-else-if="
            lastLayeredExportResult ||
            lastExportResult ||
            lastJobSheetResult ||
            lastOutsourceZipResult
          "
          class="pill-ok"
        >
          已导出
        </span>
        <span v-else class="pill-neutral">待导出</span>
      </div>
    </div>

    <div class="export-layout">
      <div class="export-col">
        <div class="field-row">
          <label class="field-label" for="dxf-task-code">任务编号 (MARK)</label>
          <input
            id="dxf-task-code"
            :value="taskCode"
            type="text"
            class="task-code-input"
            placeholder="例如 PS-0001"
            :disabled="(!contourResult && !layerPlan) || exportingDxf"
            @input="emit('update:taskCode', ($event.target as HTMLInputElement).value)"
          />
        </div>

        <p class="hint-line">
          CUT 轮廓导出自动抽稀：弦高误差 <strong>≤ {{ dxfChordToleranceMm }} mm</strong>，尺寸误差
          <strong>≤ {{ dxfChordToleranceMm }} mm</strong>，每层均带层号标记。
        </p>

        <!-- Layered DXF export mode selector when layer plan is ready -->
        <template v-if="layerPlan && layerPlan.layers.length > 0">
          <div class="segmented segmented-2" role="group" aria-label="分层 DXF 导出方式">
            <button
              type="button"
              :class="['seg-btn', { active: layerExportMode === 'multi_layer' }]"
              :disabled="exportingDxf"
              @click="emit('update:layerExportMode', 'multi_layer')"
            >
              一文件多图层
            </button>
            <button
              type="button"
              :class="['seg-btn', { active: layerExportMode === 'per_file' }]"
              :disabled="exportingDxf"
              @click="emit('update:layerExportMode', 'per_file')"
            >
              一层一个文件
            </button>
          </div>

          <p class="hint-line">
            {{
              layerExportMode === "multi_layer"
                ? `生成 1 个 DXF 文件，含 L1_CUT / L1_MARK / L1_DIM … L${layerPlan.layer_count}_CUT 等独立图层。`
                : `选择导出目录，自动生成 ${layerPlan.layer_count} 个 DXF 文件（*_L1.dxf … *_L${layerPlan.layer_count}.dxf）。`
            }}
          </p>

          <ActionButton
            type="button"
            class="btn btn-full btn-primary"
            data-testid="export-layered-dxf-btn"
            :loading="exportingDxf"
            :disabled="!canExportLayeredDxf"
            loading-text="正在导出分层 DXF…"
            @click="emit('export-layered-dxf')"
          >
            {{
              layerExportMode === "multi_layer"
                ? `导出分层 DXF（一文件 ${layerPlan.layer_count} 图层）…`
                : `导出分层 DXF（${layerPlan.layer_count} 个独立文件）…`
            }}
          </ActionButton>

          <ActionButton
            v-if="contourResult && !isScanSlicePlan"
            type="button"
            class="btn btn-full btn-subtle"
            :loading="exportingDxf"
            :disabled="!canExportDxf"
            loading-text="正在导出 DXF…"
            @click="emit('export-dxf')"
          >
            仅导出单层取型轮廓 DXF…
          </ActionButton>
        </template>

        <template v-else>
          <p v-if="contourResult" class="hint-line">
            导出目标：{{
              contourResult.offset_contour
                ? `外扩轮廓（+${contourResult.offset_mm.toFixed(2)} mm）`
                : "原始拟合轮廓（间隙 +0.00 mm）"
            }}
          </p>

          <ActionButton
            type="button"
            class="btn btn-full btn-primary"
            :loading="exportingDxf"
            :disabled="!canExportDxf"
            loading-text="正在生成 DXF…"
            @click="emit('export-dxf')"
          >
            导出 DXF 文件…
          </ActionButton>
        </template>

        <div v-if="exportError" class="alert-err">
          DXF 导出失败：{{ exportError }}
        </div>

        <!-- Layered DXF export summary card -->
        <div
          v-if="lastLayeredExportResult"
          class="export-result-card"
          data-testid="layered-dxf-export-result"
        >
          <div class="export-result-header">
            <div class="export-title-wrap">
              <span class="export-result-title">
                分层 DXF 已导出（{{
                  lastLayeredExportResult.export_mode === "per_file"
                    ? `${lastLayeredExportResult.output_files.length} 个文件`
                    : "一文件多图层"
                }}）
              </span>
              <span
                v-if="lastLayeredExportResult.material_unfinalized"
                class="pill-unfinalized"
              >
                材料未定版
              </span>
            </div>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              @click="emit('copy-layered-path')"
            >
              {{ copiedExportPath ? "已复制" : "复制路径" }}
            </button>
          </div>

          <div class="export-path-box" :title="lastLayeredExportResult.primary_path">
            <div v-for="filePath in lastLayeredExportResult.output_files" :key="filePath">
              {{ filePath }}
            </div>
          </div>

          <div class="kv-grid metric-kv-grid">
            <div class="kv-item">
              <span class="kv-label">抽稀前后顶点数（合计）</span>
              <span class="kv-val kv-strong">
                {{ lastLayeredExportResult.total_raw_vertex_count }} →
                {{ lastLayeredExportResult.total_decimated_vertex_count }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">抽稀最大弦高 / 尺寸误差</span>
              <span class="kv-val text-ok">
                {{ lastLayeredExportResult.max_chord_error_mm.toFixed(4) }} /
                {{ lastLayeredExportResult.max_bbox_error_mm.toFixed(4) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">材料 / 状态</span>
              <span class="kv-val kv-strong">
                {{ lastLayeredExportResult.material_name }}
                {{ lastLayeredExportResult.material_unfinalized ? "（材料未定版）" : "" }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">高度 / 板厚 / 层数</span>
              <span class="kv-val">
                {{ lastLayeredExportResult.artifact_height_mm }} /
                {{ lastLayeredExportResult.sheet_thickness_mm }} mm ·
                {{ lastLayeredExportResult.layer_count }} 层
              </span>
            </div>
          </div>

          <div class="layered-summary-list">
            <div
              v-for="item in lastLayeredExportResult.layers"
              :key="`exp-layer-${item.layer_index}`"
              class="layered-summary-row"
            >
              <span class="layer-code-badge">{{ item.layer_code }}</span>
              <span class="layered-summary-dims">
                {{ item.bbox_mm.width_mm.toFixed(2) }} × {{ item.bbox_mm.height_mm.toFixed(2) }} mm
              </span>
              <span class="layered-summary-meta">
                +{{ item.offset_mm.toFixed(1) }}mm · {{ (item.scale_ratio * 100).toFixed(0) }}%
              </span>
              <span class="layered-summary-verts">
                {{ item.raw_vertex_count }}→{{ item.decimated_vertex_count }}点
              </span>
            </div>
          </div>
        </div>

        <!-- Single-contour DXF export summary card -->
        <div v-if="lastExportResult" class="export-result-card">
          <div class="export-result-header">
            <div class="export-title-wrap">
              <span class="export-result-title">单层 DXF 导出结果</span>
              <span v-if="lastExportResult.material_unfinalized" class="pill-unfinalized">
                材料未定版
              </span>
            </div>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              @click="emit('copy-export-path')"
            >
              {{ copiedExportPath ? "已复制" : "复制路径" }}
            </button>
          </div>

          <div class="export-path-box" :title="lastExportResult.file_path">
            {{ lastExportResult.file_path }}
          </div>

          <div class="kv-grid metric-kv-grid">
            <div class="kv-item">
              <span class="kv-label">导出包围盒</span>
              <span class="kv-val kv-strong">
                {{ lastExportResult.bbox_mm.width_mm.toFixed(2) }} ×
                {{ lastExportResult.bbox_mm.height_mm.toFixed(2) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">外扩间隙</span>
              <span class="kv-val kv-strong">
                +{{ lastExportResult.offset_mm.toFixed(2) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">抽稀前后顶点数</span>
              <span class="kv-val kv-strong">
                {{ lastExportResult.raw_vertex_count }} →
                {{ lastExportResult.decimated_vertex_count }}
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">弦高 / 尺寸误差</span>
              <span class="kv-val text-ok">
                {{ lastExportResult.max_chord_error_mm.toFixed(4) }} /
                {{ lastExportResult.bbox_error_mm.toFixed(4) }} mm
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">轮廓周长 / 面积</span>
              <span class="kv-val">
                {{ lastExportResult.perimeter_mm.toFixed(2) }} mm ·
                {{ lastExportResult.area_mm2.toFixed(2) }} mm²
              </span>
            </div>
            <div class="kv-item">
              <span class="kv-label">任务编号 / 时间</span>
              <span class="kv-val">
                {{ lastExportResult.task_code }} · {{ lastExportResult.exported_at }}
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="divider"></div>

      <!-- Job Sheet PDF (one page per task) & Outsource Package ZIP -->
      <div class="export-col workshop-export-group">
        <div class="workshop-export-title">生产作业单 PDF 与外协包（ZIP）</div>
        <p class="hint-line">
          作业单 PDF（一页 A4）：含轮廓图与关键尺寸、材料表、分层表、间隙参数、设备档案名、试装验收勾选栏与任务二维码。
        </p>

        <ActionButton
          type="button"
          class="btn btn-full btn-accent-outline"
          data-testid="export-jobsheet-pdf-btn"
          :loading="generatingJobSheet"
          :disabled="!canGenerateJobSheet"
          loading-text="正在生成作业单 PDF…"
          @click="emit('generate-job-sheet')"
        >
          导出作业单 PDF（一页一任务）…
        </ActionButton>

        <ActionButton
          type="button"
          class="btn btn-full btn-primary"
          data-testid="export-outsource-zip-btn"
          :loading="exportingOutsourceZip"
          :disabled="!canExportOutsourceZip"
          loading-text="正在打包外协 ZIP…"
          @click="emit('export-outsource-zip')"
        >
          {{
            isSelectedEquipmentCnc
              ? "数控铣仅建档案（不导出外协刀路包）"
              : "导出外协包 ZIP（DXF + 作业单 PDF + 材料表）…"
          }}
        </ActionButton>

        <div v-if="jobSheetError" class="alert-err">
          作业单 PDF 生成失败：{{ jobSheetError }}
        </div>
        <div v-if="outsourceZipError" class="alert-err">
          外协包导出失败：{{ outsourceZipError }}
        </div>

        <div
          v-if="lastJobSheetResult"
          class="export-result-card"
          data-testid="jobsheet-pdf-export-result"
        >
          <div class="export-result-header">
            <div class="export-title-wrap">
              <span class="export-result-title">
                作业单 PDF 已生成（{{ lastJobSheetResult.page_count }} 页 A4）
              </span>
              <span v-if="lastJobSheetResult.material_unfinalized" class="pill-unfinalized">
                材料未定版
              </span>
            </div>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              @click="emit('copy-text', lastJobSheetResult.file_path)"
            >
              复制路径
            </button>
          </div>
          <div class="export-path-box" :title="lastJobSheetResult.file_path">
            {{ lastJobSheetResult.file_path }}
          </div>
          <div class="kv-grid metric-kv-grid">
            <div class="kv-item">
              <span class="kv-label">任务二维码内容</span>
              <span class="kv-val kv-strong">{{ lastJobSheetResult.qr_content }}</span>
            </div>
            <div class="kv-item">
              <span class="kv-label">设备档案 / 样品照片</span>
              <span class="kv-val">
                {{ lastJobSheetResult.equipment_name }} ·
                {{ lastJobSheetResult.has_sample_photo ? "已嵌入照片" : "无照片" }}
              </span>
            </div>
          </div>
        </div>

        <div
          v-if="lastOutsourceZipResult"
          class="export-result-card"
          data-testid="outsource-zip-export-result"
        >
          <div class="export-result-header">
            <div class="export-title-wrap">
              <span class="export-result-title">
                外协包 ZIP 已导出（{{ lastOutsourceZipResult.archive_entries.length }} 个文件）
              </span>
              <span v-if="lastOutsourceZipResult.material_unfinalized" class="pill-unfinalized">
                材料未定版
              </span>
            </div>
            <button
              type="button"
              class="btn btn-xs btn-subtle"
              @click="emit('copy-text', lastOutsourceZipResult.file_path)"
            >
              复制路径
            </button>
          </div>
          <div class="export-path-box" :title="lastOutsourceZipResult.file_path">
            {{ lastOutsourceZipResult.file_path }}
          </div>
          <div class="zip-entries-list">
            <div
              v-for="entry in lastOutsourceZipResult.archive_entries"
              :key="entry"
              class="zip-entry-item"
            >
              {{ entry }}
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

.export-layout {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.export-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}

.field-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.field-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.task-code-input {
  flex: 1 1 110px;
  max-width: 200px;
  min-width: 0;
  height: 36px;
  padding: 0 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-input);
  color: var(--text-primary);
  font-size: var(--text-sm);
  font-variant-numeric: tabular-nums;
  box-sizing: border-box;
}

.hint-line {
  margin: 0;
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
  color: var(--text-secondary);
}

.divider {
  height: 1px;
  background: var(--border);
  margin: 2px 0;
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

.export-result-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: var(--radius-md);
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
}

.export-result-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.export-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.export-result-title {
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--ok-strong);
}

.export-path-box {
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--ok-border);
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  line-height: 1.4;
  color: var(--text-primary);
  word-break: break-all;
  user-select: all;
}

.kv-grid {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 9px 10px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  min-width: 0;
}

.kv-item {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
}

.kv-label {
  color: var(--text-secondary);
}

.kv-val {
  font-variant-numeric: tabular-nums;
  text-align: right;
  word-break: break-word;
}

.kv-strong {
  font-weight: 600;
  color: var(--text-primary);
}

.text-ok {
  color: var(--ok);
  font-weight: 600;
}

.layered-summary-list {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 4px;
  border-top: 1px solid var(--ok-border);
}

.layered-summary-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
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

.layered-summary-dims {
  font-weight: 600;
  color: var(--text-primary);
}

.layered-summary-meta {
  color: var(--text-secondary);
}

.layered-summary-verts {
  color: var(--ok-strong);
  font-weight: 600;
}

.workshop-export-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.workshop-export-title {
  font-size: var(--text-sm);
  font-weight: 600;
  color: var(--text-primary);
}

.zip-entries-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: 4px;
  border-top: 1px solid var(--ok-border);
  font-family: var(--font-mono);
  font-size: 10.5px;
  color: var(--text-secondary);
}

.zip-entry-item {
  word-break: break-all;
}
</style>
