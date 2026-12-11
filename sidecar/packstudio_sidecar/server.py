"""Stdio JSON-Lines RPC server for the PackStudio Python geometry sidecar.

All geometric coordinates, tolerances, offsets, and bounding boxes use
millimetres (mm). Pixel-to-mm conversion is explicitly maintained via
``px_per_mm``.
"""

from __future__ import annotations

import json
import os
import platform
import sys
from typing import Any, TextIO

from . import PROTOCOL_VERSION, SERVICE_NAME, __version__
from .calibration import (
    auto_calibrate_aruco,
    generate_calibration_board_pdf,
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
from .layers import generate_layer_plan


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


def handle_request(request: dict[str, Any]) -> tuple[dict[str, Any], bool]:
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
            result = process_photo_contour(
                image_path=str(params["image_path"]),
                px_per_mm=float(params["px_per_mm"]),
                threshold=int(params.get("threshold", 128)),
                foreground_mode=str(params.get("foreground_mode", "auto")),
                offset_mm=float(params.get("offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                preview_max_dim=preview_max_dim,
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "refit_manual_contour":
            params = _require_params(request)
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
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

        if method == "generate_layer_plan":
            params = _require_params(request)
            result = generate_layer_plan(
                base_polyline_mm=params["base_polyline_mm"],
                artifact_height_mm=float(params["artifact_height_mm"]),
                sheet_thickness_mm=float(params["sheet_thickness_mm"]),
                default_offset_mm=float(params.get("default_offset_mm", 0.0)),
                tolerance_mm=float(params.get("tolerance_mm", 0.5)),
                layer_overrides=params.get("layer_overrides"),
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

        if method == "auto_calibrate_aruco":
            params = _require_params(request)
            result = auto_calibrate_aruco(
                image_path=str(params["image_path"]),
                output_image_path=str(params["output_image_path"]),
                marker_center_dx_mm=float(params.get("marker_center_dx_mm", 240.0)),
                marker_center_dy_mm=float(params.get("marker_center_dy_mm", 150.0)),
                board_preset=str(params.get("board_preset", "A4")),
            )
            return ({"id": req_id, "ok": True, "result": result}, False)

    except FileNotFoundError as exc:
        return (_error_response(req_id, "FILE_NOT_FOUND", str(exc)), False)
    except (KeyError, TypeError, ValueError) as exc:
        return (_error_response(req_id, "INVALID_PARAMS", str(exc)), False)
    except Exception as exc:  # pragma: no cover - defensive fallback
        return (_error_response(req_id, "INTERNAL_ERROR", str(exc)), False)

    return (
        _error_response(req_id, "METHOD_NOT_FOUND", f"Unknown method: {method!r}"),
        False,
    )


def serve_stdio(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> int:
    """Serve newline-delimited JSON requests until EOF or ``shutdown``."""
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
            response, should_exit = handle_request(payload)

        stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        stdout.flush()

        if should_exit:
            break

    return 0
