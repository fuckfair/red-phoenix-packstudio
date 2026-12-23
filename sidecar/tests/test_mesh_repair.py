"""Unit and downstream integration tests for conservative 3D scan mesh repair (mm)."""

from __future__ import annotations

import hashlib
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from packstudio_sidecar.mesh_pose import (
    apply_pose_rotation,
    pose_from_three_points,
    rotation_matrix_from_xyz_deg,
    suggest_scan_model_pose,
)
from packstudio_sidecar.mesh_repair import (
    inspect_scan_mesh_health,
    preview_repair_scan_model,
    repair_scan_mesh_to_file,
)
from packstudio_sidecar.mesh_slice import generate_scan_model_layer_plan
from packstudio_sidecar.scan_model import ScanModelError, _write_binary_stl
from packstudio_sidecar.server import handle_request

REPO_ROOT = Path(__file__).resolve().parents[2]
SPIKE_DIR = REPO_ROOT / "docs" / "spike"
if str(SPIKE_DIR) not in sys.path:
    sys.path.insert(0, str(SPIKE_DIR))

from generate_defective_meshes import (  # noqa: E402
    _make_octahedron_fragment,
    build_bottle_mesh,
    generate_all_cases,
)
from mesh_metrics import evaluate_mesh, read_stl  # noqa: E402


def _write_indexed_stl(path: Path, vertices: np.ndarray, faces: np.ndarray) -> Path:
    tris = vertices[faces].astype(np.float32)
    _write_binary_stl(path, tris, "PackStudio Test Mesh (mm)")
    return path


def _build_open_bowl_with_bottom_hole(
    radius_mm: float = 90.0,
    height_mm: float = 60.0,
    n_theta: int = 48,
    n_rings: int = 12,
) -> tuple[np.ndarray, np.ndarray]:
    """Single-walled open bowl: open top rim (diameter 180 mm) + turntable bottom hole."""
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    cos_t = np.cos(thetas)
    sin_t = np.sin(thetas)

    rings: list[np.ndarray] = []
    for i in range(n_rings):
        t = i / float(n_rings - 1)
        z = t * height_mm
        # Foot ring radius 36 mm flaring out to 90 mm rim
        r = radius_mm * (0.40 + 0.60 * math.sqrt(t))
        ring = np.column_stack([r * cos_t, r * sin_t, np.full(n_theta, z, dtype=np.float64)])
        rings.append(ring)

    verts = np.vstack(rings)
    faces: list[tuple[int, int, int]] = []
    for r_idx in range(n_rings - 1):
        b0 = r_idx * n_theta
        b1 = (r_idx + 1) * n_theta
        for s in range(n_theta):
            sn = (s + 1) % n_theta
            faces.append((b0 + s, b0 + sn, b1 + sn))
            faces.append((b0 + s, b1 + sn, b1 + s))

    # Intentionally leave BOTH bottom cap (turntable blind spot) AND top rim (open bowl mouth) open!
    return verts, np.asarray(faces, dtype=np.int64)


def _build_closed_cylinder(
    center_xy: tuple[float, float],
    z_min: float,
    z_max: float,
    radius_mm: float,
    n_theta: int = 36,
) -> tuple[np.ndarray, np.ndarray]:
    """Watertight closed cylinder (e.g. a detached jar lid)."""
    cx, cy = center_xy
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    bot = np.column_stack(
        [cx + radius_mm * np.cos(thetas), cy + radius_mm * np.sin(thetas), np.full(n_theta, z_min)]
    )
    top = np.column_stack(
        [cx + radius_mm * np.cos(thetas), cy + radius_mm * np.sin(thetas), np.full(n_theta, z_max)]
    )
    bot_c = np.array([[cx, cy, z_min]], dtype=np.float64)
    top_c = np.array([[cx, cy, z_max]], dtype=np.float64)
    verts = np.vstack([bot, top, bot_c, top_c])
    bot_c_idx = 2 * n_theta
    top_c_idx = bot_c_idx + 1

    faces: list[tuple[int, int, int]] = []
    for s in range(n_theta):
        sn = (s + 1) % n_theta
        faces.append((s, sn, n_theta + sn))
        faces.append((s, n_theta + sn, n_theta + s))
        faces.append((bot_c_idx, sn, s))
        faces.append((top_c_idx, n_theta + s, n_theta + sn))
    return verts, np.asarray(faces, dtype=np.int64)


