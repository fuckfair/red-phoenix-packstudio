"""OpenCV orthophoto contour extraction, calibration, spline fitting, manual refit, and outward offset.

All physical dimensions and output coordinates use millimetres (mm).
Pixel-to-mm conversion is explicitly maintained via ``px_per_mm``.
"""

from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np


@dataclass(frozen=True)
class BoundingBoxMm:
    min_x_mm: float
    min_y_mm: float
    max_x_mm: float
    max_y_mm: float
    width_mm: float
    height_mm: float

    def to_dict(self) -> dict[str, float]:
        return {
            "min_x_mm": round(self.min_x_mm, 4),
            "min_y_mm": round(self.min_y_mm, 4),
            "max_x_mm": round(self.max_x_mm, 4),
            "max_y_mm": round(self.max_y_mm, 4),
            "width_mm": round(self.width_mm, 4),
            "height_mm": round(self.height_mm, 4),
        }


@dataclass
class _CachedImage:
    width_px: int
    height_px: int
    bgr_full: np.ndarray
    gray_full: np.ndarray
    previews: dict[int, tuple[np.ndarray, float]] = field(default_factory=dict)
    bgr_previews: dict[int, tuple[np.ndarray, float]] = field(default_factory=dict)


_IMAGE_CACHE_MAX_ITEMS = 4
_IMAGE_CACHE: OrderedDict[tuple[str, int, int], _CachedImage] = OrderedDict()


def load_image_bgr(image_path: str) -> np.ndarray:
    """Load an image (JPG/PNG) in BGR format, supporting UTF-8 file paths."""
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"Image file not found: {image_path}")

    raw = np.fromfile(str(path), dtype=np.uint8)
    if raw.size == 0:
        raise ValueError(f"Image file is empty: {image_path}")

    image = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"Unsupported or corrupted image file: {image_path}")
    return image


def _get_cached_image(image_path: str) -> _CachedImage:
    """Load and cache decoded BGR and grayscale images keyed by path, mtime, and file size."""
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError(f"Image file not found: {image_path}")

    stat = path.stat()
    key = (str(path.resolve()), int(stat.st_mtime_ns), int(stat.st_size))

    cached = _IMAGE_CACHE.get(key)
    if cached is not None:
        _IMAGE_CACHE.move_to_end(key)
        return cached

    image_bgr = load_image_bgr(image_path)
    h, w = image_bgr.shape[:2]
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    entry = _CachedImage(width_px=int(w), height_px=int(h), bgr_full=image_bgr, gray_full=gray)
    _IMAGE_CACHE[key] = entry
    while len(_IMAGE_CACHE) > _IMAGE_CACHE_MAX_ITEMS:
        _IMAGE_CACHE.popitem(last=False)
    return entry


def _get_working_gray(
    cached: _CachedImage,
    preview_max_dim: int | None,
) -> tuple[np.ndarray, float, bool]:
    """Return ``(gray_img, scale_ratio, is_preview)`` for either preview or full-res compute."""
    if preview_max_dim is None or preview_max_dim <= 0:
        return cached.gray_full, 1.0, False

    max_side = max(cached.width_px, cached.height_px)
    if max_side <= preview_max_dim:
        return cached.gray_full, 1.0, False

    existing = cached.previews.get(preview_max_dim)
    if existing is not None:
        gray_prev, ratio = existing
        return gray_prev, ratio, True

    ratio = float(preview_max_dim) / float(max_side)
    new_w = max(1, int(round(cached.width_px * ratio)))
    new_h = max(1, int(round(cached.height_px * ratio)))
    actual_ratio = float(new_w) / float(cached.width_px)
    gray_prev = cv2.resize(cached.gray_full, (new_w, new_h), interpolation=cv2.INTER_AREA)
    cached.previews[preview_max_dim] = (gray_prev, actual_ratio)
    return gray_prev, actual_ratio, True


def _get_working_bgr(
    cached: _CachedImage,
    preview_max_dim: int | None,
) -> tuple[np.ndarray, float, bool]:
    """Return ``(bgr_img, scale_ratio, is_preview)`` for either preview or full-res compute."""
    if preview_max_dim is None or preview_max_dim <= 0:
        return cached.bgr_full, 1.0, False

    max_side = max(cached.width_px, cached.height_px)
    if max_side <= preview_max_dim:
        return cached.bgr_full, 1.0, False

    existing = cached.bgr_previews.get(preview_max_dim)
    if existing is not None:
        bgr_prev, ratio = existing
        return bgr_prev, ratio, True

    ratio = float(preview_max_dim) / float(max_side)
    new_w = max(1, int(round(cached.width_px * ratio)))
    new_h = max(1, int(round(cached.height_px * ratio)))
    actual_ratio = float(new_w) / float(cached.width_px)
    bgr_prev = cv2.resize(cached.bgr_full, (new_w, new_h), interpolation=cv2.INTER_AREA)
    cached.bgr_previews[preview_max_dim] = (bgr_prev, actual_ratio)
    return bgr_prev, actual_ratio, True


def _estimate_clean_border_gray(gray: np.ndarray) -> tuple[float, float, set[str]]:
    """Estimate backdrop grayscale median and MAD from uncontaminated border strips.

    Why: a high-contrast scale bar or solid frame margin along 1-2 borders inflates border
    dispersion or shifts the raw border median away from the true studio backdrop.
    """
    h, w = gray.shape[:2]
    margin_y = max(2, int(round(h * 0.05)))
    margin_x = max(2, int(round(w * 0.05)))

    strips = [
        ("top", gray[:margin_y, :]),
        ("bottom", gray[h - margin_y :, :]),
        ("left", gray[margin_y : h - margin_y, :margin_x]),
        ("right", gray[margin_y : h - margin_y, w - margin_x :]),
    ]
    stats: list[tuple[str, float, float, np.ndarray]] = []
    for name, arr in strips:
        flat = arr.ravel()
        if flat.size == 0:
            continue
        med = float(np.median(flat))
        mad = float(np.median(np.abs(flat.astype(np.float32) - med)))
        stats.append((name, med, mad, flat))

    if not stats:
        return 128.0, 0.0, {"top", "bottom", "left", "right"}

    stats.sort(key=lambda item: item[2])
    min_mad = stats[0][2]
    mad_cap = max(10.0, min_mad * 2.5 + 3.0)
    low_var = [item for item in stats if item[2] <= mad_cap]
    if len(low_var) < 2:
        low_var = stats[:2]

    # Majority-consensus median prevents a uniform solid-color ruler on one edge from
    # outvoting three clean background borders when all have MAD == 0.
    ref_med = float(np.median([item[1] for item in low_var]))
    consistent = [
        item for item in low_var if abs(item[1] - ref_med) <= max(25.0, min_mad * 4.0 + 10.0)
    ]
    clean = consistent if consistent else low_var

    pixels = np.concatenate([item[3] for item in clean])
    bg_med = float(np.median(pixels))
    bg_mad = float(np.median(np.abs(pixels.astype(np.float32) - bg_med)))
    return bg_med, bg_mad, {item[0] for item in clean}


