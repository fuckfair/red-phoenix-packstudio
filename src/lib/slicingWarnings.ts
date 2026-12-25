import type { LayerPlanResult, LayerSliceMm } from "./tauri";

/**
 * Unconditional policy sentences emitted by current and historical sidecar releases.
 * Filtered out everywhere when loading historical SQLite `layer_design_json` so
 * normal legacy scan tasks never show false-positive slicing anomaly warnings.
 */
export const LEGACY_SLICE_POLICY_NOTES: ReadonlySet<string> = new Set([
  "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。",
  "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面采用二维凸包外包合并。",
  "模型尚未保存摆正姿态，已按当前导入方向沿 Z 轴切片；建议先完成摆正。",
  "模型未应用非零摆正旋转，已按当前导入方向沿 Z 轴切片；建议先核对摆正姿态。",
]);

export function isLegacySlicePolicyNote(text: string | null | undefined): boolean {
  if (!text) return false;
  return LEGACY_SLICE_POLICY_NOTES.has(text.trim());
}

function isLegacyEmptyFallbackText(text: string | null | undefined): boolean {
  if (!text || isLegacySlicePolicyNote(text)) return false;
  return text.includes("无有效截面") || text.includes("沿用相邻层");
}

function isLegacyMultiComponentText(text: string | null | undefined): boolean {
  if (!text || isLegacySlicePolicyNote(text)) return false;
  return text.includes("不连通") || text.includes("凸包外包");
}

export interface LayerSlicingBadge {
  kind: "empty" | "multi" | "minor";
  label: string;
}

export interface LayerSlicingAlertInfo {
  layerIndex: number;
  layerCode: string;
  isEmptyFallback: boolean;
  fallbackFromLayerIndex: number | null;
  fallbackFromLayerCode: string | null;
  isMultiComponent: boolean;
  componentCount: number | null;
  majorComponentCount: number | null;
  mergeStrategy: "convex_hull" | "none" | null;
  droppedMinorComponentCount: number;
  /** True for contour-altering anomalies (empty fallback or multi-component convex-hull merge). */
  hasWarning: boolean;
  chipBadges: LayerSlicingBadge[];
  /** Exact deduplicated warnings for this layer (never duplicates multi-component + layer.warning). */
  warningMessages: string[];
  /** Separate diagnostic note for excluded minor islands (distinct from multi-component hull merge). */
  minorDiagnosticMessage: string | null;
  /** Concise 1-line summary for Overall3DPreview tooltip & HUD. */
  summaryWarning: string | null;
}

/**
 * Parse structured & legacy slicing alert metadata for a single layer.
 * Single source of truth used by ScanLayerPreview, Overall3DPreview, and Step 3 banners.
 */
