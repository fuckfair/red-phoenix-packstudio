"""Layered EPE liner geometry generation for PackStudio (strictly in millimetres).

Given a base closed contour (mm), artifact height (mm), and sheet thickness (mm):
- Automatically computes layer count ``ceil(artifact_height_mm / sheet_thickness_mm)``.
- Defaults every layer to the outward-offset contour (scale 1.0, project offset_mm).
- Supports per-layer independent scaling around the base contour center and per-layer
  independent outward clearance offset (mm).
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

MAX_LAYER_COUNT = 200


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


def scale_polygon_around_center(pts_mm: np.ndarray, scale_ratio: float) -> np.ndarray:
    """Uniformly scale a closed contour around its bounding-box center (in mm)."""
    scale = float(scale_ratio)
    if not math.isfinite(scale) or scale <= 0.0:
        raise ValueError("层缩放比例必须大于 0。")
    if abs(scale - 1.0) <= 1e-9:
        return pts_mm.copy()

    bbox = compute_bounding_box_mm(pts_mm)
    cx = 0.5 * (bbox.min_x_mm + bbox.max_x_mm)
    cy = 0.5 * (bbox.min_y_mm + bbox.max_y_mm)
    center = np.array([cx, cy], dtype=np.float64)
    return center + (pts_mm - center) * scale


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
    scale_ratio: float,
    offset_mm: float,
    tolerance_mm: float,
) -> dict[str, Any]:
    scaled = scale_polygon_around_center(base_pts_mm, scale_ratio)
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
) -> dict[str, Any]:
    """Generate a layered liner plan with per-layer geometry in millimetres.

    - ``layer_count = ceil(artifact_height_mm / sheet_thickness_mm)``
    - Every layer starts with ``scale_ratio = 1.0`` and ``offset_mm = default_offset_mm``.
    - Optional ``layer_overrides`` can specify independent ``scale_ratio`` and ``offset_mm``
      per 1-based ``layer_index``.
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

    # Memoize geometry computation when multiple layers share identical (scale_ratio, offset_mm).
    contour_cache: dict[tuple[float, float], dict[str, Any]] = {}
    layers_out: list[dict[str, Any]] = []

    for idx in range(1, layer_count + 1):
        ov = overrides_by_idx.get(idx)
        scale_ratio = float(ov.get("scale_ratio", 1.0)) if ov is not None else 1.0
        layer_offset = float(ov.get("offset_mm", default_offset)) if ov is not None else default_offset

        if not math.isfinite(scale_ratio) or scale_ratio < 0.1 or scale_ratio > 5.0:
            raise ValueError(f"L{idx} 缩放比例必须在 10% 到 500% 之间（0.1–5.0）。")
        if not math.isfinite(layer_offset) or layer_offset < 0.0 or layer_offset > 200.0:
            raise ValueError(f"L{idx} 外扩间隙必须在 0 到 200 mm 之间。")

        cache_key = (round(scale_ratio, 6), round(layer_offset, 4))
        fitted = contour_cache.get(cache_key)
        if fitted is None:
            fitted = _compute_layer_contour(
                base_pts_mm=base_pts,
                scale_ratio=scale_ratio,
                offset_mm=layer_offset,
                tolerance_mm=tol,
            )
            contour_cache[cache_key] = fitted

        z_start_mm = round((idx - 1) * thickness_mm, 4)
        z_end_mm = round(idx * thickness_mm, 4)
        poly_np = np.asarray(fitted["polyline_mm"], dtype=np.float64)
        area_mm2, perimeter_mm = _polygon_area_and_perimeter(poly_np)

        layers_out.append(
            {
                "layer_index": idx,
                "layer_code": f"L{idx}",
                "z_start_mm": z_start_mm,
                "z_end_mm": z_end_mm,
                "thickness_mm": round(thickness_mm, 4),
                "scale_ratio": round(scale_ratio, 4),
                "offset_mm": round(layer_offset, 4),
                "bbox_mm": dict(fitted["bbox_mm"]),
                "area_mm2": round(area_mm2, 3),
                "perimeter_mm": round(perimeter_mm, 3),
                "raw_vertex_count": int(len(fitted["polyline_mm"])),
                "polyline_mm": fitted["polyline_mm"],
                "bezier_segments_mm": fitted["bezier_segments_mm"],
            }
        )

    total_liner_height_mm = round(layer_count * thickness_mm, 4)
    height_excess_mm = round(max(0.0, total_liner_height_mm - height_mm), 4)

    return {
        "unit": "mm",
        "artifact_height_mm": round(height_mm, 4),
        "sheet_thickness_mm": round(thickness_mm, 4),
        "layer_count": int(layer_count),
        "total_liner_height_mm": total_liner_height_mm,
        "height_excess_mm": height_excess_mm,
        "default_offset_mm": round(default_offset, 4),
        "tolerance_mm": round(tol, 4),
        "layers": layers_out,
    }
