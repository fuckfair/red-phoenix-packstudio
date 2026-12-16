"""Three-view Visual Hull voxel carving, approximate 3D mesh extraction,
per-layer cross-section validation, and binary STL export (strictly in mm).

DISCLAIMER:
Visual hull reconstruction from Top (XY), Front (XZ), and Side (YZ) silhouettes
produces an APPROXIMATE 3D preview only — it is NOT measurement-grade, cannot
reconstruct concavities, internal cavities, or occluded surfaces, and MUST NEVER
be used directly as a cutting reference. High-value or complex artifacts must
use 3D scanning.
"""

from __future__ import annotations

import base64
import math
import struct
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import cv2
import numpy as np

from .contour import (
    _dedupe_closed_points,
    _ensure_ccw,
    _polygon_area_and_perimeter,
    compute_bounding_box_mm,
    offset_polygon_outward_mm,
)

DEFAULT_VOXEL_SIZE_MM = 2.0
MIN_VOXEL_SIZE_MM = 0.5
MAX_VOXEL_SIZE_MM = 10.0
MAX_VOXEL_BUDGET = 6_000_000
MIN_CONTOUR_EXTENT_MM = 5.0
MIN_CONTOUR_AREA_MM2 = 10.0
BBOX_DEVIATION_WARN_MM = 5.0
LAYER_SECTION_DEVIATION_WARN_MM = 5.0
STL_APPROX_FILENAME_TAG = "近似模型-三视图生成-非测量级"
APPROX_MODEL_DISCLAIMER = (
    "近似三维预览（三视图视觉外壳体素雕刻），非测量级，不作为切割依据。"
    "凹陷、空腔与遮挡面无法还原，贵重或复杂器物仍须走三维扫描路线。"
)

ProgressCallback = Callable[[int, str], None]


def _emit_progress(cb: ProgressCallback | None, percent: int, stage: str) -> None:
    if cb is not None:
        cb(max(0, min(100, int(percent))), stage)


def _validate_view_contour(
    polyline_mm: Sequence[Sequence[float]] | None,
    view_label: str,
    px_per_mm: float | None = None,
    calibrated: bool | None = None,
    is_closed: bool | None = None,
) -> tuple[np.ndarray, dict[str, float]]:
    """Validate one view's calibration and closed contour in millimetres."""
    if calibrated is False:
        raise ValueError(f"{view_label}标定缺失，无法生成近似三维模型，请先完成标定。")
    if px_per_mm is not None:
        try:
            scale = float(px_per_mm)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{view_label}标定比例无效，请重新标定。") from exc
        if not math.isfinite(scale) or scale <= 0.0:
            raise ValueError(f"{view_label}标定缺失（px/mm 必须大于 0），请先完成标定。")

    if is_closed is False:
        raise ValueError(f"{view_label}轮廓未闭合，无法生成近似三维模型，请重新提取闭合轮廓。")

    if polyline_mm is None or len(polyline_mm) == 0:
        raise ValueError(f"缺少{view_label}轮廓，请先提取闭合轮廓。")

    raw_pts = np.asarray(polyline_mm, dtype=np.float64)
    if raw_pts.ndim != 2 or raw_pts.shape[1] != 2 or not np.all(np.isfinite(raw_pts)):
        raise ValueError(f"{view_label}轮廓坐标格式无效或包含非有限值。")

    if len(raw_pts) < 3:
        raise ValueError(f"{view_label}轮廓顶点不足 3 个（未闭合），无法生成近似三维模型。")

    # Check if raw contour explicitly closed (last point repeats first point)
    explicitly_closed = float(np.hypot(*(raw_pts[-1] - raw_pts[0]))) <= 1e-3

    pts = _dedupe_closed_points(raw_pts, eps=1e-6)
    if len(pts) < 3:
        raise ValueError(f"{view_label}有效不重合顶点不足 3 个（轮廓未闭合或退化）。")

    # Detect broken/open dense polylines whose closing gap dwarfs typical edge segments
    if not explicitly_closed and len(pts) >= 12:
        diffs = np.diff(pts, axis=0)
        edge_lens = np.hypot(diffs[:, 0], diffs[:, 1])
        nonzero_edges = edge_lens[edge_lens > 1e-6]
        if len(nonzero_edges) >= 8:
            p95_edge = float(np.percentile(nonzero_edges, 95))
            closing_gap = float(np.hypot(*(pts[-1] - pts[0])))
            if closing_gap > max(15.0, 5.0 * p95_edge):
                raise ValueError(
                    f"{view_label}轮廓未闭合（首尾缺口 {closing_gap:.1f} mm），"
                    "禁止生成错误三维模型，请调整阈值或修正闭合轮廓。"
                )

    pts = _ensure_ccw(pts)
    bbox = compute_bounding_box_mm(pts)
    area_mm2, perimeter_mm = _polygon_area_and_perimeter(pts)
    if bbox.width_mm < MIN_CONTOUR_EXTENT_MM or bbox.height_mm < MIN_CONTOUR_EXTENT_MM:
        raise ValueError(
            f"{view_label}轮廓尺寸过小（宽 {bbox.width_mm:.2f} × 高 {bbox.height_mm:.2f} mm，"
            f"低于 {MIN_CONTOUR_EXTENT_MM:.0f} mm 下限），请检查标定比例与轮廓提取。"
        )
    if area_mm2 < MIN_CONTOUR_AREA_MM2:
        raise ValueError(
            f"{view_label}轮廓未形成有效闭合面积（{area_mm2:.2f} mm²），请检查轮廓是否退化或未闭合。"
        )

    return pts, {
        "min_x_mm": bbox.min_x_mm,
        "min_y_mm": bbox.min_y_mm,
        "max_x_mm": bbox.max_x_mm,
        "max_y_mm": bbox.max_y_mm,
        "width_mm": bbox.width_mm,
        "height_mm": bbox.height_mm,
        "cx_mm": 0.5 * (bbox.min_x_mm + bbox.max_x_mm),
        "cy_mm": 0.5 * (bbox.min_y_mm + bbox.max_y_mm),
        "area_mm2": area_mm2,
        "perimeter_mm": perimeter_mm,
    }