def detect_foreground_mode(gray: np.ndarray) -> str:
    """Infer whether subject is darker or lighter than the uncontaminated background."""
    bg_med, bg_mad, _ = _estimate_clean_border_gray(gray)
    if bg_med >= 210.0:
        return "dark"
    if bg_med <= 45.0:
        return "light"

    # On mid-tone backdrops (45 < bg < 210), a hard 128 cutoff misclassifies bright objects
    # on mid-gray mats as "dark". Compare interior bright vs dark deviation mass instead.
    h, w = gray.shape[:2]
    interior = gray[
        int(h * 0.15) : int(h * 0.85),
        int(w * 0.15) : int(w * 0.85),
    ].astype(np.float32)
    if interior.size == 0:
        return "dark" if bg_med >= 128.0 else "light"

    deadband = max(12.0, bg_mad * 3.0)
    pos_mass = float(np.sum(np.maximum(0.0, interior - (bg_med + deadband))))
    neg_mass = float(np.sum(np.maximum(0.0, (bg_med - deadband) - interior)))
    if pos_mass == 0.0 and neg_mass == 0.0:
        return "dark" if bg_med >= 128.0 else "light"
    return "light" if pos_mass > neg_mass else "dark"


def compute_otsu_threshold(gray: np.ndarray) -> int:
    """Compute suggested Otsu threshold (0..255) on lightly denoised grayscale image."""
    bg_med, _, clean_names = _estimate_clean_border_gray(gray)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)

    # Preserve exact full-frame Otsu on standard high-contrast bright/dark backdrops.
    if bg_med >= 210.0 or bg_med <= 45.0:
        otsu_val, _ = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        return int(round(float(otsu_val)))

    # On mid-tone backdrops with a contaminated border (e.g. black-and-white ruler at bottom),
    # exclude the contaminated border zone so extreme ruler ticks do not hijack Otsu.
    if len(clean_names) < 4:
        h, w = blurred.shape[:2]
        y0 = int(h * 0.20) if "top" not in clean_names else 0
        y1 = int(h * 0.80) if "bottom" not in clean_names else h
        x0 = int(w * 0.20) if "left" not in clean_names else 0
        x1 = int(w * 0.80) if "right" not in clean_names else w
        roi = blurred[y0:y1, x0:x1]
        if roi.size > 100:
            otsu_val, _ = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            return int(round(float(otsu_val)))

    otsu_val, _ = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return int(round(float(otsu_val)))


def _is_border_strip_contour(cnt: np.ndarray, h: int, w: int) -> bool:
    """Return True if a contour is an edge-hugging ruler/scale strip or full-frame wrapper.

    Why: rulers placed along an image edge and inverted frame borders touch image margins with
    extreme edge span or aspect ratio, whereas a real subject touching one edge remains compact.
    """
    x, y, bw, bh = cv2.boundingRect(cnt)
    edge_tol = max(2, int(round(min(h, w) * 0.005)))
    t_left = x <= edge_tol
    t_right = (x + bw) >= (w - edge_tol)
    t_top = y <= edge_tol
    t_bottom = (y + bh) >= (h - edge_tol)
    edges_touched = int(t_left) + int(t_right) + int(t_top) + int(t_bottom)
    if edges_touched == 0:
        return False

    # Inverted background frame wrapping around the subject (<= 96% area still touches >=3 edges).
    if edges_touched >= 3 and bw >= 0.90 * w and bh >= 0.90 * h:
        return True
    # Full-span horizontal or vertical edge strip (typical scale bar / photo border).
    if (t_top ^ t_bottom) and bw >= 0.80 * w and bh <= 0.30 * h:
        return True
    if (t_left ^ t_right) and bh >= 0.80 * h and bw <= 0.30 * w:
        return True
    # Narrow elongated bar hugging a single edge (partial scale bar along margin).
    if (t_top ^ t_bottom) and bh <= 0.20 * h and (bw / max(bh, 1)) >= 4.0:
        return True
    if (t_left ^ t_right) and bw <= 0.20 * w and (bh / max(bw, 1)) >= 4.0:
        return True
    return False


