"""Multi-page Packaging Unit Label PDF generator for PackStudio (strictly in mm).

Supports:
  - A4 multi-up sticker sheets (2x4 = 8/page, 2x3 = 6/page, 2x5 = 10/page)
  - Single thermal labels with configurable width x height (mm), e.g. 100x70, 100x150, 80x60, 70x50
  - Batch task printing with configurable copies per task
  - Vector ISO/IEC 18004 Task QR Code (via ``qrcode_gen``)
  - Embedded TrueType CJK font subsets (via ``pdf_fonts``, identical to Job Sheet PDF)
  - Vector GB/T 191 / ISO 780 handling pictograms (orientation + fragile wineglass)
  - Strict anti-overflow layout bounds verification
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Mapping, Sequence

from .box_calc import BOX_TYPE_META
from .brand_logo import (
    BRAND_BORDER_RGB,
    BRAND_CHARCOAL_RGB,
    BRAND_CINNABAR_RGB,
    BRAND_MUTED_BLUEGRAY_RGB,
    BRAND_PAPER_RGB,
    draw_brand_logo_light_mm,
)
from .calibration import _mm_to_pt, _normalize_pdf_output_path
from .pdf_fonts import (
    EmbeddedPdfFont,
    build_embedded_cjk_subset,
    build_pdf_font_objects,
    measure_text_width_pt,
)
from .qrcode_gen import generate_qr_matrix

A4_WIDTH_MM = 210.0
A4_HEIGHT_MM = 297.0

A4_GRID_PRESETS: dict[str, dict[str, Any]] = {
    "a4_2x4": {
        "code": "a4_2x4",
        "label": "A4 2×4（8枚/页 · 95×66 mm）",
        "cols": 2,
        "rows": 4,
        "margin_x_mm": 8.0,
        "margin_y_mm": 10.5,
        "gap_x_mm": 4.0,
        "gap_y_mm": 4.0,
    },
    "a4_2x3": {
        "code": "a4_2x3",
        "label": "A4 2×3（6枚/页 · 95×87 mm）",
        "cols": 2,
        "rows": 3,
        "margin_x_mm": 8.0,
        "margin_y_mm": 12.0,
        "gap_x_mm": 4.0,
        "gap_y_mm": 6.0,
    },
    "a4_2x5": {
        "code": "a4_2x5",
        "label": "A4 2×5（10枚/页 · 95×53 mm）",
        "cols": 2,
        "rows": 5,
        "margin_x_mm": 8.0,
        "margin_y_mm": 10.0,
        "gap_x_mm": 4.0,
        "gap_y_mm": 3.0,
    },
}

ORIENTATION_LABELS: dict[str, str] = {
    "this_way_up": "此面朝上",
    "keep_flat": "平放禁侧",
    "no_invert": "严禁倒置",
}

ORIENTATION_SHORT: dict[str, str] = {
    "this_way_up": "向上",
    "keep_flat": "平放",
    "no_invert": "禁倒置",
}

PACKAGING_LEVEL_SHORT: dict[str, str] = {
    "grade_1": "一级珍贵",
    "grade_2": "二级外展",
    "grade_3": "三级周转",
    "custom": "定制级",
}


class _PdfPageCanvasMm:
    """Single page drawing buffer for ``_MultiPagePdfDocumentMm`` (coordinates in mm, origin top-left)."""

    def __init__(
        self,
        doc: _MultiPagePdfDocumentMm,
        page_width_mm: float,
        page_height_mm: float,
    ) -> None:
        self._doc = doc
        self.page_width_mm = float(page_width_mm)
        self.page_height_mm = float(page_height_mm)
        self.ops: list[str | tuple[str, str, str, float, float, float]] = []
        self._clip_bounds: tuple[float, float, float, float] | None = None
        self.max_overflow_mm: float = 0.0

    def _x(self, x_mm: float) -> float:
        return _mm_to_pt(x_mm)

    def _y_top(self, y_top_mm: float) -> float:
        return _mm_to_pt(self.page_height_mm - y_top_mm)

    def _track_bounds(self, x0: float, y0: float, x1: float, y1: float) -> None:
        min_x = 0.0
        min_y = 0.0
        max_x = self.page_width_mm
        max_y = self.page_height_mm
        if self._clip_bounds is not None:
            cx0, cy0, cx1, cy1 = self._clip_bounds
            min_x = max(min_x, cx0)
            min_y = max(min_y, cy0)
            max_x = min(max_x, cx1)
            max_y = min(max_y, cy1)
        overflow = max(
            0.0,
            min_x - x0,
            min_y - y0,
            x1 - max_x,
            y1 - max_y,
        )
        if overflow > self.max_overflow_mm:
            self.max_overflow_mm = overflow

    def set_clip_bounds(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        self._clip_bounds = (x_mm - 0.15, y_top_mm - 0.15, x_mm + w_mm + 0.15, y_top_mm + h_mm + 0.15)

    def clear_clip_bounds(self) -> None:
        self._clip_bounds = None

    def push_clip_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        self.ops.append(
            f"q {x_pt:.4f} {y_bottom_pt:.4f} {_mm_to_pt(w_mm):.4f} {_mm_to_pt(h_mm):.4f} re W n"
        )
        self.set_clip_bounds(x_mm, y_top_mm, w_mm, h_mm)

    def pop_clip(self) -> None:
        self.ops.append("Q")
        self.clear_clip_bounds()

    def set_fill_rgb(self, r: float, g: float, b: float) -> None:
        self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} rg")

    def set_stroke_rgb(self, r: float, g: float, b: float) -> None:
        self.ops.append(f"{r:.4f} {g:.4f} {b:.4f} RG")

    def set_line_width_mm(self, width_mm: float) -> None:
        self.ops.append(f"{_mm_to_pt(width_mm):.4f} w")

    def set_dash_mm(self, dash_on_mm: float | None = None, dash_off_mm: float | None = None) -> None:
        if dash_on_mm is None or dash_off_mm is None:
            self.ops.append("[] 0 d")
        else:
            self.ops.append(f"[{_mm_to_pt(dash_on_mm):.3f} {_mm_to_pt(dash_off_mm):.3f}] 0 d")

    def fill_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        self._track_bounds(x_mm, y_top_mm, x_mm + w_mm, y_top_mm + h_mm)
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        self.ops.append(
            f"{x_pt:.4f} {y_bottom_pt:.4f} {_mm_to_pt(w_mm):.4f} {_mm_to_pt(h_mm):.4f} re f"
        )

    def stroke_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        self._track_bounds(x_mm, y_top_mm, x_mm + w_mm, y_top_mm + h_mm)
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        self.ops.append(
            f"{x_pt:.4f} {y_bottom_pt:.4f} {_mm_to_pt(w_mm):.4f} {_mm_to_pt(h_mm):.4f} re S"
        )

    def fill_stroke_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        self._track_bounds(x_mm, y_top_mm, x_mm + w_mm, y_top_mm + h_mm)
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        self.ops.append(
            f"{x_pt:.4f} {y_bottom_pt:.4f} {_mm_to_pt(w_mm):.4f} {_mm_to_pt(h_mm):.4f} re B"
        )

    def stroke_line_mm(self, x1_mm: float, y1_top_mm: float, x2_mm: float, y2_top_mm: float) -> None:
        self._track_bounds(min(x1_mm, x2_mm), min(y1_top_mm, y2_top_mm), max(x1_mm, x2_mm), max(y1_top_mm, y2_top_mm))
        self.ops.append(
            f"{self._x(x1_mm):.4f} {self._y_top(y1_top_mm):.4f} m "
            f"{self._x(x2_mm):.4f} {self._y_top(y2_top_mm):.4f} l S"
        )

    def fill_polygon_mm(self, points_top_mm: Sequence[tuple[float, float]]) -> None:
        if len(points_top_mm) < 3:
            return
        xs = [p[0] for p in points_top_mm]
        ys = [p[1] for p in points_top_mm]
        self._track_bounds(min(xs), min(ys), max(xs), max(ys))
        parts = [f"{self._x(points_top_mm[0][0]):.4f} {self._y_top(points_top_mm[0][1]):.4f} m"]
        for x_mm, y_mm in points_top_mm[1:]:
            parts.append(f"{self._x(x_mm):.4f} {self._y_top(y_mm):.4f} l")
        parts.append("h f")
        self.ops.append(" ".join(parts))

    def stroke_polyline_mm(self, points_top_mm: Sequence[tuple[float, float]], closed: bool = False) -> None:
        if len(points_top_mm) < 2:
            return
        xs = [p[0] for p in points_top_mm]
        ys = [p[1] for p in points_top_mm]
        self._track_bounds(min(xs), min(ys), max(xs), max(ys))
        parts = [f"{self._x(points_top_mm[0][0]):.4f} {self._y_top(points_top_mm[0][1]):.4f} m"]
        for x_mm, y_mm in points_top_mm[1:]:
            parts.append(f"{self._x(x_mm):.4f} {self._y_top(y_mm):.4f} l")
        parts.append("h S" if closed else "S")
        self.ops.append(" ".join(parts))

    def draw_text_mm(
        self,
        text: str,
        x_mm: float,
        y_baseline_top_mm: float,
        font_size_pt: float,
        align: str = "left",
        bold: bool = False,
        max_width_mm: float | None = None,
    ) -> float:
        """Draw Unicode text with exact hmtx width measurement and ellipsis truncation."""
        cleaned = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
        if not cleaned:
            return 0.0

        is_bold = bool(bold)
        if max_width_mm is not None and max_width_mm > 0:
            max_w_pt = _mm_to_pt(max_width_mm)
            if measure_text_width_pt(cleaned, font_size_pt, bold=is_bold) > max_w_pt:
                while (
                    len(cleaned) > 1
                    and measure_text_width_pt(cleaned + "…", font_size_pt, bold=is_bold) > max_w_pt
                ):
                    cleaned = cleaned[:-1]
                cleaned = cleaned + "…"

        total_w_pt = measure_text_width_pt(cleaned, font_size_pt, bold=is_bold)
        total_w_mm = total_w_pt / _mm_to_pt(1.0)
        x_pt = self._x(x_mm)
        draw_x0_mm = x_mm
        if align == "center":
            x_pt -= total_w_pt * 0.5
            draw_x0_mm = x_mm - total_w_mm * 0.5
        elif align == "right":
            x_pt -= total_w_pt
            draw_x0_mm = x_mm - total_w_mm

        text_h_mm = (font_size_pt * 0.352778) * 0.85
        self._track_bounds(
            draw_x0_mm,
            y_baseline_top_mm - text_h_mm,
            draw_x0_mm + total_w_mm,
            y_baseline_top_mm + text_h_mm * 0.25,
        )

        y_pt = self._y_top(y_baseline_top_mm)
        font_key = "F2" if is_bold else "F1"
        self._doc.used_chars[font_key].update(cleaned)
        self.ops.append(("__TEXT__", font_key, cleaned, x_pt, y_pt, float(font_size_pt)))
        return total_w_mm


class _MultiPagePdfDocumentMm:
    """Multi-page PDF 1.4 writer with shared embedded TrueType CJK font subsets."""

    def __init__(self) -> None:
        self.pages: list[_PdfPageCanvasMm] = []
        self.used_chars: dict[str, set[str]] = {"F1": set(), "F2": set()}
        self.embedded_font_names: list[str] = []

    def add_page(self, page_width_mm: float, page_height_mm: float) -> _PdfPageCanvasMm:
        page = _PdfPageCanvasMm(self, page_width_mm, page_height_mm)
        self.pages.append(page)
        return page

    @property
    def max_overflow_mm(self) -> float:
        return max((p.max_overflow_mm for p in self.pages), default=0.0)

    def to_pdf_bytes(self) -> bytes:
        if not self.pages:
            self.add_page(A4_WIDTH_MM, A4_HEIGHT_MM)

        embedded_fonts: dict[str, EmbeddedPdfFont] = {}
        for font_key, is_bold in (("F1", False), ("F2", True)):
            if self.used_chars[font_key]:
                embedded_fonts[font_key] = build_embedded_cjk_subset(
                    self.used_chars[font_key], bold=is_bold
                )
        if not embedded_fonts:
            embedded_fonts["F1"] = build_embedded_cjk_subset({" "}, bold=False)

        self.embedded_font_names = [ef.subset_ps_name for ef in embedded_fonts.values()]

        # Object ID plan:
        # 1: Catalog
        # 2: Pages
        # 3 .. 3 + 5*num_fonts - 1: Shared embedded font objects
        # Remaining: For each page -> (Page obj, Contents stream obj)
        next_obj_id = 3
        font_res_entries: list[str] = []
        font_objs: list[bytes] = []
        for font_key, ef in embedded_fonts.items():
            type0_id, f_objs, next_obj_id = build_pdf_font_objects(ef, next_obj_id)
            font_res_entries.append(f"/{font_key} {type0_id} 0 R")
            font_objs.extend(f_objs)

        font_dict = f"/Font << {' '.join(font_res_entries)} >>"

        page_obj_ids: list[int] = []
        page_and_stream_objs: list[bytes] = []
        for page in self.pages:
            page_id = next_obj_id
            contents_id = next_obj_id + 1
            next_obj_id += 2
            page_obj_ids.append(page_id)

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

            page_w_pt = _mm_to_pt(page.page_width_mm)
            page_h_pt = _mm_to_pt(page.page_height_mm)
            page_and_stream_objs.append(
                (
                    f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R "
                    f"/MediaBox [0 0 {page_w_pt:.4f} {page_h_pt:.4f}] "
                    f"/Resources << {font_dict} >> "
                    f"/Contents {contents_id} 0 R >>\nendobj\n"
                ).encode("ascii")
            )
            page_and_stream_objs.append(
                (
                    f"{contents_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
                    + stream_bytes
                    + b"endstream\nendobj\n"
                )
            )

        kids_str = " ".join(f"{pid} 0 R" for pid in page_obj_ids)
        objs: list[bytes] = [
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
            f"2 0 obj\n<< /Type /Pages /Kids [{kids_str}] /Count {len(page_obj_ids)} >>\nendobj\n".encode(
                "ascii"
            ),
            *font_objs,
            *page_and_stream_objs,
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


def _wrap_text_lines(
    text: str,
    font_size_pt: float,
    max_width_mm: float,
    max_lines: int = 2,
    bold: bool = False,
) -> list[str]:
    cleaned = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
    if not cleaned:
        return []
    max_w_pt = _mm_to_pt(max_width_mm)
    if measure_text_width_pt(cleaned, font_size_pt, bold=bold) <= max_w_pt:
        return [cleaned]

    lines: list[str] = []
    remaining = cleaned
    for line_idx in range(max_lines):
        if not remaining:
            break
        if line_idx == max_lines - 1:
            # Final line: truncate cleanly with ellipsis if needed
            line = remaining
            if measure_text_width_pt(line, font_size_pt, bold=bold) > max_w_pt:
                while len(line) > 1 and measure_text_width_pt(line + "…", font_size_pt, bold=bold) > max_w_pt:
                    line = line[:-1]
                line = line + "…"
            lines.append(line)
            break

        cut = len(remaining)
        while cut > 1 and measure_text_width_pt(remaining[:cut], font_size_pt, bold=bold) > max_w_pt:
            cut -= 1
        lines.append(remaining[:cut])
        remaining = remaining[cut:].lstrip()
    return lines


def _draw_qr_vector(
    page: _PdfPageCanvasMm,
    text: str,
    x_mm: float,
    y_top_mm: float,
    box_size_mm: float,
) -> int:
    matrix = generate_qr_matrix(text)
    n = len(matrix)
    quiet_modules = 3
    total_modules = n + 2 * quiet_modules
    cell_mm = box_size_mm / float(total_modules)

    page.set_fill_rgb(1.0, 1.0, 1.0)
    page.set_stroke_rgb(0.78, 0.82, 0.88)
    page.set_line_width_mm(0.20)
    page.fill_stroke_rect_mm(x_mm, y_top_mm, box_size_mm, box_size_mm)

    page.set_fill_rgb(0.04, 0.06, 0.10)
    for r in range(n):
        for c in range(n):
            if matrix[r][c]:
                page.fill_rect_mm(
                    x_mm + (c + quiet_modules) * cell_mm,
                    y_top_mm + (r + quiet_modules) * cell_mm,
                    cell_mm + 0.012,
                    cell_mm + 0.012,
                )
    return n


def _draw_orientation_icon(
    page: _PdfPageCanvasMm,
    orientation: str,
    x_mm: float,
    y_top_mm: float,
    size_mm: float,
) -> None:
    """Draw crisp vector GB/T 191 / ISO 780 orientation pictogram inside square ``size_mm``."""
    page.set_fill_rgb(0.96, 0.98, 1.0)
    page.set_stroke_rgb(0.14, 0.32, 0.62)
    page.set_line_width_mm(max(0.22, size_mm * 0.03))
    page.fill_stroke_rect_mm(x_mm, y_top_mm, size_mm, size_mm)

    page.set_fill_rgb(0.10, 0.24, 0.52)
    page.set_stroke_rgb(0.10, 0.24, 0.52)
    s = size_mm

    if orientation == "keep_flat":
        # Horizontal flat surface + two downward arrows indicating flat placement
        page.fill_rect_mm(x_mm + s * 0.14, y_top_mm + s * 0.72, s * 0.72, s * 0.12)
        for cx_frac in (0.34, 0.66):
            cx = x_mm + s * cx_frac
            page.fill_rect_mm(cx - s * 0.04, y_top_mm + s * 0.18, s * 0.08, s * 0.28)
            page.fill_polygon_mm(
                [
                    (cx, y_top_mm + s * 0.64),
                    (cx - s * 0.14, y_top_mm + s * 0.44),
                    (cx + s * 0.14, y_top_mm + s * 0.44),
                ]
            )
        return

    # "this_way_up" or "no_invert": classic twin upward arrows over horizontal base bar
    page.fill_rect_mm(x_mm + s * 0.14, y_top_mm + s * 0.78, s * 0.72, s * 0.10)
    for cx_frac in (0.33, 0.67):
        cx = x_mm + s * cx_frac
        page.fill_polygon_mm(
            [
                (cx, y_top_mm + s * 0.14),
                (cx - s * 0.14, y_top_mm + s * 0.40),
                (cx + s * 0.14, y_top_mm + s * 0.40),
            ]
        )
        page.fill_rect_mm(cx - s * 0.055, y_top_mm + s * 0.39, s * 0.11, s * 0.31)


def _draw_fragile_icon(
    page: _PdfPageCanvasMm,
    x_mm: float,
    y_top_mm: float,
    size_mm: float,
) -> None:
    """Draw crisp vector GB/T 191 / ISO 780 cracked wineglass (易碎) pictogram."""
    page.set_fill_rgb(1.0, 0.95, 0.95)
    page.set_stroke_rgb(0.80, 0.14, 0.14)
    page.set_line_width_mm(max(0.24, size_mm * 0.032))
    page.fill_stroke_rect_mm(x_mm, y_top_mm, size_mm, size_mm)

    s = size_mm
    cx = x_mm + s * 0.5
    # Crimson glass silhouette (bowl + stem + base)
    page.set_fill_rgb(0.78, 0.10, 0.10)
    # Bowl polygon (tapered goblet)
    page.fill_polygon_mm(
        [
            (x_mm + s * 0.28, y_top_mm + s * 0.14),
            (x_mm + s * 0.72, y_top_mm + s * 0.14),
            (x_mm + s * 0.68, y_top_mm + s * 0.44),
            (x_mm + s * 0.57, y_top_mm + s * 0.56),
            (x_mm + s * 0.43, y_top_mm + s * 0.56),
            (x_mm + s * 0.32, y_top_mm + s * 0.44),
        ]
    )
    # Stem
    page.fill_rect_mm(cx - s * 0.04, y_top_mm + s * 0.55, s * 0.08, s * 0.25)
    # Foot base
    page.fill_rect_mm(x_mm + s * 0.28, y_top_mm + s * 0.79, s * 0.44, s * 0.08)

    # White crack zigzag across the bowl
    page.set_stroke_rgb(1.0, 1.0, 1.0)
    page.set_line_width_mm(max(0.24, s * 0.045))
    page.stroke_polyline_mm(
        [
            (x_mm + s * 0.56, y_top_mm + s * 0.13),
            (x_mm + s * 0.45, y_top_mm + s * 0.27),
            (x_mm + s * 0.55, y_top_mm + s * 0.36),
            (x_mm + s * 0.47, y_top_mm + s * 0.48),
        ],
        closed=False,
    )


def _format_weight_label(weight_g: float | None) -> tuple[str, bool]:
    if weight_g is None:
        return "未填重量", False
    w_g = float(weight_g)
    w_kg = w_g / 1000.0
    over_limit = w_kg > 500.0
    if w_g >= 1000.0:
        return f"{w_kg:.2f} kg", over_limit
    return f"{w_g:.0f} g ({w_kg:.2f} kg)", over_limit


def _format_dims_label(item: Mapping[str, Any]) -> tuple[str, str]:
    ol = item.get("unit_outer_length_mm")
    ow = item.get("unit_outer_width_mm")
    oh = item.get("unit_outer_height_mm")
    if ol is not None and ow is not None and oh is not None:
        return (
            f"外尺寸：{float(ol):.1f} × {float(ow):.1f} × {float(oh):.1f} mm",
            "包装单元外尺寸",
        )
    # Fallback to artifact dimensions if box calculation not saved yet
    al = item.get("length_mm")
    aw = item.get("width_mm")
    ah = item.get("height_mm")
    if al is not None or aw is not None or ah is not None:
        fmt = lambda v: f"{float(v):.1f}" if v is not None else "?"
        return (
            f"参考尺寸：{fmt(al)} × {fmt(aw)} × {fmt(ah)} mm（未算箱）",
            "器物参考尺寸",
        )
    return "外尺寸：未计算（mm）", "待计算箱体"


def _resolve_box_type_badge(item: Mapping[str, Any]) -> tuple[str, bool]:
    raw_type = str(item.get("box_type") or "").strip()
    if raw_type in BOX_TYPE_META:
        lbl = BOX_TYPE_META[raw_type]["label"]
        if raw_type == "over_limit":
            return "超档(>500kg)", True
        return lbl, False
    weight_g = item.get("weight_g")
    if weight_g is not None:
        w_kg = float(weight_g) / 1000.0
        if w_kg > 500.0:
            return "超档(>500kg)", True
        if w_kg > 200.0:
            return "滑木箱", False
        if w_kg > 30.0:
            return "木箱", False
        return "囊匣", False
    return "包装单元", False


def _draw_single_label(
    page: _PdfPageCanvasMm,
    item: Mapping[str, Any],
    x_mm: float,
    y_top_mm: float,
    w_mm: float,
    h_mm: float,
    show_cut_guide: bool,
    generated_date: str,
) -> dict[str, Any]:
    """Render one complete packaging unit label strictly inside ``[x_mm, x_mm+w_mm] x [y_top_mm, y_top_mm+h_mm]``."""
    task_code = str(item.get("task_code") or "PS-0001").strip() or "PS-0001"
    artifact_name = str(item.get("artifact_name") or "未命名文物").strip() or "未命名文物"
    artifact_type = str(item.get("artifact_type") or "").strip()
    version_no = int(item.get("version_no") or 1)
    pkg_level = PACKAGING_LEVEL_SHORT.get(str(item.get("packaging_level") or ""), "")
    orientation = str(item.get("label_orientation") or "this_way_up").strip()
    if orientation not in ORIENTATION_LABELS:
        orientation = "this_way_up"
    is_fragile = bool(item.get("label_fragile", True))
    weight_text, weight_over = _format_weight_label(item.get("weight_g"))
    dims_text, _ = _format_dims_label(item)
    box_badge, box_over = _resolve_box_type_badge(item)
    is_over_limit = weight_over or box_over

    lid_h = item.get("lid_outer_height_mm")
    base_h = item.get("base_outer_height_mm")

    # Optional cut guide on A4 multi-up sheet
    if show_cut_guide:
        page.set_stroke_rgb(0.74, 0.78, 0.84)
        page.set_line_width_mm(0.18)
        page.set_dash_mm(1.5, 1.2)
        page.stroke_rect_mm(x_mm, y_top_mm, w_mm, h_mm)
        page.set_dash_mm()

    page.push_clip_rect_mm(x_mm, y_top_mm, w_mm, h_mm)

    pad = max(1.6, min(3.2, min(w_mm, h_mm) * 0.038))
    ix = x_mm + pad
    iy = y_top_mm + pad
    iw = w_mm - 2.0 * pad
    ih = h_mm - 2.0 * pad

    # Solid crisp inner frame
    page.set_fill_rgb(1.0, 1.0, 1.0)
    page.set_stroke_rgb(*BRAND_CHARCOAL_RGB)
    page.set_line_width_mm(0.32)
    page.fill_stroke_rect_mm(ix, iy, iw, ih)

    is_portrait = h_mm > w_mm * 1.15
    scale_ref = min(w_mm, h_mm)

    if is_portrait:
        # ------------------------------------------------------------------
        # PORTRAIT THERMAL LAYOUT (e.g. 100 x 150 mm)
        # ------------------------------------------------------------------
        hdr_h = max(10.0, min(16.0, ih * 0.115))
        page.set_fill_rgb(*BRAND_CHARCOAL_RGB)
        page.fill_rect_mm(ix, iy, iw, hdr_h)

        hdr_fs = max(8.0, min(12.5, hdr_h * 0.68))
        page.set_fill_rgb(*BRAND_PAPER_RGB)
        page.draw_text_mm(
            f"{task_code}  v{version_no}",
            ix + 3.0,
            iy + hdr_h * 0.68,
            hdr_fs,
            bold=True,
            max_width_mm=iw * 0.64,
        )
        # Box type badge on header right
        badge_w = min(iw * 0.30, 30.0)
        badge_h = hdr_h - 3.0
        bx = ix + iw - badge_w - 2.2
        by = iy + 1.5
        if is_over_limit:
            page.set_fill_rgb(*BRAND_CINNABAR_RGB)
        else:
            page.set_fill_rgb(*BRAND_PAPER_RGB)
        page.fill_rect_mm(bx, by, badge_w, badge_h)
        page.set_fill_rgb(1.0, 1.0, 1.0) if is_over_limit else page.set_fill_rgb(*BRAND_CHARCOAL_RGB)
        page.draw_text_mm(
            box_badge,
            bx + badge_w * 0.5,
            by + badge_h * 0.64,
            max(7.2, hdr_fs * 0.78),
            align="center",
            bold=True,
            max_width_mm=badge_w - 1.5,
        )

        # Artifact name block
        cur_y = iy + hdr_h + 2.5
        name_fs = max(10.5, min(15.0, scale_ref * 0.145))
        name_lines = _wrap_text_lines(artifact_name, name_fs, iw - 5.0, max_lines=2, bold=True)
        page.set_fill_rgb(0.06, 0.09, 0.15)
        line_step = name_fs * 0.46
        for idx, line in enumerate(name_lines):
            page.draw_text_mm(
                line,
                ix + 2.5,
                cur_y + line_step * (idx + 0.85),
                name_fs,
                bold=True,
                max_width_mm=iw - 5.0,
            )
        cur_y += max(line_step * len(name_lines), line_step) + 2.2

        meta_parts = [f"编号：{task_code}"]
        if artifact_type:
            meta_parts.append(artifact_type)
        if pkg_level:
            meta_parts.append(pkg_level)
        meta_fs = max(7.0, min(9.5, scale_ref * 0.09))
        page.set_fill_rgb(0.32, 0.38, 0.48)
        page.draw_text_mm(" · ".join(meta_parts), ix + 2.5, cur_y + 3.0, meta_fs, max_width_mm=iw - 5.0)
        cur_y += 5.5

        # Dimensions & Weight highlight card
        card_h = max(20.0, min(30.0, ih * 0.20))
        page.set_fill_rgb(*BRAND_PAPER_RGB)
        page.set_stroke_rgb(*BRAND_BORDER_RGB)
        page.set_line_width_mm(0.24)
        page.fill_stroke_rect_mm(ix + 2.2, cur_y, iw - 4.4, card_h)

        dim_fs = max(8.0, min(11.5, card_h * 0.36))
        page.set_fill_rgb(*BRAND_CHARCOAL_RGB)
        page.draw_text_mm(
            dims_text,
            ix + 4.0,
            cur_y + card_h * 0.35,
            dim_fs,
            bold=True,
            max_width_mm=iw - 8.0,
        )
        weight_line = f"重量：{weight_text}" + (
            f"   |   盖/身：{float(lid_h):.1f}/{float(base_h):.1f} mm"
            if lid_h is not None and base_h is not None
            else ""
        )
        page.set_fill_rgb(0.78, 0.10, 0.10) if is_over_limit else page.set_fill_rgb(0.18, 0.24, 0.34)
        page.draw_text_mm(
            weight_line,
            ix + 4.0,
            cur_y + card_h * 0.78,
            max(7.2, dim_fs * 0.85),
            bold=is_over_limit,
            max_width_mm=iw - 8.0,
        )
        cur_y += card_h + 3.0

        # Middle section: Handling Icons (left) + QR Code (right)
        ftr_h = max(7.0, min(10.0, ih * 0.068))
        mid_h = max(22.0, (iy + ih - ftr_h - 2.0) - cur_y)
        qr_size = min(iw * 0.48, mid_h - 6.0, 42.0)
        qr_x = ix + iw - qr_size - 3.0
        qr_y = cur_y + max(0.0, (mid_h - qr_size - 4.5) * 0.5)
        qr_modules = _draw_qr_vector(page, task_code, qr_x, qr_y, qr_size)
        page.set_fill_rgb(0.14, 0.18, 0.26)
        page.draw_text_mm(
            task_code,
            qr_x + qr_size * 0.5,
            qr_y + qr_size + 3.6,
            max(6.8, min(8.5, qr_size * 0.22)),
            align="center",
            bold=True,
            max_width_mm=qr_size + 3.0,
        )

        # Handling symbols stacked/grid on left of QR
        left_w = max(18.0, qr_x - (ix + 3.0) - 2.5)
        icon_size = min(left_w * 0.52, (mid_h - 8.0) * 0.48, 19.0)
        icon_x = ix + 3.0
        icon_y1 = cur_y + max(1.0, (mid_h - icon_size * (2.0 if is_fragile else 1.0) - (5.0 if is_fragile else 0.0)) * 0.5)

        _draw_orientation_icon(page, orientation, icon_x, icon_y1, icon_size)
        page.set_fill_rgb(0.10, 0.22, 0.46)
        page.draw_text_mm(
            ORIENTATION_LABELS[orientation],
            icon_x + icon_size + 2.2,
            icon_y1 + icon_size * 0.62,
            max(7.4, min(9.8, icon_size * 0.52)),
            bold=True,
            max_width_mm=max(8.0, left_w - icon_size - 2.5),
        )

        if is_fragile:
            icon_y2 = icon_y1 + icon_size + 4.5
            _draw_fragile_icon(page, icon_x, icon_y2, icon_size)
            page.set_fill_rgb(0.76, 0.10, 0.10)
            page.draw_text_mm(
                "易碎轻放",
                icon_x + icon_size + 2.2,
                icon_y2 + icon_size * 0.62,
                max(7.4, min(9.8, icon_size * 0.52)),
                bold=True,
                max_width_mm=max(8.0, left_w - icon_size - 2.5),
            )

        # Footer strip with light-version PackStudio brand logo
        ftr_y = iy + ih - ftr_h
        page.set_fill_rgb(*BRAND_PAPER_RGB)
        page.fill_rect_mm(ix + 0.2, ftr_y, iw - 0.4, ftr_h - 0.2)
        page.set_stroke_rgb(*BRAND_BORDER_RGB)
        page.set_line_width_mm(0.20)
        page.stroke_line_mm(ix + 0.2, ftr_y, ix + iw - 0.2, ftr_y)

        logo_s = max(4.2, min(ftr_h - 1.8, 6.2))
        logo_x = ix + 2.2
        logo_y = ftr_y + (ftr_h - logo_s) * 0.5
        draw_brand_logo_light_mm(page, logo_x, logo_y, logo_s)

        page.set_fill_rgb(*BRAND_MUTED_BLUEGRAY_RGB)
        page.draw_text_mm(
            "PackStudio 包装单元标签 · 单位 mm",
            logo_x + logo_s + 1.6,
            ftr_y + ftr_h * 0.68,
            6.5,
            max_width_mm=iw * 0.58,
        )
        page.draw_text_mm(
            generated_date,
            ix + iw - 2.5,
            ftr_y + ftr_h * 0.68,
            6.5,
            align="right",
            max_width_mm=iw * 0.28,
        )
    else:
        # ------------------------------------------------------------------
        # LANDSCAPE / COMPACT LAYOUT (e.g. A4 95x66, 95x87, 95x53; Thermal 100x70, 80x60, 70x50)
        # ------------------------------------------------------------------
        hdr_h = max(6.8, min(10.5, ih * 0.17))
        ftr_h = max(10.5, min(16.5, ih * 0.25))
        body_y = iy + hdr_h + 1.4
        body_h = max(14.0, ih - hdr_h - ftr_h - 2.4)

        # Top header bar (Warm Charcoal)
        page.set_fill_rgb(*BRAND_CHARCOAL_RGB)
        page.fill_rect_mm(ix, iy, iw, hdr_h)

        hdr_fs = max(6.8, min(9.8, hdr_h * 0.78))
        page.set_fill_rgb(*BRAND_PAPER_RGB)
        page.draw_text_mm(
            f"编号：{task_code}  v{version_no}",
            ix + 2.2,
            iy + hdr_h * 0.72,
            hdr_fs,
            bold=True,
            max_width_mm=iw * 0.66,
        )

        # Right box-type pill in header
        badge_w = min(iw * 0.29, 25.0)
        badge_h = hdr_h - 2.0
        bx = ix + iw - badge_w - 1.4
        by = iy + 1.0
        if is_over_limit:
            page.set_fill_rgb(*BRAND_CINNABAR_RGB)
        else:
            page.set_fill_rgb(*BRAND_PAPER_RGB)
        page.fill_rect_mm(bx, by, badge_w, badge_h)
        page.set_fill_rgb(1.0, 1.0, 1.0) if is_over_limit else page.set_fill_rgb(*BRAND_CHARCOAL_RGB)
        page.draw_text_mm(
            box_badge,
            bx + badge_w * 0.5,
            by + badge_h * 0.64,
            max(6.2, hdr_fs * 0.80),
            align="center",
            bold=True,
            max_width_mm=badge_w - 1.2,
        )

        # Right QR block inside middle body
        qr_caption_h = 3.6
        qr_size = min(iw * 0.34, body_h - qr_caption_h - 0.6, 30.0)
        qr_size = max(12.0, qr_size)
        qr_x = ix + iw - qr_size - 2.0
        qr_y = body_y + max(0.0, (body_h - qr_size - qr_caption_h) * 0.5)
        qr_modules = _draw_qr_vector(page, task_code, qr_x, qr_y, qr_size)

        page.set_fill_rgb(0.14, 0.18, 0.26)
        page.draw_text_mm(
            task_code,
            qr_x + qr_size * 0.5,
            qr_y + qr_size + 2.8,
            max(5.4, min(7.0, qr_size * 0.26)),
            align="center",
            bold=True,
            max_width_mm=qr_size + 2.4,
        )

        # Left info column inside middle body
        left_x = ix + 2.2
        left_w = max(24.0, qr_x - left_x - 2.0)

        name_fs = max(7.8, min(11.4, body_h * 0.26))
        max_name_lines = 2 if body_h >= 24.0 else 1
        name_lines = _wrap_text_lines(artifact_name, name_fs, left_w, max_lines=max_name_lines, bold=True)
        name_step = name_fs * 0.44
        cur_y = body_y + 0.6
        page.set_fill_rgb(0.06, 0.09, 0.15)
        for idx, line in enumerate(name_lines):
            page.draw_text_mm(
                line,
                left_x,
                cur_y + name_step * (idx + 0.85),
                name_fs,
                bold=True,
                max_width_mm=left_w,
            )
        cur_y += name_step * max(1, len(name_lines)) + 1.2

        info_fs = max(6.0, min(8.2, body_h * 0.19))
        info_step = max(3.6, min(5.4, (body_y + body_h - cur_y) / 3.0))

        # Optional artifact type / level line when height permits
        if body_h >= 22.0 and (artifact_type or pkg_level):
            sub_meta = " · ".join(p for p in (artifact_type, pkg_level) if p)
            page.set_fill_rgb(0.36, 0.42, 0.52)
            page.draw_text_mm(sub_meta, left_x, cur_y + info_step * 0.65, max(5.6, info_fs * 0.88), max_width_mm=left_w)
            cur_y += info_step * 0.92

        # Outer dimensions line (highlighted)
        page.set_fill_rgb(0.08, 0.14, 0.26)
        page.draw_text_mm(dims_text, left_x, cur_y + info_step * 0.72, info_fs, bold=True, max_width_mm=left_w)
        cur_y += info_step

        # Weight (+ lid/base when space permits)
        weight_line = f"重量：{weight_text}"
        if lid_h is not None and base_h is not None and left_w >= 50.0:
            weight_line += f"  |  盖/身：{float(lid_h):.0f}/{float(base_h):.0f} mm"
        page.set_fill_rgb(0.76, 0.10, 0.10) if is_over_limit else page.set_fill_rgb(0.18, 0.24, 0.34)
        page.draw_text_mm(
            weight_line,
            left_x,
            min(cur_y + info_step * 0.72, body_y + body_h - 0.6),
            info_fs,
            bold=is_over_limit,
            max_width_mm=left_w,
        )

        # Bottom handling strip (Xuan paper tint + light-version brand logo)
        ftr_y = iy + ih - ftr_h
        page.set_fill_rgb(*BRAND_PAPER_RGB)
        page.fill_rect_mm(ix + 0.2, ftr_y, iw - 0.4, ftr_h - 0.2)
        page.set_stroke_rgb(*BRAND_BORDER_RGB)
        page.set_line_width_mm(0.20)
        page.stroke_line_mm(ix, ftr_y, ix + iw, ftr_y)

        icon_s = max(6.8, min(11.5, ftr_h - 2.6))
        icon_y = ftr_y + (ftr_h - icon_s) * 0.5
        lbl_fs = max(6.2, min(8.2, icon_s * 0.72))

        # Orientation icon + label
        cur_fx = ix + 2.2
        _draw_orientation_icon(page, orientation, cur_fx, icon_y, icon_s)
        cur_fx += icon_s + 1.5
        ori_txt = ORIENTATION_LABELS[orientation] if iw >= 78.0 else ORIENTATION_SHORT[orientation]
        page.set_fill_rgb(*BRAND_CHARCOAL_RGB)
        ori_w = page.draw_text_mm(
            ori_txt,
            cur_fx,
            icon_y + icon_s * 0.70,
            lbl_fs,
            bold=True,
            max_width_mm=iw * 0.24,
        )
        cur_fx += ori_w + 2.8

        # Fragile icon + label
        if is_fragile:
            _draw_fragile_icon(page, cur_fx, icon_y, icon_s)
            cur_fx += icon_s + 1.5
            page.set_fill_rgb(*BRAND_CINNABAR_RGB)
            frag_txt = "易碎轻放" if iw >= 76.0 else "易碎"
            frag_w = page.draw_text_mm(
                frag_txt,
                cur_fx,
                icon_y + icon_s * 0.70,
                lbl_fs,
                bold=True,
                max_width_mm=iw * 0.24,
            )
            cur_fx += frag_w + 2.0

        # Right-aligned light-version PackStudio brand logo + wordmark/unit tag
        rem_w = (ix + iw - 1.8) - cur_fx
        logo_s = max(5.2, min(ftr_h - 2.8, 7.2))
        if rem_w >= logo_s + 1.0:
            logo_y = ftr_y + (ftr_h - logo_s) * 0.5
            if rem_w >= logo_s + 13.0:
                page.set_fill_rgb(*BRAND_MUTED_BLUEGRAY_RGB)
                tag_txt = "PackStudio · mm" if rem_w >= logo_s + 24.0 else "mm"
                tag_w = page.draw_text_mm(
                    tag_txt,
                    ix + iw - 2.0,
                    icon_y + icon_s * 0.70,
                    max(5.4, lbl_fs * 0.78),
                    align="right",
                    max_width_mm=rem_w - logo_s - 2.2,
                )
                logo_x = max(cur_fx + 0.6, (ix + iw - 2.0) - tag_w - logo_s - 1.4)
                draw_brand_logo_light_mm(page, logo_x, logo_y, logo_s)
            else:
                logo_x = (ix + iw - 1.8) - logo_s
                draw_brand_logo_light_mm(page, logo_x, logo_y, logo_s)

    page.pop_clip()
    return {
        "task_code": task_code,
        "artifact_name": artifact_name,
        "qr_module_count": qr_modules,
        "orientation": orientation,
        "fragile": is_fragile,
    }


def generate_labels_pdf(
    output_path: str,
    items: Sequence[Mapping[str, Any]],
    layout_mode: str = "a4_grid",
    a4_preset: str = "a4_2x4",
    thermal_width_mm: float = 100.0,
    thermal_height_mm: float = 70.0,
    copies_per_task: int = 1,
    show_cut_guides: bool = True,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Generate a multi-page Packaging Unit Label PDF (strictly in mm).

    Args:
        output_path: Target ``.pdf`` path.
        items: Sequence of task/unit label dicts (task_code, artifact_name, weight_g,
               unit_outer_length_mm/width_mm/height_mm, box_type, label_orientation, label_fragile, ...).
        layout_mode: ``"a4_grid"`` (A4 multi-up) or ``"thermal_single"`` (1 thermal label per page).
        a4_preset: One of ``"a4_2x4"``, ``"a4_2x3"``, ``"a4_2x5"`` when ``layout_mode == "a4_grid"``.
        thermal_width_mm: Custom thermal page width in mm (50..210).
        thermal_height_mm: Custom thermal page height in mm (35..297).
        copies_per_task: Number of identical labels per task (1..20).
        show_cut_guides: Draw subtle dashed cut borders around A4 multi-up cells.
        generated_at: Optional timestamp string for footer / deterministic testing.
    """
    out_path = _normalize_pdf_output_path(output_path)

    raw_items = list(items or [])
    if not raw_items:
        raise ValueError("请至少选择一个任务后再导出包装单元标签 PDF。")

    try:
        copies = int(copies_per_task)
    except (TypeError, ValueError) as exc:
        raise ValueError("每项打印份数必须为整数。") from exc
    if copies < 1 or copies > 20:
        raise ValueError("每项打印份数必须在 1–20 之间。")

    expanded_items: list[Mapping[str, Any]] = []
    for item in raw_items:
        for _ in range(copies):
            expanded_items.append(item)

    mode = str(layout_mode or "a4_grid").strip()
    if mode not in ("a4_grid", "thermal_single"):
        raise ValueError(f"不支持的标签版式模式：{mode!r}（仅支持 a4_grid / thermal_single）。")

    safe_date = (
        datetime.now().strftime("%Y-%m-%d")
        if not generated_at or not str(generated_at).strip()
        else str(generated_at).strip()[:10]
    )

    doc = _MultiPagePdfDocumentMm()
    rendered_records: list[dict[str, Any]] = []

    if mode == "a4_grid":
        preset_key = str(a4_preset or "a4_2x4").strip()
        if preset_key not in A4_GRID_PRESETS:
            raise ValueError(
                f"不支持的 A4 拼版预设：{preset_key!r}（支持：{', '.join(A4_GRID_PRESETS.keys())}）。"
            )
        preset = A4_GRID_PRESETS[preset_key]
        cols = int(preset["cols"])
        rows = int(preset["rows"])
        per_page = cols * rows
        mx = float(preset["margin_x_mm"])
        my = float(preset["margin_y_mm"])
        gx = float(preset["gap_x_mm"])
        gy = float(preset["gap_y_mm"])

        page_w = A4_WIDTH_MM
        page_h = A4_HEIGHT_MM
        label_w = round((page_w - 2.0 * mx - (cols - 1) * gx) / float(cols), 2)
        label_h = round((page_h - 2.0 * my - (rows - 1) * gy) / float(rows), 2)

        total_pages = int(math.ceil(len(expanded_items) / float(per_page)))
        for p_idx in range(total_pages):
            page = doc.add_page(page_w, page_h)
            page.set_fill_rgb(1.0, 1.0, 1.0)
            page.fill_rect_mm(0.0, 0.0, page_w, page_h)

            # Subtle top/bottom sheet header/footer outside the label grid
            page.set_fill_rgb(0.42, 0.48, 0.58)
            page.draw_text_mm(
                f"PackStudio 包装单元标签（{preset['label']}） · 100% 实际尺寸打印 · 单位 mm",
                mx,
                my - 2.8,
                6.5,
                max_width_mm=page_w - 2.0 * mx - 24.0,
            )
            page.draw_text_mm(
                f"第 {p_idx + 1} / {total_pages} 页",
                page_w - mx,
                my - 2.8,
                6.5,
                align="right",
            )

            chunk = expanded_items[p_idx * per_page : (p_idx + 1) * per_page]
            for slot_idx, item in enumerate(chunk):
                r_idx = slot_idx // cols
                c_idx = slot_idx % cols
                lx = mx + c_idx * (label_w + gx)
                ly = my + r_idx * (label_h + gy)
                rec = _draw_single_label(
                    page=page,
                    item=item,
                    x_mm=lx,
                    y_top_mm=ly,
                    w_mm=label_w,
                    h_mm=label_h,
                    show_cut_guide=bool(show_cut_guides),
                    generated_date=safe_date,
                )
                rendered_records.append(rec)
    else:
        try:
            tw = round(float(thermal_width_mm), 2)
            th = round(float(thermal_height_mm), 2)
        except (TypeError, ValueError) as exc:
            raise ValueError("热敏标签宽高（mm）必须为有效数字。") from exc
        if not (math.isfinite(tw) and 50.0 <= tw <= 210.0):
            raise ValueError("热敏标签宽度必须在 50.0–210.0 mm 之间。")
        if not (math.isfinite(th) and 35.0 <= th <= 297.0):
            raise ValueError("热敏标签高度必须在 35.0–297.0 mm 之间。")

        page_w = tw
        page_h = th
        label_w = tw
        label_h = th

        for item in expanded_items:
            page = doc.add_page(page_w, page_h)
            page.set_fill_rgb(1.0, 1.0, 1.0)
            page.fill_rect_mm(0.0, 0.0, page_w, page_h)
            rec = _draw_single_label(
                page=page,
                item=item,
                x_mm=0.0,
                y_top_mm=0.0,
                w_mm=label_w,
                h_mm=label_h,
                show_cut_guide=False,
                generated_date=safe_date,
            )
            rendered_records.append(rec)

    pdf_bytes = doc.to_pdf_bytes()
    out_path.write_bytes(pdf_bytes)

    return {
        "file_path": str(out_path.resolve()),
        "unit": "mm",
        "layout_mode": mode,
        "a4_preset": a4_preset if mode == "a4_grid" else None,
        "page_width_mm": page_w,
        "page_height_mm": page_h,
        "label_width_mm": label_w,
        "label_height_mm": label_h,
        "page_count": len(doc.pages),
        "task_count": len(raw_items),
        "copies_per_task": copies,
        "label_count": len(rendered_records),
        "file_size_bytes": len(pdf_bytes),
        "max_overflow_mm": round(doc.max_overflow_mm, 4),
        "overflow_detected": doc.max_overflow_mm > 0.25,
        "qr_payloads": [r["task_code"] for r in rendered_records],
        "embedded_fonts": list(doc.embedded_font_names),
        "generated_at": safe_date,
    }
