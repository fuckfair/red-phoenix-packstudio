"""Layered EPE liner geometry generation for PackStudio (strictly in millimetres).

Given a base closed contour (mm), artifact height (mm), and sheet thickness (mm):
- Automatically computes layer count ``ceil(artifact_height_mm / sheet_thickness_mm)``.
- Defaults every layer to the outward-offset contour (scale 1.0, project offset_mm).
- Supports automatic per-layer X/Y scaling from three-view height profiles
  (``scale_source = "auto_profile"``) as well as manual per-layer X/Y scaling
  (``scale_source = "manual"``) and independent outward clearance offset (mm).
- Normalizes and preserves per-layer support block contours (rect / circle / polygon)
  with mm coordinates and assembly order for DXF ``SUPPORT`` layer & Job Sheet output.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np

from .contour import (
    _dedupe_closed_points,
    _ensure_ccw,
    _polygon_area_and_perimeter,
    compute_bounding_box_mm,
    offset_polygon_outward_mm,
    simplify_and_fit_spline,
)
from .no_pressure import (
    apply_no_pressure_zones_to_layer_contour,
    normalize_no_pressure_zones,
)

MAX_LAYER_COUNT = 200
VALID_SCALE_SOURCES = ("auto_profile", "manual", "default", "scan_slice")
VALID_SUPPORT_SHAPES = ("rect", "circle", "polygon")


def compute_layer_count(artifact_height_mm: float, sheet_thickness_mm: float) -> int:
    """Compute required sheet layer count from artifact height and sheet thickness (mm)."""
    height = float(artifact_height_mm)
    thickness = float(sheet_thickness_mm)
    if not math.isfinite(height) or height <= 0.0:
        raise ValueError("器物高度必须为大于 0 的毫米数值。")
    if not math.isfinite(thickness) or thickness <= 0.0:
        raise ValueError("材料板厚必须为大于 0 的毫米数值。")

    ratio = height / thickness
    # Guard against IEEE-754 rounding pushing exact multiples like 90.0 / 30.0 to 3.0000000000000004.
    count = int(math.ceil(ratio - 1e-9))
    count = max(1, count)
    if count > MAX_LAYER_COUNT:
        raise ValueError(f"计算出的层数（{count} 层）超出上限 {MAX_LAYER_COUNT} 层，请检查高度与板厚。")
    return count


def scale_polygon_around_center(
    pts_mm: np.ndarray,
    scale_ratio: float,
    scale_y_ratio: float | None = None,
) -> np.ndarray:
    """Scale a closed contour around its bounding-box center (in mm), supporting independent X/Y."""
    sx = float(scale_ratio)
    sy = float(scale_y_ratio) if scale_y_ratio is not None else sx
    if not math.isfinite(sx) or sx <= 0.0 or not math.isfinite(sy) or sy <= 0.0:
        raise ValueError("层缩放比例必须大于 0。")
    if abs(sx - 1.0) <= 1e-9 and abs(sy - 1.0) <= 1e-9:
        return pts_mm.copy()

    bbox = compute_bounding_box_mm(pts_mm)
    cx = 0.5 * (bbox.min_x_mm + bbox.max_x_mm)
    cy = 0.5 * (bbox.min_y_mm + bbox.max_y_mm)
    out = np.empty_like(pts_mm, dtype=np.float64)
    out[:, 0] = cx + (pts_mm[:, 0] - cx) * sx
    out[:, 1] = cy + (pts_mm[:, 1] - cy) * sy
    return out


def support_block_to_polyline_mm(
    block: Mapping[str, Any],
    circle_segments: int = 48,
) -> np.ndarray:
    """Convert a support block dict (rect / circle / polygon) into a closed mm polygon (image coords)."""
    shape = str(block.get("shape") or "rect").strip().lower()
    if shape == "polygon":
        raw_pts = block.get("points_mm") or []
        if len(raw_pts) < 3:
            raise ValueError("自由多边形支撑块至少需要 3 个顶点。")
        pts = np.asarray(raw_pts, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 2 or not np.all(np.isfinite(pts)):
            raise ValueError("支撑块多边形顶点坐标无效。")
        pts = _dedupe_closed_points(pts, eps=1e-6)
        if len(pts) < 3:
            raise ValueError("自由多边形支撑块至少需要 3 个不重合顶点。")
        return pts

    cx = float(block.get("center_x_mm", 0.0))
    cy = float(block.get("center_y_mm", 0.0))
    if not (math.isfinite(cx) and math.isfinite(cy)):
        raise ValueError("支撑块中心坐标必须为有限毫米数值。")

    if shape == "circle":
        raw_r = block.get("radius_mm")
        if raw_r is not None:
            r = float(raw_r)
        else:
            r = 0.5 * float(block.get("width_mm", 20.0))
        if not math.isfinite(r) or r <= 0.5:
            raise ValueError("圆形支撑块半径必须大于 0.5 mm。")
        n_seg = max(16, int(circle_segments))
        angles = np.linspace(0.0, 2.0 * math.pi, n_seg, endpoint=False)
        pts = np.column_stack([cx + r * np.cos(angles), cy + r * np.sin(angles)])
        return pts

    # Default: rect
    w = float(block.get("width_mm", 30.0))
    h = float(block.get("height_mm", 20.0))
    if not (math.isfinite(w) and math.isfinite(h) and w > 0.5 and h > 0.5):
        raise ValueError("矩形支撑块宽和高必须大于 0.5 mm。")
    hw = 0.5 * w
    hh = 0.5 * h
    return np.array(
        [
            [cx - hw, cy - hh],
            [cx + hw, cy - hh],
            [cx + hw, cy + hh],
            [cx - hw, cy + hh],
        ],
        dtype=np.float64,
    )


def normalize_support_blocks(
    raw_blocks: Sequence[Mapping[str, Any]] | None,
    layer_code: str,
) -> list[dict[str, Any]]:
    """Validate and normalize per-layer support blocks (all coordinates in mm)."""
    if not raw_blocks:
        return []
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw_blocks, start=1):
        if not isinstance(item, Mapping):
            continue
        shape = str(item.get("shape") or "rect").strip().lower()
        if shape not in VALID_SUPPORT_SHAPES:
            raise ValueError(f"{layer_code} 支撑块类型无效：{shape!r}（仅支持 rect/circle/polygon）。")

        poly = support_block_to_polyline_mm(item)
        bb = compute_bounding_box_mm(poly)
        cx = 0.5 * (bb.min_x_mm + bb.max_x_mm)
        cy = 0.5 * (bb.min_y_mm + bb.max_y_mm)

        raw_order = item.get("assembly_order")
        try:
            order = max(1, int(raw_order)) if raw_order is not None else i
        except (TypeError, ValueError):
            order = i

        block_id = str(item.get("id") or f"{layer_code.lower()}-sup-{i}").strip() or f"{layer_code.lower()}-sup-{i}"
        label = str(item.get("label") or f"S{i}").strip() or f"S{i}"
        notes = str(item.get("notes") or "").strip()

        normalized: dict[str, Any] = {
            "id": block_id,
            "label": label,
            "shape": shape,
            "assembly_order": order,
            "center_x_mm": round(cx, 3),
            "center_y_mm": round(cy, 3),
            "width_mm": round(bb.width_mm, 3),
            "height_mm": round(bb.height_mm, 3),
            "notes": notes,
        }
        if shape == "circle":
            r = float(item.get("radius_mm") or (0.5 * bb.width_mm))
            normalized["radius_mm"] = round(r, 3)
            normalized["width_mm"] = round(2.0 * r, 3)
            normalized["height_mm"] = round(2.0 * r, 3)
            normalized["points_mm"] = None
        elif shape == "polygon":
            normalized["radius_mm"] = None
            normalized["points_mm"] = [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in poly]
        else:
            normalized["radius_mm"] = None
            normalized["points_mm"] = None
        out.append(normalized)
    return out


def _validate_base_polyline_mm(base_polyline_mm: Sequence[Sequence[float]]) -> np.ndarray:
    if len(base_polyline_mm) < 3:
        raise ValueError("基准轮廓至少需要 3 个顶点。")
    pts = np.asarray(base_polyline_mm, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2:
        raise ValueError("base_polyline_mm 必须是 [x_mm, y_mm] 坐标数组。")
    if not np.all(np.isfinite(pts)):
        raise ValueError("base_polyline_mm 包含非有限坐标。")
    pts = _ensure_ccw(_dedupe_closed_points(pts, eps=1e-6))
    if len(pts) < 3:
        raise ValueError("基准轮廓至少需要 3 个不重合顶点。")
    return pts


def _compute_layer_contour(
    base_pts_mm: np.ndarray,
    scale_x_ratio: float,
    scale_y_ratio: float,
    offset_mm: float,
    tolerance_mm: float,
) -> dict[str, Any]:
    scaled = scale_polygon_around_center(base_pts_mm, scale_x_ratio, scale_y_ratio)
    if offset_mm > 1e-6:
        offset_raw = offset_polygon_outward_mm(scaled, offset_mm=offset_mm, fast_preview=False)
        fitted = simplify_and_fit_spline(offset_raw, tolerance_mm=tolerance_mm)
    else:
        fitted = simplify_and_fit_spline(scaled, tolerance_mm=tolerance_mm)
    return fitted


def generate_layer_plan(
    base_polyline_mm: Sequence[Sequence[float]],
    artifact_height_mm: float,
    sheet_thickness_mm: float,
    default_offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
    layer_overrides: Sequence[Mapping[str, Any]] | None = None,
    profile_layer_scales: Sequence[Mapping[str, Any]] | None = None,
    profile_mode: str | None = None,
    profile_fallback_reason: str | None = None,
    no_pressure_zones: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate a layered liner plan with per-layer geometry in millimetres.

    - ``layer_count = ceil(artifact_height_mm / sheet_thickness_mm)``
    - When ``profile_layer_scales`` is provided, layers automatically inherit
      ``scale_x_ratio`` and ``scale_y_ratio`` with ``scale_source = "auto_profile"``.
    - Optional ``layer_overrides`` can specify independent ``scale_x_ratio``,
      ``scale_y_ratio`` (or uniform ``scale_ratio``), ``offset_mm``, ``scale_source``,
      and ``support_blocks`` per 1-based ``layer_index``.
    """
    base_pts = _validate_base_polyline_mm(base_polyline_mm)
    height_mm = float(artifact_height_mm)
    thickness_mm = float(sheet_thickness_mm)
    layer_count = compute_layer_count(height_mm, thickness_mm)

    default_offset = float(default_offset_mm)
    if not math.isfinite(default_offset) or default_offset < 0.0:
        raise ValueError("默认外扩间隙必须为非负毫米数值。")

    tol = float(tolerance_mm)
    if not math.isfinite(tol) or tol <= 0.0:
        raise ValueError("拟合容差必须为大于 0 的毫米数值。")

    overrides_by_idx: dict[int, Mapping[str, Any]] = {}
    if layer_overrides:
        for item in layer_overrides:
            idx = int(item.get("layer_index", 0))
            if 1 <= idx <= layer_count:
                overrides_by_idx[idx] = item

    profile_by_idx: dict[int, Mapping[str, Any]] = {}
    if profile_layer_scales:
        for item in profile_layer_scales:
            idx = int(item.get("layer_index", 0))
            if 1 <= idx <= layer_count:
                profile_by_idx[idx] = item

    normalized_np_zones = normalize_no_pressure_zones(no_pressure_zones, layer_count=layer_count)
    zones_by_layer: dict[int, list[dict[str, Any]]] = {}
    for zone in normalized_np_zones:
        for l_idx in zone["effective_layer_indices"]:
            zones_by_layer.setdefault(int(l_idx), []).append(zone)

    # Memoize geometry computation when multiple layers share identical (sx, sy, offset_mm).
    contour_cache: dict[tuple[float, float, float], dict[str, Any]] = {}
    avoided_cache: dict[tuple[float, float, float, tuple[str, ...]], tuple[dict[str, Any], list[dict[str, Any]]]] = {}
    layers_out: list[dict[str, Any]] = []
    any_auto_profile = False
    avoided_layer_indices: list[int] = []
    missed_avoidance_entries: list[dict[str, Any]] = []

    for idx in range(1, layer_count + 1):
        ov = overrides_by_idx.get(idx)
        prof = profile_by_idx.get(idx)
        layer_code = f"L{idx}"

        if ov is not None:
            base_scale = float(ov.get("scale_ratio", 1.0))
            scale_x = float(ov.get("scale_x_ratio", base_scale))
            scale_y = float(ov.get("scale_y_ratio", base_scale))
            layer_offset = float(ov.get("offset_mm", default_offset))
            raw_source = str(ov.get("scale_source") or "").strip().lower()
            if raw_source in VALID_SCALE_SOURCES:
                scale_source = raw_source
            elif abs(scale_x - 1.0) > 1e-6 or abs(scale_y - 1.0) > 1e-6:
                scale_source = "manual"
            else:
                scale_source = "default"
            support_blocks = normalize_support_blocks(ov.get("support_blocks"), layer_code)
        elif prof is not None:
            base_scale = float(prof.get("scale_ratio", 1.0))
            scale_x = float(prof.get("scale_x_ratio", base_scale))
            scale_y = float(prof.get("scale_y_ratio", base_scale))
            layer_offset = default_offset
            scale_source = "auto_profile"
            support_blocks = []
        else:
            scale_x = 1.0
            scale_y = 1.0
            layer_offset = default_offset
            scale_source = "default"
            support_blocks = []

        if scale_source == "auto_profile":
            any_auto_profile = True

        if not math.isfinite(scale_x) or scale_x < 0.1 or scale_x > 5.0:
            raise ValueError(f"L{idx} 长向缩放比例必须在 10% 到 500% 之间（0.1–5.0）。")
        if not math.isfinite(scale_y) or scale_y < 0.1 or scale_y > 5.0:
            raise ValueError(f"L{idx} 宽向缩放比例必须在 10% 到 500% 之间（0.1–5.0）。")
        if not math.isfinite(layer_offset) or layer_offset < 0.0 or layer_offset > 200.0:
            raise ValueError(f"L{idx} 外扩间隙必须在 0 到 200 mm 之间。")

        scale_avg = 0.5 * (scale_x + scale_y)
        cache_key = (round(scale_x, 6), round(scale_y, 6), round(layer_offset, 4))
        base_fitted = contour_cache.get(cache_key)
        if base_fitted is None:
            base_fitted = _compute_layer_contour(
                base_pts_mm=base_pts,
                scale_x_ratio=scale_x,
                scale_y_ratio=scale_y,
                offset_mm=layer_offset,
                tolerance_mm=tol,
            )
            contour_cache[cache_key] = base_fitted

        layer_np_zones = zones_by_layer.get(idx, [])
        if layer_np_zones:
            avoid_key = (*cache_key, tuple(z["id"] for z in layer_np_zones))
            cached_avoided = avoided_cache.get(avoid_key)
            if cached_avoided is None:
                cached_avoided = apply_no_pressure_zones_to_layer_contour(
                    base_fitted=base_fitted,
                    layer_zones=layer_np_zones,
                    tolerance_mm=tol,
                )
                avoided_cache[avoid_key] = cached_avoided
            fitted, applied_np_records = cached_avoided
            applied_np_records = [dict(rec) for rec in applied_np_records]
        else:
            fitted = base_fitted
            applied_np_records = []

        has_np_avoidance = any(
            rec.get("status") in ("applied", "already_clear") and rec.get("covered")
            for rec in applied_np_records
        )
        if has_np_avoidance:
            avoided_layer_indices.append(idx)
        for rec in applied_np_records:
            if not rec.get("covered") or rec.get("status") not in ("applied", "already_clear"):
                missed_avoidance_entries.append(
                    {
                        "layer_index": idx,
                        "layer_code": layer_code,
                        "zone_id": rec.get("zone_id"),
                        "zone_name": rec.get("zone_name"),
                        "status": rec.get("status"),
                    }
                )

        z_start_mm = round((idx - 1) * thickness_mm, 4)
        z_end_mm = round(idx * thickness_mm, 4)
        poly_np = np.asarray(fitted["polyline_mm"], dtype=np.float64)
        area_mm2, perimeter_mm = _polygon_area_and_perimeter(poly_np)

        layers_out.append(
            {
                "layer_index": idx,
                "layer_code": layer_code,
                "z_start_mm": z_start_mm,
                "z_end_mm": z_end_mm,
                "thickness_mm": round(thickness_mm, 4),
                "scale_ratio": round(scale_avg, 4),
                "scale_x_ratio": round(scale_x, 4),
                "scale_y_ratio": round(scale_y, 4),
                "scale_source": scale_source,
                "offset_mm": round(layer_offset, 4),
                "bbox_mm": dict(fitted["bbox_mm"]),
                "area_mm2": round(area_mm2, 3),
                "perimeter_mm": round(perimeter_mm, 3),
                "raw_vertex_count": int(len(fitted["polyline_mm"])),
                "polyline_mm": fitted["polyline_mm"],
                "bezier_segments_mm": fitted["bezier_segments_mm"],
                "support_blocks": support_blocks,
                "no_pressure_zones_applied": applied_np_records,
                "has_no_pressure_avoidance": bool(has_np_avoidance),
            }
        )

    total_liner_height_mm = round(layer_count * thickness_mm, 4)
    height_excess_mm = round(max(0.0, total_liner_height_mm - height_mm), 4)
    effective_np_layers = sorted(zones_by_layer.keys())
    np_avoidance_summary = {
        "zone_count": len(normalized_np_zones),
        "effective_layer_indices": effective_np_layers,
        "effective_layer_codes": [f"L{i}" for i in effective_np_layers],
        "avoided_layer_indices": avoided_layer_indices,
        "avoided_layer_codes": [f"L{i}" for i in avoided_layer_indices],
        "missed_entries": missed_avoidance_entries,
        "all_effective_avoided": (
            len(missed_avoidance_entries) == 0
            and all(len(z["effective_layer_indices"]) > 0 for z in normalized_np_zones)
        ),
    }

    return {
        "unit": "mm",
        "artifact_height_mm": round(height_mm, 4),
        "sheet_thickness_mm": round(thickness_mm, 4),
        "layer_count": int(layer_count),
        "total_liner_height_mm": total_liner_height_mm,
        "height_excess_mm": height_excess_mm,
        "default_offset_mm": round(default_offset, 4),
        "tolerance_mm": round(tol, 4),
        "profile_applied": bool(any_auto_profile),
        "profile_mode": profile_mode,
        "profile_fallback_reason": profile_fallback_reason,
        "no_pressure_zones": normalized_np_zones,
        "no_pressure_zone_avoidance": np_avoidance_summary,
        "layers": layers_out,
    }
