<script setup lang="ts">
import { computed, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import Overall3DPreview, {
  OVERALL_LAYER_PALETTE,
  type OverallPreviewLayer,
  type OverallPreviewMeshData,
} from "./Overall3DPreview.vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import { runAsyncTask } from "../lib/asyncTask";
import {
  exportVisualHullStl,
  generateVisualHull3D,
  listenVisualHullProgress,
  pickStlSavePath,
  type ContourExtractionResult,
  type LayerPlanResult,
  type ThreeViewKind,
  type VisualHull3DResult,
  type VisualHullLayerValidationItem,
  type VisualHullStlExportResult,
} from "../lib/tauri";

const RESOLUTION_PRESETS_MM = [
  { label: "1.0 mm 精细", value: 1.0 },
  { label: "2.0 mm 默认", value: 2.0 },
  { label: "3.0 mm 快速", value: 3.0 },
  { label: "5.0 mm 粗略", value: 5.0 },
];

const props = defineProps<{
  projectId: number | null;
  projectName: string;
  taskCode: string;
  topHasPhoto: boolean;
  topPxPerMm: number | null;
  topContour: ContourExtractionResult | null;
  frontHasPhoto: boolean;
  frontPxPerMm: number | null;
  frontContour: ContourExtractionResult | null;
  sideHasPhoto: boolean;
  sidePxPerMm: number | null;
  sideContour: ContourExtractionResult | null;
  layerPlan: LayerPlanResult | null;
}>();

const emit = defineEmits<{
  (e: "switch-view", view: ThreeViewKind): void;
}>();

interface ViewReadiness {
  key: ThreeViewKind;
  label: string;
  axisHint: string;
  hasPhoto: boolean;
  calibrated: boolean;
  hasContour: boolean;
  ready: boolean;
  statusText: string;
  dimsText: string | null;
}

const isDemoDataset = computed<boolean>(() => {
  const code = (props.taskCode || "").trim().toUpperCase();
  const name = (props.projectName || "").trim();
  return code.startsWith("DEMO-") || name.includes("【演示】");
});

const viewReadinessList = computed<ViewReadiness[]>(() => {
  const buildItem = (
    key: ThreeViewKind,
    label: string,
    axisHint: string,
    hasPhoto: boolean,
    pxPerMm: number | null,
    contour: ContourExtractionResult | null
  ): ViewReadiness => {
    const calibrated = pxPerMm !== null && Number.isFinite(pxPerMm) && pxPerMm > 0;
    const poly = contour?.base_contour?.polyline_mm ?? [];
    const hasContour = poly.length >= 3;
    const ready = calibrated && hasContour;
    let statusText = "已就绪";
    if (!hasPhoto && !hasContour) {
      statusText = "缺少照片";
    } else if (!calibrated) {
      statusText = "未标定";
    } else if (!hasContour) {
      statusText = "未提取轮廓";
    }
    const bb = contour?.base_contour?.bbox_mm;
    const dimsText = bb ? `${bb.width_mm.toFixed(1)} × ${bb.height_mm.toFixed(1)} mm` : null;
    return { key, label, axisHint, hasPhoto, calibrated, hasContour, ready, statusText, dimsText };
  };

  return [
    buildItem("top", "俯视图", "长宽 XY", props.topHasPhoto, props.topPxPerMm, props.topContour),
    buildItem("front", "正面图", "长高 XZ", props.frontHasPhoto, props.frontPxPerMm, props.frontContour),
    buildItem("side", "侧面图", "宽高 YZ", props.sideHasPhoto, props.sidePxPerMm, props.sideContour),
  ];
});

const missingViews = computed<ViewReadiness[]>(() =>
  viewReadinessList.value.filter((v) => !v.ready)
);

const allThreeViewsReady = computed<boolean>(() => missingViews.value.length === 0);

const missingPromptText = computed<string | null>(() => {
  if (allThreeViewsReady.value) return null;
  const parts = missingViews.value.map((v) => `${v.label}（${v.statusText}）`);
  return `缺少必要视图或标定：${parts.join("、")}。请补齐三视图标定与轮廓后再生成近似三维预览。`;
});

// Generation & export state
const voxelSizeMm = ref<number>(2.0);
const generating = ref<boolean>(false);
const progressPercent = ref<number>(0);
const progressStage = ref<string>("");
const errorMessage = ref<string | null>(null);
const hullResult = ref<VisualHull3DResult | null>(null);
const resultSignature = ref<string | null>(null);
const exportingStl = ref<boolean>(false);
const lastStlExport = ref<VisualHullStlExportResult | null>(null);

// Shared preview interaction state
const isolateLayerIndex = ref<number | null>(null);
const selectedValidationLayerIndex = ref<number | null>(null);
const deviationDetailsExpanded = ref<boolean>(false);

const inputSignature = computed<string>(() => {
  const topLen = props.topContour?.base_contour.polyline_mm.length ?? 0;
  const topW = props.topContour?.base_contour.bbox_mm.width_mm ?? 0;
  const frontLen = props.frontContour?.base_contour.polyline_mm.length ?? 0;
  const frontH = props.frontContour?.base_contour.bbox_mm.height_mm ?? 0;
  const sideLen = props.sideContour?.base_contour.polyline_mm.length ?? 0;
  const sideH = props.sideContour?.base_contour.bbox_mm.height_mm ?? 0;
  const layersKey = (props.layerPlan?.layers ?? [])
    .map((l) => `${l.layer_index}:${l.scale_x_ratio}:${l.scale_y_ratio}:${l.offset_mm}:${l.z_end_mm}`)
    .join("|");
  return `${props.projectId}|${topLen}:${topW}:${props.topPxPerMm}|${frontLen}:${frontH}:${props.frontPxPerMm}|${sideLen}:${sideH}:${props.sidePxPerMm}|${layersKey}`;
});

const isStaleResult = computed<boolean>(
  () => Boolean(hullResult.value && resultSignature.value && resultSignature.value !== inputSignature.value)
);

const validationLayers = computed<VisualHullLayerValidationItem[]>(
  () => hullResult.value?.layer_validation.layers ?? []
);

const activeValidationLayer = computed<VisualHullLayerValidationItem | null>(() => {
  const list = validationLayers.value;
  if (!list.length) return null;
  if (selectedValidationLayerIndex.value !== null) {
    const found = list.find((l) => l.layer_index === selectedValidationLayerIndex.value);
    if (found) return found;
  }
  return list[0];
});

function layerColorHex(layerIndex: number): string {
  return OVERALL_LAYER_PALETTE[(Math.max(1, layerIndex) - 1) % OVERALL_LAYER_PALETTE.length];
}

// Map visual hull result into shared Overall3DPreview props
const photoOverallMesh = computed<OverallPreviewMeshData | null>(() => {
  const res = hullResult.value;
  if (!res) return null;
  return {
    verticesF32B64: res.mesh.vertices_f32_b64,
    indicesU32B64: res.mesh.indices_u32_b64,
    originalTriangleCount: res.mesh.triangle_count,
    previewTriangleCount: res.mesh.triangle_count,
    isDecimated: false,
    metaNote: `估算精度 ${res.voxel_size_mm} mm · 约 ${res.approx_volume_cm3.toFixed(1)} cm³`,
  };
});

const photoOverallLayers = computed<OverallPreviewLayer[]>(() =>
  validationLayers.value.map((ly) => ({
    layerIndex: ly.layer_index,
    layerCode: ly.layer_code,
    zStartMm: ly.z_start_mm,
    zEndMm: ly.z_end_mm,
    thicknessMm: Math.max(1, ly.z_end_mm - ly.z_start_mm),
    offsetMm: ly.offset_mm,
    contourCenteredMm: ly.design_centered_mm,
    sectionCenteredMm: ly.hull_section_centered_mm,
    contourWidthMm: ly.design_width_mm,
    contourDepthMm: ly.design_depth_mm,
    sectionWidthMm: ly.hull_width_mm,
    sectionDepthMm: ly.hull_depth_mm,
    maxDeviationMm: ly.max_deviation_mm,
    exceedsThreshold: ly.exceeds_threshold,
    warningMessage: ly.warning_message,
  }))
);

// Converged 1-line deviation conclusion + clear demo-data vs calibration distinction
const crossViewDiffs = computed(() => {
  const res = hullResult.value;
  if (!res) return { hasMismatch: false, maxDiffMm: 0 };
  const mv = res.measured_views_mm;
  const dx = Math.abs(mv.top_width_x_mm - mv.front_width_x_mm);
  const dy = Math.abs(mv.top_depth_y_mm - mv.side_width_y_mm);
  const dz = Math.abs(mv.front_height_z_mm - mv.side_height_z_mm);
  const maxDiffMm = Math.max(dx, dy, dz);
  return {
    hasMismatch: maxDiffMm > res.bbox_deviation_mm.threshold_mm,
    maxDiffMm,
  };
});

const deviationSummary = computed(() => {
  const res = hullResult.value;
  if (!res) return null;

  const threshold = res.bbox_deviation_mm.threshold_mm;
  const bboxMax = res.bbox_deviation_mm.max_abs_deviation_mm;
  const bboxOk = res.bbox_deviation_mm.within_threshold;
  const warnLayers = res.layer_validation.warning_count;
  const totalLayers = res.layer_validation.layer_count;
  const crossMismatch = crossViewDiffs.value.hasMismatch;

  const isOk = bboxOk && warnLayers === 0 && !crossMismatch && res.warnings.length === 0;

  let conclusion = "";
  if (isOk) {
    conclusion =
      totalLayers > 0
        ? `尺寸核对通过：整体包围盒与全部 ${totalLayers} 层内衬偏差均在 ${threshold} mm 以内。`
        : `尺寸核对通过：整体包围盒与三视图实测偏差均在 ${threshold} mm 以内。`;
  } else {
    const bits: string[] = [];
    if (!bboxOk) {
      bits.push(`整体尺寸最大偏差 ${bboxMax.toFixed(1)} mm`);
    }
    if (crossMismatch) {
      bits.push(
        isDemoDataset.value
          ? `三视图存在尺寸差异（演示数据固有差异，最大 ${crossViewDiffs.value.maxDiffMm.toFixed(1)} mm）`
          : `三视图实测尺寸不一致（最大相差 ${crossViewDiffs.value.maxDiffMm.toFixed(1)} mm，请复核标定）`
      );
    }
    if (warnLayers > 0) {
      bits.push(`${warnLayers}/${totalLayers} 层内衬偏差超 ${threshold} mm`);
    }
    if (bits.length === 0) {
      bits.push(`共 ${res.warnings.length} 条核对提示`);
    }
    conclusion = `尺寸核对提示：${bits.join("；")}。`;
  }

  let causeNote: string | null = null;
  if (crossMismatch && isDemoDataset.value) {
    causeNote =
      "原因判定（演示数据问题，非标定故障）：当前为系统内置演示样件，三视图由示意图形合成，各视角之间存在固有尺寸差异；真实文物拍摄若出现同类提醒，请优先复核三视图标定尺与相机垂直度。";
  } else if (crossMismatch) {
    causeNote =
      "原因判定（标定或拍摄角度问题）：俯视、正面、侧面实测尺寸相差超过 5 mm，通常是某视角标定比例不准、拍摄倾斜或器物摆放方向不一致所致，请返回对应视图复核标定与轮廓。";
  } else if (warnLayers > 0) {
    causeNote =
      "原因判定（分层缩放或标定偏差）：部分高度层的估算轮廓与分层内衬偏差超过 5 mm，建议在右侧核对对应层的轮廓尺寸或复核侧面/正面标定。";
  }

  const detailItems: string[] = [...res.warnings];
  if (detailItems.length === 0) {
    detailItems.push(
      `三视图参考尺寸：长 ${res.measured_views_mm.reference_x_mm.toFixed(1)} × 宽 ${res.measured_views_mm.reference_y_mm.toFixed(1)} × 高 ${res.measured_views_mm.reference_z_mm.toFixed(1)} mm。`
    );
  }

  return {
    isOk,
    conclusion,
    causeNote,
    detailItems,
    warningCount: res.warnings.length,
  };
});

// Reset cleanly when switching projects
watch(
  () => props.projectId,
  () => {
    hullResult.value = null;
    resultSignature.value = null;
    errorMessage.value = null;
    lastStlExport.value = null;
    isolateLayerIndex.value = null;
    selectedValidationLayerIndex.value = null;
    deviationDetailsExpanded.value = false;
  }
);

async function handleGenerate(): Promise<void> {
  if (!allThreeViewsReady.value) {
    errorMessage.value = missingPromptText.value;
    return;
  }
  const vs = Number(voxelSizeMm.value);
  if (!Number.isFinite(vs) || vs < 0.5 || vs > 10.0) {
    errorMessage.value = "估算精度必须在 0.5–10.0 mm 之间（默认 2.0 mm）。";
    return;
  }

  generating.value = true;
  errorMessage.value = null;
  progressPercent.value = 5;
  progressStage.value = "正在提交三视图轮廓…";

  const cleanupHolder: { unlisten: (() => void) | null } = { unlisten: null };
  try {
    await runAsyncTask(
      {
        key: "capture:visual-hull-3d",
        label: "正在生成三视图近似三维预览…",
        delayMs: 300,
        initialProgress: 5,
        errorTitle: "近似三维预览生成失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async (ctx) => {
        cleanupHolder.unlisten = await listenVisualHullProgress((ev) => {
          progressPercent.value = ev.percent;
          progressStage.value = ev.stage;
          ctx.setProgress(ev.percent, ev.stage);
        });

        const res = await generateVisualHull3D({
          topPolylineMm: props.topContour?.base_contour.polyline_mm ?? null,
          frontPolylineMm: props.frontContour?.base_contour.polyline_mm ?? null,
          sidePolylineMm: props.sideContour?.base_contour.polyline_mm ?? null,
          voxelSizeMm: vs,
          topPxPerMm: props.topPxPerMm,
          frontPxPerMm: props.frontPxPerMm,
          sidePxPerMm: props.sidePxPerMm,
          topCalibrated: Boolean(props.topPxPerMm && props.topPxPerMm > 0),
          frontCalibrated: Boolean(props.frontPxPerMm && props.frontPxPerMm > 0),
          sideCalibrated: Boolean(props.sidePxPerMm && props.sidePxPerMm > 0),
          layerPlan: props.layerPlan,
        });

        hullResult.value = res;
        resultSignature.value = inputSignature.value;
        lastStlExport.value = null;
        isolateLayerIndex.value = null;
        selectedValidationLayerIndex.value = res.layer_validation.layers[0]?.layer_index ?? null;
        deviationDetailsExpanded.value = false;
        progressPercent.value = 100;
        progressStage.value = "近似三维预览已生成";
      }
    );
  } finally {
    cleanupHolder.unlisten?.();
    generating.value = false;
  }
}

async function handleExportStl(): Promise<void> {
  if (!hullResult.value || exportingStl.value) return;
  exportingStl.value = true;
  errorMessage.value = null;
  try {
    const prefix = (props.taskCode || props.projectName || "PackStudio").trim();
    const defaultName = `${prefix}_近似模型-三视图生成-非测量级.stl`;
    const savePath = await pickStlSavePath(defaultName);
    if (!savePath) return;

    await runAsyncTask(
      {
        key: "capture:export-visual-hull-stl",
        label: "正在导出近似三维模型 STL…",
        errorTitle: "导出近似 STL 失败",
        successToast: (res) =>
          res ? `已导出近似 STL：${res.filename}（非测量级，不作为切割依据）` : null,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const exp = await exportVisualHullStl({
          outputPath: savePath,
          verticesF32B64: hullResult.value!.mesh.vertices_f32_b64,
          indicesU32B64: hullResult.value!.mesh.indices_u32_b64,
          projectName: props.projectName,
          taskCode: props.taskCode,
        });
        lastStlExport.value = exp;
        return exp;
      }
    );
  } finally {
    exportingStl.value = false;
  }
}

function selectAndIsolateLayer(layerIndex: number): void {
  selectedValidationLayerIndex.value = layerIndex;
  if (isolateLayerIndex.value === layerIndex) {
    isolateLayerIndex.value = null;
  } else {
    isolateLayerIndex.value = layerIndex;
  }
}

// 2D Cross-Section Overlay Comparison SVG helpers
const overlaySvgMetrics = computed(() => {
  const ly = activeValidationLayer.value;
  if (!ly) return null;
  const allPts: [number, number][] = [
    ...ly.hull_section_centered_mm,
    ...ly.hull_section_offset_centered_mm,
    ...ly.design_centered_mm,
  ];
  if (allPts.length === 0) return null;

  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const [x, y] of allPts) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  const span = Math.max(20, maxX - minX, maxY - minY);
  const pad = span * 0.14;
  const cx = 0.5 * (minX + maxX);
  const cy = 0.5 * (minY + maxY);
  const half = span * 0.5 + pad;
  const vb = `${(cx - half).toFixed(2)} ${(cy - half).toFixed(2)} ${(half * 2).toFixed(2)} ${(half * 2).toFixed(2)}`;

  const toPoints = (pts: [number, number][]) =>
    pts.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(" ");

  return {
    viewBox: vb,
    strokeWidth: Math.max(0.7, span * 0.011),
    hullPoints: toPoints(ly.hull_section_centered_mm),
    hullOffsetPoints: toPoints(ly.hull_section_offset_centered_mm),
    designPoints: toPoints(ly.design_centered_mm),
    dashArray: `${(span * 0.025).toFixed(1)} ${(span * 0.018).toFixed(1)}`,
  };
});

