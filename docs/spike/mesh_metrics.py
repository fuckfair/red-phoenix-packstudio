"""Library-neutral pure-NumPy mesh geometry & topology evaluator (strictly in mm).

Used by the pack-27 mesh repair spike so every candidate library is scored by
the exact same independent criteria rather than self-reported flags.
"""

from __future__ import annotations

import struct
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np


def read_stl(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read a binary STL into welded (V, 3) float64 vertices (mm) and (F, 3) int64 faces."""
    data = path.read_bytes()
    if len(data) < 84:
        raise ValueError(f"STL too short: {path}")
    tri_count = struct.unpack_from("<I", data, 80)[0]
    expected = 84 + tri_count * 50
    if len(data) != expected:
        raise ValueError(f"Expected binary STL length {expected}, got {len(data)}")
    stl_dtype = np.dtype(
        [
            ("normal", "<f4", (3,)),
            ("v0", "<f4", (3,)),
            ("v1", "<f4", (3,)),
            ("v2", "<f4", (3,)),
            ("attr", "<u2"),
        ]
    )
    records = np.frombuffer(data, dtype=stl_dtype, count=tri_count, offset=84)
    tri_verts = np.stack([records["v0"], records["v1"], records["v2"]], axis=1)
    return weld_triangle_soup(tri_verts)


def weld_triangle_soup(
    tri_verts: np.ndarray, quant_mm: float = 1e-4
) -> tuple[np.ndarray, np.ndarray]:
    """Weld (F, 3, 3) triangle soup into indexed (V, 3) float64 and (F, 3) int64."""
    if tri_verts.size == 0:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    flat = np.ascontiguousarray(tri_verts.reshape(-1, 3), dtype=np.float64)
    quant = np.round(flat / quant_mm).astype(np.int64)
    quant_view = np.ascontiguousarray(quant).view(
        np.dtype([("x", np.int64), ("y", np.int64), ("z", np.int64)])
    ).ravel()
    _, first_idx, inverse = np.unique(quant_view, return_index=True, return_inverse=True)
    order = np.argsort(first_idx)
    remap = np.empty_like(order)
    remap[order] = np.arange(order.shape[0], dtype=order.dtype)
    vertices = flat[first_idx[order]]
    faces = remap[inverse].astype(np.int64).reshape(-1, 3)
    return vertices, faces


def write_binary_stl(path: Path, vertices: np.ndarray, faces: np.ndarray, header: str) -> int:
    """Write indexed (V, 3), (F, 3) mesh to binary STL (units: mm)."""
    tris = vertices[faces].astype(np.float32)
    tri_count = int(tris.shape[0])
    v0, v1, v2 = tris[:, 0, :], tris[:, 1, :], tris[:, 2, :]
    normals = np.cross(v1 - v0, v2 - v0)
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = (normals / np.where(norms > 1e-9, norms, 1.0)).astype(np.float32)

    stl_dtype = np.dtype(
        [
            ("normal", "<f4", (3,)),
            ("v0", "<f4", (3,)),
            ("v1", "<f4", (3,)),
            ("v2", "<f4", (3,)),
            ("attr", "<u2"),
        ]
    )
    records = np.zeros(tri_count, dtype=stl_dtype)
    records["normal"] = normals
    records["v0"] = v0.astype("<f4")
    records["v1"] = v1.astype("<f4")
    records["v2"] = v2.astype("<f4")
    records["attr"] = 0

    hdr = header.encode("ascii", errors="ignore")[:80].ljust(80, b" ")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(hdr)
        fh.write(struct.pack("<I", tri_count))
        fh.write(records.tobytes())
    return path.stat().st_size


def weld_indexed_mesh(
    vertices: np.ndarray, faces: np.ndarray, quant_mm: float = 1e-4
) -> tuple[np.ndarray, np.ndarray]:
    """Ensure vertices within quant_mm are welded before topology evaluation."""
    if faces.size == 0:
        return np.asarray(vertices, dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    return weld_triangle_soup(np.asarray(vertices, dtype=np.float64)[faces], quant_mm=quant_mm)


def _count_connected_components(num_vertices: int, faces: np.ndarray) -> int:
    """Count connected components over vertices referenced by faces (pure Python BFS)."""
    if faces.shape[0] == 0:
        return 0
    adj: list[list[int]] = [[] for _ in range(num_vertices)]
    used = np.zeros(num_vertices, dtype=bool)
    for a, b, c in faces:
        ia, ib, ic = int(a), int(b), int(c)
        used[ia] = used[ib] = used[ic] = True
        adj[ia].append(ib)
        adj[ib].append(ia)
        adj[ib].append(ic)
        adj[ic].append(ib)
        adj[ic].append(ia)
        adj[ia].append(ic)

    visited = np.zeros(num_vertices, dtype=bool)
    components = 0
    for v in np.flatnonzero(used):
        iv = int(v)
        if visited[iv]:
            continue
        components += 1
        visited[iv] = True
        q = deque([iv])
        while q:
            cur = q.popleft()
            for nb in adj[cur]:
                if not visited[nb]:
                    visited[nb] = True
                    q.append(nb)
    return components


def evaluate_mesh(
    vertices: np.ndarray,
    faces: np.ndarray,
    reference: dict[str, Any] | None = None,
    area_eps_mm2: float = 1e-8,
) -> dict[str, Any]:
    """Compute comprehensive neutral mesh quality metrics (all lengths in mm)."""
    verts_in = np.asarray(vertices, dtype=np.float64)
    faces_in = np.asarray(faces, dtype=np.int64)

    raw_v_count = int(verts_in.shape[0])
    raw_f_count = int(faces_in.shape[0])
    if raw_f_count == 0 or raw_v_count == 0:
        return {
            "vertex_count": raw_v_count,
            "face_count": raw_f_count,
            "is_watertight": False,
            "error": "EMPTY_MESH",
        }

    # Check degenerate faces BEFORE welding so we see exactly what the candidate output.
    v0 = verts_in[faces_in[:, 0]]
    v1 = verts_in[faces_in[:, 1]]
    v2 = verts_in[faces_in[:, 2]]
    cross = np.cross(v1 - v0, v2 - v0)
    areas = 0.5 * np.linalg.norm(cross, axis=1)
    idx_degen = (
        (faces_in[:, 0] == faces_in[:, 1])
        | (faces_in[:, 1] == faces_in[:, 2])
        | (faces_in[:, 2] == faces_in[:, 0])
    )
    degenerate_faces = int(np.sum(idx_degen | (areas <= area_eps_mm2)))

    # Weld vertices at 1e-4 mm for canonical topology checks (duplicate faces, edges, winding).
    verts, welded_faces = weld_indexed_mesh(verts_in, faces_in, quant_mm=1e-4)

    # Duplicate faces (order-independent vertex triple)
    sorted_tri = np.sort(welded_faces, axis=1)
    tri_view = np.ascontiguousarray(sorted_tri).view(
        np.dtype([("a", np.int64), ("b", np.int64), ("c", np.int64)])
    ).ravel()
    _, tri_counts = np.unique(tri_view, return_counts=True)
    duplicate_faces = int(np.sum(tri_counts[tri_counts > 1] - 1))

    # Filter out index-degenerate faces only for edge incidence stats
    valid_mask = (
        (welded_faces[:, 0] != welded_faces[:, 1])
        & (welded_faces[:, 1] != welded_faces[:, 2])
        & (welded_faces[:, 2] != welded_faces[:, 0])
    )
    wf = welded_faces[valid_mask]

    # Directed and undirected edges
    e01 = wf[:, [0, 1]]
    e12 = wf[:, [1, 2]]
    e20 = wf[:, [2, 0]]
    dir_edges = np.vstack([e01, e12, e20])  # (3F, 2)
    undir_edges = np.sort(dir_edges, axis=1)

    undir_view = np.ascontiguousarray(undir_edges).view(
        np.dtype([("u", np.int64), ("v", np.int64)])
    ).ravel()
    _, u_inv, u_counts = np.unique(undir_view, return_inverse=True, return_counts=True)

    boundary_edges = int(np.sum(u_counts == 1))
    non_manifold_edges = int(np.sum(u_counts > 2))
    is_edge_manifold = non_manifold_edges == 0
    is_watertight = (
        boundary_edges == 0
        and non_manifold_edges == 0
        and duplicate_faces == 0
        and degenerate_faces == 0
        and wf.shape[0] >= 4
    )

    # Winding consistency: for every shared manifold edge (count == 2), the two
    # directed half-edges must run in opposite directions (a->b and b->a).
    dir_view = np.ascontiguousarray(dir_edges).view(
        np.dtype([("u", np.int64), ("v", np.int64)])
    ).ravel()
    _, d_counts = np.unique(dir_view, return_counts=True)
    inconsistent_half_edges = int(np.sum(d_counts > 1))
    winding_consistent = (inconsistent_half_edges == 0) and is_edge_manifold

    # Signed volume (mm^3): positive means outward normals on a closed consistent mesh.
    tv0 = verts[wf[:, 0]]
    tv1 = verts[wf[:, 1]]
    tv2 = verts[wf[:, 2]]
    signed_volume_mm3 = float(np.sum(np.einsum("ij,ij->i", tv0, np.cross(tv1, tv2))) / 6.0)
    outward_normals_ok = winding_consistent and signed_volume_mm3 > 0.0

    # Connected components (count using welded vertices referenced by valid faces)
    components = _count_connected_components(verts.shape[0], wf)

    # Bounding box (mm) over vertices referenced by faces
    used_verts = verts_in[np.unique(faces_in.ravel())]
    mins = np.min(used_verts, axis=0)
    maxs = np.max(used_verts, axis=0)
    dims = maxs - mins

    bbox_mm = {
        "min_x_mm": round(float(mins[0]), 3),
        "min_y_mm": round(float(mins[1]), 3),
        "min_z_mm": round(float(mins[2]), 3),
        "max_x_mm": round(float(maxs[0]), 3),
        "max_y_mm": round(float(maxs[1]), 3),
        "max_z_mm": round(float(maxs[2]), 3),
        "length_x_mm": round(float(dims[0]), 3),
        "width_y_mm": round(float(dims[1]), 3),
        "height_z_mm": round(float(dims[2]), 3),
    }

    result: dict[str, Any] = {
        "vertex_count": raw_v_count,
        "welded_vertex_count": int(verts.shape[0]),
        "face_count": raw_f_count,
        "bbox_mm": bbox_mm,
        "boundary_edges": boundary_edges,
        "non_manifold_edges": non_manifold_edges,
        "is_edge_manifold": is_edge_manifold,
        "is_watertight": is_watertight,
        "connected_components": components,
        "inconsistent_half_edges": inconsistent_half_edges,
        "winding_consistent": winding_consistent,
        "outward_normals_ok": outward_normals_ok,
        "duplicate_faces": duplicate_faces,
        "degenerate_faces": degenerate_faces,
        "signed_volume_mm3": round(signed_volume_mm3, 2),
    }

    if reference is not None:
        ref_b = reference["bbox_mm"]
        dim_diffs = [
            abs(bbox_mm["length_x_mm"] - ref_b["length_x_mm"]),
            abs(bbox_mm["width_y_mm"] - ref_b["width_y_mm"]),
            abs(bbox_mm["height_z_mm"] - ref_b["height_z_mm"]),
        ]
        bound_diffs = [
            abs(bbox_mm[k] - ref_b[k])
            for k in ("min_x_mm", "min_y_mm", "min_z_mm", "max_x_mm", "max_y_mm", "max_z_mm")
        ]
        result["bbox_dim_max_dev_mm"] = round(max(dim_diffs), 3)
        result["bbox_bound_max_dev_mm"] = round(max(bound_diffs), 3)
        ref_vol = abs(float(reference.get("signed_volume_mm3", 0.0)))
        if ref_vol > 1e-6:
            result["volume_err_pct"] = round(
                abs(abs(signed_volume_mm3) - ref_vol) / ref_vol * 100.0, 3
            )
        else:
            result["volume_err_pct"] = None

    return result