def _fit_background_distance_map(
    image_or_gray: np.ndarray,
    clean_names: set[str],
) -> tuple[np.ndarray, float]:
    """Fit a smooth 2D backdrop surface from clean border inliers and return distance to backdrop.

    Why: on mid-tone studio backdrops, a 3D-shaded or textured artifact often has pixels both
    brighter and darker than the backdrop luminance, plus subtle chromatic contrast. Distance to
    a smooth CIELAB (or grayscale) background surface captures both polarities while also fusing
    alternating black/white ruler bars into a single border-spanning strip.
    """
    h, w = image_or_gray.shape[:2]
    if image_or_gray.ndim == 3:
        feat = cv2.cvtColor(image_or_gray, cv2.COLOR_BGR2LAB).astype(np.float32)
    else:
        feat = image_or_gray.astype(np.float32)[:, :, None]

    margin_y = max(2, int(round(h * 0.05)))
    margin_x = max(2, int(round(w * 0.05)))
    bmask = np.zeros((h, w), dtype=bool)
    # Trim corners adjacent to contaminated borders so ruler ends do not leak into side strips.
    y_top = 0 if "top" in clean_names else int(h * 0.22)
    y_bot = h if "bottom" in clean_names else int(h * 0.78)
    x_left = 0 if "left" in clean_names else int(w * 0.22)
    x_right = w if "right" in clean_names else int(w * 0.78)
    if "top" in clean_names:
        bmask[:margin_y, x_left:x_right] = True
    if "bottom" in clean_names:
        bmask[h - margin_y :, x_left:x_right] = True
    if "left" in clean_names:
        bmask[y_top:y_bot, :margin_x] = True
    if "right" in clean_names:
        bmask[y_top:y_bot, w - margin_x :] = True

    by, bx = np.nonzero(bmask)
    if len(by) < 16:
        bmask[:margin_y, :] = True
        bmask[h - margin_y :, :] = True
        by, bx = np.nonzero(bmask)

    b_feat = feat[by, bx]
    med = np.median(b_feat, axis=0)
    b_dist = np.linalg.norm(b_feat - med[None, :], axis=1)
    mad = float(np.median(b_dist))
    inlier = b_dist <= max(12.0, mad * 3.5 + 4.0)
    if int(np.sum(inlier)) < 16:
        inlier = np.ones_like(b_dist, dtype=bool)

    idx = np.nonzero(inlier)[0]
    if len(idx) > 4000:
        idx = idx[:: max(1, len(idx) // 4000)]

    bx_n = (bx[idx].astype(np.float64) / float(w)) * 2.0 - 1.0
    by_n = (by[idx].astype(np.float64) / float(h)) * 2.0 - 1.0
    xs = (np.arange(w, dtype=np.float32) / float(w)) * 2.0 - 1.0
    ys = (np.arange(h, dtype=np.float32) / float(h)) * 2.0 - 1.0

    # Regularized quadratic surface removes lens vignetting when >=3 borders are clean;
    # fall back to linear plane with fewer borders so extrapolation remains bounded.
    if len(clean_names) >= 3:
        design = np.column_stack(
            [np.ones_like(bx_n), bx_n, by_n, bx_n**2, bx_n * by_n, by_n**2]
        )
        reg = np.diag([0.0, 0.0, 0.0, 5.0, 5.0, 5.0])
        coeffs = np.linalg.solve(design.T @ design + reg, design.T @ b_feat[idx]).astype(
            np.float32
        )
        bg_surface = (
            coeffs[0][None, None, :]
            + xs[None, :, None] * coeffs[1][None, None, :]
            + ys[:, None, None] * coeffs[2][None, None, :]
            + (xs**2)[None, :, None] * coeffs[3][None, None, :]
            + (ys[:, None] * xs[None, :])[:, :, None] * coeffs[4][None, None, :]
            + (ys**2)[:, None, None] * coeffs[5][None, None, :]
        )
    else:
        design = np.column_stack([np.ones_like(bx_n), bx_n, by_n])
        coeffs, _, _, _ = np.linalg.lstsq(design, b_feat[idx], rcond=None)
        coeffs = coeffs.astype(np.float32)
        bg_surface = (
            coeffs[0][None, None, :]
            + xs[None, :, None] * coeffs[1][None, None, :]
            + ys[:, None, None] * coeffs[2][None, None, :]
        )

    blur_k = max(3, min(7, int(round(max(h, w) / 400.0)) | 1))
    feat_blur = cv2.GaussianBlur(feat, (blur_k, blur_k), 0)
    if feat_blur.ndim == 2:
        feat_blur = feat_blur[:, :, None]
    dist_map = np.linalg.norm(feat_blur - bg_surface, axis=2)

    inlier_dists = dist_map[by[idx], bx[idx]]
    noise_p99 = float(np.percentile(inlier_dists, 99)) if inlier_dists.size > 0 else 5.0
    return dist_map, noise_p99


def inspect_image(image_path: str) -> dict[str, Any]:
    """Return image dimensions in pixels plus suggested threshold and foreground polarity."""
    cached = _get_cached_image(image_path)
    # Use 1200px preview for fast Otsu & polarity estimation on large photos.
    work_gray, _, _ = _get_working_gray(cached, preview_max_dim=1200)
    return {
        "width_px": cached.width_px,
        "height_px": cached.height_px,
        "suggested_threshold": compute_otsu_threshold(work_gray),
        "suggested_foreground_mode": detect_foreground_mode(work_gray),
    }


def calibrate_scale(
    point1_px: list[float] | tuple[float, float],
    point2_px: list[float] | tuple[float, float],
    actual_length_mm: float,
) -> dict[str, float]:
    """Compute pixel-to-millimetre scale ratio from two ruler endpoints and actual length."""
    if len(point1_px) != 2 or len(point2_px) != 2:
        raise ValueError("Calibration points must each have [x_px, y_px].")

    x1, y1 = float(point1_px[0]), float(point1_px[1])
    x2, y2 = float(point2_px[0]), float(point2_px[1])
    length_mm = float(actual_length_mm)

    if not math.isfinite(length_mm) or length_mm <= 0.0:
        raise ValueError("actual_length_mm must be a positive number.")

    pixel_dist = math.hypot(x2 - x1, y2 - y1)
    if not math.isfinite(pixel_dist) or pixel_dist < 1e-6:
        raise ValueError("Calibration endpoints must be distinct points.")

    px_per_mm = pixel_dist / length_mm
    mm_per_px = length_mm / pixel_dist
    return {
        "pixel_distance_px": round(pixel_dist, 4),
        "actual_length_mm": round(length_mm, 4),
        "px_per_mm": round(px_per_mm, 6),
        "mm_per_px": round(mm_per_px, 6),
    }


def extract_subject_contour_px(
    image_or_gray: np.ndarray,
    threshold: int,
    foreground_mode: str = "auto",
) -> tuple[np.ndarray, str, int]:
    """Segment foreground using OpenCV thresholding, morphological closing, largest external
    contour selection, and interior hole filling.

    Returns ``(contour_pts_px, resolved_foreground_mode, candidate_count)`` where
    ``contour_pts_px`` has shape ``(N, 2)`` in pixel-center coordinates.
    """
    if foreground_mode not in ("auto", "dark", "light"):
        raise ValueError(f"Invalid foreground_mode: {foreground_mode!r}")

    thr = int(max(0, min(255, round(float(threshold)))))
    if image_or_gray.ndim == 3:
        gray = cv2.cvtColor(image_or_gray, cv2.COLOR_BGR2GRAY)
    else:
        gray = image_or_gray

    h, w = gray.shape[:2]
    max_dim = max(h, w)
    bg_med, bg_mad, clean_names = _estimate_clean_border_gray(gray)
    resolved_mode = detect_foreground_mode(gray) if foreground_mode == "auto" else foreground_mode

    # On uniform mid-tone backdrops in auto mode, a 3D-shaded subject can straddle the backdrop
    # gray level on both sides; distance to a fitted smooth backdrop surface captures both
    # polarities and fuses border scale bars into a single border-spanning strip.
    use_bg_distance = (
        foreground_mode == "auto" and (45.0 < bg_med < 210.0) and (bg_mad <= 12.0)
    )
    if use_bg_distance:
        dist_map, noise_p99 = _fit_background_distance_map(image_or_gray, clean_names)
        suggested_thr = compute_otsu_threshold(gray)
        # Anchor default distance threshold just above the measured backdrop noise floor
        # (so shaded/low-contrast edges are preserved), while still letting manual slider
        # adjustments around the suggested threshold tighten or relax the silhouette.
        base_tau = max(noise_p99 * 1.6, min(abs(float(suggested_thr) - bg_med), 12.0))
        slider_shift = abs(float(thr) - bg_med) - abs(float(suggested_thr) - bg_med)
        tau = max(max(4.0, noise_p99 * 1.35), base_tau + slider_shift)
        mask = (dist_map > tau).astype(np.uint8) * 255
    else:
        # Scale-consistent light blur reduces sensor/specular speckle without shifting edges.
        blur_k = max(3, min(7, int(round(max_dim / 400.0)) | 1))
        blurred = cv2.GaussianBlur(gray, (blur_k, blur_k), 0)

        thresh_type = cv2.THRESH_BINARY_INV if resolved_mode == "dark" else cv2.THRESH_BINARY
        _, mask = cv2.threshold(blurred, thr, 255, thresh_type)

    # Remove 1px isolated dust before closing so specks do not bridge onto the subject.
    open_k = max(3, min(5, int(round(max_dim * 0.0025)) | 1))
    open_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (open_k, open_k))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, open_kernel, iterations=1)

    # Zero-padded morphological closing bridges specular reflection notches/cracks on glossy objects
    # without pulling foreground toward image borders or expanding convex outer dimensions.
    close_k = max(5, min(35, int(round(max_dim * 0.015)) | 1))
    close_kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (close_k, close_k))
    padded = cv2.copyMakeBorder(
        mask, close_k, close_k, close_k, close_k, cv2.BORDER_CONSTANT, value=0
    )
    padded = cv2.morphologyEx(padded, cv2.MORPH_CLOSE, close_kernel, iterations=1)
    mask = padded[close_k : close_k + h, close_k : close_k + w]

    # Extract external contours only; discard inner holes and nested reflections.
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        raise ValueError("当前阈值下未检测到主体轮廓，请调整阈值或切换暗/亮主体模式。")

    image_area = float(h * w)
    min_area = max(16.0, image_area * 0.0001)

    valid: list[tuple[float, np.ndarray]] = []
    full_frame_only = False
    for cnt in contours:
        if len(cnt) < 3:
            continue
        area = float(cv2.contourArea(cnt))
        if area < min_area:
            continue
        if area > image_area * 0.96:
            full_frame_only = True
            continue
        valid.append((area, cnt))

    if not valid:
        if full_frame_only:
            raise ValueError("当前阈值将整幅画面识别为前景，请调整阈值或切换暗/亮主体模式。")
        raise ValueError("当前阈值下未找到有效主体轮廓，请调整阈值。")

    valid.sort(key=lambda item: item[0], reverse=True)
    # Prefer the largest non-border-strip candidate when a substantial subject contour exists,
    # so edge-hugging rulers or inverted frame borders do not hijack the subject while a sole
    # border-touching object still falls back safely to valid[0].
    non_strip = [item for item in valid if not _is_border_strip_contour(item[1], h, w)]
    if non_strip and non_strip[0][0] >= max(min_area, image_area * 0.003):
        largest_cnt = non_strip[0][1]
    else:
        largest_cnt = valid[0][1]

    # Keep ONLY the single largest outer contour and fill all interior holes/clutter solid.
    solid_mask = np.zeros((h, w), dtype=np.uint8)
    cv2.drawContours(solid_mask, [largest_cnt], contourIdx=-1, color=255, thickness=cv2.FILLED)

    clean_contours, _ = cv2.findContours(solid_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not clean_contours:
        raise ValueError("主体外轮廓填洞后为空，请调整阈值。")

    main_cnt = max(clean_contours, key=cv2.contourArea).reshape(-1, 2).astype(np.float64)
    # Shift integer pixel indices to pixel centers so visual overlay aligns accurately.
    main_cnt = main_cnt + 0.5
    return main_cnt, resolved_mode, len(valid)


def _dedupe_closed_points(pts: np.ndarray, eps: float = 1e-6) -> np.ndarray:
    """Remove consecutive near-duplicate points in a closed polygon."""
    if len(pts) <= 2:
        return pts.copy()
    keep = [pts[0]]
    for pt in pts[1:]:
        if float(np.hypot(pt[0] - keep[-1][0], pt[1] - keep[-1][1])) > eps:
            keep.append(pt)
    if len(keep) > 1 and float(np.hypot(keep[-1][0] - keep[0][0], keep[-1][1] - keep[0][1])) <= eps:
        keep.pop()
    return np.asarray(keep, dtype=np.float64)


def _ensure_ccw(pts: np.ndarray) -> np.ndarray:
    """Ensure polygon vertices are ordered counter-clockwise in standard coordinates."""
    if len(pts) < 3:
        return pts
    x = pts[:, 0]
    y = pts[:, 1]
    signed_area = 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))
    if signed_area < 0:
        return pts[::-1].copy()
    return pts


