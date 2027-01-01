"""Stdio JSON-Lines RPC server for the PackStudio Python geometry sidecar.

All geometric coordinates, tolerances, offsets, and bounding boxes use
millimetres (mm). Pixel-to-mm conversion is explicitly maintained via
``px_per_mm``.
"""

from __future__ import annotations

import errno
import json
import os
import platform
import sys
from typing import Any, Callable, TextIO

from . import PROTOCOL_VERSION, SERVICE_NAME, __version__
from .box_calc import calculate_box_dimensions
from .crate_loading import DEFAULT_GAP_MM, solve_crate_loading
from .calibration import (
    auto_calibrate_aruco,
    compute_height_compensation,
    generate_calibration_board_pdf,
    generate_marker_pads_pdf,
    get_calibration_board_presets,
)
from .contour import (
    calibrate_scale,
    inspect_image,
    process_photo_contour,
    refit_manual_contour,
)
from .dxf_export import (
    DEFAULT_DXF_CHORD_TOLERANCE_MM,
    export_contour_dxf,
    export_layered_dxf,
)
from .job_sheet import generate_job_sheet_pdf
from .label_pdf import generate_labels_pdf
from .layers import generate_layer_plan
from .loading_pdf import generate_loading_work_order_pdf
from .multi_nesting import (
    export_multi_task_nested_dxf,
    nest_multi_task_layers,
)
from .nesting import (
    DEFAULT_MARGIN_MM,
    DEFAULT_PART_GAP_MM,
    DEFAULT_SHEET_LENGTH_MM,
    DEFAULT_SHEET_WIDTH_MM,
    export_nested_sheet_dxf,
    nest_layers_on_sheets,
)
from .outsource_pack import export_outsource_package
from .profile import extract_height_profile
from .rules_engine import (
    build_cutting_hints,
    check_design_rationality,
    compare_batch_schemes,
    compare_material_schemes,
    detect_remnant_rectangles,
    plan_nesting_with_remnants,
)
from .project_package import export_rppack, unpack_rppack
from .mesh_pose import pose_from_three_points, suggest_scan_model_pose
from .mesh_repair import (
    inspect_scan_mesh_health,
    preview_repair_scan_model,
    repair_scan_mesh_to_file,
)
from .mesh_slice import generate_scan_model_layer_plan
from .scan_model import (
    DEFAULT_MAX_PREVIEW_TRIANGLES,
    DEMO_BOTTLE_HEIGHT_Z_MM,
    DEMO_BOTTLE_LENGTH_X_MM,
    DEMO_BOTTLE_WIDTH_Y_MM,
    ScanModelError,
    generate_demo_bottle_stl,
    inspect_scan_model,
)
from .visual_hull import (
    DEFAULT_VOXEL_SIZE_MM,
    export_visual_hull_stl,
    generate_visual_hull_3d,
)


def _error_response(req_id: Any, code: str, message: str) -> dict[str, Any]:
    return {
        "id": req_id,
        "ok": False,
        "error": {
            "code": code,
            "message": message,
        },
    }


def _require_params(request: dict[str, Any]) -> dict[str, Any]:
    params = request.get("params")
    if not isinstance(params, dict):
        raise ValueError("Request 'params' must be a JSON object.")
    return params