function formatSignedMm(val: number | null): string {
  if (val === null || !Number.isFinite(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(1)} mm`;
}
</script>

<template>
  <div class="vh-workspace" data-testid="visual-hull-3d-workspace">
    <!-- Left Main Shared Overall 3D Preview Card -->
    <div class="vh-main-col">
      <Overall3DPreview
        mode="photo"
        title="总体预览"
        card-test-id="photo-overall-preview-card"
        canvas-test-id="vh-3d-canvas"
        isolate-test-id-prefix="vh"
        notice-test-id="vh-disclaimer-banner"
        notice-text="近似预览，非测量级，严禁作为切割依据 — 由三视图轮廓估算外形，凹陷与内部空腔无法还原，贵重或复杂器物请优先使用三维扫描。"
        :mesh="photoOverallMesh"
        :bbox-mm="hullResult?.model_bbox_mm ?? null"
        :layers="photoOverallLayers"
        :has-data="Boolean(hullResult)"
        :loading="generating"
        loading-text="正在根据三视图生成近似三维预览…"
        empty-title="生成近似三维预览后即可核对整体与分层"
        empty-description="补齐俯视图、正面图、侧面图并完成标定与轮廓提取后，点击上方「一键生成近似三维模型」即可核对三维外形、各层内衬与偏差。"
        empty-note="近似预览，非测量级，严禁作为切割依据。"
        v-model:isolate-layer-index="isolateLayerIndex"
        :selected-layer-index="selectedValidationLayerIndex"
        @select-layer="(idx) => (selectedValidationLayerIndex = idx)"
      >
        <template #before-controls>
          <!-- Three-View Readiness Strip -->
          <div class="vh-readiness-bar" data-testid="vh-readiness-bar">
            <div
              v-for="item in viewReadinessList"
              :key="item.key"
              :class="['vh-view-chip', item.ready ? 'pill-ok' : 'pill-err']"
              :data-testid="`vh-view-status-${item.key}`"
            >
              <span class="vh-chip-dot" />
              <span class="vh-chip-label">{{ item.label }}（{{ item.axisHint }}）</span>
              <span class="vh-chip-state">
                {{ item.ready ? item.dimsText || "已就绪" : item.statusText }}
              </span>
              <button
                v-if="!item.ready"
                type="button"
                class="vh-jump-btn"
                @click="emit('switch-view', item.key)"
              >
                去补齐
              </button>
            </div>
          </div>

          <!-- Missing view / error / stale notices -->
          <div v-if="missingPromptText" class="vh-missing-alert" data-testid="vh-missing-view-alert">
            {{ missingPromptText }}
          </div>
          <div
            v-if="errorMessage && errorMessage !== missingPromptText"
            class="vh-error-alert"
            data-testid="vh-error-alert"
          >
            {{ errorMessage }}
          </div>
          <div v-if="isStaleResult" class="vh-stale-alert">
            三视图轮廓或分层方案已更新，请重新点击「重新生成近似三维模型」同步核对结果。
          </div>

          <!-- Action & Resolution Toolbar (unified capture-flow.css control sizes) -->
          <div class="vh-controls-bar">
            <div class="vh-controls-group">
              <span class="capture-field">估算精度</span>
              <div class="unit-input vh-res-unit">
                <input
                  v-model.number="voxelSizeMm"
                  type="number"
                  min="0.5"
                  max="10"
                  step="0.5"
                  :disabled="generating"
                  data-testid="vh-voxel-size-input"
                  aria-label="估算精度（毫米）"
                />
                <span class="unit-suffix">mm</span>
              </div>
              <div class="chip-row vh-preset-chips">
                <button
                  v-for="p in RESOLUTION_PRESETS_MM"
                  :key="p.value"
                  type="button"
                  class="chip-btn"
                  :class="{ active: Math.abs(voxelSizeMm - p.value) < 1e-6 }"
                  :disabled="generating"
                  @click="voxelSizeMm = p.value"
                >
                  {{ p.label }}
                </button>
              </div>
            </div>

            <div class="vh-controls-group">
              <ActionButton
                type="button"
                class="btn btn-primary"
                :loading="generating"
                :disabled="!allThreeViewsReady"
                loading-text="生成中…"
                data-testid="vh-generate-btn"
                @click="handleGenerate"
              >
                {{ hullResult ? "重新生成近似三维模型" : "一键生成近似三维模型" }}
              </ActionButton>
              <ActionButton
                type="button"
                class="btn btn-secondary"
                :loading="exportingStl"
                :disabled="!hullResult || generating"
                loading-text="导出中…"
                data-testid="vh-export-stl-btn"
                @click="handleExportStl"
              >
                导出近似 STL
              </ActionButton>
            </div>
          </div>

          <!-- Live Progress Strip -->
          <div v-if="generating" class="vh-progress-strip" data-testid="vh-progress-strip">
            <div class="vh-progress-header">
              <span>{{ progressStage || "正在生成近似三维预览…" }}</span>
              <strong>{{ progressPercent }}%</strong>
            </div>
            <div class="vh-progress-track">
              <div class="vh-progress-fill" :style="{ width: `${progressPercent}%` }" />
            </div>
          </div>

          <!-- Converged Top 1-Line Deviation Conclusion + Expandable Details (No Wall of Yellow) -->
          <div
            v-if="hullResult && deviationSummary"
            :class="['overall-deviation-bar', deviationSummary.isOk ? 'is-ok' : 'is-warn']"
            data-testid="vh-deviation-summary"
          >
            <div class="overall-deviation-head">
              <span class="overall-deviation-summary">{{ deviationSummary.conclusion }}</span>
              <button
                type="button"
                class="overall-deviation-toggle"
                data-testid="vh-deviation-details-toggle"
                :aria-expanded="deviationDetailsExpanded"
                @click="deviationDetailsExpanded = !deviationDetailsExpanded"
              >
                {{
                  deviationDetailsExpanded
                    ? "收起明细 ▴"
                    : `查看明细（${deviationSummary.detailItems.length}）▾`
                }}
              </button>
            </div>
            <div
              v-if="deviationDetailsExpanded"
              class="overall-deviation-details"
              data-testid="vh-deviation-details"
            >
              <div
                v-if="deviationSummary.causeNote"
                class="overall-deviation-cause"
                data-testid="vh-deviation-cause-note"
              >
                {{ deviationSummary.causeNote }}
              </div>
              <ul class="overall-deviation-list">
                <li v-for="(item, idx) in deviationSummary.detailItems" :key="idx">
                  {{ item }}
                </li>
              </ul>
            </div>
          </div>
        </template>
      </Overall3DPreview>
    </div>

    <!-- Right Resizable Analysis & Layer Validation Pane -->
    <ResizableRightPane
      storage-key="visual-hull-3d-pane-width"
      :default-width="400"
      :min-width="320"
      :max-width="620"
      title="尺寸核对与导出"
    >
      <div class="vh-side-content">
        <!-- 1. Bounding Box vs Three-View Measured Dimensions -->
        <section class="capture-panel vh-side-card" data-testid="vh-bbox-deviation-card">
          <div class="capture-panel-head">
            <h3>整体尺寸核对（mm）</h3>
            <span
              v-if="hullResult"
              :class="hullResult.bbox_deviation_mm.within_threshold ? 'pill-ok' : 'pill-warn'"
              data-testid="vh-bbox-status-badge"
            >
              {{
                hullResult.bbox_deviation_mm.within_threshold
                  ? `偏差 ≤ ${hullResult.bbox_deviation_mm.threshold_mm} mm`
                  : `最大偏差 ${hullResult.bbox_deviation_mm.max_abs_deviation_mm.toFixed(1)} mm`
              }}
            </span>
          </div>

          <p v-if="!hullResult" class="capture-lead">
            生成近似三维预览后，此处对照三视图实测尺寸与估算模型的长宽高偏差。
          </p>

          <template v-else>
            <table class="vh-table">
              <thead>
                <tr>
                  <th>轴向</th>
                  <th>三视图实测</th>
                  <th>近似模型</th>
                  <th>偏差 Δ</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>长 X</td>
                  <td>{{ hullResult.measured_views_mm.reference_x_mm.toFixed(1) }} mm</td>
                  <td>{{ hullResult.model_bbox_mm.length_x_mm.toFixed(1) }} mm</td>
                  <td :class="{ 'vh-text-warn': hullResult.bbox_deviation_mm.abs_dx_mm > 5 }">
                    {{ formatSignedMm(hullResult.bbox_deviation_mm.dx_mm) }}
                  </td>
                </tr>
                <tr>
                  <td>宽 Y</td>
                  <td>{{ hullResult.measured_views_mm.reference_y_mm.toFixed(1) }} mm</td>
                  <td>{{ hullResult.model_bbox_mm.width_y_mm.toFixed(1) }} mm</td>
                  <td :class="{ 'vh-text-warn': hullResult.bbox_deviation_mm.abs_dy_mm > 5 }">
                    {{ formatSignedMm(hullResult.bbox_deviation_mm.dy_mm) }}
                  </td>
                </tr>
                <tr>
                  <td>高 Z</td>
                  <td>{{ hullResult.measured_views_mm.reference_z_mm.toFixed(1) }} mm</td>
                  <td>{{ hullResult.model_bbox_mm.height_z_mm.toFixed(1) }} mm</td>
                  <td :class="{ 'vh-text-warn': hullResult.bbox_deviation_mm.abs_dz_mm > 5 }">
                    {{ formatSignedMm(hullResult.bbox_deviation_mm.dz_mm) }}
                  </td>
                </tr>
              </tbody>
            </table>

            <div class="vh-cross-view-meta">
              <span>俯视 {{ hullResult.measured_views_mm.top_width_x_mm.toFixed(1) }}×{{ hullResult.measured_views_mm.top_depth_y_mm.toFixed(1) }} mm</span>
              <span>正面 {{ hullResult.measured_views_mm.front_width_x_mm.toFixed(1) }}×{{ hullResult.measured_views_mm.front_height_z_mm.toFixed(1) }} mm</span>
              <span>侧面 {{ hullResult.measured_views_mm.side_width_y_mm.toFixed(1) }}×{{ hullResult.measured_views_mm.side_height_z_mm.toFixed(1) }} mm</span>
            </div>
          </template>
        </section>

        <!-- 2. Per-Layer Cross-Section Validation (Clean neutral cards; no full-pane yellow fill) -->
        <section class="capture-panel vh-side-card" data-testid="vh-layer-validation-card">
          <div class="capture-panel-head">
            <h3>逐层截面核对</h3>
            <span
              v-if="hullResult && validationLayers.length > 0"
              :class="hullResult.layer_validation.warning_count === 0 ? 'pill-ok' : 'pill-warn'"
              data-testid="vh-layer-validation-badge"
            >
              {{
                hullResult.layer_validation.warning_count === 0
                  ? "全部层 ≤ 5 mm"
                  : `${hullResult.layer_validation.warning_count} 层偏差 > 5 mm`
              }}
            </span>
          </div>

          <p v-if="!hullResult" class="capture-lead">
            生成近似三维预览后，可逐层比对估算截面与当前分层内衬轮廓；偏差超 5 mm 时以徽标标示。
          </p>

          <p v-else-if="validationLayers.length === 0" class="capture-lead">
            当前项目尚未生成分层内衬，请先在「俯视图」中生成分层后再做逐层比对。
          </p>

          <template v-else>
            <div class="vh-layer-rows">
              <button
                v-for="ly in validationLayers"
                :key="ly.layer_index"
                type="button"
                class="vh-layer-row"
                :class="{ selected: activeValidationLayer?.layer_index === ly.layer_index }"
                :data-testid="`vh-layer-row-${ly.layer_index}`"
                @click="selectedValidationLayerIndex = ly.layer_index"
              >
                <div class="vh-layer-row-top">
                  <span class="vh-layer-title">
                    <span class="overall-swatch" :style="{ background: layerColorHex(ly.layer_index) }" />
                    <strong>{{ ly.layer_code }}</strong>
                    <span class="vh-z-range">{{ ly.z_start_mm }}–{{ ly.z_end_mm }} mm</span>
                  </span>
                  <span :class="ly.exceeds_threshold ? 'pill-warn' : 'pill-ok'">
                    {{
                      ly.max_deviation_mm !== null
                        ? `偏差 ${ly.max_deviation_mm.toFixed(1)} mm`
                        : "无截面"
                    }}
                  </span>
                </div>
                <div class="vh-layer-row-sub">
                  <span>模型 {{ ly.hull_width_mm.toFixed(1) }}×{{ ly.hull_depth_mm.toFixed(1) }} mm</span>
                  <span>内衬 {{ ly.design_width_mm.toFixed(1) }}×{{ ly.design_depth_mm.toFixed(1) }} mm（+{{ ly.offset_mm }}mm）</span>
                </div>
              </button>
            </div>

            <!-- 2D Cross-Section Overlay Comparison SVG -->
            <div v-if="activeValidationLayer && overlaySvgMetrics" class="vh-overlay-box">
              <div class="vh-overlay-header">
                <strong>{{ activeValidationLayer.layer_code }} 截面叠加（XY · mm）</strong>
                <button
                  type="button"
                  class="overall-iso-btn"
                  @click="selectAndIsolateLayer(activeValidationLayer.layer_index)"
                >
                  {{ isolateLayerIndex === activeValidationLayer.layer_index ? "取消三维隔离" : "三维隔离此层" }}
                </button>
              </div>

              <div
                v-if="activeValidationLayer.warning_message"
                class="vh-selected-warn-note"
              >
                {{ activeValidationLayer.warning_message }}
              </div>

              <svg
                class="vh-overlay-svg"
                :viewBox="overlaySvgMetrics.viewBox"
                preserveAspectRatio="xMidYMid meet"
                data-testid="vh-layer-overlay-svg"
              >
                <polygon
                  v-if="overlaySvgMetrics.hullPoints"
                  :points="overlaySvgMetrics.hullPoints"
                  fill="rgba(37, 99, 235, 0.14)"
                  stroke="#2563eb"
                  :stroke-width="overlaySvgMetrics.strokeWidth"
                />
                <polygon
                  v-if="overlaySvgMetrics.hullOffsetPoints"
                  :points="overlaySvgMetrics.hullOffsetPoints"
                  fill="none"
                  stroke="#0d9488"
                  :stroke-width="overlaySvgMetrics.strokeWidth * 0.9"
                  :stroke-dasharray="overlaySvgMetrics.dashArray"
                />
                <polygon
                  v-if="overlaySvgMetrics.designPoints"
                  :points="overlaySvgMetrics.designPoints"
                  fill="none"
                  :stroke="activeValidationLayer.exceeds_threshold ? '#d97706' : '#c8402a'"
                  :stroke-width="overlaySvgMetrics.strokeWidth * 1.15"
                />
              </svg>

              <div class="vh-overlay-legend">
                <span><i class="leg-line leg-hull" /> 模型截面</span>
                <span><i class="leg-line leg-exp" /> 加间隙参考</span>
                <span>
                  <i
                    class="leg-line"
                    :class="activeValidationLayer.exceeds_threshold ? 'leg-warn' : 'leg-design'"
                  />
                  内衬轮廓
                </span>
              </div>
            </div>
          </template>
        </section>

        <!-- 3. STL Export Result & Boundary Notice -->
        <section class="capture-panel vh-side-card">
          <div class="capture-panel-head">
            <h3>近似模型导出说明</h3>
          </div>
          <p class="capture-lead">
            导出为毫米单位 STL，文件名自动标注<strong>「近似模型-三视图生成-非测量级」</strong>，仅用于留档与沟通参考，严禁作为切割依据。
          </p>
          <div v-if="lastStlExport" class="vh-export-receipt" data-testid="vh-stl-export-receipt">
            <div><strong>已导出：</strong>{{ lastStlExport.filename }}</div>
            <div class="vh-export-path">{{ lastStlExport.output_path }}</div>
            <div>
              {{ lastStlExport.triangle_count.toLocaleString() }} 三角面 ·
              {{ (lastStlExport.file_size_bytes / 1024).toFixed(1) }} KB ·
              {{ lastStlExport.bbox_mm.length_x_mm.toFixed(1) }} ×
              {{ lastStlExport.bbox_mm.width_y_mm.toFixed(1) }} ×
              {{ lastStlExport.bbox_mm.height_z_mm.toFixed(1) }} mm
            </div>
          </div>
        </section>
      </div>
    </ResizableRightPane>
  </div>
</template>

<style scoped>
.vh-workspace {
  display: flex;
  flex: 1;
  min-height: 0;
  gap: 0;
  background: var(--bg-app);
}

.vh-main-col {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 0 var(--space-3) var(--space-3) 0;
  overflow-y: auto;
}

.vh-readiness-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.vh-view-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  border: 1px solid transparent;
}

.vh-chip-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  flex-shrink: 0;
}

.vh-chip-label {
  font-weight: 600;
}

.vh-chip-state {
  font-variant-numeric: tabular-nums;
}

.vh-jump-btn {
  appearance: none;
  border: 1px solid var(--err);
  background: var(--bg-surface);
  color: var(--err);
  border-radius: var(--radius-xs);
  padding: 1px 7px;
  font-size: var(--text-xs);
  font-weight: 600;
  cursor: pointer;
}

.vh-jump-btn:hover {
  background: var(--err-soft);
}

.vh-missing-alert,
.vh-error-alert {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  font-size: var(--text-xs);
  font-weight: 500;
  line-height: 1.45;
}

.vh-stale-alert {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  border-radius: var(--radius-md);
  padding: 6px 12px;
  font-size: var(--text-xs);
}

.vh-controls-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.vh-controls-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.vh-res-unit {
  width: 108px !important;
}

.vh-preset-chips {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 4px;
}

.vh-preset-chips .chip-btn {
  flex: 0 0 auto;
  padding: 0 8px;
}

.vh-progress-strip {
  background: var(--bg-subtle);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vh-progress-header {
  display: flex;
  justify-content: space-between;
  font-size: var(--text-xs);
  color: var(--text-primary);
}

.vh-progress-track {
  height: 6px;
  border-radius: var(--radius-pill);
  background: var(--border);
  overflow: hidden;
}

.vh-progress-fill {
  height: 100%;
  background: var(--accent);
  transition: width 0.16s ease;
}

.vh-side-content {
  display: flex;
  flex-direction: column;
  gap: var(--space-3);
  padding: 0 var(--space-3) var(--space-5);
}

.vh-side-card {
  gap: var(--space-2);
}

.vh-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.vh-table th,
.vh-table td {
  padding: 6px 6px;
  border-bottom: 1px solid var(--border-subtle);
  text-align: right;
}

.vh-table th:first-child,
.vh-table td:first-child {
  text-align: left;
  font-weight: 600;
}

.vh-text-warn {
  color: var(--warn-strong);
  font-weight: 700;
}

.vh-cross-view-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.vh-layer-rows {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vh-layer-row {
  appearance: none;
  text-align: left;
  border: 1px solid var(--border);
  background: var(--bg-app);
  border-radius: var(--radius-md);
  padding: 8px 10px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: border-color 0.12s ease, background-color 0.12s ease;
}

.vh-layer-row:hover {
  border-color: var(--border-strong);
}

.vh-layer-row.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.vh-layer-row-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--text-xs);
}

.vh-layer-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.vh-z-range {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.vh-layer-row-sub {
  display: flex;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.vh-overlay-box {
  border-top: 1px solid var(--border-subtle);
  padding-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.vh-overlay-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--text-xs);
}

.vh-selected-warn-note {
  font-size: var(--text-xs);
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  padding: 6px 8px;
  line-height: 1.45;
}

.vh-overlay-svg {
  width: 100%;
  height: 170px;
  background: var(--bg-app);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}

.vh-overlay-legend {
  display: flex;
  justify-content: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.leg-line {
  display: inline-block;
  width: 14px;
  height: 2px;
  vertical-align: middle;
  margin-right: 4px;
}

.leg-hull {
  background: #2563eb;
}

.leg-exp {
  border-top: 2px dashed #0d9488;
  height: 0;
}

.leg-design {
  background: var(--accent);
}

.leg-warn {
  background: var(--warn);
}

.vh-export-receipt {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
  font-size: var(--text-xs);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.vh-export-path {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  word-break: break-all;
}
</style>
