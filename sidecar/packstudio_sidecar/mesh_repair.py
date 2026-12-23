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
- Pose-aware orientation policy:
  * When ``has_confirmed_pose=True``, loop location (bottom/side/top) and open
    vessel mouth detection are evaluated in the confirmed upright pose frame;
    confirmed bottom turntable holes are exempt from the diameter-ratio cap.
  * When ``has_confirmed_pose=False`` (raw unposed scan, potentially tilted or
    upside-down), raw Z is NEVER trusted for top/bottom: no bottom-hole cap
    exemption is granted, rotation-invariant suspected open mouths are protected
    conservatively, and reports explicitly state「未摆正，器口保护按保守口径」.
- Floating fragment removal uses exact surface-to-triangle distance (handling
  coarse meshes accurately) and only removes small-volume clusters detached from
  the main body; separate artifact parts (e.g. jar lids / bases) are protected.
- Every filled hole undergoes post-fill verification: if the patch increases
  non-manifold edges, introduces duplicate faces, or introduces self-intersection
  with existing or patch triangles, the hole is rolled back and reported as skipped.
"""

from __future__ import annotations

import base64
import math
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Mapping, Sequence

import networkx as nx
import numpy as np
import trimesh

from .mesh_pose import apply_pose_rotation
from .scan_model import (
    DEFAULT_MAX_PREVIEW_TRIANGLES,
    ScanModelError,
    _compute_bbox_mm,
    _round_mm,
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
# Rotation-invariant conservative suspected-mouth heuristic when unposed:
# Diameter threshold is aligned with posed mode (30%) so medium-mouth open vessels
# (e.g. meiping vases ~42%, collared jars ~45%, cups ~55%) are protected even before posing,
# while rim/neck flare vs body flare distinguishes open mouths from widening base turntable holes.
UNPOSED_MOUTH_END_RATIO_MAX = 0.15
UNPOSED_MOUTH_PERP_DIAM_RATIO_MIN = OPEN_MOUTH_MIN_XY_DIAMETER_RATIO
UNPOSED_MOUTH_RADIAL_FLARE_MIN = 0.90
UNPOSED_MOUTH_RIM_FLARE_MIN = 0.97
UNPOSED_CONSERVATIVE_NOTE = "未摆正，器口保护按保守口径"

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
    verts_arr = np.asarray(vertices, dtype=np.float64)
    faces_arr = np.asarray(faces, dtype=np.int64)
    # Quantize unique vertex array directly (O(V) instead of O(3F)) for 500k+ face performance
    quant = np.round(verts_arr / quant_mm).astype(np.int64)
    quant_view = np.ascontiguousarray(quant).view(
        np.dtype([("x", np.int64), ("y", np.int64), ("z", np.int64)])
    ).ravel()
    _, first_idx, inverse = np.unique(quant_view, return_index=True, return_inverse=True)
    order = np.argsort(first_idx)
    remap = np.empty_like(order)
    remap[order] = np.arange(order.shape[0], dtype=order.dtype)
    welded_v = verts_arr[first_idx[order]]
    welded_f = remap[inverse[faces_arr]].astype(np.int64)

    # Compact to only vertices referenced by welded_f
    used_v, inv_used = np.unique(welded_f.ravel(), return_inverse=True)
    if used_v.shape[0] < welded_v.shape[0]:
        welded_v = welded_v[used_v]
        welded_f = inv_used.astype(np.int64).reshape(-1, 3)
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


def _count_connected_components_fast(num_vertices: int, faces: np.ndarray) -> int:
    """Count vertex-connected components efficiently (scales cleanly to 500k+ faces)."""
    if faces.shape[0] == 0:
        return 0
    if faces.shape[0] <= 20_000:
        g = nx.Graph()
        edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
        g.add_edges_from(edges.tolist())
        return int(nx.number_connected_components(g))

    # Vectorized disjoint-set (label propagation / union-find on vertex indices)
    parent = np.arange(num_vertices, dtype=np.int64)
    used = np.zeros(num_vertices, dtype=bool)
    used[faces[:, 0]] = True
    used[faces[:, 1]] = True
    used[faces[:, 2]] = True

    def _find(x: int) -> int:
        root = x
        while parent[root] != root:
            root = int(parent[root])
        while parent[x] != root:
            nxt = int(parent[x])
            parent[x] = root
            x = nxt
        return root

    # Deduplicate undirected edges in C/NumPy before unioning
    raw_edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    undir = np.sort(raw_edges, axis=1)
    u_view = np.ascontiguousarray(undir).view(
        np.dtype([("u", np.int64), ("v", np.int64)])
    ).ravel()
    uniq_edges = np.unique(u_view)
    u_arr = uniq_edges["u"].tolist()
    v_arr = uniq_edges["v"].tolist()
    for a, b in zip(u_arr, v_arr):
        ra = _find(a)
        rb = _find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    roots = {_find(int(v)) for v in np.flatnonzero(used)}
    return len(roots)


def _unify_winding_fast(comp: trimesh.Trimesh) -> bool:
    """Unify face winding coherently across a component (fast vectorized edge-graph + BFS).

    Uses ``trimesh.repair.fix_winding`` for modest meshes and a fast NumPy/deque BFS
    over manifold shared edges for large meshes (> 25k faces) so 500k-face meshes
    finish in < 1 s instead of > 10 s. Returns True if any face was flipped.
    """
    faces = np.asarray(comp.faces, dtype=np.int64)
    n_faces = int(faces.shape[0])
    if n_faces <= 1:
        return False

    if n_faces <= 25_000:
        before = faces.copy()
        trimesh.repair.fix_winding(comp)
        return not np.array_equal(before, comp.faces)

    # Build directed half-edges with face index: (u, v, face_idx)
    e0 = faces[:, [0, 1]]
    e1 = faces[:, [1, 2]]
    e2 = faces[:, [2, 0]]
    dir_edges = np.vstack([e0, e1, e2])  # (3F, 2)
    face_ids = np.tile(np.arange(n_faces, dtype=np.int64), 3)
    # Track orientation relative to canonical sorted undirected edge: +1 if u < v else -1
    flipped_dir = dir_edges[:, 0] > dir_edges[:, 1]
    undir = np.where(flipped_dir[:, None], dir_edges[:, [1, 0]], dir_edges)

    # Sort by undirected edge key to group shared edges in O(F log F) C/NumPy
    key = undir[:, 0].astype(np.int64) * np.int64(comp.vertices.shape[0] + 1) + undir[:, 1].astype(np.int64)
    order = np.argsort(key)
    sk = key[order]
    sf = face_ids[order]
    sd = flipped_dir[order]

    # Identify exact manifold shared edges (incidence == 2)
    is_new = np.empty(sk.shape[0], dtype=bool)
    is_new[0] = True
    is_new[1:] = sk[1:] != sk[:-1]
    starts = np.flatnonzero(is_new)
    ends = np.empty_like(starts)
    ends[:-1] = starts[1:]
    ends[-1] = sk.shape[0]
    counts = ends - starts
    manifold_starts = starts[counts == 2]

    f_a = sf[manifold_starts]
    f_b = sf[manifold_starts + 1]
    # Two adjacent faces have CONSISTENT winding iff their half-edges run in OPPOSITE directions
    # (i.e., sd[i] != sd[i+1]). If sd[i] == sd[i+1], one face must flip relative to the other!
    same_dir = (sd[manifold_starts] == sd[manifold_starts + 1])

    # Fast check: if already 100% consistent across all manifold edges, return immediately!
    if not np.any(same_dir):
        return False

    # Build CSR adjacency arrays in NumPy (zero Python dict overhead)
    src = np.concatenate([f_a, f_b])
    dst = np.concatenate([f_b, f_a])
    rel = np.concatenate([same_dir, same_dir])
    adj_order = np.argsort(src)
    src_s = src[adj_order]
    dst_s = dst[adj_order].tolist()
    rel_s = rel[adj_order].tolist()
    deg = np.bincount(src_s, minlength=n_faces)
    offsets = np.zeros(n_faces + 1, dtype=np.int64)
    np.cumsum(deg, out=offsets[1:])
    off_list = offsets.tolist()

    visited = bytearray(n_faces)
    flip = bytearray(n_faces)
    any_flipped = False
    for seed in range(n_faces):
        if visited[seed]:
            continue
        visited[seed] = 1
        q = deque([seed])
        while q:
            cur = q.popleft()
            cur_flip = flip[cur]
            s_idx = off_list[cur]
            e_idx = off_list[cur + 1]
            for pos in range(s_idx, e_idx):
                nb = dst_s[pos]
                if not visited[nb]:
                    visited[nb] = 1
                    nb_flip = cur_flip ^ (1 if rel_s[pos] else 0)
                    flip[nb] = nb_flip
                    if nb_flip:
                        any_flipped = True
                    q.append(nb)

    if any_flipped:
        flip_mask = np.frombuffer(flip, dtype=np.uint8).astype(bool)
        new_faces = faces.copy()
        new_faces[flip_mask] = new_faces[flip_mask][:, [0, 2, 1]]
        comp.faces = new_faces
    return any_flipped


def compute_mesh_metrics(
    vertices: np.ndarray,
    faces: np.ndarray,
    *,
    already_welded: bool = False,
) -> dict[str, Any]:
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

    if already_welded:
        verts_w, faces_w = verts_in, faces_in
    else:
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
        components = _count_connected_components_fast(verts_w.shape[0], wf)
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


def _points_to_triangles_min_dist_mm(
    points: np.ndarray, tri_v0: np.ndarray, tri_v1: np.ndarray, tri_v2: np.ndarray
) -> float:
    """Exact minimum Euclidean distance (mm) from (P, 3) points to (T, 3) triangles (Ericson algorithm)."""
    if points.shape[0] == 0 or tri_v0.shape[0] == 0:
        return float("inf")

    ab = tri_v1 - tri_v0  # (T, 3)
    ac = tri_v2 - tri_v0  # (T, 3)
    best_sq = float("inf")

    # Process points in small chunks so memory stays tiny even for hundreds of triangles
    chunk = 32
    for start in range(0, points.shape[0], chunk):
        p = points[start : start + chunk]  # (K, 3)
        ap = p[:, None, :] - tri_v0[None, :, :]  # (K, T, 3)
        bp = p[:, None, :] - tri_v1[None, :, :]
        cp = p[:, None, :] - tri_v2[None, :, :]

        d1 = np.einsum("ktj,tj->kt", ap, ab)
        d2 = np.einsum("ktj,tj->kt", ap, ac)
        d3 = np.einsum("ktj,tj->kt", bp, ab)
        d4 = np.einsum("ktj,tj->kt", bp, ac)
        d5 = np.einsum("ktj,tj->kt", cp, ab)
        d6 = np.einsum("ktj,tj->kt", cp, ac)

        # Region 1: vertex A
        vc = d1 * d4 - d3 * d2
        vb = d5 * d2 - d1 * d6
        va = d3 * d6 - d5 * d4

        # Start with interior projection barycentric coords (u, v, w)
        denom = va + vb + vc
        safe_denom = np.where(np.abs(denom) > 1e-18, denom, 1.0)
        v_in = vb / safe_denom
        w_in = vc / safe_denom
        closest = (
            tri_v0[None, :, :]
            + v_in[:, :, None] * ab[None, :, :]
            + w_in[:, :, None] * ac[None, :, :]
        )

        # Edge BC
        m_bc = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
        if np.any(m_bc):
            bc_denom = (d4 - d3) + (d5 - d6)
            w_bc = np.where(np.abs(bc_denom) > 1e-18, (d4 - d3) / np.where(np.abs(bc_denom) > 1e-18, bc_denom, 1.0), 0.0)
            p_bc = tri_v1[None, :, :] + w_bc[:, :, None] * (tri_v2 - tri_v1)[None, :, :]
            closest = np.where(m_bc[:, :, None], p_bc, closest)

        # Edge AC
        m_ac = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
        if np.any(m_ac):
            ac_denom = d2 - d6
            w_ac = np.where(np.abs(ac_denom) > 1e-18, d2 / np.where(np.abs(ac_denom) > 1e-18, ac_denom, 1.0), 0.0)
            p_ac = tri_v0[None, :, :] + w_ac[:, :, None] * ac[None, :, :]
            closest = np.where(m_ac[:, :, None], p_ac, closest)

        # Edge AB
        m_ab = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
        if np.any(m_ab):
            ab_denom = d1 - d3
            v_ab = np.where(np.abs(ab_denom) > 1e-18, d1 / np.where(np.abs(ab_denom) > 1e-18, ab_denom, 1.0), 0.0)
            p_ab = tri_v0[None, :, :] + v_ab[:, :, None] * ab[None, :, :]
            closest = np.where(m_ab[:, :, None], p_ab, closest)

        # Vertex C
        m_c = (d6 >= 0.0) & (d5 <= d6)
        if np.any(m_c):
            closest = np.where(m_c[:, :, None], tri_v2[None, :, :], closest)

        # Vertex B
        m_b = (d3 >= 0.0) & (d4 <= d3)
        if np.any(m_b):
            closest = np.where(m_b[:, :, None], tri_v1[None, :, :], closest)

        # Vertex A
        m_a = (d1 <= 0.0) & (d2 <= 0.0)
        if np.any(m_a):
            closest = np.where(m_a[:, :, None], tri_v0[None, :, :], closest)

        diff = p[:, None, :] - closest
        sq = np.einsum("ktj,ktj->kt", diff, diff)
        cur = float(np.min(sq))
        if cur < best_sq:
            best_sq = cur
            if best_sq <= 1e-12:
                return 0.0

    return math.sqrt(max(0.0, best_sq))


def _min_surface_distance_mm(
    main_verts: np.ndarray,
    main_faces: np.ndarray,
    main_tri_mins: np.ndarray,
    main_tri_maxs: np.ndarray,
    part_verts: np.ndarray,
    part_faces: np.ndarray,
    part_bbox: Mapping[str, float],
    search_pad_mm: float,
) -> float:
    """Compute true surface-to-surface minimum distance (mm) between a part and the main mesh.

    Accurately handles coarse meshes where a fragment sits close to the interior of a
    large main-body triangle (far from triangle vertices!). Uses AABB pre-filtering so
    even 500k-face main meshes run in < 2 ms.
    """
    if part_verts.shape[0] == 0 or main_faces.shape[0] == 0:
        return 0.0

    pmin = np.array([part_bbox["min_x_mm"], part_bbox["min_y_mm"], part_bbox["min_z_mm"]], dtype=np.float64)
    pmax = np.array([part_bbox["max_x_mm"], part_bbox["max_y_mm"], part_bbox["max_z_mm"]], dtype=np.float64)

    # Filter main triangles within search_pad_mm of part AABB
    pad = max(float(search_pad_mm), 1.0)
    near_mask = (
        (main_tri_maxs[:, 0] >= pmin[0] - pad)
        & (main_tri_mins[:, 0] <= pmax[0] + pad)
        & (main_tri_maxs[:, 1] >= pmin[1] - pad)
        & (main_tri_mins[:, 1] <= pmax[1] + pad)
        & (main_tri_maxs[:, 2] >= pmin[2] - pad)
        & (main_tri_mins[:, 2] <= pmax[2] + pad)
    )
    near_faces = main_faces[near_mask]

    if near_faces.shape[0] == 0:
        # True distance is strictly > pad; compute fast vertex-cloud estimate for reporting
        a = main_verts[:: max(1, main_verts.shape[0] // 4000)]
        b = part_verts[:: max(1, part_verts.shape[0] // 200)]
        best_sq = float("inf")
        for i in range(0, b.shape[0], 32):
            diff = a[:, None, :] - b[None, i : i + 32, :]
            sq = np.einsum("ijk,ijk->ij", diff, diff)
            best_sq = min(best_sq, float(np.min(sq)))
        return max(pad, math.sqrt(max(0.0, best_sq)))

    # Subsample if an enormous separate part overlaps many triangles (it is already protected by size)
    if near_faces.shape[0] > 2000:
        step = max(1, near_faces.shape[0] // 2000)
        near_faces = near_faces[::step]
    pv = part_verts if part_verts.shape[0] <= 400 else part_verts[:: max(1, part_verts.shape[0] // 400)]

    d1 = _points_to_triangles_min_dist_mm(
        pv,
        main_verts[near_faces[:, 0]],
        main_verts[near_faces[:, 1]],
        main_verts[near_faces[:, 2]],
    )
    if d1 <= 1e-6 or part_faces.shape[0] == 0:
        return d1

    # Also check nearby main vertices against part triangles (symmetric for coarse part faces)
    near_v_idx = np.unique(near_faces.ravel())
    near_mv = main_verts[near_v_idx]
    if near_mv.shape[0] > 400:
        near_mv = near_mv[:: max(1, near_mv.shape[0] // 400)]
    pf = part_faces if part_faces.shape[0] <= 400 else part_faces[:: max(1, part_faces.shape[0] // 400)]
    d2 = _points_to_triangles_min_dist_mm(
        near_mv,
        part_verts[pf[:, 0]],
        part_verts[pf[:, 1]],
        part_verts[pf[:, 2]],
    )
    return min(d1, d2)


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

    Only small-volume AND detached floating clusters (surface distance >= min_fragment_distance_mm)
    are marked for removal. Larger separate parts (e.g. jar lids, bases) or pieces close to
    the main body surface (even near the middle of a coarse triangle!) are explicitly protected.
    """
    # Fast single-component shortcut: if vertex-connected components == 1 and no need to split,
    # still use trimesh.split for exact face-adjacency splitting on normal meshes; on huge single-body
    # meshes, face_adjacency + split handles both cleanly.
    parts = mesh.split(only_watertight=False, repair=False)
    if not parts:
        return [mesh], [], []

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
    main_faces = np.asarray(main_part.faces, dtype=np.int64)
    main_area = max(float(main_info["surface_area_mm2"]), 1e-6)
    main_bbox_vol = max(float(main_info["bbox_volume_mm3"]), 1e-6)
    main_max_dim = max(float(main_info["bbox_max_dim_mm"]), 1e-6)
    max_frag_dim_mm = min(FRAGMENT_MAX_DIM_ABS_MM, FRAGMENT_MAX_DIM_REL_RATIO * main_max_dim)

    # Precompute main triangle AABBs once only if there are > 1 components
    main_tri_mins = np.empty((0, 3), dtype=np.float64)
    main_tri_maxs = np.empty((0, 3), dtype=np.float64)
    if len(parts_meta) > 1:
        main_tris = main_verts[main_faces]
        main_tri_mins = np.min(main_tris, axis=1)
        main_tri_maxs = np.max(main_tris, axis=1)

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
        part_faces = np.asarray(part.faces, dtype=np.int64)
        aabb_gap = _aabb_gap_mm(main_info["bbox_mm"], info["bbox_mm"])
        dist_mm = _min_surface_distance_mm(
            main_verts,
            main_faces,
            main_tri_mins,
            main_tri_maxs,
            part_verts,
            part_faces,
            info["bbox_mm"],
            search_pad_mm=min_fragment_distance_mm + 1.0,
        )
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
    vertices: np.ndarray,
    faces: np.ndarray,
    *,
    has_confirmed_pose: bool = False,
    pose_rotation_deg: Sequence[float] | None = None,
) -> list[dict[str, Any]]:
    """Extract and classify all boundary edge components on a single mesh component.

    - When ``has_confirmed_pose=True``, evaluates bottom/side/top & open mouth in the
      confirmed upright pose frame (Z = upright height).
    - When ``has_confirmed_pose=False``, NEVER relies on raw Z for top/bottom: uses
      rotation-invariant end-rim & flare checks to conservatively protect suspected open
      vessel mouths (even when tilted or upside-down) and grants NO bottom-hole exemption.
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
    bnd_edge_mask = counts[inv] == 1
    if not np.any(bnd_edge_mask):
        return []

    bnd_dir = dir_edges[bnd_edge_mask]
    out_adj: dict[int, list[int]] = defaultdict(list)
    in_deg: dict[int, int] = defaultdict(int)
    undir_graph = nx.Graph()

    for u, v in bnd_dir:
        iu, iv = int(u), int(v)
        out_adj[iv].append(iu)
        in_deg[iu] += 1
        undir_graph.add_edge(iv, iu)

    # Evaluation coordinates: confirmed pose frame if posed, else raw frame (rotation-invariant checks)
    if has_confirmed_pose:
        angles = pose_rotation_deg if pose_rotation_deg is not None else (0.0, 0.0, 0.0)
        eval_verts, _ = apply_pose_rotation(vertices, angles)
    else:
        eval_verts = vertices

    comp_bbox = _compute_bbox_mm(eval_verts)
    comp_min_z = comp_bbox["min_z_mm"]
    comp_max_z = comp_bbox["max_z_mm"]
    comp_h = max(comp_bbox["height_z_mm"], 1e-6)
    comp_xy_max = max(comp_bbox["length_x_mm"], comp_bbox["width_y_mm"], 1e-6)
    eval_center = np.mean(eval_verts, axis=0)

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

        pts_arr = eval_verts[np.asarray(sorted(nodes_set), dtype=np.int64)]
        z_min = float(np.min(pts_arr[:, 2]))
        z_max = float(np.max(pts_arr[:, 2]))
        z_mean = float(np.mean(pts_arr[:, 2]))
        centroid = np.mean(pts_arr, axis=0)

        # Estimate loop diameter (mm) — strictly rotation-invariant
        if pts_arr.shape[0] <= 512:
            diff = pts_arr[:, None, :] - pts_arr[None, :, :]
            diameter_mm = float(np.max(np.linalg.norm(diff, axis=2)))
        else:
            lmin = np.min(pts_arr, axis=0)
            lmax = np.max(pts_arr, axis=0)
            diameter_mm = float(np.linalg.norm(lmax - lmin))

        if has_confirmed_pose:
            if z_mean <= comp_min_z + 0.08 * comp_h and z_min <= comp_min_z + 0.04 * comp_h:
                location = "bottom"
            elif (
                z_mean >= comp_max_z - OPEN_MOUTH_TOP_Z_BAND_RATIO * comp_h
                and z_max >= comp_max_z - 0.05 * comp_h
            ):
                location = "top"
            else:
                location = "side"
        else:
            # Unposed: do NOT classify bottom/top from raw Z axis!
            location = "unposed"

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

        loop_pts = eval_verts[np.asarray(loop, dtype=np.int64)]
        next_pts = np.roll(loop_pts, -1, axis=0)
        perimeter_mm = float(np.sum(np.linalg.norm(next_pts - loop_pts, axis=1)))

        # Fit best plane normal via SVD (rotation-invariant principal frame of the loop)
        loop_center = np.mean(loop_pts, axis=0)
        centered = loop_pts - loop_center
        normal_z_abs = 0.0
        plane_normal = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        u_axis = np.array([1.0, 0.0, 0.0], dtype=np.float64)
        v_axis = np.array([0.0, 1.0, 0.0], dtype=np.float64)
        if centered.shape[0] >= 3:
            try:
                _, _, vt = np.linalg.svd(centered, full_matrices=False)
                u_axis = vt[0]
                v_axis = vt[1]
                plane_normal = vt[-1]
                normal_z_abs = abs(float(plane_normal[2]))
            except np.linalg.LinAlgError:
                normal_z_abs = 0.0

        if has_confirmed_pose:
            # Confirmed upright pose: top horizontal rim spanning >= 30% of XY width
            is_open_mouth = bool(
                location == "top"
                and normal_z_abs >= OPEN_MOUTH_MIN_NORMAL_Z
                and diameter_mm >= OPEN_MOUTH_MIN_XY_DIAMETER_RATIO * comp_xy_max
            )
        else:
            # Unposed conservative open-mouth detection (100% rotation-invariant!):
            # Orient plane normal outward from mesh centroid so max projection is the loop end.
            n_out = plane_normal
            if float(np.dot(eval_center - loop_center, n_out)) > 0.0:
                n_out = -n_out
            # Subsample eval_verts if huge (e.g. 500k faces) for <1 ms projection
            sample_v = eval_verts if eval_verts.shape[0] <= 20_000 else eval_verts[:: max(1, eval_verts.shape[0] // 20_000)]
            proj = sample_v @ n_out
            ax_span = max(float(proj.max() - proj.min()), 1e-6)
            loop_proj = float(np.mean(loop_pts @ n_out))
            end_ratio = abs(float(proj.max()) - loop_proj) / ax_span

            # Cross-section span perpendicular to n_out
            su = sample_v @ u_axis
            sv = sample_v @ v_axis
            perp_max = max(float(su.max() - su.min()), float(sv.max() - sv.min()), 1e-6)
            perp_diam_ratio = diameter_mm / perp_max

            # Radial flare check:
            # 1) Immediate rim/neck band (1.5%..12% inward): catches medium-mouth vessels with a
            #    straight or flared neck/lip (e.g. meiping 42%, collared jar 45%) where the wide
            #    shoulder sits deeper down, while rejecting widening bottom bases (flare < 0.95).
            # 2) Upper-body band (8%..35% inward): catches wide flaring bowls/basins.
            lu = loop_pts @ u_axis
            lv = loop_pts @ v_axis
            lu_mean = float(lu.mean())
            lv_mean = float(lv.mean())
            loop_r = float(np.mean(np.hypot(lu - lu_mean, lv - lv_mean)))
            proj_max = float(proj.max())

            rim_mask = (proj < proj_max - 0.015 * ax_span) & (
                proj > proj_max - 0.12 * ax_span
            )
            if np.any(rim_mask):
                rim_near_r = float(
                    np.mean(np.hypot(su[rim_mask] - lu_mean, sv[rim_mask] - lv_mean))
                )
            else:
                rim_near_r = loop_r
            rim_flare = loop_r / max(rim_near_r, 1e-6)

            near_mask = (proj < proj_max - 0.08 * ax_span) & (
                proj > proj_max - 0.35 * ax_span
            )
            if np.any(near_mask):
                near_r = float(
                    np.mean(np.hypot(su[near_mask] - lu_mean, sv[near_mask] - lv_mean))
                )
            else:
                near_r = loop_r
            radial_flare = loop_r / max(near_r, 1e-6)

            is_open_mouth = bool(
                end_ratio <= UNPOSED_MOUTH_END_RATIO_MAX
                and perp_diam_ratio >= UNPOSED_MOUTH_PERP_DIAM_RATIO_MIN
                and (
                    radial_flare >= UNPOSED_MOUTH_RADIAL_FLARE_MIN
                    or rim_flare >= UNPOSED_MOUTH_RIM_FLARE_MIN
                )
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

    loc_order = {"bottom": 0, "side": 1, "unposed": 1, "top": 2}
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


def _segment_intersects_triangle_strict(
    p0: np.ndarray,
    p1: np.ndarray,
    v0: np.ndarray,
    v1: np.ndarray,
    v2: np.ndarray,
    eps: float = 1e-7,
) -> bool:
    """Möller-Trumbore segment-triangle intersection test for non-shared pairs."""
    d = p1 - p0
    e1 = v1 - v0
    e2 = v2 - v0
    h = np.cross(d, e2)
    a = float(np.dot(e1, h))
    if abs(a) < eps:
        return False
    f = 1.0 / a
    s = p0 - v0
    u = f * float(np.dot(s, h))
    if u < -eps or u > 1.0 + eps:
        return False
    q = np.cross(s, e1)
    v = f * float(np.dot(d, q))
    if v < -eps or u + v > 1.0 + eps:
        return False
    t = f * float(np.dot(e2, q))
    return eps < t < 1.0 - eps


def _triangles_intersect_disjoint(
    a0: np.ndarray,
    a1: np.ndarray,
    a2: np.ndarray,
    b0: np.ndarray,
    b1: np.ndarray,
    b2: np.ndarray,
) -> bool:
    """Exact 3D intersection check for two vertex-disjoint triangles (Möller plane rejection + edge piercing)."""
    # Fast plane rejection for A against B's plane
    nb = np.cross(b1 - b0, b2 - b0)
    nb_norm = float(np.linalg.norm(nb))
    if nb_norm < 1e-12:
        return False
    da0 = float(np.dot(a0 - b0, nb))
    da1 = float(np.dot(a1 - b0, nb))
    da2 = float(np.dot(a2 - b0, nb))
    if (da0 > 1e-9 and da1 > 1e-9 and da2 > 1e-9) or (da0 < -1e-9 and da1 < -1e-9 and da2 < -1e-9):
        return False

    na = np.cross(a1 - a0, a2 - a0)
    na_norm = float(np.linalg.norm(na))
    if na_norm < 1e-12:
        return False
    db0 = float(np.dot(b0 - a0, na))
    db1 = float(np.dot(b1 - a0, na))
    db2 = float(np.dot(b2 - a0, na))
    if (db0 > 1e-9 and db1 > 1e-9 and db2 > 1e-9) or (db0 < -1e-9 and db1 < -1e-9 and db2 < -1e-9):
        return False

    # Check if any edge of A pierces B or any edge of B pierces A
    for p0, p1 in ((a0, a1), (a1, a2), (a2, a0)):
        if _segment_intersects_triangle_strict(p0, p1, b0, b1, b2):
            return True
    for p0, p1 in ((b0, b1), (b1, b2), (b2, b0)):
        if _segment_intersects_triangle_strict(p0, p1, a0, a1, a2):
            return True
    return False


def _verify_hole_patch_post_conditions(
    vertices: np.ndarray,
    existing_faces: np.ndarray,
    existing_tri_mins: np.ndarray,
    existing_tri_maxs: np.ndarray,
    edge_counts: dict[tuple[int, int], int],
    patch_tris: list[tuple[int, int, int]],
) -> tuple[bool, str, str]:
    """Post-fill verification for a candidate hole patch (before committing it).

    Returns ``(ok, reason_code, reason_zh)``.
    1. Rejects if ANY undirected edge incidence rises above 2 (new non-manifold edge)
       or if any patch triangle duplicates an existing face.
    2. Rejects if ANY patch triangle self-intersects another disjoint patch triangle
       or any disjoint existing triangle whose AABB overlaps the patch AABB.
    """
    patch_arr = np.asarray(patch_tris, dtype=np.int64)
    if patch_arr.shape[0] == 0:
        return False, "EMPTY_PATCH", "无法生成有效修补面，已跳过"

    # 1. Incremental edge-incidence non-manifold check (O(P) instead of O(F)!)
    delta_edges: dict[tuple[int, int], int] = defaultdict(int)
    for t in patch_tris:
        a, b, c = int(t[0]), int(t[1]), int(t[2])
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            delta_edges[key] += 1

    for key, inc in delta_edges.items():
        before_c = edge_counts.get(key, 0)
        after_c = before_c + inc
        if after_c > 2 and after_c > before_c:
            return (
                False,
                "POST_CHECK_NON_MANIFOLD_ROLLBACK",
                "补洞后验检测到新增重叠或异常连接边，已自动回滚并跳过以避免坏面",
            )

    # 2. Check duplicate canonical faces only against local existing faces touching patch vertices
    patch_v_set = set(int(v) for v in patch_arr.ravel().tolist())
    patch_verts = vertices[patch_arr]  # (P, 3, 3)
    p_mins = np.min(patch_verts, axis=1)  # (P, 3)
    p_maxs = np.max(patch_verts, axis=1)  # (P, 3)
    patch_aabb_min = np.min(p_mins, axis=0) - 1e-4
    patch_aabb_max = np.max(p_maxs, axis=0) + 1e-4

    overlap_mask = (
        (existing_tri_maxs[:, 0] >= patch_aabb_min[0])
        & (existing_tri_mins[:, 0] <= patch_aabb_max[0])
        & (existing_tri_maxs[:, 1] >= patch_aabb_min[1])
        & (existing_tri_mins[:, 1] <= patch_aabb_max[1])
        & (existing_tri_maxs[:, 2] >= patch_aabb_min[2])
        & (existing_tri_mins[:, 2] <= patch_aabb_max[2])
    )
    nearby_existing = existing_faces[overlap_mask]
    nearby_mins = existing_tri_mins[overlap_mask]
    nearby_maxs = existing_tri_maxs[overlap_mask]

    nearby_tri_keys = {
        tuple(sorted((int(f[0]), int(f[1]), int(f[2])))) for f in nearby_existing
    }
    seen_patch_keys: set[tuple[int, int, int]] = set()
    for t in patch_tris:
        k = tuple(sorted((int(t[0]), int(t[1]), int(t[2]))))
        if k in nearby_tri_keys or k in seen_patch_keys:
            return (
                False,
                "POST_CHECK_NON_MANIFOLD_ROLLBACK",
                "补洞后验检测到重复面片，已自动回滚并跳过以避免坏面",
            )
        seen_patch_keys.add(k)

    # 3. Triangle-triangle self-intersection check:
    # (a) Patch vs nearby existing disjoint triangles
    n_patch = patch_arr.shape[0]
    if nearby_existing.shape[0] > 0:
        for pi in range(n_patch):
            pa, pb, pc = int(patch_arr[pi, 0]), int(patch_arr[pi, 1]), int(patch_arr[pi, 2])
            pmin = p_mins[pi]
            pmax = p_maxs[pi]
            sub_mask = (
                (nearby_maxs[:, 0] >= pmin[0] - 1e-6)
                & (nearby_mins[:, 0] <= pmax[0] + 1e-6)
                & (nearby_maxs[:, 1] >= pmin[1] - 1e-6)
                & (nearby_mins[:, 1] <= pmax[1] + 1e-6)
                & (nearby_maxs[:, 2] >= pmin[2] - 1e-6)
                & (nearby_mins[:, 2] <= pmax[2] + 1e-6)
            )
            cand_idx = np.flatnonzero(sub_mask)
            if cand_idx.size == 0:
                continue
            a0, a1, a2 = patch_verts[pi, 0], patch_verts[pi, 1], patch_verts[pi, 2]
            for ei in cand_idx:
                ea, eb, ec = (
                    int(nearby_existing[ei, 0]),
                    int(nearby_existing[ei, 1]),
                    int(nearby_existing[ei, 2]),
                )
                # Only test vertex-disjoint triangle pairs (adjacent rim triangles meet at vertices/edges)
                if ea in (pa, pb, pc) or eb in (pa, pb, pc) or ec in (pa, pb, pc):
                    continue
                if _triangles_intersect_disjoint(
                    a0, a1, a2, vertices[ea], vertices[eb], vertices[ec]
                ):
                    return (
                        False,
                        "POST_CHECK_SELF_INTERSECTION_ROLLBACK",
                        "补洞后验检测到新补面片与现有表面自交，已自动回滚并跳过以避免坏面",
                    )

    # (b) Patch vs patch disjoint triangles (for non-planar/twisted loops)
    if n_patch >= 3:
        for pi in range(n_patch):
            pa, pb, pc = int(patch_arr[pi, 0]), int(patch_arr[pi, 1]), int(patch_arr[pi, 2])
            pmin = p_mins[pi]
            pmax = p_maxs[pi]
            a0, a1, a2 = patch_verts[pi, 0], patch_verts[pi, 1], patch_verts[pi, 2]
            for pj in range(pi + 1, n_patch):
                qa, qb, qc = int(patch_arr[pj, 0]), int(patch_arr[pj, 1]), int(patch_arr[pj, 2])
                if qa in (pa, pb, pc) or qb in (pa, pb, pc) or qc in (pa, pb, pc):
                    continue
                if (
                    p_maxs[pj, 0] < pmin[0] - 1e-6
                    or p_mins[pj, 0] > pmax[0] + 1e-6
                    or p_maxs[pj, 1] < pmin[1] - 1e-6
                    or p_mins[pj, 1] > pmax[1] + 1e-6
                    or p_maxs[pj, 2] < pmin[2] - 1e-6
                    or p_mins[pj, 2] > pmax[2] + 1e-6
                ):
                    continue
                if _triangles_intersect_disjoint(
                    a0, a1, a2, patch_verts[pj, 0], patch_verts[pj, 1], patch_verts[pj, 2]
                ):
                    return (
                        False,
                        "POST_CHECK_SELF_INTERSECTION_ROLLBACK",
                        "补洞后验检测到补洞面片内部自交，已自动回滚并跳过以避免坏面",
                    )

    # Suppress unused warning while keeping clarity
    _ = patch_v_set
    return True, "FILLED_OK", ""


def _ensure_outward_orientation(comp: trimesh.Trimesh) -> bool:
    """Orient a coherent-winding component outward. Returns True if inverted."""
    verts = np.asarray(comp.vertices, dtype=np.float64)
    faces = np.asarray(comp.faces, dtype=np.int64)
    if faces.shape[0] == 0:
        return False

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
    if location == "unposed":
        return "表面"
    return "侧面"


def _build_local_edge_counts(faces: np.ndarray, loop_vertices: set[int]) -> dict[tuple[int, int], int]:
    """Count undirected edge incidences only for edges touching loop vertices (fast on 500k faces)."""
    if faces.shape[0] == 0 or not loop_vertices:
        return {}
    # Vectorized mask for faces incident to any loop vertex
    max_v = int(np.max(faces)) + 1
    in_loop = np.zeros(max_v, dtype=bool)
    for v in loop_vertices:
        if 0 <= v < max_v:
            in_loop[v] = True
    touch_mask = in_loop[faces[:, 0]] | in_loop[faces[:, 1]] | in_loop[faces[:, 2]]
    sub_faces = faces[touch_mask]
    counts: dict[tuple[int, int], int] = defaultdict(int)
    for f in sub_faces:
        a, b, c = int(f[0]), int(f[1]), int(f[2])
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            counts[key] += 1
    return counts


def _run_repair_core(
    file_path: str,
    scale_factor: float = 1.0,
    options: Mapping[str, Any] | None = None,
    *,
    has_confirmed_pose: bool = False,
    pose_rotation_deg: Sequence[float] | None = None,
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

    # Step 3 & 4: Per-component winding unification, conservative DP hole filling + post-verification, outward normals
    holes_report: list[dict[str, Any]] = []
    repaired_parts: list[trimesh.Trimesh] = []
    filled_patch_meshes: list[trimesh.Trimesh] = []

    normals_fixed = False
    hole_seq = 0
    total_filled_holes = 0
    total_skipped_holes = 0
    total_open_mouth_skipped = 0
    total_rollback_holes = 0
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
            if _unify_winding_fast(comp_work):
                normals_fixed = True

        comp_verts = np.asarray(comp_work.vertices, dtype=np.float64)
        comp_faces = np.asarray(comp_work.faces, dtype=np.int64)
        comp_bbox = _compute_bbox_mm(comp_verts)
        comp_max_dim = max(
            comp_bbox["length_x_mm"], comp_bbox["width_y_mm"], comp_bbox["height_z_mm"], 1e-6
        )

        loops_info = _analyze_boundary_loops(
            comp_verts,
            comp_faces,
            has_confirmed_pose=has_confirmed_pose,
            pose_rotation_deg=pose_rotation_deg,
        )

        # Precompute component triangle AABBs & loop-local edge counts only if we will fill holes
        comp_new_faces: list[tuple[int, int, int]] = []
        working_faces = comp_faces
        working_tri_mins = np.empty((0, 3), dtype=np.float64)
        working_tri_maxs = np.empty((0, 3), dtype=np.float64)
        edge_counts: dict[tuple[int, int], int] = {}
        if opts["fill_holes"] and any(lp["is_simple"] for lp in loops_info):
            w_tris = comp_verts[working_faces]
            working_tri_mins = np.min(w_tris, axis=1)
            working_tri_maxs = np.max(w_tris, axis=1)
            all_loop_verts = {v for lp in loops_info if lp["is_simple"] for v in lp["loop"]}
            edge_counts = _build_local_edge_counts(working_faces, all_loop_verts)

        conservative_suffix = f"（{UNPOSED_CONSERVATIVE_NOTE}）" if not has_confirmed_pose else ""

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
                "pose_aware_mode": "confirmed_pose" if has_confirmed_pose else "unposed_conservative",
            }

            if not opts["fill_holes"]:
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "HOLE_FILL_DISABLED",
                        "reason": f"{loc_zh}破洞（{linfo['edge_count']} 边），未开启自动补洞已跳过{conservative_suffix}",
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
                        "reason": f"{loc_zh}破洞边界复杂（存在交叉或粘连边，{linfo['edge_count']} 边），已跳过以避免产生坏面{conservative_suffix}",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            if linfo["is_open_mouth"] and not opts["fill_open_mouth"]:
                total_skipped_holes += 1
                total_open_mouth_skipped += 1
                reason_text = (
                    f"检测到疑似开放器口（口径约 {linfo['diameter_mm']:.1f} mm，{linfo['edge_count']} 边），{UNPOSED_CONSERVATIVE_NOTE}，默认不封口"
                    if not has_confirmed_pose
                    else f"检测到顶部开放器口（口径约 {linfo['diameter_mm']:.1f} mm，{linfo['edge_count']} 边），默认保留不封口"
                )
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "OPEN_MOUTH_PROTECTED",
                        "reason": reason_text,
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
                        "reason": f"{loc_zh}破洞边数（{linfo['edge_count']} 边）超过安全上限（{opts['max_hole_edges']} 边），已跳过避免生成坏面{conservative_suffix}",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            # Bottom turntable hole exemption applies ONLY when pose is confirmed upright!
            exempt_bottom = has_confirmed_pose and linfo["location"] == "bottom"
            if (
                not linfo["is_open_mouth"]
                and not exempt_bottom
                and linfo["diameter_mm"] > float(opts["max_hole_diameter_ratio"]) * comp_max_dim
            ):
                total_skipped_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "EXCEEDS_DIAMETER_THRESHOLD",
                        "reason": f"{loc_zh}破洞跨度过大（约 {linfo['diameter_mm']:.1f} mm），超过安全修补上限已跳过{conservative_suffix}",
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
                        "reason": f"{loc_zh}破洞无法生成有效修补面，已跳过{conservative_suffix}",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            patch_arr = np.asarray(patch_tris, dtype=np.int64)
            patch_areas, patch_heights = _face_areas_and_heights(comp_verts, patch_arr)
            if bool(np.any(patch_areas <= AREA_EPS_MM2)) or bool(np.any(patch_heights <= DEGEN_HEIGHT_MM)):
                total_skipped_holes += 1
                total_rollback_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": "BAD_PATCH_SKIPPED",
                        "reason": f"{loc_zh}破洞局部几何退化，为避免产生坏面已跳过{conservative_suffix}",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            # Post-fill verification: rollback if non-manifold edges or self-intersection increase!
            post_ok, post_code, post_reason = _verify_hole_patch_post_conditions(
                comp_verts,
                working_faces,
                working_tri_mins,
                working_tri_maxs,
                edge_counts,
                patch_tris,
            )
            if not post_ok:
                total_skipped_holes += 1
                total_rollback_holes += 1
                holes_report.append(
                    {
                        **base_entry,
                        "status": "skipped",
                        "reason_code": post_code,
                        "reason": f"{loc_zh}破洞（{linfo['edge_count']} 边）：{post_reason}{conservative_suffix}",
                        "added_face_count": 0,
                        "filled_area_mm2": 0.0,
                    }
                )
                continue

            # Commit verified patch into working_faces, AABBs, and incremental edge_counts
            patch_area_mm2 = float(np.sum(patch_areas))
            for t in patch_tris:
                a, b, c = int(t[0]), int(t[1]), int(t[2])
                for u, v in ((a, b), (b, c), (c, a)):
                    key = (u, v) if u < v else (v, u)
                    edge_counts[key] = edge_counts.get(key, 0) + 1
            p_tris_pts = comp_verts[patch_arr]
            working_faces = np.vstack([working_faces, patch_arr])
            working_tri_mins = np.vstack([working_tri_mins, np.min(p_tris_pts, axis=1)])
            working_tri_maxs = np.vstack([working_tri_maxs, np.max(p_tris_pts, axis=1)])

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
                        f"已封补开放器口（{linfo['edge_count']} 边，面积 {patch_area_mm2:.1f} mm²）{conservative_suffix}"
                        if linfo["is_open_mouth"]
                        else f"已修补{loc_zh}破洞（{linfo['edge_count']} 边，面积 {patch_area_mm2:.1f} mm²）{conservative_suffix}"
                    ),
                    "added_face_count": len(patch_tris),
                    "filled_area_mm2": round(patch_area_mm2, 2),
                }
            )

        if comp_new_faces:
            comp_work = trimesh.Trimesh(vertices=comp_verts, faces=working_faces, process=False)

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

    after_metrics = compute_mesh_metrics(
        repaired_verts,
        repaired_faces,
        already_welded=bool(opts["remove_duplicates_and_degenerates"]),
    )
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
        "rollback_hole_count": total_rollback_holes,
        "added_hole_faces": total_added_hole_faces,
        "filled_hole_area_mm2": round(total_filled_area_mm2, 2),
        "normals_fixed": bool(
            normals_fixed
            or (not before_metrics["winding_consistent"] and after_metrics["winding_consistent"])
        ),
    }

    warnings: list[str] = []
    if not has_confirmed_pose and len(holes_report) > 0:
        warnings.append(
            f"{UNPOSED_CONSERVATIVE_NOTE}：模型尚未确认摆正方向，不做底面洞上限豁免且不自动封闭疑似器口；如需按精确底面/顶面判定，可先完成摆正。"
        )
    if preserved_part_count > 0:
        warnings.append(
            f"检测到 {preserved_part_count} 个分体部件（如器盖或独立底座），已自动保护保留，未作删除。"
        )
    if total_open_mouth_skipped > 0:
        warnings.append(
            f"检测到 {total_open_mouth_skipped} 处疑似开放器口（如碗口/瓶口），默认保留不封口；如需封口可勾选「封闭开放器口」重新预览。"
        )
    if total_rollback_holes > 0:
        warnings.append(
            f"有 {total_rollback_holes} 处破洞在补洞后验中检测到异常连接或自交，已自动回滚并跳过以避免产生坏面。"
        )
    other_skipped = total_skipped_holes - total_open_mouth_skipped - total_rollback_holes
    if other_skipped > 0:
        warnings.append(
            f"有 {other_skipped} 处破洞因超过安全上限或边界复杂而跳过，避免生成坏面；仍可应用当前清理结果或补扫后再处理。"
        )
    if not after_metrics["is_watertight"] and total_open_mouth_skipped == 0 and total_skipped_holes == 0:
        warnings.append("修复后模型仍存在未封闭边界，请结合 3D 预览核对是否需要补扫。")

    return {
        "parsed": parsed,
        "options": opts,
        "has_confirmed_pose": bool(has_confirmed_pose),
        "pose_aware_mode": "confirmed_pose" if has_confirmed_pose else "unposed_conservative",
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
    *,
    has_confirmed_pose: bool = False,
    pose_rotation_deg: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Read-only mesh health inspection (does not modify files or persist anything)."""
    opts = normalize_repair_options(options)
    parsed = parse_scan_mesh_file(file_path, scale_factor=scale_factor)
    verts = parsed["scaled_vertices"]
    faces = parsed["faces"]
    metrics = compute_mesh_metrics(verts, faces)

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
        _unify_winding_fast(p_work)
        pv = np.asarray(p_work.vertices, dtype=np.float64)
        pf = np.asarray(p_work.faces, dtype=np.int64)
        p_bb = _compute_bbox_mm(pv)
        p_max_dim = max(p_bb["length_x_mm"], p_bb["width_y_mm"], p_bb["height_z_mm"], 1e-6)
        for lp in _analyze_boundary_loops(
            pv,
            pf,
            has_confirmed_pose=has_confirmed_pose,
            pose_rotation_deg=pose_rotation_deg,
        ):
            exempt_bottom = has_confirmed_pose and lp["location"] == "bottom"
            if not lp["is_simple"]:
                non_simple_count += 1
            elif lp["is_open_mouth"]:
                open_mouth_count += 1
            elif (
                lp["edge_count"] > int(opts["max_hole_edges"])
                or (
                    not exempt_bottom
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
        "has_confirmed_pose": bool(has_confirmed_pose),
        "pose_aware_mode": "confirmed_pose" if has_confirmed_pose else "unposed_conservative",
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
    *,
    has_confirmed_pose: bool = False,
    pose_rotation_deg: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Stage A: Non-destructive repair preview (in-memory only, never writes files)."""
    res = _run_repair_core(
        file_path,
        scale_factor=scale_factor,
        options=options,
        has_confirmed_pose=has_confirmed_pose,
        pose_rotation_deg=pose_rotation_deg,
    )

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
        "has_confirmed_pose": res["has_confirmed_pose"],
        "pose_aware_mode": res["pose_aware_mode"],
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
    *,
    has_confirmed_pose: bool = False,
    pose_rotation_deg: Sequence[float] | None = None,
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

    res = _run_repair_core(
        file_path,
        scale_factor=scale_factor,
        options=options,
        has_confirmed_pose=has_confirmed_pose,
        pose_rotation_deg=pose_rotation_deg,
    )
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
        "has_confirmed_pose": res["has_confirmed_pose"],
        "pose_aware_mode": res["pose_aware_mode"],
        "options": res["options"],
        "before": res["before"],
        "after": res["after"],
        "delta": res["delta"],
        "components": res["components"],
        "holes": res["holes"],
        "warnings": res["warnings"],
        "preview_mesh": preview_mesh,
    }
