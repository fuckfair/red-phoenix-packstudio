"""Box / clamshell case dimension calculator with GB/T 23862 weight-tier recommendations.

All physical dimensions are strictly in millimetres (mm).
Weight is stored in grams (g) at the task boundary and converted cleanly to kilograms (kg)
for GB/T 23862 classification:
  - <= 30 kg:      囊匣 (clamshell_case)
  - 30 - 200 kg:   木箱 (wooden_crate)
  - 200 - 500 kg:  滑木箱 (skid_wooden_crate)
  - > 500 kg:      超档警告 (over_limit)

Every calculation step is returned explicitly in ``formulas`` so the UI and Job Sheet PDF
present transparent, hand-verifiable arithmetic with zero black-box offsets.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

GBT_23862_STANDARD = "GB/T 23862"

BOX_TYPE_META: dict[str, dict[str, Any]] = {
    "clamshell_case": {
        "code": "clamshell_case",
        "label": "囊匣",
        "tier_code": "tier_1_clamshell",
        "tier_range_label": "≤ 30 kg",
        "rank": 1,
        "default_side_buffer_mm": 15.0,
        "default_vertical_buffer_mm": 15.0,
        "default_wall_thickness_mm": 8.0,
        "default_lid_height_ratio": 0.25,
        "description": "适用于 30 kg 及以下轻中型文物，采用无酸纸板/锦盒或泡桐木囊匣结构。",
    },
    "wooden_crate": {
        "code": "wooden_crate",
        "label": "木箱",
        "tier_code": "tier_2_wooden_crate",
        "tier_range_label": "30–200 kg",
        "rank": 2,
        "default_side_buffer_mm": 30.0,
        "default_vertical_buffer_mm": 30.0,
        "default_wall_thickness_mm": 18.0,
        "default_lid_height_ratio": 0.20,
        "description": "适用于 30–200 kg 中大型文物，采用框架多层板或松木箱结构。",
    },
    "skid_wooden_crate": {
        "code": "skid_wooden_crate",
        "label": "滑木箱",
        "tier_code": "tier_3_skid_crate",
        "tier_range_label": "200–500 kg",
        "rank": 3,
        "default_side_buffer_mm": 50.0,
        "default_vertical_buffer_mm": 50.0,
        "default_wall_thickness_mm": 25.0,
        "default_lid_height_ratio": 0.15,
        "description": "适用于 200–500 kg 重型文物，底部配滑木承重梁便于叉车/吊装作业。",
    },
    "over_limit": {
        "code": "over_limit",
        "label": "超档（需专项重型结构箱）",
        "tier_code": "over_limit",
        "tier_range_label": "> 500 kg",
        "rank": 4,
        "default_side_buffer_mm": 60.0,
        "default_vertical_buffer_mm": 60.0,
        "default_wall_thickness_mm": 30.0,
        "default_lid_height_ratio": 0.15,
        "description": "超过 GB/T 23862 滑木箱 500 kg 上限，须专项设计钢木复合箱/重型框架箱并校核吊装承重。",
    },
}

VALID_BOX_TYPES = tuple(BOX_TYPE_META.keys())


def _round_mm(value: float) -> float:
    return round(float(value), 2)


def _validate_positive_mm(value: Any, label: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须为有效数字。") from exc
    if not math.isfinite(v) or v <= 0.0:
        raise ValueError(f"{label}必须大于 0 mm。")
    return _round_mm(v)


def _validate_non_negative_mm(value: Any, label: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label}必须为有效数字。") from exc
    if not math.isfinite(v) or v < 0.0:
        raise ValueError(f"{label}不能为负数。")
    return _round_mm(v)


def _validate_lid_ratio(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("盖高占比必须为有效数字。") from exc
    if not math.isfinite(v) or v < 0.05 or v > 0.90:
        raise ValueError("盖高占比必须在 5%–90%（0.05–0.90）之间。")
    return round(v, 4)


def evaluate_gbt_23862_box_tier(weight_g: float | None) -> dict[str, Any]:
    """Classify task weight according to GB/T 23862 box tiers.

    Tiers:
      - ``<= 30 kg``      -> ``clamshell_case`` (囊匣)
      - ``30 - 200 kg``   -> ``wooden_crate`` (木箱)
      - ``200 - 500 kg``  -> ``skid_wooden_crate`` (滑木箱)
      - ``> 500 kg``      -> ``over_limit`` (超档明确警告)
    """
    if weight_g is None:
        meta = BOX_TYPE_META["clamshell_case"]
        return {
            "standard": GBT_23862_STANDARD,
            "weight_g": None,
            "weight_kg": None,
            "tier_code": "unspecified",
            "tier_range_label": "未填重量",
            "recommended_box_type": meta["code"],
            "recommended_box_label": "囊匣（默认估算）",
            "over_limit": False,
            "default_params_mm": {
                "side_buffer_mm": meta["default_side_buffer_mm"],
                "vertical_buffer_mm": meta["default_vertical_buffer_mm"],
                "wall_thickness_mm": meta["default_wall_thickness_mm"],
                "lid_height_ratio": meta["default_lid_height_ratio"],
            },
            "warnings": [
                {
                    "code": "weight_missing",
                    "level": "warning",
                    "title": "未填写文物重量",
                    "message": "任务尚未填写重量（g），暂按 ≤30 kg 囊匣默认参数估算；请补充文物重量后复核 GB/T 23862 箱型分档。",
                }
            ],
        }

    try:
        w_g = float(weight_g)
    except (TypeError, ValueError) as exc:
        raise ValueError("任务重量（g）必须为有效数字。") from exc
    if not math.isfinite(w_g) or w_g < 0.0:
        raise ValueError("任务重量（g）不能为负数。")

    w_kg = round(w_g / 1000.0, 4)
    warnings: list[dict[str, str]] = []

    if w_kg <= 30.0:
        meta = BOX_TYPE_META["clamshell_case"]
        over_limit = False
    elif w_kg <= 200.0:
        meta = BOX_TYPE_META["wooden_crate"]
        over_limit = False
    elif w_kg <= 500.0:
        meta = BOX_TYPE_META["skid_wooden_crate"]
        over_limit = False
    else:
        meta = BOX_TYPE_META["over_limit"]
        over_limit = True
        warnings.append(
            {
                "code": "weight_over_gbt_23862_limit",
                "level": "danger",
                "title": "超档警告（> 500 kg）",
                "message": (
                    f"当前任务重量 {w_kg:.2f} kg 超过 {GBT_23862_STANDARD} 滑木箱上限（500 kg），"
                    "请采用专用重型框架箱/钢木复合箱，并由结构工程师专项校核承重与吊装方案。"
                ),
            }
        )

    return {
        "standard": GBT_23862_STANDARD,
        "weight_g": round(w_g, 2),
        "weight_kg": w_kg,
        "tier_code": meta["tier_code"],
        "tier_range_label": meta["tier_range_label"],
        "recommended_box_type": meta["code"],
        "recommended_box_label": meta["label"],
        "over_limit": over_limit,
        "default_params_mm": {
            "side_buffer_mm": meta["default_side_buffer_mm"],
            "vertical_buffer_mm": meta["default_vertical_buffer_mm"],
            "wall_thickness_mm": meta["default_wall_thickness_mm"],
            "lid_height_ratio": meta["default_lid_height_ratio"],
        },
        "warnings": warnings,
    }


def calculate_box_dimensions(
    liner_length_mm: float,
    liner_width_mm: float,
    liner_height_mm: float,
    side_buffer_mm: float = 15.0,
    vertical_buffer_mm: float | None = None,
    wall_thickness_mm: float = 8.0,
    lid_height_ratio: float = 0.25,
    weight_g: float | None = None,
    selected_box_type: str | None = None,
    liner_source: str = "manual",
) -> dict[str, Any]:
    """Calculate box/clamshell inner & outer dimensions, lid/base split, and GB/T 23862 tier.

    Exact transparent formulas (all in mm):
      - ``inner_length_mm = liner_length_mm + 2 * side_buffer_mm``
      - ``inner_width_mm  = liner_width_mm  + 2 * side_buffer_mm``
      - ``inner_height_mm = liner_height_mm + 2 * vertical_buffer_mm``
      - ``outer_length_mm = inner_length_mm + 2 * wall_thickness_mm``
      - ``outer_width_mm  = inner_width_mm  + 2 * wall_thickness_mm``
      - ``outer_height_mm = inner_height_mm + 2 * wall_thickness_mm``
      - ``lid_outer_height_mm  = round(outer_height_mm * lid_height_ratio, 2)``
      - ``base_outer_height_mm = round(outer_height_mm - lid_outer_height_mm, 2)``
      - ``lid_inner_height_mm  = round(inner_height_mm * lid_height_ratio, 2)``
      - ``base_inner_height_mm = round(inner_height_mm - lid_inner_height_mm, 2)``
    """
    l0 = _validate_positive_mm(liner_length_mm, "内衬长度")
    w0 = _validate_positive_mm(liner_width_mm, "内衬宽度")
    h0 = _validate_positive_mm(liner_height_mm, "内衬高度")

    b_side = _validate_non_negative_mm(side_buffer_mm, "四周缓冲余量")
    b_vert = (
        b_side
        if vertical_buffer_mm is None
        else _validate_non_negative_mm(vertical_buffer_mm, "上下缓冲余量")
    )
    wall = _validate_non_negative_mm(wall_thickness_mm, "箱壁厚度")
    ratio = _validate_lid_ratio(lid_height_ratio)

    tier = evaluate_gbt_23862_box_tier(weight_g)
    warnings: list[dict[str, str]] = list(tier["warnings"])

    effective_box_type = tier["recommended_box_type"]
    if selected_box_type is not None and str(selected_box_type).strip():
        candidate = str(selected_box_type).strip()
        if candidate not in BOX_TYPE_META:
            raise ValueError(
                f"不支持的箱型代码：{candidate!r}（支持：{', '.join(VALID_BOX_TYPES)}）。"
            )
        effective_box_type = candidate

    selected_meta = BOX_TYPE_META[effective_box_type]
    rec_meta = BOX_TYPE_META[tier["recommended_box_type"]]
    if tier["weight_kg"] is not None and selected_meta["rank"] < rec_meta["rank"]:
        warnings.append(
            {
                "code": "box_type_below_gbt_23862_tier",
                "level": "warning",
                "title": "所选箱型低于 GB/T 23862 建议档位",
                "message": (
                    f"任务重量 {tier['weight_kg']:.2f} kg 对应 {GBT_23862_STANDARD} 建议箱型为「{rec_meta['label']}」，"
                    f"当前选定「{selected_meta['label']}」承载等级偏低，请复核箱体结构强度。"
                ),
            }
        )

    inner_l = _round_mm(l0 + 2.0 * b_side)
    inner_w = _round_mm(w0 + 2.0 * b_side)
    inner_h = _round_mm(h0 + 2.0 * b_vert)

    outer_l = _round_mm(inner_l + 2.0 * wall)
    outer_w = _round_mm(inner_w + 2.0 * wall)
    outer_h = _round_mm(inner_h + 2.0 * wall)

    lid_outer_h = _round_mm(outer_h * ratio)
    base_outer_h = _round_mm(outer_h - lid_outer_h)
    lid_inner_h = _round_mm(inner_h * ratio)
    base_inner_h = _round_mm(inner_h - lid_inner_h)

    ratio_pct = round(ratio * 100.0, 1)
    uniform_buffer = abs(b_side - b_vert) < 1e-6

    formulas = [
        {
            "key": "inner_length_mm",
            "label": "箱体内长",
            "expression": f"内衬长 {l0:.2f} + 2 × 四周余量 {b_side:.2f} = {inner_l:.2f} mm",
            "result_mm": inner_l,
        },
        {
            "key": "inner_width_mm",
            "label": "箱体内宽",
            "expression": f"内衬宽 {w0:.2f} + 2 × 四周余量 {b_side:.2f} = {inner_w:.2f} mm",
            "result_mm": inner_w,
        },
        {
            "key": "inner_height_mm",
            "label": "箱体内高",
            "expression": f"内衬高 {h0:.2f} + 2 × 上下余量 {b_vert:.2f} = {inner_h:.2f} mm",
            "result_mm": inner_h,
        },
        {
            "key": "outer_length_mm",
            "label": "箱体外长",
            "expression": (
                f"内衬长 {l0:.2f} + 2 × 四周余量 {b_side:.2f} + 2 × 壁厚 {wall:.2f} "
                f"= 内长 {inner_l:.2f} + 2 × {wall:.2f} = {outer_l:.2f} mm"
            ),
            "result_mm": outer_l,
        },
        {
            "key": "outer_width_mm",
            "label": "箱体外宽",
            "expression": (
                f"内衬宽 {w0:.2f} + 2 × 四周余量 {b_side:.2f} + 2 × 壁厚 {wall:.2f} "
                f"= 内宽 {inner_w:.2f} + 2 × {wall:.2f} = {outer_w:.2f} mm"
            ),
            "result_mm": outer_w,
        },
        {
            "key": "outer_height_mm",
            "label": "箱体外高",
            "expression": (
                f"内衬高 {h0:.2f} + 2 × 上下余量 {b_vert:.2f} + 2 × 壁厚 {wall:.2f} "
                f"= 内高 {inner_h:.2f} + 2 × {wall:.2f} = {outer_h:.2f} mm"
            ),
            "result_mm": outer_h,
        },
        {
            "key": "lid_outer_height_mm",
            "label": "箱盖外高",
            "expression": f"箱体外高 {outer_h:.2f} × 盖高占比 {ratio_pct:.1f}% = {lid_outer_h:.2f} mm",
            "result_mm": lid_outer_h,
        },
        {
            "key": "base_outer_height_mm",
            "label": "箱身外高",
            "expression": f"箱体外高 {outer_h:.2f} − 箱盖外高 {lid_outer_h:.2f} = {base_outer_h:.2f} mm",
            "result_mm": base_outer_h,
        },
    ]

    return {
        "unit": "mm",
        "standard": GBT_23862_STANDARD,
        "liner_source": str(liner_source or "manual").strip() or "manual",
        "inputs": {
            "liner_length_mm": l0,
            "liner_width_mm": w0,
            "liner_height_mm": h0,
            "side_buffer_mm": b_side,
            "vertical_buffer_mm": b_vert,
            "uniform_buffer": uniform_buffer,
            "wall_thickness_mm": wall,
            "lid_height_ratio": ratio,
            "lid_height_pct": ratio_pct,
        },
        "inner_mm": {
            "length_mm": inner_l,
            "width_mm": inner_w,
            "height_mm": inner_h,
        },
        "outer_mm": {
            "length_mm": outer_l,
            "width_mm": outer_w,
            "height_mm": outer_h,
        },
        "lid_split_mm": {
            "lid_height_ratio": ratio,
            "lid_height_pct": ratio_pct,
            "lid_outer_height_mm": lid_outer_h,
            "base_outer_height_mm": base_outer_h,
            "lid_inner_height_mm": lid_inner_h,
            "base_inner_height_mm": base_inner_h,
        },
        "weight_g": tier["weight_g"],
        "weight_kg": tier["weight_kg"],
        "tier_code": tier["tier_code"],
        "tier_range_label": tier["tier_range_label"],
        "recommended_box_type": tier["recommended_box_type"],
        "recommended_box_label": tier["recommended_box_label"],
        "selected_box_type": effective_box_type,
        "selected_box_label": selected_meta["label"],
        "over_limit": tier["over_limit"],
        "warnings": warnings,
        "formulas": formulas,
    }


def extract_box_summary_for_display(box_design: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Normalize a stored box_design dict for PDF / BOM rendering."""
    if not isinstance(box_design, Mapping):
        return None
    outer = box_design.get("outer_mm")
    inner = box_design.get("inner_mm")
    inputs = box_design.get("inputs")
    if not isinstance(outer, Mapping) or not isinstance(inner, Mapping) or not isinstance(inputs, Mapping):
        return None
    return dict(box_design)