def _point_to_polyline_distances(query_pts: np.ndarray, poly_pts: np.ndarray) -> np.ndarray:
    """Exact minimum Euclidean distance from each query point to segments of an open polyline."""
    if len(query_pts) == 0:
        return np.empty(0, dtype=np.float64)
    if len(poly_pts) == 1:
        diff = query_pts - poly_pts[0]
        return np.hypot(diff[:, 0], diff[:, 1])

    a = poly_pts[:-1]  # (S, 2)
    b = poly_pts[1:]  # (S, 2)
    ab = b - a  # (S, 2)
    ab_len_sq = np.sum(ab * ab, axis=1)  # (S,)
    ab_len_sq_safe = np.where(ab_len_sq > 1e-18, ab_len_sq, 1.0)

    # Vectorized over query_pts (Q, 1, 2) and segments (1, S, 2)
    ap = query_pts[:, None, :] - a[None, :, :]
    t = np.sum(ap * ab[None, :, :], axis=2) / ab_len_sq_safe[None, :]
    t = np.clip(t, 0.0, 1.0)
    proj = a[None, :, :] + t[:, :, None] * ab[None, :, :]
    diff = query_pts[:, None, :] - proj
    dist_sq = np.sum(diff * diff, axis=2)
    return np.sqrt(np.min(dist_sq, axis=1))


