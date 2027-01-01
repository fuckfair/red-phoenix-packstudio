"""No-pressure zone (禁压区) normalization, 2D cutout avoidance geometry, and compliance verification.

All coordinates, clearances, and tolerances are strictly in millimetres (mm), using
the same authoritative 2D top-view coordinate system as ``base_polyline_mm`` (+X right, +Y down).

Avoidance strategy:
- Each EPE liner layer's ``CUT`` polyline represents the hollow cutout cavity into which
  the artifact sits (foam surrounds the outside of the polyline).
- For every no-pressure zone active on a layer, the zone polygon is expanded outward by
  its safety clearance (``clearance_mm``) using exact Euclidean offsetting
  (``offset_polygon_outward_mm``).
- Every expanded zone that intersects/touches the layer's cutout cavity is unioned with
  the cavity via a sub-millimetre raster mask + extensive morphological closing (which
  smooths sharp concave crevices without ever shrinking the clearance area), followed by
  outer-contour extraction, spline fitting, and a non-self-intersection guard.
- Non-effective layers are completely untouched.
- Disjoint zones (that do not intersect a layer's cutout cavity) are explicitly recorded
  as ``missed_disjoint`` instead of silently dropped or bridged, so pre-export rules
  checks surface a clear yellow-card warning.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from .contour import (
    _dedupe_closed_points,
    _ensure_ccw,
    _fit_closed_catmull_rom_beziers,
    _point_to_closed_polygon_distances,
    _polygon_area_and_perimeter,
    build_contour_payload,
    compute_bounding_box_mm,
    offset_polygon_outward_mm,
    simplify_and_fit_spline,
)

VALID_NO_PRESSURE_SHAPES = ("rect", "polygon")
VALID_NO_PRESSURE_LAYER_SCOPES = ("all", "specific")
DEFAULT_NO_PRESSURE_CLEARANCE_MM = 5.0
MAX_NO_PRESSURE_CLEARANCE_MM = 100.0
NO_PRESSURE_ZONE_DXF_LAYER = "NO_PRESSURE_ZONE"


# ---------------------------------------------------------------------------
# Self-contained 2D polygon predicates (avoids circular imports with nesting.py)
# ---------------------------------------------------------------------------

def _orient2d(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(
    px: float, py: float, ax: float, ay: float, bx: float, by: float, eps: float = 1e-9
) -> bool:
    return (
        min(ax, bx) - eps <= px <= max(ax, bx) + eps
        and min(ay, by) - eps <= py <= max(ay, by) + eps
    )


def _segments_intersect(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
    eps: float = 1e-9,
) -> bool:
    if (
        max(a1[0], a2[0]) + eps < min(b1[0], b2[0])
        or max(b1[0], b2[0]) + eps < min(a1[0], a2[0])
        or max(a1[1], a2[1]) + eps < min(b1[1], b2[1])
        or max(b1[1], b2[1]) + eps < min(a1[1], a2[1])
    ):
        return False

    o1 = _orient2d(a1[0], a1[1], a2[0], a2[1], b1[0], b1[1])
    o2 = _orient2d(a1[0], a1[1], a2[0], a2[1], b2[0], b2[1])
    o3 = _orient2d(b1[0], b1[1], b2[0], b2[1], a1[0], a1[1])
    o4 = _orient2d(b1[0], b1[1], b2[0], b2[1], a2[0], a2[1])

    if ((o1 > eps and o2 < -eps) or (o1 < -eps and o2 > eps)) and (
        (o3 > eps and o4 < -eps) or (o3 < -eps and o4 > eps)
    ):
        return True

    if abs(o1) <= eps and _on_segment(b1[0], b1[1], a1[0], a1[1], a2[0], a2[1], eps):
        return True
    if abs(o2) <= eps and _on_segment(b2[0], b2[1], a1[0], a1[1], a2[0], a2[1], eps):
        return True
    if abs(o3) <= eps and _on_segment(a1[0], a1[1], b1[0], b1[1], b2[0], b2[1], eps):
        return True
    if abs(o4) <= eps and _on_segment(a2[0], a2[1], b1[0], b1[1], b2[0], b2[1], eps):
        return True
    return False


def _point_in_polygon(px: float, py: float, poly: np.ndarray, eps: float = 1e-9) -> bool:
    n = len(poly)
    inside = False
    for i in range(n):
        ax, ay = float(poly[i, 0]), float(poly[i, 1])
        bx, by = float(poly[(i + 1) % n, 0]), float(poly[(i + 1) % n, 1])
        if abs(_orient2d(ax, ay, bx, by, px, py)) <= eps and _on_segment(
            px, py, ax, ay, bx, by, eps
        ):
            return True
        if (ay > py) != (by > py):
            x_cross = ax + (py - ay) * (bx - ax) / (by - ay)
            if px <= x_cross + eps:
                inside = not inside
    return inside


def _polygon_self_intersects(pts: np.ndarray) -> bool:
    n = len(pts)
    if n < 4:
        return False
    for i in range(n):
        a1 = (float(pts[i, 0]), float(pts[i, 1]))
        a2 = (float(pts[(i + 1) % n, 0]), float(pts[(i + 1) % n, 1]))
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            b1 = (float(pts[j, 0]), float(pts[j, 1]))
            b2 = (float(pts[(j + 1) % n, 0]), float(pts[(j + 1) % n, 1]))
            if _segments_intersect(a1, a2, b1, b2):
                return True
    return False


# ---------------------------------------------------------------------------
# Normalization & Geometry Conversion (strictly in mm)
# ---------------------------------------------------------------------------

def no_pressure_zone_to_polyline_mm(zone: Mapping[str, Any]) -> np.ndarray:
    """Convert a no-pressure zone dict (rect or polygon) to a closed CCW mm polygon."""
    shape = str(zone.get("shape") or "rect").strip().lower()
    if shape not in VALID_NO_PRESSURE_SHAPES:
        raise ValueError(f"禁压区形状无效：{shape!r}（仅支持矩形或自由多边形）。")

    if shape == "polygon":
        raw_pts = zone.get("points_mm") or []
        if len(raw_pts) < 3:
            raise ValueError("多边形禁压区至少需要 3 个顶点。")
        pts = np.asarray(raw_pts, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 2 or not np.all(np.isfinite(pts)):
            raise ValueError("多边形禁压区顶点坐标必须为有限毫米数值。")
        pts = _ensure_ccw(_dedupe_closed_points(pts, eps=1e-6))
        if len(pts) < 3:
            raise ValueError("多边形禁压区至少需要 3 个不重合顶点。")
        if _polygon_self_intersects(pts):
            raise ValueError("多边形禁压区轮廓交叉，请重新绘制。")
        area, _ = _polygon_area_and_perimeter(pts)
        if area <= 0.25:
            raise ValueError("多边形禁压区面积过小，请重新绘制。")
        return pts

    # shape == "rect": accept min_x/min_y/max_x/max_y, x/y/width/height, or 4-corner points_mm
    min_x = zone.get("min_x_mm")
    min_y = zone.get("min_y_mm")
    max_x = zone.get("max_x_mm")
    max_y = zone.get("max_y_mm")
    if all(v is not None for v in (min_x, min_y, max_x, max_y)):
        x0, x1 = sorted((float(min_x), float(max_x)))
        y0, y1 = sorted((float(min_y), float(max_y)))
    elif all(zone.get(k) is not None for k in ("x_mm", "y_mm", "width_mm", "height_mm")):
        x0 = float(zone["x_mm"])
        y0 = float(zone["y_mm"])
        x1 = x0 + float(zone["width_mm"])
        y1 = y0 + float(zone["height_mm"])
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
    elif zone.get("points_mm") and len(zone["points_mm"]) >= 3:
        raw = np.asarray(zone["points_mm"], dtype=np.float64)
        if raw.ndim != 2 or raw.shape[1] != 2 or not np.all(np.isfinite(raw)):
            raise ValueError("矩形禁压区坐标无效。")
        x0, x1 = float(np.min(raw[:, 0])), float(np.max(raw[:, 0]))
        y0, y1 = float(np.min(raw[:, 1])), float(np.max(raw[:, 1]))
    else:
        raise ValueError("矩形禁压区缺少有效的边界坐标（mm）。")

    if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
        raise ValueError("矩形禁压区坐标必须为有限毫米数值。")
    if (x1 - x0) <= 0.5 or (y1 - y0) <= 0.5:
        raise ValueError("矩形禁压区宽和高必须大于 0.5 mm。")

    pts = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype=np.float64)
    return _ensure_ccw(pts)


def layer_plan_is_scan_slice(layer_plan: Mapping[str, Any] | None) -> bool:
    """True when the saved plan came from 3D scan slicing rather than photo contours."""
    if not isinstance(layer_plan, Mapping):
        return False
    if str(layer_plan.get("slice_source") or "") == "scan_slice":
        return True
    for layer in layer_plan.get("layers") or []:
        if isinstance(layer, Mapping) and str(layer.get("scale_source") or "") == "scan_slice":
            return True
    return False


def normalize_no_pressure_zones(
    raw_zones: Sequence[Mapping[str, Any]] | None,
    layer_count: int | None = None,
) -> list[dict[str, Any]]:
    """Validate and normalize no-pressure zones (strictly in mm)."""
    if not raw_zones:
        return []

    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for i, item in enumerate(raw_zones, start=1):
        if not isinstance(item, Mapping):
            continue
        shape = str(item.get("shape") or "rect").strip().lower()
        if shape not in VALID_NO_PRESSURE_SHAPES:
            raise ValueError(f"第 {i} 处禁压区形状无效：{shape!r}。")

        poly = no_pressure_zone_to_polyline_mm(item)
        bb = compute_bounding_box_mm(poly)
        area_mm2, _ = _polygon_area_and_perimeter(poly)

        raw_clearance = item.get("clearance_mm", DEFAULT_NO_PRESSURE_CLEARANCE_MM)
        clearance = float(DEFAULT_NO_PRESSURE_CLEARANCE_MM if raw_clearance is None else raw_clearance)
        if not math.isfinite(clearance) or clearance < 0.0 or clearance > MAX_NO_PRESSURE_CLEARANCE_MM:
            raise ValueError(
                f"禁压区避让间隙必须在 0 到 {MAX_NO_PRESSURE_CLEARANCE_MM:.0f} mm 之间。"
            )

        scope = str(item.get("layer_scope") or "all").strip().lower()
        if scope not in VALID_NO_PRESSURE_LAYER_SCOPES:
            scope = "all"

        raw_indices = item.get("layer_indices") or []
        parsed_indices: list[int] = []
        for raw_idx in raw_indices:
            try:
                val = int(raw_idx)
                if val >= 1 and val not in parsed_indices:
                    parsed_indices.append(val)
            except (TypeError, ValueError):
                continue
        parsed_indices.sort()

        if layer_count is not None and layer_count > 0:
            if scope == "all":
                effective_indices = list(range(1, int(layer_count) + 1))
            else:
                effective_indices = [idx for idx in parsed_indices if 1 <= idx <= int(layer_count)]
        else:
            effective_indices = list(parsed_indices) if scope == "specific" else []

        base_id = str(item.get("id") or f"npz-{i}").strip() or f"npz-{i}"
        zone_id = base_id
        suffix = 2
        while zone_id in seen_ids:
            zone_id = f"{base_id}-{suffix}"
            suffix += 1
        seen_ids.add(zone_id)

        name = str(item.get("name") or f"禁压区 {i}").strip() or f"禁压区 {i}"
        notes = str(item.get("notes") or "").strip()

        out.append(
            {
                "id": zone_id,
                "name": name,
                "notes": notes,
                "shape": shape,
                "clearance_mm": round(clearance, 3),
                "layer_scope": scope,
                "layer_indices": parsed_indices,
                "effective_layer_indices": effective_indices,
                "effective_layer_codes": [f"L{idx}" for idx in effective_indices],
                "min_x_mm": round(bb.min_x_mm, 3),
                "min_y_mm": round(bb.min_y_mm, 3),
                "max_x_mm": round(bb.max_x_mm, 3),
                "max_y_mm": round(bb.max_y_mm, 3),
                "width_mm": round(bb.width_mm, 3),
                "height_mm": round(bb.height_mm, 3),
                "center_x_mm": round(0.5 * (bb.min_x_mm + bb.max_x_mm), 3),
                "center_y_mm": round(0.5 * (bb.min_y_mm + bb.max_y_mm), 3),
                "area_mm2": round(area_mm2, 3),
                "points_mm": [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in poly],
            }
        )
    return out


def expand_no_pressure_zone_mm(zone_pts_mm: np.ndarray, clearance_mm: float) -> np.ndarray:
    """Expand a no-pressure zone polygon outward by ``clearance_mm`` using exact Euclidean SDF."""
    clearance = float(clearance_mm)
    pts = _ensure_ccw(_dedupe_closed_points(np.asarray(zone_pts_mm, dtype=np.float64), eps=1e-6))
    if clearance <= 1e-6:
        return pts
    return offset_polygon_outward_mm(pts, offset_mm=clearance, fast_preview=False)


def _sample_polygon_boundary_and_interior(pts: np.ndarray, max_step_mm: float = 3.0) -> np.ndarray:
    """Sample vertices, dense boundary points, and centroid (if inside) for coverage checks."""
    n = len(pts)
    samples: list[np.ndarray] = [pts]
    extra: list[list[float]] = []
    for i in range(n):
        a = pts[i]
        b = pts[(i + 1) % n]
        dist = float(np.hypot(b[0] - a[0], b[1] - a[1]))
        segs = max(2, int(math.ceil(dist / max(0.5, max_step_mm))))
        for k in range(1, segs):
            t = float(k) / float(segs)
            extra.append([float(a[0] + t * (b[0] - a[0])), float(a[1] + t * (b[1] - a[1]))])
    cx = float(np.mean(pts[:, 0]))
    cy = float(np.mean(pts[:, 1]))
    if _point_in_polygon(cx, cy, pts):
        extra.append([cx, cy])
    if extra:
        samples.append(np.asarray(extra, dtype=np.float64))
    return np.vstack(samples)


def polygon_covers_zone_mm(
    contour_pts_mm: np.ndarray,
    target_pts_mm: np.ndarray,
    boundary_tolerance_mm: float = 0.9,
) -> bool:
    """Return True if ``contour_pts_mm`` covers ``target_pts_mm`` within ``boundary_tolerance_mm``."""
    contour = _dedupe_closed_points(np.asarray(contour_pts_mm, dtype=np.float64), eps=1e-6)
    target = _dedupe_closed_points(np.asarray(target_pts_mm, dtype=np.float64), eps=1e-6)
    if len(contour) < 3 or len(target) < 3:
        return False

    samples = _sample_polygon_boundary_and_interior(target, max_step_mm=3.0)
    outside_pts: list[np.ndarray] = []
    for pt in samples:
        if not _point_in_polygon(float(pt[0]), float(pt[1]), contour):
            outside_pts.append(pt)
    if not outside_pts:
        return True

    outside_arr = np.asarray(outside_pts, dtype=np.float64)
    dists = _point_to_closed_polygon_distances(outside_arr, contour)
    return float(np.max(dists)) <= float(boundary_tolerance_mm)


def _fit_simple_contour_mm(raw_pts_mm: np.ndarray, tolerance_mm: float) -> dict[str, Any]:
    """Fit a closed spline contour while guaranteeing zero self-intersections."""
    pts = _ensure_ccw(_dedupe_closed_points(np.asarray(raw_pts_mm, dtype=np.float64), eps=1e-6))
    fitted = simplify_and_fit_spline(pts, tolerance_mm=tolerance_mm)
    poly_np = np.asarray(fitted["polyline_mm"], dtype=np.float64)
    if len(poly_np) >= 3 and not _polygon_self_intersects(poly_np):
        return fitted

    # Fallback: straight-segment polygonal approximation (guaranteed no Bezier overshoot).
    for factor in (0.6, 0.35, 0.15, 0.05):
        eps = max(0.03, float(tolerance_mm) * factor)
        approx = cv2.approxPolyDP(
            pts.astype(np.float32).reshape(-1, 1, 2),
            epsilon=eps,
            closed=True,
        ).reshape(-1, 2).astype(np.float64)
        approx = _ensure_ccw(_dedupe_closed_points(approx, eps=1e-5))
        if len(approx) >= 3 and not _polygon_self_intersects(approx):
            segs = _fit_closed_catmull_rom_beziers(
                approx, is_straight=np.ones(len(approx), dtype=bool)
            )
            max_err = float(np.max(_point_to_closed_polygon_distances(pts, approx)))
            return build_contour_payload(
                polyline_mm=approx,
                control_points_mm=approx,
                bezier_segments_mm=segs,
                raw_point_count=len(pts),
                max_error_mm=max_err,
            )

    # Last resort: raw non-self-intersecting mask contour as straight segments.
    segs = _fit_closed_catmull_rom_beziers(pts, is_straight=np.ones(len(pts), dtype=bool))
    return build_contour_payload(
        polyline_mm=pts,
        control_points_mm=pts,
        bezier_segments_mm=segs,
        raw_point_count=len(pts),
        max_error_mm=0.0,
    )


def apply_no_pressure_zones_to_layer_contour(
    base_fitted: Mapping[str, Any],
    layer_zones: Sequence[Mapping[str, Any]],
    tolerance_mm: float = 0.5,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Apply no-pressure zone avoidance to one layer's pre-avoidance cutout contour.

    Returns ``(updated_fitted_contour, applied_zone_records)``.
    When ``layer_zones`` is empty, returns ``(dict(base_fitted), [])`` unchanged.
    """
    if not layer_zones:
        return dict(base_fitted), []

    base_pts = _ensure_ccw(
        _dedupe_closed_points(np.asarray(base_fitted["polyline_mm"], dtype=np.float64), eps=1e-6)
    )
    base_area_mm2, _ = _polygon_area_and_perimeter(base_pts)

    prepared: list[tuple[Mapping[str, Any], np.ndarray, np.ndarray]] = []
    all_pts_list: list[np.ndarray] = [base_pts]
    for zone in layer_zones:
        z_pts = no_pressure_zone_to_polyline_mm(zone)
        clearance = float(zone.get("clearance_mm", DEFAULT_NO_PRESSURE_CLEARANCE_MM))
        exp_pts = expand_no_pressure_zone_mm(z_pts, clearance)
        prepared.append((zone, z_pts, exp_pts))
        all_pts_list.append(exp_pts)

    all_pts = np.vstack(all_pts_list)
    min_x = float(np.min(all_pts[:, 0]))
    max_x = float(np.max(all_pts[:, 0]))
    min_y = float(np.min(all_pts[:, 1]))
    max_y = float(np.max(all_pts[:, 1]))
    span_x = max(1.0, max_x - min_x)
    span_y = max(1.0, max_y - min_y)
    max_span = max(span_x, span_y)

    # High-precision grid (0.05..0.20 mm/px) so clearance bounds stay accurate to sub-mm.
    step_mm = max(0.05, min(0.20, max_span / 1600.0))
    pad_mm = max(4.0, step_mm * 12.0)
    origin_x = min_x - pad_mm
    origin_y = min_y - pad_mm
    cols = int(math.ceil((span_x + 2.0 * pad_mm) / step_mm)) + 4
    rows = int(math.ceil((span_y + 2.0 * pad_mm) / step_mm)) + 4

    shift = 4
    fixed_scale = float(1 << shift)

    def rasterize(poly: np.ndarray) -> np.ndarray:
        mask = np.zeros((rows, cols), dtype=np.uint8)
        grid = np.empty_like(poly)
        grid[:, 0] = (poly[:, 0] - origin_x) / step_mm
        grid[:, 1] = (poly[:, 1] - origin_y) / step_mm
        poly_fixed = np.round(grid * fixed_scale).astype(np.int32).reshape(-1, 1, 2)
        cv2.fillPoly(mask, [poly_fixed], 255, shift=shift)
        return mask

    mask_base = rasterize(base_pts)
    zone_masks = [rasterize(exp_pts) for _, _, exp_pts in prepared]

    # Connected component analysis on (base_dilated_1px | all_zones) so tangent zones connect cleanly.
    touch_kernel = np.ones((3, 3), dtype=np.uint8)
    combined_for_cc = cv2.dilate(mask_base, touch_kernel, iterations=1)
    for zm in zone_masks:
        combined_for_cc = cv2.bitwise_or(combined_for_cc, zm)

    _, labels = cv2.connectedComponents(combined_for_cc, connectivity=8)
    base_labels = set(int(v) for v in np.unique(labels[mask_base > 0]) if int(v) > 0)

    pixel_area_mm2 = step_mm * step_mm
    tol_cov = max(0.85, float(tolerance_mm) + 0.4)
    exp_tol_cov = max(1.0, float(tolerance_mm) + 0.5)

    zone_states: list[str] = []
    connected_union_mask = mask_base.copy()
    any_expansion_needed = False

    for (_, _, exp_pts), zm in zip(prepared, zone_masks):
        z_labels = set(int(v) for v in np.unique(labels[zm > 0]) if int(v) > 0)
        if not (z_labels & base_labels):
            zone_states.append("missed_disjoint")
            continue

        outside_px = int(np.count_nonzero((zm > 0) & (mask_base == 0)))
        outside_area = outside_px * pixel_area_mm2
        if outside_area < 0.5 and polygon_covers_zone_mm(base_pts, exp_pts, exp_tol_cov):
            zone_states.append("already_clear")
            continue

        zone_states.append("candidate_union")
        connected_union_mask = cv2.bitwise_or(connected_union_mask, zm)
        any_expansion_needed = True

    if any_expansion_needed:
        # Extensive closing smooths razor-thin concave crevices at notch junctions while
        # mathematically guaranteeing closed_mask >= connected_union_mask everywhere.
        close_radius_mm = min(1.2, max(0.4, float(tolerance_mm) * 1.2))
        k_r = max(1, min(8, int(round(close_radius_mm / step_mm))))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k_r + 1, 2 * k_r + 1))
        closed_mask = cv2.morphologyEx(connected_union_mask, cv2.MORPH_CLOSE, kernel)

        contours, _ = cv2.findContours(closed_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        if not contours:
            fitted = dict(base_fitted)
        else:
            best_cnt = max(contours, key=cv2.contourArea)
            pts_px = best_cnt.reshape(-1, 2).astype(np.float64)
            union_pts_mm = np.column_stack(
                [origin_x + pts_px[:, 0] * step_mm, origin_y + pts_px[:, 1] * step_mm]
            )
            fitted = _fit_simple_contour_mm(union_pts_mm, tolerance_mm=tolerance_mm)
            fitted_pts = np.asarray(fitted["polyline_mm"], dtype=np.float64)
            # Avoidance may only enlarge the cavity; never shrink the original cutout.
            if not polygon_covers_zone_mm(
                fitted_pts, base_pts, boundary_tolerance_mm=max(1.0, float(tolerance_mm) + 0.5)
            ):
                fitted = _fit_simple_contour_mm(union_pts_mm, tolerance_mm=max(0.15, float(tolerance_mm) * 0.4))
    else:
        fitted = dict(base_fitted)

    final_pts = _ensure_ccw(
        _dedupe_closed_points(np.asarray(fitted["polyline_mm"], dtype=np.float64), eps=1e-6)
    )
    final_area_mm2, _ = _polygon_area_and_perimeter(final_pts)
    total_area_delta = round(max(0.0, final_area_mm2 - base_area_mm2), 3)

    applied_records: list[dict[str, Any]] = []
    for (zone, z_pts, exp_pts), state in zip(prepared, zone_states):
        if state == "missed_disjoint":
            status = "missed_disjoint"
            covered = False
        elif state == "already_clear":
            covered = polygon_covers_zone_mm(final_pts, exp_pts, exp_tol_cov)
            status = "already_clear" if covered else "failed_coverage"
        else:
            z_cov = polygon_covers_zone_mm(final_pts, z_pts, tol_cov)
            e_cov = polygon_covers_zone_mm(final_pts, exp_pts, exp_tol_cov)
            covered = bool(z_cov and e_cov)
            status = "applied" if covered else "failed_coverage"

        # Simplify expanded points modestly for compact JSON/DXF payload
        exp_compact = cv2.approxPolyDP(
            exp_pts.astype(np.float32).reshape(-1, 1, 2),
            epsilon=0.15,
            closed=True,
        ).reshape(-1, 2).astype(np.float64)
        if len(exp_compact) < 3:
            exp_compact = exp_pts

        applied_records.append(
            {
                "zone_id": str(zone["id"]),
                "zone_name": str(zone["name"]),
                "shape": str(zone["shape"]),
                "clearance_mm": round(float(zone["clearance_mm"]), 3),
                "notes": str(zone.get("notes") or ""),
                "status": status,
                "covered": bool(covered),
                "area_delta_mm2": total_area_delta if status == "applied" else 0.0,
                "points_mm": [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in z_pts],
                "expanded_points_mm": [
                    [round(float(p[0]), 3), round(float(p[1]), 3)] for p in exp_compact
                ],
            }
        )

    return fitted, applied_records


# ---------------------------------------------------------------------------
# Pre-Export Compliance Verification (for rules_engine.py yellow-card gate)
# ---------------------------------------------------------------------------

def _polylines_match_mm(
    pts_a: Sequence[Sequence[float]] | None,
    pts_b: Sequence[Sequence[float]] | None,
    eps_mm: float = 0.05,
) -> bool:
    if not pts_a or not pts_b:
        return False
    a = np.asarray(pts_a, dtype=np.float64)
    b = np.asarray(pts_b, dtype=np.float64)
    if a.ndim != 2 or b.ndim != 2 or a.shape[1] != 2 or b.shape[1] != 2:
        return False
    a = _ensure_ccw(_dedupe_closed_points(a, eps=1e-5))
    b = _ensure_ccw(_dedupe_closed_points(b, eps=1e-5))
    if len(a) != len(b):
        return False
    # Check cyclic shift match (same polygon vertices in CCW order)
    n = len(a)
    for shift in range(n):
        rolled = np.roll(b, -shift, axis=0)
        if float(np.max(np.abs(a - rolled))) <= eps_mm:
            return True
    return False


def evaluate_no_pressure_zone_compliance(
    raw_zones: Sequence[Mapping[str, Any]] | None,
    layers: Sequence[Mapping[str, Any]] | None = None,
    layer_plan: Mapping[str, Any] | None = None,
    tolerance_mm: float = 0.5,
) -> dict[str, Any]:
    """Verify that every configured no-pressure zone has completed avoidance on all effective layers.

    Triggers a yellow-card finding when:
    1. No-pressure zones are configured, but no layer plan has been generated yet.
    2. A zone targets specific layers, but no valid layer index is selected.
    3. Any effective layer is missing an avoidance record for a zone, or the zone's shape,
       position, or clearance changed since the layers were last generated (stale).
    4. Avoidance on an effective layer did not intersect the layer contour (``missed_disjoint``)
       or failed geometric coverage verification on the actual layer ``polyline_mm``.

    Produces ZERO false positives when:
    - No no-pressure zones exist (including legacy tasks without this field).
    - All zones match the generated layers and every effective layer contour covers each
      zone plus its safety clearance.
    """
    if not raw_zones:
        return {
            "has_zones": False,
            "passed": True,
            "zone_count": 0,
            "issues": [],
            "unavoided_layer_codes": [],
            "summary_message": "",
        }

    layer_list: list[Mapping[str, Any]] = []
    if layers is not None:
        layer_list = [l for l in layers if isinstance(l, Mapping)]
    elif isinstance(layer_plan, Mapping):
        layer_list = [l for l in (layer_plan.get("layers") or []) if isinstance(l, Mapping)]

    plan_tol = float(tolerance_mm)
    if isinstance(layer_plan, Mapping) and layer_plan.get("tolerance_mm") is not None:
        try:
            plan_tol = float(layer_plan["tolerance_mm"])
        except (TypeError, ValueError):
            pass

    layer_count = len(layer_list)
    normalized_zones = normalize_no_pressure_zones(
        raw_zones, layer_count=layer_count if layer_count > 0 else None
    )
    if not normalized_zones:
        return {
            "has_zones": False,
            "passed": True,
            "zone_count": 0,
            "issues": [],
            "unavoided_layer_codes": [],
            "summary_message": "",
        }

    if layer_count == 0:
        zone_names = "、".join(z["name"] for z in normalized_zones[:4])
        return {
            "has_zones": True,
            "passed": False,
            "zone_count": len(normalized_zones),
            "issues": [
                {
                    "zone_id": z["id"],
                    "zone_name": z["name"],
                    "layer_index": None,
                    "layer_code": None,
                    "reason_code": "no_layer_plan",
                    "reason_label": "尚未生成分层方案",
                }
                for z in normalized_zones
            ],
            "unavoided_layer_codes": [],
            "summary_message": (
                f"已标记 {len(normalized_zones)} 处禁压区（{zone_names}），但尚未生成分层方案，"
                "避让尚未生效。建议先生成分层后再导出；确认并填写理由后可放行并留痕。"
            ),
        }

    layers_by_idx: dict[int, Mapping[str, Any]] = {}
    for pos, lyr in enumerate(layer_list, start=1):
        try:
            idx = int(lyr.get("layer_index") or pos)
        except (TypeError, ValueError):
            idx = pos
        layers_by_idx[idx] = lyr

    exp_tol_cov = max(1.0, plan_tol + 0.5)
    issues: list[dict[str, Any]] = []

    for zone in normalized_zones:
        z_id = zone["id"]
        z_name = zone["name"]
        z_pts = np.asarray(zone["points_mm"], dtype=np.float64)
        z_clearance = float(zone["clearance_mm"])
        z_exp = expand_no_pressure_zone_mm(z_pts, z_clearance)
        eff_indices: list[int] = list(zone["effective_layer_indices"])

        if not eff_indices:
            issues.append(
                {
                    "zone_id": z_id,
                    "zone_name": z_name,
                    "layer_index": None,
                    "layer_code": None,
                    "reason_code": "no_effective_layers",
                    "reason_label": "未选择有效的生效层",
                }
            )
            continue

        for idx in eff_indices:
            lyr = layers_by_idx.get(idx)
            if lyr is None:
                continue
            l_code = str(lyr.get("layer_code") or f"L{idx}")
            applied_list = [
                rec
                for rec in (lyr.get("no_pressure_zones_applied") or [])
                if isinstance(rec, Mapping)
            ]
            matched = next((rec for rec in applied_list if str(rec.get("zone_id") or "") == z_id), None)

            if matched is None:
                issues.append(
                    {
                        "zone_id": z_id,
                        "zone_name": z_name,
                        "layer_index": idx,
                        "layer_code": l_code,
                        "reason_code": "not_regenerated",
                        "reason_label": "尚未重新生成分层",
                    }
                )
                continue

            rec_shape = str(matched.get("shape") or "").strip().lower()
            try:
                rec_clearance = float(matched.get("clearance_mm", -1.0))
            except (TypeError, ValueError):
                rec_clearance = -1.0
            rec_pts = matched.get("points_mm")

            if (
                rec_shape != zone["shape"]
                or abs(rec_clearance - z_clearance) > 0.01
                or not _polylines_match_mm(rec_pts, zone["points_mm"], eps_mm=0.05)
            ):
                issues.append(
                    {
                        "zone_id": z_id,
                        "zone_name": z_name,
                        "layer_index": idx,
                        "layer_code": l_code,
                        "reason_code": "stale_zone_modified",
                        "reason_label": "禁压区位置或避让间隙已修改，尚未重新生成分层",
                    }
                )
                continue

            rec_status = str(matched.get("status") or "").strip().lower()
            if rec_status == "missed_disjoint":
                issues.append(
                    {
                        "zone_id": z_id,
                        "zone_name": z_name,
                        "layer_index": idx,
                        "layer_code": l_code,
                        "reason_code": "missed_disjoint",
                        "reason_label": "禁压区未与该层轮廓相交，未能自动扩槽避让",
                    }
                )
                continue

            if rec_status not in ("applied", "already_clear") or not bool(matched.get("covered", False)):
                issues.append(
                    {
                        "zone_id": z_id,
                        "zone_name": z_name,
                        "layer_index": idx,
                        "layer_code": l_code,
                        "reason_code": "failed_coverage",
                        "reason_label": "避让后轮廓未能完整覆盖安全间隙",
                    }
                )
                continue

            # Independent geometric check against the actual layer cutting contour.
            raw_poly = lyr.get("polyline_mm") or []
            if len(raw_poly) < 3:
                issues.append(
                    {
                        "zone_id": z_id,
                        "zone_name": z_name,
                        "layer_index": idx,
                        "layer_code": l_code,
                        "reason_code": "missing_contour",
                        "reason_label": "该层缺少有效切割轮廓",
                    }
                )
                continue

            layer_poly = np.asarray(raw_poly, dtype=np.float64)
            if not polygon_covers_zone_mm(layer_poly, z_exp, boundary_tolerance_mm=exp_tol_cov):
                issues.append(
                    {
                        "zone_id": z_id,
                        "zone_name": z_name,
                        "layer_index": idx,
                        "layer_code": l_code,
                        "reason_code": "contour_uncovered",
                        "reason_label": "当前层切割轮廓未完整覆盖禁压区安全间隙",
                    }
                )

    if not issues:
        return {
            "has_zones": True,
            "passed": True,
            "zone_count": len(normalized_zones),
            "issues": [],
            "unavoided_layer_codes": [],
            "summary_message": "",
        }

    # Group issues cleanly by (zone_name, reason_label) for readable non-technical copy.
    grouped: dict[tuple[str, str], list[str]] = {}
    unavoided_codes_ordered: list[str] = []
    for item in issues:
        code = item.get("layer_code")
        if code and code not in unavoided_codes_ordered:
            unavoided_codes_ordered.append(code)
        key = (str(item["zone_name"]), str(item["reason_label"]))
        grouped.setdefault(key, [])
        if code and code not in grouped[key]:
            grouped[key].append(code)

    parts: list[str] = []
    for (z_name, reason_lbl), codes in grouped.items():
        if codes:
            parts.append(f"「{z_name}」在 {'、'.join(codes)} 层{reason_lbl}")
        else:
            parts.append(f"「{z_name}」{reason_lbl}")

    summary_message = (
        "以下禁压区生效层尚未完成避让："
        + "；".join(parts[:4])
        + ("…" if len(parts) > 4 else "")
        + "。建议调整后重新生成分层；确认并填写理由后可放行并写入留痕。"
    )

    return {
        "has_zones": True,
        "passed": False,
        "zone_count": len(normalized_zones),
        "issues": issues,
        "unavoided_layer_codes": unavoided_codes_ordered,
        "summary_message": summary_message,
    }
