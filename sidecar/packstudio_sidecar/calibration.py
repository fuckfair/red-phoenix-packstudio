"""ArUco calibration board PDF generator, photo quality checker, and perspective rectification.

All physical dimensions use millimetres (mm). Pixel-to-mm conversion is explicitly
maintained via ``px_per_mm``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from .contour import inspect_image, load_image_bgr
from .pdf_fonts import (
    EmbeddedPdfFont,
    build_embedded_cjk_subset,
    build_pdf_font_objects,
    measure_text_width_pt,
)

# ---------------------------------------------------------------------------
# ArUco & Photo Quality Check Constants (documented in README.md)
# ---------------------------------------------------------------------------

ARUCO_DICT_NAME = "DICT_4X4_50"
ARUCO_DICT_ID = cv2.aruco.DICT_4X4_50
ARUCO_REQUIRED_IDS: tuple[int, int, int, int] = (0, 1, 2, 3)
ARUCO_CORNER_LABELS: dict[int, str] = {
    0: "左上",
    1: "右上",
    2: "右下",
    3: "左下",
}

# Blur check: variance of Laplacian evaluated on grayscale normalized to <= 1200 px max dim.
QUALITY_EVAL_MAX_DIM_PX = 1200
QUALITY_MIN_LAPLACIAN_VAR = 60.0

# Glare / overexposure check: fraction of grayscale pixels >= 250.
QUALITY_OVEREXPOSED_GRAY_THRESHOLD = 250
QUALITY_MAX_OVEREXPOSED_RATIO = 0.15

# Marker completeness check: all 4 corner markers (ID 0/1/2/3) must be visible.
QUALITY_REQUIRED_MARKER_COUNT = 4

# Perspective rectification output resolution guards.
MAX_RECTIFIED_DIM_PX = 3600
MIN_RECTIFIED_PX_PER_MM = 2.0

# Standalone 4-marker-pad specifications (mm) and height compensation constants.
MARKER_PAD_SIZES_MM: tuple[float, ...] = (40.0, 80.0)
ARUCO_CORNER_EN: dict[int, str] = {
    0: "TL",
    1: "TR",
    2: "BR",
    3: "BL",
}
HEIGHT_COMP_MIN_DISTANCE_RATIO = 5.0
SHOOTING_DISTANCE_PRESETS_MM: tuple[dict[str, Any], ...] = (
    {"code": "1000", "label": "低架档 · 1000 mm", "distance_mm": 1000.0},
    {"code": "1500", "label": "标准三脚架 · 1500 mm", "distance_mm": 1500.0},
    {"code": "1800", "label": "高拍立柱 · 1800 mm", "distance_mm": 1800.0},
    {"code": "2400", "label": "大件高架 · 2400 mm", "distance_mm": 2400.0},
)
CALIBRATION_MODE_LABELS: dict[str, str] = {
    "auto": "整板标定",
    "marker_pads": "独立标记板",
    "manual": "手动两点",
}

# PDF conversion constant: 1 inch = 72 pt = 25.4 mm.
MM_TO_PT = 72.0 / 25.4


@dataclass(frozen=True)
class CalibrationBoardSpec:
    paper_size: str
    page_width_mm: float
    page_height_mm: float
    marker_size_mm: float
    marker_center_dx_mm: float
    marker_center_dy_mm: float
    verification_ruler_mm: float
    crosshair_arm_mm: float

    def marker_centers_top_down_mm(self) -> dict[int, tuple[float, float]]:
        """Return (x_mm, y_top_mm) for IDs 0 (TL), 1 (TR), 2 (BR), 3 (BL)."""
        margin_x = (self.page_width_mm - self.marker_center_dx_mm) * 0.5
        margin_y = (self.page_height_mm - self.marker_center_dy_mm) * 0.5
        x_left = margin_x
        x_right = self.page_width_mm - margin_x
        y_top = margin_y
        y_bottom = self.page_height_mm - margin_y
        return {
            0: (x_left, y_top),
            1: (x_right, y_top),
            2: (x_right, y_bottom),
            3: (x_left, y_bottom),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "paper_size": self.paper_size,
            "page_width_mm": self.page_width_mm,
            "page_height_mm": self.page_height_mm,
            "marker_size_mm": self.marker_size_mm,
            "marker_center_dx_mm": self.marker_center_dx_mm,
            "marker_center_dy_mm": self.marker_center_dy_mm,
            "verification_ruler_mm": self.verification_ruler_mm,
            "crosshair_arm_mm": self.crosshair_arm_mm,
            "aruco_dict": ARUCO_DICT_NAME,
            "marker_ids": list(ARUCO_REQUIRED_IDS),
        }


CALIBRATION_BOARD_PRESETS: dict[str, CalibrationBoardSpec] = {
    "A4": CalibrationBoardSpec(
        paper_size="A4",
        page_width_mm=297.0,
        page_height_mm=210.0,
        marker_size_mm=30.0,
        marker_center_dx_mm=240.0,
        marker_center_dy_mm=150.0,
        verification_ruler_mm=100.0,
        crosshair_arm_mm=15.0,
    ),
    "A3": CalibrationBoardSpec(
        paper_size="A3",
        page_width_mm=420.0,
        page_height_mm=297.0,
        marker_size_mm=40.0,
        marker_center_dx_mm=340.0,
        marker_center_dy_mm=220.0,
        verification_ruler_mm=100.0,
        crosshair_arm_mm=20.0,
    ),
}


def get_calibration_board_presets() -> dict[str, Any]:
    """Return board specs, marker pad specs, shooting height presets, and quality check thresholds."""
    return {
        "unit": "mm",
        "aruco_dict": ARUCO_DICT_NAME,
        "marker_ids": list(ARUCO_REQUIRED_IDS),
        "presets": {k: v.to_dict() for k, v in CALIBRATION_BOARD_PRESETS.items()},
        "marker_pad_sizes_mm": list(MARKER_PAD_SIZES_MM),
        "shooting_distance_presets_mm": list(SHOOTING_DISTANCE_PRESETS_MM),
        "height_compensation_min_ratio": HEIGHT_COMP_MIN_DISTANCE_RATIO,
        "quality_thresholds": {
            "eval_max_dim_px": QUALITY_EVAL_MAX_DIM_PX,
            "min_laplacian_var": QUALITY_MIN_LAPLACIAN_VAR,
            "overexposed_gray_threshold": QUALITY_OVEREXPOSED_GRAY_THRESHOLD,
            "max_overexposed_ratio": QUALITY_MAX_OVEREXPOSED_RATIO,
            "required_marker_count": QUALITY_REQUIRED_MARKER_COUNT,
        },
    }


def compute_height_compensation(
    artifact_height_mm: float,
    shooting_distance_mm: float,
    *,
    enabled: bool = True,
    base_px_per_mm: float | None = None,
    raw_width_mm: float | None = None,
    raw_height_mm: float | None = None,
) -> dict[str, Any]:
    """Compute overhead pinhole perspective magnification compensation in exact mm.

    Formula (explicit, non-black-box):
      Calibration plane sits at z = 0, camera lens optical center sits at distance D above z = 0,
      and artifact top contour sits at height H above z = 0.
      Apparent projection onto z = 0 is magnified by M = D / (D - H).
      Therefore true top-plane size = raw_size * k, where:
        k = (D - H) / D = 1 - H / D
      Equivalently, at the artifact top plane the effective pixel scale is:
        effective_px_per_mm = base_px_per_mm / k = base_px_per_mm * D / (D - H).

    When D < 5 * H (distance-to-height ratio < 5.0), a clear warning is raised.
    """
    h_mm = float(artifact_height_mm)
    d_mm = float(shooting_distance_mm)
    if not math.isfinite(h_mm) or h_mm < 0.0:
        raise ValueError("器物高度（artifact_height_mm）必须为非负数值（mm）。")
    if not math.isfinite(d_mm) or d_mm <= 0.0:
        raise ValueError("拍摄距离（shooting_distance_mm）必须为大于 0 的数值（mm）。")

    if not enabled or h_mm <= 1e-9:
        ratio = (d_mm / h_mm) if h_mm > 1e-9 else None
        recommended_min = (HEIGHT_COMP_MIN_DISTANCE_RATIO * h_mm) if h_mm > 1e-9 else 0.0
        eff_scale = float(base_px_per_mm) if base_px_per_mm is not None else None
        raw_bbox = (
            {"width_mm": round(float(raw_width_mm), 4), "height_mm": round(float(raw_height_mm), 4)}
            if raw_width_mm is not None and raw_height_mm is not None
            else None
        )
        return {
            "enabled": False,
            "unit": "mm",
            "artifact_height_mm": round(h_mm, 3),
            "shooting_distance_mm": round(d_mm, 3),
            "compensation_factor": 1.0,
            "perspective_magnification": 1.0,
            "size_reduction_pct": 0.0,
            "distance_height_ratio": round(ratio, 3) if ratio is not None else None,
            "min_recommended_ratio": HEIGHT_COMP_MIN_DISTANCE_RATIO,
            "recommended_min_distance_mm": round(recommended_min, 2),
            "ratio_warning": False,
            "warning_message": None,
            "base_px_per_mm": round(float(base_px_per_mm), 6) if base_px_per_mm is not None else None,
            "effective_px_per_mm": round(eff_scale, 6) if eff_scale is not None else None,
            "raw_bbox_mm": raw_bbox,
            "compensated_bbox_mm": raw_bbox,
            "delta_width_mm": 0.0 if raw_bbox else None,
            "delta_height_mm": 0.0 if raw_bbox else None,
            "formula_expression": "k = (D - H) / D = 1.0000（未启用高度补偿）",
            "formula_explanation": "未启用高度补偿，轮廓按标定面（z = 0 mm）比例直接换算。",
        }

    if d_mm <= h_mm:
        raise ValueError(
            f"拍摄距离（{d_mm:.1f} mm）必须大于器物高度（{h_mm:.1f} mm），请核对镜头到背景垫的垂直距离。"
        )

    factor = (d_mm - h_mm) / d_mm
    if factor <= 0.05:
        raise ValueError(
            f"拍摄距离（{d_mm:.1f} mm）过于接近器物高度（{h_mm:.1f} mm），透视畸变过大无法补偿，请升高机位后重拍。"
        )

    magnification = d_mm / (d_mm - h_mm)
    ratio = d_mm / h_mm
    recommended_min_d = HEIGHT_COMP_MIN_DISTANCE_RATIO * h_mm
    ratio_warning = ratio < HEIGHT_COMP_MIN_DISTANCE_RATIO
    warning_msg: str | None = None
    if ratio_warning:
        warning_msg = (
            f"拍摄距离不足 5 倍器物高度：当前距离 {d_mm:.1f} mm / 器物高度 {h_mm:.1f} mm = {ratio:.2f}×"
            f"（建议拍摄距离 ≥ {recommended_min_d:.0f} mm），俯拍透视畸变与侧壁遮挡误差偏大，建议升高机位重拍。"
        )

    eff_scale = (float(base_px_per_mm) / factor) if base_px_per_mm is not None else None
    raw_bbox: dict[str, float] | None = None
    comp_bbox: dict[str, float] | None = None
    delta_w: float | None = None
    delta_h: float | None = None
    if raw_width_mm is not None and raw_height_mm is not None:
        rw = float(raw_width_mm)
        rh = float(raw_height_mm)
        cw = rw * factor
        ch = rh * factor
        raw_bbox = {"width_mm": round(rw, 4), "height_mm": round(rh, 4)}
        comp_bbox = {"width_mm": round(cw, 4), "height_mm": round(ch, 4)}
        delta_w = round(cw - rw, 4)
        delta_h = round(ch - rh, 4)

    reduction_pct = (1.0 - factor) * 100.0
    formula_expr = (
        f"k = (D - H) / D = ({d_mm:.1f} - {h_mm:.1f}) / {d_mm:.1f} = {factor:.4f}"
        f"（放大倍率 {magnification:.4f}×，修正缩减 -{reduction_pct:.2f}%）"
    )
    formula_expl = (
        "按针孔透视成像关系：标定面位于 z = 0，器物顶部高 H mm 距镜头 (D - H) mm，"
        "在标定面上被放大 D/(D - H) 倍；因此修正后真实尺寸 = 标定面投影尺寸 × (D - H) / D。"
    )

    return {
        "enabled": True,
        "unit": "mm",
        "artifact_height_mm": round(h_mm, 3),
        "shooting_distance_mm": round(d_mm, 3),
        "compensation_factor": round(factor, 6),
        "perspective_magnification": round(magnification, 6),
        "size_reduction_pct": round(reduction_pct, 3),
        "distance_height_ratio": round(ratio, 3),
        "min_recommended_ratio": HEIGHT_COMP_MIN_DISTANCE_RATIO,
        "recommended_min_distance_mm": round(recommended_min_d, 2),
        "ratio_warning": bool(ratio_warning),
        "warning_message": warning_msg,
        "base_px_per_mm": round(float(base_px_per_mm), 6) if base_px_per_mm is not None else None,
        "effective_px_per_mm": round(eff_scale, 6) if eff_scale is not None else None,
        "raw_bbox_mm": raw_bbox,
        "compensated_bbox_mm": comp_bbox,
        "delta_width_mm": delta_w,
        "delta_height_mm": delta_h,
        "formula_expression": formula_expr,
        "formula_explanation": formula_expl,
    }


# ---------------------------------------------------------------------------
# Pure-Python Exact-mm Vector PDF Generator (Zero Extra Dependencies)
# ---------------------------------------------------------------------------

def _mm_to_pt(mm: float) -> float:
    return mm * MM_TO_PT


def _pdf_escape_ascii(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _estimate_ascii_width_pt(text: str, font_size_pt: float) -> float:
    """Approximate Helvetica advance width in points for clean horizontal centering."""
    narrow = set(" ilIjtfr.,:;!'|()[]")
    wide = set("mwMW@#%&")
    total = 0.0
    for ch in text:
        if ch in narrow:
            total += 0.28
        elif ch in wide:
            total += 0.80
        elif ch.isupper():
            total += 0.66
        elif ch.isdigit():
            total += 0.56
        else:
            total += 0.52
    return total * font_size_pt


def _split_text_runs(text: str) -> list[tuple[bool, str]]:
    """Split text into contiguous (is_ascii, run_text) segments."""
    if not text:
        return []
    runs: list[tuple[bool, str]] = []
    cur_is_ascii = ord(text[0]) < 128
    buf = [text[0]]
    for ch in text[1:]:
        ch_is_ascii = ord(ch) < 128
        if ch_is_ascii == cur_is_ascii:
            buf.append(ch)
        else:
            runs.append((cur_is_ascii, "".join(buf)))
            cur_is_ascii = ch_is_ascii
            buf = [ch]
    runs.append((cur_is_ascii, "".join(buf)))
    return runs


def _estimate_mixed_width_pt(text: str, font_size_pt: float) -> float:
    total = 0.0
    for is_ascii, seg in _split_text_runs(text):
        if is_ascii:
            total += _estimate_ascii_width_pt(seg, font_size_pt)
        else:
            total += len(seg) * font_size_pt
    return total


class _PdfCanvasMm:
    """Minimal exact-millimetre PDF 1.4 vector canvas with embedded TrueType CJK subsets."""

    def __init__(self, page_width_mm: float, page_height_mm: float) -> None:
        self.page_width_mm = float(page_width_mm)
        self.page_height_mm = float(page_height_mm)
        self.ops: list[str | tuple[str, str, str, float, float, float]] = []
        self.used_chars: dict[str, set[str]] = {"F1": set(), "F2": set()}
        self.embedded_font_names: list[str] = []

    def _x(self, x_mm: float) -> float:
        return _mm_to_pt(x_mm)

    def _y_top(self, y_top_mm: float) -> float:
        """Convert top-down mm coordinate to PDF bottom-up pt coordinate."""
        return _mm_to_pt(self.page_height_mm - y_top_mm)

    def set_fill_gray(self, gray: float) -> None:
        g = max(0.0, min(1.0, float(gray)))
        self.ops.append(f"{g:.4f} g")

    def set_stroke_gray(self, gray: float) -> None:
        g = max(0.0, min(1.0, float(gray)))
        self.ops.append(f"{g:.4f} G")

    def set_line_width_mm(self, width_mm: float) -> None:
        self.ops.append(f"{_mm_to_pt(width_mm):.4f} w")

    def set_dash_mm(self, dash_on_mm: float | None = None, dash_off_mm: float | None = None) -> None:
        if dash_on_mm is None or dash_off_mm is None:
            self.ops.append("[] 0 d")
        else:
            self.ops.append(f"[{_mm_to_pt(dash_on_mm):.3f} {_mm_to_pt(dash_off_mm):.3f}] 0 d")

    def fill_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        w_pt = _mm_to_pt(w_mm)
        h_pt = _mm_to_pt(h_mm)
        self.ops.append(f"{x_pt:.4f} {y_bottom_pt:.4f} {w_pt:.4f} {h_pt:.4f} re f")

    def stroke_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        w_pt = _mm_to_pt(w_mm)
        h_pt = _mm_to_pt(h_mm)
        self.ops.append(f"{x_pt:.4f} {y_bottom_pt:.4f} {w_pt:.4f} {h_pt:.4f} re S")

    def stroke_line_mm(self, x1_mm: float, y1_top_mm: float, x2_mm: float, y2_top_mm: float) -> None:
        self.ops.append(
            f"{self._x(x1_mm):.4f} {self._y_top(y1_top_mm):.4f} m "
            f"{self._x(x2_mm):.4f} {self._y_top(y2_top_mm):.4f} l S"
        )

    def fill_polygon_mm(self, points_top_mm: list[tuple[float, float]]) -> None:
        if len(points_top_mm) < 3:
            return
        parts = [f"{self._x(points_top_mm[0][0]):.4f} {self._y_top(points_top_mm[0][1]):.4f} m"]
        for x_mm, y_mm in points_top_mm[1:]:
            parts.append(f"{self._x(x_mm):.4f} {self._y_top(y_mm):.4f} l")
        parts.append("h f")
        self.ops.append(" ".join(parts))

    def stroke_circle_mm(self, cx_mm: float, cy_top_mm: float, radius_mm: float) -> None:
        """Draw a circle using 4 cubic Bezier quadrants (kappa = 0.55228475)."""
        cx = self._x(cx_mm)
        cy = self._y_top(cy_top_mm)
        r = _mm_to_pt(radius_mm)
        k = r * 0.5522847498
        self.ops.append(
            f"{cx + r:.4f} {cy:.4f} m "
            f"{cx + r:.4f} {cy + k:.4f} {cx + k:.4f} {cy + r:.4f} {cx:.4f} {cy + r:.4f} c "
            f"{cx - k:.4f} {cy + r:.4f} {cx - r:.4f} {cy + k:.4f} {cx - r:.4f} {cy:.4f} c "
            f"{cx - r:.4f} {cy - k:.4f} {cx - k:.4f} {cy - r:.4f} {cx:.4f} {cy - r:.4f} c "
            f"{cx + k:.4f} {cy - r:.4f} {cx + r:.4f} {cy - k:.4f} {cx + r:.4f} {cy:.4f} c S"
        )

    def draw_text_mm(
        self,
        text: str,
        x_mm: float,
        y_baseline_top_mm: float,
        font_size_pt: float,
        align: str = "left",
        bold_ascii: bool = False,
    ) -> None:
        """Draw Unicode text using embedded TrueType CJK subset (/F1 regular, /F2 bold)."""
        cleaned = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
        if not cleaned:
            return

        is_bold = bool(bold_ascii)
        total_w_pt = measure_text_width_pt(cleaned, font_size_pt, bold=is_bold)
        x_pt = self._x(x_mm)
        if align == "center":
            x_pt -= total_w_pt * 0.5
        elif align == "right":
            x_pt -= total_w_pt
        y_pt = self._y_top(y_baseline_top_mm)

        font_key = "F2" if is_bold else "F1"
        self.used_chars[font_key].update(cleaned)
        self.ops.append(("__TEXT__", font_key, cleaned, x_pt, y_pt, float(font_size_pt)))

    def to_pdf_bytes(self) -> bytes:
        page_w_pt = _mm_to_pt(self.page_width_mm)
        page_h_pt = _mm_to_pt(self.page_height_mm)

        embedded_fonts: dict[str, EmbeddedPdfFont] = {}
        for font_key, is_bold in (("F1", False), ("F2", True)):
            if self.used_chars[font_key]:
                embedded_fonts[font_key] = build_embedded_cjk_subset(
                    self.used_chars[font_key], bold=is_bold
                )
        if not embedded_fonts:
            embedded_fonts["F1"] = build_embedded_cjk_subset({" "}, bold=False)

        self.embedded_font_names = [ef.subset_ps_name for ef in embedded_fonts.values()]

        commands: list[str] = []
        for op in self.ops:
            if isinstance(op, str):
                commands.append(op)
            else:
                _, font_key, text, x_pt, y_pt, font_size_pt = op
                ef = embedded_fonts[font_key]
                hex_gids = ef.encode_text_hex(text)
                commands.append(
                    f"BT\n1 0 0 1 {x_pt:.4f} {y_pt:.4f} Tm\n"
                    f"/{font_key} {font_size_pt:.2f} Tf <{hex_gids}> Tj\nET"
                )

        stream_bytes = ("\n".join(commands) + "\n").encode("ascii")

        next_obj_id = 5
        font_res_entries: list[str] = []
        font_objs: list[bytes] = []
        for font_key, ef in embedded_fonts.items():
            type0_id, f_objs, next_obj_id = build_pdf_font_objects(ef, next_obj_id)
            font_res_entries.append(f"/{font_key} {type0_id} 0 R")
            font_objs.extend(f_objs)

        font_dict = f"/Font << {' '.join(font_res_entries)} >>"

        objs: list[bytes] = [
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
            (
                f"3 0 obj\n<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {page_w_pt:.4f} {page_h_pt:.4f}] "
                f"/Resources << {font_dict} >> "
                f"/Contents 4 0 R >>\nendobj\n"
            ).encode("ascii"),
            (
                f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
                + stream_bytes
                + b"endstream\nendobj\n"
            ),
            *font_objs,
        ]

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets: list[int] = [0]
        for obj in objs:
            offsets.append(len(out))
            out.extend(obj)

        xref_offset = len(out)
        out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets[1:]:
            out.extend(f"{off:010d} 00000 n \n".encode("ascii"))

        out.extend(
            (
                f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
                f"startxref\n{xref_offset}\n%%EOF\n"
            ).encode("ascii")
        )
        return bytes(out)


def _normalize_pdf_output_path(output_path: str) -> Path:
    raw = str(output_path).strip()
    if not raw:
        raise ValueError("output_path must not be empty.")
    path = Path(raw).expanduser()
    if path.suffix.lower() != ".pdf":
        path = path.with_suffix(".pdf")
    if not path.parent.exists():
        raise FileNotFoundError(f"Export directory does not exist: {path.parent}")
    return path


def _draw_aruco_marker_vector(
    canvas: _PdfCanvasMm,
    dictionary: Any,
    marker_id: int,
    center_x_mm: float,
    center_y_top_mm: float,
    marker_size_mm: float,
) -> None:
    """Draw a 6x6 DICT_4X4_50 ArUco marker seamlessly (solid black base + exact white cells)."""
    grid = cv2.aruco.generateImageMarker(dictionary, int(marker_id), 6)
    cell_mm = marker_size_mm / 6.0
    left_mm = center_x_mm - marker_size_mm * 0.5
    top_mm = center_y_top_mm - marker_size_mm * 0.5

    # Fill the entire marker square solid black first so adjacent black bits have zero hairline seams.
    canvas.set_fill_gray(0.0)
    canvas.fill_rect_mm(left_mm, top_mm, marker_size_mm, marker_size_mm)

    canvas.set_fill_gray(1.0)
    for row in range(6):
        for col in range(6):
            if int(grid[row, col]) >= 128:
                canvas.fill_rect_mm(
                    left_mm + col * cell_mm,
                    top_mm + row * cell_mm,
                    cell_mm,
                    cell_mm,
                )


def generate_calibration_board_pdf(
    output_path: str,
    paper_size: str = "A4",
) -> dict[str, Any]:
    """Generate a printable, exact-mm A4 or A3 ArUco calibration board PDF.

    Board elements:
    - Four corner ArUco markers (DICT_4X4_50, IDs 0=TL, 1=TR, 2=BR, 3=BL)
    - Printed marker center-to-center spacing in mm (horizontal x vertical)
    - 100 mm verification ruler (1 mm / 5 mm / 10 mm graduations)
    - Center orientation crosshair with upward TOP arrow (light gray to stay neutral during thresholding)
    - Explicit print instructions: 100% actual size (no scaling), verify with 100 mm ruler after printing
    """
    key = str(paper_size).strip().upper()
    if key not in CALIBRATION_BOARD_PRESETS:
        raise ValueError(f"Unsupported paper_size {paper_size!r}; expected 'A4' or 'A3'.")

    spec = CALIBRATION_BOARD_PRESETS[key]
    out_path = _normalize_pdf_output_path(output_path)

    canvas = _PdfCanvasMm(spec.page_width_mm, spec.page_height_mm)
    # Paint an explicit opaque white page background so PDF-to-raster tools never yield transparent black.
    canvas.set_fill_gray(1.0)
    canvas.fill_rect_mm(0.0, 0.0, spec.page_width_mm, spec.page_height_mm)

    dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT_ID)
    centers = spec.marker_centers_top_down_mm()

    # 1. Four corner ArUco markers (ID 0/1/2/3) as pure-vector black cells
    for marker_id in ARUCO_REQUIRED_IDS:
        cx_mm, cy_mm = centers[marker_id]
        _draw_aruco_marker_vector(
            canvas,
            dictionary=dictionary,
            marker_id=marker_id,
            center_x_mm=cx_mm,
            center_y_top_mm=cy_mm,
            marker_size_mm=spec.marker_size_mm,
        )

    # Small marker ID labels placed strictly outside the white quiet zone (>= 5.5 mm away)
    half_m = spec.marker_size_mm * 0.5
    canvas.set_fill_gray(0.32)
    label_font_pt = 7.2 if key == "A4" else 8.5
    top_label_y = centers[0][1] - half_m - (6.0 if key == "A4" else 7.5)
    bottom_label_y = centers[3][1] + half_m + (7.8 if key == "A4" else 9.5)
    canvas.draw_text_mm("ID 0 (TL)", centers[0][0], top_label_y, label_font_pt, align="center")
    canvas.draw_text_mm("ID 1 (TR)", centers[1][0], top_label_y, label_font_pt, align="center")
    canvas.draw_text_mm("ID 2 (BR)", centers[2][0], bottom_label_y, label_font_pt, align="center")
    canvas.draw_text_mm("ID 3 (BL)", centers[3][0], bottom_label_y, label_font_pt, align="center")

    # Subtle outer center-line alignment ticks near paper margins for manual steel-ruler verification
    canvas.set_stroke_gray(0.65)
    canvas.set_line_width_mm(0.2)
    tick_len = 3.0
    for cx_mm in (centers[0][0], centers[1][0]):
        canvas.stroke_line_mm(cx_mm, 2.0, cx_mm, 2.0 + tick_len)
        canvas.stroke_line_mm(cx_mm, spec.page_height_mm - 2.0 - tick_len, cx_mm, spec.page_height_mm - 2.0)
    for cy_mm in (centers[0][1], centers[3][1]):
        canvas.stroke_line_mm(2.0, cy_mm, 2.0 + tick_len, cy_mm)
        canvas.stroke_line_mm(spec.page_width_mm - 2.0 - tick_len, cy_mm, spec.page_width_mm - 2.0, cy_mm)

    # 2. Top band (strictly above top marker center line y = centers[0][1]):
    #    Title + printed marker center-to-center distance in mm + orientation cue
    mid_x = spec.page_width_mm * 0.5
    canvas.set_fill_gray(0.08)
    if key == "A4":
        canvas.draw_text_mm(
            f"PackStudio ArUco 标定板 · A4 ({int(spec.page_width_mm)} × {int(spec.page_height_mm)} mm) · {ARUCO_DICT_NAME}",
            mid_x,
            15.5,
            9.5,
            align="center",
            bold_ascii=True,
        )
        canvas.draw_text_mm(
            f"标记中心距：水平 {spec.marker_center_dx_mm:.1f} mm × 垂直 {spec.marker_center_dy_mm:.1f} mm（ID 0-1 / ID 0-3 · 标记 {spec.marker_size_mm:.0f} mm）",
            mid_x,
            21.8,
            8.2,
            align="center",
            bold_ascii=True,
        )
        canvas.set_fill_gray(0.35)
        canvas.draw_text_mm(
            "朝向：上方 TOP（ID 0 → ID 1）",
            mid_x,
            26.6,
            7.2,
            align="center",
        )
    else:
        canvas.draw_text_mm(
            f"PackStudio ArUco 标定板 · A3 ({int(spec.page_width_mm)} × {int(spec.page_height_mm)} mm) · {ARUCO_DICT_NAME}",
            mid_x,
            19.5,
            12.0,
            align="center",
            bold_ascii=True,
        )
        canvas.draw_text_mm(
            f"标记中心距：水平 {spec.marker_center_dx_mm:.1f} mm × 垂直 {spec.marker_center_dy_mm:.1f} mm（ID 0-1 / ID 0-3 · 标记 {spec.marker_size_mm:.0f} mm）",
            mid_x,
            27.5,
            10.2,
            align="center",
            bold_ascii=True,
        )
        canvas.set_fill_gray(0.35)
        canvas.draw_text_mm(
            "朝向：上方 TOP（ID 0 → ID 1）",
            mid_x,
            33.8,
            8.5,
            align="center",
        )

    # 3. Center orientation crosshair (light gray so it stays neutral during dark-object thresholding)
    mid_y = spec.page_height_mm * 0.5
    arm = spec.crosshair_arm_mm
    canvas.set_stroke_gray(0.76)
    canvas.set_fill_gray(0.76)
    canvas.set_line_width_mm(0.28)
    canvas.stroke_line_mm(mid_x - arm, mid_y, mid_x + arm, mid_y)
    canvas.stroke_line_mm(mid_x, mid_y - arm, mid_x, mid_y + arm)
    canvas.stroke_circle_mm(mid_x, mid_y, 2.5 if key == "A4" else 3.2)

    # Upward arrowhead at the top of the vertical crosshair arm
    arrow_h = 3.2 if key == "A4" else 4.0
    arrow_half_w = 1.6 if key == "A4" else 2.0
    tip_y = mid_y - arm - arrow_h
    canvas.fill_polygon_mm(
        [
            (mid_x, tip_y),
            (mid_x - arrow_half_w, mid_y - arm),
            (mid_x + arrow_half_w, mid_y - arm),
        ]
    )
    canvas.draw_text_mm(
        "TOP / 上",
        mid_x,
        tip_y - 1.4,
        6.8 if key == "A4" else 8.0,
        align="center",
    )

    # 4. Bottom band (strictly below bottom marker center line y = centers[3][1]):
    #    100 mm verification ruler + explicit 100% scale print instructions
    ruler_len = spec.verification_ruler_mm
    ruler_x0 = mid_x - ruler_len * 0.5
    ruler_x1 = mid_x + ruler_len * 0.5
    ruler_base_y = (188.5 if key == "A4" else 270.0)
    major_h = 4.6 if key == "A4" else 5.5
    mid_h = 3.1 if key == "A4" else 3.8
    minor_h = 1.8 if key == "A4" else 2.2

    canvas.set_stroke_gray(0.10)
    canvas.set_fill_gray(0.10)
    canvas.set_line_width_mm(0.30)
    canvas.stroke_line_mm(ruler_x0, ruler_base_y, ruler_x1, ruler_base_y)

    for mm_i in range(int(round(ruler_len)) + 1):
        tx = ruler_x0 + float(mm_i)
        if mm_i % 10 == 0:
            canvas.set_line_width_mm(0.30)
            canvas.stroke_line_mm(tx, ruler_base_y - major_h, tx, ruler_base_y)
            label_str = f"{mm_i}" if mm_i < 100 else "100 mm"
            canvas.draw_text_mm(
                label_str,
                tx,
                ruler_base_y + (3.2 if key == "A4" else 3.8),
                6.2 if key == "A4" else 7.4,
                align="center",
            )
        elif mm_i % 5 == 0:
            canvas.set_line_width_mm(0.22)
            canvas.stroke_line_mm(tx, ruler_base_y - mid_h, tx, ruler_base_y)
        else:
            canvas.set_line_width_mm(0.14)
            canvas.stroke_line_mm(tx, ruler_base_y - minor_h, tx, ruler_base_y)

    canvas.draw_text_mm(
        "100 mm 校验尺",
        ruler_x0 - (4.0 if key == "A4" else 6.0),
        ruler_base_y - 0.5,
        7.5 if key == "A4" else 9.0,
        align="right",
        bold_ascii=True,
    )

    # Print instructions (explicitly stating 100% actual size + measure 100mm ruler after printing)
    canvas.set_fill_gray(0.15)
    instr_y = 198.2 if key == "A4" else 282.5
    instr_font_pt = 7.4 if key == "A4" else 9.2
    canvas.draw_text_mm(
        "打印说明：请务必按 100% 实际大小（关闭缩放/适配页面）打印；打完请用钢尺实测上方 100 mm 校验尺，确认无缩放误差后再使用。",
        mid_x,
        instr_y,
        instr_font_pt,
        align="center",
    )

    pdf_bytes = canvas.to_pdf_bytes()
    out_path.write_bytes(pdf_bytes)

    return {
        "file_path": str(out_path.resolve()),
        "unit": "mm",
        "file_size_bytes": len(pdf_bytes),
        "embedded_fonts": list(canvas.embedded_font_names),
        **spec.to_dict(),
    }


def _draw_verification_ruler_mm(
    canvas: _PdfCanvasMm,
    mid_x_mm: float,
    ruler_base_y_mm: float,
    ruler_len_mm: float = 100.0,
    compact: bool = False,
) -> None:
    """Draw an exact-mm 100 mm verification ruler with 1/5/10 mm graduations."""
    ruler_x0 = mid_x_mm - ruler_len_mm * 0.5
    ruler_x1 = mid_x_mm + ruler_len_mm * 0.5
    major_h = 4.5 if compact else 5.2
    mid_h = 3.0 if compact else 3.5
    minor_h = 1.7 if compact else 2.0

    canvas.set_dash_mm(None, None)
    canvas.set_stroke_gray(0.10)
    canvas.set_fill_gray(0.10)
    canvas.set_line_width_mm(0.30)
    canvas.stroke_line_mm(ruler_x0, ruler_base_y_mm, ruler_x1, ruler_base_y_mm)

    for mm_i in range(int(round(ruler_len_mm)) + 1):
        tx = ruler_x0 + float(mm_i)
        if mm_i % 10 == 0:
            canvas.set_line_width_mm(0.30)
            canvas.stroke_line_mm(tx, ruler_base_y_mm - major_h, tx, ruler_base_y_mm)
            label_str = f"{mm_i}" if mm_i < int(round(ruler_len_mm)) else f"{int(round(ruler_len_mm))} mm"
            canvas.draw_text_mm(
                label_str,
                tx,
                ruler_base_y_mm + (3.2 if compact else 3.6),
                6.2 if compact else 7.0,
                align="center",
            )
        elif mm_i % 5 == 0:
            canvas.set_line_width_mm(0.22)
            canvas.stroke_line_mm(tx, ruler_base_y_mm - mid_h, tx, ruler_base_y_mm)
        else:
            canvas.set_line_width_mm(0.14)
            canvas.stroke_line_mm(tx, ruler_base_y_mm - minor_h, tx, ruler_base_y_mm)

    canvas.draw_text_mm(
        f"{int(round(ruler_len_mm))} mm 校验尺",
        ruler_x0 - 4.0,
        ruler_base_y_mm - 0.5,
        7.4 if compact else 8.4,
        align="right",
        bold_ascii=True,
    )


def _assemble_multipage_pdf_bytes(pages: list[_PdfCanvasMm]) -> tuple[bytes, list[str]]:
    """Serialize one or more ``_PdfCanvasMm`` pages into a single PDF 1.4 with shared embedded CJK fonts."""
    if not pages:
        raise ValueError("PDF must contain at least one page.")

    used_chars: dict[str, set[str]] = {"F1": set(), "F2": set()}
    for page in pages:
        used_chars["F1"].update(page.used_chars["F1"])
        used_chars["F2"].update(page.used_chars["F2"])

    embedded_fonts: dict[str, EmbeddedPdfFont] = {}
    for font_key, is_bold in (("F1", False), ("F2", True)):
        if used_chars[font_key]:
            embedded_fonts[font_key] = build_embedded_cjk_subset(used_chars[font_key], bold=is_bold)
    if not embedded_fonts:
        embedded_fonts["F1"] = build_embedded_cjk_subset({" "}, bold=False)

    embedded_font_names = [ef.subset_ps_name for ef in embedded_fonts.values()]

    # Object layout:
    # 1 = Catalog, 2 = Pages, 3.. = shared embedded fonts, then (Page, Contents) pairs.
    next_obj_id = 3
    font_res_entries: list[str] = []
    font_objs: list[bytes] = []
    for font_key, ef in embedded_fonts.items():
        type0_id, f_objs, next_obj_id = build_pdf_font_objects(ef, next_obj_id)
        font_res_entries.append(f"/{font_key} {type0_id} 0 R")
        font_objs.extend(f_objs)

    font_dict = f"/Font << {' '.join(font_res_entries)} >>"

    page_obj_ids: list[int] = []
    page_and_content_objs: list[bytes] = []
    for page in pages:
        page_w_pt = _mm_to_pt(page.page_width_mm)
        page_h_pt = _mm_to_pt(page.page_height_mm)
        commands: list[str] = []
        for op in page.ops:
            if isinstance(op, str):
                commands.append(op)
            else:
                _, font_key, text, x_pt, y_pt, font_size_pt = op
                ef = embedded_fonts[font_key]
                hex_gids = ef.encode_text_hex(text)
                commands.append(
                    f"BT\n1 0 0 1 {x_pt:.4f} {y_pt:.4f} Tm\n"
                    f"/{font_key} {font_size_pt:.2f} Tf <{hex_gids}> Tj\nET"
                )
        stream_bytes = ("\n".join(commands) + "\n").encode("ascii")

        page_id = next_obj_id
        content_id = next_obj_id + 1
        next_obj_id += 2
        page_obj_ids.append(page_id)

        page_and_content_objs.append(
            (
                f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {page_w_pt:.4f} {page_h_pt:.4f}] "
                f"/Resources << {font_dict} >> "
                f"/Contents {content_id} 0 R >>\nendobj\n"
            ).encode("ascii")
        )
        page_and_content_objs.append(
            (
                f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
                + stream_bytes
                + b"endstream\nendobj\n"
            )
        )

    kids_str = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
    objs: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        f"2 0 obj\n<< /Type /Pages /Kids [{kids_str}] /Count {len(page_obj_ids)} >>\nendobj\n".encode("ascii"),
        *font_objs,
        *page_and_content_objs,
    ]

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)

    xref_offset = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out), embedded_font_names


def _draw_standalone_marker_pad_card(
    canvas: _PdfCanvasMm,
    dictionary: Any,
    marker_id: int,
    card_x_mm: float,
    card_y_mm: float,
    card_w_mm: float,
    card_h_mm: float,
    marker_size_mm: float,
) -> dict[str, Any]:
    """Draw one cut-out standalone ArUco marker pad card with orientation arrow, ID, and center ticks."""
    corner_cn = ARUCO_CORNER_LABELS[marker_id]
    corner_en = ARUCO_CORNER_EN[marker_id]
    is_large = marker_size_mm >= 60.0

    # Card white interior & dashed cut guide
    canvas.set_fill_gray(1.0)
    canvas.fill_rect_mm(card_x_mm, card_y_mm, card_w_mm, card_h_mm)
    canvas.set_stroke_gray(0.55)
    canvas.set_line_width_mm(0.25)
    canvas.set_dash_mm(2.2, 1.6)
    canvas.stroke_rect_mm(card_x_mm, card_y_mm, card_w_mm, card_h_mm)
    canvas.set_dash_mm(None, None)

    mid_x = card_x_mm + card_w_mm * 0.5
    marker_cy = card_y_mm + (73.0 if is_large else 50.0)

    # Upward orientation arrow (▲ TOP / 朝上) strictly outside the marker white quiet zone
    arrow_tip_y = card_y_mm + (4.8 if is_large else 4.2)
    arrow_base_y = card_y_mm + (10.6 if is_large else 9.6)
    arrow_half_w = 3.8 if is_large else 3.1
    canvas.set_fill_gray(0.12)
    canvas.fill_polygon_mm(
        [
            (mid_x, arrow_tip_y),
            (mid_x - arrow_half_w, arrow_base_y),
            (mid_x + arrow_half_w, arrow_base_y),
        ]
    )

    # Header text: orientation + marker ID + corner position
    canvas.set_fill_gray(0.08)
    canvas.draw_text_mm(
        f"朝上 TOP · 编号 ID {marker_id}（{corner_cn} {corner_en}）",
        mid_x,
        card_y_mm + (16.4 if is_large else 14.8),
        9.4 if is_large else 8.4,
        align="center",
        bold_ascii=True,
    )

    # Exact-mm ArUco marker (pure vector black cells)
    _draw_aruco_marker_vector(
        canvas,
        dictionary=dictionary,
        marker_id=marker_id,
        center_x_mm=mid_x,
        center_y_top_mm=marker_cy,
        marker_size_mm=marker_size_mm,
    )

    # Edge center alignment ticks aligned with (mid_x, marker_cy) for accurate steel-ruler measurement
    canvas.set_stroke_gray(0.42)
    canvas.set_line_width_mm(0.28)
    tick_side = 6.0 if is_large else 5.0
    tick_tb = 3.2 if is_large else 2.8
    # Top & bottom center ticks
    canvas.stroke_line_mm(mid_x, card_y_mm, mid_x, card_y_mm + tick_tb)
    canvas.stroke_line_mm(mid_x, card_y_mm + card_h_mm - tick_tb, mid_x, card_y_mm + card_h_mm)
    # Left & right center ticks
    canvas.stroke_line_mm(card_x_mm, marker_cy, card_x_mm + tick_side, marker_cy)
    canvas.stroke_line_mm(
        card_x_mm + card_w_mm - tick_side, marker_cy, card_x_mm + card_w_mm, marker_cy
    )
    canvas.set_fill_gray(0.45)
    canvas.draw_text_mm(
        "中心",
        card_x_mm + tick_side + 1.2,
        marker_cy + 0.9,
        5.8 if is_large else 5.2,
        align="left",
    )
    canvas.draw_text_mm(
        "中心",
        card_x_mm + card_w_mm - tick_side - 1.2,
        marker_cy + 0.9,
        5.8 if is_large else 5.2,
        align="right",
    )

    # Footer text inside card (below white quiet zone)
    canvas.set_fill_gray(0.15)
    canvas.draw_text_mm(
        f"标记黑框：{marker_size_mm:.0f} × {marker_size_mm:.0f} mm · 摆放：{corner_cn}角外侧",
        mid_x,
        card_y_mm + (128.5 if is_large else 84.5),
        7.8 if is_large else 7.2,
        align="center",
        bold_ascii=True,
    )
    canvas.set_fill_gray(0.40)
    canvas.draw_text_mm(
        "沿虚线裁切 · 保留四周白边 · 测中心距对齐两侧「中心」刻度",
        mid_x,
        card_y_mm + (134.0 if is_large else 90.2),
        6.5 if is_large else 5.8,
        align="center",
    )

    return {
        "id": int(marker_id),
        "corner_label": corner_cn,
        "corner_code": corner_en,
        "marker_size_mm": float(marker_size_mm),
        "card_width_mm": float(card_w_mm),
        "card_height_mm": float(card_h_mm),
        "center_x_mm": round(mid_x, 3),
        "center_y_mm": round(marker_cy, 3),
    }


def generate_marker_pads_pdf(
    output_path: str,
    marker_size_mm: float = 40.0,
) -> dict[str, Any]:
    """Generate printable standalone 4-marker-pad PDF (40 mm or 80 mm spec, exact mm, embedded CJK).

    - 40 mm spec: 1 A4 portrait page (210 x 297 mm) containing all 4 pads (ID 0/1/2/3) + 100 mm ruler.
    - 80 mm spec: 2 A4 landscape pages (297 x 210 mm), 2 pads per page (Page 1: ID 0 & 1; Page 2: ID 3 & 2),
      each page with a 100 mm verification ruler and 100% print instructions.
    """
    size_val = float(marker_size_mm)
    if abs(size_val - 40.0) < 1e-6:
        size_mm = 40.0
    elif abs(size_val - 80.0) < 1e-6:
        size_mm = 80.0
    else:
        raise ValueError(
            f"Unsupported marker_size_mm {marker_size_mm!r}; expected 40 or 80 mm."
        )

    out_path = _normalize_pdf_output_path(output_path)
    dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT_ID)
    pages: list[_PdfCanvasMm] = []
    pads_meta: list[dict[str, Any]] = []

    if size_mm == 40.0:
        page_w_mm, page_h_mm = 210.0, 297.0
        canvas = _PdfCanvasMm(page_w_mm, page_h_mm)
        canvas.set_fill_gray(1.0)
        canvas.fill_rect_mm(0.0, 0.0, page_w_mm, page_h_mm)

        mid_x = page_w_mm * 0.5
        canvas.set_fill_gray(0.08)
        canvas.draw_text_mm(
            f"PackStudio 独立 ArUco 标记板（40 mm 小号 · 4 块）· {ARUCO_DICT_NAME}",
            mid_x,
            14.2,
            10.5,
            align="center",
            bold_ascii=True,
        )
        canvas.set_fill_gray(0.28)
        canvas.draw_text_mm(
            "摆放说明：裁切后置于器物四角外侧（ID 0 左上 · ID 1 右上 · ID 2 右下 · ID 3 左下），四块箭头统一朝同一上方（TOP）。",
            mid_x,
            21.0,
            7.2,
            align="center",
        )
        canvas.draw_text_mm(
            "中心距实测：使用背景垫预设档位，或用钢尺实测「ID 0 ↔ ID 1 水平中心距」与「ID 0 ↔ ID 3 垂直中心距」（mm）。",
            mid_x,
            26.8,
            7.0,
            align="center",
        )

        card_w, card_h = 86.0, 96.0
        layout = [
            (0, 14.0, 36.0),
            (1, 110.0, 36.0),
            (3, 14.0, 138.0),
            (2, 110.0, 138.0),
        ]
        for mid, cx0, cy0 in layout:
            meta = _draw_standalone_marker_pad_card(
                canvas, dictionary, mid, cx0, cy0, card_w, card_h, size_mm
            )
            meta["page"] = 1
            pads_meta.append(meta)

        _draw_verification_ruler_mm(canvas, mid_x, 264.0, ruler_len_mm=100.0, compact=True)

        canvas.set_fill_gray(0.15)
        canvas.draw_text_mm(
            "打印说明：请务必按 100% 实际大小（关闭缩放/适配页面）打印；打完用钢尺实测上方 100 mm 校验尺及 40.0 mm 标记黑框。",
            mid_x,
            279.0,
            7.2,
            align="center",
        )
        canvas.set_fill_gray(0.35)
        canvas.draw_text_mm(
            "建议粘贴于哑光硬质背板（避光防卷曲），拍摄时四块标记与器物底面保持同一基准平面。",
            mid_x,
            285.0,
            6.8,
            align="center",
        )
        pages.append(canvas)
        spec_label = "40mm 小号独立标记板（4块/A4单页）"
    else:
        page_w_mm, page_h_mm = 297.0, 210.0
        page_pairs: list[tuple[int, tuple[int, int]]] = [
            (1, (0, 1)),
            (2, (3, 2)),
        ]
        card_w, card_h = 130.0, 138.0
        for page_no, (left_id, right_id) in page_pairs:
            canvas = _PdfCanvasMm(page_w_mm, page_h_mm)
            canvas.set_fill_gray(1.0)
            canvas.fill_rect_mm(0.0, 0.0, page_w_mm, page_h_mm)

            mid_x = page_w_mm * 0.5
            canvas.set_fill_gray(0.08)
            canvas.draw_text_mm(
                f"PackStudio 独立 ArUco 标记板（80 mm 大号 · 第 {page_no}/2 页）· {ARUCO_DICT_NAME}",
                mid_x,
                12.5,
                10.8,
                align="center",
                bold_ascii=True,
            )
            canvas.set_fill_gray(0.28)
            left_desc = f"ID {left_id}（{ARUCO_CORNER_LABELS[left_id]} {ARUCO_CORNER_EN[left_id]}）"
            right_desc = f"ID {right_id}（{ARUCO_CORNER_LABELS[right_id]} {ARUCO_CORNER_EN[right_id]}）"
            canvas.draw_text_mm(
                f"本页包含：{left_desc} 与 {right_desc} · 摆于器物四角外侧，四块标记箭头统一朝同一上方（TOP），实测中心距单位 mm。",
                mid_x,
                19.0,
                7.6,
                align="center",
            )

            for mid, cx0 in ((left_id, 14.0), (right_id, 153.0)):
                meta = _draw_standalone_marker_pad_card(
                    canvas, dictionary, mid, cx0, 25.0, card_w, card_h, size_mm
                )
                meta["page"] = page_no
                pads_meta.append(meta)

            _draw_verification_ruler_mm(canvas, mid_x, 183.5, ruler_len_mm=100.0, compact=False)

            canvas.set_fill_gray(0.15)
            canvas.draw_text_mm(
                "打印说明：请务必按 100% 实际大小（关闭缩放/适配页面）打印；打完用钢尺实测上方 100 mm 校验尺及 80.0 mm 标记黑框，确认无缩放误差后再使用。",
                mid_x,
                197.8,
                7.6,
                align="center",
            )
            pages.append(canvas)
        spec_label = "80mm 大号独立标记板（4块/A4两页）"

    pdf_bytes, embedded_font_names = _assemble_multipage_pdf_bytes(pages)
    out_path.write_bytes(pdf_bytes)

    return {
        "file_path": str(out_path.resolve()),
        "unit": "mm",
        "file_size_bytes": len(pdf_bytes),
        "embedded_fonts": embedded_font_names,
        "marker_size_mm": size_mm,
        "spec_label": spec_label,
        "page_count": len(pages),
        "page_width_mm": page_w_mm,
        "page_height_mm": page_h_mm,
        "verification_ruler_mm": 100.0,
        "aruco_dict": ARUCO_DICT_NAME,
        "marker_ids": list(ARUCO_REQUIRED_IDS),
        "pads": pads_meta,
    }


# ---------------------------------------------------------------------------
# ArUco Detection, Photo Quality Check & Perspective Rectification
# ---------------------------------------------------------------------------

def _intersect_quad_diagonals(corners: np.ndarray) -> tuple[float, float]:
    """Compute perspective-invariant square center as the intersection of its two diagonals."""
    p0, p1, p2, p3 = (
        corners[0].astype(np.float64),
        corners[1].astype(np.float64),
        corners[2].astype(np.float64),
        corners[3].astype(np.float64),
    )
    d1 = p2 - p0
    d2 = p3 - p1
    denom = float(d1[0] * d2[1] - d1[1] * d2[0])
    if abs(denom) < 1e-9:
        mean_pt = np.mean(corners, axis=0)
        return float(mean_pt[0]), float(mean_pt[1])

    diff = p1 - p0
    t = float(diff[0] * d2[1] - diff[1] * d2[0]) / denom
    center = p0 + t * d1
    return float(center[0]), float(center[1])


def _build_aruco_detector() -> cv2.aruco.ArucoDetector:
    dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT_ID)
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    params.cornerRefinementWinSize = 5
    params.adaptiveThreshWinSizeMin = 3
    params.adaptiveThreshWinSizeMax = 53
    params.adaptiveThreshWinSizeStep = 10
    params.minMarkerPerimeterRate = 0.01
    return cv2.aruco.ArucoDetector(dictionary, params)


def _detect_aruco_markers_in_gray(
    gray: np.ndarray,
) -> dict[int, dict[str, Any]]:
    """Detect required DICT_4X4_50 markers (IDs 0/1/2/3), with multi-scale fallback for large photos."""
    detector = _build_aruco_detector()
    h, w = gray.shape[:2]

    def run_once(img_gray: np.ndarray, scale_back: float) -> dict[int, tuple[float, np.ndarray]]:
        corners_list, ids_arr, _ = detector.detectMarkers(img_gray)
        found: dict[int, tuple[float, np.ndarray]] = {}
        if ids_arr is None or len(corners_list) == 0:
            return found

        flat_ids = [int(v) for v in np.asarray(ids_arr).reshape(-1).tolist()]
        for raw_corners, mid in zip(corners_list, flat_ids):
            if mid not in ARUCO_REQUIRED_IDS:
                continue
            pts = np.asarray(raw_corners, dtype=np.float64).reshape(4, 2) * scale_back
            area = float(abs(cv2.contourArea(pts.astype(np.float32))))
            prev = found.get(mid)
            if prev is None or area > prev[0]:
                found[mid] = (area, pts)
        return found

    best = run_once(gray, 1.0)

    # Multi-scale fallback: on very high-res photos (e.g. 12MP phone shots), adaptive threshold
    # windows on a resized image often catch slightly soft or unevenly lit markers.
    max_side = max(h, w)
    if len(best) < QUALITY_REQUIRED_MARKER_COUNT and max_side > 1600:
        for target_dim in (1600, 1000):
            if max_side <= target_dim:
                continue
            ratio = float(target_dim) / float(max_side)
            new_w = max(1, int(round(w * ratio)))
            new_h = max(1, int(round(h * ratio)))
            scale_x = float(w) / float(new_w)
            scale_y = float(h) / float(new_h)
            resized = cv2.resize(gray, (new_w, new_h), interpolation=cv2.INTER_AREA)

            corners_list, ids_arr, _ = detector.detectMarkers(resized)
            if ids_arr is None or len(corners_list) == 0:
                continue

            flat_ids = [int(v) for v in np.asarray(ids_arr).reshape(-1).tolist()]
            criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01)
            for raw_corners, mid in zip(corners_list, flat_ids):
                if mid not in ARUCO_REQUIRED_IDS or mid in best:
                    continue
                pts = np.asarray(raw_corners, dtype=np.float64).reshape(4, 2)
                pts[:, 0] *= scale_x
                pts[:, 1] *= scale_y
                # Refine projected corners directly on full-res grayscale image.
                pts_f32 = pts.astype(np.float32).reshape(-1, 1, 2)
                win = max(5, min(11, int(round(max(scale_x, scale_y) * 4))))
                refined = cv2.cornerSubPix(gray, pts_f32, (win, win), (-1, -1), criteria)
                pts_refined = refined.reshape(4, 2).astype(np.float64)
                area = float(abs(cv2.contourArea(pts_refined.astype(np.float32))))
                best[mid] = (area, pts_refined)

            if len(best) == QUALITY_REQUIRED_MARKER_COUNT:
                break

    markers: dict[int, dict[str, Any]] = {}
    for mid in ARUCO_REQUIRED_IDS:
        if mid not in best:
            continue
        _, pts = best[mid]
        cx, cy = _intersect_quad_diagonals(pts)
        markers[mid] = {
            "id": int(mid),
            "corner_label": ARUCO_CORNER_LABELS[mid],
            "center_px": [round(cx, 4), round(cy, 4)],
            "corners_px": [[round(float(p[0]), 4), round(float(p[1]), 4)] for p in pts],
        }
    return markers


def evaluate_photo_quality(
    gray: np.ndarray,
    detected_markers: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Run photo quality checks: blur (Laplacian variance), glare (overexposed ratio), missing markers."""
    h, w = gray.shape[:2]
    max_side = max(h, w)
    if max_side > QUALITY_EVAL_MAX_DIM_PX:
        ratio = float(QUALITY_EVAL_MAX_DIM_PX) / float(max_side)
        eval_w = max(1, int(round(w * ratio)))
        eval_h = max(1, int(round(h * ratio)))
        gray_eval = cv2.resize(gray, (eval_w, eval_h), interpolation=cv2.INTER_AREA)
    else:
        gray_eval = gray

    laplacian_var = float(cv2.Laplacian(gray_eval, cv2.CV_64F).var())
    blur_passed = laplacian_var >= QUALITY_MIN_LAPLACIAN_VAR

    overexposed_ratio = float(np.mean(gray >= QUALITY_OVEREXPOSED_GRAY_THRESHOLD))
    glare_passed = overexposed_ratio <= QUALITY_MAX_OVEREXPOSED_RATIO

    detected_ids = [mid for mid in ARUCO_REQUIRED_IDS if mid in detected_markers]
    missing_ids = [mid for mid in ARUCO_REQUIRED_IDS if mid not in detected_markers]
    markers_passed = len(missing_ids) == 0

    marker_guidance: list[dict[str, Any]] = []
    for mid in missing_ids:
        corner = ARUCO_CORNER_LABELS[mid]
        marker_guidance.append(
            {
                "marker_id": int(mid),
                "corner_label": corner,
                "corner_code": ARUCO_CORNER_EN[mid],
                "message": f"{corner}标记（ID {mid}）未检出，检查遮挡/反光或是否移出画面",
            }
        )

    retake_tips: list[str] = []
    issues: list[dict[str, str]] = []
    if not markers_passed:
        if not detected_ids:
            issues.append(
                {
                    "code": "missing_markers",
                    "label": "标记缺角",
                    "message": (
                        f"未识别到 ArUco 标记（0/{QUALITY_REQUIRED_MARKER_COUNT}）："
                        "左上（ID 0）/右上（ID 1）/右下（ID 2）/左下（ID 3）均未检出，"
                        "请检查标记板是否完整入镜、有无遮挡/反光后重拍，或切回手动两点标定。"
                    ),
                }
            )
            retake_tips.append("确认四块 ArUco 标记板（ID 0/1/2/3）均完整入镜、平放于器物四角外且朝向一致。")
        else:
            per_marker_str = "；".join(item["message"] for item in marker_guidance)
            issues.append(
                {
                    "code": "missing_markers",
                    "label": "标记缺角",
                    "message": (
                        f"标记缺角（仅检出 {len(detected_ids)}/{QUALITY_REQUIRED_MARKER_COUNT}）："
                        f"{per_marker_str}；请调整后重拍或切回手动两点标定。"
                    ),
                }
            )
            for item in marker_guidance:
                retake_tips.append(item["message"])

    if not blur_passed:
        blur_msg = (
            f"画面模糊：拉普拉斯方差 {laplacian_var:.1f} 低于阈值 {QUALITY_MIN_LAPLACIAN_VAR:.1f}，"
            "建议稳固机位并重新对焦后重拍。"
        )
        issues.append(
            {
                "code": "blur",
                "label": "画面模糊",
                "message": blur_msg,
            }
        )
        retake_tips.append("使用三脚架或稳定支架并手动点击器物/标记板重新对焦后再拍摄。")

    if not glare_passed:
        glare_msg = (
            f"强反光/过曝：高亮过曝像素占比 {overexposed_ratio * 100:.1f}% "
            f"高于阈值 {QUALITY_MAX_OVEREXPOSED_RATIO * 100:.1f}%（灰度 ≥ {QUALITY_OVEREXPOSED_GRAY_THRESHOLD}），"
            "建议调整灯光角度、避开镜面反光或降低曝光后重拍。"
        )
        issues.append(
            {
                "code": "glare",
                "label": "强反光/过曝",
                "message": glare_msg,
            }
        )
        retake_tips.append("调整侧向柔光角度或降低相机曝光，避免标记板表面出现反光高光。")

    return {
        "passed": bool(blur_passed and glare_passed and markers_passed),
        "blur": {
            "passed": bool(blur_passed),
            "laplacian_var": round(laplacian_var, 2),
            "threshold": QUALITY_MIN_LAPLACIAN_VAR,
            "eval_max_dim_px": QUALITY_EVAL_MAX_DIM_PX,
        },
        "glare": {
            "passed": bool(glare_passed),
            "overexposed_ratio": round(overexposed_ratio, 4),
            "threshold": QUALITY_MAX_OVEREXPOSED_RATIO,
            "luma_threshold": QUALITY_OVEREXPOSED_GRAY_THRESHOLD,
        },
        "markers": {
            "passed": bool(markers_passed),
            "detected_count": len(detected_ids),
            "required_count": QUALITY_REQUIRED_MARKER_COUNT,
            "detected_ids": detected_ids,
            "missing_ids": missing_ids,
            "guidance": marker_guidance,
        },
        "retake_tips": retake_tips,
        "issues": issues,
    }