export function getLayerSlicingAlert(layer: LayerSliceMm): LayerSlicingAlertInfo {
  const layerIndex = layer.layer_index;
  const layerCode = layer.layer_code || `L${layerIndex}`;
  const rawWarn = typeof layer.warning === "string" ? layer.warning.trim() : "";

  const isEmptyFallback =
    layer.is_empty_fallback !== undefined
      ? Boolean(layer.is_empty_fallback)
      : isLegacyEmptyFallbackText(rawWarn);

  const fallbackFromLayerIndex =
    typeof layer.fallback_from_layer_index === "number" && Number.isFinite(layer.fallback_from_layer_index)
      ? layer.fallback_from_layer_index
      : null;
  const fallbackFromLayerCode =
    layer.fallback_from_layer_code && layer.fallback_from_layer_code.trim()
      ? layer.fallback_from_layer_code.trim()
      : fallbackFromLayerIndex !== null
        ? `L${fallbackFromLayerIndex}`
        : null;

  const isMultiComponent =
    layer.is_multi_component !== undefined
      ? Boolean(layer.is_multi_component)
      : isLegacyMultiComponentText(rawWarn);

  const componentCount =
    typeof layer.component_count === "number" && Number.isFinite(layer.component_count)
      ? layer.component_count
      : null;
  const majorComponentCount =
    typeof layer.major_component_count === "number" && Number.isFinite(layer.major_component_count)
      ? layer.major_component_count
      : null;
  const mergeStrategy: "convex_hull" | "none" | null =
    layer.merge_strategy === "convex_hull" || isMultiComponent
      ? "convex_hull"
      : layer.merge_strategy === "none"
        ? "none"
        : null;
  const droppedMinorComponentCount =
    typeof layer.dropped_minor_component_count === "number" &&
    Number.isFinite(layer.dropped_minor_component_count)
      ? Math.max(0, Math.floor(layer.dropped_minor_component_count))
      : 0;

  const warningMessages: string[] = [];
  const chipBadges: LayerSlicingBadge[] = [];

  if (isEmptyFallback) {
    chipBadges.push({
      kind: "empty",
      label: fallbackFromLayerCode ? `沿用${fallbackFromLayerCode}` : "空层沿用",
    });
    const srcBit = fallbackFromLayerCode ? `相邻层 ${fallbackFromLayerCode}` : "相邻层";
    warningMessages.push(
      `${layerCode} 在 Z ${layer.z_start_mm.toFixed(1)}–${layer.z_end_mm.toFixed(
        1
      )} mm 区间内无有效截面，已沿用${srcBit}外轮廓，请复核贴合度。`
    );
  }

  if (isMultiComponent) {
    chipBadges.push({ kind: "multi", label: "凸包合并" });
    const countBit =
      majorComponentCount && majorComponentCount > 1
        ? `${majorComponentCount} 个不连通主区域`
        : "多个不连通主区域";
    warningMessages.push(
      `${layerCode} 截面存在${countBit}，已采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。`
    );
  }

  // Only include raw layer.warning when it isn't already represented by empty-fallback,
  // multi-component, or legacy policy notes (eliminates the duplicate-warning rendering bug).
  if (
    rawWarn &&
    !isLegacySlicePolicyNote(rawWarn) &&
    !(isEmptyFallback && isLegacyEmptyFallbackText(rawWarn)) &&
    !(isMultiComponent && isLegacyMultiComponentText(rawWarn))
  ) {
    warningMessages.push(rawWarn);
  }

  const minorDiagnosticMessage =
    droppedMinorComponentCount > 0
      ? `${layerCode} 检测到 ${droppedMinorComponentCount} 处微小分离岛（面积低于 max(1.0 mm², 主截面 1%)），已按噪声排除且未并入凸包轮廓。`
      : null;

  if (droppedMinorComponentCount > 0 && chipBadges.length === 0) {
    chipBadges.push({ kind: "minor", label: `微小岛×${droppedMinorComponentCount}` });
  }

  const hasWarning = warningMessages.length > 0;

  let summaryWarning: string | null = null;
  if (isEmptyFallback) {
    summaryWarning = fallbackFromLayerCode
      ? `空层沿用 ${fallbackFromLayerCode} 外轮廓，请复核贴合度`
      : "空层沿用邻层外轮廓，请复核贴合度";
  } else if (isMultiComponent) {
    summaryWarning = "分离轮廓二维凸包合并，可能放大凹陷空隙";
  } else if (warningMessages.length > 0) {
    summaryWarning = warningMessages[0];
  }

  return {
    layerIndex,
    layerCode,
    isEmptyFallback,
    fallbackFromLayerIndex,
    fallbackFromLayerCode,
    isMultiComponent,
    componentCount,
    majorComponentCount,
    mergeStrategy,
    droppedMinorComponentCount,
    hasWarning,
    chipBadges,
    warningMessages,
    minorDiagnosticMessage,
    summaryWarning,
  };
}

export interface PlanSlicingDetailItem {
  key: string;
  kind: "empty" | "multi" | "minor" | "other";
  layerIndex: number | null;
  layerCode: string | null;
  text: string;
}

export interface PlanSlicingWarningSummary {
  hasWarnings: boolean;
  hasDiagnostics: boolean;
  emptyFallbackLayers: Array<{
    layerIndex: number;
    layerCode: string;
    fallbackFromLayerCode: string | null;
  }>;
  multiComponentLayers: Array<{
    layerIndex: number;
    layerCode: string;
    majorComponentCount: number | null;
  }>;
  minorComponentLayers: Array<{
    layerIndex: number;
    layerCode: string;
    droppedCount: number;
  }>;
  droppedMinorTotal: number;
  otherWarnings: string[];
  headline: string;
  compactBadgeText: string;
  detailItems: PlanSlicingDetailItem[];
}

