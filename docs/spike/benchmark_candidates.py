"""Benchmark candidate 3D mesh repair libraries on synthetic defective scan meshes (mm).

Supports running a single candidate inside its own isolated Python virtual environment:
    python docs/spike/benchmark_candidates.py \\
        --candidate pymeshlab \\
        --manifest /path/to/manifest.json \\
        --out-json /path/to/result_pymeshlab.json

Supported candidates:
- trimesh_default : trimesh + networkx using default fill_holes(use_fan=False)
- trimesh_fan     : trimesh + networkx using fill_holes(use_fan=True)
- trimesh_dp      : trimesh + networkx + Liepa (2003) min-area DP hole triangulation (pure NumPy)
- pymeshlab       : PyMeshLab VCGlib filter pipeline
- pymeshfix       : PyMeshFix (Marco Attene MeshFix v2.1)
- open3d          : Open3D legacy cleanup + Tensor API fill_holes()
- libigl          : libigl cleanup + largest component + bfs_orient (no built-in hole filler)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from mesh_metrics import evaluate_mesh, read_stl


# ---------------------------------------------------------------------------
# Pure-NumPy Liepa (2003) minimum-area dynamic programming hole filler
# (used by trimesh_dp to evaluate augmenting trimesh without GPL/heavy C++ libs)
# ---------------------------------------------------------------------------


def _extract_oriented_boundary_loops(faces: np.ndarray) -> list[list[int]]:
    """Extract ordered boundary loops from a winding-consistent manifold mesh.

    For each boundary half-edge (u -> v) whose twin (v -> u) does not exist,
    the hole-closing faces must run in the opposite direction (v -> u) so every
    edge is shared with opposite orientation.
    """
    e01 = faces[:, [0, 1]]
    e12 = faces[:, [1, 2]]
    e20 = faces[:, [2, 0]]
    directed = np.vstack([e01, e12, e20])

    # Build set of directed half-edges; boundary half-edges have no reverse twin.
    dir_set = {(int(u), int(v)) for u, v in directed}
    # Reverse each boundary half-edge so walking next_map traces the hole loop
    # in the exact winding order required by the new hole-filling triangles.
    next_map: dict[int, list[int]] = defaultdict(list)
    for u, v in dir_set:
        if (v, u) not in dir_set:
            next_map[v].append(u)

    loops: list[list[int]] = []
    # Consume all directed edges in next_map
    while True:
        start = None
        for node, outs in next_map.items():
            if outs:
                start = node
                break
        if start is None:
            break

        loop = [start]
        curr = next_map[start].pop()
        guard = 0
        max_steps = sum(len(v) for v in next_map.values()) + 4
        while curr != start and guard <= max_steps:
            guard += 1
            loop.append(curr)
            outs = next_map.get(curr)
            if not outs:
                break
            curr = outs.pop()
        if curr == start and len(loop) >= 3:
            loops.append(loop)
    return loops


def _triangulate_loop_min_area_dp(vertices: np.ndarray, loop: list[int]) -> list[tuple[int, int, int]]:
    """Minimum-area 3D polygon triangulation via O(n^3) dynamic programming (Barequet & Sharir / Liepa).

    Vectorized over inner split vertex k using NumPy for fast execution even on 128-edge holes.
    Falls back cleanly for degenerate/collinear spans.
    """
    n = len(loop)
    if n < 3:
        return []
    if n == 3:
        return [(loop[0], loop[1], loop[2])]

    pts = vertices[np.asarray(loop, dtype=np.int64)]  # (n, 3)

    # Fast exact path for planar, roughly star-shaped/convex holes (e.g. turntable bottom cap):
    # Still use DP for n <= 160 so even concave planar holes (like L-shaped holes) get valid
    # minimum-area triangulation without self-overlap!
    weight = np.zeros((n, n), dtype=np.float64)
    split = np.full((n, n), -1, dtype=np.int32)

    # Precompute pairwise edge vectors? Better: vectorize over k = i+1 .. j-1 for each (i, j)
    for length in range(2, n):
        for i in range(0, n - length):
            j = i + length
            ks = np.arange(i + 1, j, dtype=np.int32)
            # Triangle (i, k, j) area = 0.5 * ||(p_k - p_i) x (p_j - p_i)||
            e1 = pts[ks] - pts[i]  # (m, 3)
            e2 = pts[j] - pts[i]  # (3,)
            cross = np.cross(e1, e2)  # (m, 3)
            areas = 0.5 * np.linalg.norm(cross, axis=1)
            # Heavily penalize collinear / near-zero-area triangles so DP avoids
            # degenerate slivers along straight hole rims (Liepa 2003 quality guard).
            tri_cost = np.where(areas > 1e-6, areas, 1e12)
            costs = weight[i, ks] + weight[ks, j] + tri_cost
            best_rel = int(np.argmin(costs))
            weight[i, j] = float(costs[best_rel])
            split[i, j] = int(ks[best_rel])

    # Reconstruct triangles iteratively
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


def _repair_trimesh_common(stl_path: Path, hole_mode: str) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    import trimesh

    mesh = trimesh.load(str(stl_path), force="mesh", process=True)
    if not isinstance(mesh, trimesh.Trimesh):
        raise RuntimeError(f"Expected Trimesh, got {type(mesh)}")

    # 1. Remove duplicate & degenerate faces, weld vertices
    mesh.merge_vertices()
    mesh.update_faces(mesh.unique_faces())
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.remove_unreferenced_vertices()

    # 2. Remove floating fragments: keep largest connected component by face count
    parts = mesh.split(only_watertight=False)
    if len(parts) > 1:
        mesh = max(parts, key=lambda p: len(p.faces))

    # 3. Unify face winding BEFORE hole filling so boundary half-edges are coherent
    trimesh.repair.fix_winding(mesh)

    extra_info: dict[str, Any] = {"hole_mode": hole_mode}
    if hole_mode == "default":
        filled = trimesh.repair.fill_holes(mesh, use_fan=False)
        extra_info["fill_holes_returned"] = bool(filled)
    elif hole_mode == "fan":
        filled = trimesh.repair.fill_holes(mesh, use_fan=True)
        extra_info["fill_holes_returned"] = bool(filled)
    elif hole_mode == "dp":
        # Ensure consistent outward winding before extracting boundary loops
        loops = _extract_oriented_boundary_loops(np.asarray(mesh.faces, dtype=np.int64))
        extra_info["boundary_loops_found"] = len(loops)
        extra_info["boundary_loop_sizes"] = [len(lp) for lp in loops]
        new_faces: list[tuple[int, int, int]] = []
        verts_f64 = np.asarray(mesh.vertices, dtype=np.float64)
        for lp in loops:
            if len(lp) <= 256:
                new_faces.extend(_triangulate_loop_min_area_dp(verts_f64, lp))
        if new_faces:
            combined_faces = np.vstack([mesh.faces, np.asarray(new_faces, dtype=np.int64)])
            mesh = trimesh.Trimesh(vertices=mesh.vertices, faces=combined_faces, process=False)
            mesh.update_faces(mesh.nondegenerate_faces())
            mesh.remove_unreferenced_vertices()
        extra_info["added_hole_faces"] = len(new_faces)
    else:
        raise ValueError(f"Unknown hole_mode: {hole_mode}")

    # 4. Final winding + outward normal check
    trimesh.repair.fix_normals(mesh, multibody=False)
    if mesh.is_watertight and mesh.volume < 0:
        mesh.invert()

    return (
        np.asarray(mesh.vertices, dtype=np.float64),
        np.asarray(mesh.faces, dtype=np.int64),
        extra_info,
    )


def _repair_pymeshlab(stl_path: Path) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    import pymeshlab

    ms = pymeshlab.MeshSet()
    ms.load_new_mesh(str(stl_path))

    # 1. Clean vertices, duplicate faces, zero-area null faces, non-manifold edges/vertices
    ms.meshing_remove_duplicate_vertices()
    ms.meshing_remove_duplicate_faces()
    ms.meshing_remove_null_faces()
    ms.meshing_repair_non_manifold_edges()
    ms.meshing_repair_non_manifold_vertices()

    # 2. Keep largest connected component by splitting & selecting max-face mesh
    ms.generate_splitting_by_connected_components(delete_source_mesh=True)
    # Note: after deleting mesh id 0, remaining mesh IDs are non-zero (e.g. 1..N).
    mesh_ids = [i for i in range(1, ms.mesh_number() + 2) if ms.mesh_id_exists(i)]
    best_id = mesh_ids[0]
    best_faces = -1
    for mid in mesh_ids:
        ms.set_current_mesh(mid)
        fn = ms.current_mesh().face_number()
        if fn > best_faces:
            best_faces = fn
            best_id = mid
    ms.set_current_mesh(best_id)

    # 3. Coherent orientation before closing holes
    ms.meshing_re_orient_faces_coherently()

    # 4. Close holes (allow up to 256-edge holes like 128-edge dense bottom cap).
    # Note: selfintersection=True skipped a 4-edge collinear-rim pinhole on bottle_std;
    # selfintersection=False closes all 3 holes cleanly across all cases.
    ms.meshing_close_holes(maxholesize=256, selfintersection=False, refinehole=False)

    # 5. Re-orient coherently and ensure outward orientation
    ms.meshing_re_orient_faces_coherently()
    cm = ms.current_mesh()
    verts = np.asarray(cm.vertex_matrix(), dtype=np.float64)
    faces = np.asarray(cm.face_matrix(), dtype=np.int64)
    # Check signed volume; invert if inward
    v0, v1, v2 = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    if signed_vol < 0.0:
        ms.meshing_invert_face_orientation()
        cm = ms.current_mesh()
        verts = np.asarray(cm.vertex_matrix(), dtype=np.float64)
        faces = np.asarray(cm.face_matrix(), dtype=np.int64)

    return verts, faces, {"components_split": ms.mesh_number()}


def _repair_pymeshfix(stl_path: Path) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    import pymeshfix

    verts_in, faces_in = read_stl(stl_path)
    mfix = pymeshfix.MeshFix(verts_in, faces_in)
    mfix.repair(joincomp=False, remove_smallest_components=True)
    verts = np.asarray(mfix.points, dtype=np.float64)
    faces = np.asarray(mfix.faces, dtype=np.int64)
    return verts, faces, {}


def _repair_open3d(stl_path: Path, use_tensor_fill: bool = True) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    import open3d as o3d

    mesh = o3d.io.read_triangle_mesh(str(stl_path))

    # 1. Legacy mesh cleanup
    mesh.remove_duplicated_vertices()
    mesh.remove_duplicated_triangles()
    mesh.remove_degenerate_triangles()
    mesh.remove_non_manifold_edges()

    # 2. Keep largest connected triangle cluster
    tri_clusters, cluster_n_tris, _ = mesh.cluster_connected_triangles()
    tri_clusters = np.asarray(tri_clusters)
    cluster_n_tris = np.asarray(cluster_n_tris)
    if len(cluster_n_tris) > 1:
        largest_cluster = int(np.argmax(cluster_n_tris))
        mesh.remove_triangles_by_mask(tri_clusters != largest_cluster)
        mesh.remove_unreferenced_vertices()

    # 3. Optional Tensor API fill_holes() (VTK-backed in Open3D)
    if use_tensor_fill:
        tmesh = o3d.t.geometry.TriangleMesh.from_legacy(mesh)
        tmesh = tmesh.fill_holes(hole_size=1000.0)
        mesh = tmesh.to_legacy()

    # 4. Post-cleanup & triangle orientation
    mesh.remove_duplicated_vertices()
    mesh.remove_duplicated_triangles()
    mesh.remove_degenerate_triangles()
    mesh.remove_unreferenced_vertices()
    oriented_ok = bool(mesh.orient_triangles())

    verts = np.asarray(mesh.vertices, dtype=np.float64)
    faces = np.asarray(mesh.triangles, dtype=np.int64)
    # Check signed volume for outward normal consistency
    v0, v1, v2 = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    inverted = False
    if signed_vol < 0.0:
        faces = faces[:, [0, 2, 1]]
        inverted = True

    return verts, faces, {
        "use_tensor_fill": use_tensor_fill,
        "orient_triangles_returned": oriented_ok,
        "volume_inverted": inverted,
    }


def _repair_libigl(stl_path: Path) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    import igl

    verts_in, faces_in = read_stl(stl_path)

    # 1. Weld duplicate vertices
    sv, _, _, sf = igl.remove_duplicate_vertices(verts_in, faces_in, 1e-4)
    sv = np.asarray(sv, dtype=np.float64)
    sf = np.asarray(sf, dtype=np.int64)

    # 2. Remove degenerate & duplicate faces
    valid = (sf[:, 0] != sf[:, 1]) & (sf[:, 1] != sf[:, 2]) & (sf[:, 2] != sf[:, 0])
    sf = sf[valid]
    areas = 0.5 * np.linalg.norm(np.cross(sv[sf[:, 1]] - sv[sf[:, 0]], sv[sf[:, 2]] - sv[sf[:, 0]]), axis=1)
    sf = sf[areas > 1e-8]
    sorted_sf = np.sort(sf, axis=1)
    tri_view = np.ascontiguousarray(sorted_sf).view(
        np.dtype([("a", np.int64), ("b", np.int64), ("c", np.int64)])
    ).ravel()
    _, unique_idx = np.unique(tri_view, return_index=True)
    sf = sf[np.sort(unique_idx)]

    # 3. Keep largest connected component via igl.facet_components
    fc_out = igl.facet_components(sf)
    comp_ids = np.asarray(fc_out[1] if isinstance(fc_out, tuple) else fc_out)
    uniq_c, counts_c = np.unique(comp_ids, return_counts=True)
    largest_c = uniq_c[int(np.argmax(counts_c))]
    sf = sf[comp_ids == largest_c]

    # Compact unused vertices
    used_v, inv = np.unique(sf.ravel(), return_inverse=True)
    sv = sv[used_v]
    sf = inv.reshape(-1, 3).astype(np.int64)

    # 4. Orient faces consistently via bfs_orient (note: libigl has NO built-in hole filler)
    sf_oriented, _ = igl.bfs_orient(sf)
    sf_oriented = np.asarray(sf_oriented, dtype=np.int64)

    # Outward check
    v0, v1, v2 = sv[sf_oriented[:, 0]], sv[sf_oriented[:, 1]], sv[sf_oriented[:, 2]]
    signed_vol = float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0)
    if signed_vol < 0.0:
        sf_oriented = sf_oriented[:, [0, 2, 1]]

    return sv, sf_oriented, {"note": "libigl has no built-in hole-filling operator"}


def _measure_import(candidate: str) -> tuple[float, str]:
    import importlib.metadata

    t0 = time.perf_counter()
    if candidate.startswith("trimesh"):
        import networkx
        import trimesh

        ver = f"trimesh {trimesh.__version__} + networkx {networkx.__version__}"
    elif candidate == "pymeshlab":
        import pymeshlab

        ver = f"pymeshlab {importlib.metadata.version('pymeshlab')}"
    elif candidate == "pymeshfix":
        import pymeshfix

        ver = f"pymeshfix {pymeshfix.__version__}"
    elif candidate.startswith("open3d"):
        import open3d as o3d

        ver = f"open3d {o3d.__version__}"
    elif candidate == "libigl":
        import igl

        ver = f"libigl {importlib.metadata.version('libigl')}"
    else:
        raise ValueError(f"Unknown candidate: {candidate}")
    return round((time.perf_counter() - t0) * 1000.0, 2), ver


def run_candidate(candidate: str, manifest: dict[str, Any]) -> dict[str, Any]:
    import_ms, lib_version = _measure_import(candidate)
    results: dict[str, Any] = {
        "candidate": candidate,
        "library_version": lib_version,
        "python_version": sys.version.split()[0],
        "import_ms": import_ms,
        "cases": {},
    }

    runners = {
        "trimesh_default": lambda p: _repair_trimesh_common(p, "default"),
        "trimesh_fan": lambda p: _repair_trimesh_common(p, "fan"),
        "trimesh_dp": lambda p: _repair_trimesh_common(p, "dp"),
        "pymeshlab": _repair_pymeshlab,
        "pymeshfix": _repair_pymeshfix,
        "open3d_tensor": lambda p: _repair_open3d(p, use_tensor_fill=True),
        "open3d_legacy": lambda p: _repair_open3d(p, use_tensor_fill=False),
        "libigl": _repair_libigl,
    }
    runner = runners[candidate]

    for case_name, info in manifest["cases"].items():
        broken_stl = Path(info["broken_stl"])
        clean_ref = info["clean_metrics"]
        t0 = time.perf_counter()
        try:
            verts, faces, extra = runner(broken_stl)
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            metrics = evaluate_mesh(verts, faces, reference=clean_ref)
            results["cases"][case_name] = {
                "ok": True,
                "elapsed_ms": elapsed_ms,
                "metrics": metrics,
                "extra": extra,
            }
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            results["cases"][case_name] = {
                "ok": False,
                "elapsed_ms": elapsed_ms,
                "error": f"{type(exc).__name__}: {exc}",
            }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark a mesh repair candidate.")
    parser.add_argument(
        "--candidate",
        required=True,
        choices=[
            "trimesh_default",
            "trimesh_fan",
            "trimesh_dp",
            "pymeshlab",
            "pymeshfix",
            "open3d_tensor",
            "open3d_legacy",
            "libigl",
        ],
    )
    parser.add_argument("--manifest", required=True, help="Path to manifest.json from generate_defective_meshes.py")
    parser.add_argument("--out-json", default="", help="Optional path to write JSON benchmark result.")
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    res = run_candidate(args.candidate, manifest)
    if args.out_json:
        out_p = Path(args.out_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"=== {res['candidate']} ({res['library_version']}, Py {res['python_version']}, import={res['import_ms']} ms) ===")
    for cname, cres in res["cases"].items():
        if not cres["ok"]:
            print(f"  {cname:20s}: ERROR ({cres['elapsed_ms']} ms) -> {cres['error']}")
            continue
        m = cres["metrics"]
        b = m["bbox_mm"]
        print(
            f"  {cname:20s}: {cres['elapsed_ms']:7.1f} ms | V={m['vertex_count']:6d} F={m['face_count']:6d} | "
            f"wt={str(m['is_watertight']):5s} bnd={m['boundary_edges']:3d} nm={m['non_manifold_edges']:3d} "
            f"comp={m['connected_components']} out={str(m['outward_normals_ok']):5s} "
            f"dup={m['duplicate_faces']} deg={m['degenerate_faces']} | "
            f"bbox_dev={m['bbox_dim_max_dev_mm']:5.2f}mm vol_err={m['volume_err_pct']}% "
            f"({b['length_x_mm']:.1f}x{b['width_y_mm']:.1f}x{b['height_z_mm']:.1f})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
