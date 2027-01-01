"""DXF export for PackStudio contours and layered liners using ezdxf (strictly in millimetres).

Coordinate convention:
- Contour points extracted from orthophotos use image coordinates (+X right, +Y down).
- DXF / CAD uses right-handed world coordinates (+X right, +Y up).
- During export, Y is flipped and translated so the cutting contour's bounding box
  starts at ``(0, 0)`` in mm with identical visual orientation to the photo.

Decimation policy:
- Every exported ``CUT`` closed polyline is decimated so the maximum chord-height error
  against the input contour is strictly ``<= chord_tolerance_mm`` (default ``0.1 mm``) and
  the bounding-box width/height deviation stays ``<= 0.1 mm`` (typically ``<= 0.01 mm``).

Single-contour layers:
- ``CUT``  : Closed decimated LWPOLYLINE cutting contour.
- ``MARK`` : Center crosshair, task code text, material status notice, and metadata.
- ``DIM``  : Bounding box reference frame and rendered linear width/height dimensions (mm).

Layered liner export modes:
- ``per_file``    : One DXF file per layer (``*_L1.dxf``, ``*_L2.dxf``, ...) with ``CUT``/``MARK``/``DIM``
                    and layer number marking.
- ``multi_layer`` : One DXF file with per-layer CAD layers (``L1_CUT``, ``L1_MARK``, ``L1_DIM``, ...),
                    concentrically aligned in true mm coordinates (no sheet nesting).
"""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import ezdxf
from ezdxf import units, zoom
from ezdxf.enums import TextEntityAlignment
import numpy as np

from .contour import (
    _dedupe_closed_points,
    _ensure_ccw,
    _point_to_closed_polygon_distances,
    _polygon_area_and_perimeter,
)
from .layers import support_block_to_polyline_mm
from .no_pressure import (
    NO_PRESSURE_ZONE_DXF_LAYER,
    no_pressure_zone_to_polyline_mm,
)

DXF_LAYERS = ("CUT", "MARK", "DIM")
SUPPORT_DXF_LAYER = "SUPPORT"
DEFAULT_DXF_CHORD_TOLERANCE_MM = 0.1
MATERIAL_UNFINALIZED_TAG = "材料未定版"
_MULTI_LAYER_CUT_COLORS = (1, 2, 4, 6, 30, 140, 210)


def _sanitize_dxf_text(value: str, fallback: str) -> str:
    """Remove CR/LF and control characters so DXF group-code lines stay strictly valid."""
    cleaned = " ".join(str(value).replace("\r", " ").replace("\n", " ").split())
    cleaned = "".join(ch for ch in cleaned if ord(ch) >= 32)
    return cleaned if cleaned else fallback


def _sanitize_filename_stem(value: str, fallback: str) -> str:
    cleaned = str(value).strip()
    for ch in '/\\:*?"<>|\r\n':
        cleaned = cleaned.replace(ch, "_")
    cleaned = cleaned.strip(" .")
    return cleaned if cleaned else fallback


def _is_material_unfinalized(material_status: str | None) -> bool:
    if material_status is None:
        return False
    return str(material_status).strip().lower() in ("draft", "unfinalized", MATERIAL_UNFINALIZED_TAG)


def _material_status_label(material_status: str | None) -> str:
    normalized = str(material_status or "").strip().lower()
    if normalized in ("active", "在用"):
        return "在用"
    if normalized in ("draft", "unfinalized", MATERIAL_UNFINALIZED_TAG):
        return MATERIAL_UNFINALIZED_TAG
    if normalized in ("retired", "停用"):
        return "停用"
    return ""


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


def _validate_polyline_mm(polyline_mm: Sequence[Sequence[float]]) -> np.ndarray:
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
    return pts


def _segment_distances(points: np.ndarray, p_start: np.ndarray, p_end: np.ndarray) -> np.ndarray:
    """Exact Euclidean distance from ``points (K, 2)`` to line segment ``(p_start, p_end)``."""
    ab = p_end - p_start
    ab_len_sq = float(ab[0] * ab[0] + ab[1] * ab[1])
    ap = points - p_start
    if ab_len_sq <= 1e-18:
        return np.hypot(ap[:, 0], ap[:, 1])
    t = np.clip((ap[:, 0] * ab[0] + ap[:, 1] * ab[1]) / ab_len_sq, 0.0, 1.0)
    proj = p_start + t[:, None] * ab[None, :]
    diff = points - proj
    return np.hypot(diff[:, 0], diff[:, 1])


def _cyclic_span_points(pts: np.ndarray, start_idx: int, end_idx: int) -> np.ndarray:
    """Return ordered slice of points along closed loop from ``start_idx`` to ``end_idx`` inclusive."""
    if start_idx < end_idx:
        return pts[start_idx : end_idx + 1]
    return np.vstack([pts[start_idx:], pts[: end_idx + 1]])


def _cyclic_span_indices(n: int, start_idx: int, end_idx: int) -> list[int]:
    if start_idx < end_idx:
        return list(range(start_idx, end_idx + 1))
    return list(range(start_idx, n)) + list(range(0, end_idx + 1))


def _rdp_open_indices(pts: np.ndarray, span_indices: list[int], eps: float) -> list[int]:
    """Iterative Ramer-Douglas-Peucker returning kept original indices along ``span_indices``."""
    m = len(span_indices)
    if m <= 2:
        return span_indices

    keep = np.zeros(m, dtype=bool)
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, m - 1)]

    span_pts = pts[span_indices]
    while stack:
        a, b = stack.pop()
        if b - a <= 1:
            continue
        mid_pts = span_pts[a + 1 : b]
        dists = _segment_distances(mid_pts, span_pts[a], span_pts[b])
        rel_idx = int(np.argmax(dists))
        if float(dists[rel_idx]) > eps:
            split = a + 1 + rel_idx
            keep[split] = True
            stack.append((a, split))
            stack.append((split, b))

    return [span_indices[i] for i in range(m) if keep[i]]


