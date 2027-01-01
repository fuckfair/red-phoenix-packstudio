"""Single-page A4 Job Sheet PDF generator for PackStudio (strictly in millimetres).

Every job sheet is strictly ONE A4 portrait page (210 x 297 mm) containing:
1. Header with task code, project name, timestamp, warnings, and vector Task QR Code
2. Sample photo (embedded JPEG XObject via OpenCV, aspect-ratio preserved)
3. Vector contour diagram (base + offset) with key mm dimensions
4. Clearance & nesting parameters (mm)
5. Equipment profile summary (name, type, model, bed size, max thickness, kerf, output format, warnings)
6. Material BOM table
7. Layer schedule table (mm)
8. Trial-fit inspection checklist with vector checkboxes and sign-off line

Zero external PDF dependencies beyond existing numpy + opencv-python-headless.
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import cv2
import numpy as np

from .box_calc import extract_box_summary_for_display
from .brand_logo import (
    BRAND_BORDER_RGB,
    BRAND_CHARCOAL_RGB,
    BRAND_CINNABAR_RGB,
    BRAND_MUTED_BLUEGRAY_RGB,
    BRAND_PAPER_RGB,
    draw_brand_logo_light_mm,
)
from .calibration import (
    _mm_to_pt,
    _normalize_pdf_output_path,
)
from .dxf_export import MATERIAL_UNFINALIZED_TAG, _is_material_unfinalized, _material_status_label
from .layers import support_block_to_polyline_mm
from .mesh_slice import extract_slicing_warning_summary
from .nesting import evaluate_process_warnings
from .no_pressure import (
    layer_plan_is_scan_slice,
    no_pressure_zone_to_polyline_mm,
    normalize_no_pressure_zones,
)
from .pdf_fonts import (
    EmbeddedPdfFont,
    build_embedded_cjk_subset,
    build_pdf_font_objects,
    measure_text_width_pt,
)
from .qrcode_gen import generate_qr_matrix

PAGE_WIDTH_MM = 210.0
PAGE_HEIGHT_MM = 297.0

MATERIAL_TYPE_LABELS = {
    "surface": "表面",
    "cushion": "缓冲",
    "barrier": "阻隔",
    "case": "箱体",
}

EQUIPMENT_TYPE_LABELS = {
    "oscillating_knife": "振动刀",
    "cnc_mill": "数控铣",
    "laser": "激光",
    "outsource": "外协",
}

EQUIPMENT_OUTPUT_LABELS = {
    "dxf": "DXF 输出",
    "outsource_zip": "导出外协包 (ZIP)",
    "none": "仅建档案（不生成刀路）",
}

STATUS_LABELS = {
    "active": "在用",
    "draft": "占位/未定版",
    "retired": "停用",
}

SCALE_SOURCE_LABELS = {
    "auto_profile": "自动剖面",
    "manual": "手动",
    "default": "默认",
    "scan_slice": "扫描切片",
}

SUPPORT_SHAPE_LABELS = {
    "rect": "矩形",
    "circle": "圆形",
    "polygon": "多边形",
}


class _RichPdfCanvasMm:
    """Exact-mm PDF 1.4 single-page vector + JPEG canvas with embedded TrueType CJK subsets."""

    def __init__(self, page_width_mm: float = PAGE_WIDTH_MM, page_height_mm: float = PAGE_HEIGHT_MM) -> None:
        self.page_width_mm = float(page_width_mm)
        self.page_height_mm = float(page_height_mm)
        self.ops: list[str | tuple[str, str, str, float, float, float]] = []
        self.used_chars: dict[str, set[str]] = {"F1": set(), "F2": set()}
        self.embedded_font_names: list[str] = []
        # List of (resource_name, jpeg_bytes, px_width, px_height)
        self.images: list[tuple[str, bytes, int, int]] = []

    def _x(self, x_mm: float) -> float:
        return _mm_to_pt(x_mm)

    def _y_top(self, y_top_mm: float) -> float:
        return _mm_to_pt(self.page_height_mm - y_top_mm)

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
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        self.ops.append(
            f"{x_pt:.4f} {y_bottom_pt:.4f} {_mm_to_pt(w_mm):.4f} {_mm_to_pt(h_mm):.4f} re f"
        )

    def stroke_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        self.ops.append(
            f"{x_pt:.4f} {y_bottom_pt:.4f} {_mm_to_pt(w_mm):.4f} {_mm_to_pt(h_mm):.4f} re S"
        )

    def fill_stroke_rect_mm(self, x_mm: float, y_top_mm: float, w_mm: float, h_mm: float) -> None:
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        self.ops.append(
            f"{x_pt:.4f} {y_bottom_pt:.4f} {_mm_to_pt(w_mm):.4f} {_mm_to_pt(h_mm):.4f} re B"
        )

    def stroke_line_mm(self, x1_mm: float, y1_top_mm: float, x2_mm: float, y2_top_mm: float) -> None:
        self.ops.append(
            f"{self._x(x1_mm):.4f} {self._y_top(y1_top_mm):.4f} m "
            f"{self._x(x2_mm):.4f} {self._y_top(y2_top_mm):.4f} l S"
        )

    def stroke_polyline_mm(self, points_top_mm: Sequence[tuple[float, float]], closed: bool = True) -> None:
        if len(points_top_mm) < 2:
            return
        parts = [f"{self._x(points_top_mm[0][0]):.4f} {self._y_top(points_top_mm[0][1]):.4f} m"]
        for x_mm, y_mm in points_top_mm[1:]:
            parts.append(f"{self._x(x_mm):.4f} {self._y_top(y_mm):.4f} l")
        parts.append("h S" if closed else "S")
        self.ops.append(" ".join(parts))

    def draw_jpeg_mm(
        self,
        jpeg_bytes: bytes,
        px_width: int,
        px_height: int,
        x_mm: float,
        y_top_mm: float,
        w_mm: float,
        h_mm: float,
    ) -> None:
        res_name = f"Im{len(self.images) + 1}"
        self.images.append((res_name, jpeg_bytes, int(px_width), int(px_height)))
        x_pt = self._x(x_mm)
        y_bottom_pt = self._y_top(y_top_mm + h_mm)
        w_pt = _mm_to_pt(w_mm)
        h_pt = _mm_to_pt(h_mm)
        self.ops.append(
            f"q {w_pt:.4f} 0 0 {h_pt:.4f} {x_pt:.4f} {y_bottom_pt:.4f} cm /{res_name} Do Q"
        )

    def draw_text_mm(
        self,
        text: str,
        x_mm: float,
        y_baseline_top_mm: float,
        font_size_pt: float,
        align: str = "left",
        bold_ascii: bool = False,
        max_width_mm: float | None = None,
    ) -> None:
        """Draw Unicode text using embedded TrueType CJK subset (/F1 regular, /F2 bold)."""
        cleaned = " ".join(str(text).replace("\r", " ").replace("\n", " ").split())
        if not cleaned:
            return

        is_bold = bool(bold_ascii)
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

        # Subset only the fonts actually used in this document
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

        # Object numbering:
        # 1 Catalog, 2 Pages, 3 Page, 4 Page Contents, 5.. Embedded Fonts, then Image XObjects
        next_obj_id = 5
        font_res_entries: list[str] = []
        font_objs: list[bytes] = []
        for font_key, ef in embedded_fonts.items():
            type0_id, f_objs, next_obj_id = build_pdf_font_objects(ef, next_obj_id)
            font_res_entries.append(f"/{font_key} {type0_id} 0 R")
            font_objs.extend(f_objs)

        xobj_entries: list[str] = []
        image_objs: list[bytes] = []
        for res_name, jpeg_bytes, px_w, px_h in self.images:
            obj_id = next_obj_id
            next_obj_id += 1
            xobj_entries.append(f"/{res_name} {obj_id} 0 R")
            header = (
                f"{obj_id} 0 obj\n"
                f"<< /Type /XObject /Subtype /Image /Width {px_w} /Height {px_h} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                f"/Length {len(jpeg_bytes)} >>\nstream\n"
            ).encode("ascii")
            image_objs.append(header + jpeg_bytes + b"\nendstream\nendobj\n")

        font_dict = f"/Font << {' '.join(font_res_entries)} >>"
        xobj_dict = f" /XObject << {' '.join(xobj_entries)} >>" if xobj_entries else ""

        objs: list[bytes] = [
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
            (
                f"3 0 obj\n<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 {page_w_pt:.4f} {page_h_pt:.4f}] "
                f"/Resources << {font_dict}{xobj_dict} >> "
                f"/Contents 4 0 R >>\nendobj\n"
            ).encode("ascii"),
            (
                f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
                + stream_bytes
                + b"endstream\nendobj\n"
            ),
            *font_objs,
            *image_objs,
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


def _load_photo_as_jpeg(photo_path: str | None, max_dim_px: int = 900) -> tuple[bytes, int, int] | None:
    if not photo_path:
        return None
    p = Path(photo_path).expanduser()
    if not p.is_file():
        return None
    data = np.fromfile(str(p), dtype=np.uint8)
    if data.size == 0:
        return None
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        return None

    h, w = img.shape[:2]
    max_side = max(h, w)
    if max_side > max_dim_px:
        ratio = float(max_dim_px) / float(max_side)
        new_w = max(1, int(round(w * ratio)))
        new_h = max(1, int(round(h * ratio)))
        img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]

    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
    if not ok:
        return None
    return buf.tobytes(), int(w), int(h)


def _draw_qr_vector(
    canvas: _RichPdfCanvasMm,
    text: str,
    x_mm: float,
    y_top_mm: float,
    box_size_mm: float,
) -> int:
    """Render a vector QR code inside ``[x_mm, x_mm+box_size_mm] x [y_top_mm, y_top_mm+box_size_mm]``."""
    matrix = generate_qr_matrix(text)
    n = len(matrix)
    quiet_modules = 2
    total_modules = n + 2 * quiet_modules
    cell_mm = box_size_mm / float(total_modules)

    # White quiet-zone background + subtle border
    canvas.set_fill_rgb(1.0, 1.0, 1.0)
    canvas.set_stroke_rgb(0.80, 0.83, 0.88)
    canvas.set_line_width_mm(0.22)
    canvas.fill_stroke_rect_mm(x_mm, y_top_mm, box_size_mm, box_size_mm)

    canvas.set_fill_rgb(0.06, 0.08, 0.12)
    for r in range(n):
        for c in range(n):
            if matrix[r][c]:
                canvas.fill_rect_mm(
                    x_mm + (c + quiet_modules) * cell_mm,
                    y_top_mm + (r + quiet_modules) * cell_mm,
                    cell_mm + 0.015,
                    cell_mm + 0.015,
                )
    return n


def _draw_section_header(
    canvas: _RichPdfCanvasMm,
    title: str,
    x_mm: float,
    y_top_mm: float,
    w_mm: float,
    right_tag: str = "",
) -> None:
    canvas.set_fill_rgb(*BRAND_PAPER_RGB)
    canvas.fill_rect_mm(x_mm, y_top_mm, w_mm, 5.6)
    canvas.set_fill_rgb(*BRAND_CINNABAR_RGB)
    canvas.fill_rect_mm(x_mm, y_top_mm, 1.5, 5.6)
    canvas.set_fill_rgb(*BRAND_CHARCOAL_RGB)
    canvas.draw_text_mm(title, x_mm + 3.2, y_top_mm + 4.1, 8.2, bold_ascii=True, max_width_mm=w_mm - 26.0)
    if right_tag:
        canvas.set_fill_rgb(*BRAND_MUTED_BLUEGRAY_RGB)
        canvas.draw_text_mm(right_tag, x_mm + w_mm - 2.0, y_top_mm + 4.0, 6.8, align="right")


def _extract_poly_pts(raw: Any) -> np.ndarray | None:
    if not raw or len(raw) < 3:
        return None
    pts = np.asarray(raw, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2 or not np.all(np.isfinite(pts)):
        return None
    return pts


def _draw_contour_diagram(
    canvas: _RichPdfCanvasMm,
    x_mm: float,
    y_top_mm: float,
    w_mm: float,
    h_mm: float,
    base_polyline_mm: Any,
    offset_polyline_mm: Any,
    base_bbox: Mapping[str, Any] | None,
    offset_bbox: Mapping[str, Any] | None,
    support_blocks: Sequence[Mapping[str, Any]] | None = None,
    no_pressure_zones: Sequence[Mapping[str, Any]] | None = None,
) -> None:
    """Draw scaled vector base (blue solid), offset (red dashed), support blocks (magenta), and no-pressure zones (amber)."""
    base_pts = _extract_poly_pts(base_polyline_mm)
    off_pts = _extract_poly_pts(offset_polyline_mm)
    support_polys: list[tuple[str, np.ndarray]] = []
    for sb in support_blocks or []:
        if not isinstance(sb, Mapping):
            continue
        try:
            poly = support_block_to_polyline_mm(sb)
            lbl = str(sb.get("label") or "S")
            support_polys.append((lbl, poly))
        except (TypeError, ValueError):
            continue

    np_zone_polys: list[tuple[str, np.ndarray]] = []
    for z_idx, npz in enumerate(no_pressure_zones or [], start=1):
        if not isinstance(npz, Mapping):
            continue
        try:
            poly = no_pressure_zone_to_polyline_mm(npz)
            np_zone_polys.append((f"禁{z_idx}", poly))
        except (TypeError, ValueError):
            continue

    canvas.set_fill_rgb(0.985, 0.99, 0.998)
    canvas.set_stroke_rgb(0.84, 0.87, 0.92)
    canvas.set_line_width_mm(0.22)
    canvas.fill_stroke_rect_mm(x_mm, y_top_mm, w_mm, h_mm)

    ref_pts = off_pts if off_pts is not None else base_pts
    if ref_pts is None:
        canvas.set_fill_rgb(0.50, 0.55, 0.62)
        canvas.draw_text_mm("暂无轮廓几何数据", x_mm + w_mm * 0.5, y_top_mm + h_mm * 0.5, 8.0, align="center")
        return

    stack_list = (
        [p for p in (base_pts, off_pts) if p is not None]
        + [sp for _, sp in support_polys]
        + [zp for _, zp in np_zone_polys]
    )
    all_pts = np.vstack(stack_list)
    min_x = float(np.min(all_pts[:, 0]))
    max_x = float(np.max(all_pts[:, 0]))
    min_y = float(np.min(all_pts[:, 1]))
    max_y = float(np.max(all_pts[:, 1]))
    span_x = max(1e-3, max_x - min_x)
    span_y = max(1e-3, max_y - min_y)

    pad_x = 8.0
    pad_top = 6.2
    pad_bottom = 5.5
    avail_w = max(10.0, w_mm - 2.0 * pad_x)
    avail_h = max(10.0, h_mm - pad_top - pad_bottom)
    scale = min(avail_w / span_x, avail_h / span_y)

    draw_w = span_x * scale
    draw_h = span_y * scale
    ox = x_mm + pad_x + (avail_w - draw_w) * 0.5
    oy = y_top_mm + pad_top + (avail_h - draw_h) * 0.5

    def to_canvas(pts: np.ndarray) -> list[tuple[float, float]]:
        return [
            (ox + (float(p[0]) - min_x) * scale, oy + (float(p[1]) - min_y) * scale)
            for p in pts
        ]

    # Subtle outer bbox dashed reference
    canvas.set_stroke_rgb(0.75, 0.80, 0.88)
    canvas.set_line_width_mm(0.18)
    canvas.set_dash_mm(1.2, 1.0)
    canvas.stroke_rect_mm(ox, oy, draw_w, draw_h)
    canvas.set_dash_mm()

    # Base contour (blue solid)
    if base_pts is not None:
        canvas.set_stroke_rgb(0.12, 0.40, 0.86)
        canvas.set_line_width_mm(0.42)
        canvas.stroke_polyline_mm(to_canvas(base_pts), closed=True)

    # Offset contour (red dashed)
    if off_pts is not None:
        canvas.set_stroke_rgb(0.84, 0.19, 0.19)
        canvas.set_line_width_mm(0.36)
        canvas.set_dash_mm(1.8, 1.1)
        canvas.stroke_polyline_mm(to_canvas(off_pts), closed=True)
        canvas.set_dash_mm()

    # Support block contours (magenta solid)
    if support_polys:
        canvas.set_stroke_rgb(0.75, 0.15, 0.62)
        canvas.set_line_width_mm(0.34)
        for lbl, sp in support_polys:
            c_pts = to_canvas(sp)
            canvas.stroke_polyline_mm(c_pts, closed=True)
            cx_s = sum(p[0] for p in c_pts) / len(c_pts)
            cy_s = sum(p[1] for p in c_pts) / len(c_pts)
            canvas.set_fill_rgb(0.65, 0.10, 0.54)
            canvas.draw_text_mm(lbl, cx_s, cy_s + 1.0, 5.2, align="center", bold_ascii=True)

    # No-pressure zone contours (amber dashed + tag)
    if np_zone_polys:
        canvas.set_stroke_rgb(0.86, 0.36, 0.04)
        canvas.set_line_width_mm(0.38)
        canvas.set_dash_mm(1.3, 0.8)
        for lbl, zp in np_zone_polys:
            c_pts = to_canvas(zp)
            canvas.stroke_polyline_mm(c_pts, closed=True)
            cx_z = sum(p[0] for p in c_pts) / len(c_pts)
            cy_z = sum(p[1] for p in c_pts) / len(c_pts)
            canvas.set_fill_rgb(0.76, 0.28, 0.02)
            canvas.draw_text_mm(lbl, cx_z, cy_z + 1.0, 5.3, align="center", bold_ascii=True)
        canvas.set_dash_mm()

    # Dimension annotations (top width + bottom height)
    dim_box = offset_bbox or base_bbox
    if dim_box:
        dw_val = float(dim_box.get("width_mm", span_x))
        dh_val = float(dim_box.get("height_mm", span_y))
    else:
        dw_val = span_x
        dh_val = span_y

    canvas.set_fill_rgb(0.16, 0.22, 0.32)
    canvas.draw_text_mm(
        f"宽 {dw_val:.2f} mm",
        ox + draw_w * 0.5,
        oy - 1.2,
        6.4,
        align="center",
        bold_ascii=True,
    )
    canvas.draw_text_mm(
        f"高 {dh_val:.2f} mm",
        ox + draw_w * 0.5,
        oy + draw_h + 3.6,
        6.4,
        align="center",
        bold_ascii=True,
    )

    # Mini legend in top-left corner of diagram
    canvas.set_fill_rgb(0.12, 0.40, 0.86)
    canvas.draw_text_mm("— 原始轮廓", x_mm + 2.2, y_top_mm + 3.6, 5.5)
    leg_x = x_mm + 17.5
    if off_pts is not None:
        canvas.set_fill_rgb(0.84, 0.19, 0.19)
        canvas.draw_text_mm("--- 外扩", leg_x, y_top_mm + 3.6, 5.5)
        leg_x += 11.5
    if support_polys:
        canvas.set_fill_rgb(0.75, 0.15, 0.62)
        canvas.draw_text_mm("□ 支撑块", leg_x, y_top_mm + 3.6, 5.5)
        leg_x += 13.0
    if np_zone_polys:
        canvas.set_fill_rgb(0.82, 0.32, 0.04)
        canvas.draw_text_mm("┄ 禁压区", leg_x, y_top_mm + 3.6, 5.5)


def generate_job_sheet_pdf(
    output_path: str,
    task_code: str,
    project_name: str,
    photo_path: str | None = None,
    photo_filename: str | None = None,
    contour_summary: Mapping[str, Any] | None = None,
    material: Mapping[str, Any] | None = None,
    equipment: Mapping[str, Any] | None = None,
    layer_plan: Mapping[str, Any] | None = None,
    nesting_result: Mapping[str, Any] | None = None,
    box_design: Mapping[str, Any] | None = None,
    material_cost: Mapping[str, Any] | None = None,
    orientation_record: Mapping[str, Any] | None = None,
    no_pressure_zones: Sequence[Mapping[str, Any]] | None = None,
    offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
    chord_tolerance_mm: float = 0.1,
    calibration_mode: str = "auto",
    px_per_mm: float | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Generate a single-page A4 workshop Job Sheet PDF (strictly in mm)."""
    out_path = _normalize_pdf_output_path(output_path)

    safe_task = str(task_code).strip() or "PS-0001"
    safe_project = str(project_name).strip() or "未命名取型项目"
    safe_time = (
        datetime.now().strftime("%Y-%m-%d %H:%M")
        if not generated_at or not str(generated_at).strip()
        else str(generated_at).strip()
    )

    # Scan-model route: derive a display contour summary from the first sliced layer
    # when no photo contour exists, so the job sheet still renders contour + dimensions.
    if not contour_summary and layer_plan and (layer_plan.get("layers") or []):
        from .contour import _polygon_area_and_perimeter, compute_obb_mm

        first_layer = (layer_plan.get("layers") or [])[0]
        base_poly = first_layer.get("section_polyline_mm") or first_layer.get("polyline_mm")
        off_poly = first_layer.get("polyline_mm")
        base_bbox = first_layer.get("section_bbox_mm") or first_layer.get("bbox_mm")
        off_bbox = first_layer.get("bbox_mm")

        def _fit_meta(poly: Any, bbox: Any) -> dict[str, Any]:
            pts = _extract_poly_pts(poly)
            if pts is None:
                return {"polyline_mm": poly, "bbox_mm": bbox}
            area, perim = _polygon_area_and_perimeter(pts)
            return {
                "polyline_mm": poly,
                "bbox_mm": bbox,
                "area_mm2": round(area, 3),
                "perimeter_mm": round(perim, 3),
                "obb_mm": compute_obb_mm(pts),
            }

        contour_summary = {
            "base_contour": _fit_meta(base_poly, base_bbox),
            "offset_contour": _fit_meta(off_poly, off_bbox),
            "offset_mm": float((layer_plan or {}).get("default_offset_mm", offset_mm)),
            "tolerance_mm": float((layer_plan or {}).get("tolerance_mm", tolerance_mm)),
            "source": "scan_slice",
        }

    sheet_thickness_mm: float | None = None
    if layer_plan and layer_plan.get("sheet_thickness_mm") is not None:
        sheet_thickness_mm = float(layer_plan["sheet_thickness_mm"])

    warnings = evaluate_process_warnings(
        equipment=equipment,
        material=material,
        sheet_thickness_mm=sheet_thickness_mm,
    )
    # Workshop audit trail for scan-slicing anomalies (empty-layer fallback, 2D convex-hull
    # merge of disconnected regions, and excluded minor-island diagnostics). Smoothly handles
    # legacy layer_plan records without the new fields and ignores legacy policy notes.
    slicing_summary = extract_slicing_warning_summary(layer_plan)
    slicing_pdf_lines: list[str] = []
    if slicing_summary["has_empty_fallback"]:
        e_codes = slicing_summary["empty_fallback_layer_codes"]
        e_sources = slicing_summary["empty_fallback_sources"]
        e_desc = (
            "、".join(f"{c}←{e_sources[c]}" if c in e_sources else c for c in e_codes)
            if e_codes
            else "部分层"
        )
        msg = f"空层沿用邻层（{e_desc}）：该区间无有效截面已沿用相邻层外轮廓，试装时请重点复核贴合度。"
        warnings.append(
            {
                "code": "scan_slice_empty_fallback",
                "level": "warning",
                "title": "扫描切片空层沿用邻层",
                "message": msg,
            }
        )
        slicing_pdf_lines.append(msg)
    if slicing_summary["has_multi_component"]:
        m_codes = slicing_summary["multi_component_layer_codes"]
        m_desc = "、".join(m_codes) if m_codes else "部分层"
        msg = f"分离轮廓合并（{m_desc}）：采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。"
        warnings.append(
            {
                "code": "scan_slice_multi_component_hull",
                "level": "warning",
                "title": "分离轮廓二维凸包合并",
                "message": msg,
            }
        )
        slicing_pdf_lines.append(msg)
    if slicing_summary["has_minor_components"]:
        min_codes = slicing_summary["minor_component_layer_codes"]
        min_total = int(slicing_summary["dropped_minor_component_total"])
        min_desc = "、".join(min_codes) if min_codes else "部分层"
        msg = f"微小分离岛诊断（{min_desc}）：共排除 {min_total} 处微小分离岛（低于主截面阈值，未并入凸包）。"
        warnings.append(
            {
                "code": "scan_slice_minor_components",
                "level": "info",
                "title": "微小分离岛诊断",
                "message": msg,
            }
        )
        slicing_pdf_lines.append(msg)
    has_slicing_warnings = bool(slicing_summary["has_slicing_warnings"])
    has_slicing_notes = bool(slicing_pdf_lines)

    normalized_box = extract_box_summary_for_display(box_design)
    has_box_over_limit = bool(normalized_box and normalized_box.get("over_limit"))
    if normalized_box and normalized_box.get("warnings"):
        for bw in normalized_box["warnings"]:
            if isinstance(bw, Mapping) and bw.get("level") == "danger":
                warnings.append(
                    {
                        "code": str(bw.get("code") or "box_warning"),
                        "level": str(bw.get("level") or "warning"),
                        "title": str(bw.get("title") or "箱体超档警告"),
                        "message": str(bw.get("message") or ""),
                    }
                )
    has_unfinalized = bool(material and _is_material_unfinalized(str(material.get("status") or "")))
    has_laser_epe = any(w["code"] == "laser_epe_warning" for w in warnings)

    # Collect normalized no-pressure zones & effective layer trail (from explicit param or layer_plan)
    raw_layers_for_np = list((layer_plan or {}).get("layers") or [])
    raw_np_input: Sequence[Mapping[str, Any]] = []
    if layer_plan_is_scan_slice(layer_plan if isinstance(layer_plan, Mapping) else None):
        raw_np_input = []
    elif no_pressure_zones:
        raw_np_input = list(no_pressure_zones)
    elif isinstance(layer_plan, Mapping) and layer_plan.get("no_pressure_zones"):
        raw_np_input = list(layer_plan.get("no_pressure_zones") or [])
    else:
        seen_z: dict[str, dict[str, Any]] = {}
        for lyr in raw_layers_for_np:
            if not isinstance(lyr, Mapping):
                continue
            l_idx = int(lyr.get("layer_index", 1) or 1)
            for rec in lyr.get("no_pressure_zones_applied") or []:
                if not isinstance(rec, Mapping):
                    continue
                zid = str(rec.get("zone_id") or rec.get("id") or "")
                if not zid:
                    continue
                if zid not in seen_z:
                    seen_z[zid] = {
                        "id": zid,
                        "name": rec.get("zone_name") or rec.get("name") or "禁压区",
                        "notes": rec.get("notes") or "",
                        "shape": rec.get("shape") or "polygon",
                        "clearance_mm": rec.get("clearance_mm", 5.0),
                        "layer_scope": "specific",
                        "layer_indices": [l_idx],
                        "points_mm": rec.get("points_mm") or [],
                    }
                elif l_idx not in seen_z[zid]["layer_indices"]:
                    seen_z[zid]["layer_indices"].append(l_idx)
        raw_np_input = list(seen_z.values())

    resolved_np_zones = normalize_no_pressure_zones(
        raw_np_input, layer_count=len(raw_layers_for_np) if raw_layers_for_np else None
    )
    np_effective_layer_indices: list[int] = sorted(
        {
            int(idx)
            for z in resolved_np_zones
            for idx in (z.get("effective_layer_indices") or [])
        }
    )
    np_effective_layer_codes = [f"L{idx}" for idx in np_effective_layer_indices]
    has_no_pressure_zones = len(resolved_np_zones) > 0

    canvas = _RichPdfCanvasMm(PAGE_WIDTH_MM, PAGE_HEIGHT_MM)

    # Opaque white background
    canvas.set_fill_rgb(1.0, 1.0, 1.0)
    canvas.fill_rect_mm(0.0, 0.0, PAGE_WIDTH_MM, PAGE_HEIGHT_MM)

    # Outer printable margin frame (subtle)
    margin_l = 10.0
    content_w = PAGE_WIDTH_MM - 2.0 * margin_l  # 190 mm

    # -----------------------------------------------------------------------
    # HEADER (y = 8 .. 34 mm) + TASK QR CODE on top right
    # -----------------------------------------------------------------------
    canvas.set_fill_rgb(*BRAND_PAPER_RGB)
    canvas.set_stroke_rgb(*BRAND_BORDER_RGB)
    canvas.set_line_width_mm(0.28)
    canvas.fill_stroke_rect_mm(margin_l, 8.0, content_w, 27.0)

    # Top brand accent rule (Cinnabar Red)
    canvas.set_fill_rgb(*BRAND_CINNABAR_RGB)
    canvas.fill_rect_mm(margin_l, 8.0, content_w, 0.9)

    # Light-version PackStudio vector brand logo
    draw_brand_logo_light_mm(canvas, margin_l + 2.8, 10.2, 10.2)

    # Main title
    canvas.set_fill_rgb(*BRAND_CHARCOAL_RGB)
    canvas.draw_text_mm(
        "PackStudio 包装生产作业单",
        margin_l + 15.0,
        15.2,
        12.5,
        bold_ascii=True,
    )
    canvas.set_fill_rgb(*BRAND_MUTED_BLUEGRAY_RGB)
    canvas.draw_text_mm(
        "文物随型包装 · 排版与试装验收单（一页一任务 · 单位：mm）",
        margin_l + 15.0,
        19.6,
        7.2,
    )

    # Task meta line
    canvas.set_fill_rgb(0.10, 0.14, 0.22)
    if calibration_mode == "marker_pads":
        cal_str = "ArUco 独立标记板"
    elif calibration_mode == "auto":
        cal_str = "ArUco 整板标定"
    else:
        cal_str = "手动两点标定"
    px_str = f"{float(px_per_mm):.3f} px/mm" if px_per_mm is not None else "—"
    canvas.draw_text_mm(
        f"任务编号：{safe_task}    |    项目名称：{safe_project}",
        margin_l + 3.0,
        25.4,
        8.2,
        bold_ascii=True,
        max_width_mm=152.0,
    )
    canvas.set_fill_rgb(0.30, 0.36, 0.46)
    canvas.draw_text_mm(
        f"制单时间：{safe_time}    |    标定方式：{cal_str}（{px_str}）",
        margin_l + 3.0,
        29.8,
        7.0,
        max_width_mm=152.0,
    )

    # Warning badges in header if present
    badge_x = margin_l + 3.0
    if has_unfinalized:
        canvas.set_fill_rgb(0.99, 0.93, 0.82)
        canvas.set_stroke_rgb(0.84, 0.52, 0.12)
        canvas.set_line_width_mm(0.22)
        canvas.fill_stroke_rect_mm(badge_x, 30.8, 25.0, 3.6)
        canvas.set_fill_rgb(0.68, 0.32, 0.04)
        canvas.draw_text_mm(f"【{MATERIAL_UNFINALIZED_TAG}】", badge_x + 12.5, 33.4, 6.4, align="center")
        badge_x += 27.0

    if has_laser_epe:
        canvas.set_fill_rgb(0.99, 0.88, 0.88)
        canvas.set_stroke_rgb(0.82, 0.18, 0.18)
        canvas.set_line_width_mm(0.22)
        canvas.fill_stroke_rect_mm(badge_x, 30.8, 44.0, 3.6)
        canvas.set_fill_rgb(0.75, 0.10, 0.10)
        canvas.draw_text_mm("【警告：激光切割 EPE 风险】", badge_x + 22.0, 33.4, 6.4, align="center")
        badge_x += 46.0

    if has_box_over_limit:
        canvas.set_fill_rgb(0.99, 0.88, 0.88)
        canvas.set_stroke_rgb(0.82, 0.18, 0.18)
        canvas.set_line_width_mm(0.22)
        canvas.fill_stroke_rect_mm(badge_x, 30.8, 46.0, 3.6)
        canvas.set_fill_rgb(0.75, 0.10, 0.10)
        canvas.draw_text_mm("【超档警告：>500kg 需专项箱】", badge_x + 23.0, 33.4, 6.3, align="center")
        badge_x += 48.0

    if has_slicing_warnings and badge_x + 36.0 <= margin_l + content_w - 28.0:
        canvas.set_fill_rgb(0.99, 0.93, 0.82)
        canvas.set_stroke_rgb(0.84, 0.52, 0.12)
        canvas.set_line_width_mm(0.22)
        canvas.fill_stroke_rect_mm(badge_x, 30.8, 36.0, 3.6)
        canvas.set_fill_rgb(0.68, 0.32, 0.04)
        canvas.draw_text_mm("【切片告警：复核贴合】", badge_x + 18.0, 33.4, 6.3, align="center")
        badge_x += 38.0

    if has_no_pressure_zones and badge_x + 42.0 <= margin_l + content_w - 28.0:
        canvas.set_fill_rgb(1.0, 0.94, 0.86)
        canvas.set_stroke_rgb(0.86, 0.38, 0.06)
        canvas.set_line_width_mm(0.22)
        canvas.fill_stroke_rect_mm(badge_x, 30.8, 42.0, 3.6)
        canvas.set_fill_rgb(0.74, 0.28, 0.02)
        eff_cnt_lbl = len(np_effective_layer_codes) if np_effective_layer_codes else len(raw_layers_for_np)
        canvas.draw_text_mm(
            f"【禁压区避让：{len(resolved_np_zones)}处/{eff_cnt_lbl}层】",
            badge_x + 21.0,
            33.4,
            6.2,
            align="center",
        )
        badge_x += 44.0

    # Vector Task QR Code (top right of header)
    qr_box_size = 20.5
    qr_x = margin_l + content_w - qr_box_size - 3.5
    qr_y = 9.3
    qr_modules = _draw_qr_vector(canvas, safe_task, qr_x, qr_y, qr_box_size)
    canvas.set_fill_rgb(0.14, 0.18, 0.26)
    canvas.draw_text_mm(
        safe_task,
        qr_x + qr_box_size * 0.5,
        qr_y + qr_box_size + 3.4,
        6.5,
        align="center",
        bold_ascii=True,
        max_width_mm=qr_box_size + 4.0,
    )

    # Collect all support blocks across layers sorted by assembly_order
    all_support_entries: list[dict[str, Any]] = []
    for lyr in (layer_plan or {}).get("layers") or []:
        if not isinstance(lyr, Mapping):
            continue
        l_idx = int(lyr.get("layer_index", 1) or 1)
        l_code = str(lyr.get("layer_code") or f"L{l_idx}")
        for sb in lyr.get("support_blocks") or []:
            if not isinstance(sb, Mapping):
                continue
            entry = dict(sb)
            entry["_layer_index"] = l_idx
            entry["_layer_code"] = l_code
            all_support_entries.append(entry)
    all_support_entries.sort(
        key=lambda item: (
            int(item.get("assembly_order", 1) or 1),
            int(item.get("_layer_index", 1) or 1),
            str(item.get("label") or ""),
        )
    )

    # -----------------------------------------------------------------------
    # ROW 1 (y = 36.5 .. 90.0 mm): Sample Photo (Left) + Contour & Key Dimensions (Right)
    # -----------------------------------------------------------------------
    col_gap = 4.0
    col_w = (content_w - col_gap) * 0.5  # 93 mm each
    left_x = margin_l
    right_x = margin_l + col_w + col_gap
    row1_y = 36.5
    row1_h = 53.5

    # Left card: Sample Photo
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(left_x, row1_y, col_w, row1_h)
    _draw_section_header(canvas, "一、样品照片", left_x, row1_y, col_w, right_tag=photo_filename or "")

    photo_frame_x = left_x + 2.5
    photo_frame_y = row1_y + 6.8
    photo_frame_w = col_w - 5.0
    photo_frame_h = row1_h - 11.8

    loaded_photo = _load_photo_as_jpeg(photo_path)
    has_embedded_photo = False
    if loaded_photo is not None:
        jpeg_bytes, img_w, img_h = loaded_photo
        aspect = float(img_w) / float(max(1, img_h))
        box_aspect = photo_frame_w / photo_frame_h
        if aspect >= box_aspect:
            draw_w = photo_frame_w
            draw_h = photo_frame_w / aspect
        else:
            draw_h = photo_frame_h
            draw_w = photo_frame_h * aspect
        dx = photo_frame_x + (photo_frame_w - draw_w) * 0.5
        dy = photo_frame_y + (photo_frame_h - draw_h) * 0.5

        canvas.set_fill_rgb(0.96, 0.97, 0.98)
        canvas.fill_rect_mm(photo_frame_x, photo_frame_y, photo_frame_w, photo_frame_h)
        canvas.draw_jpeg_mm(jpeg_bytes, img_w, img_h, dx, dy, draw_w, draw_h)
        canvas.set_stroke_rgb(0.82, 0.85, 0.90)
        canvas.set_line_width_mm(0.2)
        canvas.stroke_rect_mm(photo_frame_x, photo_frame_y, photo_frame_w, photo_frame_h)
        canvas.set_fill_rgb(0.38, 0.44, 0.52)
        caption = f"文件：{photo_filename or Path(photo_path or '').name}（{img_w}×{img_h} px）"
        canvas.draw_text_mm(caption, left_x + 2.5, row1_y + row1_h - 1.6, 6.0, max_width_mm=col_w - 5.0)
        has_embedded_photo = True
    else:
        canvas.set_fill_rgb(0.97, 0.98, 0.99)
        canvas.set_stroke_rgb(0.84, 0.87, 0.92)
        canvas.set_dash_mm(1.5, 1.2)
        canvas.fill_stroke_rect_mm(photo_frame_x, photo_frame_y, photo_frame_w, photo_frame_h)
        canvas.set_dash_mm()
        canvas.set_fill_rgb(0.50, 0.56, 0.64)
        canvas.draw_text_mm(
            "未附样品照片（导入照片后自动嵌入）",
            photo_frame_x + photo_frame_w * 0.5,
            photo_frame_y + photo_frame_h * 0.5,
            7.2,
            align="center",
        )

    # Right card: Vector Contour Diagram & Key Dimensions
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(right_x, row1_y, col_w, row1_h)
    _draw_section_header(canvas, "二、轮廓图与关键尺寸（mm）", right_x, row1_y, col_w, right_tag="矢量等比缩放")

    base_c = (contour_summary or {}).get("base_contour") or {}
    off_c = (contour_summary or {}).get("offset_contour") or None
    base_bbox = base_c.get("bbox_mm")
    off_bbox = (off_c or {}).get("bbox_mm")

    _draw_contour_diagram(
        canvas=canvas,
        x_mm=right_x + 2.5,
        y_top_mm=row1_y + 6.6,
        w_mm=col_w - 5.0,
        h_mm=29.0,
        base_polyline_mm=base_c.get("polyline_mm"),
        offset_polyline_mm=(off_c or {}).get("polyline_mm"),
        base_bbox=base_bbox,
        offset_bbox=off_bbox,
        support_blocks=all_support_entries,
        no_pressure_zones=resolved_np_zones,
    )

    # Key dimension grid under contour diagram
    dim_y0 = row1_y + 39.2
    orig_w = float((base_bbox or {}).get("width_mm", 0.0))
    orig_h = float((base_bbox or {}).get("height_mm", 0.0))
    out_w = float((off_bbox or base_bbox or {}).get("width_mm", 0.0))
    out_h = float((off_bbox or base_bbox or {}).get("height_mm", 0.0))
    obb = base_c.get("obb_mm") or {}
    obb_l = float(obb.get("length_mm", 0.0))
    obb_w = float(obb.get("width_mm", 0.0))
    area_mm2 = float(base_c.get("area_mm2", 0.0))
    perim_mm = float(base_c.get("perimeter_mm", 0.0))
    art_h_mm = float((layer_plan or {}).get("artifact_height_mm", 0.0))

    dim_lines = [
        (f"原始包围盒：{orig_w:.2f} × {orig_h:.2f} mm", f"外扩包围盒：{out_w:.2f} × {out_h:.2f} mm"),
        (f"最小外接矩形：{obb_l:.2f} × {obb_w:.2f} mm", f"器物高度：{art_h_mm:.1f} mm" if art_h_mm > 0 else "器物高度：—"),
        (f"轮廓面积：{area_mm2:.1f} mm²", f"轮廓周长：{perim_mm:.1f} mm"),
    ]
    canvas.set_fill_rgb(0.14, 0.18, 0.26)
    for row_i, (col_l_txt, col_r_txt) in enumerate(dim_lines):
        yy = dim_y0 + row_i * 4.5
        canvas.draw_text_mm(col_l_txt, right_x + 3.0, yy, 6.6, max_width_mm=43.5)
        canvas.draw_text_mm(col_r_txt, right_x + 48.0, yy, 6.6, max_width_mm=43.0)

    # -----------------------------------------------------------------------
    # ROW 2 (y = 91.5 .. 119.5 mm): Clearance & Nesting Params (Left) + Equipment Profile (Right)
    # -----------------------------------------------------------------------
    row2_y = 91.5
    row2_h = 28.0

    # Left card: Clearance & Nesting Parameters
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(left_x, row2_y, col_w, row2_h)
    _draw_section_header(canvas, "三、间隙与排版参数（mm）", left_x, row2_y, col_w)

    sheet_len = float((nesting_result or {}).get("sheet_length_mm", 0.0))
    sheet_wid = float((nesting_result or {}).get("sheet_width_mm", 0.0))
    sheet_cnt = int((nesting_result or {}).get("sheet_count", 0))
    util_pct = float((nesting_result or {}).get("overall_utilization_pct", 0.0))
    part_gap = float((nesting_result or {}).get("part_gap_mm", 10.0))
    sheet_margin = float((nesting_result or {}).get("margin_mm", 10.0))
    nest_kerf = float((nesting_result or {}).get("kerf_mm", (equipment or {}).get("kerf_mm", 0.0)))
    coll_ok = bool(((nesting_result or {}).get("collision_check") or {}).get("passed", True))
    split_req = bool((nesting_result or {}).get("split_required", False))

    clearance_rows = [
        (f"全局外扩间隙：+{float(offset_mm):.2f} mm", f"样条拟合容差：{float(tolerance_mm):.2f} mm"),
        (f"DXF 抽稀公差：≤ {float(chord_tolerance_mm):.2f} mm", f"刀宽补偿：{nest_kerf:.2f} mm"),
        (
            f"排版板材：{sheet_len:.0f} × {sheet_wid:.0f} mm" if sheet_len > 0 else "排版板材：未排版",
            f"件距/留边：{part_gap:.1f} / {sheet_margin:.1f} mm" if sheet_len > 0 else "件距/留边：—",
        ),
        (
            f"板数与利用率：{sheet_cnt} 张 · {util_pct:.1f}%{'（分板）' if split_req else ''}"
            if sheet_cnt > 0
            else "板数与利用率：—",
            f"碰撞校验：{'通过 (0重叠)' if coll_ok else '存在告警'}" if sheet_cnt > 0 else "碰撞校验：未运行",
        ),
    ]
    canvas.set_fill_rgb(0.14, 0.18, 0.26)
    for r_i, (c1, c2) in enumerate(clearance_rows):
        yy = row2_y + 9.8 + r_i * 4.5
        canvas.draw_text_mm(c1, left_x + 3.0, yy, 6.6, max_width_mm=44.0)
        canvas.draw_text_mm(c2, left_x + 48.0, yy, 6.6, max_width_mm=43.0)

    # Right card: Equipment Profile
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(right_x, row2_y, col_w, row2_h)
    _draw_section_header(canvas, "四、加工设备档案", right_x, row2_y, col_w)

    eq = equipment or {}
    eq_name = str(eq.get("name") or "未指定设备")
    eq_type_raw = str(eq.get("equipment_type") or "")
    eq_type_label = EQUIPMENT_TYPE_LABELS.get(eq_type_raw, eq_type_raw or "—")
    eq_model = str(eq.get("model") or "—")
    eq_bed_l = float(eq.get("bed_length_mm") or 0.0)
    eq_bed_w = float(eq.get("bed_width_mm") or 0.0)
    eq_max_t = float(eq.get("max_thickness_mm") or 0.0)
    eq_kerf = float(eq.get("kerf_mm") or 0.0)
    eq_out = EQUIPMENT_OUTPUT_LABELS.get(str(eq.get("output_format") or ""), str(eq.get("output_format") or "—"))
    eq_status = STATUS_LABELS.get(str(eq.get("status") or ""), str(eq.get("status") or "—"))

    eq_rows = [
        (f"设备档案名：{eq_name}", f"类型：{eq_type_label}（{eq_status}）"),
        (f"型号：{eq_model}", f"输出格式：{eq_out}"),
        (
            f"台面尺寸：{eq_bed_l:.0f} × {eq_bed_w:.0f} mm" if eq_bed_l > 0 else "台面尺寸：—",
            f"切厚≤{eq_max_t:.1f} · 刀宽 {eq_kerf:.2f} mm" if eq_max_t > 0 else "最大切厚：—",
        ),
    ]
    canvas.set_fill_rgb(0.14, 0.18, 0.26)
    for r_i, (c1, c2) in enumerate(eq_rows):
        yy = row2_y + 9.8 + r_i * 4.5
        canvas.draw_text_mm(c1, right_x + 3.0, yy, 6.6, bold_ascii=(r_i == 0), max_width_mm=43.5)
        canvas.draw_text_mm(c2, right_x + 47.5, yy, 6.6, max_width_mm=43.5)

    # Process alert line inside Equipment box
    alert_text = "工艺校验：设备与材料匹配正常。"
    alert_color = (0.12, 0.48, 0.24)
    if warnings:
        first_warn = warnings[0]
        for w_item in warnings:
            if w_item["level"] == "danger":
                first_warn = w_item
                break
        alert_text = f"提示：{first_warn['title']} — {first_warn['message']}"
        alert_color = (0.76, 0.12, 0.12) if first_warn["level"] == "danger" else (0.68, 0.36, 0.04)
    canvas.set_fill_rgb(*alert_color)
    canvas.draw_text_mm(alert_text, right_x + 3.0, row2_y + 25.4, 6.1, max_width_mm=col_w - 6.0)

    # -----------------------------------------------------------------------
    # ROW 2B (y = 121.0 .. 141.5 mm): Placement Orientation Record (conservator decides)
    # -----------------------------------------------------------------------
    orient = orientation_record or {}
    orient_notes = str(orient.get("orientation_notes") or "").strip()
    orient_decider = str(orient.get("orientation_decided_by") or "").strip()
    orient_photo_path = orient.get("orientation_photo_path")
    orient_photo_name = str(orient.get("orientation_photo_filename") or "").strip()
    loaded_orient_photo = _load_photo_as_jpeg(
        str(orient_photo_path) if orient_photo_path else None, max_dim_px=600
    )
    has_orient_photo = loaded_orient_photo is not None
    has_orient_record = bool(orient_notes or orient_decider or has_orient_photo)

    row_ori_y = 121.0
    row_ori_h = 20.5
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(margin_l, row_ori_y, content_w, row_ori_h)
    _draw_section_header(
        canvas,
        "摆放朝向记录（仅记录不建议 · 由文物保护人员决定）",
        margin_l,
        row_ori_y,
        content_w,
        right_tag="已记录" if has_orient_record else "待文保人员填写",
    )

    ori_text_w = content_w - 44.0
    canvas.set_fill_rgb(0.10, 0.14, 0.22)
    canvas.draw_text_mm(
        f"摆放朝向说明：{orient_notes if orient_notes else '未填写（请由文物保护人员现场确认后录入）'}",
        margin_l + 3.0,
        row_ori_y + 10.0,
        6.6,
        bold_ascii=bool(orient_notes),
        max_width_mm=ori_text_w,
    )
    canvas.set_fill_rgb(0.18, 0.24, 0.34)
    canvas.draw_text_mm(
        f"朝向决定人（文物保护人员）：{orient_decider if orient_decider else '—'}    |    朝向参考照片：{orient_photo_name if orient_photo_name else ('已附照片' if has_orient_photo else '未附')}",
        margin_l + 3.0,
        row_ori_y + 14.4,
        6.4,
        max_width_mm=ori_text_w,
    )
    canvas.set_fill_rgb(0.42, 0.46, 0.54)
    canvas.draw_text_mm(
        "说明：文物摆放朝向须由文物保护人员根据文物材质、保存状况与受力特征决定，本软件仅作如实记录，不提供朝向建议。",
        margin_l + 3.0,
        row_ori_y + 18.6,
        5.8,
        max_width_mm=ori_text_w,
    )

    ori_img_x = margin_l + content_w - 38.5
    ori_img_y = row_ori_y + 6.4
    ori_img_w = 35.5
    ori_img_h = 13.0
    if loaded_orient_photo is not None:
        ojpeg, ow, oh = loaded_orient_photo
        oasp = float(ow) / float(max(1, oh))
        basp = ori_img_w / ori_img_h
        if oasp >= basp:
            dw = ori_img_w
            dh = ori_img_w / oasp
        else:
            dh = ori_img_h
            dw = ori_img_h * oasp
        ox_i = ori_img_x + (ori_img_w - dw) * 0.5
        oy_i = ori_img_y + (ori_img_h - dh) * 0.5
        canvas.set_fill_rgb(0.96, 0.97, 0.98)
        canvas.fill_rect_mm(ori_img_x, ori_img_y, ori_img_w, ori_img_h)
        canvas.draw_jpeg_mm(ojpeg, ow, oh, ox_i, oy_i, dw, dh)
        canvas.set_stroke_rgb(0.80, 0.84, 0.90)
        canvas.set_line_width_mm(0.18)
        canvas.stroke_rect_mm(ori_img_x, ori_img_y, ori_img_w, ori_img_h)
    else:
        canvas.set_fill_rgb(0.97, 0.98, 0.99)
        canvas.set_stroke_rgb(0.84, 0.87, 0.92)
        canvas.set_dash_mm(1.2, 1.0)
        canvas.fill_stroke_rect_mm(ori_img_x, ori_img_y, ori_img_w, ori_img_h)
        canvas.set_dash_mm()
        canvas.set_fill_rgb(0.52, 0.58, 0.66)
        canvas.draw_text_mm("无朝向照片", ori_img_x + ori_img_w * 0.5, ori_img_y + ori_img_h * 0.55, 6.0, align="center")

    # -----------------------------------------------------------------------
    # ROW 3 (y = 143.0 .. 167.5 mm): Material BOM Table
    # -----------------------------------------------------------------------
    row3_y = 143.0
    row3_h = 24.5
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(margin_l, row3_y, content_w, row3_h)
    _draw_section_header(
        canvas,
        "五、材料表（BOM · 单位：mm）",
        margin_l,
        row3_y,
        content_w,
        right_tag=f"【{MATERIAL_UNFINALIZED_TAG}】" if has_unfinalized else "材料已核定",
    )

    bom_cols = [
        ("材料名称 / 牌号", 42.0),
        ("类型", 14.0),
        ("供应商", 28.0),
        ("板厚 (mm)", 18.0),
        ("密度 / pH", 24.0),
        ("板材规格与用板数", 34.0),
        ("状态 / 检测报告", 30.0),
    ]
    tbl_x = margin_l + 2.0
    tbl_y = row3_y + 6.4
    tbl_w = content_w - 4.0  # 186 mm -> scale widths proportionally
    col_sum = sum(w for _, w in bom_cols)
    bom_widths = [w * (tbl_w / col_sum) for _, w in bom_cols]

    # Header row
    canvas.set_fill_rgb(0.95, 0.96, 0.98)
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.20)
    canvas.fill_stroke_rect_mm(tbl_x, tbl_y, tbl_w, 4.8)
    cx_cursor = tbl_x
    canvas.set_fill_rgb(0.22, 0.28, 0.38)
    for (col_title, _), cw in zip(bom_cols, bom_widths):
        canvas.draw_text_mm(col_title, cx_cursor + 1.5, tbl_y + 3.5, 6.2, bold_ascii=True, max_width_mm=cw - 2.5)
        cx_cursor += cw

    # Data row
    mat = material or {}
    mat_name = str(mat.get("name") or "EPE-DEFAULT")
    mat_grade = str(mat.get("grade") or "")
    mat_disp = f"{mat_name} ({mat_grade})" if mat_grade and mat_grade != mat_name else mat_name
    mat_type = MATERIAL_TYPE_LABELS.get(str(mat.get("material_type") or "cushion"), "缓冲")
    mat_supplier = str(mat.get("supplier") or "—")
    mat_thick_str = (
        f"{sheet_thickness_mm:.1f} mm"
        if sheet_thickness_mm is not None
        else ("/".join(str(v) for v in (mat.get("thickness_specs_mm") or [])) + " mm")
    )
    dens = mat.get("density_kg_m3")
    ph = mat.get("ph_value")
    dens_ph_str = f"{float(dens):.1f} kg/m³ / pH {float(ph):.1f}" if (dens is not None and ph is not None) else (
        f"{float(dens):.1f} kg/m³" if dens is not None else "—"
    )
    sheet_usage_str = (
        f"{sheet_len:.0f}×{sheet_wid:.0f} mm × {sheet_cnt} 张"
        if sheet_cnt > 0 and sheet_len > 0
        else f"共 {int((layer_plan or {}).get('layer_count', 1))} 层（未排版）"
    )
    mat_status_lbl = _material_status_label(str(mat.get("status") or "draft")) or "未定版"
    rep_no = str(mat.get("test_report_no") or "").strip()
    rep_valid = str(mat.get("test_report_valid_until") or "").strip()
    status_rep_str = f"{mat_status_lbl}" + (f" · {rep_no}" if rep_no else "") + (f" ({rep_valid})" if rep_valid else "")

    row_y = tbl_y + 4.8
    row_h_bom = 5.4
    canvas.set_fill_rgb(1.0, 0.99, 0.96) if has_unfinalized else canvas.set_fill_rgb(1.0, 1.0, 1.0)
    canvas.fill_stroke_rect_mm(tbl_x, row_y, tbl_w, row_h_bom)
    bom_vals = [mat_disp, mat_type, mat_supplier, mat_thick_str, dens_ph_str, sheet_usage_str, status_rep_str]
    cx_cursor = tbl_x
    canvas.set_fill_rgb(0.12, 0.16, 0.24)
    for val, cw in zip(bom_vals, bom_widths):
        canvas.draw_text_mm(val, cx_cursor + 1.5, row_y + 3.8, 6.1, max_width_mm=cw - 2.5)
        cx_cursor += cw

    # Summary footnotes inside BOM section (Line 1: liner height + contour area; Line 2: consumable allocation & material cost)
    total_liner_h = float((layer_plan or {}).get("total_liner_height_mm", 0.0))
    excess_h = float((layer_plan or {}).get("height_excess_mm", 0.0))
    total_contour_area = float((nesting_result or {}).get("total_contour_area_mm2", 0.0))
    bom_note = (
        f"内衬总高度：{total_liner_h:.1f} mm（高度余量 +{excess_h:.1f} mm）"
        + (f"  |  各层净切割面积合计：{total_contour_area / 100.0:.1f} cm²（{total_contour_area:.0f} mm²）" if total_contour_area > 0 else "")
        + (f"  |  注意：材料处于「{MATERIAL_UNFINALIZED_TAG}」状态，投产前须核定。" if has_unfinalized else "")
    )
    canvas.set_fill_rgb(0.66, 0.32, 0.04) if has_unfinalized else canvas.set_fill_rgb(0.36, 0.42, 0.52)
    canvas.draw_text_mm(bom_note, tbl_x, row3_y + row3_h - 4.3, 5.9, max_width_mm=tbl_w)

    # Consumable area & material cost line (material cost only, no labor)
    mc = material_cost or {}
    raw_alloc_mm2 = mc.get("material_area_mm2")
    raw_unit_price = mc.get("unit_price_cny_m2")
    if raw_unit_price is None:
        raw_unit_price = mat.get("unit_price_cny_m2")
    raw_cost_cny = mc.get("material_cost_cny")
    batch_code_str = str(mc.get("batch_code") or "").strip()

    cost_parts: list[str] = []
    if raw_alloc_mm2 is not None and float(raw_alloc_mm2) > 0:
        alloc_mm2 = float(raw_alloc_mm2)
        alloc_m2 = alloc_mm2 / 1_000_000.0
        cost_parts.append(f"分摊耗材面积：{alloc_m2:.4f} ㎡（{alloc_mm2:.0f} mm²）")
    if raw_unit_price is not None:
        cost_parts.append(f"材料单价：¥{float(raw_unit_price):.2f}/㎡")
    if raw_cost_cny is not None:
        cost_parts.append(f"材料成本：¥{float(raw_cost_cny):.2f}（仅材料费，不含人工）")
    elif raw_alloc_mm2 is not None and float(raw_alloc_mm2) > 0:
        cost_parts.append("材料成本：未设单价")
    if batch_code_str:
        cost_parts.append(f"来源拼板批次：{batch_code_str}")

    if cost_parts:
        cost_line = "  |  ".join(cost_parts)
        canvas.set_fill_rgb(0.10, 0.24, 0.48)
        canvas.draw_text_mm(cost_line, tbl_x, row3_y + row3_h - 1.3, 5.9, bold_ascii=True, max_width_mm=tbl_w)
    else:
        canvas.set_fill_rgb(0.46, 0.52, 0.60)
        canvas.draw_text_mm(
            "耗材分摊与材料成本：尚未参与多任务拼板分摊（可在「拼板批次」保存批次后自动写入任务与作业单，仅计材料费）",
            tbl_x,
            row3_y + row3_h - 1.3,
            5.8,
            max_width_mm=tbl_w,
        )

    # -----------------------------------------------------------------------
    # ROW 4 (y = 169.0 .. 223.5 mm): Layer Schedule + Support Blocks & Assembly Order
    # -----------------------------------------------------------------------
    row4_y = 169.0
    row4_h = 46.0
    layers_list: list[Mapping[str, Any]] = list((layer_plan or {}).get("layers") or [])
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(margin_l, row4_y, content_w, row4_h)
    tag_parts = [f"共 {len(layers_list)} 层"]
    if all_support_entries:
        tag_parts.append(f"支撑块 {len(all_support_entries)} 处")
    if has_no_pressure_zones:
        tag_parts.append(
            f"禁压区 {len(resolved_np_zones)} 处（生效 {len(np_effective_layer_codes)} 层）"
        )
    sup_right_tag = " · ".join(tag_parts)
    _draw_section_header(
        canvas,
        "六、分层表、支撑块与禁压区避让（mm）" if has_no_pressure_zones else "六、分层表与支撑块装配顺序（mm）",
        margin_l,
        row4_y,
        content_w,
        right_tag=sup_right_tag,
    )

    # Build lookup from layer_index -> sheet placement info
    placement_by_layer: dict[int, Mapping[str, Any]] = {}
    for s in (nesting_result or {}).get("sheets") or []:
        for p in s.get("parts") or []:
            placement_by_layer[int(p["layer_index"])] = p

    layer_cols = [
        ("层号", 12.0),
        ("Z 区间 (mm)", 22.0),
        ("板厚", 13.0),
        ("缩放 (长×宽 / 来源)", 34.0),
        ("间隙", 14.0),
        ("外廓尺寸 (宽×高 mm)", 32.0),
        ("支撑块", 21.0),
        ("排版板位与坐标 (mm)", 38.0),
    ]
    l_sum = sum(w for _, w in layer_cols)
    l_widths = [w * (tbl_w / l_sum) for _, w in layer_cols]

    l_tbl_y = row4_y + 6.4
    canvas.set_fill_rgb(0.95, 0.96, 0.98)
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.20)
    canvas.fill_stroke_rect_mm(tbl_x, l_tbl_y, tbl_w, 4.8)
    cx_cursor = tbl_x
    canvas.set_fill_rgb(0.22, 0.28, 0.38)
    for (col_title, _), cw in zip(layer_cols, l_widths):
        canvas.draw_text_mm(col_title, cx_cursor + 1.2, l_tbl_y + 3.4, 6.0, bold_ascii=True, max_width_mm=cw - 1.8)
        cx_cursor += cw

    support_panel_h = 13.0 if all_support_entries else 0.0
    npz_panel_h = (12.2 if len(resolved_np_zones) > 1 else 9.0) if has_no_pressure_zones else 0.0
    if not has_slicing_notes:
        slice_warn_panel_h = 0.0
    elif len(slicing_pdf_lines) >= 3:
        slice_warn_panel_h = 14.4
    elif len(slicing_pdf_lines) == 2:
        slice_warn_panel_h = 11.0
    else:
        slice_warn_panel_h = 7.4
    if not layers_list:
        canvas.set_fill_rgb(0.50, 0.56, 0.64)
        canvas.draw_text_mm(
            "尚未生成分层方案（当前为单层轮廓参考）",
            tbl_x + tbl_w * 0.5,
            l_tbl_y + 14.0,
            7.0,
            align="center",
        )
    else:
        extra_panels = int(bool(all_support_entries)) + int(has_no_pressure_zones) + int(has_slicing_notes)
        if extra_panels >= 2:
            max_visible_rows = 4
        elif extra_panels == 1:
            max_visible_rows = 6
        else:
            max_visible_rows = 8
        truncated = len(layers_list) > max_visible_rows
        display_layers = layers_list[: max_visible_rows - 1] if truncated else layers_list
        avail_body_h = max(8.0, row4_h - 12.6 - support_panel_h - npz_panel_h - slice_warn_panel_h)
        row_step = min(4.6, avail_body_h / max(1, len(display_layers) + (1 if truncated else 0)))

        cur_y = l_tbl_y + 4.8
        for idx_row, lyr in enumerate(display_layers):
            l_idx = int(lyr.get("layer_index", idx_row + 1))
            l_code = str(lyr.get("layer_code") or f"L{l_idx}")
            z0 = float(lyr.get("z_start_mm", 0.0))
            z1 = float(lyr.get("z_end_mm", 0.0))
            t_mm = float(lyr.get("thickness_mm", sheet_thickness_mm or 0.0))
            sx_pct = float(lyr.get("scale_x_ratio", lyr.get("scale_ratio", 1.0))) * 100.0
            sy_pct = float(lyr.get("scale_y_ratio", lyr.get("scale_ratio", 1.0))) * 100.0
            src_lbl = SCALE_SOURCE_LABELS.get(str(lyr.get("scale_source") or "default"), "默认")
            if abs(sx_pct - sy_pct) < 0.05:
                scale_disp = f"{sx_pct:.0f}% ({src_lbl})"
            else:
                scale_disp = f"{sx_pct:.0f}%×{sy_pct:.0f}% ({src_lbl})"
            if l_idx in slicing_summary["empty_fallback_layers"]:
                fb_src = slicing_summary["empty_fallback_sources"].get(l_code)
                scale_disp += f" [沿用{fb_src}]" if fb_src else " [空层沿用]"
            elif l_idx in slicing_summary["multi_component_layers"]:
                scale_disp += " [凸包合并]"
            if lyr.get("has_no_pressure_avoidance"):
                scale_disp += " [禁压避让]"
            off_v = float(lyr.get("offset_mm", offset_mm))
            bb = lyr.get("bbox_mm") or {}
            bw = float(bb.get("width_mm", 0.0))
            bh = float(bb.get("height_mm", 0.0))
            lyr_sups = lyr.get("support_blocks") or []
            if lyr_sups:
                sup_tags = ",".join(
                    f"{sb.get('label', 'S')}#{sb.get('assembly_order', 1)}"
                    for sb in lyr_sups[:2]
                    if isinstance(sb, Mapping)
                )
                if len(lyr_sups) > 2:
                    sup_tags += f"+{len(lyr_sups) - 2}"
            else:
                sup_tags = "—"

            pl = placement_by_layer.get(l_idx)
            if pl is not None:
                rot_s = f" R{pl['rotation_deg']}°" if int(pl.get("rotation_deg", 0)) else ""
                place_str = f"板{pl['sheet_index']} ({float(pl['x_mm']):.0f}, {float(pl['y_mm']):.0f}){rot_s}"
            else:
                place_str = "未排入/未排版"

            canvas.set_fill_rgb(0.99, 0.995, 1.0) if (idx_row % 2 == 1) else canvas.set_fill_rgb(1.0, 1.0, 1.0)
            canvas.set_stroke_rgb(0.88, 0.90, 0.94)
            canvas.set_line_width_mm(0.16)
            canvas.fill_stroke_rect_mm(tbl_x, cur_y, tbl_w, row_step)

            row_vals = [
                l_code,
                f"{z0:.0f}–{z1:.0f}",
                f"{t_mm:.0f}",
                scale_disp,
                f"+{off_v:.1f}",
                f"{bw:.1f} × {bh:.1f}",
                sup_tags,
                place_str,
            ]
            cx_cursor = tbl_x
            canvas.set_fill_rgb(0.12, 0.16, 0.24)
            for ci, (val, cw) in enumerate(zip(row_vals, l_widths)):
                canvas.draw_text_mm(
                    val,
                    cx_cursor + 1.2,
                    cur_y + row_step * 0.72,
                    5.9,
                    bold_ascii=(ci == 0),
                    max_width_mm=cw - 1.8,
                )
                cx_cursor += cw
            cur_y += row_step

        if truncated:
            canvas.set_fill_rgb(0.96, 0.97, 0.99)
            canvas.fill_stroke_rect_mm(tbl_x, cur_y, tbl_w, row_step)
            canvas.set_fill_rgb(0.32, 0.38, 0.48)
            canvas.draw_text_mm(
                f"… 其余 {len(layers_list) - len(display_layers)} 层略（共 {len(layers_list)} 层，完整坐标见外协包 DXF 与材料表 CSV）",
                tbl_x + 2.0,
                cur_y + row_step * 0.72,
                5.9,
                max_width_mm=tbl_w - 4.0,
            )

    # Support block position & assembly order callout strip inside Row 4
    if all_support_entries:
        sup_box_y = row4_y + row4_h - support_panel_h - npz_panel_h - slice_warn_panel_h + 0.6
        sup_box_h = support_panel_h - 1.4
        canvas.set_fill_rgb(0.995, 0.975, 0.99)
        canvas.set_stroke_rgb(0.86, 0.68, 0.82)
        canvas.set_line_width_mm(0.20)
        canvas.fill_stroke_rect_mm(tbl_x, sup_box_y, tbl_w, sup_box_h)
        canvas.set_fill_rgb(0.56, 0.12, 0.46)
        canvas.draw_text_mm(
            "支撑块位置与装配顺序（DXF 图层：SUPPORT · 按装配顺序 #1→#N 依次安放）：",
            tbl_x + 2.0,
            sup_box_y + 3.4,
            6.0,
            bold_ascii=True,
            max_width_mm=tbl_w - 4.0,
        )
        # Render up to 4 support block entries in 2 lines (2 per line) or overflow note
        formatted_sups: list[str] = []
        for sb in all_support_entries:
            ord_no = max(1, int(sb.get("assembly_order", 1) or 1))
            l_cd = str(sb.get("_layer_code") or "L1")
            lbl = str(sb.get("label") or "S1")
            shp = SUPPORT_SHAPE_LABELS.get(str(sb.get("shape") or "rect"), "矩形")
            scx = float(sb.get("center_x_mm", 0.0))
            scy = float(sb.get("center_y_mm", 0.0))
            sw = float(sb.get("width_mm", 0.0))
            sh = float(sb.get("height_mm", 0.0))
            dim_s = f"Ø{sw:.1f}mm" if sb.get("shape") == "circle" else f"{sw:.1f}×{sh:.1f}mm"
            note_s = str(sb.get("notes") or "").strip()
            note_part = f"（{note_s}）" if note_s else ""
            formatted_sups.append(f"#{ord_no} [{l_cd}·{lbl} {shp}] 中心({scx:.1f},{scy:.1f})mm 尺寸{dim_s}{note_part}")

        canvas.set_fill_rgb(0.18, 0.14, 0.24)
        line1_items = formatted_sups[:2]
        line2_items = formatted_sups[2:4]
        if len(formatted_sups) > 4:
            line2_items.append(f"…另 {len(formatted_sups) - 4} 处见 DXF/BOM")
        canvas.draw_text_mm(
            "  ；  ".join(line1_items),
            tbl_x + 2.0,
            sup_box_y + 7.4,
            5.8,
            max_width_mm=tbl_w - 4.0,
        )
        if line2_items:
            canvas.draw_text_mm(
                "  ；  ".join(line2_items),
                tbl_x + 2.0,
                sup_box_y + 11.2,
                5.8,
                max_width_mm=tbl_w - 4.0,
            )

    # No-pressure zone avoidance audit trail strip inside Row 4
    no_pressure_zones_summary: list[str] = []
    if has_no_pressure_zones:
        npz_box_y = row4_y + row4_h - npz_panel_h - slice_warn_panel_h + 0.5
        npz_box_h = npz_panel_h - 1.2
        canvas.set_fill_rgb(1.0, 0.968, 0.925)
        canvas.set_stroke_rgb(0.88, 0.54, 0.18)
        canvas.set_line_width_mm(0.20)
        canvas.fill_stroke_rect_mm(tbl_x, npz_box_y, tbl_w, npz_box_h)
        canvas.set_fill_rgb(0.72, 0.28, 0.03)
        eff_list_text = "、".join(np_effective_layer_codes) if np_effective_layer_codes else "全部层"
        npz_header = (
            f"禁压区避让留痕（共 {len(resolved_np_zones)} 处 · 生效 {len(np_effective_layer_codes)} 层：{eff_list_text}）："
        )
        canvas.draw_text_mm(
            npz_header,
            tbl_x + 2.0,
            npz_box_y + 3.2,
            5.8,
            bold_ascii=True,
            max_width_mm=tbl_w - 4.0,
        )
        for z_idx, npz in enumerate(resolved_np_zones, start=1):
            shp_lbl = "多边形" if npz.get("shape") == "polygon" else "矩形"
            z_name = str(npz.get("name") or f"禁压区{z_idx}")
            zcx = float(npz.get("center_x_mm", 0.0))
            zcy = float(npz.get("center_y_mm", 0.0))
            zw = float(npz.get("width_mm", 0.0))
            zh = float(npz.get("height_mm", 0.0))
            z_clr = float(npz.get("clearance_mm", 0.0))
            z_eff = list(npz.get("effective_layer_codes") or [])
            z_eff_str = (
                f"全部层({len(z_eff)}层)"
                if npz.get("layer_scope") == "all" and z_eff
                else (f"{len(z_eff)}层({'、'.join(z_eff)})" if z_eff else "全部层")
            )
            z_note = str(npz.get("notes") or "").strip()
            z_note_part = f" 说明:{z_note}" if z_note else ""
            no_pressure_zones_summary.append(
                f"禁{z_idx}「{z_name}」({shp_lbl}) 中心({zcx:.1f},{zcy:.1f})mm "
                f"范围{zw:.1f}×{zh:.1f}mm 避让间隙+{z_clr:.1f}mm 生效{z_eff_str}{z_note_part}"
            )
        canvas.set_fill_rgb(0.24, 0.16, 0.08)
        canvas.draw_text_mm(
            "  ；  ".join(no_pressure_zones_summary[:2]),
            tbl_x + 2.0,
            npz_box_y + 6.7,
            5.5,
            max_width_mm=tbl_w - 4.0,
        )
        if len(no_pressure_zones_summary) > 2:
            line2_npz = list(no_pressure_zones_summary[2:4])
            if len(no_pressure_zones_summary) > 4:
                line2_npz.append(f"…另 {len(no_pressure_zones_summary) - 4} 处见 DXF/BOM")
            canvas.draw_text_mm(
                "  ；  ".join(line2_npz),
                tbl_x + 2.0,
                npz_box_y + 10.0,
                5.5,
                max_width_mm=tbl_w - 4.0,
            )

    # Scan-slicing anomaly & minor-island workshop audit callout strip inside Row 4
    if has_slicing_notes:
        sw_box_y = row4_y + row4_h - slice_warn_panel_h + 0.5
        sw_box_h = slice_warn_panel_h - 1.3
        if has_slicing_warnings:
            canvas.set_fill_rgb(0.995, 0.965, 0.90)
            canvas.set_stroke_rgb(0.86, 0.58, 0.16)
            header_rgb = (0.66, 0.30, 0.04)
        else:
            canvas.set_fill_rgb(0.95, 0.97, 0.995)
            canvas.set_stroke_rgb(0.68, 0.78, 0.88)
            header_rgb = (0.16, 0.34, 0.56)
        canvas.set_line_width_mm(0.20)
        canvas.fill_stroke_rect_mm(tbl_x, sw_box_y, tbl_w, sw_box_h)
        canvas.set_fill_rgb(*header_rgb)
        canvas.draw_text_mm(
            f"切片工艺提示：{slicing_pdf_lines[0]}",
            tbl_x + 2.0,
            sw_box_y + 3.4,
            5.7,
            bold_ascii=True,
            max_width_mm=tbl_w - 4.0,
        )
        if len(slicing_pdf_lines) >= 2:
            canvas.set_fill_rgb(0.24, 0.22, 0.18)
            canvas.draw_text_mm(
                slicing_pdf_lines[1],
                tbl_x + 2.0,
                sw_box_y + 7.2,
                5.5,
                max_width_mm=tbl_w - 4.0,
            )
        if len(slicing_pdf_lines) >= 3:
            canvas.set_fill_rgb(0.20, 0.30, 0.44)
            canvas.draw_text_mm(
                "  |  ".join(slicing_pdf_lines[2:]),
                tbl_x + 2.0,
                sw_box_y + 11.0,
                5.4,
                max_width_mm=tbl_w - 4.0,
            )

    # Cutting strategy strip (y = 215.2 .. 223.8). Suggestions only; geometry is unchanged.
    from .rules_engine import build_cutting_hints

    eq_map = equipment or {}
    cutting_hints = build_cutting_hints(
        nesting_result,
        kerf_mm=float(eq_map.get("kerf_mm") or (nesting_result or {}).get("kerf_mm") or 0.0),
        bed_length_mm=float(eq_map["bed_length_mm"]) if eq_map.get("bed_length_mm") else None,
        bed_width_mm=float(eq_map["bed_width_mm"]) if eq_map.get("bed_width_mm") else None,
    )
    hint_lines = list(cutting_hints.get("summary_lines") or ["尚未排版，暂无切割顺序建议。"])
    cut_y = 215.2
    cut_h = 8.6
    canvas.set_fill_rgb(1.0, 0.98, 0.94)
    canvas.set_stroke_rgb(0.86, 0.62, 0.28)
    canvas.set_line_width_mm(0.24)
    canvas.fill_stroke_rect_mm(margin_l, cut_y, content_w, cut_h)
    canvas.set_fill_rgb(0.55, 0.28, 0.05)
    canvas.draw_text_mm(
        hint_lines[0][:88],
        margin_l + 2.0,
        cut_y + 3.3,
        5.7,
        bold_ascii=True,
        max_width_mm=content_w - 4.0,
    )
    extra = "  ".join(hint_lines[1:3]) if len(hint_lines) > 1 else ""
    canvas.set_fill_rgb(0.28, 0.22, 0.12)
    canvas.draw_text_mm(extra[:140], margin_l + 2.0, cut_y + 7.0, 5.4, max_width_mm=content_w - 4.0)

    # -----------------------------------------------------------------------
    # ROW 5 (y = 225.0 .. 264.0 mm): Trial-Fit Acceptance Checklist
    # -----------------------------------------------------------------------
    row5_y = 225.0
    row5_h = 39.0
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(margin_l, row5_y, content_w, row5_h)
    _draw_section_header(canvas, "七、试装验收勾选栏", margin_l, row5_y, content_w, right_tag="现场逐项勾选并签字")

    check_items = [
        "1. 核对任务编号、层号标记（L1–Ln）、支撑块装配顺序与材料定版状态一致，无错切漏层。",
        "2. 切割边缘平整无毛刺/塌边/熔边变形，各层叠合定位精准、孔腔无残留碎屑。",
        "3. 按文保人员决定的摆放朝向试装，贴合度良好、留边间隙符合设计，无局部硬顶压迫。",
        "4. 核验器物高度、内衬总厚与缓冲余量，外箱封合稳固无晃动。",
    ]

    ck_y = row5_y + 8.2
    for item_text in check_items:
        # Vector checkbox square (2.8 x 2.8 mm)
        canvas.set_fill_rgb(1.0, 1.0, 1.0)
        canvas.set_stroke_rgb(0.20, 0.26, 0.36)
        canvas.set_line_width_mm(0.26)
        canvas.fill_stroke_rect_mm(margin_l + 3.5, ck_y - 2.2, 2.8, 2.8)

        canvas.set_fill_rgb(0.12, 0.16, 0.24)
        canvas.draw_text_mm(item_text, margin_l + 8.4, ck_y + 0.1, 6.5, max_width_mm=content_w - 12.5)
        ck_y += 4.7

    # Acceptance conclusion checkboxes
    concl_y = ck_y + 0.8
    canvas.set_fill_rgb(0.10, 0.14, 0.22)
    canvas.draw_text_mm("验收结论：", margin_l + 3.5, concl_y + 0.2, 6.7, bold_ascii=True)

    for opt_x, opt_label in (
        (margin_l + 23.5, "试装合格，准予包装放行"),
        (margin_l + 75.0, "需微调间隙/返修重切"),
        (margin_l + 125.0, "材料待定版后复核"),
    ):
        canvas.set_fill_rgb(1.0, 1.0, 1.0)
        canvas.set_stroke_rgb(0.20, 0.26, 0.36)
        canvas.set_line_width_mm(0.26)
        canvas.fill_stroke_rect_mm(opt_x, concl_y - 2.2, 2.8, 2.8)
        canvas.set_fill_rgb(0.12, 0.16, 0.24)
        canvas.draw_text_mm(opt_label, opt_x + 4.2, concl_y + 0.1, 6.5)

    # Notes & Sign-off bar
    canvas.set_stroke_rgb(0.84, 0.87, 0.92)
    canvas.set_line_width_mm(0.20)
    canvas.stroke_line_mm(margin_l + 3.0, row5_y + 32.0, margin_l + content_w - 3.0, row5_y + 32.0)
    canvas.set_fill_rgb(0.24, 0.30, 0.40)
    canvas.draw_text_mm(
        "制单：____________      加工操作：____________      试装验收：____________      日期：______年____月____日",
        margin_l + 3.5,
        row5_y + 36.8,
        6.6,
    )

    # -----------------------------------------------------------------------
    # ROW 6 (y = 265.5 .. 291.5 mm): Box / Clamshell Calculation (GB/T 23862, mm)
    # -----------------------------------------------------------------------
    row6_y = 265.5
    row6_h = 26.0
    canvas.set_stroke_rgb(0.82, 0.85, 0.90)
    canvas.set_line_width_mm(0.24)
    canvas.stroke_rect_mm(margin_l, row6_y, content_w, row6_h)

    if normalized_box is not None:
        b_in = normalized_box["inputs"]
        b_inner = normalized_box["inner_mm"]
        b_outer = normalized_box["outer_mm"]
        b_lid = normalized_box.get("lid_split_mm") or {}
        sel_lbl = str(normalized_box.get("selected_box_label") or normalized_box.get("recommended_box_label") or "囊匣")
        tier_range = str(normalized_box.get("tier_range_label") or "—")
        right_tag = (
            "【超档警告 >500kg】"
            if has_box_over_limit
            else f"箱型：{sel_lbl}（{tier_range}）"
        )
        _draw_section_header(
            canvas,
            "八、箱体 / 囊匣尺寸计算（GB/T 23862 · 单位：mm）",
            margin_l,
            row6_y,
            content_w,
            right_tag=right_tag,
        )

        l0 = float(b_in.get("liner_length_mm", 0.0))
        w0 = float(b_in.get("liner_width_mm", 0.0))
        h0 = float(b_in.get("liner_height_mm", 0.0))
        bs = float(b_in.get("side_buffer_mm", 0.0))
        bv = float(b_in.get("vertical_buffer_mm", bs))
        wt = float(b_in.get("wall_thickness_mm", 0.0))
        lid_pct = float(b_in.get("lid_height_pct", float(b_in.get("lid_height_ratio", 0.25)) * 100.0))

        il = float(b_inner.get("length_mm", 0.0))
        iw = float(b_inner.get("width_mm", 0.0))
        ih = float(b_inner.get("height_mm", 0.0))

        ol = float(b_outer.get("length_mm", 0.0))
        ow = float(b_outer.get("width_mm", 0.0))
        oh = float(b_outer.get("height_mm", 0.0))

        lid_oh = float(b_lid.get("lid_outer_height_mm", round(oh * lid_pct / 100.0, 2)))
        base_oh = float(b_lid.get("base_outer_height_mm", round(oh - lid_oh, 2)))

        w_kg = normalized_box.get("weight_kg")
        w_str = f"{float(w_kg):.2f} kg" if w_kg is not None else "未填重量"
        rec_lbl = str(normalized_box.get("recommended_box_label") or sel_lbl)

        buf_str = f"{bs:.1f} mm（六面）" if abs(bs - bv) < 1e-6 else f"四周 {bs:.1f} / 上下 {bv:.1f} mm"
        canvas.set_fill_rgb(0.14, 0.18, 0.26)
        canvas.draw_text_mm(
            f"内衬外尺寸：{l0:.1f} × {w0:.1f} × {h0:.1f} mm    |    缓冲余量（单侧）：{buf_str}    |    箱壁厚度：{wt:.1f} mm    |    盖高占比：{lid_pct:.1f}%",
            margin_l + 3.0,
            row6_y + 9.4,
            6.3,
            max_width_mm=content_w - 6.0,
        )
        canvas.set_fill_rgb(0.08, 0.14, 0.26)
        canvas.draw_text_mm(
            f"箱体内尺寸：{il:.1f} × {iw:.1f} × {ih:.1f} mm    |    包装单元外尺寸：{ol:.1f} × {ow:.1f} × {oh:.1f} mm    |    箱盖 / 箱身外高：{lid_oh:.1f} / {base_oh:.1f} mm",
            margin_l + 3.0,
            row6_y + 14.0,
            6.6,
            bold_ascii=True,
            max_width_mm=content_w - 6.0,
        )
        canvas.set_fill_rgb(0.24, 0.30, 0.40)
        canvas.draw_text_mm(
            f"透明公式：内尺寸 = 内衬 + 2×余量；外尺寸 = 内尺寸 + 2×壁厚    |    任务重量：{w_str} → GB/T 23862 建议：{rec_lbl}（{tier_range}）",
            margin_l + 3.0,
            row6_y + 18.6,
            6.1,
            max_width_mm=content_w - 6.0,
        )

        box_warns = normalized_box.get("warnings") or []
        if box_warns:
            first_bw = box_warns[0]
            for item_w in box_warns:
                if item_w.get("level") == "danger":
                    first_bw = item_w
                    break
            bw_color = (0.76, 0.10, 0.10) if first_bw.get("level") == "danger" else (0.68, 0.36, 0.04)
            canvas.set_fill_rgb(*bw_color)
            canvas.draw_text_mm(
                f"箱型提示：{first_bw.get('title', '')} — {first_bw.get('message', '')}",
                margin_l + 3.0,
                row6_y + 23.4,
                6.0,
                bold_ascii=(first_bw.get("level") == "danger"),
                max_width_mm=content_w - 6.0,
            )
        else:
            canvas.set_fill_rgb(0.32, 0.40, 0.50)
            canvas.draw_text_mm(
                "包装单元外尺寸已写入任务记录，可供后续外箱装载计算与包装单元标签打印直接使用。",
                margin_l + 3.0,
                row6_y + 23.4,
                6.0,
                max_width_mm=content_w - 6.0,
            )
    else:
        _draw_section_header(
            canvas,
            "八、箱体 / 囊匣尺寸计算（GB/T 23862 · 单位：mm）",
            margin_l,
            row6_y,
            content_w,
            right_tag="未计算",
        )
        canvas.set_fill_rgb(0.46, 0.52, 0.60)
        canvas.draw_text_mm(
            "尚未保存箱体/囊匣尺寸计算结果（可在任务详情「箱体 / 囊匣」页签配置缓冲余量、壁厚与盖高占比并写入任务）。",
            margin_l + content_w * 0.5,
            row6_y + 16.5,
            6.6,
            align="center",
            max_width_mm=content_w - 8.0,
        )

    pdf_bytes = canvas.to_pdf_bytes()
    out_path.write_bytes(pdf_bytes)

    return {
        "file_path": str(out_path.resolve()),
        "unit": "mm",
        "page_count": 1,
        "page_width_mm": PAGE_WIDTH_MM,
        "page_height_mm": PAGE_HEIGHT_MM,
        "cutting_hint_summary": " | ".join(hint_lines),
        "cutting_hints": cutting_hints,
        "file_size_bytes": len(pdf_bytes),
        "task_code": safe_task,
        "project_name": safe_project,
        "qr_content": safe_task,
        "qr_module_count": qr_modules,
        "has_sample_photo": has_embedded_photo,
        "has_orientation_record": has_orient_record,
        "has_orientation_photo": has_orient_photo,
        "support_block_count": len(all_support_entries),
        "no_pressure_zone_count": len(resolved_np_zones),
        "no_pressure_effective_layer_count": len(np_effective_layer_codes),
        "no_pressure_effective_layer_codes": np_effective_layer_codes,
        "no_pressure_zones_summary": no_pressure_zones_summary,
        "has_box_design": normalized_box is not None,
        "has_material_cost": bool(raw_alloc_mm2 is not None or raw_cost_cny is not None),
        "equipment_name": eq_name,
        "material_name": mat_name,
        "material_unfinalized": has_unfinalized,
        "layer_count": len(layers_list),
        "sheet_count": sheet_cnt,
        "warnings": warnings,
        "embedded_fonts": list(canvas.embedded_font_names),
        "generated_at": safe_time,
    }