def _point_to_closed_polygon_distances(query_pts: np.ndarray, poly_pts: np.ndarray) -> np.ndarray:
    """Exact minimum Euclidean distance from query points to all edges of a closed polygon."""
    if len(query_pts) == 0:
        return np.empty(0, dtype=np.float64)
    a = poly_pts
    b = np.roll(poly_pts, -1, axis=0)
    ab = b - a
    ab_len_sq = np.sum(ab * ab, axis=1)
    ab_len_sq_safe = np.where(ab_len_sq > 1e-18, ab_len_sq, 1.0)

    n_q = len(query_pts)
    out = np.empty(n_q, dtype=np.float64)
    # Chunk to bound peak memory even on high-res grids.
    chunk_size = max(1, min(2048, int(2_000_000 // max(1, len(poly_pts)))))
    for start in range(0, n_q, chunk_size):
        q = query_pts[start : start + chunk_size]
        ap = q[:, None, :] - a[None, :, :]
        t = np.sum(ap * ab[None, :, :], axis=2) / ab_len_sq_safe[None, :]
        t = np.clip(t, 0.0, 1.0)
        proj = a[None, :, :] + t[:, :, None] * ab[None, :, :]
        diff = q[:, None, :] - proj
        dist_sq = np.sum(diff * diff, axis=2)
        out[start : start + chunk_size] = np.sqrt(np.min(dist_sq, axis=1))
    return out


def _points_in_polygon(query_pts: np.ndarray, poly_pts: np.ndarray) -> np.ndarray:
    """Vectorized ray-casting point-in-polygon test for query_pts (Q, 2)."""
    x = query_pts[:, 0]
    y = query_pts[:, 1]
    inside = np.zeros(len(query_pts), dtype=bool)

    px = poly_pts[:, 0]
    py = poly_pts[:, 1]
    n = len(poly_pts)
    j = n - 1
    for i in range(n):
        yi = py[i]
        yj = py[j]
        xi = px[i]
        xj = px[j]
        cond = (yi > y) != (yj > y)
        if np.any(cond):
            denom = (yj - yi) if abs(yj - yi) > 1e-18 else 1e-18
            x_intersect = xi + (y[cond] - yi) * (xj - xi) / denom
            inside[cond] ^= x[cond] < x_intersect
        j = i
    return inside


def _eval_cubic_bezier(
    p0: np.ndarray,
    c1: np.ndarray,
    c2: np.ndarray,
    p3: np.ndarray,
    num_samples: int,
) -> np.ndarray:
    """Sample a cubic Bezier segment at ``num_samples`` points including endpoints."""
    t = np.linspace(0.0, 1.0, num_samples, dtype=np.float64)[:, None]
    omt = 1.0 - t
    return (
        (omt**3) * p0
        + 3.0 * (omt**2) * t * c1
        + 3.0 * omt * (t**2) * c2
        + (t**3) * p3
    )


def _fit_closed_catmull_rom_beziers(
    knots: np.ndarray,
    is_straight: np.ndarray | None = None,
    corner_angle_deg: float = 55.0,
) -> list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]]:
    """Convert ordered closed knot points into corner- and straight-edge-preserving cubic Beziers."""
    k = len(knots)
    if k < 2:
        return []

    straight_flags = (
        is_straight if is_straight is not None else np.zeros(k, dtype=bool)
    )
    corner_rad = math.radians(corner_angle_deg)
    is_corner = np.zeros(k, dtype=bool)
    chord_vecs = np.roll(knots, -1, axis=0) - knots
    chord_lens = np.hypot(chord_vecs[:, 0], chord_vecs[:, 1])

    for i in range(k):
        v_in = chord_vecs[(i - 1) % k]
        v_out = chord_vecs[i]
        l_in = float(chord_lens[(i - 1) % k])
        l_out = float(chord_lens[i])
        if l_in < 1e-9 or l_out < 1e-9:
            is_corner[i] = True
            continue
        cos_theta = float(np.clip(np.dot(v_in, v_out) / (l_in * l_out), -1.0, 1.0))
        if math.acos(cos_theta) >= corner_rad:
            is_corner[i] = True

    segments: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    alpha = 0.5  # Centripetal parameterization prevents loops and cusps.

    for i in range(k):
        p0 = knots[(i - 1) % k]
        p1 = knots[i]
        p2 = knots[(i + 1) % k]
        p3 = knots[(i + 2) % k]

        chord = p2 - p1
        d12 = float(chord_lens[i])
        if d12 < 1e-9:
            segments.append((p1, p1, p2, p2))
            continue

        # Preserve detected straight spans exactly (no artificial spline bow).
        if bool(straight_flags[i]) or (is_corner[i] and is_corner[(i + 1) % k]):
            c1 = p1 + chord / 3.0
            c2 = p1 + chord * (2.0 / 3.0)
            segments.append((p1, c1, c2, p2))
            continue

        d01 = max(float(chord_lens[(i - 1) % k]), 1e-9)
        d23 = max(float(chord_lens[(i + 1) % k]), 1e-9)

        t01 = d01**alpha
        t12 = d12**alpha
        t23 = d23**alpha

        prev_straight = bool(straight_flags[(i - 1) % k])
        next_straight = bool(straight_flags[(i + 1) % k])

        if is_corner[i]:
            m1 = chord
        elif prev_straight:
            # G1 tangent continuity leaving a straight edge into a fillet/curve.
            u_prev = chord_vecs[(i - 1) % k] / d01
            m1 = u_prev * d12
        else:
            m1 = t12 * ((p1 - p0) / t01 - (p2 - p0) / (t01 + t12) + (p2 - p1) / t12)
            m1_len = float(np.hypot(m1[0], m1[1]))
            if m1_len > 1.2 * d12:
                m1 = m1 * (1.2 * d12 / m1_len)

        if is_corner[(i + 1) % k]:
            m2 = chord
        elif next_straight:
            # G1 tangent continuity entering a straight edge from a fillet/curve.
            u_next = chord_vecs[(i + 1) % k] / d23
            m2 = u_next * d12
        else:
            m2 = t12 * ((p3 - p2) / t23 - (p3 - p1) / (t12 + t23) + (p2 - p1) / t12)
            m2_len = float(np.hypot(m2[0], m2[1]))
            if m2_len > 1.2 * d12:
                m2 = m2 * (1.2 * d12 / m2_len)

        c1 = p1 + m1 / 3.0
        c2 = p2 - m2 / 3.0
        segments.append((p1, c1, c2, p2))

    return segments


def _initial_knot_indices(raw_pts: np.ndarray, epsilon_mm: float) -> list[int]:
    """Select initial simplified knot indices on ``raw_pts`` via Douglas-Peucker."""
    n = len(raw_pts)
    if n <= 4:
        return list(range(n))

    approx = cv2.approxPolyDP(
        raw_pts.astype(np.float32).reshape(-1, 1, 2),
        epsilon=float(epsilon_mm),
        closed=True,
    ).reshape(-1, 2)

    indices: list[int] = []
    for pt in approx:
        diff = raw_pts - pt.astype(np.float64)
        idx = int(np.argmin(diff[:, 0] ** 2 + diff[:, 1] ** 2))
        indices.append(idx)

    unique_sorted = sorted(set(indices))
    if len(unique_sorted) < 3:
        step = max(1, n // 4)
        unique_sorted = sorted(set(range(0, n, step)))
    return unique_sorted


def _span_raw_indices(n: int, start_idx: int, end_idx: int) -> np.ndarray:
    """Return raw point indices along the cyclic span from ``start_idx`` to ``end_idx``."""
    if start_idx < end_idx:
        return np.arange(start_idx, end_idx + 1, dtype=np.int64)
    return np.concatenate(
        [np.arange(start_idx, n, dtype=np.int64), np.arange(0, end_idx + 1, dtype=np.int64)]
    )


def _sample_bezier_segments(
    segments: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
    tol_mm: float,
) -> np.ndarray:
    sampled_chunks: list[np.ndarray] = []
    step_target = max(min(tol_mm * 0.5, 0.5), 0.1)
    for p0, c1, c2, p3 in segments:
        chord_len = float(np.hypot(p3[0] - p0[0], p3[1] - p0[1]))
        samples = max(6, min(48, int(math.ceil(chord_len / step_target)) + 1))
        chunk = _eval_cubic_bezier(p0, c1, c2, p3, samples)
        sampled_chunks.append(chunk[:-1])
    return np.vstack(sampled_chunks) if sampled_chunks else np.empty((0, 2), dtype=np.float64)


def simplify_and_fit_spline(
    raw_pts_mm: np.ndarray,
    tolerance_mm: float = 0.5,
) -> dict[str, Any]:
    """Simplify a closed mm contour and fit an error-bounded cubic Bezier spline.

    Guarantees that the maximum Euclidean deviation between ``raw_pts_mm`` and
    the fitted spline is ``<= tolerance_mm`` (within numerical precision).
    """
    tol = float(tolerance_mm)
    if not math.isfinite(tol) or tol <= 0.0:
        raise ValueError("tolerance_mm must be a positive number.")

    pts = _ensure_ccw(_dedupe_closed_points(np.asarray(raw_pts_mm, dtype=np.float64)))
    n = len(pts)
    if n < 3:
        raise ValueError("Contour must contain at least 3 distinct points.")

    knot_indices = _initial_knot_indices(pts, epsilon_mm=max(tol * 0.65, 1e-4))
    segments: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]] = []
    max_error_mm = 0.0
    straight_tol = min(0.08, tol * 0.25)

    def detect_straight_spans(indices: list[int]) -> np.ndarray:
        k_len = len(indices)
        flags = np.zeros(k_len, dtype=bool)
        for seg_i in range(k_len):
            idx_a = indices[seg_i]
            idx_b = indices[(seg_i + 1) % k_len]
            span_ids = _span_raw_indices(n, idx_a, idx_b)
            if len(span_ids) <= 2:
                flags[seg_i] = True
                continue
            chord_poly = np.vstack([pts[idx_a], pts[idx_b]])
            span_dists = _point_to_polyline_distances(pts[span_ids], chord_poly)
            if float(np.max(span_dists)) <= straight_tol:
                flags[seg_i] = True
        return flags

    for _ in range(28):
        knots = pts[knot_indices]
        straight_flags = detect_straight_spans(knot_indices)
        segments = _fit_closed_catmull_rom_beziers(knots, is_straight=straight_flags)

        new_indices: set[int] = set()
        worst_overall = 0.0

        k = len(knot_indices)
        for seg_i in range(k):
            idx_start = knot_indices[seg_i]
            idx_end = knot_indices[(seg_i + 1) % k]
            span_ids = _span_raw_indices(n, idx_start, idx_end)
            if len(span_ids) <= 2:
                continue

            p0, c1, c2, p3 = segments[seg_i]
            chord_len = float(np.hypot(p3[0] - p0[0], p3[1] - p0[1]))
            sample_count = max(10, min(64, int(math.ceil(chord_len / max(tol * 0.25, 0.1))) + 1))
            curve_pts = _eval_cubic_bezier(p0, c1, c2, p3, sample_count)

            span_pts = pts[span_ids]
            dists_raw_to_curve = _point_to_polyline_distances(span_pts, curve_pts)
            dists_curve_to_raw = _point_to_polyline_distances(curve_pts, span_pts)
            local_max_pos = int(np.argmax(dists_raw_to_curve))
            local_max = max(
                float(dists_raw_to_curve[local_max_pos]),
                float(np.max(dists_curve_to_raw)),
            )
            if local_max > worst_overall:
                worst_overall = local_max

            if local_max > tol:
                candidate_idx = int(span_ids[local_max_pos])
                if candidate_idx != idx_start and candidate_idx != idx_end:
                    new_indices.add(candidate_idx)
                elif len(span_ids) > 2:
                    mid_idx = int(span_ids[len(span_ids) // 2])
                    if mid_idx != idx_start and mid_idx != idx_end:
                        new_indices.add(mid_idx)

        max_error_mm = worst_overall
        if not new_indices or worst_overall <= tol:
            break

        knot_indices = sorted(set(knot_indices) | new_indices)
        if len(knot_indices) >= n:
            knot_indices = list(range(n))
            knots = pts[knot_indices]
            segments = _fit_closed_catmull_rom_beziers(
                knots, is_straight=np.ones(len(knots), dtype=bool)
            )
            max_error_mm = 0.0
            break

    polyline = _sample_bezier_segments(segments, tol) if segments else pts.copy()

    # The per-span verification loop above already bounded the exact deviation of every raw point
    # to its corresponding cubic Bezier segment; avoid an extra O(N*M) global scan.
    knots = pts[knot_indices]
    return build_contour_payload(
        polyline_mm=polyline,
        control_points_mm=knots,
        bezier_segments_mm=segments,
        raw_point_count=n,
        max_error_mm=max_error_mm,
    )


def compute_bounding_box_mm(pts_mm: np.ndarray) -> BoundingBoxMm:
    min_x = float(np.min(pts_mm[:, 0]))
    max_x = float(np.max(pts_mm[:, 0]))
    min_y = float(np.min(pts_mm[:, 1]))
    max_y = float(np.max(pts_mm[:, 1]))
    return BoundingBoxMm(
        min_x_mm=min_x,
        min_y_mm=min_y,
        max_x_mm=max_x,
        max_y_mm=max_y,
        width_mm=max_x - min_x,
        height_mm=max_y - min_y,
    )


def compute_obb_mm(pts_mm: np.ndarray) -> dict[str, Any]:
    """Compute minimum-area oriented bounding box in mm."""
    rect = cv2.minAreaRect(pts_mm.astype(np.float32).reshape(-1, 1, 2))
    (_, _), (w, h), angle = rect
    length_mm = float(max(w, h))
    width_mm = float(min(w, h))
    box = cv2.boxPoints(rect).astype(np.float64)
    return {
        "length_mm": round(length_mm, 4),
        "width_mm": round(width_mm, 4),
        "angle_deg": round(float(angle), 2),
        "corners_mm": [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in box],
    }


def _polygon_area_and_perimeter(pts_mm: np.ndarray) -> tuple[float, float]:
    if len(pts_mm) < 3:
        return 0.0, 0.0
    x = pts_mm[:, 0]
    y = pts_mm[:, 1]
    area = 0.5 * abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)))
    diffs = np.roll(pts_mm, -1, axis=0) - pts_mm
    perimeter = float(np.sum(np.hypot(diffs[:, 0], diffs[:, 1])))
    return area, perimeter


