"""Conservative non-destructive 3D scan mesh inspection & repair (strictly in mm).

Technology stack locked per docs/mesh-repair-spike.md:
- trimesh (MIT) + networkx (BSD-3-Clause) for mesh cleanup, connected component
  splitting, winding coherence, and boundary graph partitioning.
- Pure-NumPy Liepa (2003) minimum-area dynamic programming (DP) for simple
  closed boundary loop triangulation.

Design guarantees:
- Original scan files are NEVER modified or overwritten.
- All geometric quantities (bounding boxes, distances, diameters, areas, volumes)
  are strictly in millimetres (mm / mm² / mm³).
- Floating fragment removal only removes small-volume clusters that are clearly
  detached from the main body; separate artifact parts (e.g. jar lids / bases)
  are protected and explicitly listed in the component report.
- Open vessel mouths (e.g. bowl rims / wide bottle necks) are protected and NOT
  filled by default unless ``fill_open_mouth=True`` is explicitly enabled.
- Over-threshold or non-simple (pinched / figure-8 / non-manifold) boundary loops
  are skipped with explicit reasons and never force-filled with bad faces.
"""

from __future__ import annotations

import base64
import math
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping

import networkx as nx
import numpy as np
import trimesh

from .scan_model import (
    DEFAULT_MAX_PREVIEW_TRIANGLES,
    ScanModelError,
    _compute_bbox_mm,
    _round_mm,
    _weld_triangle_soup,
    _write_binary_stl,
    parse_scan_mesh_file,
)

# Default conservative repair parameters (mm)
DEFAULT_MAX_HOLE_EDGES = 256
MIN_HOLE_EDGES_LIMIT = 8
MAX_HOLE_EDGES_LIMIT = 512
DEFAULT_MAX_HOLE_DIAMETER_RATIO = 0.85

# Floating fragment criteria (small & detached from main body -> protect separate parts like lids)
FRAGMENT_MAX_FACE_RATIO = 0.02
FRAGMENT_MAX_SURFACE_AREA_RATIO = 0.015
FRAGMENT_MAX_BBOX_VOLUME_RATIO = 0.005
FRAGMENT_MAX_DIM_ABS_MM = 25.0
FRAGMENT_MAX_DIM_REL_RATIO = 0.20
DEFAULT_MIN_FRAGMENT_DISTANCE_MM = 5.0

# Open mouth detection criteria
OPEN_MOUTH_TOP_Z_BAND_RATIO = 0.12
OPEN_MOUTH_MIN_NORMAL_Z = 0.72
OPEN_MOUTH_MIN_XY_DIAMETER_RATIO = 0.30

AREA_EPS_MM2 = 1e-6
DEGEN_HEIGHT_MM = 1e-4
WELD_QUANT_MM = 1e-4


