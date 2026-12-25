"""Slice upright 3D scan meshes along Z into layered liner designs (strictly in millimetres).

Design:
- Uses the exact shared non-destructive pose transform ``apply_pose_rotation`` so the
  slices always align with the saved upright preview/bbox.
- Layer count follows the existing layering rule ``ceil(height / sheet_thickness)``;
  bottom (L1) and top (Ln) layers are ordinary full-thickness layers just like the
  photo-contour route.
- Each layer samples the posed mesh over its Z height interval and takes the union
  outer envelope of all cross-sections in that interval (maximum external contour).
- Inner cavities are never carved (outer boundary only). When a cross-section has
  multiple disconnected outer components, they are merged into a single union outer
  contour and a warning is surfaced to the caller.
- Layer contours are outward-offset by the selected clearance gap and fitted with the
  same simplified Bezier contour pipeline used by photo-derived layers; the resulting
  plan is structurally identical so existing nesting / batching / cost / job-sheet / DXF
  flows work unchanged.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from .contour import (
    _dedupe_closed_points,
    _ensure_ccw,
    _polygon_area_and_perimeter,
    simplify_and_fit_spline,
)
from .layers import compute_layer_count
from .mesh_pose import apply_pose_rotation
from .scan_model import ScanModelError, _compute_bbox_mm, parse_scan_mesh_file

SCAN_SLICE_SCALE_SOURCE = "scan_slice"
MAX_SECTION_SAMPLES_PER_LAYER = 24
RASTER_MAX_DIM_PX = 1600
_COMPONENT_AREA_FRACTION = 0.01
_COMPONENT_MIN_AREA_MM2 = 1.0

# Legacy unconditional policy notes from earlier releases; kept as constants so
# rules_engine / job_sheet / frontend can filter them out when loading historical
# SQLite layer_design_json records and avoid false-positive slicing warnings.
LEGACY_CAVITY_POLICY_NOTE = (
    "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。"
)
CAVITY_POLICY_NOTE = (
    "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面采用二维凸包外包合并。"
)
LEGACY_UNPOSED_POLICY_NOTE = (
    "模型尚未保存摆正姿态，已按当前导入方向沿 Z 轴切片；建议先完成摆正。"
)
UNPOSED_POLICY_NOTE = (
    "模型未应用非零摆正旋转，已按当前导入方向沿 Z 轴切片；建议先核对摆正姿态。"
)
LEGACY_SLICE_POLICY_NOTES: frozenset[str] = frozenset(
    {
        LEGACY_CAVITY_POLICY_NOTE,
        CAVITY_POLICY_NOTE,
        LEGACY_UNPOSED_POLICY_NOTE,
        UNPOSED_POLICY_NOTE,
    }
)


def is_legacy_slice_policy_note(text: str | None) -> bool:
    """Return True if a warning string is a non-anomaly policy note from current/legacy plans."""
    if not text:
        return False
    return str(text).strip() in LEGACY_SLICE_POLICY_NOTES


def _is_legacy_empty_fallback_text(text: str | None) -> bool:
    if not text or is_legacy_slice_policy_note(text):
        return False
    s = str(text)
    return ("无有效截面" in s) or ("沿用相邻层" in s)


def _is_legacy_multi_component_text(text: str | None) -> bool:
    if not text or is_legacy_slice_policy_note(text):
        return False
    s = str(text)
    return ("不连通" in s) or ("凸包外包" in s)


def extract_slicing_warning_summary(source: Mapping[str, Any] | None) -> dict[str, Any]:
    """Extract normalized scan-slicing anomaly & minor-island diagnostics.

    Accepts either a full ``layer_plan`` dict (new or legacy SQLite schema) or a
    pre-extracted ``slicing_warnings`` summary dict sent by Rust/frontend callers.
    Legacy unconditional policy notes are strictly ignored so old normal tasks
    never trigger false-positive rules or workshop alerts.
    """
    empty_indices: set[int] = set()
    empty_sources: dict[str, str] = {}
    multi_indices: set[int] = set()
    minor_indices: set[int] = set()
    dropped_minor_by_layer: dict[int, int] = {}
    layer_code_by_index: dict[int, str] = {}
    has_unindexed_empty = False
    has_unindexed_multi = False

    if not isinstance(source, Mapping):
        return {
            "empty_fallback_layers": [],
            "empty_fallback_layer_codes": [],
            "empty_fallback_sources": {},
            "multi_component_layers": [],
            "multi_component_layer_codes": [],
            "minor_component_layers": [],
            "minor_component_layer_codes": [],
            "dropped_minor_component_total": 0,
            "has_empty_fallback": False,
            "has_multi_component": False,
            "has_minor_components": False,
            "has_slicing_warnings": False,
        }

    # 1) Top-level structured arrays (present on new plans and pre-extracted summaries)
    for raw_idx in source.get("empty_fallback_layers") or []:
        try:
            idx = int(raw_idx)
            if idx > 0:
                empty_indices.add(idx)
        except (TypeError, ValueError):
            continue

    raw_sources = source.get("empty_fallback_sources")
    if isinstance(raw_sources, Mapping):
        for k, v in raw_sources.items():
            ks = str(k).strip()
            vs = str(v).strip()
            if ks and vs:
                empty_sources[ks] = vs

    for raw_idx in source.get("multi_component_layers") or []:
        try:
            idx = int(raw_idx)
            if idx > 0:
                multi_indices.add(idx)
        except (TypeError, ValueError):
            continue

    for raw_idx in source.get("minor_component_layers") or []:
        try:
            idx = int(raw_idx)
            if idx > 0:
                minor_indices.add(idx)
        except (TypeError, ValueError):
            continue

    # 2) Per-layer fields (authoritative when present; includes legacy warning-text fallback)
    for pos, lyr in enumerate(source.get("layers") or [], start=1):
        if not isinstance(lyr, Mapping):
            continue
        try:
            idx = int(lyr.get("layer_index") or pos)
        except (TypeError, ValueError):
            idx = pos
        code = str(lyr.get("layer_code") or f"L{idx}")
        layer_code_by_index[idx] = code

        raw_warn = lyr.get("warning")
        is_empty = lyr.get("is_empty_fallback")
        if is_empty is True or (is_empty is None and _is_legacy_empty_fallback_text(raw_warn)):
            empty_indices.add(idx)
            fb_code = lyr.get("fallback_from_layer_code")
            if fb_code:
                empty_sources[code] = str(fb_code)
            elif lyr.get("fallback_from_layer_index") is not None:
                try:
                    empty_sources[code] = f"L{int(lyr['fallback_from_layer_index'])}"
                except (TypeError, ValueError):
                    pass

        is_multi = lyr.get("is_multi_component")
        if is_multi is True or (is_multi is None and _is_legacy_multi_component_text(raw_warn)):
            multi_indices.add(idx)

        raw_minor = lyr.get("dropped_minor_component_count")
        if raw_minor is not None:
            try:
                minor_cnt = max(0, int(raw_minor))
            except (TypeError, ValueError):
                minor_cnt = 0
            if minor_cnt > 0:
                minor_indices.add(idx)
                dropped_minor_by_layer[idx] = minor_cnt

    # 3) Legacy top-level warnings fallback (only non-policy notes, when layer indices unavailable)
    for raw_w in source.get("warnings") or []:
        text = str(raw_w).strip() if raw_w is not None else ""
        if not text or is_legacy_slice_policy_note(text):
            continue
        if _is_legacy_empty_fallback_text(text) and not empty_indices:
            has_unindexed_empty = True
        if _is_legacy_multi_component_text(text) and not multi_indices:
            has_unindexed_multi = True

    sorted_empty = sorted(empty_indices)
    sorted_multi = sorted(multi_indices)
    sorted_minor = sorted(minor_indices)

    def _code_for(i: int) -> str:
        return layer_code_by_index.get(i, f"L{i}")

    empty_codes = [_code_for(i) for i in sorted_empty]
    multi_codes = [_code_for(i) for i in sorted_multi]
    minor_codes = [_code_for(i) for i in sorted_minor]

    raw_total_minor = source.get("dropped_minor_component_total")
    try:
        top_minor_total = max(0, int(raw_total_minor)) if raw_total_minor is not None else 0
    except (TypeError, ValueError):
        top_minor_total = 0
    layer_minor_total = sum(dropped_minor_by_layer.values())
    dropped_minor_total = max(top_minor_total, layer_minor_total)

    has_empty = bool(sorted_empty) or bool(source.get("empty_fallback_warning")) or has_unindexed_empty
    has_multi = bool(sorted_multi) or bool(source.get("multi_component_warning")) or has_unindexed_multi
    has_minor = dropped_minor_total > 0 or bool(sorted_minor)

    return {
        "empty_fallback_layers": sorted_empty,
        "empty_fallback_layer_codes": empty_codes,
        "empty_fallback_sources": empty_sources,
        "multi_component_layers": sorted_multi,
        "multi_component_layer_codes": multi_codes,
        "minor_component_layers": sorted_minor,
        "minor_component_layer_codes": minor_codes,
        "dropped_minor_component_total": dropped_minor_total,
        "has_empty_fallback": has_empty,
        "has_multi_component": has_multi,
        "has_minor_components": has_minor,
        "has_slicing_warnings": has_empty or has_multi,
    }


def _slice_segments(vertices: np.ndarray, faces: np.ndarray, z_mm: float) -> np.ndarray:
    """Intersect triangles with horizontal plane ``z = z_mm`` -> (S, 2, 2) XY segments."""
    if faces.shape[0] == 0:
        return np.empty((0, 2, 2), dtype=np.float64)
    tri = vertices[faces]  # (F, 3, 3)
    d = float(z_mm) - tri[:, :, 2]  # signed distance to plane
    pos = d > 0.0

    def edge_points(i: int, j: int) -> tuple[np.ndarray, np.ndarray]:
        da = d[:, i]
        db = d[:, j]
        mask = pos[:, i] != pos[:, j]
        denom = da - db
        safe = np.where(np.abs(denom) > 1e-15, denom, 1.0)
        t = np.where(mask, da / safe, 0.0)
        p = tri[:, i, :2] + t[:, None] * (tri[:, j, :2] - tri[:, i, :2])
        return p, mask

    p01, m01 = edge_points(0, 1)
    p12, m12 = edge_points(1, 2)
    p20, m20 = edge_points(2, 0)

    blocks: list[np.ndarray] = []
    for p_a, p_b, mask in (
        (p01, p12, m01 & m12),
        (p12, p20, m12 & m20),
        (p20, p01, m20 & m01),
    ):
        if np.any(mask):
            blocks.append(np.stack([p_a[mask], p_b[mask]], axis=1))
    if not blocks:
        return np.empty((0, 2, 2), dtype=np.float64)
    return np.concatenate(blocks, axis=0)


def _segments_to_loops(segments: np.ndarray, quant_scale: float = 1000.0) -> list[np.ndarray]:
    """Stitch unordered cross-section segments into closed (or near-closed) polylines."""
    if segments.shape[0] == 0:
        return []
    segs = segments.astype(np.float64, copy=False)
    lengths = np.hypot(segs[:, 1, 0] - segs[:, 0, 0], segs[:, 1, 1] - segs[:, 0, 1])
    keep = lengths > 1e-7
    segs = segs[keep]
    if segs.shape[0] == 0:
        return []

    def key_of(pt: np.ndarray) -> tuple[int, int]:
        return (int(round(float(pt[0]) * quant_scale)), int(round(float(pt[1]) * quant_scale)))

    adj: dict[tuple[int, int], list[tuple[int, tuple[int, int], np.ndarray]]] = {}
    seg_keys: list[tuple[tuple[int, int], tuple[int, int]]] = []
    unused: set[int] = set()
    for idx in range(segs.shape[0]):
        a_pt = segs[idx, 0]
        b_pt = segs[idx, 1]
        ka = key_of(a_pt)
        kb = key_of(b_pt)
        if ka == kb:
            continue
        seg_keys.append((ka, kb))
        idx_keep = len(seg_keys) - 1
        unused.add(idx_keep)
        adj.setdefault(ka, []).append((idx_keep, kb, b_pt))
        adj.setdefault(kb, []).append((idx_keep, ka, a_pt))

    if not unused:
        return []
    # seg_keys index must line up with segs used for lookup; build endpoints map.
    endpoints: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    cursor = 0
    for idx in range(segs.shape[0]):
        a_pt = segs[idx, 0]
        b_pt = segs[idx, 1]
        if key_of(a_pt) == key_of(b_pt):
            continue
        endpoints[cursor] = (a_pt, b_pt)
        cursor += 1

    loops: list[np.ndarray] = []
    while unused:
        start_idx = next(iter(unused))
        unused.remove(start_idx)
        ka, kb = seg_keys[start_idx]
        start_pt, next_pt = endpoints[start_idx]
        pts: list[np.ndarray] = [start_pt, next_pt]
        start_key = ka
        curr_key = kb
        guard = 0
        while curr_key != start_key and guard <= len(seg_keys) + 2:
            guard += 1
            chosen = None
            for cand in adj.get(curr_key, []):
                if cand[0] in unused:
                    chosen = cand
                    break
            if chosen is None:
                break
            c_idx, other_key, other_pt = chosen
            unused.remove(c_idx)
            pts.append(other_pt)
            curr_key = other_key
        if len(pts) >= 3:
            arr = np.asarray(pts, dtype=np.float64)
            if np.hypot(arr[-1, 0] - arr[0, 0], arr[-1, 1] - arr[0, 1]) < 1e-6:
                arr = arr[:-1]
            if len(arr) >= 3:
                loops.append(arr)
    return loops


def _raster_union_outer_contour(
    loops_by_sample: Sequence[Sequence[np.ndarray]],
) -> dict[str, Any]:
    """Rasterize all loops of all Z samples and return outer contour + component diagnostics.

    Why we track minor components separately instead of silently dropping them:
    Small scan-noise speckles (< max(1.0 mm², 1% * largest_area)) should not trigger a
    wide 2D convex hull across empty space, yet operators and QA still need visibility
    into how many secondary islands were excluded on each layer.
    """
    empty_res: dict[str, Any] = {
        "outer": np.empty((0, 2), dtype=np.float64),
        "is_multi_component": False,
        "component_count": 0,
        "major_component_count": 0,
        "dropped_minor_component_count": 0,
        "merge_strategy": "none",
    }
    all_loops = [loop for loops in loops_by_sample for loop in loops if len(loop) >= 3]
    if not all_loops:
        return empty_res
    all_pts = np.vstack(all_loops)
    min_x = float(np.min(all_pts[:, 0]))
    max_x = float(np.max(all_pts[:, 0]))
    min_y = float(np.min(all_pts[:, 1]))
    max_y = float(np.max(all_pts[:, 1]))
    span_x = max(max_x - min_x, 1e-3)
    span_y = max(max_y - min_y, 1e-3)
    max_span = max(span_x, span_y)
    step = max(0.04, min(0.25, max_span / float(RASTER_MAX_DIM_PX)))
    pad = 2.0 * step
    origin_x = min_x - pad
    origin_y = min_y - pad
    cols = int(math.ceil((span_x + 2.0 * pad) / step)) + 2
    rows = int(math.ceil((span_y + 2.0 * pad) / step)) + 2

    mask = np.zeros((rows, cols), dtype=np.uint8)
    shift = 4
    fixed_scale = float(1 << shift)
    for loop in all_loops:
        grid = np.empty_like(loop)
        grid[:, 0] = (loop[:, 0] - origin_x) / step
        grid[:, 1] = (loop[:, 1] - origin_y) / step
        poly_fixed = np.round(grid * fixed_scale).astype(np.int32).reshape(-1, 1, 2)
        cv2.fillPoly(mask, [poly_fixed], 255, shift=shift)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return empty_res

    converted: list[tuple[float, np.ndarray]] = []
    for cnt in contours:
        pts_px = cnt.reshape(-1, 2).astype(np.float64)
        if pts_px.shape[0] < 3:
            continue
        pts_mm = np.column_stack(
            [origin_x + pts_px[:, 0] * step, origin_y + pts_px[:, 1] * step]
        )
        area, _ = _polygon_area_and_perimeter(pts_mm)
        if area > 0.0:
            converted.append((area, pts_mm))
    if not converted:
        return empty_res

    converted.sort(key=lambda item: item[0], reverse=True)
    largest_area = converted[0][0]
    area_threshold = max(_COMPONENT_MIN_AREA_MM2, _COMPONENT_AREA_FRACTION * largest_area)
    # The largest component is always retained as the primary contour even on tiny tips;
    # secondary islands below area_threshold are excluded from convex-hull merging and
    # counted explicitly as dropped_minor_component_count.
    major = [converted[0][1]] + [
        pts for area, pts in converted[1:] if area >= area_threshold
    ]
    component_count = len(converted)
    major_component_count = len(major)
    dropped_minor_component_count = component_count - major_component_count
    multi_component = major_component_count > 1
    if multi_component:
        hull_input = np.vstack(major).astype(np.float32)
        hull = cv2.convexHull(hull_input).reshape(-1, 2).astype(np.float64)
        outer = hull
        merge_strategy = "convex_hull"
    else:
        outer = converted[0][1]
        merge_strategy = "none"
    outer = _ensure_ccw(_dedupe_closed_points(outer, eps=1e-6))
    return {
        "outer": outer,
        "is_multi_component": multi_component,
        "component_count": component_count,
        "major_component_count": major_component_count,
        "dropped_minor_component_count": dropped_minor_component_count,
        "merge_strategy": merge_strategy,
    }


def _layer_sample_levels(
    z_start: float,
    z_end: float,
    vertex_z_levels: np.ndarray,
    thickness: float,
) -> list[float]:
    """Pick deterministic Z sampling planes strictly inside the layer interval."""
    lo = float(z_start)
    hi = float(z_end)
    span = hi - lo
    if span <= 1e-6:
        return [0.5 * (lo + hi)]
    eps = max(1e-4, min(thickness * 1e-3, 0.02, span * 1e-3))
    inner_lo = lo + eps
    inner_hi = hi - eps
    if inner_hi <= inner_lo:
        return [0.5 * (lo + hi)]

    levels: list[float] = [inner_lo, inner_hi, 0.5 * (lo + hi)]
    inside = vertex_z_levels[(vertex_z_levels > inner_lo) & (vertex_z_levels < inner_hi)]
    if inside.size > 0:
        uniq = np.unique(np.round(inside, 4))
        if uniq.size <= MAX_SECTION_SAMPLES_PER_LAYER:
            levels.extend(float(v) for v in uniq)
        else:
            pick = np.linspace(0, uniq.size - 1, MAX_SECTION_SAMPLES_PER_LAYER)
            levels.extend(float(uniq[int(round(i))]) for i in pick)
    else:
        # Dense scan slabs: sample evenly to capture curved silhouettes within the layer.
        for k in range(1, 8):
            levels.append(lo + span * k / 8.0)

    # Include midpoints between sorted unique levels (helps capture slab maxima / transitions).
    base_levels = sorted(set(round(v, 5) for v in levels))
    mids = [
        0.5 * (base_levels[i] + base_levels[i + 1])
        for i in range(len(base_levels) - 1)
        if base_levels[i + 1] - base_levels[i] > 1e-4
    ]
    merged = sorted(set(base_levels + [round(v, 5) for v in mids]))
    if len(merged) > MAX_SECTION_SAMPLES_PER_LAYER * 2:
        step = len(merged) / float(MAX_SECTION_SAMPLES_PER_LAYER * 2)
        merged = [merged[int(i * step)] for i in range(MAX_SECTION_SAMPLES_PER_LAYER * 2)]
        merged[-1] = round(inner_hi, 5)
    return merged


def generate_scan_model_layer_plan(
    file_path: str,
    scale_factor: float = 1.0,
    pose_rotation_deg: Sequence[float] = (0.0, 0.0, 0.0),
    sheet_thickness_mm: float = 30.0,
    default_offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
) -> dict[str, Any]:
    """Slice a posed scan mesh along Z into a layer plan identical to photo contour plans."""
    thickness = float(sheet_thickness_mm)
    offset = float(default_offset_mm)
    tol = float(tolerance_mm)
    if not math.isfinite(thickness) or thickness <= 0.0:
        raise ValueError("材料板厚必须为大于 0 的毫米数值。")
    if not math.isfinite(offset) or offset < 0.0 or offset > 200.0:
        raise ValueError("外扩间隙必须在 0 到 200 mm 之间。")
    if not math.isfinite(tol) or tol <= 0.0:
        raise ValueError("拟合容差必须为大于 0 的毫米数值。")
    if len(pose_rotation_deg) != 3:
        raise ScanModelError("INVALID_ROTATION", "姿态旋转必须包含 X/Y/Z 三个角度值。")

    parsed = parse_scan_mesh_file(file_path, scale_factor=scale_factor)
    scaled_verts = parsed["scaled_vertices"]
    faces = parsed["faces"].astype(np.int64, copy=False)
    posed_verts, _ = apply_pose_rotation(scaled_verts, pose_rotation_deg)
    bbox = _compute_bbox_mm(posed_verts)
    height = float(bbox["height_z_mm"])
    if height <= 0.0:
        raise ValueError("摆正后模型高度必须大于 0 mm，无法切片。")
    layer_count = compute_layer_count(height, thickness)

    vertex_z = np.unique(np.round(posed_verts[:, 2], 4))
    face_z = posed_verts[faces][:, :, 2]
    face_z_min = np.min(face_z, axis=1)
    face_z_max = np.max(face_z, axis=1)

    # Keep policy_notes separate from warnings so plan["warnings"] strictly reflects
    # genuine slicing anomalies (empty-layer fallback / multi-component convex-hull merge)
    # and remains [] for normal single-component models with no empty layers.
    warnings: list[str] = []
    policy_notes: list[str] = [CAVITY_POLICY_NOTE]
    diagnostic_notes: list[str] = []
    pose_applied = any(abs(float(v)) > 1e-9 for v in pose_rotation_deg)
    if not pose_applied:
        policy_notes.append(UNPOSED_POLICY_NOTE)

    layers_out: list[dict[str, Any]] = []
    empty_fallback_layers: list[int] = []
    multi_component_layers: list[int] = []
    minor_component_layers: list[int] = []
    dropped_minor_component_total = 0
    fallback_section: np.ndarray | None = None
    fallback_layer_index: int | None = None
    fallback_layer_code: str | None = None

    for idx in range(1, layer_count + 1):
        z_start = round((idx - 1) * thickness, 4)
        z_end = round(idx * thickness, 4)
        z_lo = max(0.0, min(z_start, height))
        z_hi = max(0.0, min(z_end, height))
        if z_hi <= z_lo:
            z_hi = min(height, z_lo + 1e-3)
            if z_hi <= z_lo:
                z_lo = max(0.0, z_hi - 1e-3)
        layer_code = f"L{idx}"
        levels = _layer_sample_levels(z_lo, z_hi, vertex_z, thickness)

        # Restrict triangles to those overlapping the layer Z interval for speed.
        overlap = (face_z_max >= z_lo - 1e-6) & (face_z_min <= z_hi + 1e-6)
        layer_faces = faces[overlap]
        loops_by_sample: list[list[np.ndarray]] = []
        for z_mm in levels:
            segs = _slice_segments(posed_verts, layer_faces, z_mm)
            loops = _segments_to_loops(segs)
            if loops:
                loops_by_sample.append(loops)

        contour_res = _raster_union_outer_contour(loops_by_sample)
        outer: np.ndarray = contour_res["outer"]
        is_multi = bool(contour_res["is_multi_component"])
        component_count = int(contour_res["component_count"])
        major_component_count = int(contour_res["major_component_count"])
        dropped_minor = int(contour_res["dropped_minor_component_count"])
        merge_strategy = str(contour_res["merge_strategy"])

        is_empty_fallback = False
        fallback_from_idx: int | None = None
        fallback_from_code: str | None = None
        layer_warning: str | None = None

        if outer.shape[0] < 3:
            if fallback_section is not None and fallback_layer_index is not None and fallback_layer_code is not None:
                outer = fallback_section.copy()
                is_empty_fallback = True
                fallback_from_idx = fallback_layer_index
                fallback_from_code = fallback_layer_code
                is_multi = False
                component_count = 0
                major_component_count = 0
                dropped_minor = 0
                merge_strategy = "none"
                empty_fallback_layers.append(idx)
                layer_warning = (
                    f"{layer_code} 在 Z {z_lo:.1f}–{z_hi:.1f} mm 区间内无有效截面，"
                    f"已沿用相邻层 {fallback_from_code} 外轮廓，请复核贴合度。"
                )
                warnings.append(layer_warning)
            else:
                raise ValueError(
                    f"{layer_code}（Z {z_lo:.1f}–{z_hi:.1f} mm）未提取到有效截面轮廓，请检查模型是否封闭。"
                )
        else:
            fallback_section = outer.copy()
            fallback_layer_index = idx
            fallback_layer_code = layer_code

        if is_multi:
            multi_component_layers.append(idx)
            layer_warning = (
                f"{layer_code} 截面存在 {major_component_count} 个不连通主区域，"
                "已采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。"
            )
            warnings.append(layer_warning)

        if dropped_minor > 0:
            minor_component_layers.append(idx)
            dropped_minor_component_total += dropped_minor
            diagnostic_notes.append(
                f"{layer_code} 检测到 {dropped_minor} 处微小分离岛"
                "（面积低于 max(1.0 mm², 主截面 1%)），已排除且未并入凸包轮廓。"
            )

        section_fit = simplify_and_fit_spline(outer, tolerance_mm=tol)
        section_pts = np.asarray(section_fit["polyline_mm"], dtype=np.float64)
        if offset > 1e-6:
            from .contour import offset_polygon_outward_mm

            offset_raw = offset_polygon_outward_mm(
                section_pts, offset_mm=offset, fast_preview=False
            )
            fitted = simplify_and_fit_spline(offset_raw, tolerance_mm=tol)
        else:
            fitted = section_fit

        poly_np = np.asarray(fitted["polyline_mm"], dtype=np.float64)
        area_mm2, perimeter_mm = _polygon_area_and_perimeter(poly_np)
        layer_obj: dict[str, Any] = {
            "layer_index": idx,
            "layer_code": layer_code,
            "z_start_mm": z_start,
            "z_end_mm": z_end,
            "thickness_mm": round(thickness, 4),
            "scale_ratio": 1.0,
            "scale_x_ratio": 1.0,
            "scale_y_ratio": 1.0,
            "scale_source": SCAN_SLICE_SCALE_SOURCE,
            "offset_mm": round(offset, 4),
            "bbox_mm": dict(fitted["bbox_mm"]),
            "area_mm2": round(area_mm2, 3),
            "perimeter_mm": round(perimeter_mm, 3),
            "raw_vertex_count": int(len(fitted["polyline_mm"])),
            "polyline_mm": fitted["polyline_mm"],
            "bezier_segments_mm": fitted["bezier_segments_mm"],
            "support_blocks": [],
            "section_polyline_mm": section_fit["polyline_mm"],
            "section_bbox_mm": dict(section_fit["bbox_mm"]),
            "section_bezier_segments_mm": section_fit["bezier_segments_mm"],
            "slice_sample_count": len(levels),
            "is_empty_fallback": bool(is_empty_fallback),
            "fallback_from_layer_index": fallback_from_idx,
            "fallback_from_layer_code": fallback_from_code,
            "is_multi_component": bool(is_multi),
            "component_count": component_count,
            "major_component_count": major_component_count,
            "dropped_minor_component_count": dropped_minor,
            "merge_strategy": merge_strategy,
            "warning": layer_warning,
        }
        layers_out.append(layer_obj)

    total_liner_height_mm = round(layer_count * thickness, 4)
    height_excess_mm = round(max(0.0, total_liner_height_mm - height), 4)
    return {
        "unit": "mm",
        "slice_source": SCAN_SLICE_SCALE_SOURCE,
        "artifact_height_mm": round(height, 4),
        "sheet_thickness_mm": round(thickness, 4),
        "layer_count": int(layer_count),
        "total_liner_height_mm": total_liner_height_mm,
        "height_excess_mm": height_excess_mm,
        "default_offset_mm": round(offset, 4),
        "tolerance_mm": round(tol, 4),
        "profile_applied": False,
        "profile_mode": None,
        "profile_fallback_reason": None,
        "model_filename": parsed["filename"],
        "model_bbox_mm": bbox,
        "pose_rotation_deg": [round(float(v), 4) for v in pose_rotation_deg],
        "pose_applied": bool(pose_applied),
        "cavity_policy": "outer_envelope_only",
        "empty_fallback_layers": empty_fallback_layers,
        "empty_fallback_warning": bool(empty_fallback_layers),
        "multi_component_layers": multi_component_layers,
        "multi_component_warning": bool(multi_component_layers),
        "minor_component_layers": minor_component_layers,
        "dropped_minor_component_total": dropped_minor_component_total,
        "policy_notes": policy_notes,
        "diagnostic_notes": diagnostic_notes,
        "warnings": warnings,
        "layers": layers_out,
    }
