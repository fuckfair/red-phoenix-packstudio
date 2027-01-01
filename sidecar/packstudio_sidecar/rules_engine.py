"""Material-saving rules and design rationality checks for PackStudio (millimetres only).

Pure rules: suggestions and checks. This module never writes drawings, DXF geometry,
or design parameters. Adopting a scheme is done by the caller through the existing
parameter save path.
"""

from __future__ import annotations

import math
from typing import Any, Mapping, Sequence

import numpy as np

from .nesting import (
    _point_in_polygon,
    _segments_intersect,
    nest_layers_on_sheets,
)

MM2_PER_M2 = 1_000_000.0

DEFAULT_THRESHOLDS: dict[str, Any] = {
    "gap_min_mm": 2.0,
    "gap_max_mm": 15.0,
    "remnant_min_mm": 200.0,
    "height_mismatch_tolerance_mm": 0.5,
    "common_edge_gap_mm": None,
    "sheet_specs_mm": [[2000.0, 1200.0], [1200.0, 1000.0], [600.0, 400.0]],
}


def normalize_thresholds(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Merge operator-configured thresholds over the built-in defaults. All lengths are mm."""
    src = dict(raw or {})
    gap_min = float(src.get("gap_min_mm", DEFAULT_THRESHOLDS["gap_min_mm"]))
    gap_max = float(src.get("gap_max_mm", DEFAULT_THRESHOLDS["gap_max_mm"]))
    remnant_min = float(src.get("remnant_min_mm", DEFAULT_THRESHOLDS["remnant_min_mm"]))
    height_tol = float(
        src.get("height_mismatch_tolerance_mm", DEFAULT_THRESHOLDS["height_mismatch_tolerance_mm"])
    )
    if not all(math.isfinite(v) for v in (gap_min, gap_max, remnant_min, height_tol)):
        raise ValueError("规则阈值必须为有限毫米数值。")
    if gap_min < 0.0 or gap_max <= gap_min:
        raise ValueError("间隙阈值须满足 0 ≤ 过小阈值 < 过大阈值（mm）。")
    if remnant_min <= 0.0:
        raise ValueError("余料最小边长必须大于 0 mm。")
    if height_tol < 0.0:
        raise ValueError("分层总高允差必须为非负毫米数值。")

    raw_common = src.get("common_edge_gap_mm", DEFAULT_THRESHOLDS["common_edge_gap_mm"])
    common_edge: float | None
    if raw_common is None or raw_common == "":
        common_edge = None
    else:
        common_edge = float(raw_common)
        if not math.isfinite(common_edge) or common_edge < 0.0:
            raise ValueError("共边间距阈值必须为非负毫米数值，或留空以使用刀宽补偿。")

    specs_in = src.get("sheet_specs_mm", DEFAULT_THRESHOLDS["sheet_specs_mm"])
    sheet_specs: list[list[float]] = []
    seen: set[tuple[float, float]] = set()
    for item in specs_in or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            raise ValueError("板材规格须为 [长 mm, 宽 mm] 列表。")
        length_mm = float(item[0])
        width_mm = float(item[1])
        if not math.isfinite(length_mm) or not math.isfinite(width_mm) or length_mm <= 0 or width_mm <= 0:
            raise ValueError("板材规格的长和宽必须大于 0 mm。")
        key = (round(length_mm, 3), round(width_mm, 3))
        if key in seen:
            continue
        seen.add(key)
        sheet_specs.append([key[0], key[1]])
    if not sheet_specs:
        raise ValueError("至少配置一种板材规格（mm）。")

    return {
        "gap_min_mm": round(gap_min, 4),
        "gap_max_mm": round(gap_max, 4),
        "remnant_min_mm": round(remnant_min, 4),
        "height_mismatch_tolerance_mm": round(height_tol, 4),
        "common_edge_gap_mm": None if common_edge is None else round(common_edge, 4),
        "sheet_specs_mm": sheet_specs,
    }


def _fmt_thickness(thickness_mm: float) -> str:
    value = float(thickness_mm)
    if abs(value - round(value)) < 1e-6:
        return str(int(round(value)))
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text


def stack_label(thickness_mm: float, layer_count: int) -> str:
    token = _fmt_thickness(thickness_mm)
    count = max(1, int(layer_count))
    if count == 1:
        return token
    return "+".join([token] * count)


def _layer_count_for(height_mm: float, thickness_mm: float) -> int:
    height = float(height_mm)
    thickness = float(thickness_mm)
    if not math.isfinite(height) or height <= 0.0:
        raise ValueError("器物高度必须为大于 0 的毫米数值。")
    if not math.isfinite(thickness) or thickness <= 0.0:
        raise ValueError("材料板厚必须为大于 0 的毫米数值。")
    return max(1, int(math.ceil(height / thickness - 1e-9)))


def _closed_polyline(raw: Sequence[Sequence[float]]) -> list[list[float]]:
    pts = [[round(float(p[0]), 4), round(float(p[1]), 4)] for p in raw]
    if len(pts) >= 2 and abs(pts[0][0] - pts[-1][0]) < 1e-6 and abs(pts[0][1] - pts[-1][1]) < 1e-6:
        pts = pts[:-1]
    if len(pts) < 3:
        raise ValueError("切割轮廓至少需要 3 个不重合顶点。")
    return pts


def _polyline_bbox(poly: Sequence[Sequence[float]]) -> tuple[float, float, float]:
    xs = [float(p[0]) for p in poly]
    ys = [float(p[1]) for p in poly]
    width = max(xs) - min(xs)
    height = max(ys) - min(ys)
    area = 0.0
    n = len(poly)
    for i in range(n):
        x1, y1 = float(poly[i][0]), float(poly[i][1])
        x2, y2 = float(poly[(i + 1) % n][0]), float(poly[(i + 1) % n][1])
        area += x1 * y2 - x2 * y1
    return width, height, abs(area) * 0.5


def _repeat_layers(cut_polyline: Sequence[Sequence[float]], layer_count: int, thickness_mm: float) -> list[dict[str, Any]]:
    poly = _closed_polyline(cut_polyline)
    layers: list[dict[str, Any]] = []
    for index in range(1, layer_count + 1):
        layers.append(
            {
                "layer_index": index,
                "layer_code": f"L{index}",
                "thickness_mm": round(float(thickness_mm), 4),
                "offset_mm": 0.0,
                "scale_ratio": 1.0,
                "z_start_mm": round((index - 1) * float(thickness_mm), 4),
                "z_end_mm": round(index * float(thickness_mm), 4),
                "polyline_mm": poly,
                "support_blocks": [],
            }
        )
    return layers


def _scheme_from_nest(
    *,
    nesting: Mapping[str, Any],
    thickness_mm: float,
    layer_count: int,
    rotation_mode: str,
    rotation_deg: int | None,
    sheet_length_mm: float,
    sheet_width_mm: float,
    unit_price_cny_m2: float | None,
    part_width_mm: float,
    part_height_mm: float,
    part_area_mm2: float,
    is_current: bool,
) -> dict[str, Any]:
    sheet_count = int(nesting.get("sheet_count") or 0)
    unplaced = int(nesting.get("unplaced_count") or 0)
    feasible = unplaced == 0 and sheet_count > 0 and int(nesting.get("placed_count") or 0) == layer_count
    sheet_area = float(sheet_length_mm) * float(sheet_width_mm)
    consumable = sheet_count * sheet_area
    contour_area = float(nesting.get("total_contour_area_mm2") or 0.0)
    utilization = (contour_area / consumable * 100.0) if consumable > 0 else 0.0
    price = None if unit_price_cny_m2 is None else float(unit_price_cny_m2)
    cost = None if price is None else consumable / MM2_PER_M2 * price
    label = stack_label(thickness_mm, layer_count)
    rot_label = "自动 0/90" if rotation_mode == "auto" else f"{int(rotation_deg or 0)}°"
    scheme_id = f"t{ _fmt_thickness(thickness_mm) }-r{rot_label}-s{sheet_length_mm:.0f}x{sheet_width_mm:.0f}"
    return {
        "scheme_id": scheme_id,
        "stack_label": label,
        "sheet_thickness_mm": round(float(thickness_mm), 4),
        "layer_count": layer_count,
        "total_stack_height_mm": round(layer_count * float(thickness_mm), 4),
        "rotation_mode": rotation_mode,
        "rotation_deg": None if rotation_mode == "auto" else int(rotation_deg or 0),
        "rotation_label": rot_label,
        "sheet_length_mm": round(float(sheet_length_mm), 4),
        "sheet_width_mm": round(float(sheet_width_mm), 4),
        "sheet_label": f"{sheet_length_mm:.0f}×{sheet_width_mm:.0f} mm",
        "sheet_count": sheet_count,
        "feasible": feasible,
        "unplaced_count": unplaced,
        "part_width_mm": round(part_width_mm, 3),
        "part_height_mm": round(part_height_mm, 3),
        "part_area_mm2": round(part_area_mm2, 3),
        "contour_area_mm2": round(contour_area, 3),
        "sheet_area_mm2": round(sheet_area, 3),
        "consumable_area_mm2": round(consumable, 3),
        "consumable_area_m2": round(consumable / MM2_PER_M2, 6),
        "utilization_pct": round(utilization, 2),
        "unit_price_cny_m2": None if price is None else round(price, 4),
        "material_cost_cny": None if cost is None else round(cost, 4),
        "is_current": bool(is_current),
        "is_recommended": False,
        "formula": (
            f"耗材面积 = {sheet_count} × {sheet_length_mm:.0f} × {sheet_width_mm:.0f} "
            f"= {consumable:.0f} mm²；"
            + (
                f"材料成本 = {consumable / MM2_PER_M2:.6f} ㎡ × {price:.2f} 元/㎡"
                if price is not None
                else "未设单价，按耗材面积比较"
            )
        ),
    }


def _rotation_cases(current_mode: str, current_deg: int | None) -> list[tuple[str, int | None]]:
    cases = [("fixed", 0), ("fixed", 90)]
    if current_mode == "auto":
        cases.append(("auto", None))
    elif current_deg not in (0, 90):
        cases.append(("auto", None))
    return cases


def _is_same_sheet(a_l: float, a_w: float, b_l: float, b_w: float) -> bool:
    return abs(a_l - b_l) < 0.05 and abs(a_w - b_w) < 0.05


def _recommend(schemes: list[dict[str, Any]]) -> dict[str, Any]:
    def sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        cost = item["material_cost_cny"]
        cost_key = float(cost) if cost is not None else float(item["consumable_area_mm2"]) / MM2_PER_M2
        return (
            0 if item["feasible"] else 1,
            cost_key,
            float(item["consumable_area_mm2"]),
            int(item["sheet_count"]),
            int(item["layer_count"]),
            -float(item["utilization_pct"]),
        )

    ordered = sorted(schemes, key=sort_key)
    winner = ordered[0]
    winner["is_recommended"] = True
    runner = ordered[1] if len(ordered) > 1 else None
    if not winner["feasible"]:
        reason = (
            f"没有可完整排下的方案。相对最接近的是「{winner['stack_label']} / {winner['rotation_label']} / "
            f"{winner['sheet_label']}」，仍有 {winner['unplaced_count']} 件未能排入。规则引擎未改图纸。"
        )
    elif winner["is_current"]:
        cost_bit = (
            f"，材料成本 ¥{winner['material_cost_cny']:.2f}"
            if winner["material_cost_cny"] is not None
            else ""
        )
        reason = (
            f"当前方案已是最省：{winner['stack_label']}，旋转 {winner['rotation_label']}，"
            f"{winner['sheet_label']} × {winner['sheet_count']} 张，"
            f"利用率 {winner['utilization_pct']:.2f}%{cost_bit}。建议保持原方案。"
        )
    else:
        bits = [
            f"推荐「{winner['stack_label']}」",
            f"旋转 {winner['rotation_label']}",
            f"板材 {winner['sheet_label']}",
            f"{winner['sheet_count']} 张",
            f"耗材 {winner['consumable_area_m2']:.4f} ㎡",
            f"利用率 {winner['utilization_pct']:.2f}%",
        ]
        if winner["material_cost_cny"] is not None:
            bits.append(f"材料成本 ¥{winner['material_cost_cny']:.2f}")
        reason = "，".join(bits) + "。"
        if runner and runner["feasible"] and runner["material_cost_cny"] is not None and winner["material_cost_cny"] is not None:
            delta = float(runner["material_cost_cny"]) - float(winner["material_cost_cny"])
            if delta > 0.004:
                reason += f" 比次优方案「{runner['stack_label']} / {runner['rotation_label']}」少 ¥{delta:.2f}。"
            elif int(winner["sheet_count"]) < int(runner["sheet_count"]):
                reason += f" 与次优方案成本相同，少用 {int(runner['sheet_count']) - int(winner['sheet_count'])} 张板。"
            elif int(winner["layer_count"]) < int(runner["layer_count"]):
                reason += " 耗材成本相同，层数更少，切割更少。"
        reason += " 规则引擎只给建议，采纳后才按现有参数保存并重算，不会自动改图纸。"
    return {"scheme_id": winner["scheme_id"], "reason": reason}


def compare_material_schemes(
    cut_polyline_mm: Sequence[Sequence[float]],
    artifact_height_mm: float,
    thickness_specs_mm: Sequence[float],
    current_thickness_mm: float,
    sheet_length_mm: float,
    sheet_width_mm: float,
    margin_mm: float = 0.0,
    part_gap_mm: float = 0.0,
    kerf_mm: float = 0.0,
    unit_price_cny_m2: float | None = None,
    sheet_specs_mm: Sequence[Sequence[float]] | None = None,
    max_thickness_mm: float | None = None,
    current_rotation_mode: str = "auto",
    current_rotation_deg: int | None = None,
    thresholds: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Trial-nest thickness stacks, 0/90 rotation, and sheet sizes. Does not modify geometry."""
    poly = _closed_polyline(cut_polyline_mm)
    part_w, part_h, part_area = _polyline_bbox(poly)
    height = float(artifact_height_mm)
    current_t = float(current_thickness_mm)
    cfg = normalize_thresholds(thresholds)
    specs = [float(v) for v in (thickness_specs_mm or []) if float(v) > 0.0]
    if current_t > 0.0 and not any(abs(v - current_t) < 1e-6 for v in specs):
        specs.append(current_t)
    if max_thickness_mm is not None and float(max_thickness_mm) > 0.0:
        limit = float(max_thickness_mm)
        specs = [v for v in specs if v <= limit + 1e-6]
    specs = sorted({round(v, 4) for v in specs})
    if len(specs) < 1:
        raise ValueError("没有可用的板厚规格，无法试算省料方案。")

    sheets: list[tuple[float, float]] = [(float(sheet_length_mm), float(sheet_width_mm))]
    extra_specs = sheet_specs_mm if sheet_specs_mm is not None else cfg["sheet_specs_mm"]
    for item in extra_specs:
        pair = (float(item[0]), float(item[1]))
        if not any(_is_same_sheet(pair[0], pair[1], s[0], s[1]) for s in sheets):
            sheets.append(pair)

    mode = str(current_rotation_mode or "auto")
    rotations = _rotation_cases(mode, current_rotation_deg)
    price = None if unit_price_cny_m2 is None else float(unit_price_cny_m2)
    schemes: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(thickness: float, rotation_mode: str, rotation_deg: int | None, sheet: tuple[float, float]) -> None:
        count = _layer_count_for(height, thickness)
        layers = _repeat_layers(poly, count, thickness)
        forced = None if rotation_mode == "auto" else int(rotation_deg or 0)
        allow = rotation_mode == "auto"
        nesting = nest_layers_on_sheets(
            layers=layers,
            sheet_length_mm=sheet[0],
            sheet_width_mm=sheet[1],
            margin_mm=float(margin_mm),
            part_gap_mm=float(part_gap_mm),
            kerf_mm=float(kerf_mm),
            allow_rotation=allow,
            forced_rotation_deg=forced,
        )
        is_current = (
            abs(thickness - current_t) < 1e-6
            and _is_same_sheet(sheet[0], sheet[1], float(sheet_length_mm), float(sheet_width_mm))
            and (
                (mode == "auto" and rotation_mode == "auto")
                or (mode == "fixed" and rotation_mode == "fixed" and int(rotation_deg or 0) == int(current_rotation_deg or 0))
            )
        )
        scheme = _scheme_from_nest(
            nesting=nesting,
            thickness_mm=thickness,
            layer_count=count,
            rotation_mode=rotation_mode,
            rotation_deg=rotation_deg,
            sheet_length_mm=sheet[0],
            sheet_width_mm=sheet[1],
            unit_price_cny_m2=price,
            part_width_mm=part_w,
            part_height_mm=part_h,
            part_area_mm2=part_area,
            is_current=is_current,
        )
        if scheme["scheme_id"] in seen:
            return
        seen.add(scheme["scheme_id"])
        schemes.append(scheme)

    current_sheet = sheets[0]
    for thickness in specs:
        for rotation_mode, rotation_deg in rotations:
            if rotation_mode == "auto" and abs(thickness - current_t) > 1e-6:
                continue
            _add(thickness, rotation_mode, rotation_deg, current_sheet)
    for sheet in sheets[1:]:
        for rotation_mode, rotation_deg in (("fixed", 0), ("fixed", 90)):
            _add(current_t, rotation_mode, rotation_deg, sheet)

    if not schemes:
        raise ValueError("没有可试算的省料方案。")
    recommendation = _recommend(schemes)
    thickness_labels = []
    for item in schemes:
        if item["stack_label"] not in thickness_labels and abs(item["sheet_length_mm"] - current_sheet[0]) < 0.05:
            thickness_labels.append(item["stack_label"])
    return {
        "unit": "mm",
        "engine": "rules",
        "mutates_drawing": False,
        "artifact_height_mm": round(height, 4),
        "part_width_mm": round(part_w, 3),
        "part_height_mm": round(part_h, 3),
        "part_area_mm2": round(part_area, 3),
        "thickness_stacks": thickness_labels,
        "scheme_count": len(schemes),
        "schemes": schemes,
        "recommended_scheme_id": recommendation["scheme_id"],
        "recommendation_reason": recommendation["reason"],
    }


def _task_uses_thickness(task: Mapping[str, Any], thickness_mm: float) -> bool:
    current = float(task["current_thickness_mm"])
    if abs(current - thickness_mm) < 1e-6:
        return True
    specs = task.get("thickness_specs_mm") or []
    return any(abs(float(item) - thickness_mm) < 1e-6 for item in specs)


def _batch_assignment(tasks: Sequence[Mapping[str, Any]], thickness_mm: float | None) -> list[float]:
    chosen: list[float] = []
    for task in tasks:
        current = float(task["current_thickness_mm"])
        if thickness_mm is None or not _task_uses_thickness(task, thickness_mm):
            chosen.append(current)
        else:
            chosen.append(float(thickness_mm))
    return chosen


def _batch_stack_label(tasks: Sequence[Mapping[str, Any]], thicknesses: Sequence[float]) -> str:
    labels: list[str] = []
    for task, thickness in zip(tasks, thicknesses):
        count = _layer_count_for(float(task["artifact_height_mm"]), thickness)
        label = stack_label(thickness, count)
        if label not in labels:
            labels.append(label)
    if len(labels) == 1:
        return labels[0]
    return " / ".join(labels)


def compare_batch_schemes(
    tasks: Sequence[Mapping[str, Any]],
    sheet_length_mm: float,
    sheet_width_mm: float,
    margin_mm: float = 0.0,
    part_gap_mm: float = 0.0,
    kerf_mm: float = 0.0,
    sheet_specs_mm: Sequence[Sequence[float]] | None = None,
    max_thickness_mm: float | None = None,
    current_rotation_mode: str = "auto",
    current_rotation_deg: int | None = None,
    thresholds: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Trial-nest a batch across thickness stacks, 0/90 rotation, and sheet sizes.

    Each task's cut outline is repeated, not refit. Nothing is written back.
    """
    from .multi_nesting import nest_multi_task_layers

    if not tasks:
        raise ValueError("参与拼板的任务列表为空，无法试算省料方案。")
    prepared: list[dict[str, Any]] = []
    for raw in tasks:
        poly = _closed_polyline(raw.get("cut_polyline_mm") or [])
        height = float(raw["artifact_height_mm"])
        current = float(raw["current_thickness_mm"])
        if current <= 0.0:
            raise ValueError(f"任务 {raw.get('task_code') or raw.get('task_id')} 的板厚无效。")
        specs = [float(v) for v in (raw.get("thickness_specs_mm") or []) if float(v) > 0.0]
        if not any(abs(v - current) < 1e-6 for v in specs):
            specs.append(current)
        prepared.append(
            {
                "task_id": raw.get("task_id"),
                "task_code": str(raw.get("task_code") or ""),
                "artifact_name": str(raw.get("artifact_name") or ""),
                "version_no": int(raw.get("version_no") or 1),
                "status": str(raw.get("status") or "designing"),
                "artifact_height_mm": height,
                "current_thickness_mm": current,
                "thickness_specs_mm": specs,
                "cut_polyline_mm": poly,
                "material": dict(raw.get("material") or {}),
                "unit_price_cny_m2": raw.get("unit_price_cny_m2"),
            }
        )

    cfg = normalize_thresholds(thresholds)
    candidates: list[float] = []
    for task in prepared:
        for thickness in task["thickness_specs_mm"]:
            if max_thickness_mm is not None and float(thickness) > float(max_thickness_mm) + 1e-6:
                if abs(float(thickness) - float(task["current_thickness_mm"])) > 1e-6:
                    continue
            if not any(abs(thickness - seen) < 1e-6 for seen in candidates):
                candidates.append(float(thickness))
    if not candidates:
        raise ValueError("没有可用的板厚规格，无法试算省料方案。")

    sheets: list[tuple[float, float]] = [(float(sheet_length_mm), float(sheet_width_mm))]
    extra_specs = sheet_specs_mm if sheet_specs_mm is not None else cfg["sheet_specs_mm"]
    for item in extra_specs:
        pair = (float(item[0]), float(item[1]))
        if not any(_is_same_sheet(pair[0], pair[1], s[0], s[1]) for s in sheets):
            sheets.append(pair)

    mode = str(current_rotation_mode or "auto")
    rotations = _rotation_cases(mode, current_rotation_deg)
    any_price = any(task.get("unit_price_cny_m2") is not None or (task["material"] or {}).get("unit_price_cny_m2") is not None for task in prepared)
    schemes: list[dict[str, Any]] = []
    seen: set[str] = set()
    current_thicknesses = _batch_assignment(prepared, None)

    def _nest_one(
        thicknesses: list[float],
        rotation_mode: str,
        rotation_deg: int | None,
        sheet: tuple[float, float],
        is_current_assignment: bool,
    ) -> None:
        payloads = []
        task_rows = []
        layer_total = 0
        for task, thickness in zip(prepared, thicknesses):
            count = _layer_count_for(float(task["artifact_height_mm"]), thickness)
            layer_total += count
            layers = _repeat_layers(task["cut_polyline_mm"], count, thickness)
            material = dict(task["material"])
            if task.get("unit_price_cny_m2") is not None and material.get("unit_price_cny_m2") is None:
                material["unit_price_cny_m2"] = task["unit_price_cny_m2"]
            payloads.append(
                {
                    "task_id": task["task_id"],
                    "task_code": task["task_code"],
                    "artifact_name": task["artifact_name"],
                    "version_no": task["version_no"],
                    "status": task["status"],
                    "sheet_thickness_mm": thickness,
                    "material": material,
                    "layers": layers,
                }
            )
            task_rows.append(
                {
                    "task_id": task["task_id"],
                    "task_code": task["task_code"],
                    "sheet_thickness_mm": round(float(thickness), 4),
                    "layer_count": count,
                    "stack_label": stack_label(thickness, count),
                }
            )
        forced = None if rotation_mode == "auto" else int(rotation_deg or 0)
        nesting = nest_multi_task_layers(
            tasks=payloads,
            sheet_length_mm=sheet[0],
            sheet_width_mm=sheet[1],
            margin_mm=float(margin_mm),
            part_gap_mm=float(part_gap_mm),
            kerf_mm=float(kerf_mm),
            allow_rotation=rotation_mode == "auto",
            forced_rotation_deg=forced,
        )
        sheet_count = int(nesting.get("total_sheet_count") or 0)
        unplaced = int(nesting.get("total_unplaced_count") or 0)
        feasible = unplaced == 0 and sheet_count > 0
        sheet_area = float(sheet[0]) * float(sheet[1])
        consumable = float(nesting.get("total_allocated_area_mm2") or (sheet_count * sheet_area))
        contour_area = float(nesting.get("total_contour_area_mm2") or 0.0)
        utilization = (contour_area / consumable * 100.0) if consumable > 0 else 0.0
        cost = float(nesting["total_material_cost_cny"]) if any_price else None
        label = _batch_stack_label(prepared, thicknesses)
        rot_label = "自动 0/90" if rotation_mode == "auto" else f"{int(rotation_deg or 0)}°"
        thick_key = "-".join(f"{value:.4f}" for value in thicknesses)
        scheme_id = f"b{thick_key}-r{rot_label}-s{sheet[0]:.0f}x{sheet[1]:.0f}"
        is_current = (
            is_current_assignment
            and _is_same_sheet(sheet[0], sheet[1], float(sheet_length_mm), float(sheet_width_mm))
            and (
                (mode == "auto" and rotation_mode == "auto")
                or (
                    mode == "fixed"
                    and rotation_mode == "fixed"
                    and int(rotation_deg or 0) == int(current_rotation_deg or 0)
                )
            )
        )
        if scheme_id in seen:
            return
        seen.add(scheme_id)
        representative = thicknesses[0] if thicknesses and all(abs(v - thicknesses[0]) < 1e-6 for v in thicknesses) else None
        schemes.append(
            {
                "scheme_id": scheme_id,
                "stack_label": label,
                "sheet_thickness_mm": None if representative is None else round(float(representative), 4),
                "layer_count": layer_total,
                "total_stack_height_mm": None,
                "rotation_mode": rotation_mode,
                "rotation_deg": None if rotation_mode == "auto" else int(rotation_deg or 0),
                "rotation_label": rot_label,
                "sheet_length_mm": round(float(sheet[0]), 4),
                "sheet_width_mm": round(float(sheet[1]), 4),
                "sheet_label": f"{sheet[0]:.0f}×{sheet[1]:.0f} mm",
                "sheet_count": sheet_count,
                "feasible": feasible,
                "unplaced_count": unplaced,
                "part_width_mm": None,
                "part_height_mm": None,
                "part_area_mm2": None,
                "contour_area_mm2": round(contour_area, 3),
                "sheet_area_mm2": round(sheet_area, 3),
                "consumable_area_mm2": round(consumable, 3),
                "consumable_area_m2": round(consumable / MM2_PER_M2, 6),
                "utilization_pct": round(utilization, 2),
                "unit_price_cny_m2": None,
                "material_cost_cny": None if cost is None else round(cost, 4),
                "is_current": is_current,
                "is_recommended": False,
                "task_thicknesses": task_rows,
                "formula": (
                    f"耗材面积 = 各板张数 × {sheet[0]:.0f} × {sheet[1]:.0f} = {consumable:.0f} mm²；"
                    + (
                        f"材料成本 ¥{cost:.2f}（仅材料）"
                        if cost is not None
                        else "未设单价，按耗材面积比较"
                    )
                ),
            }
        )

    current_sheet = sheets[0]
    for rotation_mode, rotation_deg in rotations:
        _nest_one(current_thicknesses, rotation_mode, rotation_deg, current_sheet, True)
    for thickness in candidates:
        assignment = _batch_assignment(prepared, thickness)
        if all(abs(a - b) < 1e-6 for a, b in zip(assignment, current_thicknesses)):
            continue
        for rotation_mode, rotation_deg in (("fixed", 0), ("fixed", 90)):
            _nest_one(assignment, rotation_mode, rotation_deg, current_sheet, False)
    for sheet in sheets[1:]:
        for rotation_mode, rotation_deg in (("fixed", 0), ("fixed", 90)):
            _nest_one(current_thicknesses, rotation_mode, rotation_deg, sheet, True)

    if not schemes:
        raise ValueError("没有可试算的省料方案。")
    recommendation = _recommend(schemes)
    thickness_labels: list[str] = []
    for item in schemes:
        if item["stack_label"] not in thickness_labels and abs(item["sheet_length_mm"] - current_sheet[0]) < 0.05:
            thickness_labels.append(item["stack_label"])
    return {
        "unit": "mm",
        "engine": "rules",
        "mutates_drawing": False,
        "scope": "batch",
        "task_count": len(prepared),
        "thickness_stacks": thickness_labels,
        "scheme_count": len(schemes),
        "schemes": schemes,
        "recommended_scheme_id": recommendation["scheme_id"],
        "recommendation_reason": recommendation["reason"],
    }


def _rects_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float], eps: float = 1e-6) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return ax0 < bx1 - eps and ax1 > bx0 + eps and ay0 < by1 - eps and ay1 > by0 + eps


def detect_remnant_rectangles(
    nesting_result: Mapping[str, Any],
    remnant_min_mm: float = 200.0,
    material_id: int | None = None,
    material_name: str = "",
    thickness_mm: float | None = None,
    source_batch_code: str = "",
    source_task_id: int | None = None,
) -> dict[str, Any]:
    """Find non-overlapping leftover rectangles whose width and height are both ≥ threshold."""
    min_side = float(remnant_min_mm)
    if not math.isfinite(min_side) or min_side <= 0.0:
        raise ValueError("余料最小边长必须大于 0 mm。")
    remnants: list[dict[str, Any]] = []
    for sheet in nesting_result.get("sheets") or []:
        parts = list(sheet.get("parts") or [])
        if not parts:
            continue
        sheet_l = float(sheet["sheet_length_mm"])
        sheet_w = float(sheet["sheet_width_mm"])
        obstacles: list[tuple[float, float, float, float]] = []
        for part in parts:
            bb = part.get("bbox_mm") or {}
            obstacles.append(
                (
                    float(bb.get("min_x_mm", part.get("x_mm", 0.0))),
                    float(bb.get("min_y_mm", part.get("y_mm", 0.0))),
                    float(bb.get("max_x_mm", 0.0)),
                    float(bb.get("max_y_mm", 0.0)),
                )
            )
        xs = sorted({0.0, sheet_l, *[edge for box in obstacles for edge in (box[0], box[2])]})
        ys = sorted({0.0, sheet_w, *[edge for box in obstacles for edge in (box[1], box[3])]})
        candidates: list[tuple[float, float, float, float, float, float]] = []
        for i1 in range(len(xs)):
            for i2 in range(i1 + 1, len(xs)):
                for j1 in range(len(ys)):
                    for j2 in range(j1 + 1, len(ys)):
                        x0, x1 = xs[i1], xs[i2]
                        y0, y1 = ys[j1], ys[j2]
                        width = x1 - x0
                        height = y1 - y0
                        if width + 1e-6 < min_side or height + 1e-6 < min_side:
                            continue
                        box = (x0, y0, x1, y1)
                        if any(_rects_overlap(box, obs) for obs in obstacles):
                            continue
                        candidates.append((width * height, x0, y0, width, height, x1))
        candidates.sort(key=lambda item: (-item[0], item[2], item[1]))
        picked: list[tuple[float, float, float, float]] = []
        for _area, x0, y0, width, height, _x1 in candidates:
            box = (x0, y0, x0 + width, y0 + height)
            if any(_rects_overlap(box, prev) for prev in picked):
                continue
            picked.append(box)
            remnants.append(
                {
                    "material_id": material_id,
                    "material_name": material_name,
                    "thickness_mm": None if thickness_mm is None else round(float(thickness_mm), 4),
                    "length_mm": round(width, 3),
                    "width_mm": round(height, 3),
                    "origin_x_mm": round(x0, 3),
                    "origin_y_mm": round(y0, 3),
                    "area_mm2": round(width * height, 3),
                    "source_batch_code": source_batch_code,
                    "source_task_id": source_task_id,
                    "source_sheet_index": int(sheet.get("sheet_index") or 1),
                    "sheet_length_mm": round(sheet_l, 3),
                    "sheet_width_mm": round(sheet_w, 3),
                }
            )
    remnants.sort(key=lambda item: (-float(item["area_mm2"]), int(item["source_sheet_index"]), float(item["origin_x_mm"])))
    return {
        "unit": "mm",
        "remnant_min_mm": round(min_side, 4),
        "count": len(remnants),
        "remnants": remnants,
    }


def _part_identity(part: Mapping[str, Any]) -> tuple[Any, ...]:
    if part.get("part_code"):
        return ("code", str(part["part_code"]))
    return ("layer", int(part.get("layer_index") or 0), str(part.get("layer_code") or ""))


def plan_nesting_with_remnants(
    layers: Sequence[Mapping[str, Any]],
    remnants: Sequence[Mapping[str, Any]],
    sheet_length_mm: float,
    sheet_width_mm: float,
    margin_mm: float = 10.0,
    part_gap_mm: float = 10.0,
    kerf_mm: float = 0.0,
    allow_rotation: bool = True,
    forced_rotation_deg: int | None = None,
    required_thickness_mm: float | None = None,
    material_id: int | None = None,
) -> dict[str, Any]:
    """Place parts on available remnant boards first, then on new sheets. Does not write inventory."""
    remaining: list[dict[str, Any]] = [dict(item) for item in layers]
    if not remaining:
        raise ValueError("待排版分层列表为空。")
    usable: list[dict[str, Any]] = []
    for item in remnants:
        if str(item.get("status") or "available") not in ("available", ""):
            continue
        if material_id is not None and item.get("material_id") not in (None, material_id):
            continue
        if required_thickness_mm is not None and item.get("thickness_mm") is not None:
            if abs(float(item["thickness_mm"]) - float(required_thickness_mm)) > 0.05:
                continue
        length_mm = float(item["length_mm"])
        width_mm = float(item["width_mm"])
        if length_mm <= 0.0 or width_mm <= 0.0:
            continue
        usable.append(dict(item))
    usable.sort(key=lambda item: (float(item["length_mm"]) * float(item["width_mm"]), int(item.get("id") or 0)))

    sheets: list[dict[str, Any]] = []
    used_ids: list[int] = []
    for remnant in usable:
        if not remaining:
            break
        trial = nest_layers_on_sheets(
            layers=remaining,
            sheet_length_mm=float(remnant["length_mm"]),
            sheet_width_mm=float(remnant["width_mm"]),
            margin_mm=float(margin_mm),
            part_gap_mm=float(part_gap_mm),
            kerf_mm=float(kerf_mm),
            allow_rotation=bool(allow_rotation) and forced_rotation_deg is None,
            forced_rotation_deg=forced_rotation_deg,
        )
        placed_sheets = list(trial.get("sheets") or [])
        if not placed_sheets or int(placed_sheets[0].get("part_count") or 0) <= 0:
            continue
        first = dict(placed_sheets[0])
        placed_keys = {_part_identity(part) for part in first.get("parts") or []}
        remaining = [part for part in remaining if _part_identity(part) not in placed_keys]
        first["source_kind"] = "remnant"
        first["remnant_id"] = int(remnant["id"]) if remnant.get("id") is not None else None
        first["sheet_code"] = f"余料 #{remnant.get('id')}"
        sheets.append(first)
        if remnant.get("id") is not None:
            used_ids.append(int(remnant["id"]))

    standard: dict[str, Any] | None = None
    if remaining:
        standard = nest_layers_on_sheets(
            layers=remaining,
            sheet_length_mm=float(sheet_length_mm),
            sheet_width_mm=float(sheet_width_mm),
            margin_mm=float(margin_mm),
            part_gap_mm=float(part_gap_mm),
            kerf_mm=float(kerf_mm),
            allow_rotation=bool(allow_rotation) and forced_rotation_deg is None,
            forced_rotation_deg=forced_rotation_deg,
        )
        for sheet in standard.get("sheets") or []:
            copied = dict(sheet)
            copied["source_kind"] = "new"
            copied["remnant_id"] = None
            copied["sheet_code"] = f"新板 {copied.get('sheet_index')}"
            sheets.append(copied)
        unplaced = list(standard.get("unplaced_layers") or [])
    else:
        unplaced = []

    for index, sheet in enumerate(sheets, start=1):
        sheet["sheet_index"] = index
        for part in sheet.get("parts") or []:
            part["sheet_index"] = index

    contour_area = 0.0
    bbox_area = 0.0
    consumable = 0.0
    for sheet in sheets:
        contour_area += float(sheet.get("used_contour_area_mm2") or 0.0)
        bbox_area += float(sheet.get("used_bbox_area_mm2") or 0.0)
        consumable += float(sheet.get("sheet_length_mm") or 0.0) * float(sheet.get("sheet_width_mm") or 0.0)
    placed_count = sum(int(sheet.get("part_count") or 0) for sheet in sheets)
    utilization = (contour_area / consumable * 100.0) if consumable > 0 else 0.0
    messages = []
    if used_ids:
        messages.append(f"优先使用余料板 {len(used_ids)} 张（编号 {', '.join(str(i) for i in used_ids)}），确认采纳后销账。")
    else:
        messages.append("没有能排下零件的可用余料，本次仍使用新板。")
    if any(sheet.get("source_kind") == "new" for sheet in sheets):
        messages.append("余料排不下的零件已排到新板，规则引擎未改图纸。")
    passed = len(unplaced) == 0 and (standard is None or bool((standard.get("collision_check") or {}).get("passed", True)))
    return {
        "unit": "mm",
        "sheet_length_mm": round(float(sheet_length_mm), 4),
        "sheet_width_mm": round(float(sheet_width_mm), 4),
        "margin_mm": round(float(margin_mm), 4),
        "part_gap_mm": round(float(part_gap_mm), 4),
        "kerf_mm": round(float(kerf_mm), 4),
        "effective_gap_mm": round(float(part_gap_mm) + float(kerf_mm), 4),
        "allow_rotation": bool(allow_rotation) and forced_rotation_deg is None,
        "forced_rotation_deg": forced_rotation_deg,
        "total_layers": len(layers),
        "placed_count": placed_count,
        "unplaced_count": len(unplaced),
        "sheet_count": len(sheets),
        "split_required": len(sheets) > 1,
        "has_unplaced": len(unplaced) > 0,
        "total_sheet_area_mm2": round(consumable, 3),
        "total_contour_area_mm2": round(contour_area, 3),
        "total_bbox_area_mm2": round(bbox_area, 3),
        "overall_utilization_pct": round(utilization, 2),
        "overall_bbox_utilization_pct": round((bbox_area / consumable * 100.0) if consumable > 0 else 0.0, 2),
        "collision_check": {
            "passed": passed,
            "overlap_pair_count": 0,
            "out_of_bounds_count": 0,
            "min_clearance_mm": None,
        },
        "messages": messages,
        "unplaced_layers": unplaced,
        "sheets": sheets,
        "used_remnant_ids": used_ids,
        "mutates_drawing": False,
    }


def _as_open_poly(raw: Sequence[Sequence[float]]) -> np.ndarray:
    pts = np.asarray(raw, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 3:
        raise ValueError("轮廓坐标无效。")
    if np.allclose(pts[0], pts[-1]):
        pts = pts[:-1]
    if len(pts) < 3 or not np.all(np.isfinite(pts)):
        raise ValueError("轮廓坐标无效。")
    return pts


def polygon_self_intersects(polyline_mm: Sequence[Sequence[float]]) -> bool:
    poly = _as_open_poly(polyline_mm)
    n = len(poly)
    if n < 4:
        return False
    for i in range(n):
        a1 = (float(poly[i, 0]), float(poly[i, 1]))
        a2 = (float(poly[(i + 1) % n, 0]), float(poly[(i + 1) % n, 1]))
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                continue
            b1 = (float(poly[j, 0]), float(poly[j, 1]))
            b2 = (float(poly[(j + 1) % n, 0]), float(poly[(j + 1) % n, 1]))
            if _segments_intersect(a1, a2, b1, b2):
                return True
    return False


def _segment_distance(
    a1: np.ndarray, a2: np.ndarray, b1: np.ndarray, b2: np.ndarray
) -> tuple[float, np.ndarray]:
    def _clamp_point(p: np.ndarray, s: np.ndarray, e: np.ndarray) -> np.ndarray:
        vec = e - s
        denom = float(np.dot(vec, vec))
        if denom <= 1e-12:
            return s.copy()
        t = float(np.dot(p - s, vec) / denom)
        t = max(0.0, min(1.0, t))
        return s + vec * t

    candidates = (
        (_clamp_point(a1, b1, b2), a1),
        (_clamp_point(a2, b1, b2), a2),
        (_clamp_point(b1, a1, a2), b1),
        (_clamp_point(b2, a1, a2), b2),
    )
    best_d = 1e18
    best_mid = (a1 + b1) * 0.5
    for left, right in candidates:
        dist = float(np.linalg.norm(left - right))
        if dist < best_d:
            best_d = dist
            best_mid = (left + right) * 0.5
    return best_d, best_mid


def min_feature_width_mm(polyline_mm: Sequence[Sequence[float]]) -> float:
    poly = _as_open_poly(polyline_mm)
    width = float(np.max(poly[:, 0]) - np.min(poly[:, 0]))
    height = float(np.max(poly[:, 1]) - np.min(poly[:, 1]))
    best = min(width, height)
    n = len(poly)
    if n > 240:
        step = int(math.ceil(n / 240))
        poly = poly[::step]
        n = len(poly)
    for i in range(n):
        a1 = poly[i]
        a2 = poly[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            b1 = poly[j]
            b2 = poly[(j + 1) % n]
            dist, mid = _segment_distance(a1, a2, b1, b2)
            if dist >= best or dist <= 1e-4:
                continue
            if _point_in_polygon(float(mid[0]), float(mid[1]), poly):
                best = dist
    return float(best)


def _support_outside(contour: np.ndarray, block: Mapping[str, Any]) -> bool:
    from .layers import support_block_to_polyline_mm

    support = support_block_to_polyline_mm(block)
    samples = [support[i] for i in range(len(support))]
    for i in range(len(support)):
        samples.append((support[i] + support[(i + 1) % len(support)]) * 0.5)
    for pt in samples:
        if _point_in_polygon(float(pt[0]), float(pt[1]), contour):
            continue
        near_boundary = False
        for i in range(len(contour)):
            dist, _mid = _segment_distance(pt, pt, contour[i], contour[(i + 1) % len(contour)])
            if dist <= 0.3:
                near_boundary = True
                break
        if not near_boundary:
            return True
    return False


def check_design_rationality(payload: Mapping[str, Any], thresholds: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Grade a design. Red items block finalize; yellow items can be acknowledged and traced."""
    cfg = normalize_thresholds(thresholds if thresholds is not None else payload.get("thresholds"))
    items: list[dict[str, Any]] = []

    gaps = list(payload.get("gaps") or [])
    if payload.get("offset_mm") is not None and not gaps:
        gaps.append({"label": "外扩间隙", "gap_mm": payload.get("offset_mm")})
    too_small: list[tuple[str, float]] = []
    too_large: list[tuple[str, float]] = []
    for gap in gaps:
        if not isinstance(gap, Mapping):
            continue
        value = float(gap.get("gap_mm"))
        label = str(gap.get("label") or "间隙")
        if not math.isfinite(value):
            continue
        if value < float(cfg["gap_min_mm"]) - 1e-9:
            too_small.append((label, value))
        elif value > float(cfg["gap_max_mm"]) + 1e-9:
            too_large.append((label, value))
    if too_small:
        label, value = min(too_small, key=lambda item: item[1])
        items.append(
            {
                "code": "gap_too_small",
                "severity": "red",
                "title": "间隙过小",
                "message": (
                    f"{label}为 {value:.2f} mm，小于阈值 {float(cfg['gap_min_mm']):.2f} mm，"
                    "红色项阻断定稿与导出。"
                ),
                "measured_mm": round(value, 4),
                "threshold_mm": float(cfg["gap_min_mm"]),
            }
        )
    if too_large:
        label, value = max(too_large, key=lambda item: item[1])
        items.append(
            {
                "code": "gap_too_large",
                "severity": "yellow",
                "title": "间隙过大",
                "message": (
                    f"{label}为 {value:.2f} mm，大于阈值 {float(cfg['gap_max_mm']):.2f} mm。"
                    "确认后可放行，并写入留痕。"
                ),
                "measured_mm": round(value, 4),
                "threshold_mm": float(cfg["gap_max_mm"]),
            }
        )

    if payload.get("total_liner_height_mm") is not None and payload.get("artifact_height_mm") is not None:
        total_h = float(payload["total_liner_height_mm"])
        artifact_h = float(payload["artifact_height_mm"])
        tol = float(cfg["height_mismatch_tolerance_mm"])
        delta = total_h - artifact_h
        if delta < -tol:
            items.append(
                {
                    "code": "layer_height_mismatch",
                    "severity": "red",
                    "title": "分层总高不足",
                    "message": (
                        f"分层总高 {total_h:.2f} mm 低于器物高度 {artifact_h:.2f} mm"
                        f"（允差 {tol:.2f} mm），内衬盖不住器物。"
                    ),
                    "measured_mm": round(total_h, 4),
                    "threshold_mm": round(artifact_h, 4),
                }
            )
        elif delta > tol:
            items.append(
                {
                    "code": "layer_height_mismatch",
                    "severity": "yellow",
                    "title": "分层总高与器物高度不符",
                    "message": (
                        f"分层总高 {total_h:.2f} mm，器物高度 {artifact_h:.2f} mm，"
                        f"高出 {delta:.2f} mm（允差 {tol:.2f} mm）。确认后可放行并留痕。"
                    ),
                    "measured_mm": round(total_h, 4),
                    "threshold_mm": round(artifact_h, 4),
                }
            )

    status = str(payload.get("material_status") or "unassigned").strip().lower()
    if status != "active":
        name = str(payload.get("material_name") or "未绑定材料")
        label = {"draft": "未定版", "retired": "已停用", "unassigned": "未绑定"}.get(status, status or "未定版")
        items.append(
            {
                "code": "material_not_finalized",
                "severity": "yellow",
                "title": "材料未定版",
                "message": f"材料「{name}」当前为「{label}」。黄色项确认并填写理由后可放行，永久留痕。",
                "measured_mm": None,
                "threshold_mm": None,
            }
        )

    kerf = float(payload.get("kerf_mm") or 0.0)
    for contour in payload.get("contours") or []:
        if not isinstance(contour, Mapping):
            continue
        raw_poly = contour.get("polyline_mm") or []
        if len(raw_poly) < 3:
            continue
        c_label = str(contour.get("label") or "轮廓")
        try:
            if polygon_self_intersects(raw_poly):
                items.append(
                    {
                        "code": "contour_self_intersection",
                        "severity": "red",
                        "title": "轮廓自交",
                        "message": f"{c_label}存在自交，不能作为切割轮廓。",
                        "measured_mm": None,
                        "threshold_mm": None,
                    }
                )
            if kerf > 1e-9:
                feature = min_feature_width_mm(raw_poly)
                if feature + 1e-6 < kerf:
                    items.append(
                        {
                            "code": "feature_narrower_than_kerf",
                            "severity": "red",
                            "title": "特征宽度小于刀宽",
                            "message": f"{c_label}最窄处 {feature:.2f} mm，小于刀宽补偿 {kerf:.2f} mm，无法切开。",
                            "measured_mm": round(feature, 4),
                            "threshold_mm": round(kerf, 4),
                        }
                    )
            poly_np = _as_open_poly(raw_poly)
            for block in contour.get("support_blocks") or []:
                if isinstance(block, Mapping) and _support_outside(poly_np, block):
                    b_label = str(block.get("label") or "支撑块")
                    items.append(
                        {
                            "code": "support_outside_contour",
                            "severity": "red",
                            "title": "支撑块超出层轮廓",
                            "message": f"{c_label} 的支撑块「{b_label}」超出该层轮廓。",
                            "measured_mm": None,
                            "threshold_mm": None,
                        }
                    )
        except ValueError as exc:
            items.append(
                {
                    "code": "contour_self_intersection",
                    "severity": "red",
                    "title": "轮廓无效",
                    "message": f"{c_label}无法检查：{exc}",
                    "measured_mm": None,
                    "threshold_mm": None,
                }
            )

    # Scan-slicing anomalies (empty-layer fallback / multi-component 2D convex-hull merge)
    # emit yellow gate items so operators explicitly acknowledge fit risks and record an
    # audit reason before export/finalize; legacy unconditional policy notes are ignored.
    slicing_src = payload.get("slicing_warnings")
    if slicing_src is None:
        slicing_src = payload.get("layer_plan")
    if isinstance(slicing_src, Mapping):
        from .mesh_slice import extract_slicing_warning_summary

        slicing_summary = extract_slicing_warning_summary(slicing_src)
        if slicing_summary["has_empty_fallback"]:
            codes = slicing_summary["empty_fallback_layer_codes"]
            sources = slicing_summary["empty_fallback_sources"]
            if codes:
                layers_desc = "、".join(
                    f"{code}（沿用 {sources[code]}）" if code in sources else code
                    for code in codes
                )
            else:
                layers_desc = "部分层"
            items.append(
                {
                    "code": "scan_slice_empty_fallback",
                    "severity": "yellow",
                    "title": "扫描切片存在空层沿用邻层",
                    "message": (
                        f"{layers_desc} 在对应 Z 区间内无有效截面，已沿用相邻层外轮廓，"
                        "局部贴合度可能存在偏差，请复核贴合。确认并填写理由后可放行，写入留痕。"
                    ),
                    "measured_mm": None,
                    "threshold_mm": None,
                }
            )
        if slicing_summary["has_multi_component"]:
            codes = slicing_summary["multi_component_layer_codes"]
            layers_desc = "、".join(codes) if codes else "部分层"
            items.append(
                {
                    "code": "scan_slice_multi_component_hull",
                    "severity": "yellow",
                    "title": "扫描切片存在分离轮廓凸包合并",
                    "message": (
                        f"{layers_desc} 截面存在多个不连通主区域，已采用二维凸包外包合并，"
                        "可能放大凹陷处空隙，建议核对贴合度。确认并填写理由后可放行，写入留痕。"
                    ),
                    "measured_mm": None,
                    "threshold_mm": None,
                }
            )

    # No-pressure zone avoidance check: emit a yellow card when any configured
    # no-pressure zone has an effective layer that is not regenerated, missed
    # the layer contour, or failed coverage verification.
    raw_np_zones = payload.get("no_pressure_zones")
    if raw_np_zones is None and isinstance(payload.get("layer_plan"), Mapping):
        raw_np_zones = payload["layer_plan"].get("no_pressure_zones")
    if raw_np_zones:
        from .no_pressure import evaluate_no_pressure_zone_compliance

        np_layers = payload.get("no_pressure_layers")
        if np_layers is None and isinstance(payload.get("layer_plan"), Mapping):
            np_layers = payload["layer_plan"].get("layers")
        if np_layers is None:
            # Fallback to contours list when callers only pass contours (preserving layer_index/applied)
            np_layers = [
                {
                    "layer_index": c.get("layer_index", pos),
                    "layer_code": c.get("layer_code") or c.get("label") or f"L{pos}",
                    "polyline_mm": c.get("polyline_mm") or [],
                    "no_pressure_zones_applied": c.get("no_pressure_zones_applied") or [],
                }
                for pos, c in enumerate(payload.get("contours") or [], start=1)
                if isinstance(c, Mapping)
            ]
        np_tol = float(payload.get("tolerance_mm") or 0.5)
        try:
            np_report = evaluate_no_pressure_zone_compliance(
                raw_zones=raw_np_zones,
                layers=np_layers,
                layer_plan=payload.get("layer_plan") if isinstance(payload.get("layer_plan"), Mapping) else None,
                tolerance_mm=np_tol,
            )
            if np_report["has_zones"] and not np_report["passed"]:
                items.append(
                    {
                        "code": "no_pressure_zone_unavoided",
                        "severity": "yellow",
                        "title": "禁压区存在未完成避让的生效层",
                        "message": np_report["summary_message"],
                        "measured_mm": None,
                        "threshold_mm": None,
                    }
                )
        except ValueError as exc:
            items.append(
                {
                    "code": "no_pressure_zone_unavoided",
                    "severity": "yellow",
                    "title": "禁压区数据需核对",
                    "message": f"禁压区检查发现异常：{exc}。建议检查后重新生成分层；确认并填写理由后可放行并留痕。",
                    "measured_mm": None,
                    "threshold_mm": None,
                }
            )

    red = [item for item in items if item["severity"] == "red"]
    yellow = [item for item in items if item["severity"] == "yellow"]
    return {
        "unit": "mm",
        "engine": "rules",
        "mutates_drawing": False,
        "thresholds": cfg,
        "items": items,
        "red_count": len(red),
        "yellow_count": len(yellow),
        "blocks_finalize": len(red) > 0,
        "requires_acknowledgement": len(yellow) > 0 and len(red) == 0,
        "summary": (
            "存在红色项，不能定稿或导出。"
            if red
            else ("存在黄色项，确认并留痕后可以放行。" if yellow else "合理性检查通过。")
        ),
    }


def _straight_edges(poly: np.ndarray, min_len_mm: float = 8.0) -> list[tuple[str, float, float, float]]:
    n = len(poly)
    raw: list[tuple[np.ndarray, np.ndarray]] = []
    for i in range(n):
        a = poly[i]
        b = poly[(i + 1) % n]
        if float(np.linalg.norm(b - a)) >= 1.0:
            raw.append((a, b))
    if not raw:
        return []
    merged: list[tuple[np.ndarray, np.ndarray]] = []
    start, end = raw[0]
    direction = end - start
    direction = direction / max(float(np.linalg.norm(direction)), 1e-9)
    for seg_start, seg_end in raw[1:]:
        vec = seg_end - seg_start
        norm = float(np.linalg.norm(vec))
        unit = vec / max(norm, 1e-9)
        if float(np.dot(direction, unit)) > 0.996:
            end = seg_end
        else:
            merged.append((start, end))
            start, end = seg_start, seg_end
            direction = unit
    merged.append((start, end))
    edges: list[tuple[str, float, float, float]] = []
    for a, b in merged:
        dx = float(b[0] - a[0])
        dy = float(b[1] - a[1])
        length = math.hypot(dx, dy)
        if length < min_len_mm:
            continue
        if abs(dx) <= max(0.8, 0.02 * length):
            coord = (float(a[0]) + float(b[0])) * 0.5
            edges.append(("v", coord, min(float(a[1]), float(b[1])), max(float(a[1]), float(b[1]))))
        elif abs(dy) <= max(0.8, 0.02 * length):
            coord = (float(a[1]) + float(b[1])) * 0.5
            edges.append(("h", coord, min(float(a[0]), float(b[0])), max(float(a[0]), float(b[0]))))
    return edges


def _part_label(part: Mapping[str, Any]) -> str:
    if part.get("part_code"):
        return str(part["part_code"])
    return str(part.get("layer_code") or "零件")


def _collect_sheets(nesting_result: Mapping[str, Any]) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    sheets: list[Mapping[str, Any]] = []
    unplaced: list[Mapping[str, Any]] = []
    if nesting_result.get("sheets"):
        sheets.extend(nesting_result.get("sheets") or [])
    unplaced.extend(nesting_result.get("unplaced_layers") or [])
    unplaced.extend(nesting_result.get("unplaced_parts") or [])
    for group in nesting_result.get("groups") or []:
        sheets.extend(group.get("sheets") or [])
        unplaced.extend(group.get("unplaced_parts") or [])
    return sheets, unplaced


def build_cutting_hints(
    nesting_result: Mapping[str, Any] | None,
    kerf_mm: float = 0.0,
    bed_length_mm: float | None = None,
    bed_width_mm: float | None = None,
    common_edge_gap_mm: float | None = None,
) -> dict[str, Any]:
    """Suggest cut order, common-edge chances, and oversize splice marks. Does not change toolpaths."""
    kerf = float(kerf_mm if nesting_result is None else nesting_result.get("kerf_mm", kerf_mm) or 0.0)
    threshold = float(kerf if common_edge_gap_mm is None else common_edge_gap_mm)
    bed_l = None if bed_length_mm is None else float(bed_length_mm)
    bed_w = None if bed_width_mm is None else float(bed_width_mm)
    orders: list[dict[str, Any]] = []
    common_edges: list[dict[str, Any]] = []
    oversize: list[dict[str, Any]] = []
    if not nesting_result:
        return {
            "unit": "mm",
            "orders": [],
            "common_edges": [],
            "oversize": [],
            "summary_lines": ["尚未排版，暂无切割顺序建议。"],
        }

    sheets, unplaced = _collect_sheets(nesting_result)
    for sheet in sheets:
        sheet_index = int(sheet.get("sheet_index") or 1)
        inners: list[tuple[float, dict[str, Any]]] = []
        outers: list[tuple[float, dict[str, Any]]] = []
        for part in sheet.get("parts") or []:
            area = float(part.get("area_mm2") or 0.0)
            outers.append((area, part))
            for block in part.get("placed_support_blocks") or part.get("support_blocks") or []:
                if not isinstance(block, Mapping):
                    continue
                bw = float(block.get("width_mm") or 0.0)
                bh = float(block.get("height_mm") or 0.0)
                b_area = bw * bh if bw > 0 and bh > 0 else 1.0
                inners.append((b_area, {"part": part, "block": block}))
        inners.sort(key=lambda item: (item[0], _part_label(item[1]["part"])))
        outers.sort(key=lambda item: (item[0], _part_label(item[1])))
        sequence = 1
        for area, payload in inners:
            part = payload["part"]
            block = payload["block"]
            orders.append(
                {
                    "sheet_index": sheet_index,
                    "sequence": sequence,
                    "kind": "inner",
                    "part_code": _part_label(part),
                    "layer_code": str(part.get("layer_code") or ""),
                    "support_label": str(block.get("label") or "S"),
                    "area_mm2": round(area, 3),
                    "note": "先内后外",
                }
            )
            sequence += 1
        for area, part in outers:
            orders.append(
                {
                    "sheet_index": sheet_index,
                    "sequence": sequence,
                    "kind": "outer",
                    "part_code": _part_label(part),
                    "layer_code": str(part.get("layer_code") or ""),
                    "support_label": "",
                    "area_mm2": round(area, 3),
                    "note": "先小后大",
                }
            )
            sequence += 1

        part_edges: list[tuple[str, tuple[str, float, float, float]]] = []
        for part in sheet.get("parts") or []:
            raw = part.get("placed_polyline_mm") or []
            if len(raw) < 3:
                continue
            try:
                poly = _as_open_poly(raw)
            except ValueError:
                continue
            for edge in _straight_edges(poly):
                part_edges.append((_part_label(part), edge))
        for i, (name_a, edge_a) in enumerate(part_edges):
            for name_b, edge_b in part_edges[i + 1 :]:
                if name_a == name_b or edge_a[0] != edge_b[0]:
                    continue
                gap = abs(edge_a[1] - edge_b[1])
                overlap = min(edge_a[3], edge_b[3]) - max(edge_a[2], edge_b[2])
                if overlap < 8.0 or gap < -0.05 or gap + 1e-6 >= threshold or threshold <= 1e-9:
                    continue
                pair = tuple(sorted((name_a, name_b)))
                if any(tuple(sorted((item["part_a"], item["part_b"]))) == pair and item["sheet_index"] == sheet_index for item in common_edges):
                    continue
                common_edges.append(
                    {
                        "sheet_index": sheet_index,
                        "part_a": pair[0],
                        "part_b": pair[1],
                        "gap_mm": round(gap, 3),
                        "threshold_mm": round(threshold, 3),
                        "message": (
                            f"板{sheet_index} {pair[0]} 与 {pair[1]} 相邻直边间距 {gap:.2f} mm "
                            f"< 刀宽补偿 {threshold:.2f} mm，可共边切割。"
                        ),
                    }
                )

        for part in sheet.get("parts") or []:
            pw = float(part.get("placed_width_mm") or part.get("width_mm") or 0.0)
            ph = float(part.get("placed_height_mm") or part.get("height_mm") or 0.0)
            if bed_l and bed_w and pw > 0 and ph > 0:
                fits = (pw <= bed_l + 1e-6 and ph <= bed_w + 1e-6) or (ph <= bed_l + 1e-6 and pw <= bed_w + 1e-6)
                if not fits:
                    oversize.append(
                        {
                            "sheet_index": sheet_index,
                            "part_code": _part_label(part),
                            "width_mm": round(pw, 3),
                            "height_mm": round(ph, 3),
                            "message": (
                                f"{_part_label(part)}（{pw:.0f}×{ph:.0f} mm）超出台面 "
                                f"{bed_l:.0f}×{bed_w:.0f} mm，需分块拼接。"
                            ),
                        }
                    )

    for item in unplaced:
        pw = float(item.get("width_mm") or 0.0)
        ph = float(item.get("height_mm") or 0.0)
        code = str(item.get("part_code") or item.get("layer_code") or "零件")
        oversize.append(
            {
                "sheet_index": None,
                "part_code": code,
                "width_mm": round(pw, 3),
                "height_mm": round(ph, 3),
                "message": f"{code}（{pw:.0f}×{ph:.0f} mm）超出台面/板材，标记为超台面件，需分块拼接。",
            }
        )

    lines = ["切割顺序 CUT-ORDER：先内后外，再先小后大。"]
    by_sheet: dict[int, list[dict[str, Any]]] = {}
    for order in orders:
        by_sheet.setdefault(int(order["sheet_index"]), []).append(order)
    for sheet_index in sorted(by_sheet):
        steps = " → ".join(
            f"{step['sequence']}{'内' if step['kind'] == 'inner' else ''}{step['support_label'] or step['part_code']}"
            for step in by_sheet[sheet_index][:8]
        )
        lines.append(f"板{sheet_index}：{steps}")
    if common_edges:
        lines.append("共边 COMMON-EDGE：" + "；".join(item["message"] for item in common_edges[:4]))
    else:
        lines.append("共边 COMMON-EDGE：未发现间距小于刀宽补偿的相邻直边。")
    if oversize:
        lines.append("超台面 OVERSIZE-SPLICE：" + "；".join(item["message"] for item in oversize[:4]))
    else:
        lines.append("超台面 OVERSIZE-SPLICE：无。")
    return {
        "unit": "mm",
        "kerf_mm": round(kerf, 4),
        "common_edge_threshold_mm": round(threshold, 4),
        "bed_length_mm": bed_l,
        "bed_width_mm": bed_w,
        "orders": orders,
        "common_edges": common_edges,
        "oversize": oversize,
        "summary_lines": lines,
        "mutates_drawing": False,
    }


def sheet_hint_lines(hints: Mapping[str, Any], sheet_index: int) -> list[str]:
    lines = [str(hints.get("summary_lines", ["CUT-ORDER"])[0])]
    for line in hints.get("summary_lines") or []:
        text = str(line)
        if text.startswith(f"板{sheet_index}："):
            lines.append(text)
    for item in hints.get("common_edges") or []:
        if int(item.get("sheet_index") or 0) == int(sheet_index):
            lines.append("COMMON-EDGE " + str(item.get("message") or ""))
    for item in hints.get("oversize") or []:
        if item.get("sheet_index") in (None, sheet_index):
            lines.append("OVERSIZE-SPLICE " + str(item.get("message") or ""))
    if not any("COMMON-EDGE" in line for line in lines):
        lines.append("COMMON-EDGE 本板无共边机会")
    if not any("OVERSIZE-SPLICE" in line for line in lines):
        lines.append("OVERSIZE-SPLICE 本板无超台面件")
    return lines[:6]


def outer_cut_sequence(hints: Mapping[str, Any], sheet_index: int, part_code: str) -> int | None:
    for order in hints.get("orders") or []:
        if int(order.get("sheet_index") or 0) != int(sheet_index):
            continue
        if order.get("kind") == "outer" and str(order.get("part_code")) == part_code:
            return int(order["sequence"])
    return None