def normalize_repair_options(raw: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize mesh repair options with conservative defaults."""
    opts = raw or {}
    max_edges_raw = opts.get("max_hole_edges", DEFAULT_MAX_HOLE_EDGES)
    try:
        max_hole_edges = int(max_edges_raw)
    except (TypeError, ValueError):
        max_hole_edges = DEFAULT_MAX_HOLE_EDGES
    max_hole_edges = max(MIN_HOLE_EDGES_LIMIT, min(MAX_HOLE_EDGES_LIMIT, max_hole_edges))

    min_frag_dist_raw = opts.get("min_fragment_distance_mm", DEFAULT_MIN_FRAGMENT_DISTANCE_MM)
    try:
        min_frag_dist = float(min_frag_dist_raw)
    except (TypeError, ValueError):
        min_frag_dist = DEFAULT_MIN_FRAGMENT_DISTANCE_MM
    if not math.isfinite(min_frag_dist) or min_frag_dist < 0.0:
        min_frag_dist = DEFAULT_MIN_FRAGMENT_DISTANCE_MM

    max_diam_ratio_raw = opts.get("max_hole_diameter_ratio", DEFAULT_MAX_HOLE_DIAMETER_RATIO)
    try:
        max_diam_ratio = float(max_diam_ratio_raw)
    except (TypeError, ValueError):
        max_diam_ratio = DEFAULT_MAX_HOLE_DIAMETER_RATIO
    if not math.isfinite(max_diam_ratio) or max_diam_ratio <= 0.05 or max_diam_ratio > 2.0:
        max_diam_ratio = DEFAULT_MAX_HOLE_DIAMETER_RATIO

    return {
        "remove_duplicates_and_degenerates": bool(
            opts.get("remove_duplicates_and_degenerates", True)
        ),
        "remove_floating_fragments": bool(opts.get("remove_floating_fragments", True)),
        "fix_normals": bool(opts.get("fix_normals", True)),
        "fill_holes": bool(opts.get("fill_holes", True)),
        "fill_open_mouth": bool(opts.get("fill_open_mouth", False)),
        "max_hole_edges": max_hole_edges,
        "min_fragment_distance_mm": round(min_frag_dist, 3),
        "max_hole_diameter_ratio": round(max_diam_ratio, 4),
    }


def _weld_vertices_f64(
    vertices: np.ndarray, faces: np.ndarray, quant_mm: float = WELD_QUANT_MM
) -> tuple[np.ndarray, np.ndarray]:
    """Weld indexed mesh vertices within quant_mm (float64) for canonical topology checks."""
    if faces.size == 0 or vertices.size == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    tris = np.asarray(vertices, dtype=np.float64)[np.asarray(faces, dtype=np.int64)]
    flat = np.ascontiguousarray(tris.reshape(-1, 3), dtype=np.float64)
    quant = np.round(flat / quant_mm).astype(np.int64)
    quant_view = np.ascontiguousarray(quant).view(
        np.dtype([("x", np.int64), ("y", np.int64), ("z", np.int64)])
    ).ravel()
    _, first_idx, inverse = np.unique(quant_view, return_index=True, return_inverse=True)
    order = np.argsort(first_idx)
    remap = np.empty_like(order)
    remap[order] = np.arange(order.shape[0], dtype=order.dtype)
    welded_v = flat[first_idx[order]]
    welded_f = remap[inverse].astype(np.int64).reshape(-1, 3)
    return welded_v, welded_f


def _face_areas_and_heights(vertices: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    if faces.shape[0] == 0:
        empty = np.zeros((0,), dtype=np.float64)
        return empty, empty
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    e0 = v1 - v0
    e1 = v2 - v1
    e2 = v0 - v2
    areas = 0.5 * np.linalg.norm(np.cross(e0, v2 - v0), axis=1)
    max_edge = np.maximum(
        np.maximum(np.linalg.norm(e0, axis=1), np.linalg.norm(e1, axis=1)),
        np.linalg.norm(e2, axis=1),
    )
    safe_edge = np.where(max_edge > 1e-12, max_edge, 1.0)
    heights = np.where(max_edge > 1e-12, (2.0 * areas) / safe_edge, 0.0)
    return areas, heights


def _face_areas(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    areas, _ = _face_areas_and_heights(vertices, faces)
    return areas


def _signed_volume(vertices: np.ndarray, faces: np.ndarray) -> float:
    if faces.shape[0] == 0:
        return 0.0
    v0 = vertices[faces[:, 0]]
    v1 = vertices[faces[:, 1]]
    v2 = vertices[faces[:, 2]]
    return float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)


def _count_connected_components_nx(num_vertices: int, faces: np.ndarray) -> int:
    if faces.shape[0] == 0:
        return 0
    g = nx.Graph()
    edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    g.add_edges_from(edges.tolist())
    return int(nx.number_connected_components(g))


def compute_mesh_metrics(vertices: np.ndarray, faces: np.ndarray) -> dict[str, Any]:
    """Compute neutral topology & geometry metrics (all lengths in mm)."""
    verts_in = np.asarray(vertices, dtype=np.float64)
    faces_in = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
    raw_v = int(verts_in.shape[0])
    raw_f = int(faces_in.shape[0])

    if raw_v == 0 or raw_f == 0:
        raise ScanModelError("EMPTY_MESH", "模型不包含有效三维三角面片。")

    areas, heights = _face_areas_and_heights(verts_in, faces_in)
    idx_degen = (
        (faces_in[:, 0] == faces_in[:, 1])
        | (faces_in[:, 1] == faces_in[:, 2])
        | (faces_in[:, 2] == faces_in[:, 0])
    )
    degenerate_faces = int(
        np.sum(idx_degen | (areas <= AREA_EPS_MM2) | (heights <= DEGEN_HEIGHT_MM))
    )
    surface_area_mm2 = float(np.sum(areas[~idx_degen]))

    # Canonical welded topology evaluation
    verts_w, faces_w = _weld_vertices_f64(verts_in, faces_in, quant_mm=WELD_QUANT_MM)

    sorted_tri = np.sort(faces_w, axis=1)
    tri_view = np.ascontiguousarray(sorted_tri).view(
        np.dtype([("a", np.int64), ("b", np.int64), ("c", np.int64)])
    ).ravel()
    _, tri_counts = np.unique(tri_view, return_counts=True)
    duplicate_faces = int(np.sum(tri_counts[tri_counts > 1] - 1))

    valid_mask = (
        (faces_w[:, 0] != faces_w[:, 1])
        & (faces_w[:, 1] != faces_w[:, 2])
        & (faces_w[:, 2] != faces_w[:, 0])
    )
    wf = faces_w[valid_mask]

    if wf.shape[0] > 0:
        dir_edges = np.vstack([wf[:, [0, 1]], wf[:, [1, 2]], wf[:, [2, 0]]])
        undir_edges = np.sort(dir_edges, axis=1)
        undir_view = np.ascontiguousarray(undir_edges).view(
            np.dtype([("u", np.int64), ("v", np.int64)])
        ).ravel()
        _, u_counts = np.unique(undir_view, return_counts=True)
        boundary_edges = int(np.sum(u_counts == 1))
        non_manifold_edges = int(np.sum(u_counts > 2))

        dir_view = np.ascontiguousarray(dir_edges).view(
            np.dtype([("u", np.int64), ("v", np.int64)])
        ).ravel()
        _, d_counts = np.unique(dir_view, return_counts=True)
        inconsistent_half_edges = int(np.sum(d_counts > 1))
        components = _count_connected_components_nx(verts_w.shape[0], wf)
        signed_vol = _signed_volume(verts_w, wf)
    else:
        boundary_edges = 0
        non_manifold_edges = 0
        inconsistent_half_edges = 0
        components = 0
        signed_vol = 0.0

    is_edge_manifold = non_manifold_edges == 0
    winding_consistent = (inconsistent_half_edges == 0) and is_edge_manifold
    is_watertight = (
        boundary_edges == 0
        and non_manifold_edges == 0
        and duplicate_faces == 0
        and degenerate_faces == 0
        and wf.shape[0] >= 4
    )
    outward_normals_ok = winding_consistent and (signed_vol > 0.0 if is_watertight else True)

    used_verts = verts_in[np.unique(faces_in.ravel())]
    bbox_mm = _compute_bbox_mm(used_verts)

    return {
        "vertex_count": raw_v,
        "welded_vertex_count": int(verts_w.shape[0]),
        "face_count": raw_f,
        "bbox_mm": bbox_mm,
        "is_watertight": bool(is_watertight),
        "boundary_edges": boundary_edges,
        "non_manifold_edges": non_manifold_edges,
        "is_edge_manifold": bool(is_edge_manifold),
        "connected_components": components,
        "duplicate_faces": duplicate_faces,
        "degenerate_faces": degenerate_faces,
        "inconsistent_half_edges": inconsistent_half_edges,
        "winding_consistent": bool(winding_consistent),
        "outward_normals_ok": bool(outward_normals_ok),
        "signed_volume_mm3": round(signed_vol, 2),
        "surface_area_mm2": round(surface_area_mm2, 2),
    }


def _min_vertex_distance_mm(
    verts_a: np.ndarray, verts_b: np.ndarray, max_samples_b: int = 400
) -> float:
    """Compute minimum Euclidean distance (mm) between two vertex clouds."""
    if verts_a.shape[0] == 0 or verts_b.shape[0] == 0:
        return 0.0
    a = verts_a
    b = verts_b
    if a.shape[0] > 8000:
        step = max(1, int(math.ceil(a.shape[0] / 8000.0)))
        a = a[::step]
    if b.shape[0] > max_samples_b:
        step = max(1, int(math.ceil(b.shape[0] / float(max_samples_b))))
        b = b[::step]

    best_sq = float("inf")
    chunk = 64
    for i in range(0, b.shape[0], chunk):
        sub = b[i : i + chunk]  # (k, 3)
        diff = a[:, None, :] - sub[None, :, :]  # (N, k, 3)
        sq = np.einsum("ijk,ijk->ij", diff, diff)
        cur_min = float(np.min(sq))
        if cur_min < best_sq:
            best_sq = cur_min
    return math.sqrt(max(0.0, best_sq))


def _aabb_gap_mm(bbox_a: Mapping[str, float], bbox_b: Mapping[str, float]) -> float:
    dx = max(0.0, bbox_a["min_x_mm"] - bbox_b["max_x_mm"], bbox_b["min_x_mm"] - bbox_a["max_x_mm"])
    dy = max(0.0, bbox_a["min_y_mm"] - bbox_b["max_y_mm"], bbox_b["min_y_mm"] - bbox_a["max_y_mm"])
    dz = max(0.0, bbox_a["min_z_mm"] - bbox_b["max_z_mm"], bbox_b["min_z_mm"] - bbox_a["max_z_mm"])
    return math.sqrt(dx * dx + dy * dy + dz * dz)


def _clean_duplicates_and_degenerates(
    vertices: np.ndarray, faces: np.ndarray
) -> tuple[trimesh.Trimesh, int, int]:
    """Weld close vertices (1e-4 mm), remove degenerate faces, then remove duplicate faces."""
    verts_w, faces_w = _weld_vertices_f64(vertices, faces, quant_mm=WELD_QUANT_MM)
    initial_f = int(faces_w.shape[0])

    # 1. Remove degenerate faces (repeated indices, near-zero area, or collinear sliver height <= 1e-4 mm)
    idx_ok = (
        (faces_w[:, 0] != faces_w[:, 1])
        & (faces_w[:, 1] != faces_w[:, 2])
        & (faces_w[:, 2] != faces_w[:, 0])
    )
    areas, heights = _face_areas_and_heights(verts_w, faces_w)
    non_degen_mask = idx_ok & (areas > AREA_EPS_MM2) & (heights > DEGEN_HEIGHT_MM)
    removed_degen = int(initial_f - int(np.sum(non_degen_mask)))
    faces_clean = faces_w[non_degen_mask]

    if faces_clean.shape[0] == 0:
        raise ScanModelError("EMPTY_MESH", "清理无效面片后模型无剩余有效三角面。")

    # 2. Remove duplicate faces (both same-winding and opposite-winding identical vertex triples)
    sorted_tri = np.sort(faces_clean, axis=1)
    tri_view = np.ascontiguousarray(sorted_tri).view(
        np.dtype([("a", np.int64), ("b", np.int64), ("c", np.int64)])
    ).ravel()
    _, unique_idx = np.unique(tri_view, return_index=True)
    unique_idx_sorted = np.sort(unique_idx)
    removed_dup = int(faces_clean.shape[0] - unique_idx_sorted.shape[0])
    faces_clean = faces_clean[unique_idx_sorted]

    mesh = trimesh.Trimesh(vertices=verts_w, faces=faces_clean, process=False)
    mesh.remove_unreferenced_vertices()
    return mesh, removed_dup, removed_degen


def _classify_components(
    mesh: trimesh.Trimesh,
    min_fragment_distance_mm: float = DEFAULT_MIN_FRAGMENT_DISTANCE_MM,
    enable_removal: bool = True,
) -> tuple[list[trimesh.Trimesh], list[trimesh.Trimesh], list[dict[str, Any]]]:
    """Split mesh into connected components and classify main / protected parts / floating fragments.

    Only small-volume AND detached floating clusters (distance >= min_fragment_distance_mm)
    are marked for removal. Larger separate parts (e.g. jar lids, bases) or pieces close to
    the main body are explicitly protected and listed in the report.
    """
    parts = mesh.split(only_watertight=False, repair=False)
    if not parts:
        return [mesh], [], []

    # Sort descending by surface area (primary) and face count (tiebreaker) so main body is index 0
    parts_meta: list[tuple[trimesh.Trimesh, dict[str, Any]]] = []
    total_faces = 0
    for part in parts:
        v = np.asarray(part.vertices, dtype=np.float64)
        f = np.asarray(part.faces, dtype=np.int64)
        if f.shape[0] == 0:
            continue
        bb = _compute_bbox_mm(v)
        area = float(np.sum(_face_areas(v, f)))
        bbox_vol = max(
            0.0,
            float(bb["length_x_mm"]) * float(bb["width_y_mm"]) * float(bb["height_z_mm"]),
        )
        max_dim = max(float(bb["length_x_mm"]), float(bb["width_y_mm"]), float(bb["height_z_mm"]))
        vol_abs = abs(_signed_volume(v, f)) if part.is_watertight else 0.0
        total_faces += int(f.shape[0])
        parts_meta.append(
            (
                part,
                {
                    "vertex_count": int(v.shape[0]),
                    "face_count": int(f.shape[0]),
                    "bbox_mm": bb,
                    "bbox_max_dim_mm": _round_mm(max_dim),
                    "bbox_volume_mm3": round(bbox_vol, 2),
                    "surface_area_mm2": round(area, 2),
                    "volume_mm3": round(vol_abs, 2),
                },
            )
        )

    parts_meta.sort(
        key=lambda item: (item[1]["surface_area_mm2"], item[1]["face_count"]), reverse=True
    )

    main_part, main_info = parts_meta[0]
    main_verts = np.asarray(main_part.vertices, dtype=np.float64)
    main_area = max(float(main_info["surface_area_mm2"]), 1e-6)
    main_bbox_vol = max(float(main_info["bbox_volume_mm3"]), 1e-6)
    main_max_dim = max(float(main_info["bbox_max_dim_mm"]), 1e-6)
    max_frag_dim_mm = min(FRAGMENT_MAX_DIM_ABS_MM, FRAGMENT_MAX_DIM_REL_RATIO * main_max_dim)

    kept_parts: list[trimesh.Trimesh] = []
    removed_parts: list[trimesh.Trimesh] = []
    report: list[dict[str, Any]] = []

    for idx, (part, info) in enumerate(parts_meta):
        face_ratio = info["face_count"] / max(total_faces, 1)
        area_ratio = info["surface_area_mm2"] / main_area
        bbox_vol_ratio = info["bbox_volume_mm3"] / main_bbox_vol

        if idx == 0:
            kept_parts.append(part)
            report.append(
                {
                    "index": 1,
                    "role": "main",
                    "action": "kept",
                    "reason_code": "MAIN_BODY",
                    "reason": "主体器物",
                    "distance_to_main_mm": 0.0,
                    "face_ratio": round(face_ratio, 5),
                    "surface_area_ratio": round(area_ratio, 5),
                    **info,
                }
            )
            continue

        part_verts = np.asarray(part.vertices, dtype=np.float64)
        aabb_gap = _aabb_gap_mm(main_info["bbox_mm"], info["bbox_mm"])
        # Exact vertex-to-vertex min distance (always >= aabb_gap)
        dist_mm = _min_vertex_distance_mm(main_verts, part_verts)
        dist_mm = max(dist_mm, aabb_gap)

        is_small = (
            face_ratio < FRAGMENT_MAX_FACE_RATIO
            and area_ratio < FRAGMENT_MAX_SURFACE_AREA_RATIO
            and bbox_vol_ratio < FRAGMENT_MAX_BBOX_VOLUME_RATIO
            and info["bbox_max_dim_mm"] < max_frag_dim_mm
        )
        is_detached = dist_mm >= min_fragment_distance_mm

        if is_small and is_detached:
            if enable_removal:
                removed_parts.append(part)
                report.append(
                    {
                        "index": idx + 1,
                        "role": "removed_fragment",
                        "action": "removed",
                        "reason_code": "FLOATING_FRAGMENT_REMOVED",
                        "reason": f"浮空小碎片（最大边 {info['bbox_max_dim_mm']:.1f} mm，距主体 {dist_mm:.1f} mm），已清理",
                        "distance_to_main_mm": _round_mm(dist_mm),
                        "face_ratio": round(face_ratio, 5),
                        "surface_area_ratio": round(area_ratio, 5),
                        **info,
                    }
                )
            else:
                kept_parts.append(part)
                report.append(
                    {
                        "index": idx + 1,
                        "role": "removed_fragment",
                        "action": "kept",
                        "reason_code": "FRAGMENT_REMOVAL_DISABLED",
                        "reason": f"检测到浮空碎片（距主体 {dist_mm:.1f} mm），未开启碎片清理已保留",
                        "distance_to_main_mm": _round_mm(dist_mm),
                        "face_ratio": round(face_ratio, 5),
                        "surface_area_ratio": round(area_ratio, 5),
                        **info,
                    }
                )
        elif not is_small:
            kept_parts.append(part)
            report.append(
                {
                    "index": idx + 1,
                    "role": "preserved_part",
                    "action": "kept",
                    "reason_code": "SEPARATE_PART_PROTECTED",
                    "reason": f"分体部件（最大边 {info['bbox_max_dim_mm']:.1f} mm，占表面积 {area_ratio * 100:.1f}%），已保护保留",
                    "distance_to_main_mm": _round_mm(dist_mm),
                    "face_ratio": round(face_ratio, 5),
                    "surface_area_ratio": round(area_ratio, 5),
                    **info,
                }
            )
        else:
            kept_parts.append(part)
            report.append(
                {
                    "index": idx + 1,
                    "role": "preserved_part",
                    "action": "kept",
                    "reason_code": "NEAR_BODY_PROTECTED",
                    "reason": f"靠近主体部件（距主体 {dist_mm:.1f} mm < {min_fragment_distance_mm:.1f} mm），已保护保留",
                    "distance_to_main_mm": _round_mm(dist_mm),
                    "face_ratio": round(face_ratio, 5),
                    "surface_area_ratio": round(area_ratio, 5),
                    **info,
                }
            )

    return kept_parts, removed_parts, report


def _analyze_boundary_loops(
    vertices: np.ndarray, faces: np.ndarray
) -> list[dict[str, Any]]:
    """Extract and classify all boundary edge components on a single mesh component.

    Distinguishes simple closed loops (safe for DP triangulation) from non-simple
    pinched / figure-8 / non-manifold boundaries (must be skipped, never force-filled).
    """
    if faces.shape[0] == 0:
        return []

    dir_edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    undir_edges = np.sort(dir_edges, axis=1)
    undir_view = np.ascontiguousarray(undir_edges).view(
        np.dtype([("u", np.int64), ("v", np.int64)])
    ).ravel()
    uniq_u, inv, counts = np.unique(undir_view, return_inverse=True, return_counts=True)

    # Vertices touching any non-manifold edge (>2 incident faces)
    nm_mask = counts > 2
    nm_vertices: set[int] = set()
    if np.any(nm_mask):
        nm_pairs = uniq_u[nm_mask]
        for pair in nm_pairs:
            nm_vertices.add(int(pair["u"]))
            nm_vertices.add(int(pair["v"]))

    # Boundary half-edges: undirected edges with incidence == 1.
    # Reversed direction (v -> u) traces the hole loop with winding matching the mesh!
    bnd_edge_mask = counts[inv] == 1
    if not np.any(bnd_edge_mask):
        return []

    bnd_dir = dir_edges[bnd_edge_mask]
    # Reversed half-edges for hole filling: (v -> u)
    out_adj: dict[int, list[int]] = defaultdict(list)
    in_deg: dict[int, int] = defaultdict(int)
    undir_graph = nx.Graph()

    for u, v in bnd_dir:
        iu, iv = int(u), int(v)
        out_adj[iv].append(iu)
        in_deg[iu] += 1
        undir_graph.add_edge(iv, iu)

    comp_bbox = _compute_bbox_mm(vertices)
    comp_min_z = comp_bbox["min_z_mm"]
    comp_max_z = comp_bbox["max_z_mm"]
    comp_h = max(comp_bbox["height_z_mm"], 1e-6)
    comp_xy_max = max(comp_bbox["length_x_mm"], comp_bbox["width_y_mm"], 1e-6)

    results: list[dict[str, Any]] = []

    for bnd_nodes in nx.connected_components(undir_graph):
        nodes_set = set(bnd_nodes)
        sub_edges = [
            (u, v) for u in nodes_set for v in out_adj.get(u, []) if v in nodes_set
        ]
        edge_count = len(sub_edges)
        touches_nm = any(n in nm_vertices for n in nodes_set)
        is_simple_cycle = (
            edge_count >= 3
            and not touches_nm
            and all(len(out_adj.get(n, [])) == 1 and in_deg.get(n, 0) == 1 for n in nodes_set)
        )

        pts_arr = vertices[np.asarray(sorted(nodes_set), dtype=np.int64)]
        z_min = float(np.min(pts_arr[:, 2]))
        z_max = float(np.max(pts_arr[:, 2]))
        z_mean = float(np.mean(pts_arr[:, 2]))
        centroid = np.mean(pts_arr, axis=0)

        # Estimate loop diameter (mm)
        if pts_arr.shape[0] <= 512:
            diff = pts_arr[:, None, :] - pts_arr[None, :, :]
            diameter_mm = float(np.max(np.linalg.norm(diff, axis=2)))
        else:
            lmin = np.min(pts_arr, axis=0)
            lmax = np.max(pts_arr, axis=0)
            diameter_mm = float(np.linalg.norm(lmax - lmin))

        # Location classification (bottom / top / side)
        if z_mean <= comp_min_z + 0.08 * comp_h and z_min <= comp_min_z + 0.04 * comp_h:
            location = "bottom"
        elif (
            z_mean >= comp_max_z - OPEN_MOUTH_TOP_Z_BAND_RATIO * comp_h
            and z_max >= comp_max_z - 0.05 * comp_h
        ):
            location = "top"
        else:
            location = "side"

        if not is_simple_cycle:
            results.append(
                {
                    "is_simple": False,
                    "loop": [],
                    "edge_count": edge_count,
                    "diameter_mm": _round_mm(diameter_mm),
                    "perimeter_mm": 0.0,
                    "centroid_mm": [_round_mm(c) for c in centroid],
                    "location": location,
                    "is_open_mouth": False,
                    "touches_non_manifold": touches_nm,
                }
            )
            continue

        # Trace exact ordered simple closed loop
        start = min(nodes_set)
        loop = [start]
        curr = out_adj[start][0]
        guard = 0
        while curr != start and guard <= edge_count + 2:
            guard += 1
            loop.append(curr)
            curr = out_adj[curr][0]

        if curr != start or len(loop) != edge_count:
            results.append(
                {
                    "is_simple": False,
                    "loop": [],
                    "edge_count": edge_count,
                    "diameter_mm": _round_mm(diameter_mm),
                    "perimeter_mm": 0.0,
                    "centroid_mm": [_round_mm(c) for c in centroid],
                    "location": location,
                    "is_open_mouth": False,
                    "touches_non_manifold": touches_nm,
                }
            )
            continue

        loop_pts = vertices[np.asarray(loop, dtype=np.int64)]
        next_pts = np.roll(loop_pts, -1, axis=0)
        perimeter_mm = float(np.sum(np.linalg.norm(next_pts - loop_pts, axis=1)))

        # Fit best plane normal via SVD to test horizontal rim orientation
        centered = loop_pts - np.mean(loop_pts, axis=0)
        normal_z_abs = 0.0
        if centered.shape[0] >= 3:
            try:
                _, _, vt = np.linalg.svd(centered, full_matrices=False)
                normal_z_abs = abs(float(vt[-1][2]))
            except np.linalg.LinAlgError:
                normal_z_abs = 0.0

        # Open mouth heuristic: top horizontal rim spanning a large share of XY width
        is_open_mouth = bool(
            location == "top"
            and normal_z_abs >= OPEN_MOUTH_MIN_NORMAL_Z
            and diameter_mm >= OPEN_MOUTH_MIN_XY_DIAMETER_RATIO * comp_xy_max
        )

        results.append(
            {
                "is_simple": True,
                "loop": loop,
                "edge_count": len(loop),
                "diameter_mm": _round_mm(diameter_mm),
                "perimeter_mm": _round_mm(perimeter_mm),
                "centroid_mm": [_round_mm(c) for c in centroid],
                "location": location,
                "is_open_mouth": is_open_mouth,
                "touches_non_manifold": False,
            }
        )

    # Deterministic ordering: bottom -> side -> top, largest edge_count first
    loc_order = {"bottom": 0, "side": 1, "top": 2}
    results.sort(key=lambda item: (loc_order.get(item["location"], 9), -item["edge_count"]))
    return results


def _triangulate_loop_min_area_dp(
    vertices: np.ndarray, loop: list[int]
) -> list[tuple[int, int, int]]:
    """Liepa (2003) / Barequet-Sharir O(n³) minimum-area 3D boundary loop triangulation (pure NumPy)."""
    n = len(loop)
    if n < 3:
        return []
    if n == 3:
        return [(loop[0], loop[1], loop[2])]

    pts = vertices[np.asarray(loop, dtype=np.int64)]
    weight = np.zeros((n, n), dtype=np.float64)
    split = np.full((n, n), -1, dtype=np.int32)

    for length in range(2, n):
        for i in range(0, n - length):
            j = i + length
            ks = np.arange(i + 1, j, dtype=np.int32)
            e1 = pts[ks] - pts[i]
            e2 = pts[j] - pts[i]
            cross = np.cross(e1, e2)
            areas = 0.5 * np.linalg.norm(cross, axis=1)
            # Heavily penalize collinear / near-zero-area slivers
            tri_cost = np.where(areas > 1e-6, areas, 1e12)
            costs = weight[i, ks] + weight[ks, j] + tri_cost
            best_rel = int(np.argmin(costs))
            weight[i, j] = float(costs[best_rel])
            split[i, j] = int(ks[best_rel])

    tris: list[tuple[int, int, int]] = []
    stack = [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        k = int(split[i, j])
        if k <= i or k >= j:
            continue
        tris.append((loop[i], loop[k], loop[j]))
        if k - i >= 2:
            stack.append((i, k))
        if j - k >= 2:
            stack.append((k, j))
    return tris


def _ensure_outward_orientation(comp: trimesh.Trimesh) -> bool:
    """Orient a coherent-winding component outward. Returns True if inverted."""
    verts = np.asarray(comp.vertices, dtype=np.float64)
    faces = np.asarray(comp.faces, dtype=np.int64)
    if faces.shape[0] == 0:
        return False

    # Check if closed (no boundary edges & no non-manifold edges)
    dir_edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    undir_edges = np.sort(dir_edges, axis=1)
    undir_view = np.ascontiguousarray(undir_edges).view(
        np.dtype([("u", np.int64), ("v", np.int64)])
    ).ravel()
    _, u_counts = np.unique(undir_view, return_counts=True)
    is_closed = int(np.sum(u_counts == 1)) == 0 and int(np.sum(u_counts > 2)) == 0

    if is_closed:
        if _signed_volume(verts, faces) < 0.0:
            comp.invert()
            return True
        return False

    # Open shell (e.g. open bowl with unprotected mouth):
    # orient outward relative to component vertex centroid using area-weighted normal dots
    v0 = verts[faces[:, 0]]
    v1 = verts[faces[:, 1]]
    v2 = verts[faces[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    centroids = (v0 + v1 + v2) / 3.0
    comp_center = np.mean(verts, axis=0)
    radial = centroids - comp_center[None, :]
    score = float(np.sum(np.einsum("ij,ij->i", radial, cross)))
    if score < 0.0:
        comp.invert()
        return True
    return False


def _encode_preview_with_offset(
    vertices_mm: np.ndarray,
    faces: np.ndarray,
    center_offset_mm: tuple[float, float, float],
    max_preview_triangles: int = DEFAULT_MAX_PREVIEW_TRIANGLES,
) -> dict[str, Any] | None:
    """Encode triangles into ScanPreviewMesh using an explicit shared center offset."""
    if faces.size == 0 or vertices_mm.size == 0:
        return None
    cx, cy, min_z = center_offset_mm
    shifted = vertices_mm.astype(np.float32, copy=True)
    shifted[:, 0] -= cx
    shifted[:, 1] -= cy
    shifted[:, 2] -= min_z

    face_count = int(faces.shape[0])
    is_decimated = False
    preview_faces = faces.astype(np.uint32, copy=False)
    if max_preview_triangles > 0 and face_count > max_preview_triangles:
        is_decimated = True
        step = max(1, int(math.ceil(face_count / float(max_preview_triangles))))
        sub_faces = preview_faces[::step]
        used_v, inverse = np.unique(sub_faces.ravel(), return_inverse=True)
        preview_verts = np.ascontiguousarray(shifted[used_v], dtype=np.float32)
        preview_faces = np.ascontiguousarray(inverse.astype(np.uint32).reshape(-1, 3))
    else:
        used_v, inverse = np.unique(preview_faces.ravel(), return_inverse=True)
        preview_verts = np.ascontiguousarray(shifted[used_v], dtype=np.float32)
        preview_faces = np.ascontiguousarray(inverse.astype(np.uint32).reshape(-1, 3))

    return {
        "vertices_f32_b64": base64.b64encode(preview_verts.astype("<f4", copy=False).tobytes()).decode("ascii"),
        "indices_u32_b64": base64.b64encode(preview_faces.astype("<u4", copy=False).tobytes()).decode("ascii"),
        "preview_vertex_count": int(preview_verts.shape[0]),
        "preview_triangle_count": int(preview_faces.shape[0]),
        "is_decimated": is_decimated,
        "center_offset_mm": [_round_mm(cx), _round_mm(cy), _round_mm(min_z)],
    }


def _center_offset_from_bbox(bbox_mm: Mapping[str, float]) -> tuple[float, float, float]:
    cx = 0.5 * (float(bbox_mm["min_x_mm"]) + float(bbox_mm["max_x_mm"]))
    cy = 0.5 * (float(bbox_mm["min_y_mm"]) + float(bbox_mm["max_y_mm"]))
    min_z = float(bbox_mm["min_z_mm"])
    return (cx, cy, min_z)


def _combine_meshes(
    meshes: list[trimesh.Trimesh],
) -> tuple[np.ndarray, np.ndarray]:
    if not meshes:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    v_blocks: list[np.ndarray] = []
    f_blocks: list[np.ndarray] = []
    offset = 0
    for m in meshes:
        v = np.asarray(m.vertices, dtype=np.float64)
        f = np.asarray(m.faces, dtype=np.int64)
        if f.shape[0] == 0:
            continue
        v_blocks.append(v)
        f_blocks.append(f + offset)
        offset += v.shape[0]
    if not f_blocks:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    return np.vstack(v_blocks), np.vstack(f_blocks)


def _location_label_zh(location: str) -> str:
    if location == "bottom":
        return "底面"
    if location == "top":
        return "顶面"
    return "侧面"


def _run_repair_core(
    file_path: str,
    scale_factor: float = 1.0,
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute the full conservative repair pipeline in memory without touching disk."""
    opts = normalize_repair_options(options)
    parsed = parse_scan_mesh_file(file_path, scale_factor=scale_factor)
    orig_verts = parsed["scaled_vertices"]
    orig_faces = parsed["faces"]

    before_metrics = compute_mesh_metrics(orig_verts, orig_faces)

    # Step 1: Duplicate & degenerate face cleanup
    removed_dup = 0
    removed_degen = 0
    if opts["remove_duplicates_and_degenerates"]:
        working_mesh, removed_dup, removed_degen = _clean_duplicates_and_degenerates(
            orig_verts, orig_faces
        )
    else:
        working_mesh = trimesh.Trimesh(vertices=orig_verts, faces=orig_faces, process=False)

    # Step 2: Connected component analysis & conservative floating fragment removal
    kept_parts, removed_parts, components_report = _classify_components(
        working_mesh,
        min_fragment_distance_mm=float(opts["min_fragment_distance_mm"]),
        enable_removal=bool(opts["remove_floating_fragments"]),
    )
    if not kept_parts:
        raise ScanModelError("EMPTY_MESH", "未保留任何有效主体部件，已中止修复。")

    # Step 3 & 4: Per-component winding unification, conservative DP hole filling, outward normals
    holes_report: list[dict[str, Any]] = []
    repaired_parts: list[trimesh.Trimesh] = []
    filled_patch_meshes: list[trimesh.Trimesh] = []

    normals_fixed = False
    hole_seq = 0
    total_filled_holes = 0
    total_skipped_holes = 0
    total_open_mouth_skipped = 0
    total_added_hole_faces = 0
    total_filled_area_mm2 = 0.0

    for comp_idx, comp in enumerate(kept_parts):
        comp_work = trimesh.Trimesh(
            vertices=np.asarray(comp.vertices, dtype=np.float64),
            faces=np.asarray(comp.faces, dtype=np.int64),
            process=False,
        )

        # Unify winding before extracting boundary loops so boundary half-edges are coherent
        if opts["fix_normals"]:
            before_f = comp_work.faces.copy()
            trimesh.repair.fix_winding(comp_work)
            if not np.array_equal(before_f, comp_work.faces):
                normals_fixed = True

        comp_verts = np.asarray(comp_work.vertices, dtype=np.float64)
        comp_faces = np.asarray(comp_work.faces, dtype=np.int64)
        comp_bbox = _compute_bbox_mm(comp_verts)
        comp_max_dim = max(
            comp_bbox["length_x_mm"], comp_bbox["width_y_mm"], comp_bbox["height_z_mm"], 1e-6
        )

        # Build existing canonical face set to guard against duplicate-face patches
        existing_tri_keys = {
            tuple(sorted((int(f[0]), int(f[1]), int(f[2])))) for f in comp_faces
        }

        loops_info = _analyze_boundary_loops(comp_verts, comp_faces)
        comp_new_faces: list[tuple[int, int, int]] = []

        for linfo in loops_info:
            hole_seq += 1
            loc_zh = _location_label_zh(linfo["location"])
            base_entry: dict[str, Any] = {
                "index": hole_seq,
                "component_index": comp_idx + 1,
                "is_simple": bool(linfo["is_simple"]),
                "edge_count": int(linfo["edge_count"]),
                "diameter_mm": float(linfo["diameter_mm"]),
                "perimeter_mm": float(linfo["perimeter_mm"]),
                "centroid_mm": list(linfo["centroid_mm"]),
                "location": linfo["location"],
                "location_label": loc_zh,
                "is_open_mouth": bool(linfo["is_open_mouth"]),
            }

            if not opts["fill_holes"]:
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "HOLE_FILL_DISABLED",
                        "reason": f"{loc_zh}破洞（{linfo['edge_count']} 边），未开启自动补洞已跳过",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            if not linfo["is_simple"]:
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "NON_SIMPLE_BOUNDARY",
                        "reason": f"{loc_zh}破洞边界复杂（存在交叉或粘连边，{linfo['edge_count']} 边），已跳过以避免产生坏面",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            if linfo["is_open_mouth"] and not opts["fill_open_mouth"]:
                total_skipped_holes += 1
                total_open_mouth_skipped += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "OPEN_MOUTH_PROTECTED",
                        "reason": f"检测到顶部开放器口（口径约 {linfo['diameter_mm']:.1f} mm，{linfo['edge_count']} 边），默认保留不封口",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            if linfo["edge_count"] > int(opts["max_hole_edges"]):
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "EXCEEDS_EDGE_THRESHOLD",
                        "reason": f"{loc_zh}破洞边数（{linfo['edge_count']} 边）超过安全上限（{opts['max_hole_edges']} 边），已跳过避免生成坏面",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            if (
                not linfo["is_open_mouth"]
                and linfo["location"] != "bottom"
                and linfo["diameter_mm"] > float(opts["max_hole_diameter_ratio"]) * comp_max_dim
            ):
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "EXCEEDS_DIAMETER_THRESHOLD",
                        "reason": f"{loc_zh}破洞跨度过大（约 {linfo['diameter_mm']:.1f} mm），超过安全修补上限已跳过",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            # Safe simple closed loop within threshold -> Liepa min-area DP triangulation
            patch_tris = _triangulate_loop_min_area_dp(comp_verts, linfo["loop"])
            if not patch_tris:
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "EMPTY_PATCH",
                        "reason": f"{loc_zh}破洞无法生成有效修补面，已跳过",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            patch_arr = np.asarray(patch_tris, dtype=np.int64)
            patch_areas = _face_areas(comp_verts, patch_arr)
            # Validate patch: no zero-area triangles and no duplicate of existing mesh faces
            has_bad_tri = bool(np.any(patch_areas <= AREA_EPS_MM2))
            has_dup_tri = any(
                tuple(sorted((int(t[0]), int(t[1]), int(t[2])))) in existing_tri_keys
                for t in patch_tris
            )
            if has_bad_tri or has_dup_tri:
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "BAD_PATCH_SKIPPED",
                        "reason": f"{loc_zh}破洞局部几何重叠或退化，为避免产生坏面已跳过",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            patch_area_mm2 = float(np.sum(patch_areas))
            for t in patch_tris:
                existing_tri_keys.add(tuple(sorted((int(t[0]), int(t[1]), int(t[2])))))
            comp_new_faces.extend(patch_tris)
            total_filled_holes += 1
            total_added_hole_faces += len(patch_tris)
            total_filled_area_mm2 += patch_area_mm2
            holes_report.append(
                {
                    **base_entry,
                    "status": "filled",
                    "reason_code": "FILLED_OK",
                    "reason": (
                        f"已封补顶部开放器口（{linfo['edge_count']} 边，面积 {patch_area_mm2:.1f} mm²）"
                        if linfo["is_open_mouth"]
                        else f"已修补{loc_zh}破洞（{linfo['edge_count']} 边，面积 {patch_area_mm2:.1f} mm²）"
                    ),
                    "added_face_count": len(patch_tris),
                    "filled_area_mm2": round(patch_area_mm2, 2),
                }
            )

        if comp_new_faces:
            new_arr = np.asarray(comp_new_faces, dtype=np.int64)
            combined_f = np.vstack([comp_faces, new_arr])
            comp_work = trimesh.Trimesh(vertices=comp_verts, faces=combined_f, process=False)

        # Ensure consistent outward normal direction AFTER hole filling
        inverted_flag = False
        if opts["fix_normals"]:
            inverted_flag = _ensure_outward_orientation(comp_work)
            if inverted_flag:
                normals_fixed = True

        repaired_parts.append(comp_work)
        if comp_new_faces:
            patch_f = np.asarray(comp_new_faces, dtype=np.int64)
            if inverted_flag:
                patch_f = patch_f[:, [0, 2, 1]]
            filled_patch_meshes.append(
                trimesh.Trimesh(vertices=comp_verts, faces=patch_f, process=False)
            )

    repaired_verts, repaired_faces = _combine_meshes(repaired_parts)
    if repaired_faces.shape[0] == 0:
        raise ScanModelError("EMPTY_MESH", "修复后模型无有效三角面片。")

    after_metrics = compute_mesh_metrics(repaired_verts, repaired_faces)
    removed_frag_verts, removed_frag_faces = _combine_meshes(removed_parts)
    filled_hole_verts, filled_hole_faces = _combine_meshes(filled_patch_meshes)

    removed_fragment_count = sum(1 for c in components_report if c["action"] == "removed")
    removed_fragment_faces = int(removed_frag_faces.shape[0])
    preserved_part_count = sum(
        1 for c in components_report if c["role"] == "preserved_part" and c["action"] == "kept"
    )

    bb_before = before_metrics["bbox_mm"]
    bb_after = after_metrics["bbox_mm"]
    delta = {
        "vertex_delta": int(after_metrics["vertex_count"] - before_metrics["vertex_count"]),
        "face_delta": int(after_metrics["face_count"] - before_metrics["face_count"]),
        "bbox_delta_mm": {
            "length_x_mm": _round_mm(bb_after["length_x_mm"] - bb_before["length_x_mm"]),
            "width_y_mm": _round_mm(bb_after["width_y_mm"] - bb_before["width_y_mm"]),
            "height_z_mm": _round_mm(bb_after["height_z_mm"] - bb_before["height_z_mm"]),
        },
        "removed_duplicate_faces": removed_dup,
        "removed_degenerate_faces": removed_degen,
        "removed_fragment_count": removed_fragment_count,
        "removed_fragment_faces": removed_fragment_faces,
        "preserved_part_count": preserved_part_count,
        "filled_hole_count": total_filled_holes,
        "skipped_hole_count": total_skipped_holes,
        "open_mouth_skipped_count": total_open_mouth_skipped,
        "added_hole_faces": total_added_hole_faces,
        "filled_hole_area_mm2": round(total_filled_area_mm2, 2),
        "normals_fixed": bool(normals_fixed or (not before_metrics["winding_consistent"] and after_metrics["winding_consistent"])),
    }

    warnings: list[str] = []
    if preserved_part_count > 0:
        warnings.append(
            f"检测到 {preserved_part_count} 个分体部件（如器盖或独立底座），已自动保护保留，未作删除。"
        )
    if total_open_mouth_skipped > 0:
        warnings.append(
            f"检测到 {total_open_mouth_skipped} 处顶部开放器口（如碗口/瓶口），默认保留不封口；如需封口可勾选「封闭开放器口」重新预览。"
        )
    other_skipped = total_skipped_holes - total_open_mouth_skipped
    if other_skipped > 0:
        warnings.append(
            f"有 {other_skipped} 处破洞因超过安全边数上限或边界复杂而跳过，避免生成坏面；仍可应用当前清理结果或补扫后再处理。"
        )
    if not after_metrics["is_watertight"] and total_open_mouth_skipped == 0 and other_skipped == 0:
        warnings.append("修复后模型仍存在未封闭边界，请结合 3D 预览核对是否需要补扫。")

    return {
        "parsed": parsed,
        "options": opts,
        "before": before_metrics,
        "after": after_metrics,
        "delta": delta,
        "components": components_report,
        "holes": holes_report,
        "warnings": warnings,
        "orig_verts": orig_verts,
        "orig_faces": orig_faces,
        "repaired_verts": repaired_verts,
        "repaired_faces": repaired_faces,
        "removed_frag_verts": removed_frag_verts,
        "removed_frag_faces": removed_frag_faces,
        "filled_hole_verts": filled_hole_verts,
        "filled_hole_faces": filled_hole_faces,
    }


def inspect_scan_mesh_health(
    file_path: str,
    scale_factor: float = 1.0,
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Read-only mesh health inspection (does not modify files or persist anything)."""
    opts = normalize_repair_options(options)
    parsed = parse_scan_mesh_file(file_path, scale_factor=scale_factor)
    verts = parsed["scaled_vertices"]
    faces = parsed["faces"]
    metrics = compute_mesh_metrics(verts, faces)

    # Analyze cleaned topology for actionable counts without modifying original
    cleaned_mesh, dup_cnt, degen_cnt = _clean_duplicates_and_degenerates(verts, faces)
    kept_parts, removed_parts, components_report = _classify_components(
        cleaned_mesh,
        min_fragment_distance_mm=float(opts["min_fragment_distance_mm"]),
        enable_removal=True,
    )

    holes_summary: list[dict[str, Any]] = []
    fillable_holes = 0
    open_mouth_count = 0
    non_simple_count = 0
    over_threshold_count = 0
    for c_idx, part in enumerate(kept_parts):
        p_work = trimesh.Trimesh(
            vertices=np.asarray(part.vertices, dtype=np.float64),
            faces=np.asarray(part.faces, dtype=np.int64),
            process=False,
        )
        trimesh.repair.fix_winding(p_work)
        pv = np.asarray(p_work.vertices, dtype=np.float64)
        pf = np.asarray(p_work.faces, dtype=np.int64)
        p_bb = _compute_bbox_mm(pv)
        p_max_dim = max(p_bb["length_x_mm"], p_bb["width_y_mm"], p_bb["height_z_mm"], 1e-6)
        for lp in _analyze_boundary_loops(pv, pf):
            if not lp["is_simple"]:
                non_simple_count += 1
            elif lp["is_open_mouth"]:
                open_mouth_count += 1
            elif (
                lp["edge_count"] > int(opts["max_hole_edges"])
                or (
                    lp["location"] != "bottom"
                    and lp["diameter_mm"] > float(opts["max_hole_diameter_ratio"]) * p_max_dim
                )
            ):
                over_threshold_count += 1
            else:
                fillable_holes += 1
            holes_summary.append(
                {
                    "component_index": c_idx + 1,
                    "is_simple": lp["is_simple"],
                    "edge_count": lp["edge_count"],
                    "diameter_mm": lp["diameter_mm"],
                    "location": lp["location"],
                    "location_label": _location_label_zh(lp["location"]),
                    "is_open_mouth": lp["is_open_mouth"],
                }
            )

    floating_fragment_count = len(removed_parts)
    preserved_part_count = sum(1 for c in components_report if c["role"] == "preserved_part")
    winding_issue = not metrics["winding_consistent"] or not metrics["outward_normals_ok"]
    total_hole_count = len(holes_summary)

    needs_repair = bool(
        dup_cnt > 0
        or degen_cnt > 0
        or floating_fragment_count > 0
        or winding_issue
        or fillable_holes > 0
        or non_simple_count > 0
        or over_threshold_count > 0
    )

    summary_items: list[str] = []
    if total_hole_count > 0:
        if open_mouth_count > 0 and open_mouth_count == total_hole_count:
            summary_items.append(f"开放器口 {open_mouth_count} 处")
        else:
            summary_items.append(f"破洞 {total_hole_count} 处")
    if floating_fragment_count > 0:
        summary_items.append(f"浮空碎片 {floating_fragment_count} 处")
    if preserved_part_count > 0:
        summary_items.append(f"分体部件 {preserved_part_count} 处（自动保护）")
    if dup_cnt + degen_cnt > 0:
        summary_items.append(f"重叠/无效面 {dup_cnt + degen_cnt} 个")
    if winding_issue:
        summary_items.append("表面朝向异常")
    if not summary_items:
        summary_items.append("表面封闭完整，无需修复")

    return {
        "unit": "mm",
        "file_path": str(parsed["file_path"]),
        "filename": parsed["filename"],
        "metrics": metrics,
        "needs_repair": needs_repair,
        "status_label": "发现待修复问题" if needs_repair else "模型完整",
        "summary_items": summary_items,
        "issues": {
            "total_hole_count": total_hole_count,
            "fillable_hole_count": fillable_holes,
            "open_mouth_count": open_mouth_count,
            "non_simple_boundary_count": non_simple_count,
            "over_threshold_hole_count": over_threshold_count,
            "floating_fragment_count": floating_fragment_count,
            "preserved_part_count": preserved_part_count,
            "duplicate_faces": dup_cnt,
            "degenerate_faces": degen_cnt,
            "winding_issue": winding_issue,
        },
        "components": components_report,
        "holes": holes_summary,
    }


def preview_repair_scan_model(
    file_path: str,
    scale_factor: float = 1.0,
    options: Mapping[str, Any] | None = None,
    include_preview: bool = True,
    max_preview_triangles: int = DEFAULT_MAX_PREVIEW_TRIANGLES,
) -> dict[str, Any]:
    """Stage A: Non-destructive repair preview (in-memory only, never writes files)."""
    res = _run_repair_core(file_path, scale_factor=scale_factor, options=options)

    preview_mesh = None
    before_preview_mesh = None
    highlight_overlays: dict[str, Any] = {
        "filled_holes_mesh": None,
        "removed_fragments_mesh": None,
        "before_removed_fragments_mesh": None,
    }

    if include_preview:
        after_offset = _center_offset_from_bbox(res["after"]["bbox_mm"])
        before_offset = _center_offset_from_bbox(res["before"]["bbox_mm"])
        preview_mesh = _encode_preview_with_offset(
            res["repaired_verts"],
            res["repaired_faces"],
            after_offset,
            max_preview_triangles=max_preview_triangles,
        )
        before_preview_mesh = _encode_preview_with_offset(
            res["orig_verts"],
            res["orig_faces"],
            before_offset,
            max_preview_triangles=max_preview_triangles,
        )
        if res["filled_hole_faces"].shape[0] > 0:
            highlight_overlays["filled_holes_mesh"] = _encode_preview_with_offset(
                res["filled_hole_verts"],
                res["filled_hole_faces"],
                after_offset,
                max_preview_triangles=0,
            )
        if res["removed_frag_faces"].shape[0] > 0:
            highlight_overlays["removed_fragments_mesh"] = _encode_preview_with_offset(
                res["removed_frag_verts"],
                res["removed_frag_faces"],
                after_offset,
                max_preview_triangles=0,
            )
            highlight_overlays["before_removed_fragments_mesh"] = _encode_preview_with_offset(
                res["removed_frag_verts"],
                res["removed_frag_faces"],
                before_offset,
                max_preview_triangles=0,
            )

    return {
        "unit": "mm",
        "persisted": False,
        "file_path": str(res["parsed"]["file_path"]),
        "filename": res["parsed"]["filename"],
        "scale_factor": float(scale_factor),
        "options": res["options"],
        "before": res["before"],
        "after": res["after"],
        "delta": res["delta"],
        "components": res["components"],
        "holes": res["holes"],
        "warnings": res["warnings"],
        "preview_mesh": preview_mesh,
        "before_preview_mesh": before_preview_mesh,
        "highlight_overlays": highlight_overlays,
    }


def repair_scan_mesh_to_file(
    file_path: str,
    output_path: str,
    scale_factor: float = 1.0,
    options: Mapping[str, Any] | None = None,
    include_preview: bool = False,
    max_preview_triangles: int = DEFAULT_MAX_PREVIEW_TRIANGLES,
) -> dict[str, Any]:
    """Stage B: Apply confirmed repair and save as a NEW binary STL (strictly mm).

    Refuses to overwrite the source file in place to guarantee non-destructive storage.
    """
    src = Path(file_path).resolve()
    dst = Path(output_path).resolve()
    if src == dst:
        raise ScanModelError(
            "IMMUTABLE_SOURCE_FILE",
            "原始扫描模型文件受保护，禁止原地覆盖写入，请保存到新的修复版文件。",
        )

    res = _run_repair_core(file_path, scale_factor=scale_factor, options=options)
    triangles = res["repaired_verts"][res["repaired_faces"]].astype(np.float32)
    file_size = _write_binary_stl(
        dst,
        triangles,
        header_text="PackStudio Repaired Scan Mesh (unit: mm)",
    )

    preview_mesh = None
    if include_preview:
        after_offset = _center_offset_from_bbox(res["after"]["bbox_mm"])
        preview_mesh = _encode_preview_with_offset(
            res["repaired_verts"],
            res["repaired_faces"],
            after_offset,
            max_preview_triangles=max_preview_triangles,
        )

    return {
        "unit": "mm",
        "persisted": True,
        "source_path": str(src),
        "output_path": str(dst),
        "filename": dst.name,
        "file_size_bytes": file_size,
        "vertex_count": res["after"]["vertex_count"],
        "face_count": res["after"]["face_count"],
        "bbox_mm": res["after"]["bbox_mm"],
        "options": res["options"],
        "before": res["before"],
        "after": res["after"],
        "delta": res["delta"],
        "components": res["components"],
        "holes": res["holes"],
        "warnings": res["warnings"],
        "preview_mesh": preview_mesh,
    }
