"""Outsource package ZIP exporter for PackStudio (DXF + Job Sheet PDF + Material BOM).

All physical dimensions are strictly in millimetres (mm).
"""

from __future__ import annotations

import csv
import io
import json
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from .dxf_export import (
    DEFAULT_DXF_CHORD_TOLERANCE_MM,
    MATERIAL_UNFINALIZED_TAG,
    _is_material_unfinalized,
    _material_status_label,
    _sanitize_filename_stem,
    export_contour_dxf,
    export_layered_dxf,
)
from .job_sheet import (
    EQUIPMENT_OUTPUT_LABELS,
    EQUIPMENT_TYPE_LABELS,
    MATERIAL_TYPE_LABELS,
    generate_job_sheet_pdf,
)
from .mesh_slice import extract_slicing_warning_summary
from .nesting import evaluate_process_warnings, export_nested_sheet_dxf


def _normalize_zip_output_path(output_path: str) -> Path:
    raw = str(output_path).strip()
    if not raw:
        raise ValueError("output_path must not be empty.")
    path = Path(raw).expanduser()
    if path.suffix.lower() != ".zip":
        path = path.with_suffix(".zip")
    if not path.parent.exists():
        raise FileNotFoundError(f"Export directory does not exist: {path.parent}")
    return path


def _build_bom_csv(
    task_code: str,
    project_name: str,
    material: Mapping[str, Any] | None,
    equipment: Mapping[str, Any] | None,
    layer_plan: Mapping[str, Any] | None,
    nesting_result: Mapping[str, Any] | None,
    offset_mm: float,
    tolerance_mm: float,
    warnings: list[dict[str, str]],
    exported_at: str,
    box_design: Mapping[str, Any] | None = None,
    material_cost: Mapping[str, Any] | None = None,
    orientation_record: Mapping[str, Any] | None = None,
    no_pressure_zones: list[dict[str, Any]] | None = None,
) -> str:
    """Build UTF-8-with-BOM CSV string containing Material BOM, Sheet usage, and Layer schedule."""
    buf = io.StringIO()
    writer = csv.writer(buf)

    mat = material or {}
    eq = equipment or {}
    mat_name = str(mat.get("name") or "EPE-DEFAULT")
    mat_status = _material_status_label(str(mat.get("status") or "draft")) or "未定版"
    mat_type = MATERIAL_TYPE_LABELS.get(str(mat.get("material_type") or "cushion"), "缓冲")
    eq_name = str(eq.get("name") or "未指定设备")
    eq_type = EQUIPMENT_TYPE_LABELS.get(str(eq.get("equipment_type") or ""), str(eq.get("equipment_type") or "—"))
    eq_out = EQUIPMENT_OUTPUT_LABELS.get(str(eq.get("output_format") or ""), str(eq.get("output_format") or "—"))

    sheet_len = float((nesting_result or {}).get("sheet_length_mm") or 0.0)
    sheet_wid = float((nesting_result or {}).get("sheet_width_mm") or 0.0)
    sheet_cnt = int((nesting_result or {}).get("sheet_count") or 0)
    util_pct = float((nesting_result or {}).get("overall_utilization_pct") or 0.0)
    part_gap = float((nesting_result or {}).get("part_gap_mm") or 0.0)
    margin_mm = float((nesting_result or {}).get("margin_mm") or 0.0)
    sheet_thick = float((layer_plan or {}).get("sheet_thickness_mm") or 0.0)
    artifact_h = float((layer_plan or {}).get("artifact_height_mm") or 0.0)
    total_liner_h = float((layer_plan or {}).get("total_liner_height_mm") or 0.0)

    writer.writerow(["PackStudio 外协包装材料表（BOM）"])
    writer.writerow(["任务编号", task_code, "项目名称", project_name, "制单时间", exported_at, "尺寸单位", "mm"])
    writer.writerow([])

    writer.writerow(["【一、材料汇总（mm）】"])
    writer.writerow([
        "材料名称", "牌号", "类型", "供应商", "密度 (kg/m³)", "pH",
        "单层板厚 (mm)", "器物高度 (mm)", "内衬总高 (mm)",
        "板材长 (mm)", "板材宽 (mm)", "用板张数", "排版利用率 (%)",
        "材料单价 (元/㎡)", "分摊耗材面积 (㎡)", "材料成本 (元·不含人工)",
        "材料状态", "检测报告编号", "报告有效期",
    ])
    mc = material_cost or {}
    mc_price = mc.get("unit_price_cny_m2") if mc.get("unit_price_cny_m2") is not None else mat.get("unit_price_cny_m2")
    mc_area_mm2 = mc.get("material_area_mm2")
    mc_cost = mc.get("material_cost_cny")
    writer.writerow([
        mat_name,
        str(mat.get("grade") or ""),
        mat_type,
        str(mat.get("supplier") or ""),
        "" if mat.get("density_kg_m3") is None else f"{float(mat['density_kg_m3']):.2f}",
        "" if mat.get("ph_value") is None else f"{float(mat['ph_value']):.2f}",
        f"{sheet_thick:.2f}" if sheet_thick > 0 else "",
        f"{artifact_h:.2f}" if artifact_h > 0 else "",
        f"{total_liner_h:.2f}" if total_liner_h > 0 else "",
        f"{sheet_len:.1f}" if sheet_len > 0 else "",
        f"{sheet_wid:.1f}" if sheet_wid > 0 else "",
        str(sheet_cnt) if sheet_cnt > 0 else "",
        f"{util_pct:.2f}" if sheet_cnt > 0 else "",
        "" if mc_price is None else f"{float(mc_price):.2f}",
        "" if mc_area_mm2 is None else f"{float(mc_area_mm2) / 1_000_000.0:.6f}",
        "" if mc_cost is None else f"{float(mc_cost):.2f}",
        mat_status,
        str(mat.get("test_report_no") or ""),
        str(mat.get("test_report_valid_until") or ""),
    ])
    writer.writerow([])

    writer.writerow(["【二、加工设备与间隙参数（mm）】"])
    writer.writerow([
        "设备档案名", "设备类型", "型号", "台面长 (mm)", "台面宽 (mm)",
        "最大切厚 (mm)", "刀宽补偿 (mm)", "输出格式",
        "全局外扩间隙 (mm)", "拟合容差 (mm)", "件间间距 (mm)", "板材留边 (mm)",
    ])
    writer.writerow([
        eq_name,
        eq_type,
        str(eq.get("model") or ""),
        f"{float(eq.get('bed_length_mm') or 0.0):.1f}",
        f"{float(eq.get('bed_width_mm') or 0.0):.1f}",
        f"{float(eq.get('max_thickness_mm') or 0.0):.1f}",
        f"{float(eq.get('kerf_mm') or 0.0):.2f}",
        eq_out,
        f"{float(offset_mm):.2f}",
        f"{float(tolerance_mm):.2f}",
        f"{part_gap:.2f}" if sheet_cnt > 0 else "",
        f"{margin_mm:.2f}" if sheet_cnt > 0 else "",
    ])
    writer.writerow([])

    writer.writerow(["【三、分层明细（mm）】"])
    writer.writerow([
        "层号", "Z起始 (mm)", "Z结束 (mm)", "板厚 (mm)", "长向缩放 (%)", "宽向缩放 (%)", "缩放来源",
        "外扩间隙 (mm)", "外廓宽 (mm)", "外廓高 (mm)", "面积 (mm²)", "周长 (mm)", "支撑块数",
        "排版板号", "板内X (mm)", "板内Y (mm)", "旋转角度 (°)",
    ])

    placement_by_layer: dict[int, Mapping[str, Any]] = {}
    for s in (nesting_result or {}).get("sheets") or []:
        for p in s.get("parts") or []:
            placement_by_layer[int(p["layer_index"])] = p

    all_supports: list[tuple[int, str, Mapping[str, Any]]] = []
    for idx, lyr in enumerate((layer_plan or {}).get("layers") or [], start=1):
        l_idx = int(lyr.get("layer_index", idx))
        l_code = str(lyr.get("layer_code") or f"L{l_idx}")
        bb = lyr.get("bbox_mm") or {}
        pl = placement_by_layer.get(l_idx)
        sx = float(lyr.get("scale_x_ratio", lyr.get("scale_ratio", 1.0))) * 100.0
        sy = float(lyr.get("scale_y_ratio", lyr.get("scale_ratio", 1.0))) * 100.0
        src = str(lyr.get("scale_source") or "default")
        lyr_sups = [sb for sb in (lyr.get("support_blocks") or []) if isinstance(sb, Mapping)]
        for sb in lyr_sups:
            all_supports.append((l_idx, l_code, sb))
        writer.writerow([
            l_code,
            f"{float(lyr.get('z_start_mm', 0.0)):.2f}",
            f"{float(lyr.get('z_end_mm', 0.0)):.2f}",
            f"{float(lyr.get('thickness_mm', sheet_thick)):.2f}",
            f"{sx:.1f}",
            f"{sy:.1f}",
            src,
            f"{float(lyr.get('offset_mm', offset_mm)):.2f}",
            f"{float(bb.get('width_mm', 0.0)):.2f}",
            f"{float(bb.get('height_mm', 0.0)):.2f}",
            f"{float(lyr.get('area_mm2', 0.0)):.2f}",
            f"{float(lyr.get('perimeter_mm', 0.0)):.2f}",
            str(len(lyr_sups)),
            f"板{pl['sheet_index']}" if pl else "",
            f"{float(pl['x_mm']):.2f}" if pl else "",
            f"{float(pl['y_mm']):.2f}" if pl else "",
            str(pl.get("rotation_deg", 0)) if pl else "",
        ])

    if all_supports:
        all_supports.sort(key=lambda item: (int(item[2].get("assembly_order", 1) or 1), item[0]))
        writer.writerow([])
        writer.writerow(["【三-B、支撑块清单与装配顺序（SUPPORT 图层 · mm）】"])
        writer.writerow(["装配顺序", "所属层", "编号", "形状", "中心X (mm)", "中心Y (mm)", "宽/直径 (mm)", "高 (mm)", "备注"])
        for _, l_code, sb in all_supports:
            writer.writerow([
                str(int(sb.get("assembly_order", 1) or 1)),
                l_code,
                str(sb.get("label") or "S1"),
                str(sb.get("shape") or "rect"),
                f"{float(sb.get('center_x_mm', 0.0)):.2f}",
                f"{float(sb.get('center_y_mm', 0.0)):.2f}",
                f"{float(sb.get('width_mm', 0.0)):.2f}",
                f"{float(sb.get('height_mm', 0.0)):.2f}",
                str(sb.get("notes") or ""),
            ])

    if isinstance(orientation_record, Mapping) and (
        str(orientation_record.get("orientation_notes") or "").strip()
        or str(orientation_record.get("orientation_decided_by") or "").strip()
    ):
        writer.writerow([])
        writer.writerow(["【三-C、摆放朝向记录（仅记录不建议 · 由文物保护人员决定）】"])
        writer.writerow(["摆放朝向说明", "决定人（文保人员）", "朝向照片文件名", "声明"])
        writer.writerow([
            str(orientation_record.get("orientation_notes") or ""),
            str(orientation_record.get("orientation_decided_by") or ""),
            str(orientation_record.get("orientation_photo_filename") or ""),
            "由文物保护人员决定，软件仅作如实记录不建议",
        ])

    if no_pressure_zones:
        writer.writerow([])
        writer.writerow(["【三-D、禁压区避让清单（NO_PRESSURE_ZONE 图层 · mm）】"])
        writer.writerow([
            "名称", "形状", "中心X (mm)", "中心Y (mm)", "宽 (mm)", "高 (mm)",
            "避让间隙 (mm)", "生效层数", "生效层号", "说明",
        ])
        for npz in no_pressure_zones:
            eff_codes = list(npz.get("effective_layer_codes") or [])
            writer.writerow([
                str(npz.get("name") or "禁压区"),
                "多边形" if str(npz.get("shape") or "") == "polygon" else "矩形",
                f"{float(npz.get('center_x_mm', 0.0)):.2f}",
                f"{float(npz.get('center_y_mm', 0.0)):.2f}",
                f"{float(npz.get('width_mm', 0.0)):.2f}",
                f"{float(npz.get('height_mm', 0.0)):.2f}",
                f"{float(npz.get('clearance_mm', 0.0)):.2f}",
                str(len(eff_codes)),
                "、".join(eff_codes) if eff_codes else "全部层",
                str(npz.get("notes") or ""),
            ])

    if isinstance(box_design, Mapping) and isinstance(box_design.get("outer_mm"), Mapping):
        b_in = box_design.get("inputs") or {}
        b_inner = box_design.get("inner_mm") or {}
        b_outer = box_design.get("outer_mm") or {}
        b_lid = box_design.get("lid_split_mm") or {}
        writer.writerow([])
        writer.writerow(["【四、箱体 / 囊匣尺寸计算（GB/T 23862 · mm）】"])
        writer.writerow([
            "建议箱型", "选定箱型", "重量分档",
            "内衬外尺寸 (L×W×H mm)", "四周余量 (mm)", "上下余量 (mm)", "箱壁厚度 (mm)", "盖高占比 (%)",
            "箱体内尺寸 (L×W×H mm)", "包装单元外尺寸 (L×W×H mm)", "箱盖外高 (mm)", "箱身外高 (mm)",
        ])
        writer.writerow([
            str(box_design.get("recommended_box_label") or ""),
            str(box_design.get("selected_box_label") or ""),
            str(box_design.get("tier_range_label") or ""),
            f"{float(b_in.get('liner_length_mm', 0)):.2f}×{float(b_in.get('liner_width_mm', 0)):.2f}×{float(b_in.get('liner_height_mm', 0)):.2f}",
            f"{float(b_in.get('side_buffer_mm', 0)):.2f}",
            f"{float(b_in.get('vertical_buffer_mm', 0)):.2f}",
            f"{float(b_in.get('wall_thickness_mm', 0)):.2f}",
            f"{float(b_in.get('lid_height_pct', 25.0)):.1f}",
            f"{float(b_inner.get('length_mm', 0)):.2f}×{float(b_inner.get('width_mm', 0)):.2f}×{float(b_inner.get('height_mm', 0)):.2f}",
            f"{float(b_outer.get('length_mm', 0)):.2f}×{float(b_outer.get('width_mm', 0)):.2f}×{float(b_outer.get('height_mm', 0)):.2f}",
            f"{float(b_lid.get('lid_outer_height_mm', 0)):.2f}",
            f"{float(b_lid.get('base_outer_height_mm', 0)):.2f}",
        ])

    if warnings:
        writer.writerow([])
        writer.writerow(["【五、工艺与材料提示】"])
        writer.writerow(["级别", "标题", "说明"])
        for w in warnings:
            writer.writerow([w.get("level", ""), w.get("title", ""), w.get("message", "")])

    return "\ufeff" + buf.getvalue()


