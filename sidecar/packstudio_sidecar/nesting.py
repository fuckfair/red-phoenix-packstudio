"""2D sheet nesting, exact contour collision verification, and nested DXF export (strictly in mm).

First-version nesting strategy:
- Rectangular bounding-box shelf packing with optional 0° / 90° orientation.
- Automatic multi-sheet splitting (分板) when parts cannot all fit on one sheet.
- Independent exact polygon-polygon collision & sheet-boundary verification on every sheet:
  1. Bounding-box clearance check (part_gap_mm + kerf_mm)
  2. Exact segment-segment intersection test (including touching / collinear overlap)
  3. Exact point-in-polygon containment test (both directions)
  4. Exact polygon-to-polygon minimum Euclidean distance (mm)
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import ezdxf
from ezdxf import zoom
from ezdxf.enums import TextEntityAlignment
import numpy as np

from .contour import (
    _dedupe_closed_points,
    _ensure_ccw,
    _point_to_closed_polygon_distances,
    _polygon_area_and_perimeter,
)
from .dxf_export import (
    DEFAULT_DXF_CHORD_TOLERANCE_MM,
    MATERIAL_UNFINALIZED_TAG,
    SUPPORT_DXF_LAYER,
    _add_bbox_and_dimensions,
    _init_mm_dxf_document,
    _is_material_unfinalized,
    _material_status_label,
    _sanitize_dxf_text,
    _sanitize_filename_stem,
    _to_cad_coords,
    _validate_polyline_mm,
    decimate_closed_polyline_mm,
)
from .layers import support_block_to_polyline_mm
from .no_pressure import NO_PRESSURE_ZONE_DXF_LAYER, no_pressure_zone_to_polyline_mm

DEFAULT_SHEET_LENGTH_MM = 2000.0
DEFAULT_SHEET_WIDTH_MM = 1200.0
DEFAULT_MARGIN_MM = 10.0
DEFAULT_PART_GAP_MM = 10.0


def placement_orientations(
    allow_rotation: bool,
    forced_rotation_deg: int | None,
    width_mm: float,
    height_mm: float,
) -> list[int]:
    """Orientations the packer may use. ``forced_rotation_deg`` locks 0° or 90°."""
    if forced_rotation_deg is not None:
        rot = int(forced_rotation_deg)
        if rot not in (0, 90):
            raise ValueError("轮廓旋转只支持 0° 或 90°。")
        return [rot]
    orientations = [0]
    if allow_rotation and abs(float(width_mm) - float(height_mm)) > 1e-6:
        orientations.append(90)
    return orientations


def orientation_fits_usable(
    rotation_deg: int,
    width_mm: float,
    height_mm: float,
    usable_length_mm: float,
    usable_width_mm: float,
) -> bool:
    if int(rotation_deg) == 90:
        placed_w, placed_h = float(height_mm), float(width_mm)
    else:
        placed_w, placed_h = float(width_mm), float(height_mm)
    return placed_w <= usable_length_mm + 1e-6 and placed_h <= usable_width_mm + 1e-6


# ---------------------------------------------------------------------------
# Process / Safety Constraint Checks (Laser+EPE, CNC mill, Max Thickness)
# ---------------------------------------------------------------------------

def is_epe_material(material: Mapping[str, Any] | None) -> bool:
    """Detect whether a material profile represents EPE (expanded polyethylene) foam."""
    if not material:
        return False
    haystack = " ".join(
        str(material.get(k) or "") for k in ("name", "grade", "supplier")
    ).lower()
    keywords = ("epe", "聚乙烯", "珍珠棉", "发泡聚乙烯", "polyethylene")
    return any(kw in haystack for kw in keywords)


def evaluate_process_warnings(
    equipment: Mapping[str, Any] | None,
    material: Mapping[str, Any] | None,
    sheet_thickness_mm: float | None = None,
) -> list[dict[str, str]]:
    """Return structured craft/safety warnings for equipment + material + thickness."""
    warnings: list[dict[str, str]] = []

    if material and _is_material_unfinalized(str(material.get("status") or "")):
        mat_name = str(material.get("name") or "未命名材料")
        warnings.append(
            {
                "code": "material_unfinalized",
                "level": "warning",
                "title": MATERIAL_UNFINALIZED_TAG,
                "message": f"当前选用材料「{mat_name}」为未定版状态，图纸与作业单均已标注「材料未定版」。",
            }
        )

    if equipment:
        eq_type = str(equipment.get("equipment_type") or "").strip().lower()
        eq_name = str(equipment.get("name") or "未命名设备")

        if eq_type == "laser" and is_epe_material(material):
            mat_name = str((material or {}).get("name") or "EPE")
            warnings.append(
                {
                    "code": "laser_epe_warning",
                    "level": "danger",
                    "title": "激光切割 EPE 警告",
                    "message": (
                        f"设备「{eq_name}」（激光）选用 EPE 材料「{mat_name}」："
                        "激光热切割 EPE 易产生熔边变形、刺激烟尘及起火风险，建议改用振动刀或外协加工！"
                    ),
                }
            )

        if eq_type == "cnc_mill":
            warnings.append(
                {
                    "code": "cnc_profile_only",
                    "level": "info",
                    "title": "数控铣仅建档案",
                    "message": (
                        f"设备「{eq_name}」（数控铣）当前仅维护设备档案及排版/作业单参考，不生成 CNC 刀路（G-code）。"
                    ),
                }
            )

        raw_max_t = equipment.get("max_thickness_mm")
        if sheet_thickness_mm is not None and raw_max_t is not None:
            try:
                max_t = float(raw_max_t)
                req_t = float(sheet_thickness_mm)
                if math.isfinite(max_t) and math.isfinite(req_t) and req_t > max_t + 1e-6:
                    warnings.append(
                        {
                            "code": "exceeds_max_thickness",
                            "level": "warning",
                            "title": "超出设备最大切厚",
                            "message": (
                                f"当前板厚 {req_t:.1f} mm 超出设备「{eq_name}」最大切厚 {max_t:.1f} mm，"
                                "请调小单层板厚或更换设备。"
                            ),
                        }
                    )
            except (TypeError, ValueError):
                pass

    return warnings


# ---------------------------------------------------------------------------
# Exact 2D Polygon Collision & Distance Primitives (mm)
# ---------------------------------------------------------------------------

def _orient2d(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float, eps: float = 1e-9) -> bool:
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
    """Return True if closed segments [a1, a2] and [b1, b2] intersect or touch."""
    # Quick AABB reject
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
    """Ray-casting point-in-polygon test (inclusive of boundary)."""
    n = len(poly)
    inside = False
    for i in range(n):
        ax, ay = float(poly[i, 0]), float(poly[i, 1])
        bx, by = float(poly[(i + 1) % n, 0]), float(poly[(i + 1) % n, 1])
        if abs(_orient2d(ax, ay, bx, by, px, py)) <= eps and _on_segment(px, py, ax, ay, bx, by, eps):
            return True
        if (ay > py) != (by > py):
            x_cross = ax + (py - ay) * (bx - ax) / (by - ay)
            if px <= x_cross + eps:
                inside = not inside
    return inside


def polygons_overlap_and_distance_mm(poly_a: np.ndarray, poly_b: np.ndarray) -> tuple[bool, float]:
    """Exact polygon-polygon overlap check and minimum boundary distance (mm).

    Returns ``(overlaps, min_distance_mm)``. When ``overlaps`` is True, ``min_distance_mm == 0.0``.
    """
    # Compute bounding boxes first
    a_min_x, a_min_y = float(np.min(poly_a[:, 0])), float(np.min(poly_a[:, 1]))
    a_max_x, a_max_y = float(np.max(poly_a[:, 0])), float(np.max(poly_a[:, 1]))
    b_min_x, b_min_y = float(np.min(poly_b[:, 0])), float(np.min(poly_b[:, 1]))
    b_max_x, b_max_y = float(np.max(poly_b[:, 0])), float(np.max(poly_b[:, 1]))

    aabb_disjoint = (
        a_max_x < b_min_x - 1e-9
        or b_max_x < a_min_x - 1e-9
        or a_max_y < b_min_y - 1e-9
        or b_max_y < a_min_y - 1e-9
    )

    if not aabb_disjoint:
        na = len(poly_a)
        nb = len(poly_b)
        for i in range(na):
            a1 = (float(poly_a[i, 0]), float(poly_a[i, 1]))
            a2 = (float(poly_a[(i + 1) % na, 0]), float(poly_a[(i + 1) % na, 1]))
            for j in range(nb):
                b1 = (float(poly_b[j, 0]), float(poly_b[j, 1]))
                b2 = (float(poly_b[(j + 1) % nb, 0]), float(poly_b[(j + 1) % nb, 1]))
                if _segments_intersect(a1, a2, b1, b2):
                    return True, 0.0

        # No edges intersect: check containment (one polygon strictly inside another)
        if _point_in_polygon(float(poly_a[0, 0]), float(poly_a[0, 1]), poly_b):
            return True, 0.0
        if _point_in_polygon(float(poly_b[0, 0]), float(poly_b[0, 1]), poly_a):
            return True, 0.0

    # Non-overlapping: minimum distance between disjoint polygons is achieved between
    # a vertex of one polygon and an edge of the other.
    d_ab = float(np.min(_point_to_closed_polygon_distances(poly_a, poly_b)))
    d_ba = float(np.min(_point_to_closed_polygon_distances(poly_b, poly_a)))
    return False, min(d_ab, d_ba)


def verify_sheet_collisions(
    placed_parts: Sequence[Mapping[str, Any]],
    sheet_length_mm: float,
    sheet_width_mm: float,
    min_required_gap_mm: float = 0.0,
) -> dict[str, Any]:
    """Independently verify that every placed contour on a sheet is in-bounds and non-overlapping."""
    out_of_bounds_parts: list[str] = []
    overlap_pairs: list[dict[str, Any]] = []
    clearance_violations: list[dict[str, Any]] = []
    polys: list[tuple[str, np.ndarray]] = []

    for part in placed_parts:
        code = str(part.get("part_code") or part.get("layer_code") or f"L{part.get('layer_index', 0)}")
        poly = np.asarray(part["placed_polyline_mm"], dtype=np.float64)
        polys.append((code, poly))

        min_x = float(np.min(poly[:, 0]))
        max_x = float(np.max(poly[:, 0]))
        min_y = float(np.min(poly[:, 1]))
        max_y = float(np.max(poly[:, 1]))
        if (
            min_x < -1e-4
            or min_y < -1e-4
            or max_x > sheet_length_mm + 1e-4
            or max_y > sheet_width_mm + 1e-4
        ):
            out_of_bounds_parts.append(code)

    min_clearance: float | None = None
    for i in range(len(polys)):
        code_a, poly_a = polys[i]
        for j in range(i + 1, len(polys)):
            code_b, poly_b = polys[j]
            overlaps, dist_mm = polygons_overlap_and_distance_mm(poly_a, poly_b)
            if min_clearance is None or dist_mm < min_clearance:
                min_clearance = dist_mm
            if overlaps:
                overlap_pairs.append({"part_a": code_a, "part_b": code_b})
            elif min_required_gap_mm > 1e-6 and dist_mm + 1e-3 < min_required_gap_mm:
                clearance_violations.append(
                    {
                        "part_a": code_a,
                        "part_b": code_b,
                        "actual_gap_mm": round(dist_mm, 4),
                        "required_gap_mm": round(min_required_gap_mm, 4),
                    }
                )

    passed = len(out_of_bounds_parts) == 0 and len(overlap_pairs) == 0 and len(clearance_violations) == 0
    return {
        "passed": passed,
        "overlap_pair_count": len(overlap_pairs),
        "overlap_pairs": overlap_pairs,
        "out_of_bounds_count": len(out_of_bounds_parts),
        "out_of_bounds_parts": out_of_bounds_parts,
        "clearance_violation_count": len(clearance_violations),
        "clearance_violations": clearance_violations,
        "min_clearance_mm": round(min_clearance, 4) if min_clearance is not None else None,
    }


# ---------------------------------------------------------------------------
# Shelf Packing Engine (AABB + 0°/90° + Contour Collision Guard + Sheet Split)
# ---------------------------------------------------------------------------

def _normalize_part_polygon_mm(polyline_mm: Sequence[Sequence[float]]) -> tuple[np.ndarray, float, float, float, float]:
    """Normalize contour to CAD +X right / +Y up coordinates with bbox min at (0, 0)."""
    pts = _validate_polyline_mm(polyline_mm)
    min_x = float(np.min(pts[:, 0]))
    max_x = float(np.max(pts[:, 0]))
    min_y = float(np.min(pts[:, 1]))
    max_y = float(np.max(pts[:, 1]))
    w_mm = max_x - min_x
    h_mm = max_y - min_y
    if w_mm <= 1e-6 or h_mm <= 1e-6:
        raise ValueError("待排版轮廓包围盒长宽必须大于 0 mm。")

    cad_pts = _to_cad_coords(pts, origin_min_x=min_x, origin_max_y=max_y)
    # Re-zero strictly after rounding
    cad_pts[:, 0] -= float(np.min(cad_pts[:, 0]))
    cad_pts[:, 1] -= float(np.min(cad_pts[:, 1]))
    cad_pts = _ensure_ccw(_dedupe_closed_points(np.round(cad_pts, 4), eps=1e-6))
    area_mm2, perimeter_mm = _polygon_area_and_perimeter(cad_pts)
    width_mm = float(np.max(cad_pts[:, 0]) - np.min(cad_pts[:, 0]))
    height_mm = float(np.max(cad_pts[:, 1]) - np.min(cad_pts[:, 1]))
    return cad_pts, width_mm, height_mm, area_mm2, perimeter_mm


def _orient_and_translate_poly(
    local_poly_mm: np.ndarray,
    orig_w_mm: float,
    orig_h_mm: float,
    rotation_deg: int,
    tx_mm: float,
    ty_mm: float,
) -> tuple[np.ndarray, float, float]:
    """Rotate local [0,w]x[0,h] polygon by 0° or 90° CCW, keep origin at (0,0), then translate."""
    if rotation_deg == 90:
        rot = np.empty_like(local_poly_mm)
        rot[:, 0] = orig_h_mm - local_poly_mm[:, 1]
        rot[:, 1] = local_poly_mm[:, 0]
        rot[:, 0] -= float(np.min(rot[:, 0]))
        rot[:, 1] -= float(np.min(rot[:, 1]))
        pw, ph = orig_h_mm, orig_w_mm
    else:
        rot = local_poly_mm.copy()
        pw, ph = orig_w_mm, orig_h_mm

    placed = rot.copy()
    placed[:, 0] = np.round(placed[:, 0] + tx_mm, 4)
    placed[:, 1] = np.round(placed[:, 1] + ty_mm, 4)
    return placed, pw, ph


def _candidate_is_collision_free(
    cand_poly: np.ndarray,
    existing_polys: list[np.ndarray],
    sheet_length_mm: float,
    sheet_width_mm: float,
    effective_gap_mm: float,
) -> bool:
    if (
        float(np.min(cand_poly[:, 0])) < -1e-4
        or float(np.min(cand_poly[:, 1])) < -1e-4
        or float(np.max(cand_poly[:, 0])) > sheet_length_mm + 1e-4
        or float(np.max(cand_poly[:, 1])) > sheet_width_mm + 1e-4
    ):
        return False

    for other in existing_polys:
        overlaps, dist_mm = polygons_overlap_and_distance_mm(cand_poly, other)
        if overlaps:
            return False
        if effective_gap_mm > 1e-6 and dist_mm + 1e-3 < effective_gap_mm:
            return False
    return True


def nest_layers_on_sheets(
    layers: Sequence[Mapping[str, Any]],
    sheet_length_mm: float = DEFAULT_SHEET_LENGTH_MM,
    sheet_width_mm: float = DEFAULT_SHEET_WIDTH_MM,
    margin_mm: float = DEFAULT_MARGIN_MM,
    part_gap_mm: float = DEFAULT_PART_GAP_MM,
    kerf_mm: float = 0.0,
    allow_rotation: bool = True,
    forced_rotation_deg: int | None = None,
) -> dict[str, Any]:
    """Pack multiple layer contours onto sheets (mm) with AABB shelf nesting + contour collision checks.

    - Sheet X axis = ``sheet_length_mm`` (板材长, mm)
    - Sheet Y axis = ``sheet_width_mm`` (板材宽, mm)
    - Automatically splits across multiple sheets when all parts cannot fit on a single sheet.
    - Reports explicit warnings and ``unplaced_layers`` if any single contour exceeds sheet usable bounds.
    """
    if not layers:
        raise ValueError("待排版分层列表为空，请先生成分层方案。")

    s_len = float(sheet_length_mm)
    s_wid = float(sheet_width_mm)
    margin = float(margin_mm)
    part_gap = float(part_gap_mm)
    kerf = float(kerf_mm)

    if not math.isfinite(s_len) or s_len <= 0.0:
        raise ValueError("板材长度必须为大于 0 的毫米（mm）数值。")
    if not math.isfinite(s_wid) or s_wid <= 0.0:
        raise ValueError("板材宽度必须为大于 0 的毫米（mm）数值。")
    if not math.isfinite(margin) or margin < 0.0:
        raise ValueError("板材留边必须为非负毫米（mm）数值。")
    if not math.isfinite(part_gap) or part_gap < 0.0:
        raise ValueError("件间间距必须为非负毫米（mm）数值。")
    if not math.isfinite(kerf) or kerf < 0.0:
        raise ValueError("刀宽补偿必须为非负毫米（mm）数值。")
    if forced_rotation_deg is not None and int(forced_rotation_deg) not in (0, 90):
        raise ValueError("轮廓旋转只支持 0° 或 90°。")
    forced_rotation = int(forced_rotation_deg) if forced_rotation_deg is not None else None

    usable_len = s_len - 2.0 * margin
    usable_wid = s_wid - 2.0 * margin
    if usable_len <= 1e-3 or usable_wid <= 1e-3:
        raise ValueError(
            f"板材留边（{margin:.1f} mm）过大，超出板材尺寸 {s_len:.1f} × {s_wid:.1f} mm。"
        )

    effective_gap = round(part_gap + kerf, 4)

    prepared_parts: list[dict[str, Any]] = []
    unplaced_layers: list[dict[str, Any]] = []

    for idx, layer in enumerate(layers, start=1):
        layer_idx = int(layer.get("layer_index", idx))
        layer_code = str(layer.get("layer_code") or f"L{layer_idx}")
        raw_layer_pts = _validate_polyline_mm(layer["polyline_mm"])
        layer_img_min_x = float(np.min(raw_layer_pts[:, 0]))
        layer_img_max_y = float(np.max(raw_layer_pts[:, 1]))
        local_poly, w_mm, h_mm, area_mm2, perimeter_mm = _normalize_part_polygon_mm(
            layer["polyline_mm"]
        )

        local_supports: list[dict[str, Any]] = []
        for s_idx, sb in enumerate(layer.get("support_blocks") or [], start=1):
            if not isinstance(sb, Mapping):
                continue
            sb_img = support_block_to_polyline_mm(sb)
            sb_cad = _to_cad_coords(sb_img, origin_min_x=layer_img_min_x, origin_max_y=layer_img_max_y)
            local_supports.append(
                {
                    "id": str(sb.get("id") or f"{layer_code.lower()}-sup-{s_idx}"),
                    "label": str(sb.get("label") or f"S{s_idx}"),
                    "shape": str(sb.get("shape") or "rect"),
                    "assembly_order": max(1, int(sb.get("assembly_order", s_idx) or s_idx)),
                    "local_poly": sb_cad,
                }
            )

        local_np_zones: list[dict[str, Any]] = []
        for z_idx, npz in enumerate(layer.get("no_pressure_zones_applied") or [], start=1):
            if not isinstance(npz, Mapping):
                continue
            try:
                npz_img = no_pressure_zone_to_polyline_mm(npz)
                npz_cad = _to_cad_coords(
                    npz_img, origin_min_x=layer_img_min_x, origin_max_y=layer_img_max_y
                )
            except (TypeError, ValueError):
                continue
            local_np_zones.append(
                {
                    "zone_id": str(npz.get("zone_id") or npz.get("id") or f"npz-{z_idx}"),
                    "zone_name": str(npz.get("zone_name") or npz.get("name") or f"禁压区{z_idx}"),
                    "clearance_mm": float(npz.get("clearance_mm", 0.0) or 0.0),
                    "local_poly": npz_cad,
                }
            )

        orientations = placement_orientations(allow_rotation, forced_rotation, w_mm, h_mm)
        fits_any = any(
            orientation_fits_usable(rot, w_mm, h_mm, usable_len, usable_wid) for rot in orientations
        )

        if not fits_any:
            unplaced_layers.append(
                {
                    "layer_index": layer_idx,
                    "layer_code": layer_code,
                    "width_mm": round(w_mm, 4),
                    "height_mm": round(h_mm, 4),
                    "usable_length_mm": round(usable_len, 4),
                    "usable_width_mm": round(usable_wid, 4),
                    "reason": (
                        f"{layer_code} 轮廓包围盒（{w_mm:.1f} × {h_mm:.1f} mm）超出单张板材可用区"
                        f"（{usable_len:.1f} × {usable_wid:.1f} mm），无法排入，请增大板材尺寸或减小留边。"
                    ),
                }
            )
            continue

        prepared_parts.append(
            {
                "layer_index": layer_idx,
                "layer_code": layer_code,
                "thickness_mm": float(layer.get("thickness_mm", 0.0)),
                "offset_mm": float(layer.get("offset_mm", 0.0)),
                "scale_ratio": float(layer.get("scale_ratio", 1.0)),
                "z_start_mm": float(layer.get("z_start_mm", 0.0)),
                "z_end_mm": float(layer.get("z_end_mm", 0.0)),
                "local_poly": local_poly,
                "local_supports": local_supports,
                "local_np_zones": local_np_zones,
                "orig_w_mm": w_mm,
                "orig_h_mm": h_mm,
                "area_mm2": area_mm2,
                "perimeter_mm": perimeter_mm,
            }
        )

    # First-Fit Decreasing by max dimension then area (deterministic tie-break on layer_index)
    prepared_parts.sort(
        key=lambda p: (-max(p["orig_w_mm"], p["orig_h_mm"]), -p["area_mm2"], p["layer_index"])
    )

    # Each internal sheet tracks shelves and already-placed polygons
    sheets_state: list[dict[str, Any]] = []

    def _new_sheet_state(sheet_num: int) -> dict[str, Any]:
        return {
            "sheet_index": sheet_num,
            "shelves": [],  # list of {"y_mm": float, "height_mm": float, "cursor_x_mm": float}
            "parts": [],
            "polys": [],
        }

    def _try_place_on_sheet(
        sheet: dict[str, Any],
        part: dict[str, Any],
    ) -> tuple[dict[str, Any], np.ndarray] | None:
        orientations = placement_orientations(
            allow_rotation, forced_rotation, part["orig_w_mm"], part["orig_h_mm"]
        )

        best_score: tuple[int, float, float, float] | None = None
        best_action: dict[str, Any] | None = None

        shelves = sheet["shelves"]
        for rot in orientations:
            pw = part["orig_h_mm"] if rot == 90 else part["orig_w_mm"]
            ph = part["orig_w_mm"] if rot == 90 else part["orig_h_mm"]
            if pw > usable_len + 1e-6 or ph > usable_wid + 1e-6:
                continue

            # Option A: place onto an existing shelf
            for s_idx, shelf in enumerate(shelves):
                tx = shelf["cursor_x_mm"] + effective_gap
                ty = shelf["y_mm"]
                if tx + pw > s_len - margin + 1e-6:
                    continue
                is_last_shelf = s_idx == len(shelves) - 1
                if ph <= shelf["height_mm"] + 1e-6:
                    height_expand = 0.0
                elif is_last_shelf and ty + ph <= s_wid - margin + 1e-6:
                    height_expand = ph - shelf["height_mm"]
                else:
                    continue

                cand_poly, _, _ = _orient_and_translate_poly(
                    part["local_poly"],
                    part["orig_w_mm"],
                    part["orig_h_mm"],
                    rot,
                    tx,
                    ty,
                )
                if not _candidate_is_collision_free(
                    cand_poly, sheet["polys"], s_len, s_wid, effective_gap
                ):
                    continue

                # Prefer existing shelf without expansion, minimizing wasted vertical slack
                slack = abs(shelf["height_mm"] - ph) if height_expand == 0.0 else height_expand + 1000.0
                score = (0, height_expand, slack, ty)
                if best_score is None or score < best_score:
                    best_score = score
                    best_action = {
                        "kind": "existing_shelf",
                        "shelf_idx": s_idx,
                        "tx": tx,
                        "ty": ty,
                        "pw": pw,
                        "ph": ph,
                        "rot": rot,
                        "poly": cand_poly,
                    }

            # Option B: open a new shelf above existing shelves
            if shelves:
                last = shelves[-1]
                new_y = last["y_mm"] + last["height_mm"] + effective_gap
            else:
                new_y = margin
            tx = margin
            if new_y + ph <= s_wid - margin + 1e-6 and tx + pw <= s_len - margin + 1e-6:
                cand_poly, _, _ = _orient_and_translate_poly(
                    part["local_poly"],
                    part["orig_w_mm"],
                    part["orig_h_mm"],
                    rot,
                    tx,
                    new_y,
                )
                if _candidate_is_collision_free(
                    cand_poly, sheet["polys"], s_len, s_wid, effective_gap
                ):
                    score = (1, ph, new_y, tx)
                    if best_score is None or score < best_score:
                        best_score = score
                        best_action = {
                            "kind": "new_shelf",
                            "tx": tx,
                            "ty": new_y,
                            "pw": pw,
                            "ph": ph,
                            "rot": rot,
                            "poly": cand_poly,
                        }

        if best_action is None:
            return None

        if best_action["kind"] == "existing_shelf":
            shelf = shelves[best_action["shelf_idx"]]
            shelf["cursor_x_mm"] = best_action["tx"] + best_action["pw"]
            if best_action["ph"] > shelf["height_mm"]:
                shelf["height_mm"] = best_action["ph"]
        else:
            shelves.append(
                {
                    "y_mm": best_action["ty"],
                    "height_mm": best_action["ph"],
                    "cursor_x_mm": best_action["tx"] + best_action["pw"],
                }
            )

        placed_poly: np.ndarray = best_action["poly"]
        placed_supports: list[dict[str, Any]] = []
        for sb in part.get("local_supports") or []:
            sb_local: np.ndarray = sb["local_poly"]
            if int(best_action["rot"]) == 90:
                sb_rot = np.empty_like(sb_local)
                sb_rot[:, 0] = part["orig_h_mm"] - sb_local[:, 1]
                sb_rot[:, 1] = sb_local[:, 0]
            else:
                sb_rot = sb_local.copy()
            sb_rot[:, 0] = np.round(sb_rot[:, 0] + best_action["tx"], 4)
            sb_rot[:, 1] = np.round(sb_rot[:, 1] + best_action["ty"], 4)
            placed_supports.append(
                {
                    "id": sb["id"],
                    "label": sb["label"],
                    "shape": sb["shape"],
                    "assembly_order": sb["assembly_order"],
                    "placed_polyline_mm": [
                        [round(float(pt[0]), 4), round(float(pt[1]), 4)] for pt in sb_rot
                    ],
                }
            )

        placed_np_zones: list[dict[str, Any]] = []
        for npz in part.get("local_np_zones") or []:
            z_local: np.ndarray = npz["local_poly"]
            if int(best_action["rot"]) == 90:
                z_rot = np.empty_like(z_local)
                z_rot[:, 0] = part["orig_h_mm"] - z_local[:, 1]
                z_rot[:, 1] = z_local[:, 0]
            else:
                z_rot = z_local.copy()
            z_rot[:, 0] = np.round(z_rot[:, 0] + best_action["tx"], 4)
            z_rot[:, 1] = np.round(z_rot[:, 1] + best_action["ty"], 4)
            placed_np_zones.append(
                {
                    "zone_id": npz["zone_id"],
                    "zone_name": npz["zone_name"],
                    "clearance_mm": npz["clearance_mm"],
                    "placed_polyline_mm": [
                        [round(float(pt[0]), 4), round(float(pt[1]), 4)] for pt in z_rot
                    ],
                }
            )

        placed_record = {
            "layer_index": part["layer_index"],
            "layer_code": part["layer_code"],
            "sheet_index": sheet["sheet_index"],
            "x_mm": round(best_action["tx"], 4),
            "y_mm": round(best_action["ty"], 4),
            "placed_width_mm": round(best_action["pw"], 4),
            "placed_height_mm": round(best_action["ph"], 4),
            "rotation_deg": int(best_action["rot"]),
            "thickness_mm": round(part["thickness_mm"], 4),
            "offset_mm": round(part["offset_mm"], 4),
            "scale_ratio": round(part["scale_ratio"], 4),
            "z_start_mm": round(part["z_start_mm"], 4),
            "z_end_mm": round(part["z_end_mm"], 4),
            "area_mm2": round(part["area_mm2"], 3),
            "perimeter_mm": round(part["perimeter_mm"], 3),
            "bbox_mm": {
                "min_x_mm": round(best_action["tx"], 4),
                "min_y_mm": round(best_action["ty"], 4),
                "max_x_mm": round(best_action["tx"] + best_action["pw"], 4),
                "max_y_mm": round(best_action["ty"] + best_action["ph"], 4),
                "width_mm": round(best_action["pw"], 4),
                "height_mm": round(best_action["ph"], 4),
            },
            "placed_polyline_mm": [
                [round(float(pt[0]), 4), round(float(pt[1]), 4)] for pt in placed_poly
            ],
            "placed_support_blocks": placed_supports,
            "placed_no_pressure_zones": placed_np_zones,
        }
        sheet["parts"].append(placed_record)
        sheet["polys"].append(placed_poly)
        return placed_record, placed_poly

    for part in prepared_parts:
        placed = False
        for sheet in sheets_state:
            if _try_place_on_sheet(sheet, part) is not None:
                placed = True
                break
        if not placed:
            new_sheet = _new_sheet_state(len(sheets_state) + 1)
            res = _try_place_on_sheet(new_sheet, part)
            if res is not None:
                sheets_state.append(new_sheet)
            else:
                unplaced_layers.append(
                    {
                        "layer_index": part["layer_index"],
                        "layer_code": part["layer_code"],
                        "width_mm": round(part["orig_w_mm"], 4),
                        "height_mm": round(part["orig_h_mm"], 4),
                        "usable_length_mm": round(usable_len, 4),
                        "usable_width_mm": round(usable_wid, 4),
                        "reason": f"{part['layer_code']} 无法排入当前板材尺寸。",
                    }
                )

    sheet_area_mm2 = s_len * s_wid
    sheets_out: list[dict[str, Any]] = []
    total_contour_area_mm2 = 0.0
    total_bbox_area_mm2 = 0.0
    all_checks_passed = True
    total_overlap_pairs = 0
    total_out_of_bounds = 0
    global_min_clearance: float | None = None

    for sheet in sheets_state:
        # Sort parts cleanly by layer_index for readable UI / job-sheet display
        parts_sorted = sorted(sheet["parts"], key=lambda p: p["layer_index"])
        collision_report = verify_sheet_collisions(
            parts_sorted,
            sheet_length_mm=s_len,
            sheet_width_mm=s_wid,
            min_required_gap_mm=effective_gap,
        )
        if not collision_report["passed"]:
            all_checks_passed = False
        total_overlap_pairs += int(collision_report["overlap_pair_count"])
        total_out_of_bounds += int(collision_report["out_of_bounds_count"])
        mc = collision_report["min_clearance_mm"]
        if mc is not None and (global_min_clearance is None or mc < global_min_clearance):
            global_min_clearance = mc

        used_contour_area = sum(float(p["area_mm2"]) for p in parts_sorted)
        used_bbox_area = sum(
            float(p["placed_width_mm"]) * float(p["placed_height_mm"]) for p in parts_sorted
        )
        total_contour_area_mm2 += used_contour_area
        total_bbox_area_mm2 += used_bbox_area

        util_pct = (used_contour_area / sheet_area_mm2) * 100.0 if sheet_area_mm2 > 0 else 0.0
        bbox_util_pct = (used_bbox_area / sheet_area_mm2) * 100.0 if sheet_area_mm2 > 0 else 0.0

        sheets_out.append(
            {
                "sheet_index": sheet["sheet_index"],
                "sheet_code": f"板 {sheet['sheet_index']}",
                "sheet_length_mm": round(s_len, 4),
                "sheet_width_mm": round(s_wid, 4),
                "sheet_area_mm2": round(sheet_area_mm2, 3),
                "part_count": len(parts_sorted),
                "used_contour_area_mm2": round(used_contour_area, 3),
                "used_bbox_area_mm2": round(used_bbox_area, 3),
                "utilization_pct": round(util_pct, 2),
                "bbox_utilization_pct": round(bbox_util_pct, 2),
                "collision_check": collision_report,
                "parts": parts_sorted,
            }
        )

    sheet_count = len(sheets_out)
    total_sheet_area_mm2 = sheet_count * sheet_area_mm2
    overall_util_pct = (
        (total_contour_area_mm2 / total_sheet_area_mm2) * 100.0 if total_sheet_area_mm2 > 0 else 0.0
    )
    overall_bbox_util_pct = (
        (total_bbox_area_mm2 / total_sheet_area_mm2) * 100.0 if total_sheet_area_mm2 > 0 else 0.0
    )

    split_required = sheet_count > 1
    placed_count = sum(s["part_count"] for s in sheets_out)
    messages: list[str] = []
    if unplaced_layers:
        codes = "、".join(item["layer_code"] for item in unplaced_layers)
        messages.append(
            f"以下分层超出单张板材可用范围（{usable_len:.1f} × {usable_wid:.1f} mm）未能排入：{codes}，请增大板材尺寸或减小留边。"
        )
    if split_required:
        breakdown = "，".join(f"板 {s['sheet_index']}：{s['part_count']} 件" for s in sheets_out)
        messages.append(
            f"单张板材（{s_len:.0f} × {s_wid:.0f} mm）排不下全部 {placed_count} 层轮廓，已自动分板为 {sheet_count} 张板材（{breakdown}）。"
        )
    elif sheet_count == 1 and not unplaced_layers:
        messages.append(
            f"全部 {placed_count} 层轮廓已排入 1 张板材（{s_len:.0f} × {s_wid:.0f} mm），轮廓碰撞校验通过（0 重叠）。"
        )

    return {
        "unit": "mm",
        "sheet_length_mm": round(s_len, 4),
        "sheet_width_mm": round(s_wid, 4),
        "margin_mm": round(margin, 4),
        "part_gap_mm": round(part_gap, 4),
        "kerf_mm": round(kerf, 4),
        "effective_gap_mm": effective_gap,
        "allow_rotation": bool(allow_rotation) and forced_rotation is None,
        "forced_rotation_deg": forced_rotation,
        "total_layers": len(layers),
        "placed_count": placed_count,
        "unplaced_count": len(unplaced_layers),
        "sheet_count": sheet_count,
        "split_required": split_required,
        "has_unplaced": len(unplaced_layers) > 0,
        "total_sheet_area_mm2": round(total_sheet_area_mm2, 3),
        "total_contour_area_mm2": round(total_contour_area_mm2, 3),
        "total_bbox_area_mm2": round(total_bbox_area_mm2, 3),
        "overall_utilization_pct": round(overall_util_pct, 2),
        "overall_bbox_utilization_pct": round(overall_bbox_util_pct, 2),
        "collision_check": {
            "passed": all_checks_passed and len(unplaced_layers) == 0,
            "overlap_pair_count": total_overlap_pairs,
            "out_of_bounds_count": total_out_of_bounds,
            "min_clearance_mm": round(global_min_clearance, 4) if global_min_clearance is not None else None,
        },
        "messages": messages,
        "unplaced_layers": unplaced_layers,
        "sheets": sheets_out,
    }


# ---------------------------------------------------------------------------
# Nested Sheet DXF Export (one R2010 mm DXF per sheet)
# ---------------------------------------------------------------------------

def export_nested_sheet_dxf(
    output_path: str,
    nesting_result: Mapping[str, Any],
    project_name: str,
    task_code: str,
    material_name: str = "EPE-DEFAULT",
    material_status: str = "draft",
    equipment_name: str = "",
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    exported_at: str | None = None,
    bed_length_mm: float | None = None,
    bed_width_mm: float | None = None,
    common_edge_gap_mm: float | None = None,
) -> dict[str, Any]:
    """Export a nesting result to one R2010 mm DXF file per sheet.

    - If ``sheet_count == 1`` and ``output_path`` ends with ``.dxf``, writes directly to ``output_path``.
    - If ``sheet_count > 1`` and ``output_path`` ends with ``.dxf``, writes ``<stem>_板1.dxf``, ``<stem>_板2.dxf``, ...
    - If ``output_path`` is a directory, writes ``<task>_<project>_排版_板1.dxf``, ...
    """
    sheets = nesting_result.get("sheets") or []
    if not sheets:
        raise ValueError("排版结果为空，无法导出排版 DXF。")

    safe_project = _sanitize_dxf_text(project_name, fallback="Untitled Project")
    safe_task = _sanitize_dxf_text(task_code, fallback="PS-0000")
    safe_material = _sanitize_dxf_text(material_name, fallback="EPE-DEFAULT")
    safe_equipment = _sanitize_dxf_text(equipment_name, fallback="") if equipment_name else ""
    is_unfinalized = _is_material_unfinalized(material_status)
    mat_status_label = _material_status_label(material_status) or str(material_status)
    safe_exported_at = (
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not exported_at or not str(exported_at).strip()
        else _sanitize_dxf_text(exported_at, fallback="1970-01-01 00:00:00")
    )

    raw_out = Path(str(output_path).strip()).expanduser()
    sheet_count = len(sheets)
    unfinalized_suffix = f"_{MATERIAL_UNFINALIZED_TAG}" if is_unfinalized else ""

    if raw_out.suffix.lower() == ".dxf":
        out_dir = raw_out.parent
        base_stem = _sanitize_filename_stem(raw_out.stem, fallback=f"{safe_task}_{safe_project}_排版")
        single_exact_path = raw_out if sheet_count == 1 else None
    else:
        out_dir = raw_out
        base_stem = _sanitize_filename_stem(f"{safe_task}_{safe_project}_排版", fallback="packstudio_nested")
        single_exact_path = None

    if not out_dir.exists() or not out_dir.is_dir():
        raise FileNotFoundError(f"Export directory does not exist: {out_dir}")

    output_files: list[str] = []
    worst_chord_err = 0.0
    total_raw = 0
    total_dec = 0
    from .rules_engine import build_cutting_hints, outer_cut_sequence, sheet_hint_lines

    cutting_hints = build_cutting_hints(
        nesting_result,
        kerf_mm=float(nesting_result.get("kerf_mm") or 0.0),
        bed_length_mm=bed_length_mm,
        bed_width_mm=bed_width_mm,
        common_edge_gap_mm=common_edge_gap_mm,
    )

    for sheet in sheets:
        s_idx = int(sheet["sheet_index"])
        s_len = float(sheet["sheet_length_mm"])
        s_wid = float(sheet["sheet_width_mm"])
        util_pct = float(sheet.get("utilization_pct", 0.0))

        if single_exact_path is not None:
            file_path = single_exact_path
        else:
            file_path = out_dir / f"{base_stem}_板{s_idx}{unfinalized_suffix}.dxf"

        doc = _init_mm_dxf_document(safe_project)
        doc.header.custom_vars.append("PACKSTUDIO_PROJECT", safe_project)
        doc.header.custom_vars.append("PACKSTUDIO_TASK_CODE", safe_task)
        doc.header.custom_vars.append("PACKSTUDIO_EXPORT_MODE", "nested_sheet")
        doc.header.custom_vars.append("PACKSTUDIO_SHEET_INDEX", f"{s_idx}/{sheet_count}")
        doc.header.custom_vars.append("PACKSTUDIO_SHEET_SIZE_MM", f"{s_len:.2f} x {s_wid:.2f} mm")
        doc.header.custom_vars.append("PACKSTUDIO_UTILIZATION_PCT", f"{util_pct:.2f}%")
        doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_NAME", safe_material)
        doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_STATUS", mat_status_label)
        if safe_equipment:
            doc.header.custom_vars.append("PACKSTUDIO_EQUIPMENT", safe_equipment)
        if is_unfinalized:
            doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_UNFINALIZED", MATERIAL_UNFINALIZED_TAG)
        doc.header.custom_vars.append("PACKSTUDIO_EXPORTED_AT", safe_exported_at)
        doc.header.custom_vars.append("PACKSTUDIO_UNIT", "mm")

        doc.layers.add("SHEET", color=8, linetype="DASHED" if "DASHED" in doc.linetypes else "Continuous", lineweight=18)
        doc.layers.add("CUT", color=1, linetype="Continuous", lineweight=25)
        doc.layers.add("MARK", color=5, linetype="Continuous", lineweight=18)
        doc.layers.add("DIM", color=3, linetype="Continuous", lineweight=18)

        msp = doc.modelspace()

        # Sheet boundary rectangle [0, s_len] x [0, s_wid]
        msp.add_lwpolyline(
            [(0.0, 0.0), (round(s_len, 4), 0.0), (round(s_len, 4), round(s_wid, 4)), (0.0, round(s_wid, 4))],
            close=True,
            dxfattribs={"layer": "SHEET"},
        )

        # Each placed layer contour on CUT + label on MARK
        for part in sheet.get("parts", []):
            poly = np.asarray(part["placed_polyline_mm"], dtype=np.float64)
            dec_pts, raw_n, dec_n, chord_err, _ = decimate_closed_polyline_mm(
                poly, chord_tolerance_mm=chord_tolerance_mm
            )
            total_raw += raw_n
            total_dec += dec_n
            worst_chord_err = max(worst_chord_err, chord_err)

            cut_pts = [(float(p[0]), float(p[1])) for p in dec_pts]
            msp.add_lwpolyline(cut_pts, close=True, dxfattribs={"layer": "CUT"})

            bb = part["bbox_mm"]
            cx = 0.5 * (float(bb["min_x_mm"]) + float(bb["max_x_mm"]))
            cy = 0.5 * (float(bb["min_y_mm"]) + float(bb["max_y_mm"]))
            pw = float(part["placed_width_mm"])
            ph = float(part["placed_height_mm"])
            part_txt_h = max(3.0, min(14.0, min(pw, ph) * 0.09))
            rot_tag = f" R{part['rotation_deg']}°" if int(part.get("rotation_deg", 0)) else ""
            cut_no = outer_cut_sequence(cutting_hints, s_idx, str(part.get("layer_code") or ""))
            order_tag = f"#{cut_no} " if cut_no is not None else ""
            label_str = f"{order_tag}{part['layer_code']} ({safe_task}){rot_tag}"
            txt = msp.add_text(label_str, height=round(part_txt_h, 3), dxfattribs={"layer": "MARK"})
            txt.set_placement((round(cx, 4), round(cy, 4)), align=TextEntityAlignment.MIDDLE_CENTER)

            for sb in part.get("placed_support_blocks") or []:
                sb_poly_raw = sb.get("placed_polyline_mm") or []
                if len(sb_poly_raw) < 3:
                    continue
                if SUPPORT_DXF_LAYER not in doc.layers:
                    doc.layers.add(SUPPORT_DXF_LAYER, color=6, linetype="Continuous", lineweight=25)
                sb_np = np.asarray(sb_poly_raw, dtype=np.float64)
                sb_dec, _, _, _, _ = decimate_closed_polyline_mm(
                    sb_np, chord_tolerance_mm=chord_tolerance_mm
                )
                msp.add_lwpolyline(
                    [(float(p[0]), float(p[1])) for p in sb_dec],
                    close=True,
                    dxfattribs={"layer": SUPPORT_DXF_LAYER},
                )
                scx = 0.5 * (float(np.min(sb_dec[:, 0])) + float(np.max(sb_dec[:, 0])))
                scy = 0.5 * (float(np.min(sb_dec[:, 1])) + float(np.max(sb_dec[:, 1])))
                sb_lbl = _sanitize_dxf_text(str(sb.get("label") or "S1"), fallback="S1")
                sb_ord = max(1, int(sb.get("assembly_order", 1) or 1))
                sb_txt = msp.add_text(
                    f"{part['layer_code']}-{sb_lbl} (#{sb_ord})",
                    height=round(max(2.0, min(6.0, part_txt_h * 0.7)), 3),
                    dxfattribs={"layer": "MARK"},
                )
                sb_txt.set_placement((round(scx, 4), round(scy, 4)), align=TextEntityAlignment.MIDDLE_CENTER)

            for npz in part.get("placed_no_pressure_zones") or []:
                z_poly_raw = npz.get("placed_polyline_mm") or []
                if len(z_poly_raw) < 3:
                    continue
                if NO_PRESSURE_ZONE_DXF_LAYER not in doc.layers:
                    linetype = "DASHED" if "DASHED" in doc.linetypes else "Continuous"
                    doc.layers.add(
                        NO_PRESSURE_ZONE_DXF_LAYER,
                        color=30,
                        linetype=linetype,
                        lineweight=25,
                    )
                z_np = np.asarray(z_poly_raw, dtype=np.float64)
                z_dec, _, _, _, _ = decimate_closed_polyline_mm(
                    z_np, chord_tolerance_mm=chord_tolerance_mm
                )
                msp.add_lwpolyline(
                    [(float(p[0]), float(p[1])) for p in z_dec],
                    close=True,
                    dxfattribs={"layer": NO_PRESSURE_ZONE_DXF_LAYER},
                )
                zcx = 0.5 * (float(np.min(z_dec[:, 0])) + float(np.max(z_dec[:, 0])))
                zcy = 0.5 * (float(np.min(z_dec[:, 1])) + float(np.max(z_dec[:, 1])))
                z_name = _sanitize_dxf_text(str(npz.get("zone_name") or "禁压区"), fallback="NPZ")
                z_clr = float(npz.get("clearance_mm", 0.0) or 0.0)
                z_txt = msp.add_text(
                    f"{part['layer_code']}-禁压区:{z_name} (+{z_clr:.1f}mm)",
                    height=round(max(2.0, min(5.5, part_txt_h * 0.65)), 3),
                    dxfattribs={"layer": NO_PRESSURE_ZONE_DXF_LAYER},
                )
                z_txt.set_placement(
                    (round(zcx, 4), round(zcy, 4)), align=TextEntityAlignment.MIDDLE_CENTER
                )

        # Sheet dimensions on DIM
        max_side = max(s_len, s_wid)
        dim_txt = max(5.0, min(18.0, max_side * 0.014))
        dim_offset = max(16.0, dim_txt * 2.8)
        _add_bbox_and_dimensions(
            doc=doc,
            msp=msp,
            dim_layer="DIM",
            min_x=0.0,
            min_y=0.0,
            max_x=s_len,
            max_y=s_wid,
            dim_txt=dim_txt,
            dim_offset=dim_offset,
        )

        # Metadata footer block below sheet (y < 0)
        info_h = max(4.0, min(12.0, max_side * 0.010))
        info_step = info_h * 1.65
        info_y0 = -max(14.0, info_h * 2.5)
        info_lines = [
            f"Project: {safe_project} | Task: {safe_task} | Sheet: {s_idx}/{sheet_count}",
            f"Sheet: {s_len:.1f} x {s_wid:.1f} mm | Parts: {len(sheet.get('parts', []))} | Utilization: {util_pct:.2f}%",
            f"Material: {safe_material} [{mat_status_label}]"
            + (f" | Equipment: {safe_equipment}" if safe_equipment else ""),
            f"Exported: {safe_exported_at} | Unit: mm",
        ]
        if is_unfinalized:
            info_lines.insert(0, f"WARNING: 【{MATERIAL_UNFINALIZED_TAG}】 Material: {safe_material}")
        info_lines.extend(sheet_hint_lines(cutting_hints, s_idx))

        for idx_line, text_line in enumerate(info_lines):
            t_ent = msp.add_text(text_line, height=round(info_h, 3), dxfattribs={"layer": "MARK"})
            t_ent.set_placement((0.0, round(info_y0 - idx_line * info_step, 4)), align=TextEntityAlignment.TOP_LEFT)

        zoom.extents(msp)
        doc.saveas(str(file_path))
        output_files.append(str(file_path.resolve()))

    return {
        "unit": "mm",
        "dxf_version": "AC1024",
        "sheet_count": sheet_count,
        "primary_path": output_files[0],
        "output_files": output_files,
        "total_raw_vertex_count": total_raw,
        "total_decimated_vertex_count": total_dec,
        "max_chord_error_mm": round(worst_chord_err, 4),
        "material_unfinalized": is_unfinalized,
        "cutting_hints": cutting_hints,
    }