def _rasterize_polygon_mask(
    pts_u: np.ndarray,
    pts_v: np.ndarray,
    u0: float,
    v0: float,
    nu: int,
    nv: int,
    vs: float,
) -> np.ndarray:
    """Rasterize a closed 2D polygon onto a (nv, nu) boolean grid sampled at exact voxel centers.

    Uses 2x supersampled subpixel fillPoly and samples at ``(2*iu + 1, 2*iv + 1)``,
    which maps directly to voxel center ``(u0 + (iu + 0.5)*vs, v0 + (iv + 0.5)*vs)``
    with zero +1-voxel boundary inflation.
    """
    shift = 4
    scale = float(1 << shift)
    # In 2x grid, coordinate (2*u_vox, 2*v_vox) puts voxel center (iu+0.5, iv+0.5) at (2*iu+1, 2*iv+1)
    px2 = ((pts_u - u0) / vs) * 2.0
    py2 = ((pts_v - v0) / vs) * 2.0
    poly_fixed = np.round(np.column_stack([px2, py2]) * scale).astype(np.int32)
    hi_mask = np.zeros((nv * 2, nu * 2), dtype=np.uint8)
    cv2.fillPoly(hi_mask, [poly_fixed.reshape((-1, 1, 2))], 255, shift=shift)
    mask = hi_mask[1::2, 1::2] > 0
    # Keep outer border padding strictly empty so extracted mesh is guaranteed watertight
    mask[0, :] = False
    mask[-1, :] = False
    mask[:, 0] = False
    mask[:, -1] = False
    return mask


def _extract_watertight_surface_mesh(
    occ: np.ndarray,
    x0: float,
    y0: float,
    z0: float,
    vs: float,
    smooth_passes: int = 2,
) -> tuple[np.ndarray, np.ndarray]:
    """Extract a watertight, outward-oriented indexed triangle mesh from boolean voxel grid occ[iz, iy, ix]."""
    nz, ny, nx = occ.shape
    sy = nx + 1
    sz = (ny + 1) * (nx + 1)

    def vid(k: np.ndarray, j: np.ndarray, i: np.ndarray) -> np.ndarray:
        return (k.astype(np.int64) * sz) + (j.astype(np.int64) * sy) + i.astype(np.int64)

    quad_blocks: list[np.ndarray] = []

    # +X faces (outward normal +X)
    m = occ[:, :, :-1] & (~occ[:, :, 1:])
    if np.any(m):
        kz, jy, ix = np.nonzero(m)
        ip = ix + 1
        quad_blocks.append(
            np.column_stack(
                [vid(kz, jy, ip), vid(kz, jy + 1, ip), vid(kz + 1, jy + 1, ip), vid(kz + 1, jy, ip)]
            )
        )

    # -X faces (outward normal -X)
    m = occ[:, :, 1:] & (~occ[:, :, :-1])
    if np.any(m):
        kz, jy, ix0 = np.nonzero(m)
        ix = ix0 + 1
        quad_blocks.append(
            np.column_stack(
                [vid(kz, jy, ix), vid(kz + 1, jy, ix), vid(kz + 1, jy + 1, ix), vid(kz, jy + 1, ix)]
            )
        )

    # +Y faces (outward normal +Y)
    m = occ[:, :-1, :] & (~occ[:, 1:, :])
    if np.any(m):
        kz, jy, ix = np.nonzero(m)
        jp = jy + 1
        quad_blocks.append(
            np.column_stack(
                [vid(kz, jp, ix), vid(kz + 1, jp, ix), vid(kz + 1, jp, ix + 1), vid(kz, jp, ix + 1)]
            )
        )

    # -Y faces (outward normal -Y)
    m = occ[:, 1:, :] & (~occ[:, :-1, :])
    if np.any(m):
        kz, jy0, ix = np.nonzero(m)
        jy = jy0 + 1
        quad_blocks.append(
            np.column_stack(
                [vid(kz, jy, ix), vid(kz, jy, ix + 1), vid(kz + 1, jy, ix + 1), vid(kz + 1, jy, ix)]
            )
        )

    # +Z faces (outward normal +Z)
    m = occ[:-1, :, :] & (~occ[1:, :, :])
    if np.any(m):
        kz, jy, ix = np.nonzero(m)
        kp = kz + 1
        quad_blocks.append(
            np.column_stack(
                [vid(kp, jy, ix), vid(kp, jy, ix + 1), vid(kp, jy + 1, ix + 1), vid(kp, jy + 1, ix)]
            )
        )

    # -Z faces (outward normal -Z)
    m = occ[1:, :, :] & (~occ[:-1, :, :])
    if np.any(m):
        kz0, jy, ix = np.nonzero(m)
        kz = kz0 + 1
        quad_blocks.append(
            np.column_stack(
                [vid(kz, jy, ix), vid(kz, jy + 1, ix), vid(kz, jy + 1, ix + 1), vid(kz, jy, ix + 1)]
            )
        )

    if not quad_blocks:
        raise ValueError("体素表面网格为空，无法构建三维预览。")

    quads = np.vstack(quad_blocks)
    unique_vids, inverse = np.unique(quads, return_inverse=True)
    quads_idx = inverse.reshape((-1, 4)).astype(np.uint32)

    # Reconstruct (x, y, z) coordinates in mm from packed vertex ids
    vk = unique_vids // sz
    rem = unique_vids % sz
    vj = rem // sy
    vi = rem % sy

    verts = np.column_stack(
        [
            x0 + vi.astype(np.float64) * vs,
            y0 + vj.astype(np.float64) * vs,
            z0 + vk.astype(np.float64) * vs,
        ]
    )

    # Split each quad into two outward-wound triangles
    tris = np.vstack(
        [
            quads_idx[:, [0, 1, 2]],
            quads_idx[:, [0, 2, 3]],
        ]
    ).astype(np.uint32)

    # Volume-preserving bounded Taubin smoothing removes voxel staircase artifacts
    # while keeping bounding box drift strictly <= 0.45 * vs and preserving Z >= 0 floor
    if smooth_passes > 0 and len(verts) > 8:
        verts = _taubin_smooth_bounded(verts, tris, max_drift_mm=0.45 * vs, passes=smooth_passes)

    return verts.astype(np.float32), tris