def _validate_quad_geometry(src_pts: np.ndarray) -> str | None:
    """Return an error string if the 4 marker centers do not form a valid convex quadrilateral."""
    edges = [
        float(np.hypot(src_pts[(i + 1) % 4][0] - src_pts[i][0], src_pts[(i + 1) % 4][1] - src_pts[i][1]))
        for i in range(4)
    ]
    if min(edges) < 20.0:
        return "检测到的四个标记中心间距过小（< 20 px），无法可靠计算透视变换，请靠近标定板重拍。"

    area = float(abs(cv2.contourArea(src_pts.astype(np.float32))))
    if area < 400.0:
        return "四个标记中心围成的有效面积过小，无法计算透视变换，请调整拍摄角度后重拍。"

    # Check convexity and consistent winding sign across all 4 vertices.
    cross_signs: list[float] = []
    for i in range(4):
        a = src_pts[i]
        b = src_pts[(i + 1) % 4]
        c = src_pts[(i + 2) % 4]
        ab = b - a
        bc = c - b
        cross = float(ab[0] * bc[1] - ab[1] * bc[0])
        cross_signs.append(cross)

    if not (all(v > 0.0 for v in cross_signs) or all(v < 0.0 for v in cross_signs)):
        return "四个标记中心未构成有效凸四边形（可能存在误检或标定板扭曲），请重拍或切回手动两点标定。"

    return None


