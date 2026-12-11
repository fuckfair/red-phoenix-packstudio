"""DXF export for PackStudio contours using ezdxf (strictly in millimetres).

Coordinate convention:
- Contour points extracted from orthophotos use image coordinates (+X right, +Y down).
- DXF / CAD uses right-handed world coordinates (+X right, +Y up).
- During export, Y is flipped and translated so the cutting contour's bounding box
  spans ``[0, width_mm] x [0, height_mm]`` with identical visual orientation to the photo.

Fixed layers:
- ``CUT``  : Closed LWPOLYLINE cutting contour (no nesting, no layering).
- ``MARK`` : Center crosshair, task code text, and metadata (project name, export time, offset).
- ``DIM``  : Bounding box reference frame and rendered linear width/height dimensions (mm).
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

import ezdxf
from ezdxf import units, zoom
from ezdxf.enums import TextEntityAlignment
import numpy as np

from .contour import _dedupe_closed_points, _ensure_ccw, _polygon_area_and_perimeter

DXF_LAYERS = ("CUT", "MARK", "DIM")


def _sanitize_dxf_text(value: str, fallback: str) -> str:
    """Remove CR/LF and control characters so DXF group-code lines stay strictly valid."""
    cleaned = " ".join(str(value).replace("\r", " ").replace("\n", " ").split())
    cleaned = "".join(ch for ch in cleaned if ord(ch) >= 32)
    return cleaned if cleaned else fallback


def _normalize_output_path(output_path: str) -> Path:
    raw = str(output_path).strip()
    if not raw:
        raise ValueError("output_path must not be empty.")
    path = Path(raw).expanduser()
    if path.suffix.lower() != ".dxf":
        path = path.with_suffix(".dxf")
    if not path.parent.exists():
        raise FileNotFoundError(f"Export directory does not exist: {path.parent}")
    return path


def _prepare_cad_polyline_mm(
    polyline_mm: Sequence[Sequence[float]],
) -> tuple[np.ndarray, float, float]:
    """Validate mm polyline, flip image-Y to CAD-Y, translate bbox min to (0, 0), and ensure CCW."""
    if len(polyline_mm) < 3:
        raise ValueError("Contour polyline must contain at least 3 vertices.")

    pts = np.asarray(polyline_mm, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[1] != 2:
        raise ValueError("polyline_mm must be a list of [x_mm, y_mm] pairs.")
    if not np.all(np.isfinite(pts)):
        raise ValueError("polyline_mm contains non-finite coordinates.")

    pts = _dedupe_closed_points(pts, eps=1e-6)
    if len(pts) < 3:
        raise ValueError("Contour polyline must contain at least 3 distinct vertices.")

    min_x = float(np.min(pts[:, 0]))
    max_x = float(np.max(pts[:, 0]))
    min_y = float(np.min(pts[:, 1]))
    max_y = float(np.max(pts[:, 1]))

    width_mm = max_x - min_x
    height_mm = max_y - min_y
    if width_mm <= 1e-6 or height_mm <= 1e-6:
        raise ValueError("Contour bounding box must have positive width and height in mm.")

    # Flip Y (image +Y down -> CAD +Y up) and place bbox bottom-left at (0, 0).
    cad_pts = np.empty_like(pts)
    cad_pts[:, 0] = np.round(pts[:, 0] - min_x, 4)
    cad_pts[:, 1] = np.round(max_y - pts[:, 1], 4)

    cad_pts = _ensure_ccw(_dedupe_closed_points(cad_pts, eps=1e-6))
    if len(cad_pts) < 3:
        raise ValueError("Normalized CAD contour has fewer than 3 distinct vertices.")

    # Recompute exact bbox after 0.0001 mm rounding so DIM & return payload match CUT identically.
    cad_width = float(np.max(cad_pts[:, 0]) - np.min(cad_pts[:, 0]))
    cad_height = float(np.max(cad_pts[:, 1]) - np.min(cad_pts[:, 1]))
    return cad_pts, cad_width, cad_height


def export_contour_dxf(
    output_path: str,
    polyline_mm: Sequence[Sequence[float]],
    project_name: str,
    task_code: str,
    offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
    exported_at: str | None = None,
) -> dict[str, Any]:
    """Export a single closed contour polyline (in mm) to an R2010 DXF file.

    Returns a summary dictionary containing the saved file path and key geometry metrics (mm).
    """
    out_path = _normalize_output_path(output_path)

    offset_val = float(offset_mm)
    if not math.isfinite(offset_val) or offset_val < 0.0:
        raise ValueError("offset_mm must be a non-negative finite number.")

    tol_val = float(tolerance_mm)
    if not math.isfinite(tol_val) or tol_val <= 0.0:
        raise ValueError("tolerance_mm must be a positive finite number.")

    safe_project = _sanitize_dxf_text(project_name, fallback="Untitled Project")
    safe_task = _sanitize_dxf_text(task_code, fallback="PS-0000")
    if exported_at is None or not str(exported_at).strip():
        safe_exported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    else:
        safe_exported_at = _sanitize_dxf_text(exported_at, fallback="1970-01-01 00:00:00")

    cad_pts, width_mm, height_mm = _prepare_cad_polyline_mm(polyline_mm)
    area_mm2, perimeter_mm = _polygon_area_and_perimeter(cad_pts)
    cx = width_mm * 0.5
    cy = height_mm * 0.5

    # R2010 (AC1024): native UTF-8 support + universal CAD/online viewer compatibility.
    doc = ezdxf.new("R2010", setup=True)
    doc.units = units.MM
    doc.header["$INSUNITS"] = 4  # Millimeters
    doc.header["$MEASUREMENT"] = 1  # Metric
    doc.header["$LUNITS"] = 2  # Decimal
    doc.header["$LUPREC"] = 2  # 0.00 mm display precision
    doc.header["$PROJECTNAME"] = safe_project

    # Write explicit metadata into DXF header custom variables as well as MARK layer.
    doc.header.custom_vars.append("PACKSTUDIO_PROJECT", safe_project)
    doc.header.custom_vars.append("PACKSTUDIO_TASK_CODE", safe_task)
    doc.header.custom_vars.append("PACKSTUDIO_EXPORTED_AT", safe_exported_at)
    doc.header.custom_vars.append("PACKSTUDIO_OFFSET_MM", f"{offset_val:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_TOLERANCE_MM", f"{tol_val:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_BBOX_MM", f"{width_mm:.2f} x {height_mm:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_UNIT", "mm")

    # Configure fixed layers: CUT, MARK, DIM
    doc.layers.add("CUT", color=1, linetype="Continuous", lineweight=25)
    doc.layers.add("MARK", color=5, linetype="Continuous", lineweight=18)
    doc.layers.add("DIM", color=3, linetype="Continuous", lineweight=18)

    msp = doc.modelspace()

    # 1. CUT layer: closed LWPOLYLINE cutting contour (no nesting, no layering)
    cut_points = [(float(p[0]), float(p[1])) for p in cad_pts]
    cut_poly = msp.add_lwpolyline(
        cut_points,
        close=True,
        dxfattribs={"layer": "CUT"},
    )
    if not cut_poly.closed:
        cut_poly.close(True)

    # 2. MARK layer: center crosshair + task code text + metadata header block
    min_side = min(width_mm, height_mm)
    max_side = max(width_mm, height_mm)
    cross_arm = max(3.0, min(15.0, min_side * 0.08))
    task_text_h = max(2.2, min(8.0, max_side * 0.032))
    info_text_h = max(2.0, min(5.5, max_side * 0.024))

    msp.add_line(
        (round(cx - cross_arm, 4), round(cy, 4)),
        (round(cx + cross_arm, 4), round(cy, 4)),
        dxfattribs={"layer": "MARK"},
    )
    msp.add_line(
        (round(cx, 4), round(cy - cross_arm, 4)),
        (round(cx, 4), round(cy + cross_arm, 4)),
        dxfattribs={"layer": "MARK"},
    )

    task_label = msp.add_text(
        safe_task,
        height=round(task_text_h, 3),
        dxfattribs={"layer": "MARK"},
    )
    task_label.set_placement(
        (round(cx, 4), round(cy + cross_arm + task_text_h * 0.55, 4)),
        align=TextEntityAlignment.BOTTOM_CENTER,
    )

    # Metadata annotation lines placed neatly below the contour (y < 0) so they never intersect CUT.
    line_step = info_text_h * 1.65
    info_top_y = -max(7.0, info_text_h * 2.4)
    info_lines = [
        f"Project: {safe_project} | Task: {safe_task}",
        f"Offset: +{offset_val:.2f} mm | Size: {width_mm:.2f} x {height_mm:.2f} mm",
        f"Exported: {safe_exported_at} | Unit: mm",
    ]
    for idx, line_text in enumerate(info_lines):
        y_pos = round(info_top_y - idx * line_step, 4)
        txt = msp.add_text(
            line_text,
            height=round(info_text_h, 3),
            dxfattribs={"layer": "MARK"},
        )
        txt.set_placement((0.0, y_pos), align=TextEntityAlignment.TOP_LEFT)

    # 3. DIM layer: dashed bounding box reference + rendered horizontal & vertical linear dimensions
    dim_bbox_linetype = "DASHED" if "DASHED" in doc.linetypes else "Continuous"
    msp.add_lwpolyline(
        [
            (0.0, 0.0),
            (round(width_mm, 4), 0.0),
            (round(width_mm, 4), round(height_mm, 4)),
            (0.0, round(height_mm, 4)),
        ],
        close=True,
        dxfattribs={
            "layer": "DIM",
            "linetype": dim_bbox_linetype,
        },
    )

    dim_txt = max(2.4, min(8.5, max_side * 0.032))
    dim_offset = max(8.0, dim_txt * 3.0)
    dim_override = {
        "dimlfac": 1.0,  # 1 drawing unit == 1 mm (override EZDXF default 100.0!)
        "dimscale": 1.0,
        "dimlunit": 2,  # Decimal
        "dimdsep": ord("."),
        "dimtxt": round(dim_txt, 3),
        "dimasz": round(dim_txt * 0.75, 3),
        "dimexe": round(dim_txt * 0.45, 3),
        "dimexo": round(dim_txt * 0.25, 3),
        "dimgap": round(dim_txt * 0.30, 3),
        "dimdec": 2,
        "dimpost": "<> mm",
        "dimzin": 0,
        "dimclrd": 256,  # ByLayer
        "dimclre": 256,  # ByLayer
        "dimclrt": 256,  # ByLayer
    }

    dim_style = "EZDXF" if "EZDXF" in doc.dimstyles else "Standard"

    dim_width = msp.add_linear_dim(
        base=(round(cx, 4), round(height_mm + dim_offset, 4)),
        p1=(0.0, round(height_mm, 4)),
        p2=(round(width_mm, 4), round(height_mm, 4)),
        angle=0,
        dimstyle=dim_style,
        override=dim_override,
        dxfattribs={"layer": "DIM"},
    )
    dim_width.render()

    dim_height = msp.add_linear_dim(
        base=(round(width_mm + dim_offset, 4), round(cy, 4)),
        p1=(round(width_mm, 4), 0.0),
        p2=(round(width_mm, 4), round(height_mm, 4)),
        angle=90,
        dimstyle=dim_style,
        override=dim_override,
        dxfattribs={"layer": "DIM"},
    )
    dim_height.render()

    # Frame the entire modelspace cleanly when opened in CAD viewers.
    zoom.extents(msp)

    doc.saveas(str(out_path))

    return {
        "file_path": str(out_path.resolve()),
        "unit": "mm",
        "dxf_version": doc.dxfversion,
        "layers": list(DXF_LAYERS),
        "project_name": safe_project,
        "task_code": safe_task,
        "exported_at": safe_exported_at,
        "offset_mm": round(offset_val, 4),
        "tolerance_mm": round(tol_val, 4),
        "vertex_count": int(len(cut_points)),
        "is_closed": bool(cut_poly.closed),
        "bbox_mm": {
            "min_x_mm": 0.0,
            "min_y_mm": 0.0,
            "max_x_mm": round(width_mm, 4),
            "max_y_mm": round(height_mm, 4),
            "width_mm": round(width_mm, 4),
            "height_mm": round(height_mm, 4),
        },
        "center_mm": [round(cx, 4), round(cy, 4)],
        "area_mm2": round(area_mm2, 3),
        "perimeter_mm": round(perimeter_mm, 3),
    }