class TestMeshRepair(unittest.TestCase):
    def test_three_spike_defective_meshes_watertight_zero_bbox_dev(self) -> None:
        """All 3 pack-27 synthetic defective models reach 100% watertight & 0.000 mm bbox deviation."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = generate_all_cases(root)

            for case_name in ("bottle_std", "ornament_irregular", "bottle_dense"):
                info = manifest["cases"][case_name]
                broken_path = Path(info["broken_stl"])
                clean_ref = info["clean_metrics"]
                orig_sha = hashlib.sha256(broken_path.read_bytes()).hexdigest()

                health = inspect_scan_mesh_health(str(broken_path))
                self.assertTrue(health["needs_repair"], case_name)
                self.assertEqual(health["issues"]["floating_fragment_count"], 3, case_name)

                preview = preview_repair_scan_model(str(broken_path), include_preview=True)
                self.assertFalse(preview["persisted"])
                self.assertFalse(preview["before"]["is_watertight"])
                self.assertTrue(preview["after"]["is_watertight"], case_name)
                self.assertEqual(preview["delta"]["removed_fragment_count"], 3, case_name)
                self.assertEqual(preview["delta"]["filled_hole_count"], 3, case_name)
                self.assertGreater(preview["delta"]["filled_hole_area_mm2"], 0.0, case_name)
                self.assertIsNotNone(preview["preview_mesh"])
                self.assertIsNotNone(preview["before_preview_mesh"])
                self.assertIsNotNone(preview["highlight_overlays"]["filled_holes_mesh"])
                self.assertIsNotNone(preview["highlight_overlays"]["removed_fragments_mesh"])

                repaired_path = root / f"{case_name}_repaired.stl"
                saved = repair_scan_mesh_to_file(str(broken_path), str(repaired_path))
                self.assertTrue(saved["persisted"])
                self.assertTrue(repaired_path.is_file())

                # Original file is NEVER modified
                self.assertEqual(
                    hashlib.sha256(broken_path.read_bytes()).hexdigest(),
                    orig_sha,
                    f"{case_name} original file mutated!",
                )

                # Independent neutral pure-NumPy evaluator verification
                rv, rf = read_stl(repaired_path)
                ev = evaluate_mesh(rv, rf, reference=clean_ref)
                self.assertTrue(ev["is_watertight"], f"{case_name}: {ev}")
                self.assertEqual(ev["boundary_edges"], 0, case_name)
                self.assertEqual(ev["non_manifold_edges"], 0, case_name)
                self.assertEqual(ev["duplicate_faces"], 0, case_name)
                self.assertEqual(ev["degenerate_faces"], 0, case_name)
                self.assertEqual(ev["connected_components"], 1, case_name)
                self.assertTrue(ev["outward_normals_ok"], case_name)
                self.assertAlmostEqual(ev["bbox_dim_max_dev_mm"], 0.0, places=3, msg=case_name)
                self.assertAlmostEqual(ev["bbox_bound_max_dev_mm"], 0.0, places=3, msg=case_name)

    def test_open_bowl_mouth_protected_by_default_and_fillable_when_opted_in(self) -> None:
        """Open bowl rim is NOT filled by default; bottom turntable hole IS filled. Opt-in closes rim."""
        with tempfile.TemporaryDirectory() as td:
            bowl_path = _write_indexed_stl(
                Path(td) / "open_bowl.stl",
                *_build_open_bowl_with_bottom_hole(radius_mm=90.0, height_mm=60.0, n_theta=48),
            )

            # Default: fill_open_mouth=False
            prev_default = preview_repair_scan_model(str(bowl_path), include_preview=False)
            self.assertEqual(prev_default["delta"]["filled_hole_count"], 1)
            self.assertEqual(prev_default["delta"]["open_mouth_skipped_count"], 1)
            self.assertFalse(prev_default["after"]["is_watertight"])
            self.assertEqual(prev_default["after"]["boundary_edges"], 48)
            skipped = [h for h in prev_default["holes"] if h["status"] == "skipped"]
            self.assertEqual(len(skipped), 1)
            self.assertTrue(skipped[0]["is_open_mouth"])
            self.assertEqual(skipped[0]["reason_code"], "OPEN_MOUTH_PROTECTED")

            # Opt-in: fill_open_mouth=True
            prev_opt_in = preview_repair_scan_model(
                str(bowl_path),
                options={"fill_open_mouth": True},
                include_preview=False,
            )
            self.assertEqual(prev_opt_in["delta"]["filled_hole_count"], 2)
            self.assertEqual(prev_opt_in["delta"]["open_mouth_skipped_count"], 0)
            self.assertTrue(prev_opt_in["after"]["is_watertight"])
            self.assertEqual(prev_opt_in["after"]["boundary_edges"], 0)

    def test_separate_jar_lid_protected_while_floating_fragments_removed(self) -> None:
        """A separate jar lid (分体罐盖) must NOT be deleted; small distant floating fragments ARE removed."""
        with tempfile.TemporaryDirectory() as td:
            body_v, body_f, _ = build_bottle_mesh(120.0, 120.0, 200.0, radial_segments=48, num_rings=16)
            # Separate jar lid sitting 12 mm above jar mouth (radius 38 mm, height 24 mm -> 76x76x24 mm)
            lid_v, lid_f = _build_closed_cylinder(
                center_xy=(0.0, 0.0), z_min=212.0, z_max=236.0, radius_mm=38.0, n_theta=36
            )
            # Two small distant floating scan-noise fragments
            frag1_v, frag1_f = _make_octahedron_fragment(np.array([95.0, 0.0, 80.0]), radius_mm=3.0)
            frag2_v, frag2_f = _make_octahedron_fragment(np.array([-90.0, 85.0, 140.0]), radius_mm=3.5)

            verts = np.vstack([body_v, lid_v, frag1_v, frag2_v])
            off1 = body_v.shape[0]
            off2 = off1 + lid_v.shape[0]
            off3 = off2 + frag1_v.shape[0]
            faces = np.vstack([body_f, lid_f + off1, frag1_f + off2, frag2_f + off3])

            jar_path = _write_indexed_stl(Path(td) / "jar_with_lid.stl", verts, faces)
            prev = preview_repair_scan_model(str(jar_path), include_preview=False)

            self.assertEqual(prev["delta"]["removed_fragment_count"], 2)
            self.assertEqual(prev["delta"]["preserved_part_count"], 1)
            self.assertEqual(prev["after"]["connected_components"], 2)
            self.assertTrue(prev["after"]["is_watertight"])

            # Verify component report explicitly lists main, protected lid, and removed fragments
            roles = [(c["role"], c["action"]) for c in prev["components"]]
            self.assertEqual(roles.count(("main", "kept")), 1)
            self.assertEqual(roles.count(("preserved_part", "kept")), 1)
            self.assertEqual(roles.count(("removed_fragment", "removed")), 2)
            # Z height must preserve the lid (max Z = 236 mm), while X/Y shrink back to 120 mm!
            self.assertAlmostEqual(prev["after"]["bbox_mm"]["max_z_mm"], 236.0, delta=0.1)
            self.assertAlmostEqual(prev["after"]["bbox_mm"]["length_x_mm"], 120.0, delta=0.1)

    def test_over_threshold_and_non_simple_holes_skipped_with_report(self) -> None:
        """Holes exceeding max_hole_edges OR non-simple pinched figure-8 boundaries are skipped safely."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. Over-threshold hole: bottle bottom hole has 64 edges, set max_hole_edges=32
            v, f, meta = build_bottle_mesh(120.0, 120.0, 240.0, radial_segments=64, num_rings=16)
            tags = meta["face_tags"]
            keep_mask = np.array([reg != "bottom" for reg, _, _ in tags], dtype=bool)
            over_path = _write_indexed_stl(root / "over_threshold.stl", v, f[keep_mask])

            prev_over = preview_repair_scan_model(
                str(over_path),
                options={"max_hole_edges": 32},
                include_preview=False,
            )
            self.assertEqual(prev_over["delta"]["filled_hole_count"], 0)
            self.assertEqual(prev_over["delta"]["skipped_hole_count"], 1)
            self.assertEqual(prev_over["holes"][0]["status"], "skipped")
            self.assertEqual(prev_over["holes"][0]["reason_code"], "EXCEEDS_EDGE_THRESHOLD")
            self.assertEqual(prev_over["after"]["face_count"], prev_over["before"]["face_count"])

            # 2. Non-simple pinched (figure-8) hole: remove two diagonal quads sharing a single corner vertex
            pinch_mask = np.ones(f.shape[0], dtype=bool)
            for idx, (reg, r, s) in enumerate(tags):
                if reg == "side" and ((r == 6 and s == 10) or (r == 7 and s == 11)):
                    pinch_mask[idx] = False
            pinch_path = _write_indexed_stl(root / "pinched_hole.stl", v, f[pinch_mask])

            prev_pinch = preview_repair_scan_model(str(pinch_path), include_preview=False)
            self.assertEqual(prev_pinch["delta"]["filled_hole_count"], 0)
            self.assertEqual(prev_pinch["delta"]["skipped_hole_count"], 1)
            self.assertFalse(prev_pinch["holes"][0]["is_simple"])
            self.assertEqual(prev_pinch["holes"][0]["status"], "skipped")
            self.assertEqual(prev_pinch["holes"][0]["reason_code"], "NON_SIMPLE_BOUNDARY")
            # Must not force-fill any bad faces
            self.assertEqual(prev_pinch["delta"]["added_hole_faces"], 0)
            self.assertEqual(prev_pinch["after"]["non_manifold_edges"], 0)

    def test_refuses_in_place_overwrite_of_source_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            v, f, _ = build_bottle_mesh(120.0, 120.0, 240.0, radial_segments=32, num_rings=12)
            src = _write_indexed_stl(Path(td) / "source.stl", v, f)
            with self.assertRaises(ScanModelError) as ctx:
                repair_scan_mesh_to_file(str(src), str(src))
            self.assertEqual(ctx.exception.code, "IMMUTABLE_SOURCE_FILE")

    def test_downstream_repair_to_pose_three_point_and_slice_pipeline(self) -> None:
        """Full end-to-end geometry closure: broken tilted bottle -> repair -> pose -> 3-point -> slice."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = generate_all_cases(root)
            broken_stl = Path(manifest["cases"]["bottle_std"]["broken_stl"])

            # Tilt the broken mesh by 25 deg around X so pose step genuinely uprights it
            bv, bf = read_stl(broken_stl)
            rot_tilt = rotation_matrix_from_xyz_deg(25.0, -12.0, 0.0)
            tilted_v = bv @ rot_tilt.T
            tilted_broken = _write_indexed_stl(root / "bottle_tilted_broken.stl", tilted_v, bf)

            # 1. Repair to new file
            repaired_stl = root / "bottle_tilted_repaired.stl"
            rep = repair_scan_mesh_to_file(str(tilted_broken), str(repaired_stl))
            self.assertTrue(rep["after"]["is_watertight"])
            self.assertEqual(rep["delta"]["removed_fragment_count"], 3)
            self.assertEqual(rep["delta"]["filled_hole_count"], 3)

            # 2. Auto pose suggestion on repaired mesh -> uprights back to 120 x 120 x 240 mm
            sugg = suggest_scan_model_pose(str(repaired_stl), include_preview=False)
            angles = sugg["angles_deg"]
            after_bb = sugg["after_bbox_mm"]
            self.assertAlmostEqual(after_bb["length_x_mm"], 120.0, delta=1.5)
            self.assertAlmostEqual(after_bb["width_y_mm"], 120.0, delta=1.5)
            self.assertAlmostEqual(after_bb["height_z_mm"], 240.0, delta=1.5)

            # 3. Three-point base plane on repaired upright mesh also yields consistent height
            rv, _ = read_stl(repaired_stl)
            posed_v, _ = apply_pose_rotation(rv, angles)
            base_pts = posed_v[posed_v[:, 2] <= 0.5]
            self.assertGreaterEqual(base_pts.shape[0], 3)
            p0 = base_pts[0]
            p1 = base_pts[base_pts.shape[0] // 3]
            p2 = base_pts[(2 * base_pts.shape[0]) // 3]
            three_pt = pose_from_three_points(
                str(repaired_stl),
                [p0.tolist(), p1.tolist(), p2.tolist()],
                current_pose_rotation_deg=angles,
                include_preview=False,
            )
            self.assertAlmostEqual(three_pt["after_bbox_mm"]["height_z_mm"], 240.0, delta=1.5)

            # 4. Slice into 30 mm layers with 5 mm clearance gap -> 8 layers, max contour ~130 mm
            plan = generate_scan_model_layer_plan(
                str(repaired_stl),
                scale_factor=1.0,
                pose_rotation_deg=angles,
                sheet_thickness_mm=30.0,
                default_offset_mm=5.0,
                tolerance_mm=0.5,
            )
            self.assertEqual(plan["layer_count"], 8)
            self.assertEqual(len(plan["layers"]), 8)
            max_w = max(lyr["bbox_mm"]["width_mm"] for lyr in plan["layers"])
            max_h = max(lyr["bbox_mm"]["height_mm"] for lyr in plan["layers"])
            self.assertAlmostEqual(max_w, 130.0, delta=2.5)
            self.assertAlmostEqual(max_h, 130.0, delta=2.5)
            self.assertFalse(plan["multi_component_warning"])

    def test_rpc_handlers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = generate_all_cases(root)
            broken = manifest["cases"]["bottle_std"]["broken_stl"]

            r_health, _ = handle_request(
                {"id": 10, "method": "inspect_scan_mesh_health", "params": {"file_path": broken}}
            )
            self.assertTrue(r_health["ok"])
            self.assertTrue(r_health["result"]["needs_repair"])

            r_prev, _ = handle_request(
                {
                    "id": 11,
                    "method": "preview_repair_scan_model",
                    "params": {"file_path": broken, "include_preview": False},
                }
            )
            self.assertTrue(r_prev["ok"])
            self.assertTrue(r_prev["result"]["after"]["is_watertight"])

            out_stl = str(root / "rpc_repaired.stl")
            r_save, _ = handle_request(
                {
                    "id": 12,
                    "method": "repair_scan_mesh_to_file",
                    "params": {"file_path": broken, "output_path": out_stl},
                }
            )
            self.assertTrue(r_save["ok"])
            self.assertTrue(Path(out_stl).is_file())


if __name__ == "__main__":
    unittest.main()