export function summarizePlanSlicingWarnings(
  plan: LayerPlanResult | null | undefined
): PlanSlicingWarningSummary {
  const emptyFallbackLayers: PlanSlicingWarningSummary["emptyFallbackLayers"] = [];
  const multiComponentLayers: PlanSlicingWarningSummary["multiComponentLayers"] = [];
  const minorComponentLayers: PlanSlicingWarningSummary["minorComponentLayers"] = [];
  const otherWarnings: string[] = [];
  const detailItems: PlanSlicingDetailItem[] = [];

  if (!plan) {
    return {
      hasWarnings: false,
      hasDiagnostics: false,
      emptyFallbackLayers,
      multiComponentLayers,
      minorComponentLayers,
      droppedMinorTotal: 0,
      otherWarnings,
      headline: "",
      compactBadgeText: "",
      detailItems,
    };
  }

  const seenEmpty = new Set<number>();
  const seenMulti = new Set<number>();
  const seenMinor = new Set<number>();
  let layerMinorSum = 0;

  for (const layer of plan.layers ?? []) {
    const alert = getLayerSlicingAlert(layer);
    if (alert.isEmptyFallback && !seenEmpty.has(alert.layerIndex)) {
      seenEmpty.add(alert.layerIndex);
      emptyFallbackLayers.push({
        layerIndex: alert.layerIndex,
        layerCode: alert.layerCode,
        fallbackFromLayerCode: alert.fallbackFromLayerCode,
      });
      detailItems.push({
        key: `empty-${alert.layerIndex}`,
        kind: "empty",
        layerIndex: alert.layerIndex,
        layerCode: alert.layerCode,
        text: alert.warningMessages[0],
      });
    }
    if (alert.isMultiComponent && !seenMulti.has(alert.layerIndex)) {
      seenMulti.add(alert.layerIndex);
      multiComponentLayers.push({
        layerIndex: alert.layerIndex,
        layerCode: alert.layerCode,
        majorComponentCount: alert.majorComponentCount,
      });
      const multiMsg =
        alert.warningMessages.find((m) => m.includes("凸包")) ?? alert.warningMessages[0];
      detailItems.push({
        key: `multi-${alert.layerIndex}`,
        kind: "multi",
        layerIndex: alert.layerIndex,
        layerCode: alert.layerCode,
        text: multiMsg,
      });
    }
    if (alert.droppedMinorComponentCount > 0 && !seenMinor.has(alert.layerIndex)) {
      seenMinor.add(alert.layerIndex);
      layerMinorSum += alert.droppedMinorComponentCount;
      minorComponentLayers.push({
        layerIndex: alert.layerIndex,
        layerCode: alert.layerCode,
        droppedCount: alert.droppedMinorComponentCount,
      });
      if (alert.minorDiagnosticMessage) {
        detailItems.push({
          key: `minor-${alert.layerIndex}`,
          kind: "minor",
          layerIndex: alert.layerIndex,
          layerCode: alert.layerCode,
          text: alert.minorDiagnosticMessage,
        });
      }
    }
  }

  // Fallback to top-level structured indices if any layer wasn't annotated individually
  for (const rawIdx of plan.empty_fallback_layers ?? []) {
    if (Number.isFinite(rawIdx) && rawIdx > 0 && !seenEmpty.has(rawIdx)) {
      seenEmpty.add(rawIdx);
      const code = `L${rawIdx}`;
      emptyFallbackLayers.push({ layerIndex: rawIdx, layerCode: code, fallbackFromLayerCode: null });
      detailItems.push({
        key: `empty-top-${rawIdx}`,
        kind: "empty",
        layerIndex: rawIdx,
        layerCode: code,
        text: `${code} 区间无有效截面，已沿用相邻层外轮廓，请复核贴合度。`,
      });
    }
  }
  for (const rawIdx of plan.multi_component_layers ?? []) {
    if (Number.isFinite(rawIdx) && rawIdx > 0 && !seenMulti.has(rawIdx)) {
      seenMulti.add(rawIdx);
      const code = `L${rawIdx}`;
      multiComponentLayers.push({ layerIndex: rawIdx, layerCode: code, majorComponentCount: null });
      detailItems.push({
        key: `multi-top-${rawIdx}`,
        kind: "multi",
        layerIndex: rawIdx,
        layerCode: code,
        text: `${code} 截面存在多个不连通主区域，已采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。`,
      });
    }
  }

  // Inspect top-level plan.warnings while filtering out legacy policy notes and already-structured items
  for (const rawW of plan.warnings ?? []) {
    const text = typeof rawW === "string" ? rawW.trim() : "";
    if (!text || isLegacySlicePolicyNote(text)) continue;
    if (isLegacyEmptyFallbackText(text) && emptyFallbackLayers.length > 0) continue;
    if (isLegacyMultiComponentText(text) && multiComponentLayers.length > 0) continue;
    if (!otherWarnings.includes(text)) {
      otherWarnings.push(text);
      detailItems.push({
        key: `other-${otherWarnings.length}`,
        kind: "other",
        layerIndex: null,
        layerCode: null,
        text,
      });
    }
  }

  const droppedMinorTotal = Math.max(
    layerMinorSum,
    typeof plan.dropped_minor_component_total === "number" &&
      Number.isFinite(plan.dropped_minor_component_total)
      ? Math.max(0, Math.floor(plan.dropped_minor_component_total))
      : 0
  );

  const hasWarnings =
    emptyFallbackLayers.length > 0 ||
    multiComponentLayers.length > 0 ||
    Boolean(plan.empty_fallback_warning) ||
    Boolean(plan.multi_component_warning) ||
    otherWarnings.length > 0;
  const hasDiagnostics = hasWarnings || droppedMinorTotal > 0;

  const summaryBits: string[] = [];
  const badgeBits: string[] = [];
  if (emptyFallbackLayers.length > 0) {
    const labels = emptyFallbackLayers
      .map((item) =>
        item.fallbackFromLayerCode ? `${item.layerCode}←${item.fallbackFromLayerCode}` : item.layerCode
      )
      .join("、");
    summaryBits.push(`空层沿用邻层 ${emptyFallbackLayers.length} 层（${labels}）`);
    badgeBits.push(`空层 ${emptyFallbackLayers.length}`);
  }
  if (multiComponentLayers.length > 0) {
    const labels = multiComponentLayers.map((item) => item.layerCode).join("、");
    summaryBits.push(
      `分离轮廓凸包合并 ${multiComponentLayers.length} 层（${labels}，可能放大凹陷空隙）`
    );
    badgeBits.push(`凸包合并 ${multiComponentLayers.length}`);
  }
  if (droppedMinorTotal > 0) {
    const labels = minorComponentLayers.map((item) => item.layerCode).join("、");
    const layerBit = labels ? `（${labels}）` : "";
    summaryBits.push(`微小分离岛诊断 ${droppedMinorTotal} 处${layerBit}`);
    badgeBits.push(`微小岛 ${droppedMinorTotal}`);
  }
  if (otherWarnings.length > 0 && summaryBits.length === 0) {
    summaryBits.push(otherWarnings[0]);
    badgeBits.push(`提示 ${otherWarnings.length}`);
  }

  const headline = hasWarnings
    ? `切片告警：${summaryBits.join(" · ")} — 建议逐层核对贴合度。`
    : droppedMinorTotal > 0
      ? `切片诊断：${summaryBits.join(" · ")}（已排除噪声，未触发凸包合并）。`
      : "";

  const compactBadgeText = hasWarnings
    ? `切片告警 · ${badgeBits.join(" / ")}`
    : droppedMinorTotal > 0
      ? `诊断 · ${badgeBits.join(" / ")}`
      : "";

  return {
    hasWarnings,
    hasDiagnostics,
    emptyFallbackLayers,
    multiComponentLayers,
    minorComponentLayers,
    droppedMinorTotal,
    otherWarnings,
    headline,
    compactBadgeText,
    detailItems,
  };
}

/**
 * Build the compact `slicing_warnings` payload for `check_design_rationality`,
 * mirroring Rust `rules_db::extract_slicing_warnings_payload`.
 */
export function buildSlicingWarningsRulePayload(
  plan: LayerPlanResult | null | undefined
): Record<string, unknown> {
  const summary = summarizePlanSlicingWarnings(plan);
  const emptySources: Record<string, string> = {};
  for (const item of summary.emptyFallbackLayers) {
    if (item.fallbackFromLayerCode) {
      emptySources[item.layerCode] = item.fallbackFromLayerCode;
    }
  }
  return {
    empty_fallback_layers: summary.emptyFallbackLayers.map((item) => item.layerIndex),
    empty_fallback_sources: emptySources,
    empty_fallback_warning:
      summary.emptyFallbackLayers.length > 0 || Boolean(plan?.empty_fallback_warning),
    multi_component_layers: summary.multiComponentLayers.map((item) => item.layerIndex),
    multi_component_warning:
      summary.multiComponentLayers.length > 0 || Boolean(plan?.multi_component_warning),
    minor_component_layers: summary.minorComponentLayers.map((item) => item.layerIndex),
    dropped_minor_component_total: summary.droppedMinorTotal,
  };
}