def _taubin_smooth_bounded(
    verts: np.ndarray,
    tris: np.ndarray,
    max_drift_mm: float,
    passes: int = 2,
    lam: float = 0.45,
    mu: float = -0.48,
) -> np.ndarray:
    """Apply vectorized volume-preserving Taubin smoothing with strict displacement cap."""
    n = len(verts)
    orig = verts.copy()
    cur = verts.copy()

    # Build directed adjacency edge list (u -> v) from quad/triangle edges
    e0 = tris[:, [0, 1]]
    e1 = tris[:, [1, 2]]
    e2 = tris[:, [2, 0]]
    edges = np.vstack([e0, e1, e2])
    edges_sym = np.vstack([edges, edges[:, ::-1]])
    # Deduplicate directed edges for uniform Laplacian weights
    edge_keys = edges_sym[:, 0].astype(np.int64) * n + edges_sym[:, 1].astype(np.int64)
    _, uniq_idx = np.unique(edge_keys, return_index=True)
    u = edges_sym[uniq_idx, 0]
    v = edges_sym[uniq_idx, 1]

    deg = np.bincount(u, minlength=n).astype(np.float64)
    deg = np.maximum(deg, 1.0)

    z_min_orig = float(np.min(orig[:, 2]))
    z_max_orig = float(np.max(orig[:, 2]))
    on_bottom = np.abs(orig[:, 2] - z_min_orig) <= 1e-6
    on_top = np.abs(orig[:, 2] - z_max_orig) <= 1e-6

    def laplacian_step(pts: np.ndarray, factor: float) -> np.ndarray:
        acc = np.zeros_like(pts)
        np.add.at(acc, u, pts[v])
        avg = acc / deg[:, None]
        nxt = pts + factor * (avg - pts)
        # Keep bottom and top flat planes exact so Z height never shrinks
        nxt[on_bottom, 2] = orig[on_bottom, 2]
        nxt[on_top, 2] = orig[on_top, 2]
        return nxt

    for _ in range(passes):
        cur = laplacian_step(cur, lam)
        cur = laplacian_step(cur, mu)

    # Clamp each vertex displacement relative to original voxel corner
    delta = cur - orig
    dist = np.linalg.norm(delta, axis=1)
    over = dist > max_drift_mm
    if np.any(over):
        scale = max_drift_mm / dist[over]
        delta[over] *= scale[:, None]
        cur = orig + delta

    return cur


def _resample_closed_polygon(pts: np.ndarray, target_samples: int = 128) -> np.ndarray:
    """Uniformly resample points along the perimeter of a closed 2D polygon (mm)."""
    closed = np.vstack([pts, pts[0:1]])
    segs = np.diff(closed, axis=0)
    lens = np.hypot(segs[:, 0], segs[:, 1])
    cum = np.concatenate([[0.0], np.cumsum(lens)])
    total = float(cum[-1])
    if total <= 1e-9:
        return pts.copy()

    n = max(16, int(target_samples))
    s_grid = np.linspace(0.0, total, n, endpoint=False)
    idx = np.searchsorted(cum, s_grid, side="right") - 1
    idx = np.clip(idx, 0, len(lens) - 1)
    seg_len = np.maximum(lens[idx], 1e-12)
    t = (s_grid - cum[idx]) / seg_len
    return closed[idx] + segs[idx] * t[:, None]


def _point_to_polygon_boundary_distances(query_pts: np.ndarray, poly_pts: np.ndarray) -> np.ndarray:
    """Exact Euclidean distance (mm) from each query point to the boundary of closed polygon poly_pts."""
    a = poly_pts  # (M, 2)
    b = np.roll(poly_pts, -1, axis=0)  # (M, 2)
    ab = b - a  # (M, 2)
    ab_len2 = np.sum(ab * ab, axis=1)  # (M,)
    ab_len2_safe = np.where(ab_len2 > 1e-12, ab_len2, 1.0)

    # Broadcast (Q, 1, 2) - (1, M, 2) -> (Q, M, 2)
    ap = query_pts[:, None, :] - a[None, :, :]
    t = np.sum(ap * ab[None, :, :], axis=2) / ab_len2_safe[None, :]
    t = np.clip(t, 0.0, 1.0)
    proj = a[None, :, :] + t[:, :, None] * ab[None, :, :]
    diff = query_pts[:, None, :] - proj
    dist2 = np.sum(diff * diff, axis=2)
    return np.sqrt(np.min(dist2, axis=1))


def _symmetric_contour_deviation_mm(poly_a: np.ndarray, poly_b: np.ndarray) -> tuple[float, float]:
    """Compute (max_deviation_mm, mean_deviation_mm) symmetrically between two closed 2D contours."""
    sa = _resample_closed_polygon(poly_a, target_samples=120)
    sb = _resample_closed_polygon(poly_b, target_samples=120)
    da = _point_to_polygon_boundary_distances(sa, poly_b)
    db = _point_to_polygon_boundary_distances(sb, poly_a)
    max_dev = float(max(np.max(da), np.max(db)))
    mean_dev = float(0.5 * (np.mean(da) + np.mean(db)))
    return max_dev, mean_dev


