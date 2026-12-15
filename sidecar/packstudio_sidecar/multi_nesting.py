"""Multi-task sheet nesting, consumable area/cost allocation, and multi-sheet DXF export (mm).

Preserves single-task ``nest_layers_on_sheets`` completely unchanged while reusing its exact
AABB shelf-packing + 0°/90° rotation + polygon-polygon collision verification primitives.

Key rules:
1. Grouping: ONLY layers sharing the exact same material AND sheet thickness (mm) are nested
   onto the same sheet(s).
2. Unfinalized warning: Any task whose status is not ``finalized`` or ``packed`` triggers an
   explicit warning in both calculation results and exported DXF MARK annotations.
3. Consumable allocation (material cost ONLY, no labor):
   On each sheet ``S``, every placed contour receives a share of the whole sheet's area
   proportional to its bounding-box area:
       ``part_allocated_mm2 = sheet_area_mm2 * (part_bbox_mm2 / sum_bbox_mm2_on_sheet)``
   Per-task consumable area is the sum of its parts' allocated sheet area; material cost is
       ``round((task_allocated_mm2 / 1_000_000.0) * unit_price_cny_m2, 2)``.
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

from ezdxf import zoom
from ezdxf.enums import TextEntityAlignment
import numpy as np

from .dxf_export import (
    DEFAULT_DXF_CHORD_TOLERANCE_MM,
    MATERIAL_UNFINALIZED_TAG,
    _add_bbox_and_dimensions,
    _init_mm_dxf_document,
    _is_material_unfinalized,
    _material_status_label,
    _sanitize_dxf_text,
    _sanitize_filename_stem,
    decimate_closed_polyline_mm,
)
from .nesting import (
    DEFAULT_MARGIN_MM,
    DEFAULT_PART_GAP_MM,
    DEFAULT_SHEET_LENGTH_MM,
    DEFAULT_SHEET_WIDTH_MM,
    _candidate_is_collision_free,
    _normalize_part_polygon_mm,
    _orient_and_translate_poly,
    evaluate_process_warnings,
    nest_layers_on_sheets,
    orientation_fits_usable,
    placement_orientations,
    verify_sheet_collisions,
)

MM2_PER_M2 = 1_000_000.0

TASK_STATUS_LABELS: dict[str, str] = {
    "draft": "草稿",
    "designing": "设计中",
    "trial_pending": "待试装",
    "finalized": "已定稿",
    "packed": "已装箱",
}


def _is_task_unfinalized(status: str | None) -> bool:
    return str(status or "").strip().lower() not in ("finalized", "packed")


def _parse_optional_unit_price(raw: Any) -> float | None:
    if raw is None or raw == "":
        return None
    val = float(raw)
    if not math.isfinite(val) or val < 0.0:
        raise ValueError("材料单价必须为大于等于 0 的数值（元/㎡）。")
    return round(val, 2)


def _pack_group_parts(
    group_parts: Sequence[Mapping[str, Any]],
    sheet_length_mm: float,
    sheet_width_mm: float,
    margin_mm: float,
    part_gap_mm: float,
    kerf_mm: float,
    allow_rotation: bool,
    unit_price_cny_m2: float | None,
    forced_rotation_deg: int | None = None,
) -> dict[str, Any]:
    """Run shelf-packing + exact polygon collision verification for one (material, thickness) group."""
    s_len = float(sheet_length_mm)
    s_wid = float(sheet_width_mm)
    margin = float(margin_mm)
    part_gap = float(part_gap_mm)
    kerf = float(kerf_mm)
    usable_len = s_len - 2.0 * margin
    usable_wid = s_wid - 2.0 * margin
    effective_gap = round(part_gap + kerf, 4)

    prepared_parts: list[dict[str, Any]] = []
    unplaced_parts: list[dict[str, Any]] = []

    for item in group_parts:
        local_poly, w_mm, h_mm, area_mm2, perimeter_mm = _normalize_part_polygon_mm(
            item["polyline_mm"]
        )
        orientations = placement_orientations(allow_rotation, forced_rotation_deg, w_mm, h_mm)
        fits_any = any(
            orientation_fits_usable(rot, w_mm, h_mm, usable_len, usable_wid) for rot in orientations
        )

        if not fits_any:
            unplaced_parts.append(
                {
                    "part_code": item["part_code"],
                    "task_id": item["task_id"],
                    "task_code": item["task_code"],
                    "artifact_name": item["artifact_name"],
                    "version_no": item["version_no"],
                    "layer_index": item["layer_index"],
                    "layer_code": item["layer_code"],
                    "width_mm": round(w_mm, 4),
                    "height_mm": round(h_mm, 4),
                    "usable_length_mm": round(usable_len, 4),
                    "usable_width_mm": round(usable_wid, 4),
                    "reason": (
                        f"{item['part_code']} 轮廓包围盒（{w_mm:.1f} × {h_mm:.1f} mm）超出单张板材可用区"
                        f"（{usable_len:.1f} × {usable_wid:.1f} mm），无法排入。"
                    ),
                }
            )
            continue

        prepared_parts.append(
            {
                **item,
                "local_poly": local_poly,
                "orig_w_mm": w_mm,
                "orig_h_mm": h_mm,
                "area_mm2": area_mm2,
                "perimeter_mm": perimeter_mm,
                "bbox_area_mm2": w_mm * h_mm,
            }
        )

    # First-Fit Decreasing by max dimension, bbox area, then deterministic task/layer tie-break
    prepared_parts.sort(
        key=lambda p: (
            -max(p["orig_w_mm"], p["orig_h_mm"]),
            -p["bbox_area_mm2"],
            str(p["task_code"]),
            int(p["task_id"]),
            int(p["layer_index"]),
        )
    )

    sheets_state: list[dict[str, Any]] = []

    def _new_sheet_state(sheet_num: int) -> dict[str, Any]:
        return {
            "sheet_index": sheet_num,
            "shelves": [],
            "parts": [],
            "polys": [],
        }

    def _try_place_on_sheet(
        sheet: dict[str, Any],
        part: dict[str, Any],
    ) -> tuple[dict[str, Any], np.ndarray] | None:
        orientations = placement_orientations(
            allow_rotation, forced_rotation_deg, part["orig_w_mm"], part["orig_h_mm"]
        )

        best_score: tuple[int, float, float, float] | None = None
        best_action: dict[str, Any] | None = None
        shelves = sheet["shelves"]

        for rot in orientations:
            pw = part["orig_h_mm"] if rot == 90 else part["orig_w_mm"]
            ph = part["orig_w_mm"] if rot == 90 else part["orig_h_mm"]
            if pw > usable_len + 1e-6 or ph > usable_wid + 1e-6:
                continue

            # Option A: existing shelf
            for s_idx, shelf in enumerate(shelves):
                tx = shelf["cursor_x_mm"] + effective_gap
                ty = shelf["y_mm"]
                if tx + pw > s_len - margin + 1e-6:
                    continue
                is_last_shelf = s_idx == len(shelves) - 1
                if ph <= shelf["height_mm"] + 1e-6:
                    height_expand = 0.0
                elif is_last_shelf and ty + ph <= s_wid - margin + 1e-6:
                    height_expand = ph - shelf["height_mm"]
                else:
                    continue

                cand_poly, _, _ = _orient_and_translate_poly(
                    part["local_poly"],
                    part["orig_w_mm"],
                    part["orig_h_mm"],
                    rot,
                    tx,
                    ty,
                )
                if not _candidate_is_collision_free(
                    cand_poly, sheet["polys"], s_len, s_wid, effective_gap
                ):
                    continue

                slack = abs(shelf["height_mm"] - ph) if height_expand == 0.0 else height_expand + 1000.0
                score = (0, height_expand, slack, ty)
                if best_score is None or score < best_score:
                    best_score = score
                    best_action = {
                        "kind": "existing_shelf",
                        "shelf_idx": s_idx,
                        "tx": tx,
                        "ty": ty,
                        "pw": pw,
                        "ph": ph,
                        "rot": rot,
                        "poly": cand_poly,
                    }

            # Option B: open new shelf
            if shelves:
                last = shelves[-1]
                new_y = last["y_mm"] + last["height_mm"] + effective_gap
            else:
                new_y = margin
            tx = margin
            if new_y + ph <= s_wid - margin + 1e-6 and tx + pw <= s_len - margin + 1e-6:
                cand_poly, _, _ = _orient_and_translate_poly(
                    part["local_poly"],
                    part["orig_w_mm"],
                    part["orig_h_mm"],
                    rot,
                    tx,
                    new_y,
                )
                if _candidate_is_collision_free(
                    cand_poly, sheet["polys"], s_len, s_wid, effective_gap
                ):
                    score = (1, ph, new_y, tx)
                    if best_score is None or score < best_score:
                        best_score = score
                        best_action = {
                            "kind": "new_shelf",
                            "tx": tx,
                            "ty": new_y,
                            "pw": pw,
                            "ph": ph,
                            "rot": rot,
                            "poly": cand_poly,
                        }

        if best_action is None:
            return None

        if best_action["kind"] == "existing_shelf":
            shelf = shelves[best_action["shelf_idx"]]
            shelf["cursor_x_mm"] = best_action["tx"] + best_action["pw"]
            if best_action["ph"] > shelf["height_mm"]:
                shelf["height_mm"] = best_action["ph"]
        else:
            shelves.append(
                {
                    "y_mm": best_action["ty"],
                    "height_mm": best_action["ph"],
                    "cursor_x_mm": best_action["tx"] + best_action["pw"],
                }
            )

        placed_poly: np.ndarray = best_action["poly"]
        pw_val = float(best_action["pw"])
        ph_val = float(best_action["ph"])
        bbox_area_val = pw_val * ph_val

        placed_record = {
            "part_code": part["part_code"],
            "task_id": int(part["task_id"]),
            "task_code": str(part["task_code"]),
            "artifact_name": str(part["artifact_name"]),
            "version_no": int(part["version_no"]),
            "task_status": str(part["task_status"]),
            "is_unfinalized": bool(part["is_unfinalized"]),
            "layer_index": int(part["layer_index"]),
            "layer_code": str(part["layer_code"]),
            "sheet_index": int(sheet["sheet_index"]),
            "x_mm": round(best_action["tx"], 4),
            "y_mm": round(best_action["ty"], 4),
            "placed_width_mm": round(pw_val, 4),
            "placed_height_mm": round(ph_val, 4),
            "rotation_deg": int(best_action["rot"]),
            "thickness_mm": round(float(part["thickness_mm"]), 4),
            "offset_mm": round(float(part["offset_mm"]), 4),
            "scale_ratio": round(float(part["scale_ratio"]), 4),
            "z_start_mm": round(float(part["z_start_mm"]), 4),
            "z_end_mm": round(float(part["z_end_mm"]), 4),
            "area_mm2": round(float(part["area_mm2"]), 3),
            "perimeter_mm": round(float(part["perimeter_mm"]), 3),
            "bbox_area_mm2": round(bbox_area_val, 3),
            "_exact_bbox_area_mm2": bbox_area_val,
            "bbox_mm": {
                "min_x_mm": round(best_action["tx"], 4),
                "min_y_mm": round(best_action["ty"], 4),
                "max_x_mm": round(best_action["tx"] + pw_val, 4),
                "max_y_mm": round(best_action["ty"] + ph_val, 4),
                "width_mm": round(pw_val, 4),
                "height_mm": round(ph_val, 4),
            },
            "placed_polyline_mm": [
                [round(float(pt[0]), 4), round(float(pt[1]), 4)] for pt in placed_poly
            ],
        }
        sheet["parts"].append(placed_record)
        sheet["polys"].append(placed_poly)
        return placed_record, placed_poly

    for part in prepared_parts:
        placed = False
        for sheet in sheets_state:
            if _try_place_on_sheet(sheet, part) is not None:
                placed = True
                break
        if not placed:
            new_sheet = _new_sheet_state(len(sheets_state) + 1)
            if _try_place_on_sheet(new_sheet, part) is not None:
                sheets_state.append(new_sheet)
            else:
                unplaced_parts.append(
                    {
                        "part_code": part["part_code"],
                        "task_id": part["task_id"],
                        "task_code": part["task_code"],
                        "artifact_name": part["artifact_name"],
                        "version_no": part["version_no"],
                        "layer_index": part["layer_index"],
                        "layer_code": part["layer_code"],
                        "width_mm": round(part["orig_w_mm"], 4),
                        "height_mm": round(part["orig_h_mm"], 4),
                        "usable_length_mm": round(usable_len, 4),
                        "usable_width_mm": round(usable_wid, 4),
                        "reason": f"{part['part_code']} 无法排入当前板材尺寸。",
                    }
                )

    sheet_area_mm2 = s_len * s_wid
    sheets_out: list[dict[str, Any]] = []
    total_contour_area_mm2 = 0.0
    total_bbox_area_mm2 = 0.0
    all_checks_passed = True
    total_overlap_pairs = 0
    total_out_of_bounds = 0
    global_min_clearance: float | None = None

    # Exact float64 accumulators per task_id for zero drift
    exact_allocated_by_task: dict[int, float] = {}
    exact_bbox_by_task: dict[int, float] = {}
    exact_contour_by_task: dict[int, float] = {}
    placed_layers_by_task: dict[int, int] = {}

    for sheet in sheets_state:
        parts_sorted = sorted(
            sheet["parts"],
            key=lambda p: (str(p["task_code"]), int(p["task_id"]), int(p["layer_index"])),
        )
        collision_report = verify_sheet_collisions(
            parts_sorted,
            sheet_length_mm=s_len,
            sheet_width_mm=s_wid,
            min_required_gap_mm=effective_gap,
        )
        if not collision_report["passed"]:
            all_checks_passed = False
        total_overlap_pairs += int(collision_report["overlap_pair_count"])
        total_out_of_bounds += int(collision_report["out_of_bounds_count"])
        mc = collision_report["min_clearance_mm"]
        if mc is not None and (global_min_clearance is None or mc < global_min_clearance):
            global_min_clearance = mc

        used_contour_area = sum(float(p["area_mm2"]) for p in parts_sorted)
        used_bbox_area = sum(float(p["_exact_bbox_area_mm2"]) for p in parts_sorted)
        total_contour_area_mm2 += used_contour_area
        total_bbox_area_mm2 += used_bbox_area

        # Allocate whole sheet area across placed parts by bounding-box area share
        sheet_task_layers: dict[int, dict[str, Any]] = {}
        clean_parts: list[dict[str, Any]] = []
        for p in parts_sorted:
            exact_bbox = float(p.pop("_exact_bbox_area_mm2"))
            share_ratio = (exact_bbox / used_bbox_area) if used_bbox_area > 0.0 else 0.0
            alloc_mm2 = sheet_area_mm2 * share_ratio
            alloc_m2 = alloc_mm2 / MM2_PER_M2
            alloc_cost = (
                round(alloc_m2 * unit_price_cny_m2, 4)
                if unit_price_cny_m2 is not None
                else None
            )

            tid = int(p["task_id"])
            exact_allocated_by_task[tid] = exact_allocated_by_task.get(tid, 0.0) + alloc_mm2
            exact_bbox_by_task[tid] = exact_bbox_by_task.get(tid, 0.0) + exact_bbox
            exact_contour_by_task[tid] = exact_contour_by_task.get(tid, 0.0) + float(p["area_mm2"])
            placed_layers_by_task[tid] = placed_layers_by_task.get(tid, 0) + 1

            p["bbox_share_ratio"] = round(share_ratio, 6)
            p["bbox_share_pct"] = round(share_ratio * 100.0, 2)
            p["allocated_area_mm2"] = round(alloc_mm2, 3)
            p["allocated_area_m2"] = round(alloc_m2, 6)
            p["allocated_cost_cny"] = alloc_cost
            clean_parts.append(p)

            ts = sheet_task_layers.setdefault(
                tid,
                {
                    "task_id": tid,
                    "task_code": p["task_code"],
                    "artifact_name": p["artifact_name"],
                    "version_no": p["version_no"],
                    "task_status": p["task_status"],
                    "is_unfinalized": p["is_unfinalized"],
                    "layer_codes": [],
                    "allocated_area_mm2": 0.0,
                },
            )
            ts["layer_codes"].append(p["layer_code"])
            ts["allocated_area_mm2"] += alloc_mm2

        tasks_on_sheet = []
        for ts in sheet_task_layers.values():
            ts["allocated_area_mm2"] = round(ts["allocated_area_mm2"], 3)
            ts["allocated_area_m2"] = round(ts["allocated_area_mm2"] / MM2_PER_M2, 6)
            tasks_on_sheet.append(ts)

        util_pct = (used_contour_area / sheet_area_mm2) * 100.0 if sheet_area_mm2 > 0 else 0.0
        bbox_util_pct = (used_bbox_area / sheet_area_mm2) * 100.0 if sheet_area_mm2 > 0 else 0.0
        sheet_cost_cny = (
            round((sheet_area_mm2 / MM2_PER_M2) * unit_price_cny_m2, 2)
            if unit_price_cny_m2 is not None
            else None
        )

        sheets_out.append(
            {
                "sheet_index": sheet["sheet_index"],
                "sheet_code": f"板 {sheet['sheet_index']}",
                "sheet_length_mm": round(s_len, 4),
                "sheet_width_mm": round(s_wid, 4),
                "sheet_area_mm2": round(sheet_area_mm2, 3),
                "sheet_area_m2": round(sheet_area_mm2 / MM2_PER_M2, 6),
                "sheet_cost_cny": sheet_cost_cny,
                "part_count": len(clean_parts),
                "task_count": len(tasks_on_sheet),
                "tasks_on_sheet": tasks_on_sheet,
                "used_contour_area_mm2": round(used_contour_area, 3),
                "used_bbox_area_mm2": round(used_bbox_area, 3),
                "utilization_pct": round(util_pct, 2),
                "bbox_utilization_pct": round(bbox_util_pct, 2),
                "collision_check": collision_report,
                "parts": clean_parts,
            }
        )

    sheet_count = len(sheets_out)
    total_sheet_area_mm2 = sheet_count * sheet_area_mm2
    overall_util_pct = (
        (total_contour_area_mm2 / total_sheet_area_mm2) * 100.0 if total_sheet_area_mm2 > 0 else 0.0
    )
    overall_bbox_util_pct = (
        (total_bbox_area_mm2 / total_sheet_area_mm2) * 100.0 if total_sheet_area_mm2 > 0 else 0.0
    )

    return {
        "sheet_count": sheet_count,
        "placed_count": sum(s["part_count"] for s in sheets_out),
        "unplaced_count": len(unplaced_parts),
        "unplaced_parts": unplaced_parts,
        "total_sheet_area_mm2": round(total_sheet_area_mm2, 3),
        "total_sheet_area_m2": round(total_sheet_area_mm2 / MM2_PER_M2, 6),
        "total_contour_area_mm2": round(total_contour_area_mm2, 3),
        "total_bbox_area_mm2": round(total_bbox_area_mm2, 3),
        "overall_utilization_pct": round(overall_util_pct, 2),
        "overall_bbox_utilization_pct": round(overall_bbox_util_pct, 2),
        "collision_check": {
            "passed": all_checks_passed and len(unplaced_parts) == 0,
            "overlap_pair_count": total_overlap_pairs,
            "out_of_bounds_count": total_out_of_bounds,
            "min_clearance_mm": round(global_min_clearance, 4) if global_min_clearance is not None else None,
        },
        "sheets": sheets_out,
        "_exact_allocated_by_task": exact_allocated_by_task,
        "_exact_bbox_by_task": exact_bbox_by_task,
        "_exact_contour_by_task": exact_contour_by_task,
        "_placed_layers_by_task": placed_layers_by_task,
    }


def nest_multi_task_layers(
    tasks: Sequence[Mapping[str, Any]],
    sheet_length_mm: float = DEFAULT_SHEET_LENGTH_MM,
    sheet_width_mm: float = DEFAULT_SHEET_WIDTH_MM,
    margin_mm: float = DEFAULT_MARGIN_MM,
    part_gap_mm: float = DEFAULT_PART_GAP_MM,
    kerf_mm: float = 0.0,
    allow_rotation: bool = True,
    equipment: Mapping[str, Any] | None = None,
    forced_rotation_deg: int | None = None,
) -> dict[str, Any]:
    """Group multiple tasks' layers by (material, thickness_mm), nest each group, and allocate costs.

    All geometric dimensions are strictly in millimetres (mm).
    Material cost only (no labor).
    """
    if not tasks:
        raise ValueError("参与拼板的任务列表为空，请至少勾选 1 个已生成分层方案的任务。")

    s_len = float(sheet_length_mm)
    s_wid = float(sheet_width_mm)
    margin = float(margin_mm)
    part_gap = float(part_gap_mm)
    kerf = float(kerf_mm)

    if not math.isfinite(s_len) or s_len <= 0.0:
        raise ValueError("板材长度必须为大于 0 的毫米（mm）数值。")
    if not math.isfinite(s_wid) or s_wid <= 0.0:
        raise ValueError("板材宽度必须为大于 0 的毫米（mm）数值。")
    if not math.isfinite(margin) or margin < 0.0:
        raise ValueError("板材留边必须为非负毫米（mm）数值。")
    if not math.isfinite(part_gap) or part_gap < 0.0:
        raise ValueError("件间间距必须为非负毫米（mm）数值。")
    if not math.isfinite(kerf) or kerf < 0.0:
        raise ValueError("刀宽补偿必须为非负毫米（mm）数值。")
    if forced_rotation_deg is not None and int(forced_rotation_deg) not in (0, 90):
        raise ValueError("轮廓旋转只支持 0° 或 90°。")
    forced_rotation = int(forced_rotation_deg) if forced_rotation_deg is not None else None

    usable_len = s_len - 2.0 * margin
    usable_wid = s_wid - 2.0 * margin
    if usable_len <= 1e-3 or usable_wid <= 1e-3:
        raise ValueError(
            f"板材留边（{margin:.1f} mm）过大，超出板材尺寸 {s_len:.1f} × {s_wid:.1f} mm。"
        )

    effective_gap = round(part_gap + kerf, 4)

    # Track duplicate task codes across versions so part_code stays 100% unique
    task_code_counts: dict[str, int] = {}
    for t in tasks:
        tc = str(t.get("task_code") or f"T{t.get('task_id', 0)}").strip()
        task_code_counts[tc] = task_code_counts.get(tc, 0) + 1

    # Step 1: Validate tasks, detect unfinalized tasks, compute single-task baselines, and group parts
    unfinalized_tasks: list[dict[str, Any]] = []
    warnings: list[dict[str, str]] = []
    seen_warning_keys: set[tuple[str, str]] = set()

    def _add_warning(w: dict[str, str]) -> None:
        key = (w.get("code", ""), w.get("message", ""))
        if key not in seen_warning_keys:
            seen_warning_keys.add(key)
            warnings.append(w)

    # Group key: (material_id_or_neg1, material_name, round(thickness_mm, 2))
    groups_map: dict[tuple[int, str, float], dict[str, Any]] = {}
    task_meta_by_id: dict[int, dict[str, Any]] = {}
    task_order: list[int] = []
    single_task_baselines: dict[int, dict[str, Any]] = {}

    for idx_t, t in enumerate(tasks, start=1):
        task_id = int(t.get("task_id", idx_t))
        if task_id in task_meta_by_id:
            continue
        task_order.append(task_id)

        task_code = str(t.get("task_code") or f"PS-{task_id:04d}").strip()
        artifact_name = str(t.get("artifact_name") or "未命名文物").strip()
        version_no = int(t.get("version_no") or 1)
        task_status = str(t.get("status") or "draft").strip().lower()
        is_unfinalized = _is_task_unfinalized(task_status)

        raw_layers = t.get("layers") or []
        if not raw_layers:
            raise ValueError(
                f"任务 {task_code}（{artifact_name}）尚未生成分层方案，无法参与多任务拼板。"
            )

        mat = dict(t.get("material") or {})
        raw_mat_id = mat.get("id")
        mat_id = int(raw_mat_id) if raw_mat_id is not None else None
        mat_name = str(mat.get("name") or "未指定材料").strip() or "未指定材料"
        mat_grade = str(mat.get("grade") or "").strip()
        mat_status = str(mat.get("status") or "draft").strip().lower()
        unit_price = _parse_optional_unit_price(mat.get("unit_price_cny_m2"))

        default_thickness = t.get("sheet_thickness_mm")
        if default_thickness is None and raw_layers:
            default_thickness = raw_layers[0].get("thickness_mm")
        task_thickness_mm = round(float(default_thickness or 0.0), 2)
        if task_thickness_mm <= 0.0:
            raise ValueError(
                f"任务 {task_code}（{artifact_name}）缺少有效的板厚（mm）参数，无法按材料与板厚分组。"
            )

        if is_unfinalized:
            unfinalized_tasks.append(
                {
                    "task_id": task_id,
                    "task_code": task_code,
                    "artifact_name": artifact_name,
                    "version_no": version_no,
                    "status": task_status,
                    "status_label": TASK_STATUS_LABELS.get(task_status, task_status),
                }
            )

        # Evaluate single-task baseline using unchanged nest_layers_on_sheets
        single_res = nest_layers_on_sheets(
            layers=raw_layers,
            sheet_length_mm=s_len,
            sheet_width_mm=s_wid,
            margin_mm=margin,
            part_gap_mm=part_gap,
            kerf_mm=kerf,
            allow_rotation=allow_rotation,
            forced_rotation_deg=forced_rotation,
        )
        single_task_baselines[task_id] = single_res

        task_meta_by_id[task_id] = {
            "task_id": task_id,
            "task_code": task_code,
            "artifact_name": artifact_name,
            "version_no": version_no,
            "task_status": task_status,
            "task_status_label": TASK_STATUS_LABELS.get(task_status, task_status),
            "is_unfinalized": is_unfinalized,
            "material": mat,
            "material_id": mat_id,
            "material_name": mat_name,
            "material_grade": mat_grade,
            "material_status": mat_status,
            "unit_price_cny_m2": unit_price,
            "sheet_thickness_mm": task_thickness_mm,
            "total_layer_count": len(raw_layers),
        }

        label_task_tag = (
            f"{task_code} v{version_no}" if task_code_counts.get(task_code, 0) > 1 else task_code
        )

        # Put every layer into its (material, thickness_mm) group
        for l_pos, lyr in enumerate(raw_layers, start=1):
            l_idx = int(lyr.get("layer_index", l_pos))
            l_code = str(lyr.get("layer_code") or f"L{l_idx}")
            lyr_t = round(float(lyr.get("thickness_mm") or task_thickness_mm), 2)
            if lyr_t <= 0.0:
                lyr_t = task_thickness_mm

            g_key = (mat_id if mat_id is not None else -1, mat_name, lyr_t)
            if g_key not in groups_map:
                groups_map[g_key] = {
                    "group_key": f"{mat_id if mat_id is not None else mat_name}_{lyr_t:.2f}mm",
                    "material_id": mat_id,
                    "material_name": mat_name,
                    "material_grade": mat_grade,
                    "material_status": mat_status,
                    "material": mat,
                    "unit_price_cny_m2": unit_price,
                    "sheet_thickness_mm": lyr_t,
                    "task_ids": [],
                    "parts": [],
                }
            grp = groups_map[g_key]
            if task_id not in grp["task_ids"]:
                grp["task_ids"].append(task_id)

            grp["parts"].append(
                {
                    "part_code": f"{label_task_tag}-{l_code}",
                    "task_id": task_id,
                    "task_code": task_code,
                    "artifact_name": artifact_name,
                    "version_no": version_no,
                    "task_status": task_status,
                    "is_unfinalized": is_unfinalized,
                    "layer_index": l_idx,
                    "layer_code": l_code,
                    "thickness_mm": lyr_t,
                    "offset_mm": float(lyr.get("offset_mm", 0.0)),
                    "scale_ratio": float(lyr.get("scale_ratio", 1.0)),
                    "z_start_mm": float(lyr.get("z_start_mm", 0.0)),
                    "z_end_mm": float(lyr.get("z_end_mm", 0.0)),
                    "polyline_mm": lyr["polyline_mm"],
                }
            )

    if unfinalized_tasks:
        names_desc = "、".join(
            f"{item['task_code']}({item['status_label']})" for item in unfinalized_tasks
        )
        _add_warning(
            {
                "code": "unfinalized_tasks_in_batch",
                "level": "warning",
                "title": "包含未定稿任务",
                "message": (
                    f"当前拼板包含 {len(unfinalized_tasks)} 个未定稿任务（{names_desc}）："
                    "设计轮廓或参数仍可能调整，正式投产切割前请确认定稿状态！"
                ),
            }
        )

    # Step 2: Nest each (material, thickness_mm) group independently
    groups_out: list[dict[str, Any]] = []
    all_allocated_exact: dict[int, float] = {tid: 0.0 for tid in task_order}
    all_bbox_exact: dict[int, float] = {tid: 0.0 for tid in task_order}
    all_contour_exact: dict[int, float] = {tid: 0.0 for tid in task_order}
    all_placed_layers: dict[int, int] = {tid: 0 for tid in task_order}
    all_unplaced: list[dict[str, Any]] = []

    total_sheet_count = 0
    total_sheet_area_mm2 = 0.0
    total_contour_area_mm2 = 0.0
    total_bbox_area_mm2 = 0.0
    all_collision_passed = True
    total_overlap_pairs = 0
    total_out_of_bounds = 0
    global_min_clearance: float | None = None
    has_unpriced_materials = False

    # Deterministic group order: by material_name, thickness_mm
    sorted_group_keys = sorted(groups_map.keys(), key=lambda k: (k[1], k[2], k[0]))
    for g_idx, g_key in enumerate(sorted_group_keys, start=1):
        grp = groups_map[g_key]
        unit_price = grp["unit_price_cny_m2"]
        if unit_price is None:
            has_unpriced_materials = True
            _add_warning(
                {
                    "code": "material_missing_unit_price",
                    "level": "info",
                    "title": "材料未设置单价",
                    "message": (
                        f"材料「{grp['material_name']}」尚未在材料档案中填写单价（元/㎡），"
                        "将正常分摊耗材面积，材料成本暂计为待补充。"
                    ),
                }
            )

        # Equipment + material + thickness craft/safety warnings
        for pw in evaluate_process_warnings(
            equipment=equipment,
            material=grp["material"],
            sheet_thickness_mm=grp["sheet_thickness_mm"],
        ):
            _add_warning(pw)

        packed = _pack_group_parts(
            group_parts=grp["parts"],
            sheet_length_mm=s_len,
            sheet_width_mm=s_wid,
            margin_mm=margin,
            part_gap_mm=part_gap,
            kerf_mm=kerf,
            allow_rotation=allow_rotation,
            unit_price_cny_m2=unit_price,
            forced_rotation_deg=forced_rotation,
        )

        # Accumulate exact per-task allocations
        for tid, area_val in packed["_exact_allocated_by_task"].items():
            all_allocated_exact[tid] = all_allocated_exact.get(tid, 0.0) + area_val
        for tid, bbox_val in packed["_exact_bbox_by_task"].items():
            all_bbox_exact[tid] = all_bbox_exact.get(tid, 0.0) + bbox_val
        for tid, cont_val in packed["_exact_contour_by_task"].items():
            all_contour_exact[tid] = all_contour_exact.get(tid, 0.0) + cont_val
        for tid, cnt_val in packed["_placed_layers_by_task"].items():
            all_placed_layers[tid] = all_placed_layers.get(tid, 0) + cnt_val

        # Group-level single-task comparison
        grp_single_sheets = sum(
            int(single_task_baselines[tid]["sheet_count"]) for tid in grp["task_ids"]
        )
        grp_single_area = sum(
            float(single_task_baselines[tid]["total_sheet_area_mm2"]) for tid in grp["task_ids"]
        )
        grp_single_util = (
            (packed["total_contour_area_mm2"] / grp_single_area) * 100.0
            if grp_single_area > 0.0
            else 0.0
        )
        grp_single_bbox_util = (
            (packed["total_bbox_area_mm2"] / grp_single_area) * 100.0
            if grp_single_area > 0.0
            else 0.0
        )

        grp_cost_cny = (
            round((packed["total_sheet_area_mm2"] / MM2_PER_M2) * unit_price, 2)
            if unit_price is not None
            else None
        )

        total_sheet_count += int(packed["sheet_count"])
        total_sheet_area_mm2 += float(packed["total_sheet_area_mm2"])
        total_contour_area_mm2 += float(packed["total_contour_area_mm2"])
        total_bbox_area_mm2 += float(packed["total_bbox_area_mm2"])
        if not packed["collision_check"]["passed"]:
            all_collision_passed = False
        total_overlap_pairs += int(packed["collision_check"]["overlap_pair_count"])
        total_out_of_bounds += int(packed["collision_check"]["out_of_bounds_count"])
        gmc = packed["collision_check"]["min_clearance_mm"]
        if gmc is not None and (global_min_clearance is None or gmc < global_min_clearance):
            global_min_clearance = gmc
        all_unplaced.extend(packed["unplaced_parts"])

        groups_out.append(
            {
                "group_index": g_idx,
                "group_key": grp["group_key"],
                "group_label": f"{grp['material_name']} · {grp['sheet_thickness_mm']:.1f} mm",
                "material_id": grp["material_id"],
                "material_name": grp["material_name"],
                "material_grade": grp["material_grade"],
                "material_status": grp["material_status"],
                "material_unfinalized": _is_material_unfinalized(grp["material_status"]),
                "unit_price_cny_m2": unit_price,
                "sheet_thickness_mm": grp["sheet_thickness_mm"],
                "task_ids": list(grp["task_ids"]),
                "task_count": len(grp["task_ids"]),
                "total_parts": len(grp["parts"]),
                "placed_count": packed["placed_count"],
                "unplaced_count": packed["unplaced_count"],
                "unplaced_parts": packed["unplaced_parts"],
                "sheet_count": packed["sheet_count"],
                "total_sheet_area_mm2": packed["total_sheet_area_mm2"],
                "total_sheet_area_m2": packed["total_sheet_area_m2"],
                "total_contour_area_mm2": packed["total_contour_area_mm2"],
                "total_bbox_area_mm2": packed["total_bbox_area_mm2"],
                "total_material_cost_cny": grp_cost_cny,
                "overall_utilization_pct": packed["overall_utilization_pct"],
                "overall_bbox_utilization_pct": packed["overall_bbox_utilization_pct"],
                "single_task_sheet_count": grp_single_sheets,
                "sheets_saved": grp_single_sheets - packed["sheet_count"],
                "single_task_utilization_pct": round(grp_single_util, 2),
                "single_task_bbox_utilization_pct": round(grp_single_bbox_util, 2),
                "utilization_gain_pct": round(packed["overall_utilization_pct"] - grp_single_util, 2),
                "bbox_utilization_gain_pct": round(
                    packed["overall_bbox_utilization_pct"] - grp_single_bbox_util, 2
                ),
                "collision_check": packed["collision_check"],
                "sheets": packed["sheets"],
            }
        )

    # Step 3: Build per-task consumable area & material cost allocation summary
    task_allocations: list[dict[str, Any]] = []
    total_material_cost_cny = 0.0
    single_total_sheets = 0
    single_total_sheet_area_mm2 = 0.0
    single_total_material_cost_cny = 0.0

    for tid in task_order:
        meta = task_meta_by_id[tid]
        base = single_task_baselines[tid]
        alloc_mm2 = round(all_allocated_exact.get(tid, 0.0), 3)
        alloc_m2 = round(alloc_mm2 / MM2_PER_M2, 6)
        unit_price = meta["unit_price_cny_m2"]
        mat_cost = round((alloc_mm2 / MM2_PER_M2) * unit_price, 2) if unit_price is not None else None
        if mat_cost is not None:
            total_material_cost_cny += mat_cost

        s_sheets = int(base["sheet_count"])
        s_area_mm2 = float(base["total_sheet_area_mm2"])
        single_total_sheets += s_sheets
        single_total_sheet_area_mm2 += s_area_mm2
        s_cost = round((s_area_mm2 / MM2_PER_M2) * unit_price, 2) if unit_price is not None else None
        if s_cost is not None:
            single_total_material_cost_cny += s_cost

        task_allocations.append(
            {
                "task_id": tid,
                "task_code": meta["task_code"],
                "artifact_name": meta["artifact_name"],
                "version_no": meta["version_no"],
                "task_status": meta["task_status"],
                "task_status_label": meta["task_status_label"],
                "is_unfinalized": meta["is_unfinalized"],
                "material_id": meta["material_id"],
                "material_name": meta["material_name"],
                "material_grade": meta["material_grade"],
                "material_status": meta["material_status"],
                "sheet_thickness_mm": meta["sheet_thickness_mm"],
                "layer_count": all_placed_layers.get(tid, 0),
                "total_layer_count": meta["total_layer_count"],
                "bbox_area_mm2": round(all_bbox_exact.get(tid, 0.0), 3),
                "contour_area_mm2": round(all_contour_exact.get(tid, 0.0), 3),
                "allocated_area_mm2": alloc_mm2,
                "allocated_area_m2": alloc_m2,
                "unit_price_cny_m2": unit_price,
                "material_cost_cny": mat_cost,
                "single_task_sheet_count": s_sheets,
                "single_task_sheet_area_mm2": round(s_area_mm2, 3),
                "single_task_sheet_area_m2": round(s_area_mm2 / MM2_PER_M2, 6),
                "single_task_utilization_pct": float(base["overall_utilization_pct"]),
                "single_task_bbox_utilization_pct": float(base["overall_bbox_utilization_pct"]),
                "single_task_material_cost_cny": s_cost,
            }
        )

    total_material_cost_cny = round(total_material_cost_cny, 2)
    single_total_material_cost_cny = round(single_total_material_cost_cny, 2)

    overall_util_pct = (
        (total_contour_area_mm2 / total_sheet_area_mm2) * 100.0
        if total_sheet_area_mm2 > 0.0
        else 0.0
    )
    overall_bbox_util_pct = (
        (total_bbox_area_mm2 / total_sheet_area_mm2) * 100.0
        if total_sheet_area_mm2 > 0.0
        else 0.0
    )
    single_overall_util_pct = (
        (total_contour_area_mm2 / single_total_sheet_area_mm2) * 100.0
        if single_total_sheet_area_mm2 > 0.0
        else 0.0
    )
    single_overall_bbox_util_pct = (
        (total_bbox_area_mm2 / single_total_sheet_area_mm2) * 100.0
        if single_total_sheet_area_mm2 > 0.0
        else 0.0
    )

    sheets_saved = single_total_sheets - total_sheet_count
    area_saved_mm2 = round(single_total_sheet_area_mm2 - total_sheet_area_mm2, 3)
    cost_saved_cny = round(single_total_material_cost_cny - total_material_cost_cny, 2)

    messages: list[str] = []
    if all_unplaced:
        codes = "、".join(item["part_code"] for item in all_unplaced)
        messages.append(
            f"以下轮廓超出单张板材可用范围（{usable_len:.1f} × {usable_wid:.1f} mm）未能排入：{codes}。"
        )
    if total_sheet_count > 0:
        messages.append(
            f"共 {len(task_order)} 个任务按材料与板厚分为 {len(groups_out)} 组，排入 {total_sheet_count} 张板材"
            f"（单任务需 {single_total_sheets} 张，节省 {sheets_saved} 张），"
            f"净轮廓利用率 {overall_util_pct:.2f}%（单任务 {single_overall_util_pct:.2f}%），"
            f"包围盒利用率 {overall_bbox_util_pct:.2f}%（单任务 {single_overall_bbox_util_pct:.2f}%）。"
        )

    return {
        "unit": "mm",
        "cost_scope": "material_only",
        "cost_scope_note": "成本仅统计材料耗材费用（元），不含人工成本",
        "sheet_length_mm": round(s_len, 4),
        "sheet_width_mm": round(s_wid, 4),
        "margin_mm": round(margin, 4),
        "part_gap_mm": round(part_gap, 4),
        "kerf_mm": round(kerf, 4),
        "effective_gap_mm": effective_gap,
        "allow_rotation": bool(allow_rotation),
        "task_count": len(task_order),
        "group_count": len(groups_out),
        "total_sheet_count": total_sheet_count,
        "total_placed_count": sum(g["placed_count"] for g in groups_out),
        "total_unplaced_count": len(all_unplaced),
        "has_unplaced": len(all_unplaced) > 0,
        "total_allocated_area_mm2": round(total_sheet_area_mm2, 3),
        "total_allocated_area_m2": round(total_sheet_area_mm2 / MM2_PER_M2, 6),
        "total_contour_area_mm2": round(total_contour_area_mm2, 3),
        "total_bbox_area_mm2": round(total_bbox_area_mm2, 3),
        "total_material_cost_cny": total_material_cost_cny,
        "overall_utilization_pct": round(overall_util_pct, 2),
        "overall_bbox_utilization_pct": round(overall_bbox_util_pct, 2),
        "comparison": {
            "batch_total_sheets": total_sheet_count,
            "single_task_total_sheets": single_total_sheets,
            "sheets_saved": sheets_saved,
            "batch_overall_utilization_pct": round(overall_util_pct, 2),
            "single_task_overall_utilization_pct": round(single_overall_util_pct, 2),
            "utilization_gain_pct": round(overall_util_pct - single_overall_util_pct, 2),
            "batch_overall_bbox_utilization_pct": round(overall_bbox_util_pct, 2),
            "single_task_overall_bbox_utilization_pct": round(single_overall_bbox_util_pct, 2),
            "bbox_utilization_gain_pct": round(
                overall_bbox_util_pct - single_overall_bbox_util_pct, 2
            ),
            "single_task_total_area_mm2": round(single_total_sheet_area_mm2, 3),
            "single_task_total_area_m2": round(single_total_sheet_area_mm2 / MM2_PER_M2, 6),
            "sheet_area_saved_mm2": area_saved_mm2,
            "sheet_area_saved_m2": round(area_saved_mm2 / MM2_PER_M2, 6),
            "single_task_total_material_cost_cny": single_total_material_cost_cny,
            "material_cost_saved_cny": cost_saved_cny,
        },
        "collision_check": {
            "passed": all_collision_passed and len(all_unplaced) == 0,
            "overlap_pair_count": total_overlap_pairs,
            "out_of_bounds_count": total_out_of_bounds,
            "min_clearance_mm": round(global_min_clearance, 4) if global_min_clearance is not None else None,
        },
        "has_unfinalized_tasks": len(unfinalized_tasks) > 0,
        "unfinalized_tasks": unfinalized_tasks,
        "has_unpriced_materials": has_unpriced_materials,
        "warnings": warnings,
        "messages": messages,
        "unplaced_parts": all_unplaced,
        "groups": groups_out,
        "task_allocations": task_allocations,
    }


def export_multi_task_nested_dxf(
    output_dir: str,
    multi_nesting_result: Mapping[str, Any],
    batch_code: str = "",
    equipment_name: str = "",
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    exported_at: str | None = None,
    bed_length_mm: float | None = None,
    bed_width_mm: float | None = None,
    common_edge_gap_mm: float | None = None,
) -> dict[str, Any]:
    """Export multi-task nested sheets to one R2010 mm DXF file per sheet.

    Every DXF contains:
    - ``SHEET`` : Sheet boundary rectangle (mm).
    - ``CUT``   : Decimated closed LWPOLYLINE cutting contours (0 overlap).
    - ``MARK``  : Per-part task code + layer code ownership markings, plus sheet footer with
                  batch metadata, per-sheet task ownership summary, and unfinalized warnings.
    - ``DIM``   : Sheet linear dimensions (mm).
    """
    groups = multi_nesting_result.get("groups") or []
    if not groups:
        raise ValueError("多任务拼板结果为空，无法导出拼板 DXF。")

    raw_out = Path(str(output_dir).strip()).expanduser()
    if raw_out.suffix.lower() == ".dxf":
        out_dir = raw_out.parent
        prefix_override = _sanitize_filename_stem(raw_out.stem, fallback="packstudio_batch")
    else:
        out_dir = raw_out
        prefix_override = None

    if not out_dir.exists() or not out_dir.is_dir():
        raise FileNotFoundError(f"导出目录不存在：{out_dir}")

    safe_batch = _sanitize_dxf_text(batch_code or "BATCH", fallback="BATCH")
    safe_equipment = _sanitize_dxf_text(equipment_name, fallback="") if equipment_name else ""
    safe_exported_at = (
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not exported_at or not str(exported_at).strip()
        else _sanitize_dxf_text(exported_at, fallback="1970-01-01 00:00:00")
    )
    batch_has_unfinalized = bool(multi_nesting_result.get("has_unfinalized_tasks", False))

    output_files: list[str] = []
    sheet_files: list[dict[str, Any]] = []
    worst_chord_err = 0.0
    total_raw = 0
    total_dec = 0
    global_sheet_seq = 0

    from .rules_engine import build_cutting_hints, outer_cut_sequence, sheet_hint_lines

    for grp in groups:
        sheets = grp.get("sheets") or []
        group_hints = build_cutting_hints(
            {
                "kerf_mm": float(multi_nesting_result.get("kerf_mm") or 0.0),
                "sheets": sheets,
                "unplaced_parts": grp.get("unplaced_parts") or [],
            },
            kerf_mm=float(multi_nesting_result.get("kerf_mm") or 0.0),
            bed_length_mm=bed_length_mm,
            bed_width_mm=bed_width_mm,
            common_edge_gap_mm=common_edge_gap_mm,
        )
        if not sheets:
            continue

        mat_name = _sanitize_dxf_text(str(grp.get("material_name") or "EPE"), fallback="EPE")
        mat_status = str(grp.get("material_status") or "draft")
        mat_unfinalized = _is_material_unfinalized(mat_status)
        mat_status_label = _material_status_label(mat_status) or mat_status
        thick_mm = float(grp.get("sheet_thickness_mm") or 0.0)
        thick_tag = f"{thick_mm:g}mm"
        mat_stem = _sanitize_filename_stem(mat_name, fallback="material")
        batch_stem = prefix_override or _sanitize_filename_stem(safe_batch, fallback="BATCH")
        unfin_mat_suffix = f"_{MATERIAL_UNFINALIZED_TAG}" if mat_unfinalized else ""
        group_sheet_count = len(sheets)

        for sheet in sheets:
            global_sheet_seq += 1
            s_idx = int(sheet["sheet_index"])
            s_len = float(sheet["sheet_length_mm"])
            s_wid = float(sheet["sheet_width_mm"])
            util_pct = float(sheet.get("utilization_pct", 0.0))
            bbox_util_pct = float(sheet.get("bbox_utilization_pct", 0.0))
            parts = sheet.get("parts") or []

            sheet_unfinalized_tasks = sorted(
                {
                    str(p.get("task_code") or "")
                    for p in parts
                    if bool(p.get("is_unfinalized", False))
                }
            )
            unfin_task_suffix = "_含未定稿任务" if sheet_unfinalized_tasks else ""
            file_name = (
                f"{batch_stem}_{mat_stem}_{thick_tag}_板{s_idx}"
                f"{unfin_mat_suffix}{unfin_task_suffix}.dxf"
            )
            file_path = out_dir / file_name

            # Build per-sheet task ownership summary string
            layers_by_task: dict[str, list[str]] = {}
            for p in parts:
                tc = _sanitize_dxf_text(str(p.get("task_code") or ""), fallback="TASK")
                lc = _sanitize_dxf_text(str(p.get("layer_code") or "L1"), fallback="L1")
                layers_by_task.setdefault(tc, []).append(lc)
            ownership_summary = "; ".join(
                f"{tc}({','.join(lcs)})" for tc, lcs in layers_by_task.items()
            )

            doc = _init_mm_dxf_document(f"{safe_batch}_{mat_name}_{thick_tag}")
            doc.header.custom_vars.append("PACKSTUDIO_EXPORT_MODE", "multi_task_nested_sheet")
            doc.header.custom_vars.append("PACKSTUDIO_BATCH_CODE", safe_batch)
            doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_NAME", mat_name)
            doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_STATUS", mat_status_label)
            doc.header.custom_vars.append("PACKSTUDIO_SHEET_THICKNESS_MM", f"{thick_mm:.2f} mm")
            doc.header.custom_vars.append("PACKSTUDIO_SHEET_INDEX", f"{s_idx}/{group_sheet_count}")
            doc.header.custom_vars.append("PACKSTUDIO_SHEET_SIZE_MM", f"{s_len:.2f} x {s_wid:.2f} mm")
            doc.header.custom_vars.append("PACKSTUDIO_UTILIZATION_PCT", f"{util_pct:.2f}%")
            doc.header.custom_vars.append("PACKSTUDIO_TASKS_ON_SHEET", ownership_summary)
            if safe_equipment:
                doc.header.custom_vars.append("PACKSTUDIO_EQUIPMENT", safe_equipment)
            if mat_unfinalized:
                doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_UNFINALIZED", MATERIAL_UNFINALIZED_TAG)
            if sheet_unfinalized_tasks:
                doc.header.custom_vars.append(
                    "PACKSTUDIO_UNFINALIZED_TASKS", ",".join(sheet_unfinalized_tasks)
                )
            doc.header.custom_vars.append("PACKSTUDIO_EXPORTED_AT", safe_exported_at)
            doc.header.custom_vars.append("PACKSTUDIO_UNIT", "mm")

            doc.layers.add(
                "SHEET",
                color=8,
                linetype="DASHED" if "DASHED" in doc.linetypes else "Continuous",
                lineweight=18,
            )
            doc.layers.add("CUT", color=1, linetype="Continuous", lineweight=25)
            doc.layers.add("MARK", color=5, linetype="Continuous", lineweight=18)
            doc.layers.add("DIM", color=3, linetype="Continuous", lineweight=18)

            msp = doc.modelspace()

            # Sheet boundary
            msp.add_lwpolyline(
                [
                    (0.0, 0.0),
                    (round(s_len, 4), 0.0),
                    (round(s_len, 4), round(s_wid, 4)),
                    (0.0, round(s_wid, 4)),
                ],
                close=True,
                dxfattribs={"layer": "SHEET"},
            )

            # Each placed part: CUT closed polyline + MARK task/layer ownership text
            for part in parts:
                poly = np.asarray(part["placed_polyline_mm"], dtype=np.float64)
                dec_pts, raw_n, dec_n, chord_err, _ = decimate_closed_polyline_mm(
                    poly, chord_tolerance_mm=chord_tolerance_mm
                )
                total_raw += raw_n
                total_dec += dec_n
                worst_chord_err = max(worst_chord_err, chord_err)

                cut_pts = [(float(pt[0]), float(pt[1])) for pt in dec_pts]
                msp.add_lwpolyline(cut_pts, close=True, dxfattribs={"layer": "CUT"})

                bb = part["bbox_mm"]
                cx = 0.5 * (float(bb["min_x_mm"]) + float(bb["max_x_mm"]))
                cy = 0.5 * (float(bb["min_y_mm"]) + float(bb["max_y_mm"]))
                pw = float(part["placed_width_mm"])
                ph = float(part["placed_height_mm"])
                part_txt_h = max(3.0, min(14.0, min(pw, ph) * 0.09))

                p_task = _sanitize_dxf_text(str(part.get("task_code") or ""), fallback="TASK")
                p_layer = _sanitize_dxf_text(str(part.get("layer_code") or "L1"), fallback="L1")
                p_art = _sanitize_dxf_text(str(part.get("artifact_name") or ""), fallback="")
                if len(p_art) > 12:
                    p_art = p_art[:11] + "…"
                rot_tag = f" R{part['rotation_deg']}°" if int(part.get("rotation_deg", 0)) else ""
                unfin_tag = " [未定稿]" if bool(part.get("is_unfinalized", False)) else ""

                cut_no = outer_cut_sequence(group_hints, s_idx, str(part.get("part_code") or p_layer))
                order_tag = f"#{cut_no} " if cut_no is not None else ""
                primary_label = f"{order_tag}{p_task} {p_layer}{rot_tag}"
                if p_art and ph >= part_txt_h * 3.8:
                    txt1 = msp.add_text(
                        primary_label,
                        height=round(part_txt_h, 3),
                        dxfattribs={"layer": "MARK"},
                    )
                    txt1.set_placement(
                        (round(cx, 4), round(cy + part_txt_h * 0.72, 4)),
                        align=TextEntityAlignment.MIDDLE_CENTER,
                    )
                    sub_h = max(2.2, round(part_txt_h * 0.72, 3))
                    txt2 = msp.add_text(
                        f"{p_art}{unfin_tag}",
                        height=sub_h,
                        dxfattribs={"layer": "MARK"},
                    )
                    txt2.set_placement(
                        (round(cx, 4), round(cy - part_txt_h * 0.72, 4)),
                        align=TextEntityAlignment.MIDDLE_CENTER,
                    )
                else:
                    txt = msp.add_text(
                        f"{primary_label}{unfin_tag}",
                        height=round(part_txt_h, 3),
                        dxfattribs={"layer": "MARK"},
                    )
                    txt.set_placement(
                        (round(cx, 4), round(cy, 4)),
                        align=TextEntityAlignment.MIDDLE_CENTER,
                    )

            # Sheet dimensions on DIM
            max_side = max(s_len, s_wid)
            dim_txt = max(5.0, min(18.0, max_side * 0.014))
            dim_offset = max(16.0, dim_txt * 2.8)
            _add_bbox_and_dimensions(
                doc=doc,
                msp=msp,
                dim_layer="DIM",
                min_x=0.0,
                min_y=0.0,
                max_x=s_len,
                max_y=s_wid,
                dim_txt=dim_txt,
                dim_offset=dim_offset,
            )

            # Metadata footer block on MARK (below sheet, y < 0)
            info_h = max(4.0, min(12.0, max_side * 0.010))
            info_step = info_h * 1.65
            info_y0 = -max(14.0, info_h * 2.5)
            info_lines = [
                f"Batch: {safe_batch} | Group: {mat_name} ({thick_mm:.1f} mm) | Sheet: {s_idx}/{group_sheet_count}",
                f"Tasks Ownership: {ownership_summary}",
                f"Sheet: {s_len:.1f} x {s_wid:.1f} mm | Parts: {len(parts)} | Util: {util_pct:.2f}% (BBox {bbox_util_pct:.2f}%)",
                f"Material: {mat_name} [{mat_status_label}] T={thick_mm:.1f} mm"
                + (f" | Equipment: {safe_equipment}" if safe_equipment else ""),
                f"Exported: {safe_exported_at} | Unit: mm",
            ]
            if sheet_unfinalized_tasks:
                info_lines.insert(
                    0,
                    f"WARNING: 【含未定稿任务】 {', '.join(sheet_unfinalized_tasks)} — 投产切割前请确认定稿！",
                )
            if mat_unfinalized:
                info_lines.insert(
                    0, f"WARNING: 【{MATERIAL_UNFINALIZED_TAG}】 Material: {mat_name}"
                )
            info_lines.extend(sheet_hint_lines(group_hints, s_idx))

            for idx_line, text_line in enumerate(info_lines):
                t_ent = msp.add_text(
                    text_line, height=round(info_h, 3), dxfattribs={"layer": "MARK"}
                )
                t_ent.set_placement(
                    (0.0, round(info_y0 - idx_line * info_step, 4)),
                    align=TextEntityAlignment.TOP_LEFT,
                )

            zoom.extents(msp)
            doc.saveas(str(file_path))
            resolved = str(file_path.resolve())
            output_files.append(resolved)
            sheet_files.append(
                {
                    "file_path": resolved,
                    "file_name": file_path.name,
                    "group_label": grp.get("group_label") or f"{mat_name} · {thick_mm:.1f} mm",
                    "material_name": mat_name,
                    "sheet_thickness_mm": thick_mm,
                    "sheet_index": s_idx,
                    "part_count": len(parts),
                    "ownership_summary": ownership_summary,
                }
            )

    if not output_files:
        raise ValueError("拼板结果中没有可导出的有效板材。")

    return {
        "unit": "mm",
        "dxf_version": "AC1024",
        "batch_code": safe_batch,
        "sheet_count": global_sheet_seq,
        "primary_path": output_files[0],
        "output_files": output_files,
        "sheet_files": sheet_files,
        "total_raw_vertex_count": total_raw,
        "total_decimated_vertex_count": total_dec,
        "max_chord_error_mm": round(worst_chord_err, 4),
        "has_unfinalized_tasks": batch_has_unfinalized,
    }