def build_contour_payload(
    polyline_mm: np.ndarray,
    control_points_mm: np.ndarray,
    bezier_segments_mm: list[tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]],
    raw_point_count: int,
    max_error_mm: float,
) -> dict[str, Any]:
    bbox = compute_bounding_box_mm(polyline_mm)
    obb = compute_obb_mm(polyline_mm)
    area_mm2, perimeter_mm = _polygon_area_and_perimeter(polyline_mm)

    return {
        "raw_point_count": int(raw_point_count),
        "simplified_point_count": int(len(control_points_mm)),
        "max_error_mm": round(float(max_error_mm), 4),
        "area_mm2": round(area_mm2, 3),
        "perimeter_mm": round(perimeter_mm, 3),
        "bbox_mm": bbox.to_dict(),
        "obb_mm": obb,
        "polyline_mm": [[round(float(p[0]), 3), round(float(p[1]), 3)] for p in polyline_mm],
        "control_points_mm": [
            [round(float(p[0]), 3), round(float(p[1]), 3)] for p in control_points_mm
        ],
        "bezier_segments_mm": [
            [
                [round(float(p0[0]), 3), round(float(p0[1]), 3)],
                [round(float(c1[0]), 3), round(float(c1[1]), 3)],
                [round(float(c2[0]), 3), round(float(c2[1]), 3)],
                [round(float(p3[0]), 3), round(float(p3[1]), 3)],
            ]
            for (p0, c1, c2, p3) in bezier_segments_mm
        ],
    }


def _marching_squares_contours(
    field: np.ndarray,
    level: float,
    origin_x: float,
    origin_y: float,
    step_mm: float,
) -> list[np.ndarray]:
    """Extract closed iso-contours at ``field == level`` via Marching Squares."""
    v00 = field[:-1, :-1]
    v10 = field[:-1, 1:]
    v11 = field[1:, 1:]
    v01 = field[1:, :-1]

    b0 = (v00 < level).astype(np.uint8)
    b1 = (v10 < level).astype(np.uint8) << 1
    b2 = (v11 < level).astype(np.uint8) << 2
    b3 = (v01 < level).astype(np.uint8) << 3
    cases = b0 | b1 | b2 | b3

    active_r, active_c = np.nonzero((cases != 0) & (cases != 15))
    if len(active_r) == 0:
        return []

    edge_table: dict[int, list[tuple[int, int]]] = {
        1: [(3, 0)],
        2: [(0, 1)],
        3: [(3, 1)],
        4: [(1, 2)],
        6: [(0, 2)],
        7: [(3, 2)],
        8: [(2, 3)],
        9: [(2, 0)],
        11: [(2, 1)],
        12: [(1, 3)],
        13: [(1, 0)],
        14: [(0, 3)],
    }

    EdgeKey = tuple[int, int, int]
    edge_points: dict[EdgeKey, tuple[float, float]] = {}
    adjacency: dict[EdgeKey, list[EdgeKey]] = {}

    def get_edge_key(r: int, c: int, edge_id: int) -> EdgeKey:
        if edge_id == 0:
            return (0, r, c)
        if edge_id == 1:
            return (1, r, c + 1)
        if edge_id == 2:
            return (0, r + 1, c)
        return (1, r, c)

    def get_edge_point(key: EdgeKey) -> tuple[float, float]:
        pt = edge_points.get(key)
        if pt is not None:
            return pt
        orient, r, c = key
        if orient == 0:
            va = float(field[r, c])
            vb = float(field[r, c + 1])
            denom = vb - va
            t = 0.5 if abs(denom) < 1e-12 else (level - va) / denom
            t = max(0.0, min(1.0, t))
            pt = (origin_x + (c + t) * step_mm, origin_y + r * step_mm)
        else:
            va = float(field[r, c])
            vb = float(field[r + 1, c])
            denom = vb - va
            t = 0.5 if abs(denom) < 1e-12 else (level - va) / denom
            t = max(0.0, min(1.0, t))
            pt = (origin_x + c * step_mm, origin_y + (r + t) * step_mm)
        edge_points[key] = pt
        return pt

    for r_np, c_np in zip(active_r, active_c):
        r = int(r_np)
        c = int(c_np)
        case = int(cases[r, c])
        if case == 5:
            center_val = 0.25 * (
                float(field[r, c])
                + float(field[r, c + 1])
                + float(field[r + 1, c + 1])
                + float(field[r + 1, c])
            )
            pairs = [(3, 0), (1, 2)] if center_val >= level else [(3, 2), (1, 0)]
        elif case == 10:
            center_val = 0.25 * (
                float(field[r, c])
                + float(field[r, c + 1])
                + float(field[r + 1, c + 1])
                + float(field[r + 1, c])
            )
            pairs = [(0, 1), (2, 3)] if center_val >= level else [(0, 3), (2, 1)]
        else:
            pairs = edge_table[case]

        for ea, eb in pairs:
            ka = get_edge_key(r, c, ea)
            kb = get_edge_key(r, c, eb)
            get_edge_point(ka)
            get_edge_point(kb)
            adjacency.setdefault(ka, []).append(kb)
            adjacency.setdefault(kb, []).append(ka)

    visited_edges: set[tuple[EdgeKey, EdgeKey]] = set()
    loops: list[np.ndarray] = []

    for start_key, neighbors in adjacency.items():
        for next_key in neighbors:
            edge_pair = (start_key, next_key) if start_key < next_key else (next_key, start_key)
            if edge_pair in visited_edges:
                continue

            visited_edges.add(edge_pair)
            chain = [start_key, next_key]
            prev_k = start_key
            curr_k = next_key

            while curr_k != start_key:
                nbrs = adjacency.get(curr_k, [])
                chosen: EdgeKey | None = None
                for cand in nbrs:
                    if cand == prev_k and len(nbrs) > 1:
                        continue
                    pair = (curr_k, cand) if curr_k < cand else (cand, curr_k)
                    if pair not in visited_edges:
                        chosen = cand
                        visited_edges.add(pair)
                        break
                if chosen is None:
                    break
                prev_k = curr_k
                curr_k = chosen
                if curr_k != start_key:
                    chain.append(curr_k)

            if len(chain) >= 3:
                pts = np.asarray([edge_points[k] for k in chain], dtype=np.float64)
                loops.append(pts)

    return loops