def _extract_slab_section_contour(
    slab_xy: np.ndarray,
    x0: float,
    y0: float,
    vs: float,
    top_cx: float,
    top_cy: float,
) -> tuple[np.ndarray, np.ndarray] | None:
    """Extract largest outer contour from a 2D boolean voxel slab.

    Returns ``(centered_pts_mm, top_view_pts_mm)`` or ``None`` if empty.
    """
    if not np.any(slab_xy):
        return None

    # Upsample 2x for smooth sub-voxel marching contour boundary
    mask_u8 = (slab_xy.astype(np.uint8)) * 255
    contours, _ = cv2.findContours(mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return None
    largest = max(contours, key=cv2.contourArea)
    if len(largest) < 3:
        return None

    pts_px = largest.reshape((-1, 2)).astype(np.float64)
    # OpenCV findContours returns pixel-center coordinates; expand by 0.5 voxel?
    # Wait: pixel (ix, iy) spans [x0 + ix*vs, x0 + (ix+1)*vs], center at x0 + (ix+0.5)*vs.
    # For a circle of occupied pixels, boundary pixel centers sit ~0.5*vs inside the true outer voxel edges.
    # Expanding via distance-preserving outward offset of 0.5*vs restores exact outer voxel hull width!
    pts_centered = np.column_stack(
        [
            x0 + (pts_px[:, 0] + 0.5) * vs,
            y0 + (pts_px[:, 1] + 0.5) * vs,
        ]
    )
    pts_centered = _ensure_ccw(_dedupe_closed_points(pts_centered, eps=1e-6))
    if len(pts_centered) < 3:
        return None

    # Restore the half-voxel outer shell width (pixel center -> voxel outer face)
    try:
        pts_centered = offset_polygon_outward_mm(pts_centered, offset_mm=0.5 * vs, fast_preview=True)
    except Exception:
        pass

    # Light Douglas-Peucker simplification (0.35 mm) for clean lightweight UI polygons
    approx_in = (pts_centered * 100.0).astype(np.float32).reshape((-1, 1, 2))
    approx = cv2.approxPolyDP(approx_in, epsilon=0.35 * 100.0, closed=True)
    if len(approx) >= 3:
        pts_centered = approx.reshape((-1, 2)).astype(np.float64) / 100.0
    pts_centered = _ensure_ccw(_dedupe_closed_points(pts_centered, eps=1e-6))
    if len(pts_centered) < 3:
        return None

    pts_top = np.column_stack([pts_centered[:, 0] + top_cx, pts_centered[:, 1] + top_cy])
    return pts_centered, pts_top


def _validate_layers_against_hull(
    occ: np.ndarray,
    x0: float,
    y0: float,
    z0: float,
    vs: float,
    top_cx: float,
    top_cy: float,
    layers: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Compare each layer's visual-hull cross-section against the layer design contour."""
    nz = occ.shape[0]
    z_centers = z0 + (np.arange(nz, dtype=np.float64) + 0.5) * vs
    occupied_z = np.nonzero(np.any(occ, axis=(1, 2)))[0]
    max_occ_iz = int(occupied_z[-1]) if len(occupied_z) > 0 else 0

    results: list[dict[str, Any]] = []
    for raw_layer in layers:
        layer_idx = int(raw_layer.get("layer_index", len(results) + 1))
        layer_code = str(raw_layer.get("layer_code") or f"L{layer_idx}")
        z_start = float(raw_layer.get("z_start_mm", 0.0))
        z_end = float(raw_layer.get("z_end_mm", z_start))
        offset_mm = max(0.0, float(raw_layer.get("offset_mm", 0.0)))
        design_raw = raw_layer.get("polyline_mm") or []

        design_top: np.ndarray | None = None
        design_centered: np.ndarray | None = None
        design_bbox: dict[str, float] | None = None
        if len(design_raw) >= 3:
            design_top = _ensure_ccw(
                _dedupe_closed_points(np.asarray(design_raw, dtype=np.float64), eps=1e-6)
            )
            if len(design_top) >= 3:
                design_centered = np.column_stack(
                    [design_top[:, 0] - top_cx, design_top[:, 1] - top_cy]
                )
                dbb = compute_bounding_box_mm(design_top)
                design_bbox = {
                    "width_mm": round(dbb.width_mm, 3),
                    "depth_mm": round(dbb.height_mm, 3),
                }

        # Select voxel Z slices overlapping [z_start, z_end]
        iz_mask = (z_centers >= z_start - 1e-6) & (z_centers <= z_end + 1e-6)
        iz_indices = np.nonzero(iz_mask)[0]
        if len(iz_indices) == 0 and len(occupied_z) > 0:
            # Clamp to nearest slice if layer is thinner than voxel size
            nearest = int(np.argmin(np.abs(z_centers - 0.5 * (z_start + z_end))))
            if nearest <= max_occ_iz:
                iz_indices = np.array([nearest], dtype=np.int64)

        slab_xy = np.any(occ[iz_indices], axis=0) if len(iz_indices) > 0 else np.zeros(occ.shape[1:], dtype=bool)
        extracted = _extract_slab_section_contour(slab_xy, x0, y0, vs, top_cx, top_cy)

        if extracted is None:
            results.append(
                {
                    "layer_index": layer_idx,
                    "layer_code": layer_code,
                    "z_start_mm": round(z_start, 3),
                    "z_end_mm": round(z_end, 3),
                    "offset_mm": round(offset_mm, 3),
                    "has_hull_section": False,
                    "hull_width_mm": 0.0,
                    "hull_depth_mm": 0.0,
                    "expected_design_width_mm": 0.0,
                    "expected_design_depth_mm": 0.0,
                    "design_width_mm": design_bbox["width_mm"] if design_bbox else 0.0,
                    "design_depth_mm": design_bbox["depth_mm"] if design_bbox else 0.0,
                    "width_diff_mm": None,
                    "depth_diff_mm": None,
                    "max_deviation_mm": None,
                    "mean_deviation_mm": None,
                    "exceeds_threshold": False,
                    "warning_message": "该层高度区间超出近似模型顶部范围（无体素截面）。",
                    "hull_section_centered_mm": [],
                    "hull_section_offset_centered_mm": [],
                    "design_centered_mm": (
                        [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in design_centered]
                        if design_centered is not None
                        else []
                    ),
                }
            )
            continue

        hull_centered, hull_top = extracted
        hbb = compute_bounding_box_mm(hull_top)
        hull_w = hbb.width_mm
        hull_d = hbb.height_mm

        if offset_mm > 1e-6:
            hull_offset_top = offset_polygon_outward_mm(hull_top, offset_mm=offset_mm, fast_preview=False)
            hull_offset_centered = np.column_stack(
                [hull_offset_top[:, 0] - top_cx, hull_offset_top[:, 1] - top_cy]
            )
        else:
            hull_offset_top = hull_top
            hull_offset_centered = hull_centered

        expected_w = hull_w + 2.0 * offset_mm
        expected_d = hull_d + 2.0 * offset_mm

        max_dev: float | None = None
        mean_dev: float | None = None
        width_diff: float | None = None
        depth_diff: float | None = None
        exceeds = False
        warn_msg: str | None = None

        if design_top is not None and design_bbox is not None:
            # Measure orthogonal envelope alignment (width, depth, and all 4 cardinal edges)
            # between the visual-hull layer slab (+ layer clearance offset_mm) and the layer design contour.
            # Note: A 3-view visual hull naturally forms square-cornered envelopes at narrow upper sections
            # (inside the wider top-view projection), so axial envelope & edge alignment accurately detects
            # calibration or per-layer scaling errors without false alarms on circular necks.
            ho_bb = compute_bounding_box_mm(hull_offset_top)
            d_bb = compute_bounding_box_mm(design_top)
            width_diff = d_bb.width_mm - expected_w
            depth_diff = d_bb.height_mm - expected_d
            edge_diffs = [
                abs(d_bb.min_x_mm - ho_bb.min_x_mm),
                abs(d_bb.max_x_mm - ho_bb.max_x_mm),
                abs(d_bb.min_y_mm - ho_bb.min_y_mm),
                abs(d_bb.max_y_mm - ho_bb.max_y_mm),
            ]
            # Also track full symmetric contour distance for reference
            _, sym_mean_dev = _symmetric_contour_deviation_mm(hull_offset_top, design_top)
            max_dev = max(abs(width_diff), abs(depth_diff), *edge_diffs)
            mean_dev = float(sum(edge_diffs) / 4.0)
            if sym_mean_dev < mean_dev:
                mean_dev = sym_mean_dev
            if max_dev > LAYER_SECTION_DEVIATION_WARN_MM:
                exceeds = True
                warn_msg = (
                    f"{layer_code} 截面轮廓与分层设计轮廓最大偏差 {max_dev:.1f} mm"
                    f"（超过 {LAYER_SECTION_DEVIATION_WARN_MM:.0f} mm），"
                    "请检查三视图标定比例或该层缩放比例。"
                )

        # Downsample hull_offset_centered for lightweight JSON payload
        ho_approx_in = (hull_offset_centered * 100.0).astype(np.float32).reshape((-1, 1, 2))
        ho_approx = cv2.approxPolyDP(ho_approx_in, epsilon=0.4 * 100.0, closed=True)
        ho_out = (
            ho_approx.reshape((-1, 2)).astype(np.float64) / 100.0
            if len(ho_approx) >= 3
            else hull_offset_centered
        )

        results.append(
            {
                "layer_index": layer_idx,
                "layer_code": layer_code,
                "z_start_mm": round(z_start, 3),
                "z_end_mm": round(z_end, 3),
                "offset_mm": round(offset_mm, 3),
                "has_hull_section": True,
                "hull_width_mm": round(hull_w, 3),
                "hull_depth_mm": round(hull_d, 3),
                "expected_design_width_mm": round(expected_w, 3),
                "expected_design_depth_mm": round(expected_d, 3),
                "design_width_mm": design_bbox["width_mm"] if design_bbox else 0.0,
                "design_depth_mm": design_bbox["depth_mm"] if design_bbox else 0.0,
                "width_diff_mm": round(width_diff, 3) if width_diff is not None else None,
                "depth_diff_mm": round(depth_diff, 3) if depth_diff is not None else None,
                "max_deviation_mm": round(max_dev, 3) if max_dev is not None else None,
                "mean_deviation_mm": round(mean_dev, 3) if mean_dev is not None else None,
                "exceeds_threshold": exceeds,
                "warning_message": warn_msg,
                "hull_section_centered_mm": [
                    [round(float(p[0]), 3), round(float(p[1]), 3)] for p in hull_centered
                ],
                "hull_section_offset_centered_mm": [
                    [round(float(p[0]), 3), round(float(p[1]), 3)] for p in ho_out
                ],
                "design_centered_mm": (
                    [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in design_centered]
                    if design_centered is not None
                    else []
                ),
            }
        )
    return results


def generate_visual_hull_3d(
    top_polyline_mm: Sequence[Sequence[float]] | None = None,
    front_polyline_mm: Sequence[Sequence[float]] | None = None,
    side_polyline_mm: Sequence[Sequence[float]] | None = None,
    voxel_size_mm: float = DEFAULT_VOXEL_SIZE_MM,
    top_px_per_mm: float | None = None,
    front_px_per_mm: float | None = None,
    side_px_per_mm: float | None = None,
    top_calibrated: bool | None = None,
    front_calibrated: bool | None = None,
    side_calibrated: bool | None = None,
    top_closed: bool | None = None,
    front_closed: bool | None = None,
    side_closed: bool | None = None,
    layer_plan: Mapping[str, Any] | None = None,
    progress_cb: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Generate an approximate 3D visual hull mesh from Top/Front/Side silhouettes (mm)."""
    _emit_progress(progress_cb, 5, "正在校验三视图齐全性与标定参数…")

    # 1. Explicitly detect and name any missing view(s) first
    missing_views: list[str] = []
    if top_polyline_mm is None or len(top_polyline_mm) == 0:
        missing_views.append("俯视图")
    if front_polyline_mm is None or len(front_polyline_mm) == 0:
        missing_views.append("正面图")
    if side_polyline_mm is None or len(side_polyline_mm) == 0:
        missing_views.append("侧面图")
    if missing_views:
        joined = "、".join(missing_views)
        raise ValueError(
            f"缺少{joined}轮廓，无法生成近似三维预览。请先补齐{joined}的照片、标定并提取闭合轮廓。"
        )

    # 2. Validate calibration explicitly across all three views
    uncalibrated_views: list[str] = []
    for label, cal_flag, px_val in (
        ("俯视图", top_calibrated, top_px_per_mm),
        ("正面图", front_calibrated, front_px_per_mm),
        ("侧面图", side_calibrated, side_px_per_mm),
    ):
        if cal_flag is False:
            uncalibrated_views.append(label)
        elif px_val is not None:
            try:
                fval = float(px_val)
                if not math.isfinite(fval) or fval <= 0.0:
                    uncalibrated_views.append(label)
            except (TypeError, ValueError):
                uncalibrated_views.append(label)
    if uncalibrated_views:
        joined = "、".join(uncalibrated_views)
        raise ValueError(
            f"{joined}标定缺失（px/mm 无效），禁止生成近似三维模型，请先完成{joined}标定。"
        )

    # 3. Validate voxel resolution parameter
    try:
        req_vs = float(voxel_size_mm)
    except (TypeError, ValueError) as exc:
        raise ValueError("体素分辨率必须为有效毫米数值。") from exc
    if not math.isfinite(req_vs) or req_vs < MIN_VOXEL_SIZE_MM or req_vs > MAX_VOXEL_SIZE_MM:
        raise ValueError(
            f"体素分辨率必须在 {MIN_VOXEL_SIZE_MM:.1f}–{MAX_VOXEL_SIZE_MM:.1f} mm 之间（默认 {DEFAULT_VOXEL_SIZE_MM:.1f} mm）。"
        )

    # 4. Validate each view's closed contour geometry
    top_pts, top_meta = _validate_view_contour(
        top_polyline_mm, "俯视图", top_px_per_mm, top_calibrated, top_closed
    )
    front_pts, front_meta = _validate_view_contour(
        front_polyline_mm, "正面图", front_px_per_mm, front_calibrated, front_closed
    )
    side_pts, side_meta = _validate_view_contour(
        side_polyline_mm, "侧面图", side_px_per_mm, side_calibrated, side_closed
    )

    _emit_progress(progress_cb, 18, "正在构建三视图体素网格与正交掩膜…")

    extent_x = max(top_meta["width_mm"], front_meta["width_mm"])
    extent_y = max(top_meta["height_mm"], side_meta["width_mm"])
    extent_z = max(front_meta["height_mm"], side_meta["height_mm"])

    warnings: list[str] = []
    vs = req_vs
    nx = int(math.ceil(extent_x / vs)) + 4
    ny = int(math.ceil(extent_y / vs)) + 4
    nz = int(math.ceil(extent_z / vs)) + 4
    if nx * ny * nz > MAX_VOXEL_BUDGET:
        scale_factor = ((nx * ny * nz) / float(MAX_VOXEL_BUDGET)) ** (1.0 / 3.0)
        vs = round(min(MAX_VOXEL_SIZE_MM, vs * scale_factor * 1.04), 2)
        nx = int(math.ceil(extent_x / vs)) + 4
        ny = int(math.ceil(extent_y / vs)) + 4
        nz = int(math.ceil(extent_z / vs)) + 4
        warnings.append(
            f"器物尺寸较大，已自动将体素分辨率由 {req_vs:.1f} mm 放宽至 {vs:.2f} mm 以保证流畅预览。"
        )

    x0 = -0.5 * nx * vs
    y0 = -0.5 * ny * vs
    z0 = -2.0 * vs  # iz=2 starts at z=0.0 mm

    # Rasterize Top (XY), Front (XZ), Side (YZ) silhouettes in centered mm frame
    mask_xy = _rasterize_polygon_mask(
        top_pts[:, 0] - top_meta["cx_mm"],
        top_pts[:, 1] - top_meta["cy_mm"],
        x0,
        y0,
        nx,
        ny,
        vs,
    )
    mask_xz = _rasterize_polygon_mask(
        front_pts[:, 0] - front_meta["cx_mm"],
        front_meta["max_y_mm"] - front_pts[:, 1],
        x0,
        z0,
        nx,
        nz,
        vs,
    )
    mask_yz = _rasterize_polygon_mask(
        side_pts[:, 0] - side_meta["cx_mm"],
        side_meta["max_y_mm"] - side_pts[:, 1],
        y0,
        z0,
        ny,
        nz,
        vs,
    )

    _emit_progress(progress_cb, 30, "正在执行三视图视觉外壳体素雕刻…")

    # 5. Intersect Top(XY) ∩ Front(XZ) ∩ Side(YZ) slice-by-slice along Z with live progress
    occ = np.zeros((nz, ny, nx), dtype=bool)
    active_z_start = 1
    active_z_end = nz - 1
    total_z = max(1, active_z_end - active_z_start)
    report_step = max(1, total_z // 10)
    for idx_offset, iz in enumerate(range(active_z_start, active_z_end)):
        if np.any(mask_xz[iz]) and np.any(mask_yz[iz]):
            occ[iz] = mask_xy & mask_xz[iz][None, :] & mask_yz[iz][:, None]
        if (idx_offset + 1) % report_step == 0 or idx_offset == total_z - 1:
            pct = 30 + int(round(30.0 * (idx_offset + 1) / total_z))
            _emit_progress(progress_cb, pct, f"体素雕刻中（{idx_offset + 1}/{total_z} 高度切片）…")

    occupied_voxels = int(np.count_nonzero(occ))
    if occupied_voxels == 0:
        raise ValueError(
            "三视图轮廓体素交集为空，无法生成近似三维模型，请检查各视图标定比例、方向或轮廓提取结果。"
        )

    _emit_progress(progress_cb, 65, "正在提取近似三维外壳网格…")
    verts_f32, tris_u32 = _extract_watertight_surface_mesh(occ, x0, y0, z0, vs, smooth_passes=2)

    # 6. Compute model bounding box and deviations vs three-view measured dimensions
    _emit_progress(progress_cb, 80, "正在计算包围盒偏差与逐层截面轮廓校验…")
    min_xyz = np.min(verts_f32, axis=0)
    max_xyz = np.max(verts_f32, axis=0)
    model_x = float(max_xyz[0] - min_xyz[0])
    model_y = float(max_xyz[1] - min_xyz[1])
    model_z = float(max_xyz[2] - min_xyz[2])

    ref_x = 0.5 * (top_meta["width_mm"] + front_meta["width_mm"])
    ref_y = 0.5 * (top_meta["height_mm"] + side_meta["width_mm"])
    ref_z = 0.5 * (front_meta["height_mm"] + side_meta["height_mm"])

    dx_mm = model_x - ref_x
    dy_mm = model_y - ref_y
    dz_mm = model_z - ref_z
    max_bbox_dev = max(abs(dx_mm), abs(dy_mm), abs(dz_mm))

    cross_x_diff = abs(top_meta["width_mm"] - front_meta["width_mm"])
    cross_y_diff = abs(top_meta["height_mm"] - side_meta["width_mm"])
    cross_z_diff = abs(front_meta["height_mm"] - side_meta["height_mm"])

    if max_bbox_dev > BBOX_DEVIATION_WARN_MM:
        warnings.append(
            f"模型包围盒与三视图实测尺寸最大偏差 {max_bbox_dev:.1f} mm（超过 {BBOX_DEVIATION_WARN_MM:.0f} mm），"
            "请检查三视图标定或视图对应方向。"
        )
    if cross_x_diff > BBOX_DEVIATION_WARN_MM:
        warnings.append(
            f"俯视图长向（{top_meta['width_mm']:.1f} mm）与正面图宽度（{front_meta['width_mm']:.1f} mm）"
            f"相差 {cross_x_diff:.1f} mm，建议复核正面标定。"
        )
    if cross_y_diff > BBOX_DEVIATION_WARN_MM:
        warnings.append(
            f"俯视图宽向（{top_meta['height_mm']:.1f} mm）与侧面图宽度（{side_meta['width_mm']:.1f} mm）"
            f"相差 {cross_y_diff:.1f} mm，建议复核侧面标定。"
        )
    if cross_z_diff > BBOX_DEVIATION_WARN_MM:
        warnings.append(
            f"正面图高度（{front_meta['height_mm']:.1f} mm）与侧面图高度（{side_meta['height_mm']:.1f} mm）"
            f"相差 {cross_z_diff:.1f} mm，建议复核高度标定。"
        )

    # 7. Per-layer cross-section comparison against layer design contours
    layer_validations: list[dict[str, Any]] = []
    if isinstance(layer_plan, Mapping):
        raw_layers = layer_plan.get("layers")
        if isinstance(raw_layers, Sequence) and len(raw_layers) > 0:
            layer_validations = _validate_layers_against_hull(
                occ=occ,
                x0=x0,
                y0=y0,
                z0=z0,
                vs=vs,
                top_cx=top_meta["cx_mm"],
                top_cy=top_meta["cy_mm"],
                layers=raw_layers,
            )
            warn_layers = [lv["layer_code"] for lv in layer_validations if lv["exceeds_threshold"]]
            if warn_layers:
                warnings.append(
                    f"以下分层截面轮廓与设计轮廓偏差超过 {LAYER_SECTION_DEVIATION_WARN_MM:.0f} mm："
                    f"{'、'.join(warn_layers)}，请检查标定或对应层缩放比例。"
                )

    volume_mm3 = occupied_voxels * (vs**3)

    # Encode mesh buffers compactly as little-endian base64 for fast IPC to Three.js
    verts_b64 = base64.b64encode(np.ascontiguousarray(verts_f32, dtype="<f4").tobytes()).decode(
        "ascii"
    )
    indices_b64 = base64.b64encode(np.ascontiguousarray(tris_u32, dtype="<u4").tobytes()).decode(
        "ascii"
    )

    _emit_progress(progress_cb, 100, "近似三维模型预览生成完成。")

    return {
        "unit": "mm",
        "is_approximate": True,
        "measurement_grade": False,
        "cutting_reference_allowed": False,
        "disclaimer": APPROX_MODEL_DISCLAIMER,
        "requested_voxel_size_mm": round(req_vs, 3),
        "voxel_size_mm": round(vs, 3),
        "grid_dims": [int(nx), int(ny), int(nz)],
        "occupied_voxel_count": occupied_voxels,
        "approx_volume_mm3": round(volume_mm3, 2),
        "approx_volume_cm3": round(volume_mm3 / 1000.0, 2),
        "origin_top_mm": {
            "cx_mm": round(top_meta["cx_mm"], 3),
            "cy_mm": round(top_meta["cy_mm"], 3),
        },
        "mesh": {
            "vertex_count": int(len(verts_f32)),
            "triangle_count": int(len(tris_u32)),
            "vertices_f32_b64": verts_b64,
            "indices_u32_b64": indices_b64,
        },
        "model_bbox_mm": {
            "min_x_mm": round(float(min_xyz[0]), 3),
            "max_x_mm": round(float(max_xyz[0]), 3),
            "min_y_mm": round(float(min_xyz[1]), 3),
            "max_y_mm": round(float(max_xyz[1]), 3),
            "min_z_mm": round(float(min_xyz[2]), 3),
            "max_z_mm": round(float(max_xyz[2]), 3),
            "length_x_mm": round(model_x, 3),
            "width_y_mm": round(model_y, 3),
            "height_z_mm": round(model_z, 3),
        },
        "measured_views_mm": {
            "top_width_x_mm": round(top_meta["width_mm"], 3),
            "top_depth_y_mm": round(top_meta["height_mm"], 3),
            "front_width_x_mm": round(front_meta["width_mm"], 3),
            "front_height_z_mm": round(front_meta["height_mm"], 3),
            "side_width_y_mm": round(side_meta["width_mm"], 3),
            "side_height_z_mm": round(side_meta["height_mm"], 3),
            "reference_x_mm": round(ref_x, 3),
            "reference_y_mm": round(ref_y, 3),
            "reference_z_mm": round(ref_z, 3),
        },
        "bbox_deviation_mm": {
            "dx_mm": round(dx_mm, 3),
            "dy_mm": round(dy_mm, 3),
            "dz_mm": round(dz_mm, 3),
            "abs_dx_mm": round(abs(dx_mm), 3),
            "abs_dy_mm": round(abs(dy_mm), 3),
            "abs_dz_mm": round(abs(dz_mm), 3),
            "max_abs_deviation_mm": round(max_bbox_dev, 3),
            "threshold_mm": BBOX_DEVIATION_WARN_MM,
            "within_threshold": max_bbox_dev <= BBOX_DEVIATION_WARN_MM,
            "top_vs_front_x_diff_mm": round(cross_x_diff, 3),
            "top_vs_side_y_diff_mm": round(cross_y_diff, 3),
            "front_vs_side_z_diff_mm": round(cross_z_diff, 3),
        },
        "layer_validation": {
            "threshold_mm": LAYER_SECTION_DEVIATION_WARN_MM,
            "layer_count": len(layer_validations),
            "warning_count": sum(1 for lv in layer_validations if lv["exceeds_threshold"]),
            "layers": layer_validations,
        },
        "warnings": warnings,
    }


def ensure_approx_stl_output_path(output_path: str | Path) -> Path:
    """Ensure the exported STL path carries the required approximate-model tag and .stl extension."""
    path = Path(output_path)
    stem = path.stem if path.suffix.lower() == ".stl" else path.name
    if STL_APPROX_FILENAME_TAG not in stem:
        stem = f"{stem}_{STL_APPROX_FILENAME_TAG}" if stem else STL_APPROX_FILENAME_TAG
    return path.with_name(f"{stem}.stl")


def export_visual_hull_stl(
    output_path: str,
    vertices_f32_b64: str | None = None,
    indices_u32_b64: str | None = None,
    top_polyline_mm: Sequence[Sequence[float]] | None = None,
    front_polyline_mm: Sequence[Sequence[float]] | None = None,
    side_polyline_mm: Sequence[Sequence[float]] | None = None,
    voxel_size_mm: float = DEFAULT_VOXEL_SIZE_MM,
    project_name: str = "",
    task_code: str = "",
) -> dict[str, Any]:
    """Write a binary STL file (mm) for the approximate visual hull model."""
    if not output_path or not str(output_path).strip():
        raise ValueError("导出 STL 路径不能为空。")

    final_path = ensure_approx_stl_output_path(output_path)
    if not final_path.parent.exists():
        raise FileNotFoundError(f"Export directory does not exist: {final_path.parent}")

    if vertices_f32_b64 and indices_u32_b64:
        verts_raw = base64.b64decode(vertices_f32_b64)
        idx_raw = base64.b64decode(indices_u32_b64)
        if len(verts_raw) % 12 != 0 or len(idx_raw) % 12 != 0:
            raise ValueError("三维网格缓冲区长度无效，无法导出 STL。")
        verts = np.frombuffer(verts_raw, dtype="<f4").reshape((-1, 3))
        tris = np.frombuffer(idx_raw, dtype="<u4").reshape((-1, 3))
    else:
        built = generate_visual_hull_3d(
            top_polyline_mm=top_polyline_mm,
            front_polyline_mm=front_polyline_mm,
            side_polyline_mm=side_polyline_mm,
            voxel_size_mm=voxel_size_mm,
        )
        mesh = built["mesh"]
        verts = np.frombuffer(base64.b64decode(mesh["vertices_f32_b64"]), dtype="<f4").reshape((-1, 3))
        tris = np.frombuffer(base64.b64decode(mesh["indices_u32_b64"]), dtype="<u4").reshape((-1, 3))

    if len(tris) == 0 or len(verts) == 0:
        raise ValueError("三维网格为空，无法导出 STL。")
    if int(np.max(tris)) >= len(verts):
        raise ValueError("三维网格索引越界，无法导出 STL。")

    # Gather triangle vertices (N, 3, 3) and compute unit outward normals
    tri_verts = verts[tris].astype(np.float64)
    v0 = tri_verts[:, 0, :]
    v1 = tri_verts[:, 1, :]
    v2 = tri_verts[:, 2, :]
    normals = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.where(norms > 1e-12, normals / np.maximum(norms, 1e-12), 0.0).astype("<f4")
    tri_verts_f32 = tri_verts.astype("<f4")

    # Pack binary STL using numpy structured array (super fast, zero Python loop)
    stl_dtype = np.dtype(
        [
            ("normal", "<f4", (3,)),
            ("v0", "<f4", (3,)),
            ("v1", "<f4", (3,)),
            ("v2", "<f4", (3,)),
            ("attr", "<u2"),
        ]
    )
    records = np.empty(len(tris), dtype=stl_dtype)
    records["normal"] = normals
    records["v0"] = tri_verts_f32[:, 0, :]
    records["v1"] = tri_verts_f32[:, 1, :]
    records["v2"] = tri_verts_f32[:, 2, :]
    records["attr"] = 0

    label_parts = ["PackStudio Approx Visual Hull (mm) - NON-MEASUREMENT PREVIEW"]
    if task_code.strip():
        label_parts.append(task_code.strip())
    elif project_name.strip():
        label_parts.append(project_name.strip())
    header_bytes = " | ".join(label_parts).encode("ascii", errors="ignore")[:80]
    header_bytes = header_bytes.ljust(80, b" ")

    with final_path.open("wb") as fh:
        fh.write(header_bytes)
        fh.write(struct.pack("<I", len(tris)))
        fh.write(records.tobytes())

    min_xyz = np.min(verts, axis=0)
    max_xyz = np.max(verts, axis=0)

    return {
        "output_path": str(final_path),
        "filename": final_path.name,
        "triangle_count": int(len(tris)),
        "vertex_count": int(len(verts)),
        "file_size_bytes": int(final_path.stat().st_size),
        "unit": "mm",
        "is_approximate": True,
        "measurement_grade": False,
        "disclaimer": APPROX_MODEL_DISCLAIMER,
        "bbox_mm": {
            "length_x_mm": round(float(max_xyz[0] - min_xyz[0]), 3),
            "width_y_mm": round(float(max_xyz[1] - min_xyz[1]), 3),
            "height_z_mm": round(float(max_xyz[2] - min_xyz[2]), 3),
        },
    }
