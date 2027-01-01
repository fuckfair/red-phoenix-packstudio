import type { LayerPlanResult, NoPressureZoneMm } from "./tauri";

export interface NoPressureZoneStatusInfo {
  tone: "ok" | "warn" | "neutral";
  label: string;
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

export function normalizeRectPointsMm(
  x0: number,
  y0: number,
  x1: number,
  y1: number
): {
  min_x_mm: number;
  min_y_mm: number;
  max_x_mm: number;
  max_y_mm: number;
  width_mm: number;
  height_mm: number;
  center_x_mm: number;
  center_y_mm: number;
  points_mm: [number, number][];
} {
  const minX = round2(Math.min(x0, x1));
  const maxX = round2(Math.max(x0, x1));
  const minY = round2(Math.min(y0, y1));
  const maxY = round2(Math.max(y0, y1));
  return {
    min_x_mm: minX,
    min_y_mm: minY,
    max_x_mm: maxX,
    max_y_mm: maxY,
    width_mm: round2(maxX - minX),
    height_mm: round2(maxY - minY),
    center_x_mm: round2((minX + maxX) * 0.5),
    center_y_mm: round2((minY + maxY) * 0.5),
    points_mm: [
      [minX, minY],
      [maxX, minY],
      [maxX, maxY],
      [minX, maxY],
    ],
  };
}

export function computeZoneBoundsMm(points: [number, number][]): {
  min_x_mm: number;
  min_y_mm: number;
  max_x_mm: number;
  max_y_mm: number;
  width_mm: number;
  height_mm: number;
  center_x_mm: number;
  center_y_mm: number;
} {
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const [x, y] of points) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  if (!Number.isFinite(minX)) {
    return {
      min_x_mm: 0,
      min_y_mm: 0,
      max_x_mm: 0,
      max_y_mm: 0,
      width_mm: 0,
      height_mm: 0,
      center_x_mm: 0,
      center_y_mm: 0,
    };
  }
  return {
    min_x_mm: round2(minX),
    min_y_mm: round2(minY),
    max_x_mm: round2(maxX),
    max_y_mm: round2(maxY),
    width_mm: round2(maxX - minX),
    height_mm: round2(maxY - minY),
    center_x_mm: round2((minX + maxX) * 0.5),
    center_y_mm: round2((minY + maxY) * 0.5),
  };
}

export function resolveEffectiveLayerIndices(
  zone: NoPressureZoneMm,
  layerCount: number
): number[] {
  const total = Math.max(0, Math.floor(layerCount));
  if (total === 0) {
    return zone.layer_scope === "specific" ? [...zone.layer_indices].sort((a, b) => a - b) : [];
  }
  if (zone.layer_scope === "all") {
    return Array.from({ length: total }, (_, i) => i + 1);
  }
  return Array.from(
    new Set(zone.layer_indices.filter((idx) => Number.isInteger(idx) && idx >= 1 && idx <= total))
  ).sort((a, b) => a - b);
}

function pointsClose(
  a: [number, number][] | undefined,
  b: [number, number][] | undefined,
  eps = 0.08
): boolean {
  if (!a || !b || a.length !== b.length || a.length < 3) return false;
  const n = a.length;
  for (let shift = 0; shift < n; shift++) {
    let ok = true;
    for (let i = 0; i < n; i++) {
      const pa = a[i];
      const pb = b[(i + shift) % n];
      if (Math.abs(pa[0] - pb[0]) > eps || Math.abs(pa[1] - pb[1]) > eps) {
        ok = false;
        break;
      }
    }
    if (ok) return true;
  }
  // Check reversed winding order as well (CW vs CCW)
  const rev = [...b].reverse();
  for (let shift = 0; shift < n; shift++) {
    let ok = true;
    for (let i = 0; i < n; i++) {
      const pa = a[i];
      const pb = rev[(i + shift) % n];
      if (Math.abs(pa[0] - pb[0]) > eps || Math.abs(pa[1] - pb[1]) > eps) {
        ok = false;
        break;
      }
    }
    if (ok) return true;
  }
  return false;
}

export function isZoneAppliedInLayerPlan(
  zone: NoPressureZoneMm,
  plan: LayerPlanResult | null
): NoPressureZoneStatusInfo {
  if (!plan || plan.layers.length === 0) {
    return { tone: "warn", label: "待生成分层以生效" };
  }
  const effIndices = resolveEffectiveLayerIndices(zone, plan.layers.length);
  if (effIndices.length === 0) {
    return { tone: "warn", label: "请至少选择 1 个生效层" };
  }

  let staleCount = 0;
  let missedCount = 0;
  let okCount = 0;

  for (const idx of effIndices) {
    const layer = plan.layers.find((l) => l.layer_index === idx);
    if (!layer) continue;
    const rec = (layer.no_pressure_zones_applied ?? []).find((r) => r.zone_id === zone.id);
    if (!rec) {
      staleCount += 1;
      continue;
    }
    const sameShape = rec.shape === zone.shape;
    const sameClearance = Math.abs(Number(rec.clearance_mm) - Number(zone.clearance_mm)) <= 0.02;
    const samePoints = pointsClose(rec.points_mm, zone.points_mm);
    if (!sameShape || !sameClearance || !samePoints) {
      staleCount += 1;
      continue;
    }
    if ((rec.status === "applied" || rec.status === "already_clear") && rec.covered) {
      okCount += 1;
    } else {
      missedCount += 1;
    }
  }

  if (staleCount > 0) {
    return { tone: "warn", label: "设置已变，请重新生成分层" };
  }
  if (missedCount > 0) {
    return { tone: "warn", label: `${missedCount} 个生效层未命中轮廓，请核对位置` };
  }
  return { tone: "ok", label: `已在 ${okCount} 层完成避让` };
}

export function isScanSliceLayerPlan(
  plan: Pick<LayerPlanResult, "slice_source" | "layers"> | null | undefined
): boolean {
  if (!plan) return false;
  if (plan.slice_source === "scan_slice") return true;
  return plan.layers?.some((layer) => layer.scale_source === "scan_slice") === true;
}

export function noPressureZonesForPlanArchive(
  plan: Pick<LayerPlanResult, "slice_source" | "layers"> | null | undefined,
  zones: NoPressureZoneMm[]
): NoPressureZoneMm[] {
  return isScanSliceLayerPlan(plan) ? [] : zones;
}

export function hasStaleNoPressureZones(
  zones: NoPressureZoneMm[],
  plan: LayerPlanResult | null
): boolean {
  if (!plan || plan.layers.length === 0) {
    return zones.length > 0;
  }
  const appliedZoneIdsInPlan = new Set<string>();
  for (const layer of plan.layers) {
    for (const rec of layer.no_pressure_zones_applied ?? []) {
      appliedZoneIdsInPlan.add(rec.zone_id);
    }
  }
  // If user deleted a previously applied zone or changed its scope to remove a layer:
  const currentIds = new Set(zones.map((z) => z.id));
  for (const appliedId of appliedZoneIdsInPlan) {
    if (!currentIds.has(appliedId)) return true;
  }
  for (const zone of zones) {
    const effSet = new Set(resolveEffectiveLayerIndices(zone, plan.layers.length));
    for (const layer of plan.layers) {
      const hasApplied = (layer.no_pressure_zones_applied ?? []).some((r) => r.zone_id === zone.id);
      if (hasApplied && !effSet.has(layer.layer_index)) {
        return true;
      }
    }
    const status = isZoneAppliedInLayerPlan(zone, plan);
    if (status.tone === "warn") return true;
  }
  return false;
}