def export_outsource_package(
    output_path: str,
    task_code: str,
    project_name: str,
    contour_summary: Mapping[str, Any] | None = None,
    material: Mapping[str, Any] | None = None,
    equipment: Mapping[str, Any] | None = None,
    layer_plan: Mapping[str, Any] | None = None,
    nesting_result: Mapping[str, Any] | None = None,
    box_design: Mapping[str, Any] | None = None,
    material_cost: Mapping[str, Any] | None = None,
    orientation_record: Mapping[str, Any] | None = None,
    no_pressure_zones: list[Mapping[str, Any]] | None = None,
    photo_path: str | None = None,
    photo_filename: str | None = None,
    offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    calibration_mode: str = "auto",
    px_per_mm: float | None = None,
    exported_at: str | None = None,
) -> dict[str, Any]:
    """Bundle DXF drawing(s) + single-page Job Sheet PDF + Material BOM (CSV/JSON) into a ZIP."""
    zip_path = _normalize_zip_output_path(output_path)

    safe_task = str(task_code).strip() or "PS-0001"
    safe_project = str(project_name).strip() or "未命名取型项目"
    safe_time = (
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not exported_at or not str(exported_at).strip()
        else str(exported_at).strip()
    )

    mat = material or {}
    mat_name = str(mat.get("name") or "EPE-DEFAULT")
    mat_status = str(mat.get("status") or "draft")
    is_unfinalized = _is_material_unfinalized(mat_status)
    eq = equipment or {}
    eq_name = str(eq.get("name") or "外协-默认")

    layers_list = list((layer_plan or {}).get("layers") or [])
    from .no_pressure import layer_plan_is_scan_slice, normalize_no_pressure_zones

    raw_np_zones = (
        []
        if layer_plan_is_scan_slice(layer_plan)
        else (
            no_pressure_zones
            if no_pressure_zones is not None
            else ((layer_plan or {}).get("no_pressure_zones") or [])
        )
    )
    resolved_np_zones = normalize_no_pressure_zones(
        raw_np_zones, layer_count=len(layers_list) if layers_list else None
    )
    sheet_thickness_mm = (
        float(layer_plan["sheet_thickness_mm"])
        if layer_plan and layer_plan.get("sheet_thickness_mm") is not None
        else None
    )

    warnings = evaluate_process_warnings(
        equipment=eq,
        material=mat,
        sheet_thickness_mm=sheet_thickness_mm,
    )
    # Keep outsource BOM CSV/JSON and manifest aligned with Job Sheet PDF slicing alerts.
    slicing_summary = extract_slicing_warning_summary(layer_plan)
    if slicing_summary["has_empty_fallback"]:
        e_codes = slicing_summary["empty_fallback_layer_codes"]
        e_sources = slicing_summary["empty_fallback_sources"]
        e_desc = (
            "、".join(f"{c}←{e_sources[c]}" if c in e_sources else c for c in e_codes)
            if e_codes
            else "部分层"
        )
        warnings.append(
            {
                "code": "scan_slice_empty_fallback",
                "level": "warning",
                "title": "扫描切片空层沿用邻层",
                "message": f"空层沿用邻层（{e_desc}）：该区间无有效截面已沿用相邻层外轮廓，试装时请重点复核贴合度。",
            }
        )
    if slicing_summary["has_multi_component"]:
        m_codes = slicing_summary["multi_component_layer_codes"]
        m_desc = "、".join(m_codes) if m_codes else "部分层"
        warnings.append(
            {
                "code": "scan_slice_multi_component_hull",
                "level": "warning",
                "title": "分离轮廓二维凸包合并",
                "message": f"分离轮廓合并（{m_desc}）：采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。",
            }
        )
    if slicing_summary["has_minor_components"]:
        min_codes = slicing_summary["minor_component_layer_codes"]
        min_total = int(slicing_summary["dropped_minor_component_total"])
        min_desc = "、".join(min_codes) if min_codes else "部分层"
        warnings.append(
            {
                "code": "scan_slice_minor_components",
                "level": "info",
                "title": "微小分离岛诊断",
                "message": f"微小分离岛诊断（{min_desc}）：共排除 {min_total} 处微小分离岛（低于主截面阈值，未并入凸包）。",
            }
        )

    prefix = _sanitize_filename_stem(f"{safe_task}_{safe_project}", fallback="packstudio_task")
    unfinalized_suffix = f"_{MATERIAL_UNFINALIZED_TAG}" if is_unfinalized else ""

    with tempfile.TemporaryDirectory(prefix="packstudio_outsource_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        dxf_dir = tmp_dir / "dxf"
        pdf_dir = tmp_dir / "pdf"
        bom_dir = tmp_dir / "bom"
        dxf_dir.mkdir()
        pdf_dir.mkdir()
        bom_dir.mkdir()

        dxf_archive_paths: list[str] = []

        # 1. Generate DXF files (layered DXF + nested sheet DXF if available; or fallback single contour)
        if layers_list:
            layered_dxf_path = dxf_dir / f"{prefix}_分层{unfinalized_suffix}.dxf"
            export_layered_dxf(
                output_path=str(layered_dxf_path),
                export_mode="multi_layer",
                layers=layers_list,
                project_name=safe_project,
                task_code=safe_task,
                artifact_height_mm=float((layer_plan or {}).get("artifact_height_mm", 90.0)),
                sheet_thickness_mm=float((layer_plan or {}).get("sheet_thickness_mm", 30.0)),
                tolerance_mm=float(tolerance_mm),
                chord_tolerance_mm=float(chord_tolerance_mm),
                material_name=mat_name,
                material_status=mat_status,
                exported_at=safe_time,
            )
            dxf_archive_paths.append(f"dxf/{layered_dxf_path.name}")

            if nesting_result and nesting_result.get("sheets"):
                nested_res = export_nested_sheet_dxf(
                    output_path=str(dxf_dir),
                    nesting_result=nesting_result,
                    project_name=safe_project,
                    task_code=safe_task,
                    material_name=mat_name,
                    material_status=mat_status,
                    equipment_name=eq_name,
                    chord_tolerance_mm=float(chord_tolerance_mm),
                    exported_at=safe_time,
                )
                for fpath in nested_res["output_files"]:
                    dxf_archive_paths.append(f"dxf/{Path(fpath).name}")
        else:
            # Fallback to single active contour from contour_summary
            target_c = (contour_summary or {}).get("offset_contour") or (contour_summary or {}).get("base_contour")
            if not target_c or not target_c.get("polyline_mm"):
                raise ValueError("缺少分层方案或有效轮廓数据，无法导出外协包 DXF。")
            single_dxf_path = dxf_dir / f"{prefix}_轮廓{unfinalized_suffix}.dxf"
            export_contour_dxf(
                output_path=str(single_dxf_path),
                polyline_mm=target_c["polyline_mm"],
                project_name=safe_project,
                task_code=safe_task,
                offset_mm=float(offset_mm),
                tolerance_mm=float(tolerance_mm),
                chord_tolerance_mm=float(chord_tolerance_mm),
                material_name=mat_name,
                material_status=mat_status,
                exported_at=safe_time,
            )
            dxf_archive_paths.append(f"dxf/{single_dxf_path.name}")

        # 2. Generate single-page Job Sheet PDF
        pdf_path = pdf_dir / f"{prefix}_作业单{unfinalized_suffix}.pdf"
        pdf_res = generate_job_sheet_pdf(
            output_path=str(pdf_path),
            task_code=safe_task,
            project_name=safe_project,
            photo_path=photo_path,
            photo_filename=photo_filename,
            contour_summary=contour_summary,
            material=mat,
            equipment=eq,
            layer_plan=layer_plan,
            nesting_result=nesting_result,
            box_design=box_design,
            material_cost=material_cost,
            orientation_record=orientation_record,
            no_pressure_zones=resolved_np_zones,
            offset_mm=float(offset_mm),
            tolerance_mm=float(tolerance_mm),
            chord_tolerance_mm=float(chord_tolerance_mm),
            calibration_mode=calibration_mode,
            px_per_mm=px_per_mm,
            generated_at=safe_time[:16],
        )
        pdf_archive_path = f"pdf/{pdf_path.name}"

        # 3. Generate Material BOM (CSV + JSON)
        bom_csv_path = bom_dir / f"{prefix}_材料表{unfinalized_suffix}.csv"
        bom_csv_text = _build_bom_csv(
            task_code=safe_task,
            project_name=safe_project,
            material=mat,
            equipment=eq,
            layer_plan=layer_plan,
            nesting_result=nesting_result,
            offset_mm=float(offset_mm),
            tolerance_mm=float(tolerance_mm),
            warnings=warnings,
            exported_at=safe_time,
            box_design=box_design,
            material_cost=material_cost,
            orientation_record=orientation_record,
            no_pressure_zones=resolved_np_zones,
        )
        bom_csv_path.write_text(bom_csv_text, encoding="utf-8")

        bom_json_path = bom_dir / f"{prefix}_材料表{unfinalized_suffix}.json"
        bom_json_payload = {
            "unit": "mm",
            "task_code": safe_task,
            "project_name": safe_project,
            "exported_at": safe_time,
            "material": mat,
            "material_unfinalized": is_unfinalized,
            "equipment": eq,
            "clearance_params_mm": {
                "offset_mm": round(float(offset_mm), 4),
                "tolerance_mm": round(float(tolerance_mm), 4),
                "chord_tolerance_mm": round(float(chord_tolerance_mm), 4),
            },
            "layer_summary": {
                "artifact_height_mm": (layer_plan or {}).get("artifact_height_mm"),
                "sheet_thickness_mm": (layer_plan or {}).get("sheet_thickness_mm"),
                "layer_count": len(layers_list),
                "total_liner_height_mm": (layer_plan or {}).get("total_liner_height_mm"),
                "layers": [
                    {
                        "layer_index": lyr.get("layer_index"),
                        "layer_code": lyr.get("layer_code"),
                        "z_start_mm": lyr.get("z_start_mm"),
                        "z_end_mm": lyr.get("z_end_mm"),
                        "thickness_mm": lyr.get("thickness_mm"),
                        "scale_ratio": lyr.get("scale_ratio"),
                        "scale_x_ratio": lyr.get("scale_x_ratio"),
                        "scale_y_ratio": lyr.get("scale_y_ratio"),
                        "scale_source": lyr.get("scale_source"),
                        "offset_mm": lyr.get("offset_mm"),
                        "bbox_mm": lyr.get("bbox_mm"),
                        "area_mm2": lyr.get("area_mm2"),
                        "perimeter_mm": lyr.get("perimeter_mm"),
                        "support_blocks": lyr.get("support_blocks") or [],
                    }
                    for lyr in layers_list
                ],
            },
            "nesting_summary": (
                {
                    "sheet_length_mm": nesting_result.get("sheet_length_mm"),
                    "sheet_width_mm": nesting_result.get("sheet_width_mm"),
                    "sheet_count": nesting_result.get("sheet_count"),
                    "overall_utilization_pct": nesting_result.get("overall_utilization_pct"),
                    "split_required": nesting_result.get("split_required"),
                    "collision_check": nesting_result.get("collision_check"),
                }
                if nesting_result
                else None
            ),
            "box_design": dict(box_design) if isinstance(box_design, Mapping) else None,
            "material_cost": dict(material_cost) if isinstance(material_cost, Mapping) else None,
            "orientation_record": (
                {
                    "orientation_notes": str(orientation_record.get("orientation_notes") or ""),
                    "orientation_decided_by": str(orientation_record.get("orientation_decided_by") or ""),
                    "orientation_photo_filename": orientation_record.get("orientation_photo_filename"),
                }
                if isinstance(orientation_record, Mapping)
                else None
            ),
            "no_pressure_zones": resolved_np_zones,
            "warnings": warnings,
        }
        bom_json_path.write_text(
            json.dumps(bom_json_payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        bom_archive_paths = [f"bom/{bom_csv_path.name}", f"bom/{bom_json_path.name}"]

        # 4. Generate README manifest inside ZIP
        manifest_lines = [
            "PackStudio 外协加工数据包清单（单位：mm）",
            "========================================",
            f"任务编号：{safe_task}",
            f"项目名称：{safe_project}",
            f"导出时间：{safe_time}",
            f"选用材料：{mat_name}（{_material_status_label(mat_status) or mat_status}）",
            f"选用设备：{eq_name}",
            "",
            "包含文件：",
            *[f"  - {p}" for p in dxf_archive_paths],
            f"  - {pdf_archive_path}",
            *[f"  - {p}" for p in bom_archive_paths],
        ]
        if warnings:
            manifest_lines.append("")
            manifest_lines.append("工艺与材料警示：")
            for w in warnings:
                manifest_lines.append(f"  - [{w['title']}] {w['message']}")

        manifest_path = tmp_dir / "清单说明.txt"
        manifest_path.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8")

        # 5. Write ZIP archive
        archive_entries: list[str] = []
        with zipfile.ZipFile(zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel_path in [*dxf_archive_paths, pdf_archive_path, *bom_archive_paths, "清单说明.txt"]:
                full_src = tmp_dir / rel_path
                zf.write(full_src, arcname=rel_path)
                archive_entries.append(rel_path)

    return {
        "file_path": str(zip_path.resolve()),
        "unit": "mm",
        "file_size_bytes": zip_path.stat().st_size,
        "task_code": safe_task,
        "project_name": safe_project,
        "exported_at": safe_time,
        "material_name": mat_name,
        "material_unfinalized": is_unfinalized,
        "equipment_name": eq_name,
        "dxf_files": dxf_archive_paths,
        "pdf_file": pdf_archive_path,
        "pdf_page_count": pdf_res["page_count"],
        "bom_files": bom_archive_paths,
        "archive_entries": archive_entries,
        "warnings": warnings,
    }