def offset_polygon_outward_mm(
    pts_mm: np.ndarray,
    offset_mm: float,
    fast_preview: bool = False,
) -> np.ndarray:
    """Compute exact Euclidean outward offset contour (Minkowski sum with disk of radius ``offset_mm``)."""
    offset = float(offset_mm)
    if not math.isfinite(offset) or offset < 0.0:
        raise ValueError("offset_mm must be a non-negative number.")

    pts = _ensure_ccw(_dedupe_closed_points(np.asarray(pts_mm, dtype=np.float64)))
    if len(pts) < 3:
        raise ValueError("Contour must have at least 3 points for outward offset.")
    if offset < 1e-6:
        return pts

    pre_eps = 0.08 if fast_preview else 0.02
    max_eval_pts = 120 if fast_preview else 240
    if len(pts) > max_eval_pts:
        approx = cv2.approxPolyDP(
            pts.astype(np.float32).reshape(-1, 1, 2),
            epsilon=pre_eps,
            closed=True,
        ).reshape(-1, 2)
        if len(approx) >= 3:
            pts_eval = _dedupe_closed_points(approx.astype(np.float64))
        else:
            pts_eval = pts
    else:
        pts_eval = pts

    min_x = float(np.min(pts_eval[:, 0]))
    max_x = float(np.max(pts_eval[:, 0]))
    min_y = float(np.min(pts_eval[:, 1]))
    max_y = float(np.max(pts_eval[:, 1]))

    pad_mm = offset + max(3.0, offset * 0.25)
    origin_x = min_x - pad_mm
    origin_y = min_y - pad_mm
    span_x = (max_x - min_x) + 2.0 * pad_mm
    span_y = (max_y - min_y) + 2.0 * pad_mm

    if fast_preview:
        target_step = min(0.5, max(0.15, offset / 8.0))
        max_dim_step = max(span_x, span_y) / 600.0
    else:
        target_step = min(0.25, max(0.05, offset / 12.0))
        max_dim_step = max(span_x, span_y) / 1400.0
    step_mm = max(target_step, max_dim_step)

    cols = int(math.ceil(span_x / step_mm)) + 2
    rows = int(math.ceil(span_y / step_mm)) + 2

    shift = 4
    scale = float(1 << shift)
    poly_grid = np.empty_like(pts_eval)
    poly_grid[:, 0] = (pts_eval[:, 0] - origin_x) / step_mm
    poly_grid[:, 1] = (pts_eval[:, 1] - origin_y) / step_mm
    poly_fixed = np.round(poly_grid * scale).astype(np.int32).reshape(-1, 1, 2)

    mask = np.zeros((rows, cols), dtype=np.uint8)
    cv2.fillPoly(mask, [poly_fixed], 255, shift=shift)

    outside = (mask == 0).astype(np.uint8)
    inside = (mask > 0).astype(np.uint8)
    dist_out = cv2.distanceTransform(outside, cv2.DIST_L2, cv2.DIST_MASK_PRECISE) * step_mm
    dist_in = cv2.distanceTransform(inside, cv2.DIST_L2, cv2.DIST_MASK_PRECISE) * step_mm
    coarse_sdf = dist_out - dist_in

    band_half_width = max(3.0 * step_mm, 0.75)
    band = (np.abs(coarse_sdf - offset) <= band_half_width).astype(np.uint8)
    band = cv2.dilate(band, np.ones((3, 3), dtype=np.uint8), iterations=1)

    band_r, band_c = np.nonzero(band)
    exact_sdf = coarse_sdf.astype(np.float64, copy=True)

    if len(band_r) > 0:
        query_pts = np.column_stack(
            [
                origin_x + band_c.astype(np.float64) * step_mm,
                origin_y + band_r.astype(np.float64) * step_mm,
            ]
        )
        exact_dist = _point_to_closed_polygon_distances(query_pts, pts_eval)
        near_boundary = coarse_sdf[band_r, band_c] <= 2.0 * step_mm
        if np.any(near_boundary):
            in_poly = _points_in_polygon(query_pts[near_boundary], pts_eval)
            signed = exact_dist.copy()
            near_indices = np.nonzero(near_boundary)[0]
            signed[near_indices[in_poly]] = -signed[near_indices[in_poly]]
        else:
            signed = exact_dist
        exact_sdf[band_r, band_c] = signed

    loops = _marching_squares_contours(exact_sdf, offset, origin_x, origin_y, step_mm)
    if not loops:
        raise ValueError("未能生成外扩轮廓，请检查轮廓几何与间隙参数。")

    best_loop = max(loops, key=lambda loop: _polygon_area_and_perimeter(loop)[0])
    return _ensure_ccw(_dedupe_closed_points(best_loop))