def decimate_closed_polyline_mm(
    cad_pts_mm: np.ndarray,
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
) -> tuple[np.ndarray, int, int, float, float]:
    """Decimate a closed CAD mm polyline with guaranteed chord-height & bbox error bounds.

    Returns ``(decimated_pts, raw_vertex_count, decimated_vertex_count,
    max_chord_error_mm, max_bbox_error_mm)``.
    """
    tol = float(chord_tolerance_mm)
    if not math.isfinite(tol) or tol <= 0.0:
        raise ValueError("chord_tolerance_mm must be a positive finite number.")

    pts = _ensure_ccw(_dedupe_closed_points(np.asarray(cad_pts_mm, dtype=np.float64), eps=1e-6))
    n = len(pts)
    if n < 3:
        raise ValueError("Contour polyline must contain at least 3 distinct vertices.")
    if n == 3:
        rounded = np.round(pts, 4)
        return rounded, n, n, 0.0, 0.0

    orig_min_x = float(np.min(pts[:, 0]))
    orig_max_x = float(np.max(pts[:, 0]))
    orig_min_y = float(np.min(pts[:, 1]))
    orig_max_y = float(np.max(pts[:, 1]))
    orig_w = orig_max_x - orig_min_x
    orig_h = orig_max_y - orig_min_y

    # Anchor at bounding-box extremes so width/height stay exact, then run RDP per cyclic span.
    anchors = sorted(
        {
            int(np.argmin(pts[:, 0])),
            int(np.argmax(pts[:, 0])),
            int(np.argmin(pts[:, 1])),
            int(np.argmax(pts[:, 1])),
        }
    )
    if len(anchors) < 2:
        anchors = [0, n // 2]

    # Use slightly tighter internal epsilon so 0.0001 mm rounding never crosses chord_tolerance_mm.
    work_tol = max(1e-5, tol - 5e-4)
    bbox_tol = min(0.01, work_tol)

    kept: list[int] = []
    num_anchors = len(anchors)
    for k in range(num_anchors):
        start_idx = anchors[k]
        end_idx = anchors[(k + 1) % num_anchors]
        span_ids = _cyclic_span_indices(n, start_idx, end_idx)
        span_kept = _rdp_open_indices(pts, span_ids, work_tol)
        # Drop trailing endpoint because the next cyclic span starts with it.
        kept.extend(span_kept[:-1])

    # Remove redundant vertices (such as mid-edge extreme anchors on straight rectangle sides)
    # whenever merging across the vertex keeps both chord error and bbox error within bounds.
    changed = True
    while changed and len(kept) > 3:
        changed = False
        i = 0
        while i < len(kept) and len(kept) > 3:
            k_len = len(kept)
            prev_idx = kept[(i - 1) % k_len]
            next_idx = kept[(i + 1) % k_len]
            span_pts = _cyclic_span_points(pts, prev_idx, next_idx)
            if len(span_pts) <= 2:
                max_err = 0.0
            else:
                dists = _segment_distances(span_pts[1:-1], pts[prev_idx], pts[next_idx])
                max_err = float(np.max(dists))

            if max_err <= work_tol:
                cand = kept[:i] + kept[i + 1 :]
                cand_pts = pts[cand]
                cand_w = float(np.max(cand_pts[:, 0]) - np.min(cand_pts[:, 0]))
                cand_h = float(np.max(cand_pts[:, 1]) - np.min(cand_pts[:, 1]))
                if abs(cand_w - orig_w) <= bbox_tol and abs(cand_h - orig_h) <= bbox_tol:
                    kept = cand
                    changed = True
                    continue
            i += 1

    # Final exact verification against the full original contour; if any point still exceeds tol
    # (for instance due to rounding), insert the worst original vertex until guaranteed <= tol.
    for _ in range(16):
        decimated = np.round(pts[kept], 4)
        dists_all = _point_to_closed_polygon_distances(pts, decimated)
        worst_idx = int(np.argmax(dists_all))
        max_chord_err = float(dists_all[worst_idx])
        dec_w = float(np.max(decimated[:, 0]) - np.min(decimated[:, 0]))
        dec_h = float(np.max(decimated[:, 1]) - np.min(decimated[:, 1]))
        bbox_err = max(abs(dec_w - orig_w), abs(dec_h - orig_h))
        if max_chord_err <= tol and bbox_err <= tol:
            break
        if worst_idx not in kept:
            kept.append(worst_idx)
            kept.sort()
        else:
            break

    decimated = _ensure_ccw(_dedupe_closed_points(np.round(pts[kept], 4), eps=1e-6))
    if len(decimated) < 3:
        decimated = _ensure_ccw(np.round(pts, 4))

    final_chord_err = float(np.max(_point_to_closed_polygon_distances(pts, decimated)))
    final_w = float(np.max(decimated[:, 0]) - np.min(decimated[:, 0]))
    final_h = float(np.max(decimated[:, 1]) - np.min(decimated[:, 1]))
    final_bbox_err = max(abs(final_w - orig_w), abs(final_h - orig_h))

    return decimated, n, int(len(decimated)), final_chord_err, final_bbox_err


def _to_cad_coords(
    pts_mm: np.ndarray,
    origin_min_x: float,
    origin_max_y: float,
) -> np.ndarray:
    """Flip image +Y down to CAD +Y up relative to a chosen bounding box origin."""
    cad_pts = np.empty_like(pts_mm)
    cad_pts[:, 0] = np.round(pts_mm[:, 0] - origin_min_x, 4)
    cad_pts[:, 1] = np.round(origin_max_y - pts_mm[:, 1], 4)
    cad_pts = _ensure_ccw(_dedupe_closed_points(cad_pts, eps=1e-6))
    if len(cad_pts) < 3:
        raise ValueError("Normalized CAD contour has fewer than 3 distinct vertices.")
    return cad_pts


def _prepare_cad_polyline_mm(
    polyline_mm: Sequence[Sequence[float]],
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
) -> tuple[np.ndarray, float, float, int, int, float, float]:
    """Validate mm polyline, flip image-Y to CAD-Y, translate bbox min to (0, 0), and decimate."""
    pts = _validate_polyline_mm(polyline_mm)
    min_x = float(np.min(pts[:, 0]))
    max_x = float(np.max(pts[:, 0]))
    min_y = float(np.min(pts[:, 1]))
    max_y = float(np.max(pts[:, 1]))

    width_mm = max_x - min_x
    height_mm = max_y - min_y
    if width_mm <= 1e-6 or height_mm <= 1e-6:
        raise ValueError("Contour bounding box must have positive width and height in mm.")

    cad_raw = _to_cad_coords(pts, origin_min_x=min_x, origin_max_y=max_y)
    dec_pts, raw_count, dec_count, max_chord_err, bbox_err = decimate_closed_polyline_mm(
        cad_raw, chord_tolerance_mm=chord_tolerance_mm
    )

    # Re-zero min corner cleanly after decimation so [0, w] x [0, h] stays exact.
    dec_min_x = float(np.min(dec_pts[:, 0]))
    dec_min_y = float(np.min(dec_pts[:, 1]))
    if abs(dec_min_x) > 1e-9 or abs(dec_min_y) > 1e-9:
        dec_pts[:, 0] = np.round(dec_pts[:, 0] - dec_min_x, 4)
        dec_pts[:, 1] = np.round(dec_pts[:, 1] - dec_min_y, 4)

    cad_width = float(np.max(dec_pts[:, 0]) - np.min(dec_pts[:, 0]))
    cad_height = float(np.max(dec_pts[:, 1]) - np.min(dec_pts[:, 1]))
    return dec_pts, cad_width, cad_height, raw_count, dec_count, max_chord_err, bbox_err


def _init_mm_dxf_document(project_name: str) -> ezdxf.document.Drawing:
    doc = ezdxf.new("R2010", setup=True)
    doc.units = units.MM
    doc.header["$INSUNITS"] = 4  # Millimeters
    doc.header["$MEASUREMENT"] = 1  # Metric
    doc.header["$LUNITS"] = 2  # Decimal
    doc.header["$LUPREC"] = 2  # 0.00 mm display precision
    doc.header["$PROJECTNAME"] = project_name
    return doc


def _build_dim_override(dim_txt: float) -> dict[str, Any]:
    return {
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


def _add_bbox_and_dimensions(
    doc: ezdxf.document.Drawing,
    msp: Any,
    dim_layer: str,
    min_x: float,
    min_y: float,
    max_x: float,
    max_y: float,
    dim_txt: float,
    dim_offset: float,
) -> None:
    dim_bbox_linetype = "DASHED" if "DASHED" in doc.linetypes else "Continuous"
    msp.add_lwpolyline(
        [
            (round(min_x, 4), round(min_y, 4)),
            (round(max_x, 4), round(min_y, 4)),
            (round(max_x, 4), round(max_y, 4)),
            (round(min_x, 4), round(max_y, 4)),
        ],
        close=True,
        dxfattribs={
            "layer": dim_layer,
            "linetype": dim_bbox_linetype,
        },
    )

    cx = 0.5 * (min_x + max_x)
    cy = 0.5 * (min_y + max_y)
    dim_override = _build_dim_override(dim_txt)
    dim_style = "EZDXF" if "EZDXF" in doc.dimstyles else "Standard"

    dim_width = msp.add_linear_dim(
        base=(round(cx, 4), round(max_y + dim_offset, 4)),
        p1=(round(min_x, 4), round(max_y, 4)),
        p2=(round(max_x, 4), round(max_y, 4)),
        angle=0,
        dimstyle=dim_style,
        override=dim_override,
        dxfattribs={"layer": dim_layer},
    )
    dim_width.render()

    dim_height = msp.add_linear_dim(
        base=(round(max_x + dim_offset, 4), round(cy, 4)),
        p1=(round(max_x, 4), round(min_y, 4)),
        p2=(round(max_x, 4), round(max_y, 4)),
        angle=90,
        dimstyle=dim_style,
        override=dim_override,
        dxfattribs={"layer": dim_layer},
    )
    dim_height.render()


def _add_support_blocks_to_dxf(
    doc: ezdxf.document.Drawing,
    msp: Any,
    support_blocks: Sequence[Mapping[str, Any]] | None,
    origin_min_x: float,
    origin_max_y: float,
    shift_x: float = 0.0,
    shift_y: float = 0.0,
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    support_layer: str = SUPPORT_DXF_LAYER,
    mark_layer: str = "MARK",
    layer_code_prefix: str = "",
    label_height: float = 3.0,
) -> int:
    """Write support block closed polylines onto ``SUPPORT`` layer and order tags onto ``mark_layer``."""
    if not support_blocks:
        return 0

    ordered = sorted(
        (b for b in support_blocks if isinstance(b, Mapping)),
        key=lambda b: (int(b.get("assembly_order", 1) or 1), str(b.get("label") or "")),
    )
    if not ordered:
        return 0

    if support_layer not in doc.layers:
        doc.layers.add(support_layer, color=6, linetype="Continuous", lineweight=25)

    exported_count = 0
    for idx, block in enumerate(ordered, start=1):
        img_poly = support_block_to_polyline_mm(block)
        cad_raw = _to_cad_coords(img_poly, origin_min_x=origin_min_x, origin_max_y=origin_max_y)
        if abs(shift_x) > 1e-9 or abs(shift_y) > 1e-9:
            cad_raw[:, 0] = np.round(cad_raw[:, 0] - shift_x, 4)
            cad_raw[:, 1] = np.round(cad_raw[:, 1] - shift_y, 4)
        dec_pts, _, _, _, _ = decimate_closed_polyline_mm(
            cad_raw, chord_tolerance_mm=chord_tolerance_mm
        )
        sup_poly = msp.add_lwpolyline(
            [(float(p[0]), float(p[1])) for p in dec_pts],
            close=True,
            dxfattribs={"layer": support_layer},
        )
        if not sup_poly.closed:
            sup_poly.close(True)

        sx_c = 0.5 * (float(np.min(dec_pts[:, 0])) + float(np.max(dec_pts[:, 0])))
        sy_c = 0.5 * (float(np.min(dec_pts[:, 1])) + float(np.max(dec_pts[:, 1])))
        lbl = _sanitize_dxf_text(str(block.get("label") or f"S{idx}"), fallback=f"S{idx}")
        order = max(1, int(block.get("assembly_order", idx) or idx))
        tag = f"{layer_code_prefix}{lbl} (#{order})" if layer_code_prefix else f"{lbl} (#{order})"
        txt = msp.add_text(
            tag,
            height=round(max(1.8, min(5.5, float(label_height))), 3),
            dxfattribs={"layer": mark_layer},
        )
        txt.set_placement((round(sx_c, 4), round(sy_c, 4)), align=TextEntityAlignment.MIDDLE_CENTER)
        exported_count += 1

    return exported_count


def _add_no_pressure_zones_to_dxf(
    doc: ezdxf.document.Drawing,
    msp: Any,
    no_pressure_zones: Sequence[Mapping[str, Any]] | None,
    origin_min_x: float,
    origin_max_y: float,
    shift_x: float = 0.0,
    shift_y: float = 0.0,
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    zone_layer: str = NO_PRESSURE_ZONE_DXF_LAYER,
    layer_code_tag: str = "",
    label_height: float = 3.0,
) -> int:
    """Write no-pressure zone boundaries and annotations onto ``NO_PRESSURE_ZONE`` CAD layer."""
    if not no_pressure_zones:
        return 0

    valid_zones = [z for z in no_pressure_zones if isinstance(z, Mapping)]
    if not valid_zones:
        return 0

    if zone_layer not in doc.layers:
        linetype = "DASHED" if "DASHED" in doc.linetypes else "Continuous"
        doc.layers.add(zone_layer, color=30, linetype=linetype, lineweight=25)

    exported_count = 0
    for idx, zone in enumerate(valid_zones, start=1):
        try:
            img_poly = no_pressure_zone_to_polyline_mm(zone)
        except (TypeError, ValueError):
            continue
        cad_raw = _to_cad_coords(img_poly, origin_min_x=origin_min_x, origin_max_y=origin_max_y)
        if abs(shift_x) > 1e-9 or abs(shift_y) > 1e-9:
            cad_raw[:, 0] = np.round(cad_raw[:, 0] - shift_x, 4)
            cad_raw[:, 1] = np.round(cad_raw[:, 1] - shift_y, 4)
        dec_pts, _, _, _, _ = decimate_closed_polyline_mm(
            cad_raw, chord_tolerance_mm=chord_tolerance_mm
        )
        zone_poly = msp.add_lwpolyline(
            [(float(p[0]), float(p[1])) for p in dec_pts],
            close=True,
            dxfattribs={"layer": zone_layer},
        )
        if not zone_poly.closed:
            zone_poly.close(True)

        zcx = 0.5 * (float(np.min(dec_pts[:, 0])) + float(np.max(dec_pts[:, 0])))
        zcy = 0.5 * (float(np.min(dec_pts[:, 1])) + float(np.max(dec_pts[:, 1])))
        z_name = _sanitize_dxf_text(
            str(zone.get("zone_name") or zone.get("name") or f"禁压区{idx}"),
            fallback=f"NPZ-{idx}",
        )
        clearance = float(zone.get("clearance_mm", 0.0) or 0.0)
        suffix_layers = f" [{layer_code_tag}]" if layer_code_tag else ""
        tag = f"禁压区:{z_name} (+{clearance:.1f}mm){suffix_layers}"
        txt = msp.add_text(
            tag,
            height=round(max(1.8, min(5.0, float(label_height))), 3),
            dxfattribs={"layer": zone_layer},
        )
        txt.set_placement((round(zcx, 4), round(zcy, 4)), align=TextEntityAlignment.MIDDLE_CENTER)
        exported_count += 1

    return exported_count


def export_contour_dxf(
    output_path: str,
    polyline_mm: Sequence[Sequence[float]],
    project_name: str,
    task_code: str,
    offset_mm: float = 0.0,
    tolerance_mm: float = 0.5,
    exported_at: str | None = None,
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    material_name: str | None = None,
    material_status: str | None = None,
    layer_code: str | None = None,
    layer_index: int | None = None,
    layer_count: int | None = None,
    z_start_mm: float | None = None,
    z_end_mm: float | None = None,
    thickness_mm: float | None = None,
    scale_ratio: float | None = None,
    support_blocks: Sequence[Mapping[str, Any]] | None = None,
    no_pressure_zones: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export a single closed contour polyline (in mm) to an R2010 DXF file with decimation.

    Returns a summary dictionary containing the saved file path, decimation vertex counts,
    material status metadata, and key geometry metrics (mm).
    """
    out_path = _normalize_output_path(output_path)

    offset_val = float(offset_mm)
    if not math.isfinite(offset_val) or offset_val < 0.0:
        raise ValueError("offset_mm must be a non-negative finite number.")

    tol_val = float(tolerance_mm)
    if not math.isfinite(tol_val) or tol_val <= 0.0:
        raise ValueError("tolerance_mm must be a positive finite number.")

    chord_tol_val = float(chord_tolerance_mm)
    if not math.isfinite(chord_tol_val) or chord_tol_val <= 0.0:
        raise ValueError("chord_tolerance_mm must be a positive finite number.")

    safe_project = _sanitize_dxf_text(project_name, fallback="Untitled Project")
    safe_task = _sanitize_dxf_text(task_code, fallback="PS-0000")
    safe_material = (
        _sanitize_dxf_text(material_name, fallback="") if material_name is not None else ""
    )
    is_unfinalized = _is_material_unfinalized(material_status)
    mat_status_label = _material_status_label(material_status)
    safe_layer_code = (
        _sanitize_dxf_text(layer_code, fallback="") if layer_code is not None else ""
    )

    if exported_at is None or not str(exported_at).strip():
        safe_exported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    else:
        safe_exported_at = _sanitize_dxf_text(exported_at, fallback="1970-01-01 00:00:00")

    pts_img = _validate_polyline_mm(polyline_mm)
    img_min_x = float(np.min(pts_img[:, 0]))
    img_max_y = float(np.max(pts_img[:, 1]))
    cad_raw_pre = _to_cad_coords(pts_img, origin_min_x=img_min_x, origin_max_y=img_max_y)
    dec_pre, _, _, _, _ = decimate_closed_polyline_mm(cad_raw_pre, chord_tolerance_mm=chord_tol_val)
    shift_x = float(np.min(dec_pre[:, 0]))
    shift_y = float(np.min(dec_pre[:, 1]))

    (
        cad_pts,
        width_mm,
        height_mm,
        raw_vertex_count,
        decimated_vertex_count,
        max_chord_error_mm,
        bbox_error_mm,
    ) = _prepare_cad_polyline_mm(polyline_mm, chord_tolerance_mm=chord_tol_val)

    area_mm2, perimeter_mm = _polygon_area_and_perimeter(cad_pts)
    cx = width_mm * 0.5
    cy = height_mm * 0.5

    doc = _init_mm_dxf_document(safe_project)

    # Write explicit metadata into DXF header custom variables as well as MARK layer.
    doc.header.custom_vars.append("PACKSTUDIO_PROJECT", safe_project)
    doc.header.custom_vars.append("PACKSTUDIO_TASK_CODE", safe_task)
    doc.header.custom_vars.append("PACKSTUDIO_EXPORTED_AT", safe_exported_at)
    doc.header.custom_vars.append("PACKSTUDIO_OFFSET_MM", f"{offset_val:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_TOLERANCE_MM", f"{tol_val:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_BBOX_MM", f"{width_mm:.2f} x {height_mm:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_UNIT", "mm")
    doc.header.custom_vars.append(
        "PACKSTUDIO_DECIMATION",
        f"{raw_vertex_count}->{decimated_vertex_count} (chord<={chord_tol_val:.2f}mm, actual={max_chord_error_mm:.4f}mm)",
    )
    if safe_layer_code:
        doc.header.custom_vars.append("PACKSTUDIO_LAYER_CODE", safe_layer_code)
    if layer_index is not None and layer_count is not None:
        doc.header.custom_vars.append("PACKSTUDIO_LAYER_INDEX", f"{layer_index}/{layer_count}")
    if thickness_mm is not None:
        doc.header.custom_vars.append("PACKSTUDIO_LAYER_THICKNESS_MM", f"{float(thickness_mm):.2f} mm")
    if scale_ratio is not None:
        doc.header.custom_vars.append("PACKSTUDIO_LAYER_SCALE", f"{float(scale_ratio):.4f}")
    if safe_material:
        doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_NAME", safe_material)
    if mat_status_label:
        doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_STATUS", mat_status_label)
    if is_unfinalized:
        doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_UNFINALIZED", MATERIAL_UNFINALIZED_TAG)

    # Configure fixed layers: CUT, MARK, DIM
    doc.layers.add("CUT", color=1, linetype="Continuous", lineweight=25)
    doc.layers.add("MARK", color=5, linetype="Continuous", lineweight=18)
    doc.layers.add("DIM", color=3, linetype="Continuous", lineweight=18)

    msp = doc.modelspace()

    # 1. CUT layer: closed decimated LWPOLYLINE cutting contour
    cut_points = [(float(p[0]), float(p[1])) for p in cad_pts]
    cut_poly = msp.add_lwpolyline(
        cut_points,
        close=True,
        dxfattribs={"layer": "CUT"},
    )
    if not cut_poly.closed:
        cut_poly.close(True)

    # 1b. SUPPORT layer: optional per-layer support blocks (rect / circle / polygon)
    support_count = _add_support_blocks_to_dxf(
        doc=doc,
        msp=msp,
        support_blocks=support_blocks,
        origin_min_x=img_min_x,
        origin_max_y=img_max_y,
        shift_x=shift_x,
        shift_y=shift_y,
        chord_tolerance_mm=chord_tol_val,
        support_layer=SUPPORT_DXF_LAYER,
        mark_layer="MARK",
        layer_code_prefix="",
        label_height=max(2.0, min(5.0, max(width_mm, height_mm) * 0.024)),
    )
    if support_count > 0:
        doc.header.custom_vars.append("PACKSTUDIO_SUPPORT_BLOCK_COUNT", str(support_count))

    # 1c. NO_PRESSURE_ZONE layer: optional no-pressure zones applied to this contour/layer
    np_zone_count = _add_no_pressure_zones_to_dxf(
        doc=doc,
        msp=msp,
        no_pressure_zones=no_pressure_zones,
        origin_min_x=img_min_x,
        origin_max_y=img_max_y,
        shift_x=shift_x,
        shift_y=shift_y,
        chord_tolerance_mm=chord_tol_val,
        zone_layer=NO_PRESSURE_ZONE_DXF_LAYER,
        layer_code_tag=safe_layer_code,
        label_height=max(2.0, min(4.8, max(width_mm, height_mm) * 0.022)),
    )
    if np_zone_count > 0:
        doc.header.custom_vars.append("PACKSTUDIO_NO_PRESSURE_ZONE_COUNT", str(np_zone_count))

    exported_layers = (
        list(DXF_LAYERS)
        + ([SUPPORT_DXF_LAYER] if support_count > 0 else [])
        + ([NO_PRESSURE_ZONE_DXF_LAYER] if np_zone_count > 0 else [])
    )

    # 2. MARK layer: center crosshair + task/layer code text + metadata header block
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

    center_label_text = (
        f"{safe_layer_code} ({layer_index}/{layer_count}) | {safe_task}"
        if safe_layer_code and layer_index is not None and layer_count is not None
        else (f"{safe_layer_code} | {safe_task}" if safe_layer_code else safe_task)
    )
    task_label = msp.add_text(
        center_label_text,
        height=round(task_text_h, 3),
        dxfattribs={"layer": "MARK"},
    )
    task_label.set_placement(
        (round(cx, 4), round(cy + cross_arm + task_text_h * 0.55, 4)),
        align=TextEntityAlignment.BOTTOM_CENTER,
    )

    if is_unfinalized:
        warn_label = msp.add_text(
            f"【{MATERIAL_UNFINALIZED_TAG}】",
            height=round(task_text_h * 0.95, 3),
            dxfattribs={"layer": "MARK"},
        )
        warn_label.set_placement(
            (round(cx, 4), round(cy - cross_arm - task_text_h * 0.55, 4)),
            align=TextEntityAlignment.TOP_CENTER,
        )

    # Metadata annotation lines placed neatly below the contour (y < 0) so they never intersect CUT.
    line_step = info_text_h * 1.65
    info_top_y = -max(7.0, info_text_h * 2.4)
    info_lines: list[str] = []
    if is_unfinalized:
        mat_desc = f"{safe_material} [{MATERIAL_UNFINALIZED_TAG}]" if safe_material else f"[{MATERIAL_UNFINALIZED_TAG}]"
        info_lines.append(f"WARNING: 【{MATERIAL_UNFINALIZED_TAG}】 Material: {mat_desc}")
    elif safe_material:
        status_suffix = f" [{mat_status_label}]" if mat_status_label else ""
        info_lines.append(f"Material: {safe_material}{status_suffix}")

    if safe_layer_code:
        layer_parts = [f"Layer: {safe_layer_code}"]
        if layer_index is not None and layer_count is not None:
            layer_parts[0] = f"Layer: {safe_layer_code} ({layer_index}/{layer_count})"
        if z_start_mm is not None and z_end_mm is not None:
            layer_parts.append(f"Z: {float(z_start_mm):.2f}-{float(z_end_mm):.2f} mm")
        if thickness_mm is not None:
            layer_parts.append(f"T: {float(thickness_mm):.2f} mm")
        if scale_ratio is not None:
            layer_parts.append(f"Scale: {float(scale_ratio) * 100.0:.1f}%")
        info_lines.append(" | ".join(layer_parts))

    info_lines.extend(
        [
            f"Project: {safe_project} | Task: {safe_task}",
            f"Offset: +{offset_val:.2f} mm | Size: {width_mm:.2f} x {height_mm:.2f} mm",
            f"Vertices: {raw_vertex_count} -> {decimated_vertex_count} (chord err {max_chord_error_mm:.4f} mm <= {chord_tol_val:.2f} mm)",
            f"Exported: {safe_exported_at} | Unit: mm",
        ]
    )
    if np_zone_count > 0:
        info_lines.append(
            f"No-Pressure Zones: {np_zone_count} (Layer: {NO_PRESSURE_ZONE_DXF_LAYER}, avoidance applied)"
        )

    for idx, line_text in enumerate(info_lines):
        y_pos = round(info_top_y - idx * line_step, 4)
        txt = msp.add_text(
            line_text,
            height=round(info_text_h, 3),
            dxfattribs={"layer": "MARK"},
        )
        txt.set_placement((0.0, y_pos), align=TextEntityAlignment.TOP_LEFT)

    # 3. DIM layer: dashed bounding box reference + rendered horizontal & vertical linear dimensions
    dim_txt = max(2.4, min(8.5, max_side * 0.032))
    dim_offset = max(8.0, dim_txt * 3.0)
    _add_bbox_and_dimensions(
        doc=doc,
        msp=msp,
        dim_layer="DIM",
        min_x=0.0,
        min_y=0.0,
        max_x=width_mm,
        max_y=height_mm,
        dim_txt=dim_txt,
        dim_offset=dim_offset,
    )

    zoom.extents(msp)
    doc.saveas(str(out_path))

    return {
        "file_path": str(out_path.resolve()),
        "unit": "mm",
        "dxf_version": doc.dxfversion,
        "layers": exported_layers,
        "support_block_count": int(support_count),
        "no_pressure_zone_count": int(np_zone_count),
        "project_name": safe_project,
        "task_code": safe_task,
        "exported_at": safe_exported_at,
        "offset_mm": round(offset_val, 4),
        "tolerance_mm": round(tol_val, 4),
        "chord_tolerance_mm": round(chord_tol_val, 4),
        "raw_vertex_count": int(raw_vertex_count),
        "decimated_vertex_count": int(decimated_vertex_count),
        "vertex_count": int(decimated_vertex_count),
        "max_chord_error_mm": round(max_chord_error_mm, 4),
        "bbox_error_mm": round(bbox_error_mm, 4),
        "material_name": safe_material or None,
        "material_status": str(material_status).strip() if material_status else None,
        "material_unfinalized": bool(is_unfinalized),
        "layer_code": safe_layer_code or None,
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


def export_layered_dxf(
    output_path: str,
    export_mode: str,
    layers: Sequence[Mapping[str, Any]],
    project_name: str,
    task_code: str,
    artifact_height_mm: float,
    sheet_thickness_mm: float,
    tolerance_mm: float = 0.5,
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    material_name: str = "EPE-DEFAULT",
    material_status: str = "draft",
    filename_prefix: str | None = None,
    exported_at: str | None = None,
) -> dict[str, Any]:
    """Export a layered liner plan as either one DXF per layer or one multi-layer DXF.

    - ``export_mode == "per_file"``: writes one DXF per layer into the target directory
      (or alongside ``output_path`` using its stem as prefix if a ``.dxf`` path is passed).
    - ``export_mode == "multi_layer"``: writes one R2010 DXF file with CAD layers
      ``L1_CUT``, ``L1_MARK``, ``L1_DIM``, ``L2_CUT``, ... plus global ``MARK``.
    """
    mode = str(export_mode).strip().lower()
    if mode not in ("per_file", "multi_layer"):
        raise ValueError(f"Unsupported export_mode: {export_mode!r} (expected 'per_file' or 'multi_layer').")

    if not layers:
        raise ValueError("分层方案为空，无法导出 DXF。")

    height_mm = float(artifact_height_mm)
    thickness_mm = float(sheet_thickness_mm)
    if not math.isfinite(height_mm) or height_mm <= 0.0:
        raise ValueError("artifact_height_mm must be positive.")
    if not math.isfinite(thickness_mm) or thickness_mm <= 0.0:
        raise ValueError("sheet_thickness_mm must be positive.")

    tol_val = float(tolerance_mm)
    if not math.isfinite(tol_val) or tol_val <= 0.0:
        raise ValueError("tolerance_mm must be positive.")

    chord_tol_val = float(chord_tolerance_mm)
    if not math.isfinite(chord_tol_val) or chord_tol_val <= 0.0:
        raise ValueError("chord_tolerance_mm must be positive.")

    safe_project = _sanitize_dxf_text(project_name, fallback="Untitled Project")
    safe_task = _sanitize_dxf_text(task_code, fallback="PS-0000")
    safe_material = _sanitize_dxf_text(material_name, fallback="EPE-DEFAULT")
    is_unfinalized = _is_material_unfinalized(material_status)
    mat_status_label = _material_status_label(material_status) or str(material_status)

    if exported_at is None or not str(exported_at).strip():
        safe_exported_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    else:
        safe_exported_at = _sanitize_dxf_text(exported_at, fallback="1970-01-01 00:00:00")

    layer_count = len(layers)

    if mode == "per_file":
        raw_out = Path(str(output_path).strip()).expanduser()
        if raw_out.suffix.lower() == ".dxf":
            out_dir = raw_out.parent
            stem = _sanitize_filename_stem(raw_out.stem, fallback=f"{safe_task}_{safe_project}")
        else:
            out_dir = raw_out
            default_prefix = filename_prefix or f"{safe_task}_{safe_project}"
            stem = _sanitize_filename_stem(default_prefix, fallback="packstudio_layers")

        if not out_dir.exists() or not out_dir.is_dir():
            raise FileNotFoundError(f"Export directory does not exist: {out_dir}")

        unfinalized_suffix = f"_{MATERIAL_UNFINALIZED_TAG}" if is_unfinalized else ""
        output_files: list[str] = []
        layer_summaries: list[dict[str, Any]] = []
        total_raw = 0
        total_dec = 0
        total_supports = 0
        total_np_zones = 0
        worst_chord_err = 0.0
        worst_bbox_err = 0.0

        for idx, layer in enumerate(layers, start=1):
            layer_idx = int(layer.get("layer_index", idx))
            layer_code = _sanitize_dxf_text(layer.get("layer_code") or f"L{layer_idx}", fallback=f"L{layer_idx}")
            z_start = float(layer.get("z_start_mm", (layer_idx - 1) * thickness_mm))
            z_end = float(layer.get("z_end_mm", layer_idx * thickness_mm))
            t_mm = float(layer.get("thickness_mm", thickness_mm))
            scale_r = float(layer.get("scale_ratio", 1.0))
            off_mm = float(layer.get("offset_mm", 0.0))
            layer_np_zones = [
                z
                for z in (layer.get("no_pressure_zones_applied") or [])
                if isinstance(z, Mapping)
            ]

            file_name = f"{stem}_{layer_code}{unfinalized_suffix}.dxf"
            file_path = out_dir / file_name
            res = export_contour_dxf(
                output_path=str(file_path),
                polyline_mm=layer["polyline_mm"],
                project_name=safe_project,
                task_code=safe_task,
                offset_mm=off_mm,
                tolerance_mm=tol_val,
                exported_at=safe_exported_at,
                chord_tolerance_mm=chord_tol_val,
                material_name=safe_material,
                material_status=material_status,
                layer_code=layer_code,
                layer_index=layer_idx,
                layer_count=layer_count,
                z_start_mm=z_start,
                z_end_mm=z_end,
                thickness_mm=t_mm,
                scale_ratio=scale_r,
                support_blocks=layer.get("support_blocks"),
                no_pressure_zones=layer_np_zones,
            )

            output_files.append(res["file_path"])
            total_raw += res["raw_vertex_count"]
            total_dec += res["decimated_vertex_count"]
            total_supports += int(res.get("support_block_count", 0))
            total_np_zones += int(res.get("no_pressure_zone_count", 0))
            worst_chord_err = max(worst_chord_err, float(res["max_chord_error_mm"]))
            worst_bbox_err = max(worst_bbox_err, float(res["bbox_error_mm"]))
            layer_summaries.append(
                {
                    "layer_index": layer_idx,
                    "layer_code": layer_code,
                    "cut_layer": "CUT",
                    "mark_layer": "MARK",
                    "dim_layer": "DIM",
                    "support_layer": SUPPORT_DXF_LAYER if res.get("support_block_count", 0) > 0 else None,
                    "support_block_count": int(res.get("support_block_count", 0)),
                    "no_pressure_zone_layer": (
                        NO_PRESSURE_ZONE_DXF_LAYER
                        if res.get("no_pressure_zone_count", 0) > 0
                        else None
                    ),
                    "no_pressure_zone_count": int(res.get("no_pressure_zone_count", 0)),
                    "file_path": res["file_path"],
                    "z_start_mm": round(z_start, 4),
                    "z_end_mm": round(z_end, 4),
                    "thickness_mm": round(t_mm, 4),
                    "scale_ratio": round(scale_r, 4),
                    "offset_mm": round(off_mm, 4),
                    "bbox_mm": res["bbox_mm"],
                    "area_mm2": res["area_mm2"],
                    "perimeter_mm": res["perimeter_mm"],
                    "raw_vertex_count": res["raw_vertex_count"],
                    "decimated_vertex_count": res["decimated_vertex_count"],
                    "max_chord_error_mm": res["max_chord_error_mm"],
                    "bbox_error_mm": res["bbox_error_mm"],
                    "is_closed": res["is_closed"],
                }
            )

        return {
            "export_mode": "per_file",
            "unit": "mm",
            "dxf_version": "AC1024",
            "primary_path": str(out_dir.resolve()),
            "output_files": output_files,
            "project_name": safe_project,
            "task_code": safe_task,
            "exported_at": safe_exported_at,
            "artifact_height_mm": round(height_mm, 4),
            "sheet_thickness_mm": round(thickness_mm, 4),
            "layer_count": layer_count,
            "material_name": safe_material,
            "material_status": str(material_status).strip(),
            "material_unfinalized": bool(is_unfinalized),
            "chord_tolerance_mm": round(chord_tol_val, 4),
            "total_raw_vertex_count": int(total_raw),
            "total_decimated_vertex_count": int(total_dec),
            "total_support_block_count": int(total_supports),
            "total_no_pressure_zone_count": int(total_np_zones),
            "max_chord_error_mm": round(worst_chord_err, 4),
            "max_bbox_error_mm": round(worst_bbox_err, 4),
            "layers": layer_summaries,
        }

    # mode == "multi_layer": one R2010 DXF file with concentric CAD layers (L1_CUT / L1_MARK / L1_DIM ...)
    out_path = _normalize_output_path(output_path)

    validated_polys = [_validate_polyline_mm(layer["polyline_mm"]) for layer in layers]
    all_extent_polys = list(validated_polys)
    for layer in layers:
        for sb in layer.get("support_blocks") or []:
            if isinstance(sb, Mapping):
                all_extent_polys.append(support_block_to_polyline_mm(sb))
        for npz in layer.get("no_pressure_zones_applied") or []:
            if isinstance(npz, Mapping):
                try:
                    all_extent_polys.append(no_pressure_zone_to_polyline_mm(npz))
                except (TypeError, ValueError):
                    pass
    union_min_x = min(float(np.min(p[:, 0])) for p in all_extent_polys)
    union_max_x = max(float(np.max(p[:, 0])) for p in all_extent_polys)
    union_min_y = min(float(np.min(p[:, 1])) for p in all_extent_polys)
    union_max_y = max(float(np.max(p[:, 1])) for p in all_extent_polys)
    union_w = union_max_x - union_min_x
    union_h = union_max_y - union_min_y
    if union_w <= 1e-6 or union_h <= 1e-6:
        raise ValueError("Layered contour bounding box must have positive width and height in mm.")

    doc = _init_mm_dxf_document(safe_project)
    doc.header.custom_vars.append("PACKSTUDIO_PROJECT", safe_project)
    doc.header.custom_vars.append("PACKSTUDIO_TASK_CODE", safe_task)
    doc.header.custom_vars.append("PACKSTUDIO_EXPORTED_AT", safe_exported_at)
    doc.header.custom_vars.append("PACKSTUDIO_EXPORT_MODE", "multi_layer")
    doc.header.custom_vars.append("PACKSTUDIO_LAYER_COUNT", str(layer_count))
    doc.header.custom_vars.append("PACKSTUDIO_ARTIFACT_HEIGHT_MM", f"{height_mm:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_SHEET_THICKNESS_MM", f"{thickness_mm:.2f} mm")
    doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_NAME", safe_material)
    doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_STATUS", mat_status_label)
    if is_unfinalized:
        doc.header.custom_vars.append("PACKSTUDIO_MATERIAL_UNFINALIZED", MATERIAL_UNFINALIZED_TAG)
    doc.header.custom_vars.append("PACKSTUDIO_UNIT", "mm")

    doc.layers.add("MARK", color=5, linetype="Continuous", lineweight=18)
    msp = doc.modelspace()

    max_side = max(union_w, union_h)
    min_side = min(union_w, union_h)
    cross_arm = max(3.0, min(15.0, min_side * 0.08))
    task_text_h = max(2.2, min(7.5, max_side * 0.028))
    info_text_h = max(2.0, min(5.0, max_side * 0.022))
    dim_txt = max(2.4, min(7.5, max_side * 0.028))
    dim_base_offset = max(8.0, dim_txt * 3.0)
    dim_step = max(6.0, dim_txt * 2.4)

    dxf_layer_names: list[str] = ["MARK"]
    layer_summaries = []
    total_raw = 0
    total_dec = 0
    total_supports = 0
    worst_chord_err = 0.0
    worst_bbox_err = 0.0
    # Collect unique no-pressure zones across layers with their effective layer codes
    multi_np_zones: dict[str, tuple[Mapping[str, Any], list[str]]] = {}

    for idx, (layer, raw_pts_img) in enumerate(zip(layers, validated_polys), start=1):
        layer_idx = int(layer.get("layer_index", idx))
        layer_code = _sanitize_dxf_text(layer.get("layer_code") or f"L{layer_idx}", fallback=f"L{layer_idx}")
        z_start = float(layer.get("z_start_mm", (layer_idx - 1) * thickness_mm))
        z_end = float(layer.get("z_end_mm", layer_idx * thickness_mm))
        t_mm = float(layer.get("thickness_mm", thickness_mm))
        scale_r = float(layer.get("scale_ratio", 1.0))
        off_mm = float(layer.get("offset_mm", 0.0))

        cut_layer = f"{layer_code}_CUT"
        mark_layer = f"{layer_code}_MARK"
        dim_layer = f"{layer_code}_DIM"
        cut_color = _MULTI_LAYER_CUT_COLORS[(idx - 1) % len(_MULTI_LAYER_CUT_COLORS)]

        doc.layers.add(cut_layer, color=cut_color, linetype="Continuous", lineweight=25)
        doc.layers.add(mark_layer, color=5, linetype="Continuous", lineweight=18)
        doc.layers.add(dim_layer, color=3, linetype="Continuous", lineweight=18)
        dxf_layer_names.extend([cut_layer, mark_layer, dim_layer])

        cad_raw = _to_cad_coords(raw_pts_img, origin_min_x=union_min_x, origin_max_y=union_max_y)
        dec_pts, raw_v, dec_v, max_chord_err, bbox_err = decimate_closed_polyline_mm(
            cad_raw, chord_tolerance_mm=chord_tol_val
        )

        min_x = float(np.min(dec_pts[:, 0]))
        max_x = float(np.max(dec_pts[:, 0]))
        min_y = float(np.min(dec_pts[:, 1]))
        max_y = float(np.max(dec_pts[:, 1]))
        w_mm = max_x - min_x
        h_mm = max_y - min_y
        cx = 0.5 * (min_x + max_x)
        cy = 0.5 * (min_y + max_y)
        area_mm2, perimeter_mm = _polygon_area_and_perimeter(dec_pts)

        # Layer CUT closed polyline
        cut_points = [(float(p[0]), float(p[1])) for p in dec_pts]
        cut_poly = msp.add_lwpolyline(
            cut_points,
            close=True,
            dxfattribs={"layer": cut_layer},
        )
        if not cut_poly.closed:
            cut_poly.close(True)

        # Support blocks for this layer -> exported onto SUPPORT CAD layer
        layer_support_count = _add_support_blocks_to_dxf(
            doc=doc,
            msp=msp,
            support_blocks=layer.get("support_blocks"),
            origin_min_x=union_min_x,
            origin_max_y=union_max_y,
            shift_x=0.0,
            shift_y=0.0,
            chord_tolerance_mm=chord_tol_val,
            support_layer=SUPPORT_DXF_LAYER,
            mark_layer=mark_layer,
            layer_code_prefix=f"{layer_code}-",
            label_height=max(2.0, min(5.0, info_text_h)),
        )
        if layer_support_count > 0 and SUPPORT_DXF_LAYER not in dxf_layer_names:
            dxf_layer_names.append(SUPPORT_DXF_LAYER)
        total_supports += layer_support_count

        layer_np_zones = [
            z
            for z in (layer.get("no_pressure_zones_applied") or [])
            if isinstance(z, Mapping)
        ]
        for z_rec in layer_np_zones:
            zid = str(z_rec.get("zone_id") or z_rec.get("id") or z_rec.get("zone_name") or "npz")
            if zid not in multi_np_zones:
                multi_np_zones[zid] = (z_rec, [layer_code])
            elif layer_code not in multi_np_zones[zid][1]:
                multi_np_zones[zid][1].append(layer_code)

        # Layer MARK crosshair + layer number tag (staggered vertically so all layers stay legible)
        msp.add_line(
            (round(cx - cross_arm, 4), round(cy, 4)),
            (round(cx + cross_arm, 4), round(cy, 4)),
            dxfattribs={"layer": mark_layer},
        )
        msp.add_line(
            (round(cx, 4), round(cy - cross_arm, 4)),
            (round(cx, 4), round(cy + cross_arm, 4)),
            dxfattribs={"layer": mark_layer},
        )

        label_y = cy + cross_arm + task_text_h * 0.5 + (idx - 1) * (task_text_h * 1.45)
        unfinalized_tag = f" 【{MATERIAL_UNFINALIZED_TAG}】" if is_unfinalized else ""
        mark_lbl = msp.add_text(
            f"{layer_code} ({layer_idx}/{layer_count}) | +{off_mm:.1f}mm | {scale_r * 100.0:.0f}%{unfinalized_tag}",
            height=round(task_text_h, 3),
            dxfattribs={"layer": mark_layer},
        )
        mark_lbl.set_placement(
            (round(cx, 4), round(label_y, 4)),
            align=TextEntityAlignment.BOTTOM_CENTER,
        )

        # Layer-specific metadata line below contour
        layer_meta_y = -max(7.0, info_text_h * 2.4) - (idx + 3) * (info_text_h * 1.65)
        layer_meta = (
            f"{layer_code} | Z:{z_start:.1f}-{z_end:.1f}mm (T:{t_mm:.1f}mm) | "
            f"Scale:{scale_r * 100.0:.1f}% | Offset:+{off_mm:.2f}mm | "
            f"Size:{w_mm:.2f}x{h_mm:.2f}mm | V:{raw_v}->{dec_v}"
        )
        if is_unfinalized:
            layer_meta += f" | [{MATERIAL_UNFINALIZED_TAG}]"
        meta_txt = msp.add_text(
            layer_meta,
            height=round(info_text_h, 3),
            dxfattribs={"layer": mark_layer},
        )
        meta_txt.set_placement((0.0, round(layer_meta_y, 4)), align=TextEntityAlignment.TOP_LEFT)

        # Layer DIM bbox & rendered linear dimensions (staggered outward per layer index)
        _add_bbox_and_dimensions(
            doc=doc,
            msp=msp,
            dim_layer=dim_layer,
            min_x=min_x,
            min_y=min_y,
            max_x=max_x,
            max_y=max_y,
            dim_txt=dim_txt,
            dim_offset=dim_base_offset + (idx - 1) * dim_step,
        )

        total_raw += raw_v
        total_dec += dec_v
        worst_chord_err = max(worst_chord_err, max_chord_err)
        worst_bbox_err = max(worst_bbox_err, bbox_err)

        layer_summaries.append(
            {
                "layer_index": layer_idx,
                "layer_code": layer_code,
                "cut_layer": cut_layer,
                "mark_layer": mark_layer,
                "dim_layer": dim_layer,
                "support_layer": SUPPORT_DXF_LAYER if layer_support_count > 0 else None,
                "support_block_count": int(layer_support_count),
                "no_pressure_zone_layer": (
                    NO_PRESSURE_ZONE_DXF_LAYER if len(layer_np_zones) > 0 else None
                ),
                "no_pressure_zone_count": int(len(layer_np_zones)),
                "file_path": str(out_path.resolve()),
                "z_start_mm": round(z_start, 4),
                "z_end_mm": round(z_end, 4),
                "thickness_mm": round(t_mm, 4),
                "scale_ratio": round(scale_r, 4),
                "offset_mm": round(off_mm, 4),
                "bbox_mm": {
                    "min_x_mm": round(min_x, 4),
                    "min_y_mm": round(min_y, 4),
                    "max_x_mm": round(max_x, 4),
                    "max_y_mm": round(max_y, 4),
                    "width_mm": round(w_mm, 4),
                    "height_mm": round(h_mm, 4),
                },
                "area_mm2": round(area_mm2, 3),
                "perimeter_mm": round(perimeter_mm, 3),
                "raw_vertex_count": int(raw_v),
                "decimated_vertex_count": int(dec_v),
                "max_chord_error_mm": round(max_chord_err, 4),
                "bbox_error_mm": round(bbox_err, 4),
                "is_closed": bool(cut_poly.closed),
            }
        )

    # Write deduplicated NO_PRESSURE_ZONE boundaries + effective layer labels onto dedicated CAD layer
    total_np_zones = 0
    for z_rec, eff_codes in multi_np_zones.values():
        added = _add_no_pressure_zones_to_dxf(
            doc=doc,
            msp=msp,
            no_pressure_zones=[z_rec],
            origin_min_x=union_min_x,
            origin_max_y=union_max_y,
            shift_x=0.0,
            shift_y=0.0,
            chord_tolerance_mm=chord_tol_val,
            zone_layer=NO_PRESSURE_ZONE_DXF_LAYER,
            layer_code_tag=",".join(eff_codes),
            label_height=max(2.0, min(5.0, info_text_h)),
        )
        total_np_zones += added
    if total_np_zones > 0:
        if NO_PRESSURE_ZONE_DXF_LAYER not in dxf_layer_names:
            dxf_layer_names.append(NO_PRESSURE_ZONE_DXF_LAYER)
        doc.header.custom_vars.append("PACKSTUDIO_NO_PRESSURE_ZONE_COUNT", str(total_np_zones))

    # Global MARK summary block below union contour
    if total_supports > 0:
        doc.header.custom_vars.append("PACKSTUDIO_SUPPORT_BLOCK_COUNT", str(total_supports))
    doc.header.custom_vars.append(
        "PACKSTUDIO_DECIMATION_TOTAL",
        f"{total_raw}->{total_dec} (chord<={chord_tol_val:.2f}mm, max_err={worst_chord_err:.4f}mm)",
    )
    line_step = info_text_h * 1.65
    info_top_y = -max(7.0, info_text_h * 2.4)
    header_lines: list[str] = []
    if is_unfinalized:
        header_lines.append(f"WARNING: 【{MATERIAL_UNFINALIZED_TAG}】 Material: {safe_material} [{MATERIAL_UNFINALIZED_TAG}]")
    else:
        header_lines.append(f"Material: {safe_material} [{mat_status_label}]")
    header_lines.extend(
        [
            f"Project: {safe_project} | Task: {safe_task} | Layers: {layer_count} (H:{height_mm:.1f}mm / T:{thickness_mm:.1f}mm)",
            f"Decimation: {total_raw} -> {total_dec} vertices (chord <= {chord_tol_val:.2f} mm, max {worst_chord_err:.4f} mm)",
            f"Exported: {safe_exported_at} | Unit: mm | Mode: multi_layer",
        ]
    )
    if total_np_zones > 0:
        header_lines.append(
            f"No-Pressure Zones: {total_np_zones} (Layer: {NO_PRESSURE_ZONE_DXF_LAYER}, avoidance applied)"
        )
    for idx, text_line in enumerate(header_lines):
        txt = msp.add_text(
            text_line,
            height=round(info_text_h, 3),
            dxfattribs={"layer": "MARK"},
        )
        txt.set_placement((0.0, round(info_top_y - idx * line_step, 4)), align=TextEntityAlignment.TOP_LEFT)

    zoom.extents(msp)
    doc.saveas(str(out_path))

    resolved = str(out_path.resolve())
    return {
        "export_mode": "multi_layer",
        "unit": "mm",
        "dxf_version": doc.dxfversion,
        "primary_path": resolved,
        "output_files": [resolved],
        "dxf_layers": dxf_layer_names,
        "project_name": safe_project,
        "task_code": safe_task,
        "exported_at": safe_exported_at,
        "artifact_height_mm": round(height_mm, 4),
        "sheet_thickness_mm": round(thickness_mm, 4),
        "layer_count": layer_count,
        "material_name": safe_material,
        "material_status": str(material_status).strip(),
        "material_unfinalized": bool(is_unfinalized),
        "chord_tolerance_mm": round(chord_tol_val, 4),
        "total_raw_vertex_count": int(total_raw),
        "total_decimated_vertex_count": int(total_dec),
        "total_support_block_count": int(total_supports),
        "total_no_pressure_zone_count": int(total_np_zones),
        "max_chord_error_mm": round(worst_chord_err, 4),
        "max_bbox_error_mm": round(worst_bbox_err, 4),
        "layers": layer_summaries,
    }