def _measure_rectified_marker_size_mm(
    detected_map: dict[int, dict[str, Any]],
    homography: np.ndarray,
    px_per_mm: float,
) -> float | None:
    """Project detected marker corners through homography to cross-check physical marker side length (mm)."""
    if px_per_mm <= 0.0:
        return None
    edge_lengths_mm: list[float] = []
    for mid in ARUCO_REQUIRED_IDS:
        info = detected_map.get(mid)
        if not info:
            continue
        corners = np.asarray(info["corners_px"], dtype=np.float64).reshape(4, 2)
        corners_h = np.hstack([corners, np.ones((4, 1), dtype=np.float64)])
        proj = (homography @ corners_h.T).T
        if np.any(np.abs(proj[:, 2]) < 1e-9):
            continue
        xy_mm = (proj[:, :2] / proj[:, 2:3]) / px_per_mm
        for idx in range(4):
            nxt = (idx + 1) % 4
            edge_lengths_mm.append(
                float(np.hypot(xy_mm[nxt, 0] - xy_mm[idx, 0], xy_mm[nxt, 1] - xy_mm[idx, 1]))
            )
    if not edge_lengths_mm:
        return None
    return float(np.median(edge_lengths_mm))


def auto_calibrate_aruco(
    image_path: str,
    output_image_path: str,
    marker_center_dx_mm: float = 240.0,
    marker_center_dy_mm: float = 150.0,
    board_preset: str = "A4",
    calibration_mode: str = "auto",
    marker_size_mm: float | None = None,
    preset_name: str | None = None,
    mat_spec: str | None = None,
) -> dict[str, Any]:
    """Detect 4 corner ArUco markers, run quality checks, and rectify photo into an mm orthophoto.

    Supports both full calibration board mode (``calibration_mode="auto"``) and
    standalone 4-marker-pad mode (``calibration_mode="marker_pads"`` with 40 mm or 80 mm pads).
    """
    dx_mm = float(marker_center_dx_mm)
    dy_mm = float(marker_center_dy_mm)
    if not math.isfinite(dx_mm) or dx_mm <= 0.0:
        raise ValueError("marker_center_dx_mm must be a positive number.")
    if not math.isfinite(dy_mm) or dy_mm <= 0.0:
        raise ValueError("marker_center_dy_mm must be a positive number.")

    norm_mode = "marker_pads" if str(calibration_mode).strip() == "marker_pads" else "auto"
    resolved_marker_size_mm: float | None = None
    if marker_size_mm is not None:
        ms = float(marker_size_mm)
        if not math.isfinite(ms) or ms <= 0.0:
            raise ValueError("marker_size_mm must be a positive number when provided.")
        resolved_marker_size_mm = round(ms, 2)
    elif norm_mode == "auto":
        board_key = str(board_preset).strip().upper()
        if board_key in CALIBRATION_BOARD_PRESETS:
            resolved_marker_size_mm = CALIBRATION_BOARD_PRESETS[board_key].marker_size_mm
    else:
        resolved_marker_size_mm = 40.0

    out_path = Path(str(output_image_path)).expanduser()
    if not out_path.parent.exists():
        raise FileNotFoundError(f"Output directory does not exist: {out_path.parent}")

    image_bgr = load_image_bgr(image_path)
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)

    detected_map = _detect_aruco_markers_in_gray(gray)
    quality = evaluate_photo_quality(gray, detected_map)
    detected_list = [detected_map[mid] for mid in ARUCO_REQUIRED_IDS if mid in detected_map]
    detected_ids = quality["markers"]["detected_ids"]
    missing_ids = quality["markers"]["missing_ids"]
    shooting_guidance = {
        "has_issues": len(quality["issues"]) > 0,
        "missing_markers": quality["markers"]["guidance"],
        "retake_tips": quality["retake_tips"],
    }

    base_payload: dict[str, Any] = {
        "unit": "mm",
        "calibration_mode": norm_mode,
        "calibration_mode_label": CALIBRATION_MODE_LABELS[norm_mode],
        "aruco_dict": ARUCO_DICT_NAME,
        "board_preset": str(board_preset),
        "marker_size_mm": resolved_marker_size_mm,
        "preset_name": str(preset_name).strip() if preset_name else None,
        "mat_spec": str(mat_spec).strip() if mat_spec else None,
        "marker_center_dx_mm": round(dx_mm, 4),
        "marker_center_dy_mm": round(dy_mm, 4),
        "detected_marker_ids": detected_ids,
        "missing_marker_ids": missing_ids,
        "detected_markers": detected_list,
        "quality": quality,
        "shooting_guidance": shooting_guidance,
        "scale_check": None,
        "rectified_image_path": None,
        "rectified_width_px": None,
        "rectified_height_px": None,
        "px_per_mm": None,
        "mm_per_px": None,
        "homography_matrix": None,
        "reprojection_error_px": None,
        "inspect": None,
    }

    if missing_ids:
        marker_issue = next(
            (item["message"] for item in quality["issues"] if item["code"] == "missing_markers"),
            "未识别到全部 4 个 ArUco 标记，请重拍或切回手动两点标定。",
        )
        return {
            **base_payload,
            "success": False,
            "failure_reason": marker_issue,
        }

    # Ordered source marker centers: ID 0 (TL), ID 1 (TR), ID 2 (BR), ID 3 (BL)
    src_pts = np.array(
        [detected_map[mid]["center_px"] for mid in ARUCO_REQUIRED_IDS],
        dtype=np.float64,
    )

    geom_err = _validate_quad_geometry(src_pts)
    if geom_err is not None:
        return {
            **base_payload,
            "success": False,
            "failure_reason": geom_err,
        }

    # Derive natural isotropic px/mm from observed marker-center span in the photo.
    top_px = float(np.hypot(*(src_pts[1] - src_pts[0])))
    bottom_px = float(np.hypot(*(src_pts[2] - src_pts[3])))
    left_px = float(np.hypot(*(src_pts[3] - src_pts[0])))
    right_px = float(np.hypot(*(src_pts[2] - src_pts[1])))

    px_per_mm_x = 0.5 * (top_px + bottom_px) / dx_mm
    px_per_mm_y = 0.5 * (left_px + right_px) / dy_mm
    natural_px_per_mm = max(MIN_RECTIFIED_PX_PER_MM, 0.5 * (px_per_mm_x + px_per_mm_y))

    max_allowed_scale = float(MAX_RECTIFIED_DIM_PX) / max(dx_mm, dy_mm)
    px_per_mm = min(natural_px_per_mm, max_allowed_scale)

    dst_w_f = dx_mm * px_per_mm
    dst_h_f = dy_mm * px_per_mm
    out_w = max(64, int(math.ceil(dst_w_f)))
    out_h = max(64, int(math.ceil(dst_h_f)))

    dst_pts = np.array(
        [
            [0.0, 0.0],
            [dst_w_f, 0.0],
            [dst_w_f, dst_h_f],
            [0.0, dst_h_f],
        ],
        dtype=np.float64,
    )

    homography = cv2.getPerspectiveTransform(
        src_pts.astype(np.float32),
        dst_pts.astype(np.float32),
    )

    # Verify reprojection accuracy of the 4 marker centers.
    src_h = np.hstack([src_pts, np.ones((4, 1), dtype=np.float64)])
    proj = (homography @ src_h.T).T
    proj_xy = proj[:, :2] / proj[:, 2:3]
    reproj_err_px = float(np.max(np.hypot(proj_xy[:, 0] - dst_pts[:, 0], proj_xy[:, 1] - dst_pts[:, 1])))

    # Cross-check rectified physical marker side length against nominal marker_size_mm (catches unit/spacing typos).
    scale_check: dict[str, Any] | None = None
    observed_marker_mm = _measure_rectified_marker_size_mm(detected_map, homography, px_per_mm)
    if observed_marker_mm is not None and resolved_marker_size_mm is not None and resolved_marker_size_mm > 0:
        deviation_pct = abs(observed_marker_mm - resolved_marker_size_mm) / resolved_marker_size_mm * 100.0
        scale_warning = deviation_pct > 15.0
        scale_check = {
            "expected_marker_size_mm": round(resolved_marker_size_mm, 2),
            "observed_marker_size_mm": round(observed_marker_mm, 2),
            "deviation_pct": round(deviation_pct, 2),
            "warning": bool(scale_warning),
            "message": (
                f"按当前中心距推算标记黑框边长约 {observed_marker_mm:.1f} mm，"
                f"与所选 {resolved_marker_size_mm:.0f} mm 偏差 {deviation_pct:.1f}%，"
                "请核对实测中心距（单位 mm）及标记板是否按 100% 实际大小打印。"
                if scale_warning
                else None
            ),
        }

    rectified = cv2.warpPerspective(
        image_bgr,
        homography,
        (out_w, out_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )

    ok_encode, encoded = cv2.imencode(".png", rectified)
    if not ok_encode:
        raise ValueError("Failed to encode rectified orthophoto PNG.")
    out_path.write_bytes(encoded.tobytes())

    rect_inspect = inspect_image(str(out_path))

    return {
        **base_payload,
        "success": True,
        "failure_reason": None,
        "scale_check": scale_check,
        "rectified_image_path": str(out_path.resolve()),
        "rectified_width_px": int(out_w),
        "rectified_height_px": int(out_h),
        "px_per_mm": round(px_per_mm, 6),
        "mm_per_px": round(1.0 / px_per_mm, 6),
        "homography_matrix": [
            [round(float(val), 8) for val in row] for row in homography.tolist()
        ],
        "reprojection_error_px": round(reproj_err_px, 6),
        "inspect": rect_inspect,
    }
