"""Multi-page A4 Outer Crate Loading Work Order PDF generator (strictly in mm & kg).

Generates a workshop-ready Chinese-embedded PDF work order containing:
  1. Header with plan code, plan name, shipment number (manual-reserved), timestamp
  2. Prominent field-verification safety notice (algorithm does not replace on-site judgement;
     re-measure dimensions in mm & weights in kg before packing)
  3. Overall summary + per-crate metrics (dimensions mm, payload kg / max kg, utilization %,
     Center of Gravity X/Y/Z mm & offset %, constraint verification status)
  4. Unplaced items warning block (if any; zero silent drops)
  5. Layered top-down vector floor plans per crate & layer (labeled with task codes,
     placed sizes, weights, orientation/fragile/no-stack tags, CoG crosshair, and
     hatched lower-layer protruding footprints)
  6. Item-by-item packing checklist table with vector checkboxes (□), coordinates (X, Y, Z mm),
     orientation, stackability, and fragility markings
  7. Filler & cushioning material estimation table (mm³ / L / m³)
  8. Pre-packing verification checkboxes and operator/reviewer sign-off lines

Zero external dependencies beyond existing ``fontTools`` (via ``pdf_fonts``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Mapping, Sequence

from .calibration import _normalize_pdf_output_path
from .crate_loading import (
    CRATE_TYPE_LABELS,
    FIELD_SAFETY_DISCLAIMER,
    FRAGILITY_LABELS,
    ORIENTATION_RULE_LABELS,
)
from .label_pdf import (
    A4_HEIGHT_MM,
    A4_WIDTH_MM,
    _MultiPagePdfDocumentMm,
    _PdfPageCanvasMm,
)

MARGIN_X_MM = 12.0
MARGIN_TOP_MM = 12.0
MARGIN_BOTTOM_MM = 13.0
CONTENT_W_MM = A4_WIDTH_MM - 2.0 * MARGIN_X_MM  # 186.0 mm

# Soft color palette (fill RGB, stroke RGB) for unit rectangles in layer floor plans
_BOX_PALETTE: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = [
    ((0.87, 0.92, 0.99), (0.14, 0.35, 0.78)),
    ((0.86, 0.96, 0.91), (0.08, 0.49, 0.33)),
    ((0.99, 0.94, 0.85), (0.72, 0.41, 0.06)),
    ((0.94, 0.89, 0.99), (0.48, 0.18, 0.74)),
    ((0.99, 0.89, 0.89), (0.73, 0.16, 0.16)),
    ((0.86, 0.96, 0.98), (0.06, 0.47, 0.56)),
    ((0.98, 0.96, 0.84), (0.62, 0.44, 0.04)),
    ((0.98, 0.89, 0.94), (0.64, 0.12, 0.34)),
]


def _fmt_num(val: Any, decimals: int = 1) -> str:
    try:
        return f"{float(val):.{decimals}f}"
    except (TypeError, ValueError):
        return "-"


def _draw_checkbox(page: _PdfPageCanvasMm, x_mm: float, y_top_mm: float, size_mm: float = 3.2) -> None:
    page.set_fill_rgb(1.0, 1.0, 1.0)
    page.set_stroke_rgb(0.25, 0.28, 0.34)
    page.set_line_width_mm(0.32)
    page.fill_stroke_rect_mm(x_mm, y_top_mm, size_mm, size_mm)


def _draw_page_footer(
    page: _PdfPageCanvasMm,
    plan_code: str,
    page_num: int,
    total_pages: int,
    generated_at: str,
) -> None:
    y = A4_HEIGHT_MM - 8.0
    page.set_stroke_rgb(0.84, 0.86, 0.90)
    page.set_line_width_mm(0.22)
    page.stroke_line_mm(MARGIN_X_MM, y - 3.2, A4_WIDTH_MM - MARGIN_X_MM, y - 3.2)
    page.set_fill_rgb(0.42, 0.46, 0.52)
    page.draw_text_mm(
        f"PackStudio 外箱装载作业单 · {plan_code} · 尺寸单位 mm / 重量单位 kg（1 kg = 1000 g）",
        MARGIN_X_MM,
        y,
        7.0,
        align="left",
        max_width_mm=130.0,
    )
    page.draw_text_mm(
        f"生成时间 {generated_at} · 第 {page_num} / {total_pages} 页",
        A4_WIDTH_MM - MARGIN_X_MM,
        y,
        7.0,
        align="right",
        max_width_mm=60.0,
    )


def _draw_compact_continuation_header(
    page: _PdfPageCanvasMm,
    plan_code: str,
    plan_name: str,
    shipment_no: str,
) -> float:
    y = MARGIN_TOP_MM
    page.set_fill_rgb(0.95, 0.96, 0.98)
    page.set_stroke_rgb(0.82, 0.85, 0.90)
    page.set_line_width_mm(0.25)
    page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, 9.0)
    page.set_fill_rgb(0.14, 0.16, 0.20)
    page.draw_text_mm(
        f"外箱装载作业单（续页）· {plan_code} · {plan_name}",
        MARGIN_X_MM + 3.0,
        y + 5.8,
        8.5,
        bold=True,
        max_width_mm=125.0,
    )
    ship_txt = f"运输单号：{shipment_no}" if shipment_no else "运输单号：______________"
    page.set_fill_rgb(0.35, 0.39, 0.45)
    page.draw_text_mm(
        ship_txt,
        A4_WIDTH_MM - MARGIN_X_MM - 3.0,
        y + 5.8,
        7.8,
        align="right",
        max_width_mm=55.0,
    )
    return y + 12.5


def _draw_section_heading(page: _PdfPageCanvasMm, y_mm: float, title: str, right_note: str = "") -> float:
    page.set_fill_rgb(0.72, 0.23, 0.16)  # PackStudio accent red-terracotta
    page.fill_rect_mm(MARGIN_X_MM, y_mm, 2.2, 5.2)
    page.set_fill_rgb(0.13, 0.15, 0.19)
    page.draw_text_mm(title, MARGIN_X_MM + 4.0, y_mm + 4.1, 9.5, bold=True, max_width_mm=120.0)
    if right_note:
        page.set_fill_rgb(0.42, 0.46, 0.52)
        page.draw_text_mm(
            right_note,
            A4_WIDTH_MM - MARGIN_X_MM,
            y_mm + 4.0,
            7.4,
            align="right",
            max_width_mm=70.0,
        )
    page.set_stroke_rgb(0.86, 0.88, 0.91)
    page.set_line_width_mm(0.22)
    page.stroke_line_mm(MARGIN_X_MM, y_mm + 6.2, A4_WIDTH_MM - MARGIN_X_MM, y_mm + 6.2)
    return y_mm + 8.5


def _draw_layer_diagram_card(
    page: _PdfPageCanvasMm,
    card_x_mm: float,
    card_y_mm: float,
    card_w_mm: float,
    card_h_mm: float,
    crate: Mapping[str, Any],
    layer: Mapping[str, Any],
    color_index_by_uid: Mapping[str, int],
) -> None:
    """Draw one exact-mm scaled top-down floor plan of a crate layer inside a framed card."""
    page.set_fill_rgb(1.0, 1.0, 1.0)
    page.set_stroke_rgb(0.78, 0.81, 0.86)
    page.set_line_width_mm(0.28)
    page.fill_stroke_rect_mm(card_x_mm, card_y_mm, card_w_mm, card_h_mm)

    # Card title bar
    header_h = 7.5
    page.set_fill_rgb(0.95, 0.96, 0.98)
    page.fill_rect_mm(card_x_mm + 0.2, card_y_mm + 0.2, card_w_mm - 0.4, header_h)
    page.set_stroke_rgb(0.85, 0.87, 0.91)
    page.set_line_width_mm(0.2)
    page.stroke_line_mm(card_x_mm, card_y_mm + header_h, card_x_mm + card_w_mm, card_y_mm + header_h)

    crate_code = str(crate.get("crate_code", "C1"))
    layer_idx = int(layer.get("layer_index", 1))
    z_s = _fmt_num(layer.get("z_start_mm", 0.0), 0)
    z_e = _fmt_num(layer.get("z_end_mm", 0.0), 0)
    l_weight = _fmt_num(layer.get("layer_weight_kg", 0.0), 2)
    item_cnt = int(layer.get("item_count", 0))

    page.set_fill_rgb(0.13, 0.15, 0.20)
    page.draw_text_mm(
        f"{crate_code} · 第 {layer_idx} 层俯视图（Z: {z_s}–{z_e} mm）",
        card_x_mm + 2.5,
        card_y_mm + 5.1,
        7.8,
        bold=True,
        max_width_mm=card_w_mm * 0.65,
    )
    page.set_fill_rgb(0.38, 0.42, 0.48)
    page.draw_text_mm(
        f"{item_cnt} 件 · {l_weight} kg",
        card_x_mm + card_w_mm - 2.5,
        card_y_mm + 5.1,
        7.2,
        align="right",
        max_width_mm=card_w_mm * 0.34,
    )

    crate_L = max(float(crate.get("inner_length_mm", 1000.0)), 1.0)
    crate_W = max(float(crate.get("inner_width_mm", 600.0)), 1.0)

    # Drawing viewport inside card (leave space for dimension labels and bottom legend)
    pad_l = 8.5
    pad_r = 4.0
    pad_t = header_h + 6.5
    pad_b = 7.5
    avail_w = max(card_w_mm - pad_l - pad_r, 10.0)
    avail_h = max(card_h_mm - pad_t - pad_b, 10.0)
    scale = min(avail_w / crate_L, avail_h / crate_W)

    draw_w = crate_L * scale
    draw_h = crate_W * scale
    ox = card_x_mm + pad_l + (avail_w - draw_w) * 0.5
    oy = card_y_mm + pad_t + (avail_h - draw_h) * 0.5

    # Crate inner wall rectangle
    page.set_fill_rgb(0.985, 0.988, 0.994)
    page.set_stroke_rgb(0.20, 0.24, 0.30)
    page.set_line_width_mm(0.45)
    page.fill_stroke_rect_mm(ox, oy, draw_w, draw_h)

    # Dimension labels (X length on top, Y width on left)
    page.set_fill_rgb(0.32, 0.36, 0.44)
    page.draw_text_mm(
        f"内长 X = {_fmt_num(crate_L, 0)} mm",
        ox + draw_w * 0.5,
        oy - 1.6,
        6.6,
        align="center",
        max_width_mm=draw_w + 10.0,
    )
    page.draw_text_mm(
        f"宽 {_fmt_num(crate_W, 0)}",
        ox - 1.2,
        oy + draw_h * 0.5 + 1.0,
        6.2,
        align="right",
        max_width_mm=pad_l + 2.0,
    )

    # Dashed crate centerlines
    page.set_stroke_rgb(0.74, 0.78, 0.84)
    page.set_line_width_mm(0.18)
    page.set_dash_mm(1.4, 1.2)
    page.stroke_line_mm(ox + draw_w * 0.5, oy, ox + draw_w * 0.5, oy + draw_h)
    page.stroke_line_mm(ox, oy + draw_h * 0.5, ox + draw_w, oy + draw_h * 0.5)
    page.set_dash_mm(None, None)

    # Protruding items from lower layers (hatched occupied area)
    for prot in layer.get("protruding_items") or []:
        px = ox + float(prot.get("x_mm", 0.0)) * scale
        py = oy + float(prot.get("y_mm", 0.0)) * scale
        pw = float(prot.get("dx_mm", 0.0)) * scale
        ph = float(prot.get("dy_mm", 0.0)) * scale
        page.set_fill_rgb(0.92, 0.93, 0.95)
        page.set_stroke_rgb(0.55, 0.58, 0.65)
        page.set_line_width_mm(0.22)
        page.set_dash_mm(1.0, 0.9)
        page.fill_stroke_rect_mm(px, py, pw, ph)
        page.set_dash_mm(None, None)
        # Diagonal cross
        page.set_stroke_rgb(0.72, 0.75, 0.80)
        page.set_line_width_mm(0.16)
        page.stroke_line_mm(px, py, px + pw, py + ph)
        page.stroke_line_mm(px + pw, py, px, py + ph)
        if pw >= 12.0 and ph >= 6.0:
            page.set_fill_rgb(0.42, 0.45, 0.52)
            page.draw_text_mm(
                f"{prot.get('task_code', '')}（下层贯通）",
                px + pw * 0.5,
                py + ph * 0.5 + 1.0,
                5.4,
                align="center",
                max_width_mm=max(pw - 1.5, 4.0),
            )

    # Placed items in this layer
    layer_uids = set(layer.get("item_uids") or [])
    placements = [
        p for p in (crate.get("placements") or [])
        if p.get("item_uid") in layer_uids or int(p.get("layer_index", 0)) == layer_idx
    ]
    for p in placements:
        uid = str(p.get("item_uid", ""))
        c_idx = color_index_by_uid.get(uid, 0) % len(_BOX_PALETTE)
        fill_rgb, stroke_rgb = _BOX_PALETTE[c_idx]

        bx = ox + float(p.get("x_mm", 0.0)) * scale
        by = oy + float(p.get("y_mm", 0.0)) * scale
        bw = float(p.get("placed_length_mm", 0.0)) * scale
        bh = float(p.get("placed_width_mm", 0.0)) * scale

        page.set_fill_rgb(*fill_rgb)
        page.set_stroke_rgb(*stroke_rgb)
        page.set_line_width_mm(0.35)
        page.fill_stroke_rect_mm(bx, by, bw, bh)

        # Clip text neatly inside box bounds
        page.push_clip_rect_mm(bx + 0.4, by + 0.4, max(bw - 0.8, 0.5), max(bh - 0.8, 0.5))
        task_code = str(p.get("task_code", ""))
        dims_str = f"{_fmt_num(p.get('placed_length_mm'), 0)}×{_fmt_num(p.get('placed_width_mm'), 0)}×{_fmt_num(p.get('placed_height_mm'), 0)}"
        w_str = f"{_fmt_num(p.get('weight_kg'), 1)}kg"

        tags: list[str] = []
        orule = str(p.get("orientation_rule", ""))
        if orule == "this_way_up":
            tags.append("向上")
        elif orule == "no_invert":
            tags.append("禁倒")
        if not bool(p.get("stackable", True)):
            tags.append("禁压")
        if str(p.get("fragility_level", "")) == "high":
            tags.append("极易碎")
        elif str(p.get("fragility_level", "")) == "normal":
            tags.append("易碎")
        tag_str = "·".join(tags)

        cx = bx + bw * 0.5
        cy = by + bh * 0.5
        page.set_fill_rgb(0.10, 0.13, 0.18)
        if bh >= 13.0:
            page.draw_text_mm(task_code, cx, cy - 2.0, 6.4, align="center", bold=True, max_width_mm=max(bw - 1.4, 3.0))
            page.set_fill_rgb(0.24, 0.28, 0.36)
            page.draw_text_mm(f"{dims_str} · {w_str}", cx, cy + 1.2, 5.4, align="center", max_width_mm=max(bw - 1.4, 3.0))
            if tag_str:
                page.set_fill_rgb(*stroke_rgb)
                page.draw_text_mm(tag_str, cx, cy + 4.0, 5.2, align="center", bold=True, max_width_mm=max(bw - 1.4, 3.0))
        elif bh >= 7.5:
            page.draw_text_mm(task_code, cx, cy - 0.2, 6.0, align="center", bold=True, max_width_mm=max(bw - 1.4, 3.0))
            page.set_fill_rgb(0.24, 0.28, 0.36)
            page.draw_text_mm(f"{w_str} {tag_str}".strip(), cx, cy + 2.6, 5.0, align="center", max_width_mm=max(bw - 1.4, 3.0))
        else:
            page.draw_text_mm(task_code, cx, cy + 1.0, 5.4, align="center", bold=True, max_width_mm=max(bw - 1.0, 3.0))
        page.pop_clip()

    # Crate overall CoG crosshair marker
    cog = crate.get("center_of_gravity") or {}
    cog_x_mm = float(cog.get("cog_x_mm", crate_L * 0.5))
    cog_y_mm = float(cog.get("cog_y_mm", crate_W * 0.5))
    gx = ox + cog_x_mm * scale
    gy = oy + cog_y_mm * scale
    r = 1.6
    page.set_stroke_rgb(0.80, 0.14, 0.14)
    page.set_line_width_mm(0.42)
    page.stroke_line_mm(gx - r * 1.4, gy, gx + r * 1.4, gy)
    page.stroke_line_mm(gx, gy - r * 1.4, gx, gy + r * 1.4)
    page.set_fill_rgb(0.80, 0.14, 0.14)
    page.fill_rect_mm(gx - 0.55, gy - 0.55, 1.1, 1.1)

    # Bottom mini legend inside card
    page.set_fill_rgb(0.42, 0.46, 0.53)
    page.draw_text_mm(
        f"红色十字：整箱重心 ({_fmt_num(cog_x_mm, 0)}, {_fmt_num(cog_y_mm, 0)}) mm · 虚线：外箱几何中心",
        card_x_mm + 2.5,
        card_y_mm + card_h_mm - 2.0,
        5.8,
        align="left",
        max_width_mm=card_w_mm - 5.0,
    )


def generate_loading_work_order_pdf(
    output_path: str,
    plan_meta: Mapping[str, Any],
    loading_result: Mapping[str, Any],
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Generate multi-page A4 Loading Work Order PDF with embedded TrueType CJK font."""
    dest = _normalize_pdf_output_path(output_path)
    ts = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M")

    plan_code = str(plan_meta.get("plan_code") or "LP-PREVIEW").strip()
    plan_name = str(plan_meta.get("plan_name") or "外箱装载方案").strip()
    shipment_no = str(plan_meta.get("shipment_no") or "").strip()
    created_by = str(plan_meta.get("created_by") or "").strip()
    notes = str(plan_meta.get("notes") or "").strip()

    summary = loading_result.get("summary") or {}
    verification = loading_result.get("verification") or {}
    crates = list(loading_result.get("crates") or [])
    unplaced = list(loading_result.get("unplaced_items") or [])
    filler_summary = loading_result.get("filler_summary") or {}
    gap_mm = float(loading_result.get("gap_mm", 20.0))

    # Stable color index per item_uid across all diagrams
    color_index_by_uid: dict[str, int] = {}
    c_counter = 0
    for c in crates:
        for p in c.get("placements") or []:
            uid = str(p.get("item_uid", ""))
            if uid not in color_index_by_uid:
                color_index_by_uid[uid] = c_counter
                c_counter += 1

    doc = _MultiPagePdfDocumentMm()
    page = doc.add_page(A4_WIDTH_MM, A4_HEIGHT_MM)
    max_y = A4_HEIGHT_MM - MARGIN_BOTTOM_MM

    def _new_page() -> tuple[_PdfPageCanvasMm, float]:
        p = doc.add_page(A4_WIDTH_MM, A4_HEIGHT_MM)
        ny = _draw_compact_continuation_header(p, plan_code, plan_name, shipment_no)
        return p, ny

    # === 1. Page 1 Header Banner ===
    y = MARGIN_TOP_MM
    page.set_fill_rgb(0.14, 0.16, 0.21)
    page.fill_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, 16.0)
    page.set_fill_rgb(1.0, 1.0, 1.0)
    page.draw_text_mm("PackStudio 外箱装载作业单", MARGIN_X_MM + 4.0, y + 7.2, 13.0, bold=True, max_width_mm=105.0)
    page.set_fill_rgb(0.86, 0.89, 0.94)
    page.draw_text_mm(
        f"方案名称：{plan_name} · 单号：{plan_code}",
        MARGIN_X_MM + 4.0,
        y + 13.0,
        7.8,
        max_width_mm=115.0,
    )
    ship_display = f"运输单号：{shipment_no}" if shipment_no else "运输单号（手填）：______________"
    page.set_fill_rgb(1.0, 1.0, 1.0)
    page.draw_text_mm(ship_display, A4_WIDTH_MM - MARGIN_X_MM - 4.0, y + 7.0, 8.2, align="right", bold=True, max_width_mm=66.0)
    operator_txt = f"编制：{created_by or '________'} · {ts}"
    page.set_fill_rgb(0.84, 0.87, 0.92)
    page.draw_text_mm(operator_txt, A4_WIDTH_MM - MARGIN_X_MM - 4.0, y + 13.0, 7.2, align="right", max_width_mm=66.0)
    y += 18.5

    # === 2. Prominent Field-Verification Safety Notice ===
    notice_h = 12.5
    page.set_fill_rgb(1.0, 0.96, 0.91)
    page.set_stroke_rgb(0.84, 0.45, 0.08)
    page.set_line_width_mm(0.38)
    page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, notice_h)
    page.set_fill_rgb(0.68, 0.28, 0.04)
    page.draw_text_mm(
        "⚠ 现场作业复核提示（算法不替代现场判断）",
        MARGIN_X_MM + 3.0,
        y + 4.6,
        8.2,
        bold=True,
        max_width_mm=CONTENT_W_MM - 6.0,
    )
    page.set_fill_rgb(0.32, 0.20, 0.08)
    page.draw_text_mm(
        "装箱前请务必逐件复核实际外廓尺寸（mm）、重量（kg，1 kg = 1000 g）、朝向与易碎标识，并按现场实测微调缓冲垫材。",
        MARGIN_X_MM + 3.0,
        y + 9.8,
        7.3,
        max_width_mm=CONTENT_W_MM - 6.0,
    )
    y += notice_h + 3.5

    # === 3. Overall Summary KPI Row ===
    kpi_h = 15.0
    kpis = [
        (
            "装载件数",
            f"{summary.get('placed_item_count', 0)} / {summary.get('total_item_count', 0)} 件",
            "全部装入" if summary.get("all_placed") else f"未装入 {summary.get('unplaced_item_count', 0)} 件",
        ),
        (
            "启用外箱",
            f"{summary.get('used_crate_count', 0)} 箱",
            f"件间缓冲间隙 {_fmt_num(gap_mm, 0)} mm",
        ),
        (
            "内件总重",
            f"{_fmt_num(summary.get('total_placed_weight_kg', 0.0), 2)} kg",
            "按 1 kg = 1000 g 换算",
        ),
        (
            "综合容积利用率",
            f"{_fmt_num(summary.get('overall_utilization_pct', 0.0), 1)}%",
            f"最大重心偏移 {_fmt_num(summary.get('max_cog_xy_offset_pct', 0.0), 1)}%",
        ),
    ]
    kpi_gap = 2.5
    kpi_w = (CONTENT_W_MM - kpi_gap * (len(kpis) - 1)) / len(kpis)
    for idx, (lbl, val, sub) in enumerate(kpis):
        kx = MARGIN_X_MM + idx * (kpi_w + kpi_gap)
        page.set_fill_rgb(0.97, 0.975, 0.985)
        page.set_stroke_rgb(0.84, 0.86, 0.90)
        page.set_line_width_mm(0.24)
        page.fill_stroke_rect_mm(kx, y, kpi_w, kpi_h)
        page.set_fill_rgb(0.42, 0.46, 0.53)
        page.draw_text_mm(lbl, kx + 2.5, y + 4.3, 6.8, max_width_mm=kpi_w - 5.0)
        page.set_fill_rgb(0.12, 0.14, 0.18)
        page.draw_text_mm(val, kx + 2.5, y + 9.8, 10.2, bold=True, max_width_mm=kpi_w - 5.0)
        page.set_fill_rgb(0.38, 0.42, 0.48)
        page.draw_text_mm(sub, kx + 2.5, y + 13.4, 6.2, max_width_mm=kpi_w - 5.0)
    y += kpi_h + 4.0

    # === 4. Per-Crate Summary Table (Weight, Payload, CoG, Utilization) ===
    y = _draw_section_heading(page, y, "一、外箱汇总与总重 / 重心校核", "单位：尺寸 mm · 重量 kg")
    cols_c = [
        ("箱号/名称", 38.0),
        ("类型", 14.0),
        ("内净尺寸 (mm)", 34.0),
        ("载重/上限 (kg)", 28.0),
        ("利用率", 14.0),
        ("重心坐标 (X,Y,Z mm) 与偏移", 58.0),
    ]
    row_h = 6.2
    # Header row
    page.set_fill_rgb(0.93, 0.94, 0.96)
    page.set_stroke_rgb(0.78, 0.81, 0.86)
    page.set_line_width_mm(0.22)
    page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, row_h)
    cx_cur = MARGIN_X_MM
    page.set_fill_rgb(0.16, 0.19, 0.25)
    for col_title, col_w in cols_c:
        page.draw_text_mm(col_title, cx_cur + 1.5, y + 4.2, 6.8, bold=True, max_width_mm=col_w - 3.0)
        cx_cur += col_w
    y += row_h

    for c in crates:
        if y + row_h > max_y:
            page, y = _new_page()
        cog = c.get("center_of_gravity") or {}
        crate_type_lbl = CRATE_TYPE_LABELS.get(str(c.get("crate_type", "")), str(c.get("crate_type_label", "木箱")))
        dims_str = f"{_fmt_num(c.get('inner_length_mm'), 0)}×{_fmt_num(c.get('inner_width_mm'), 0)}×{_fmt_num(c.get('inner_height_mm'), 0)}"
        w_str = f"{_fmt_num(c.get('total_weight_kg'), 2)} / {_fmt_num(c.get('max_payload_kg'), 0)}"
        util_str = f"{_fmt_num(c.get('volume_utilization_pct'), 1)}%"
        cog_str = (
            f"({_fmt_num(cog.get('cog_x_mm'), 0)}, {_fmt_num(cog.get('cog_y_mm'), 0)}, {_fmt_num(cog.get('cog_z_mm'), 0)}) "
            f"偏移X{float(cog.get('offset_x_pct', 0.0)):+.1f}% Y{float(cog.get('offset_y_pct', 0.0)):+.1f}% [{cog.get('balance_label', '')}]"
        )
        vals = [
            f"{c.get('crate_code', '')} {c.get('name', '')}",
            crate_type_lbl,
            dims_str,
            w_str,
            util_str,
            cog_str,
        ]
        page.set_fill_rgb(1.0, 1.0, 1.0)
        page.set_stroke_rgb(0.84, 0.86, 0.90)
        page.set_line_width_mm(0.2)
        page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, row_h)
        cx_cur = MARGIN_X_MM
        page.set_fill_rgb(0.15, 0.18, 0.22)
        for val, (_, col_w) in zip(vals, cols_c):
            page.draw_text_mm(val, cx_cur + 1.5, y + 4.2, 6.6, max_width_mm=col_w - 2.5)
            cx_cur += col_w
        y += row_h
    y += 3.5

    # === 4b. Unplaced Items Alert (if any) ===
    if unplaced:
        box_h = 8.0 + len(unplaced) * 5.8
        if y + box_h > max_y:
            page, y = _new_page()
        page.set_fill_rgb(0.99, 0.92, 0.92)
        page.set_stroke_rgb(0.75, 0.16, 0.14)
        page.set_line_width_mm(0.35)
        page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, box_h)
        page.set_fill_rgb(0.70, 0.12, 0.10)
        page.draw_text_mm(
            f"⚠ 未装入箱件警示（共 {len(unplaced)} 件，系统绝不静默丢件，请加箱或换用更大外箱）：",
            MARGIN_X_MM + 3.0,
            y + 4.8,
            7.8,
            bold=True,
            max_width_mm=CONTENT_W_MM - 6.0,
        )
        uy = y + 9.8
        page.set_fill_rgb(0.25, 0.10, 0.10)
        for u in unplaced:
            line = (
                f"• {u.get('task_code', '')} {u.get('label_name', '')} "
                f"({_fmt_num(u.get('length_mm'), 0)}×{_fmt_num(u.get('width_mm'), 0)}×{_fmt_num(u.get('height_mm'), 0)} mm, "
                f"{_fmt_num(u.get('weight_kg'), 2)} kg)：{u.get('reason', '')} {u.get('suggestion', '')}"
            )
            page.draw_text_mm(line, MARGIN_X_MM + 3.0, uy, 6.6, max_width_mm=CONTENT_W_MM - 6.0)
            uy += 5.5
        y += box_h + 3.5

    # === 5. Layered Top-Down Diagrams ===
    layer_cards: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    for c in crates:
        for lyr in c.get("layers") or []:
            layer_cards.append((c, lyr))

    if layer_cards:
        if y + 72.0 > max_y:
            page, y = _new_page()
        y = _draw_section_heading(
            page,
            y,
            "二、外箱分层俯视图（自下而上按层装箱）",
            f"共 {len(layer_cards)} 层 · 标注任务编号/尺寸/重量/重心",
        )
        card_gap = 4.0
        # 1 card full-width if only 1 layer, otherwise 2-column side-by-side grid
        if len(layer_cards) == 1:
            card_w = CONTENT_W_MM
            card_h = 80.0
            if y + card_h > max_y:
                page, y = _new_page()
            _draw_layer_diagram_card(
                page, MARGIN_X_MM, y, card_w, card_h, layer_cards[0][0], layer_cards[0][1], color_index_by_uid
            )
            y += card_h + 4.5
        else:
            card_w = (CONTENT_W_MM - card_gap) * 0.5
            card_h = 66.0
            for i in range(0, len(layer_cards), 2):
                if y + card_h > max_y:
                    page, y = _new_page()
                c1, l1 = layer_cards[i]
                _draw_layer_diagram_card(
                    page, MARGIN_X_MM, y, card_w, card_h, c1, l1, color_index_by_uid
                )
                if i + 1 < len(layer_cards):
                    c2, l2 = layer_cards[i + 1]
                    _draw_layer_diagram_card(
                        page,
                        MARGIN_X_MM + card_w + card_gap,
                        y,
                        card_w,
                        card_h,
                        c2,
                        l2,
                        color_index_by_uid,
                    )
                y += card_h + 4.0

    # === 6. Item-by-Item Packing Checklist Table (逐件勾选清单) ===
    all_placements: list[Mapping[str, Any]] = []
    for c in crates:
        all_placements.extend(c.get("placements") or [])

    if y + 26.0 > max_y:
        page, y = _new_page()
    y = _draw_section_heading(
        page,
        y,
        "三、逐件装箱勾选清单（含坐标、朝向、堆叠与易碎标记）",
        f"已排入 {len(all_placements)} 件 · 请逐件核对后在 □ 内打勾",
    )

    cols_p = [
        ("核验", 9.0),
        ("箱/层", 14.0),
        ("任务编号 / 单元名称", 40.0),
        ("摆放尺寸 (mm)", 27.0),
        ("坐标 X,Y,Z (mm)", 29.0),
        ("重量(kg)", 15.0),
        ("摆放朝向", 20.0),
        ("朝向/堆叠/易碎标记", 32.0),
    ]
    tbl_hdr_h = 6.2
    tbl_row_h = 6.6

    def _draw_checklist_header(pg: _PdfPageCanvasMm, top_y: float) -> float:
        pg.set_fill_rgb(0.93, 0.94, 0.96)
        pg.set_stroke_rgb(0.76, 0.79, 0.85)
        pg.set_line_width_mm(0.22)
        pg.fill_stroke_rect_mm(MARGIN_X_MM, top_y, CONTENT_W_MM, tbl_hdr_h)
        cx = MARGIN_X_MM
        pg.set_fill_rgb(0.15, 0.18, 0.24)
        for title, w in cols_p:
            pg.draw_text_mm(title, cx + 1.2, top_y + 4.2, 6.6, bold=True, max_width_mm=w - 2.0)
            cx += w
        return top_y + tbl_hdr_h

    y = _draw_checklist_header(page, y)

    for idx, p in enumerate(all_placements):
        if y + tbl_row_h > max_y:
            page, y = _new_page()
            y = _draw_checklist_header(page, y)

        if idx % 2 == 1:
            page.set_fill_rgb(0.985, 0.988, 0.992)
        else:
            page.set_fill_rgb(1.0, 1.0, 1.0)
        page.set_stroke_rgb(0.85, 0.87, 0.91)
        page.set_line_width_mm(0.18)
        page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, tbl_row_h)

        # Checkbox in column 0
        _draw_checkbox(page, MARGIN_X_MM + 2.8, y + 1.7, 3.2)

        crate_layer = f"{p.get('crate_code', '')}-{p.get('layer_code', '')}"
        name_txt = f"{p.get('task_code', '')} {p.get('label_name', '')}".strip()
        dims_txt = (
            f"{_fmt_num(p.get('placed_length_mm'), 0)}×"
            f"{_fmt_num(p.get('placed_width_mm'), 0)}×"
            f"{_fmt_num(p.get('placed_height_mm'), 0)}"
        )
        coord_txt = f"({_fmt_num(p.get('x_mm'), 0)}, {_fmt_num(p.get('y_mm'), 0)}, {_fmt_num(p.get('z_mm'), 0)})"
        weight_txt = f"{_fmt_num(p.get('weight_kg'), 2)}"
        orient_txt = str(p.get("orientation_label") or p.get("orientation_code") or "")

        orule_lbl = ORIENTATION_RULE_LABELS.get(str(p.get("orientation_rule", "")), str(p.get("orientation_rule_label", "")))
        stack_lbl = "可叠" if bool(p.get("stackable", True)) else "禁压"
        frag_lbl = FRAGILITY_LABELS.get(str(p.get("fragility_level", "")), str(p.get("fragility_label", "")))
        marks_txt = f"{orule_lbl} / {stack_lbl} / {frag_lbl}"

        row_vals = [None, crate_layer, name_txt, dims_txt, coord_txt, weight_txt, orient_txt, marks_txt]
        cx = MARGIN_X_MM
        for col_i, (val, (_, col_w)) in enumerate(zip(row_vals, cols_p)):
            if val is not None:
                if col_i == 7 and (not bool(p.get("stackable", True)) or str(p.get("fragility_level", "")) == "high"):
                    page.set_fill_rgb(0.72, 0.18, 0.14)
                else:
                    page.set_fill_rgb(0.14, 0.17, 0.22)
                page.draw_text_mm(val, cx + 1.2, y + 4.4, 6.4, bold=(col_i == 1), max_width_mm=col_w - 2.0)
            cx += col_w
        y += tbl_row_h

    y += 4.5

    # === 7. Filler Material Estimation Table ===
    filler_rows = list(filler_summary.get("materials") or [])
    est_h = 16.0 + len(filler_rows) * 6.0
    if y + est_h > max_y:
        page, y = _new_page()
    y = _draw_section_heading(
        page,
        y,
        "四、填充缓冲材料估算清单（按间隙体积估算）",
        f"总空隙 {_fmt_num(filler_summary.get('total_void_volume_l', 0.0), 1)} L（{_fmt_num(filler_summary.get('total_void_volume_m3', 0.0), 3)} m³）",
    )
    cols_f = [
        ("填充材料项目", 88.0),
        ("估算面积 (㎡)", 30.0),
        ("估算体积 (L)", 34.0),
        ("估算体积 (m³)", 34.0),
    ]
    page.set_fill_rgb(0.93, 0.94, 0.96)
    page.set_stroke_rgb(0.78, 0.81, 0.86)
    page.set_line_width_mm(0.22)
    page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, 6.0)
    cx = MARGIN_X_MM
    page.set_fill_rgb(0.16, 0.19, 0.25)
    for title, w in cols_f:
        page.draw_text_mm(title, cx + 1.5, y + 4.1, 6.8, bold=True, max_width_mm=w - 3.0)
        cx += w
    y += 6.0

    for fm in filler_rows:
        page.set_fill_rgb(1.0, 1.0, 1.0)
        page.set_stroke_rgb(0.85, 0.87, 0.91)
        page.set_line_width_mm(0.18)
        page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, 6.0)
        area_val = fm.get("area_m2")
        area_str = f"{_fmt_num(area_val, 3)}" if area_val is not None else "—"
        vals_f = [
            str(fm.get("name", "")),
            area_str,
            f"{_fmt_num(fm.get('volume_l', 0.0), 2)} L",
            f"{_fmt_num(fm.get('volume_m3', 0.0), 4)} m³",
        ]
        cx = MARGIN_X_MM
        page.set_fill_rgb(0.16, 0.19, 0.24)
        for val, (_, w) in zip(vals_f, cols_f):
            page.draw_text_mm(val, cx + 1.5, y + 4.1, 6.6, max_width_mm=w - 3.0)
            cx += w
        y += 6.0

    y += 5.0

    # === 8. Pre-Packing Verification & Sign-off Box ===
    sign_h = 34.0 + (6.0 if notes else 0.0)
    if y + sign_h > max_y:
        page, y = _new_page()
    y = _draw_section_heading(page, y, "五、装箱前现场复核与签字确认", "装箱作业完成后归档留存")

    page.set_fill_rgb(0.985, 0.988, 0.992)
    page.set_stroke_rgb(0.78, 0.81, 0.86)
    page.set_line_width_mm(0.26)
    box_body_h = 26.5 + (5.5 if notes else 0.0)
    page.fill_stroke_rect_mm(MARGIN_X_MM, y, CONTENT_W_MM, box_body_h)

    checks = [
        "装箱前已逐件复核内箱/囊匣实际外廓尺寸（mm）与外箱内净尺寸一致，无干涉。",
        "已核验全部箱件「此面朝上」「严禁倒置」「不可堆叠」及「易碎/极易碎」标识，重件在下、轻件在上。",
        f"已按件间缓冲间隙 {_fmt_num(gap_mm, 0)} mm 垫放 EPE 隔条与层间垫板，并填实四周及顶部空隙防晃动。",
        "已复核总重未超外箱承重上限（kg），且箱体重心接近中心、封箱锁扣完好。",
    ]
    cy = y + 3.0
    for chk_txt in checks:
        _draw_checkbox(page, MARGIN_X_MM + 3.0, cy, 3.0)
        page.set_fill_rgb(0.18, 0.21, 0.26)
        page.draw_text_mm(chk_txt, MARGIN_X_MM + 7.5, cy + 2.5, 6.9, max_width_mm=CONTENT_W_MM - 10.5)
        cy += 4.6

    if notes:
        page.set_fill_rgb(0.32, 0.36, 0.42)
        page.draw_text_mm(
            f"备注：{notes}",
            MARGIN_X_MM + 3.0,
            cy + 2.5,
            6.8,
            max_width_mm=CONTENT_W_MM - 6.0,
        )
        cy += 5.2

    page.set_fill_rgb(0.15, 0.18, 0.23)
    page.draw_text_mm(
        "装箱执行人：______________      现场复核人：______________      日期：______年____月____日",
        MARGIN_X_MM + 3.0,
        cy + 3.8,
        7.5,
        bold=True,
        max_width_mm=CONTENT_W_MM - 6.0,
    )

    # Draw footers on every page with accurate page X / N
    total_pages = len(doc.pages)
    for p_idx, pg in enumerate(doc.pages, start=1):
        _draw_page_footer(pg, plan_code, p_idx, total_pages, ts)

    pdf_bytes = doc.to_pdf_bytes()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(pdf_bytes)

    return {
        "file_path": str(dest),
        "unit": "mm",
        "weight_unit": "kg",
        "page_count": total_pages,
        "page_width_mm": A4_WIDTH_MM,
        "page_height_mm": A4_HEIGHT_MM,
        "file_size_bytes": len(pdf_bytes),
        "plan_code": plan_code,
        "plan_name": plan_name,
        "shipment_no": shipment_no,
        "crate_count": len(crates),
        "layer_count": len(layer_cards),
        "checklist_item_count": len(all_placements),
        "unplaced_item_count": len(unplaced),
        "verification_passed": bool(verification.get("passed", False)),
        "max_overflow_mm": round(doc.max_overflow_mm, 3),
        "embedded_fonts": doc.embedded_font_names,
        "generated_at": ts,
    }