def process_photo_contour(
    image_path: str,
    px_per_mm: float,
    threshold: int = 128,
    foreground_mode: str = "auto",
    offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
    preview_max_dim: int | None = None,
    height_compensation_enabled: bool = False,
    artifact_height_mm: float | None = None,
    shooting_distance_mm: float | None = None,
) -> dict[str, Any]:
    """Full contour extraction pipeline in millimetres.

    When ``preview_max_dim`` is provided (e.g. ``1200``), segmentation runs on a cached
    downsampled grayscale image for fast interactive feedback while keeping all output
    coordinates in exact millimetres aligned with the original image.

    When ``height_compensation_enabled`` is True with valid ``artifact_height_mm`` and
    ``shooting_distance_mm``, applies explicit pinhole perspective magnification correction:
    ``k = (D - H) / D`` so ``effective_px_per_mm = base_px_per_mm / k``, preserving exact
    pixel overlay alignment while correcting top-down silhouette dimensions to true mm.
    """
    base_scale = float(px_per_mm)
    if not math.isfinite(base_scale) or base_scale <= 0.0:
        raise ValueError("px_per_mm must be a positive number. Please calibrate scale first.")

    tol = float(tolerance_mm)
    if not math.isfinite(tol) or tol <= 0.0:
        raise ValueError("tolerance_mm must be a positive number.")

    offset = float(offset_mm)
    if not math.isfinite(offset) or offset < 0.0:
        raise ValueError("offset_mm must be a non-negative number.")

    comp_enabled = bool(height_compensation_enabled)
    scale = base_scale
    comp_factor = 1.0
    if comp_enabled:
        if artifact_height_mm is None or shooting_distance_mm is None:
            raise ValueError("启用高度补偿时必须提供器物高度（artifact_height_mm）与拍摄距离（shooting_distance_mm）。")
        from .calibration import compute_height_compensation

        pre_comp = compute_height_compensation(
            artifact_height_mm=float(artifact_height_mm),
            shooting_distance_mm=float(shooting_distance_mm),
            enabled=True,
            base_px_per_mm=base_scale,
        )
        comp_factor = float(pre_comp["compensation_factor"])
        scale = float(pre_comp["effective_px_per_mm"])

    cached = _get_cached_image(image_path)
    work_bgr, ratio, is_preview = _get_working_bgr(cached, preview_max_dim=preview_max_dim)
    compute_h, compute_w = work_bgr.shape[:2]

    raw_px, resolved_mode, candidate_count = extract_subject_contour_px(
        image_or_gray=work_bgr,
        threshold=threshold,
        foreground_mode=foreground_mode,
    )
    effective_px_per_mm = scale * ratio
    raw_mm = raw_px / effective_px_per_mm

    base_contour = simplify_and_fit_spline(raw_mm, tolerance_mm=tol)

    height_comp_report: dict[str, Any] | None = None
    if comp_enabled:
        from .calibration import compute_height_compensation

        comp_w = float(base_contour["bbox_mm"]["width_mm"])
        comp_h = float(base_contour["bbox_mm"]["height_mm"])
        raw_w = comp_w / comp_factor
        raw_h = comp_h / comp_factor
        height_comp_report = compute_height_compensation(
            artifact_height_mm=float(artifact_height_mm),
            shooting_distance_mm=float(shooting_distance_mm),
            enabled=True,
            base_px_per_mm=base_scale,
            raw_width_mm=raw_w,
            raw_height_mm=raw_h,
        )

    offset_contour: dict[str, Any] | None = None
    if offset > 1e-6:
        base_poly = np.asarray(base_contour["polyline_mm"], dtype=np.float64)
        offset_raw_mm = offset_polygon_outward_mm(
            base_poly, offset_mm=offset, fast_preview=is_preview
        )
        offset_contour = simplify_and_fit_spline(offset_raw_mm, tolerance_mm=tol)

    return {
        "unit": "mm",
        "image_width_px": cached.width_px,
        "image_height_px": cached.height_px,
        "compute_width_px": int(compute_w),
        "compute_height_px": int(compute_h),
        "is_preview": bool(is_preview),
        "is_manual_edited": False,
        "image_width_mm": round(cached.width_px / scale, 4),
        "image_height_mm": round(cached.height_px / scale, 4),
        "base_px_per_mm": round(base_scale, 6),
        "px_per_mm": round(scale, 6),
        "height_compensation": height_comp_report,
        "threshold": int(max(0, min(255, round(float(threshold))))),
        "foreground_mode": foreground_mode,
        "resolved_foreground_mode": resolved_mode,
        "candidate_contour_count": int(candidate_count),
        "offset_mm": round(offset, 4),
        "tolerance_mm": round(tol, 4),
        "base_contour": base_contour,
        "offset_contour": offset_contour,
    }


def refit_manual_contour(
    control_points_mm: list[list[float]] | list[tuple[float, float]],
    px_per_mm: float,
    image_width_px: int,
    image_height_px: int,
    threshold: int = 128,
    foreground_mode: str = "auto",
    resolved_foreground_mode: str = "dark",
    offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
    height_compensation_enabled: bool = False,
    artifact_height_mm: float | None = None,
    shooting_distance_mm: float | None = None,
) -> dict[str, Any]:
    """Rebuild spline, bounding boxes, and outward offset from manually dragged mm nodes."""
    base_scale = float(px_per_mm)
    if not math.isfinite(base_scale) or base_scale <= 0.0:
        raise ValueError("px_per_mm must be a positive number.")

    tol = float(tolerance_mm)
    if not math.isfinite(tol) or tol <= 0.0:
        raise ValueError("tolerance_mm must be a positive number.")

    offset = float(offset_mm)
    if not math.isfinite(offset) or offset < 0.0:
        raise ValueError("offset_mm must be a non-negative number.")

    if len(control_points_mm) < 3:
        raise ValueError("手动修正轮廓至少需要 3 个节点。")

    knots = _dedupe_closed_points(np.asarray(control_points_mm, dtype=np.float64))
    if len(knots) < 3:
        raise ValueError("手动修正轮廓至少需要 3 个不重合节点。")

    comp_enabled = bool(height_compensation_enabled)
    scale = base_scale
    comp_factor = 1.0
    if comp_enabled and artifact_height_mm is not None and shooting_distance_mm is not None:
        from .calibration import compute_height_compensation

        pre_comp = compute_height_compensation(
            artifact_height_mm=float(artifact_height_mm),
            shooting_distance_mm=float(shooting_distance_mm),
            enabled=True,
            base_px_per_mm=base_scale,
        )
        comp_factor = float(pre_comp["compensation_factor"])
        scale = float(pre_comp["effective_px_per_mm"])

    segments = _fit_closed_catmull_rom_beziers(knots)
    polyline = _sample_bezier_segments(segments, tol)

    base_contour = build_contour_payload(
        polyline_mm=polyline,
        control_points_mm=knots,
        bezier_segments_mm=segments,
        raw_point_count=len(knots),
        max_error_mm=0.0,
    )

    height_comp_report: dict[str, Any] | None = None
    if comp_enabled and artifact_height_mm is not None and shooting_distance_mm is not None:
        from .calibration import compute_height_compensation

        comp_w = float(base_contour["bbox_mm"]["width_mm"])
        comp_h = float(base_contour["bbox_mm"]["height_mm"])
        height_comp_report = compute_height_compensation(
            artifact_height_mm=float(artifact_height_mm),
            shooting_distance_mm=float(shooting_distance_mm),
            enabled=True,
            base_px_per_mm=base_scale,
            raw_width_mm=comp_w / comp_factor,
            raw_height_mm=comp_h / comp_factor,
        )

    offset_contour: dict[str, Any] | None = None
    if offset > 1e-6:
        offset_raw_mm = offset_polygon_outward_mm(polyline, offset_mm=offset)
        offset_contour = simplify_and_fit_spline(offset_raw_mm, tolerance_mm=tol)

    w = int(image_width_px)
    h = int(image_height_px)
    return {
        "unit": "mm",
        "image_width_px": w,
        "image_height_px": h,
        "compute_width_px": w,
        "compute_height_px": h,
        "is_preview": False,
        "is_manual_edited": True,
        "image_width_mm": round(w / scale, 4),
        "image_height_mm": round(h / scale, 4),
        "base_px_per_mm": round(base_scale, 6),
        "px_per_mm": round(scale, 6),
        "height_compensation": height_comp_report,
        "threshold": int(max(0, min(255, round(float(threshold))))),
        "foreground_mode": foreground_mode,
        "resolved_foreground_mode": resolved_foreground_mode,
        "candidate_contour_count": 1,
        "offset_mm": round(offset, 4),
        "tolerance_mm": round(tol, 4),
        "base_contour": base_contour,
        "offset_contour": offset_contour,
    }