def handle_request(
    request: dict[str, Any],
    emit_progress: Callable[[int, str], None] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Handle one JSON-RPC-like request object.

    Returns ``(response_dict, should_exit)``.
    """
    req_id = request.get("id")
    method = request.get("method")

    if method == "version":
        return (
            {
                "id": req_id,
                "ok": True,
                "result": {
                    "service": SERVICE_NAME,
                    "version": __version__,
                    "protocol_version": PROTOCOL_VERSION,
                    "python_version": platform.python_version(),
                    "pid": os.getpid(),
                    "unit": "mm",
                },
            },
            False,
        )

    if method == "ping":
        return (
            {
                "id": req_id,
                "ok": True,
                "result": {"status": "pong", "pid": os.getpid()},
            },
            False,
        )

    if method == "shutdown":
        return (
            {
                "id": req_id,
                "ok": True,
                "result": {"status": "shutting_down"},
            },
            True,
        )

    try:
        if method == "inspect_image":
            params = _require_params(request)
            result = inspect_image(image_path=str(params["image_path"]))
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "calibrate_scale":
            params = _require_params(request)
            result = calibrate_scale(
                point1_px=params["point1_px"],
                point2_px=params["point2_px"],
                actual_length_mm=float(params["actual_length_mm"]),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "extract_contour":
            params = _require_params(request)
            raw_preview = params.get("preview_max_dim")
            preview_max_dim = int(raw_preview) if raw_preview is not None else None
            raw_ah = params.get("artifact_height_mm")
            raw_sd = params.get("shooting_distance_mm")
            result = process_photo_contour(
                image_path=str(params["image_path"]),
                px_per_mm=float(params["px_per_mm"]),
                threshold=int(params.get("threshold", 128)),
                foreground_mode=str(params.get("foreground_mode", "auto")),
                offset_mm=float(params.get("offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                preview_max_dim=preview_max_dim,
                height_compensation_enabled=bool(params.get("height_compensation_enabled", False)),
                artifact_height_mm=float(raw_ah) if raw_ah is not None else None,
                shooting_distance_mm=float(raw_sd) if raw_sd is not None else None,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "refit_manual_contour":
            params = _require_params(request)
            raw_ah = params.get("artifact_height_mm")
            raw_sd = params.get("shooting_distance_mm")
            result = refit_manual_contour(
                control_points_mm=params["control_points_mm"],
                px_per_mm=float(params["px_per_mm"]),
                image_width_px=int(params["image_width_px"]),
                image_height_px=int(params["image_height_px"]),
                threshold=int(params.get("threshold", 128)),
                foreground_mode=str(params.get("foreground_mode", "auto")),
                resolved_foreground_mode=str(params.get("resolved_foreground_mode", "dark")),
                offset_mm=float(params.get("offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                height_compensation_enabled=bool(params.get("height_compensation_enabled", False)),
                artifact_height_mm=float(raw_ah) if raw_ah is not None else None,
                shooting_distance_mm=float(raw_sd) if raw_sd is not None else None,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "export_dxf":
            params = _require_params(request)
            raw_exported_at = params.get("exported_at")
            exported_at = str(raw_exported_at) if raw_exported_at is not None else None
            raw_material_name = params.get("material_name")
            material_name = str(raw_material_name) if raw_material_name is not None else None
            raw_material_status = params.get("material_status")
            material_status = str(raw_material_status) if raw_material_status is not None else None
            result = export_contour_dxf(
                output_path=str(params["output_path"]),
                polyline_mm=params["polyline_mm"],
                project_name=str(params.get("project_name", "")),
                task_code=str(params.get("task_code", "")),
                offset_mm=float(params.get("offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                exported_at=exported_at,
                chord_tolerance_mm=float(
                    params.get("chord_tolerance_mm", DEFAULT_DXF_CHORD_TOLERANCE_MM)
                ),
                material_name=material_name,
                material_status=material_status,
                support_blocks=params.get("support_blocks"),
                no_pressure_zones=params.get("no_pressure_zones"),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "extract_height_profile":
            params = _require_params(request)
            result = extract_height_profile(
                artifact_height_mm=float(params["artifact_height_mm"]),
                sheet_thickness_mm=float(params["sheet_thickness_mm"]),
                front_polyline_mm=params.get("front_polyline_mm"),
                side_polyline_mm=params.get("side_polyline_mm"),
                top_bbox_mm=params.get("top_bbox_mm"),
                output_samples=int(params.get("output_samples", 40)),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_layer_plan":
            params = _require_params(request)
            raw_prof_mode = params.get("profile_mode")
            raw_prof_fallback = params.get("profile_fallback_reason")
            result = generate_layer_plan(
                base_polyline_mm=params["base_polyline_mm"],
                artifact_height_mm=float(params["artifact_height_mm"]),
                sheet_thickness_mm=float(params["sheet_thickness_mm"]),
                default_offset_mm=float(params.get("default_offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                layer_overrides=params.get("layer_overrides"),
                profile_layer_scales=params.get("profile_layer_scales"),
                profile_mode=str(raw_prof_mode) if raw_prof_mode is not None else None,
                profile_fallback_reason=(
                    str(raw_prof_fallback) if raw_prof_fallback is not None else None
                ),
                no_pressure_zones=params.get("no_pressure_zones"),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "export_layered_dxf":
            params = _require_params(request)
            raw_exported_at = params.get("exported_at")
            exported_at = str(raw_exported_at) if raw_exported_at is not None else None
            raw_prefix = params.get("filename_prefix")
            filename_prefix = str(raw_prefix) if raw_prefix is not None else None
            result = export_layered_dxf(
                output_path=str(params["output_path"]),
                export_mode=str(params.get("export_mode", "multi_layer")),
                layers=params["layers"],
                project_name=str(params.get("project_name", "")),
                task_code=str(params.get("task_code", "")),
                artifact_height_mm=float(params["artifact_height_mm"]),
                sheet_thickness_mm=float(params["sheet_thickness_mm"]),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                chord_tolerance_mm=float(
                    params.get("chord_tolerance_mm", DEFAULT_DXF_CHORD_TOLERANCE_MM)
                ),
                material_name=str(params.get("material_name", "EPE-DEFAULT")),
                material_status=str(params.get("material_status", "draft")),
                filename_prefix=filename_prefix,
                exported_at=exported_at,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "get_calibration_board_presets":
            result = get_calibration_board_presets()
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_calibration_board_pdf":
            params = _require_params(request)
            result = generate_calibration_board_pdf(
                output_path=str(params["output_path"]),
                paper_size=str(params.get("paper_size", "A4")),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_marker_pads_pdf":
            params = _require_params(request)
            result = generate_marker_pads_pdf(
                output_path=str(params["output_path"]),
                marker_size_mm=float(params.get("marker_size_mm", 40.0)),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "compute_height_compensation":
            params = _require_params(request)
            raw_base_px = params.get("base_px_per_mm")
            raw_w = params.get("raw_width_mm")
            raw_h = params.get("raw_height_mm")
            result = compute_height_compensation(
                artifact_height_mm=float(params["artifact_height_mm"]),
                shooting_distance_mm=float(params["shooting_distance_mm"]),
                enabled=bool(params.get("enabled", True)),
                base_px_per_mm=float(raw_base_px) if raw_base_px is not None else None,
                raw_width_mm=float(raw_w) if raw_w is not None else None,
                raw_height_mm=float(raw_h) if raw_h is not None else None,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "auto_calibrate_aruco":
            params = _require_params(request)
            raw_ms = params.get("marker_size_mm")
            raw_pn = params.get("preset_name")
            raw_mat = params.get("mat_spec")
            result = auto_calibrate_aruco(
                image_path=str(params["image_path"]),
                output_image_path=str(params["output_image_path"]),
                marker_center_dx_mm=float(params.get("marker_center_dx_mm", 240.0)),
                marker_center_dy_mm=float(params.get("marker_center_dy_mm", 150.0)),
                board_preset=str(params.get("board_preset", "A4")),
                calibration_mode=str(params.get("calibration_mode", "auto")),
                marker_size_mm=float(raw_ms) if raw_ms is not None else None,
                preset_name=str(raw_pn) if raw_pn is not None else None,
                mat_spec=str(raw_mat) if raw_mat is not None else None,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "nest_layers":
            params = _require_params(request)
            result = nest_layers_on_sheets(
                layers=params["layers"],
                sheet_length_mm=float(params.get("sheet_length_mm", DEFAULT_SHEET_LENGTH_MM)),
                sheet_width_mm=float(params.get("sheet_width_mm", DEFAULT_SHEET_WIDTH_MM)),
                margin_mm=float(params.get("margin_mm", DEFAULT_MARGIN_MM)),
                part_gap_mm=float(params.get("part_gap_mm", DEFAULT_PART_GAP_MM)),
                kerf_mm=float(params.get("kerf_mm", 0.0)),
                allow_rotation=bool(params.get("allow_rotation", True)),
                forced_rotation_deg=(
                    int(params["forced_rotation_deg"])
                    if params.get("forced_rotation_deg") is not None
                    else None
                ),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "export_nested_dxf":
            params = _require_params(request)
            raw_exported_at = params.get("exported_at")
            exported_at = str(raw_exported_at) if raw_exported_at is not None else None
            result = export_nested_sheet_dxf(
                output_path=str(params["output_path"]),
                nesting_result=params["nesting_result"],
                project_name=str(params.get("project_name", "")),
                task_code=str(params.get("task_code", "")),
                material_name=str(params.get("material_name", "EPE-DEFAULT")),
                material_status=str(params.get("material_status", "draft")),
                equipment_name=str(params.get("equipment_name", "")),
                chord_tolerance_mm=float(
                    params.get("chord_tolerance_mm", DEFAULT_DXF_CHORD_TOLERANCE_MM)
                ),
                exported_at=exported_at,
                bed_length_mm=(
                    float(params["bed_length_mm"]) if params.get("bed_length_mm") is not None else None
                ),
                bed_width_mm=(
                    float(params["bed_width_mm"]) if params.get("bed_width_mm") is not None else None
                ),
                common_edge_gap_mm=(
                    float(params["common_edge_gap_mm"])
                    if params.get("common_edge_gap_mm") is not None
                    else None
                ),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "nest_multi_task_layers":
            params = _require_params(request)
            result = nest_multi_task_layers(
                tasks=params["tasks"],
                sheet_length_mm=float(params.get("sheet_length_mm", DEFAULT_SHEET_LENGTH_MM)),
                sheet_width_mm=float(params.get("sheet_width_mm", DEFAULT_SHEET_WIDTH_MM)),
                margin_mm=float(params.get("margin_mm", DEFAULT_MARGIN_MM)),
                part_gap_mm=float(params.get("part_gap_mm", DEFAULT_PART_GAP_MM)),
                kerf_mm=float(params.get("kerf_mm", 0.0)),
                allow_rotation=bool(params.get("allow_rotation", True)),
                equipment=params.get("equipment"),
                forced_rotation_deg=(
                    int(params["forced_rotation_deg"])
                    if params.get("forced_rotation_deg") is not None
                    else None
                ),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "export_multi_task_nested_dxf":
            params = _require_params(request)
            raw_exported_at = params.get("exported_at")
            exported_at = str(raw_exported_at) if raw_exported_at is not None else None
            result = export_multi_task_nested_dxf(
                output_dir=str(params["output_dir"]),
                multi_nesting_result=params["multi_nesting_result"],
                batch_code=str(params.get("batch_code", "")),
                equipment_name=str(params.get("equipment_name", "")),
                chord_tolerance_mm=float(
                    params.get("chord_tolerance_mm", DEFAULT_DXF_CHORD_TOLERANCE_MM)
                ),
                exported_at=exported_at,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_job_sheet_pdf":
            params = _require_params(request)
            raw_px = params.get("px_per_mm")
            px_val = float(raw_px) if raw_px is not None else None
            raw_gen_at = params.get("generated_at")
            gen_at = str(raw_gen_at) if raw_gen_at is not None else None
            result = generate_job_sheet_pdf(
                output_path=str(params["output_path"]),
                task_code=str(params.get("task_code", "PS-0001")),
                project_name=str(params.get("project_name", "")),
                photo_path=params.get("photo_path"),
                photo_filename=params.get("photo_filename"),
                contour_summary=params.get("contour_summary"),
                material=params.get("material"),
                equipment=params.get("equipment"),
                layer_plan=params.get("layer_plan"),
                nesting_result=params.get("nesting_result"),
                box_design=params.get("box_design"),
                material_cost=params.get("material_cost"),
                orientation_record=params.get("orientation_record"),
                no_pressure_zones=params.get("no_pressure_zones"),
                offset_mm=float(params.get("offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                chord_tolerance_mm=float(
                    params.get("chord_tolerance_mm", DEFAULT_DXF_CHORD_TOLERANCE_MM)
                ),
                calibration_mode=str(params.get("calibration_mode", "auto")),
                px_per_mm=px_val,
                generated_at=gen_at,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "export_outsource_package":
            params = _require_params(request)
            raw_px = params.get("px_per_mm")
            px_val = float(raw_px) if raw_px is not None else None
            raw_exp_at = params.get("exported_at")
            exp_at = str(raw_exp_at) if raw_exp_at is not None else None
            result = export_outsource_package(
                output_path=str(params["output_path"]),
                task_code=str(params.get("task_code", "PS-0001")),
                project_name=str(params.get("project_name", "")),
                contour_summary=params.get("contour_summary"),
                material=params.get("material"),
                equipment=params.get("equipment"),
                layer_plan=params.get("layer_plan"),
                nesting_result=params.get("nesting_result"),
                box_design=params.get("box_design"),
                material_cost=params.get("material_cost"),
                orientation_record=params.get("orientation_record"),
                no_pressure_zones=params.get("no_pressure_zones"),
                photo_path=params.get("photo_path"),
                photo_filename=params.get("photo_filename"),
                offset_mm=float(params.get("offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                chord_tolerance_mm=float(
                    params.get("chord_tolerance_mm", DEFAULT_DXF_CHORD_TOLERANCE_MM)
                ),
                calibration_mode=str(params.get("calibration_mode", "auto")),
                px_per_mm=px_val,
                exported_at=exp_at,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "export_rppack":
            params = _require_params(request)
            raw_exp_at = params.get("exported_at")
            exp_at = str(raw_exp_at) if raw_exp_at is not None else None
            result = export_rppack(
                output_path=str(params["output_path"]),
                task=params["task"],
                design_params=params["design_params"],
                material=params.get("material"),
                equipment=params.get("equipment"),
                trial_fittings=params.get("trial_fittings") or [],
                audit_logs=params.get("audit_logs") or [],
                original_photo_path=params.get("original_photo_path"),
                rectified_photo_path=params.get("rectified_photo_path"),
                chord_tolerance_mm=float(
                    params.get("chord_tolerance_mm", DEFAULT_DXF_CHORD_TOLERANCE_MM)
                ),
                exported_at=exp_at,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "calculate_box_dimensions":
            params = _require_params(request)
            raw_vbuf = params.get("vertical_buffer_mm")
            raw_wg = params.get("weight_g")
            raw_sel = params.get("selected_box_type")
            result = calculate_box_dimensions(
                liner_length_mm=float(params["liner_length_mm"]),
                liner_width_mm=float(params["liner_width_mm"]),
                liner_height_mm=float(params["liner_height_mm"]),
                side_buffer_mm=float(params.get("side_buffer_mm", 15.0)),
                vertical_buffer_mm=float(raw_vbuf) if raw_vbuf is not None else None,
                wall_thickness_mm=float(params.get("wall_thickness_mm", 8.0)),
                lid_height_ratio=float(params.get("lid_height_ratio", 0.25)),
                weight_g=float(raw_wg) if raw_wg is not None else None,
                selected_box_type=str(raw_sel) if raw_sel is not None else None,
                liner_source=str(params.get("liner_source", "manual")),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_labels_pdf":
            params = _require_params(request)
            raw_gen_at = params.get("generated_at")
            gen_at = str(raw_gen_at) if raw_gen_at is not None else None
            result = generate_labels_pdf(
                output_path=str(params["output_path"]),
                items=params.get("items") or [],
                layout_mode=str(params.get("layout_mode", "a4_grid")),
                a4_preset=str(params.get("a4_preset", "a4_2x4")),
                thermal_width_mm=float(params.get("thermal_width_mm", 100.0)),
                thermal_height_mm=float(params.get("thermal_height_mm", 70.0)),
                copies_per_task=int(params.get("copies_per_task", 1)),
                show_cut_guides=bool(params.get("show_cut_guides", True)),
                generated_at=gen_at,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "unpack_rppack":
            params = _require_params(request)
            result = unpack_rppack(
                rppack_path=str(params["rppack_path"]),
                extract_dir=str(params["extract_dir"]),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "compare_material_schemes":
            params = _require_params(request)
            raw_price = params.get("unit_price_cny_m2")
            raw_max_t = params.get("max_thickness_mm")
            raw_rot = params.get("current_rotation_deg")
            result = compare_material_schemes(
                cut_polyline_mm=params["cut_polyline_mm"],
                artifact_height_mm=float(params["artifact_height_mm"]),
                thickness_specs_mm=params.get("thickness_specs_mm") or [],
                current_thickness_mm=float(params["current_thickness_mm"]),
                sheet_length_mm=float(params["sheet_length_mm"]),
                sheet_width_mm=float(params["sheet_width_mm"]),
                margin_mm=float(params.get("margin_mm", 0.0)),
                part_gap_mm=float(params.get("part_gap_mm", 0.0)),
                kerf_mm=float(params.get("kerf_mm", 0.0)),
                unit_price_cny_m2=float(raw_price) if raw_price is not None else None,
                sheet_specs_mm=params.get("sheet_specs_mm"),
                max_thickness_mm=float(raw_max_t) if raw_max_t is not None else None,
                current_rotation_mode=str(params.get("current_rotation_mode", "auto")),
                current_rotation_deg=int(raw_rot) if raw_rot is not None else None,
                thresholds=params.get("thresholds"),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "compare_batch_schemes":
            params = _require_params(request)
            raw_max_t = params.get("max_thickness_mm")
            raw_rot = params.get("current_rotation_deg")
            result = compare_batch_schemes(
                tasks=params.get("tasks") or [],
                sheet_length_mm=float(params["sheet_length_mm"]),
                sheet_width_mm=float(params["sheet_width_mm"]),
                margin_mm=float(params.get("margin_mm", 0.0)),
                part_gap_mm=float(params.get("part_gap_mm", 0.0)),
                kerf_mm=float(params.get("kerf_mm", 0.0)),
                sheet_specs_mm=params.get("sheet_specs_mm"),
                max_thickness_mm=float(raw_max_t) if raw_max_t is not None else None,
                current_rotation_mode=str(params.get("current_rotation_mode", "auto")),
                current_rotation_deg=int(raw_rot) if raw_rot is not None else None,
                thresholds=params.get("thresholds"),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "detect_remnant_rectangles":
            params = _require_params(request)
            raw_mat = params.get("material_id")
            raw_task = params.get("source_task_id")
            raw_thick = params.get("thickness_mm")
            result = detect_remnant_rectangles(
                nesting_result=params["nesting_result"],
                remnant_min_mm=float(params.get("remnant_min_mm", 200.0)),
                material_id=int(raw_mat) if raw_mat is not None else None,
                material_name=str(params.get("material_name") or ""),
                thickness_mm=float(raw_thick) if raw_thick is not None else None,
                source_batch_code=str(params.get("source_batch_code") or ""),
                source_task_id=int(raw_task) if raw_task is not None else None,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "plan_nesting_with_remnants":
            params = _require_params(request)
            raw_forced = params.get("forced_rotation_deg")
            raw_thick = params.get("required_thickness_mm")
            raw_mat = params.get("material_id")
            result = plan_nesting_with_remnants(
                layers=params["layers"],
                remnants=params.get("remnants") or [],
                sheet_length_mm=float(params["sheet_length_mm"]),
                sheet_width_mm=float(params["sheet_width_mm"]),
                margin_mm=float(params.get("margin_mm", 10.0)),
                part_gap_mm=float(params.get("part_gap_mm", 10.0)),
                kerf_mm=float(params.get("kerf_mm", 0.0)),
                allow_rotation=bool(params.get("allow_rotation", True)),
                forced_rotation_deg=int(raw_forced) if raw_forced is not None else None,
                required_thickness_mm=float(raw_thick) if raw_thick is not None else None,
                material_id=int(raw_mat) if raw_mat is not None else None,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "check_design_rationality":
            params = _require_params(request)
            result = check_design_rationality(
                payload=params.get("payload") or params,
                thresholds=params.get("thresholds"),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "build_cutting_hints":
            params = _require_params(request)
            raw_bed_l = params.get("bed_length_mm")
            raw_bed_w = params.get("bed_width_mm")
            raw_common = params.get("common_edge_gap_mm")
            result = build_cutting_hints(
                nesting_result=params.get("nesting_result"),
                kerf_mm=float(params.get("kerf_mm", 0.0)),
                bed_length_mm=float(raw_bed_l) if raw_bed_l is not None else None,
                bed_width_mm=float(raw_bed_w) if raw_bed_w is not None else None,
                common_edge_gap_mm=float(raw_common) if raw_common is not None else None,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "solve_crate_loading":
            params = _require_params(request)
            result = solve_crate_loading(
                crates=params.get("crates") or [],
                items=params.get("items") or [],
                gap_mm=float(params.get("gap_mm", DEFAULT_GAP_MM)),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_loading_work_order_pdf":
            params = _require_params(request)
            raw_gen_at = params.get("generated_at")
            gen_at = str(raw_gen_at) if raw_gen_at is not None else None
            result = generate_loading_work_order_pdf(
                output_path=str(params["output_path"]),
                plan_meta=params.get("plan_meta") or {},
                loading_result=params["loading_result"],
                generated_at=gen_at,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_visual_hull_3d":
            params = _require_params(request)
            raw_top_px = params.get("top_px_per_mm")
            raw_front_px = params.get("front_px_per_mm")
            raw_side_px = params.get("side_px_per_mm")
            result = generate_visual_hull_3d(
                top_polyline_mm=params.get("top_polyline_mm"),
                front_polyline_mm=params.get("front_polyline_mm"),
                side_polyline_mm=params.get("side_polyline_mm"),
                voxel_size_mm=float(params.get("voxel_size_mm", DEFAULT_VOXEL_SIZE_MM)),
                top_px_per_mm=float(raw_top_px) if raw_top_px is not None else None,
                front_px_per_mm=float(raw_front_px) if raw_front_px is not None else None,
                side_px_per_mm=float(raw_side_px) if raw_side_px is not None else None,
                top_calibrated=params.get("top_calibrated"),
                front_calibrated=params.get("front_calibrated"),
                side_calibrated=params.get("side_calibrated"),
                top_closed=params.get("top_closed"),
                front_closed=params.get("front_closed"),
                side_closed=params.get("side_closed"),
                layer_plan=params.get("layer_plan"),
                progress_cb=emit_progress,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "export_visual_hull_stl":
            params = _require_params(request)
            result = export_visual_hull_stl(
                output_path=str(params["output_path"]),
                vertices_f32_b64=params.get("vertices_f32_b64"),
                indices_u32_b64=params.get("indices_u32_b64"),
                top_polyline_mm=params.get("top_polyline_mm"),
                front_polyline_mm=params.get("front_polyline_mm"),
                side_polyline_mm=params.get("side_polyline_mm"),
                voxel_size_mm=float(params.get("voxel_size_mm", DEFAULT_VOXEL_SIZE_MM)),
                project_name=str(params.get("project_name", "")),
                task_code=str(params.get("task_code", "")),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "inspect_scan_model":
            params = _require_params(request)
            raw_pose = params.get("pose_rotation_deg")
            pose_rotation = raw_pose if isinstance(raw_pose, list) else None
            result = inspect_scan_model(
                file_path=str(params["file_path"]),
                scale_factor=float(params.get("scale_factor", 1.0)),
                include_preview=bool(params.get("include_preview", True)),
                max_preview_triangles=int(
                    params.get("max_preview_triangles", DEFAULT_MAX_PREVIEW_TRIANGLES)
                ),
                task_dims_mm=params.get("task_dims_mm"),
                pose_rotation_deg=pose_rotation,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "suggest_scan_model_pose":
            params = _require_params(request)
            result = suggest_scan_model_pose(
                file_path=str(params.get("file_path") or params.get("path")),
                scale_factor=float(params.get("scale_factor", 1.0)),
                include_preview=bool(params.get("include_preview", True)),
                max_preview_triangles=int(
                    params.get("max_preview_triangles", DEFAULT_MAX_PREVIEW_TRIANGLES)
                ),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "pose_from_three_points":
            params = _require_params(request)
            raw_cur = params.get("current_pose_rotation_deg")
            current_rotation = raw_cur if isinstance(raw_cur, list) else [0.0, 0.0, 0.0]
            result = pose_from_three_points(
                file_path=str(params.get("file_path") or params.get("source_path")),
                points_mm=params.get("points_mm") or [],
                current_pose_rotation_deg=current_rotation,
                scale_factor=float(params.get("scale_factor", 1.0)),
                include_preview=bool(params.get("include_preview", True)),
                max_preview_triangles=int(
                    params.get("max_preview_triangles", DEFAULT_MAX_PREVIEW_TRIANGLES)
                ),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_scan_model_layer_plan":
            params = _require_params(request)
            raw_pose = params.get("pose_rotation_deg")
            pose_rotation = raw_pose if isinstance(raw_pose, list) else [0.0, 0.0, 0.0]
            result = generate_scan_model_layer_plan(
                file_path=str(params.get("file_path") or params.get("source_path")),
                scale_factor=float(params.get("scale_factor", 1.0)),
                pose_rotation_deg=pose_rotation,
                sheet_thickness_mm=float(params["sheet_thickness_mm"]),
                default_offset_mm=float(params.get("default_offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "inspect_scan_mesh_health":
            params = _require_params(request)
            raw_pose = params.get("pose_rotation_deg")
            pose_rotation = raw_pose if isinstance(raw_pose, list) else None
            result = inspect_scan_mesh_health(
                file_path=str(params.get("file_path") or params.get("path")),
                scale_factor=float(params.get("scale_factor", 1.0)),
                options=params.get("options"),
                has_confirmed_pose=bool(params.get("has_confirmed_pose", False)),
                pose_rotation_deg=pose_rotation,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "preview_repair_scan_model":
            params = _require_params(request)
            raw_pose = params.get("pose_rotation_deg")
            pose_rotation = raw_pose if isinstance(raw_pose, list) else None
            result = preview_repair_scan_model(
                file_path=str(params.get("file_path") or params.get("path")),
                scale_factor=float(params.get("scale_factor", 1.0)),
                options=params.get("options"),
                include_preview=bool(params.get("include_preview", True)),
                max_preview_triangles=int(
                    params.get("max_preview_triangles", DEFAULT_MAX_PREVIEW_TRIANGLES)
                ),
                has_confirmed_pose=bool(params.get("has_confirmed_pose", False)),
                pose_rotation_deg=pose_rotation,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "repair_scan_mesh_to_file":
            params = _require_params(request)
            raw_pose = params.get("pose_rotation_deg")
            pose_rotation = raw_pose if isinstance(raw_pose, list) else None
            result = repair_scan_mesh_to_file(
                file_path=str(params.get("file_path") or params.get("source_path")),
                output_path=str(params["output_path"]),
                scale_factor=float(params.get("scale_factor", 1.0)),
                options=params.get("options"),
                include_preview=bool(params.get("include_preview", False)),
                max_preview_triangles=int(
                    params.get("max_preview_triangles", DEFAULT_MAX_PREVIEW_TRIANGLES)
                ),
                has_confirmed_pose=bool(params.get("has_confirmed_pose", False)),
                pose_rotation_deg=pose_rotation,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_demo_bottle_stl":
            params = _require_params(request)
            result = generate_demo_bottle_stl(
                output_path=str(params["output_path"]),
                length_x_mm=float(params.get("length_x_mm", DEMO_BOTTLE_LENGTH_X_MM)),
                width_y_mm=float(params.get("width_y_mm", DEMO_BOTTLE_WIDTH_Y_MM)),
                height_z_mm=float(params.get("height_z_mm", DEMO_BOTTLE_HEIGHT_Z_MM)),
                radial_segments=int(params.get("radial_segments", 64)),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

    except ScanModelError as exc:
        return (_error_response(req_id, exc.code, exc.message), False)
    except PermissionError as exc:
        target = getattr(exc, "filename", None)
        detail = f"（{target}）" if target else ""
        return (
            _error_response(
                req_id,
                "PERMISSION_DENIED",
                f"目标路径无写入或访问权限{detail}，请更换有权限的目录后重试。",
            ),
            False,
        )
    except FileNotFoundError as exc:
        return (_error_response(req_id, "FILE_NOT_FOUND", str(exc)), False)
    except OSError as exc:
        target = getattr(exc, "filename", None)
        detail = f"（{target}）" if target else ""
        if exc.errno in (errno.EACCES, errno.EPERM):
            msg = f"目标路径无写入或访问权限{detail}，请更换有权限的目录后重试。"
            code = "PERMISSION_DENIED"
        elif exc.errno == errno.EROFS:
            msg = f"目标位置为只读文件系统{detail}，无法写入文件，请更换保存目录。"
            code = "PERMISSION_DENIED"
        elif exc.errno == errno.ENOSPC:
            msg = f"目标磁盘空间不足{detail}，请清理空间或更换保存位置。"
            code = "IO_ERROR"
        else:
            msg = f"文件读写失败{detail}：{exc.strerror or exc}"
            code = "IO_ERROR"
        return (_error_response(req_id, code, msg), False)
    except (KeyError, TypeError, ValueError) as exc:
        return (_error_response(req_id, "INVALID_PARAMS", str(exc)), False)
    except Exception as exc:  # pragma: no cover - defensive fallback
        return (_error_response(req_id, "INTERNAL_ERROR", str(exc)), False)

    return (
        _error_response(req_id, "METHOD_NOT_FOUND", f"Unknown method: {method!r}"),
        False,
    )


def serve_stdio(stdin: TextIO | None = None, stdout: TextIO | None = None) -> int:
    """Serve newline-delimited JSON requests until EOF or ``shutdown``."""
    if stdin is None:
        stdin = sys.stdin
    if stdout is None:
        stdout = sys.stdout
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue

        try:
            payload = json.loads(line)
            if not isinstance(payload, dict):
                raise ValueError("Request must be a JSON object")
        except (json.JSONDecodeError, ValueError) as exc:
            response = _error_response(None, "INVALID_JSON", str(exc))
            should_exit = False
        else:
            req_id = payload.get("id")
            progress_cb: Callable[[int, str], None] | None = None
            if payload.get("stream_progress"):
                def _write_progress(percent: int, stage: str) -> None:
                    msg = {
                        "id": req_id,
                        "type": "progress",
                        "percent": int(percent),
                        "stage": str(stage),
                    }
                    stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
                    stdout.flush()

                progress_cb = _write_progress
            response, should_exit = handle_request(payload, emit_progress=progress_cb)

        stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        stdout.flush()

        if should_exit:
            break

    return 0
