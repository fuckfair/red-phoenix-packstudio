"""Three-view height-width profile extraction for PackStudio (strictly in millimetres).

Given calibrated Front and/or Side silhouette contours (closed polygons in image-mm
coordinates where +X is horizontal width and +Y is downward, so bottom of the
artifact is ``max_y_mm`` and top is ``min_y_mm``):

- Samples horizontal cross-section widths along the vertical height axis ``z``
  (``z = 0`` at artifact bottom, ``z = H`` at artifact top).
- Computes per-layer horizontal scaling ratios ``scale_x_ratio`` (from Front view)
  and ``scale_y_ratio`` (from Side view) using the maximum envelope width inside
  each layer's vertical interval ``[z_start_mm, z_end_mm]`` so the artifact fits
  without interference.
- Fails explicitly with ``success = False`` and ``fallback_to_manual = True``
  whenever input silhouettes are missing, degenerate, fractured, or severely
  inconsistent across views — never silently returning unreliable scale factors.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np

from .contour import _dedupe_closed_points, compute_bounding_box_mm
from .layers import compute_layer_count

MIN_PROFILE_EXTENT_MM = 5.0
MIN_SCANLINE_COVERAGE = 0.70
MAX_VIEW_HEIGHT_DISCREPANCY_FAIL = 0.35
WARN_VIEW_HEIGHT_DISCREPANCY = 0.15
WARN_TOP_WIDTH_DISCREPANCY = 0.25
MIN_LAYER_SCALE_RATIO = 0.10
MAX_LAYER_SCALE_RATIO = 1.00


def _validate_silhouette_polyline_mm(
    polyline_mm: Sequence[Sequence[float]],
    view_label: str,
) -> np.ndarray:
    if len(polyline_mm) < 3:
        raise ValueError(f"{view_label}轮廓顶点不足 3 个，无法提取高度剖面。")
    pts = np.asarray(polyline_mm, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2 or not np.all(np.isfinite(pts)):
        raise ValueError(f"{view_label}轮廓坐标格式无效或包含非有限值。")
    pts = _dedupe_closed_points(pts, eps=1e-6)
    if len(pts) < 3:
        raise ValueError(f"{view_label}轮廓有效不重合顶点不足 3 个。")
    return pts


def _horizontal_span_at_y(pts: np.ndarray, y_query: float) -> tuple[float, float] | None:
    """Return ``(x_left, x_right)`` where horizontal line ``y = y_query`` crosses closed polygon."""
    x1 = pts[:, 0]
    y1 = pts[:, 1]
    x2 = np.roll(x1, -1)
    y2 = np.roll(y1, -1)

    # Half-open vertical interval avoids double-counting shared vertices
    crosses = ((y1 <= y_query) & (y2 > y_query)) | ((y2 <= y_query) & (y1 > y_query))
    xs: list[float] = []
    if np.any(crosses):
        dy = y2[crosses] - y1[crosses]
        t = (y_query - y1[crosses]) / dy
        x_int = x1[crosses] + t * (x2[crosses] - x1[crosses])
        xs.extend(float(v) for v in x_int)

    # Also include horizontal edges lying right on y_query (e.g. flat base/rim)
    on_horiz = (np.abs(y1 - y_query) <= 1e-6) & (np.abs(y2 - y_query) <= 1e-6)
    if np.any(on_horiz):
        xs.extend(float(v) for v in x1[on_horiz])
        xs.extend(float(v) for v in x2[on_horiz])

    if len(xs) < 2:
        return None
    x_left = min(xs)
    x_right = max(xs)
    if x_right - x_left <= 1e-6:
        return None
    return x_left, x_right


def _scan_view_profile(
    polyline_mm: Sequence[Sequence[float]],
    view_label: str,
    dense_samples: int = 200,
    output_samples: int = 40,
) -> dict[str, Any]:
    """Scan horizontal width profile from bottom (f=0) to top (f=1) of one silhouette."""
    pts = _validate_silhouette_polyline_mm(polyline_mm, view_label)
    bbox = compute_bounding_box_mm(pts)
    height_mm = bbox.height_mm
    max_width_mm = bbox.width_mm

    if height_mm < MIN_PROFILE_EXTENT_MM or max_width_mm < MIN_PROFILE_EXTENT_MM:
        raise ValueError(
            f"{view_label}轮廓尺寸过小（宽 {max_width_mm:.2f} × 高 {height_mm:.2f} mm，低于 {MIN_PROFILE_EXTENT_MM:.0f} mm 下限），"
            "请检查标定长度与分割阈值。"
        )

    # Inset slightly at ends so flat horizontal caps intersect reliably
    eps_f = 0.004
    f_grid = np.linspace(eps_f, 1.0 - eps_f, dense_samples, dtype=np.float64)
    spans: list[tuple[float, float, float, float, float]] = []  # (f, y_img, x_l, x_r, width)
    valid_count = 0

    for f_val in f_grid:
        y_img = bbox.max_y_mm - float(f_val) * height_mm
        span = _horizontal_span_at_y(pts, y_img)
        if span is not None:
            x_l, x_r = span
            w = x_r - x_l
            if w > 1e-3:
                valid_count += 1
                spans.append((float(f_val), y_img, x_l, x_r, w))

    coverage = valid_count / float(dense_samples)
    if coverage < MIN_SCANLINE_COVERAGE or len(spans) < 10:
        raise ValueError(
            f"{view_label}轮廓高度扫描有效覆盖率仅 {coverage * 100.0:.1f}%（需 ≥ {MIN_SCANLINE_COVERAGE * 100.0:.0f}%），"
            "轮廓可能存在断裂、反光缺口或背景干扰，请调整阈值或拖点修正轮廓。"
        )

    ref_width_mm = max(item[4] for item in spans)
    if not math.isfinite(ref_width_mm) or ref_width_mm < MIN_PROFILE_EXTENT_MM:
        raise ValueError(f"{view_label}剖面最大有效宽度异常（{ref_width_mm:.2f} mm），无法计算缩放比。")

    # Subsample for lightweight UI curve overlay
    out_n = max(8, min(100, int(output_samples)))
    indices = np.linspace(0, len(spans) - 1, out_n, dtype=int)
    samples_out: list[dict[str, float]] = []
    for idx in indices:
        f_val, y_img, x_l, x_r, w = spans[int(idx)]
        samples_out.append(
            {
                "height_ratio": round(f_val, 4),
                "z_mm": round(f_val * height_mm, 3),
                "width_mm": round(w, 3),
                "scale_ratio": round(max(MIN_LAYER_SCALE_RATIO, min(MAX_LAYER_SCALE_RATIO, w / ref_width_mm)), 4),
                "x_left_mm": round(x_l, 3),
                "x_right_mm": round(x_r, 3),
                "y_img_mm": round(y_img, 3),
            }
        )

    return {
        "height_mm": height_mm,
        "max_width_mm": ref_width_mm,
        "bbox_mm": bbox.to_dict(),
        "coverage": coverage,
        "dense_spans": spans,
        "samples": samples_out,
        "pts": pts,
    }


def _layer_band_width_mm(
    scan: Mapping[str, Any],
    f_start: float,
    f_end: float,
) -> float:
    """Compute maximum horizontal envelope width inside relative height band ``[f_start, f_end]``."""
    pts: np.ndarray = scan["pts"]
    bbox = scan["bbox_mm"]
    h_mm = float(scan["height_mm"])
    y_max = float(bbox["max_y_mm"])

    f0 = max(0.002, min(0.998, float(f_start)))
    f1 = max(0.002, min(0.998, float(f_end)))
    if f1 < f0:
        f0, f1 = f1, f0

    # Sample at least 12 scanlines across this layer's Z slice
    band_fs = np.linspace(f0, f1, 14, dtype=np.float64)
    widths: list[float] = []
    for fv in band_fs:
        y_q = y_max - float(fv) * h_mm
        sp = _horizontal_span_at_y(pts, y_q)
        if sp is not None:
            widths.append(sp[1] - sp[0])

    # Also collect any dense_spans inside [f0, f1]
    for fv, _, _, _, w in scan["dense_spans"]:
        if f0 - 1e-6 <= fv <= f1 + 1e-6:
            widths.append(w)

    if not widths:
        raise ValueError(
            f"高度区间 {f0 * 100.0:.1f}%–{f1 * 100.0:.1f}% 未扫描到有效截面宽度，轮廓可能断裂。"
        )
    return max(widths)


def _failure_response(
    reason: str,
    artifact_height_mm: float,
    sheet_thickness_mm: float,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "success": False,
        "fallback_to_manual": True,
        "failure_reason": reason,
        "unit": "mm",
        "mode": None,
        "artifact_height_mm": round(float(artifact_height_mm), 4),
        "sheet_thickness_mm": round(float(sheet_thickness_mm), 4),
        "layer_count": 0,
        "front_height_mm": None,
        "front_max_width_mm": None,
        "side_height_mm": None,
        "side_max_width_mm": None,
        "measured_height_mm": None,
        "warnings": list(warnings or []),
        "front_profile_samples": [],
        "side_profile_samples": [],
        "layer_scales": [],
    }


def extract_height_profile(
    artifact_height_mm: float,
    sheet_thickness_mm: float,
    front_polyline_mm: Sequence[Sequence[float]] | None = None,
    side_polyline_mm: Sequence[Sequence[float]] | None = None,
    top_bbox_mm: Mapping[str, Any] | None = None,
    output_samples: int = 40,
) -> dict[str, Any]:
    """Extract height-direction width profile & per-layer X/Y scale ratios from Front/Side contours.

    Returns ``success: False, fallback_to_manual: True`` with a clear Chinese ``failure_reason``
    if extraction fails or views are inconsistent, rather than silently returning bad ratios.
    """
    try:
        height_mm = float(artifact_height_mm)
        thickness_mm = float(sheet_thickness_mm)
        layer_count = compute_layer_count(height_mm, thickness_mm)
    except (TypeError, ValueError) as exc:
        return _failure_response(f"分层高度参数无效：{exc}", artifact_height_mm or 0.0, sheet_thickness_mm or 0.0)

    has_front = front_polyline_mm is not None and len(front_polyline_mm) > 0
    has_side = side_polyline_mm is not None and len(side_polyline_mm) > 0
    if not has_front and not has_side:
        return _failure_response(
            "尚未导入并分割正面或侧面轮廓，已回退手动逐层缩放。",
            height_mm,
            thickness_mm,
        )

    warnings: list[str] = []
    front_scan: dict[str, Any] | None = None
    side_scan: dict[str, Any] | None = None

    try:
        if has_front:
            front_scan = _scan_view_profile(
                front_polyline_mm,  # type: ignore[arg-type]
                view_label="正面视图",
                output_samples=output_samples,
            )
        if has_side:
            side_scan = _scan_view_profile(
                side_polyline_mm,  # type: ignore[arg-type]
                view_label="侧面视图",
                output_samples=output_samples,
            )
    except ValueError as exc:
        return _failure_response(
            f"剖面提取失败，已回退手动缩放：{exc}",
            height_mm,
            thickness_mm,
        )

    # Cross-view height consistency validation when both front and side views exist
    if front_scan is not None and side_scan is not None:
        fh = float(front_scan["height_mm"])
        sh = float(side_scan["height_mm"])
        max_h = max(fh, sh)
        rel_diff = abs(fh - sh) / max_h if max_h > 1e-6 else 0.0
        if rel_diff > MAX_VIEW_HEIGHT_DISCREPANCY_FAIL:
            return _failure_response(
                f"正面视图测得高度（{fh:.1f} mm）与侧面视图测得高度（{sh:.1f} mm）偏差达 {rel_diff * 100.0:.1f}%（超出 35% 容许上限），"
                "请检查两视图标定物长度、标定平面或平拍角度后重试；当前已回退手动缩放，避免输出错误比例。",
                height_mm,
                thickness_mm,
            )
        if rel_diff > WARN_VIEW_HEIGHT_DISCREPANCY:
            warnings.append(
                f"正面视图高度（{fh:.1f} mm）与侧面视图高度（{sh:.1f} mm）偏差 {rel_diff * 100.0:.1f}%，建议复核两点标定精度。"
            )
        measured_height_mm = 0.5 * (fh + sh)
        mode = "dual_view"
    elif front_scan is not None:
        measured_height_mm = float(front_scan["height_mm"])
        mode = "front_only"
        warnings.append("当前仅导入正面视图：宽向（Y）缩放暂同步正面剖面；若器物长宽不对称，请补充侧面视图。")
    else:
        assert side_scan is not None
        measured_height_mm = float(side_scan["height_mm"])
        mode = "side_only"
        warnings.append("当前仅导入侧面视图：长向（X）缩放暂同步侧面剖面；若器物长宽不对称，请补充正面视图。")

    # Optional non-fatal sanity check against top view bounding box
    if isinstance(top_bbox_mm, Mapping):
        top_w = float(top_bbox_mm.get("width_mm") or 0.0)
        top_h = float(top_bbox_mm.get("height_mm") or 0.0)
        if front_scan is not None and top_w > 1.0:
            fw = float(front_scan["max_width_mm"])
            if abs(fw - top_w) / max(fw, top_w) > WARN_TOP_WIDTH_DISCREPANCY:
                warnings.append(
                    f"正面最大宽（{fw:.1f} mm）与俯视图长向（{top_w:.1f} mm）差异较大，请确认正面/侧面未放反且标定准确。"
                )
        if side_scan is not None and top_h > 1.0:
            sw = float(side_scan["max_width_mm"])
            if abs(sw - top_h) / max(sw, top_h) > WARN_TOP_WIDTH_DISCREPANCY:
                warnings.append(
                    f"侧面最大宽（{sw:.1f} mm）与俯视图宽向（{top_h:.1f} mm）差异较大，请确认侧面朝向与标定准确。"
                )

    layer_scales: list[dict[str, Any]] = []
    try:
        for idx in range(1, layer_count + 1):
            z_start = (idx - 1) * thickness_mm
            z_end = idx * thickness_mm
            # Map layer's Z slice within [0, height_mm] onto normalized [0, 1] profile height
            f_start = max(0.0, min(1.0, z_start / height_mm))
            f_end = max(0.0, min(1.0, min(z_end, height_mm) / height_mm))
            if f_end <= f_start + 1e-6:
                f_start = max(0.0, 1.0 - 0.02)
                f_end = 1.0

            front_w_mm: float | None = None
            side_w_mm: float | None = None
            raw_sx: float | None = None
            raw_sy: float | None = None

            if front_scan is not None:
                front_w_mm = _layer_band_width_mm(front_scan, f_start, f_end)
                raw_sx = front_w_mm / float(front_scan["max_width_mm"])
            if side_scan is not None:
                side_w_mm = _layer_band_width_mm(side_scan, f_start, f_end)
                raw_sy = side_w_mm / float(side_scan["max_width_mm"])

            if raw_sx is None and raw_sy is not None:
                raw_sx = raw_sy
            if raw_sy is None and raw_sx is not None:
                raw_sy = raw_sx

            assert raw_sx is not None and raw_sy is not None
            if raw_sx < MIN_LAYER_SCALE_RATIO or raw_sy < MIN_LAYER_SCALE_RATIO:
                warnings.append(
                    f"L{idx} 截面极窄（已按 {MIN_LAYER_SCALE_RATIO * 100.0:.0f}% 下限保护），建议试装时人工复核。"
                )

            sx = round(max(MIN_LAYER_SCALE_RATIO, min(MAX_LAYER_SCALE_RATIO, raw_sx)), 4)
            sy = round(max(MIN_LAYER_SCALE_RATIO, min(MAX_LAYER_SCALE_RATIO, raw_sy)), 4)
            avg_s = round(0.5 * (sx + sy), 4)

            layer_scales.append(
                {
                    "layer_index": idx,
                    "layer_code": f"L{idx}",
                    "z_start_mm": round(z_start, 4),
                    "z_end_mm": round(z_end, 4),
                    "height_ratio_start": round(f_start, 4),
                    "height_ratio_end": round(f_end, 4),
                    "front_width_mm": round(front_w_mm, 3) if front_w_mm is not None else None,
                    "side_width_mm": round(side_w_mm, 3) if side_w_mm is not None else None,
                    "scale_x_ratio": sx,
                    "scale_y_ratio": sy,
                    "scale_ratio": avg_s,
                    "scale_source": "auto_profile",
                }
            )
    except ValueError as exc:
        return _failure_response(
            f"分层剖面映射失败，已回退手动缩放：{exc}",
            height_mm,
            thickness_mm,
            warnings=warnings,
        )

    return {
        "success": True,
        "fallback_to_manual": False,
        "failure_reason": None,
        "unit": "mm",
        "mode": mode,
        "artifact_height_mm": round(height_mm, 4),
        "sheet_thickness_mm": round(thickness_mm, 4),
        "layer_count": layer_count,
        "front_height_mm": round(float(front_scan["height_mm"]), 3) if front_scan is not None else None,
        "front_max_width_mm": round(float(front_scan["max_width_mm"]), 3) if front_scan is not None else None,
        "side_height_mm": round(float(side_scan["height_mm"]), 3) if side_scan is not None else None,
        "side_max_width_mm": round(float(side_scan["max_width_mm"]), 3) if side_scan is not None else None,
        "measured_height_mm": round(measured_height_mm, 3),
        "warnings": warnings,
        "front_profile_samples": front_scan["samples"] if front_scan is not None else [],
        "side_profile_samples": side_scan["samples"] if side_scan is not None else [],
        "layer_scales": layer_scales,
    }
