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
    UNPOSED_CONSERVATIVE_NOTE,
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

                health = inspect_scan_mesh_health(
                    str(broken_path),
                    has_confirmed_pose=True,
                    pose_rotation_deg=(0.0, 0.0, 0.0),
                )
                self.assertTrue(health["needs_repair"], case_name)
                self.assertEqual(health["issues"]["floating_fragment_count"], 3, case_name)

                preview = preview_repair_scan_model(
                    str(broken_path),
                    include_preview=True,
                    has_confirmed_pose=True,
                    pose_rotation_deg=(0.0, 0.0, 0.0),
                )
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
                saved = repair_scan_mesh_to_file(
                    str(broken_path),
                    str(repaired_path),
                    has_confirmed_pose=True,
                    pose_rotation_deg=(0.0, 0.0, 0.0),
                )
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

            # Default: fill_open_mouth=False with confirmed upright pose
            prev_default = preview_repair_scan_model(
                str(bowl_path),
                include_preview=False,
                has_confirmed_pose=True,
                pose_rotation_deg=(0.0, 0.0, 0.0),
            )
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
                has_confirmed_pose=True,
                pose_rotation_deg=(0.0, 0.0, 0.0),
            )
            self.assertEqual(prev_opt_in["delta"]["filled_hole_count"], 2)
            self.assertEqual(prev_opt_in["delta"]["open_mouth_skipped_count"], 0)
            self.assertTrue(prev_opt_in["after"]["is_watertight"])
            self.assertEqual(prev_opt_in["after"]["boundary_edges"], 0)

    def test_tilted_and_upside_down_open_vessels_mouth_never_mistakenly_filled(self) -> None:
        """Blocker #2: Tilted & upside-down open bowls/cups must NOT have their mouth auto-filled."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bv, bf = _build_open_bowl_with_bottom_hole(radius_mm=90.0, height_mm=60.0, n_theta=48)

            # 1. Tilted 40 deg X, -25 deg Y (unposed)
            rot_tilt = rotation_matrix_from_xyz_deg(40.0, -25.0, 15.0)
            tilted_bowl = _write_indexed_stl(root / "bowl_tilted.stl", bv @ rot_tilt.T, bf)
            prev_tilt = preview_repair_scan_model(
                str(tilted_bowl), include_preview=False, has_confirmed_pose=False
            )
            self.assertEqual(prev_tilt["pose_aware_mode"], "unposed_conservative")
            self.assertFalse(prev_tilt["after"]["is_watertight"])
            self.assertEqual(prev_tilt["after"]["boundary_edges"], 48)
            self.assertEqual(prev_tilt["delta"]["open_mouth_skipped_count"], 1)
            self.assertTrue(
                any(UNPOSED_CONSERVATIVE_NOTE in h["reason"] for h in prev_tilt["holes"])
            )

            # 2. Upside-down 180 deg X (mouth sits at Z=0! Must NOT get bottom exemption!)
            rot_flip = rotation_matrix_from_xyz_deg(180.0, 0.0, 0.0)
            upside_bowl = _write_indexed_stl(root / "bowl_upside_down.stl", bv @ rot_flip.T, bf)
            prev_flip = preview_repair_scan_model(
                str(upside_bowl), include_preview=False, has_confirmed_pose=False
            )
            self.assertFalse(prev_flip["after"]["is_watertight"])
            self.assertEqual(prev_flip["after"]["boundary_edges"], 48)
            self.assertEqual(prev_flip["delta"]["open_mouth_skipped_count"], 1)
            self.assertTrue(
                any(UNPOSED_CONSERVATIVE_NOTE in h["reason"] for h in prev_flip["holes"])
            )

            # 3. Upside-down bowl WITH confirmed uprighting pose (-180 deg X) -> posed evaluation
            #    puts mouth at +Z (protected) and foot at Z=0 (filled)!
            prev_flip_posed = preview_repair_scan_model(
                str(upside_bowl),
                include_preview=False,
                has_confirmed_pose=True,
                pose_rotation_deg=(-180.0, 0.0, 0.0),
            )
            self.assertEqual(prev_flip_posed["pose_aware_mode"], "confirmed_pose")
            self.assertEqual(prev_flip_posed["delta"]["filled_hole_count"], 1)
            self.assertEqual(prev_flip_posed["delta"]["open_mouth_skipped_count"], 1)
            self.assertFalse(prev_flip_posed["after"]["is_watertight"])
            self.assertEqual(prev_flip_posed["after"]["boundary_edges"], 48)

    def test_unposed_medium_mouth_open_vessels_never_mistakenly_filled(self) -> None:
        """Medium-mouth (42%-45% of belly) unposed open vessels must NOT have their mouth sealed."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # Case 1: Open-mouth Meiping vase (mouth = 42% of belly) with turntable bottom hole (56% of belly)
            mv, mf, mmeta = build_bottle_mesh(120.0, 120.0, 240.0, radial_segments=48, num_rings=16)
            mtags = mmeta["face_tags"]
            # Remove BOTH top cap (medium open mouth, 42%) AND bottom cap (turntable hole, 56%)
            open_meiping_f = mf[
                np.array([reg == "side" for reg, _, _ in mtags], dtype=bool)
            ]

            for label, angles in (
                ("upright_unposed", (0.0, 0.0, 0.0)),
                ("tilted_unposed", (38.0, -22.0, 15.0)),
                ("upside_down_unposed", (180.0, 0.0, 0.0)),
            ):
                rot = rotation_matrix_from_xyz_deg(*angles)
                path = _write_indexed_stl(root / f"meiping_open_{label}.stl", mv @ rot.T, open_meiping_f)
                prev = preview_repair_scan_model(
                    str(path), include_preview=False, has_confirmed_pose=False
                )
                self.assertEqual(prev["pose_aware_mode"], "unposed_conservative", label)
                self.assertEqual(prev["delta"]["open_mouth_skipped_count"], 1, f"{label}: {prev['holes']}")
                self.assertEqual(prev["delta"]["filled_hole_count"], 1, f"{label}: {prev['holes']}")
                self.assertFalse(prev["after"]["is_watertight"], label)
                self.assertEqual(prev["after"]["boundary_edges"], 48, label)
                skipped_mouths = [h for h in prev["holes"] if h["status"] == "skipped" and h["is_open_mouth"]]
                self.assertEqual(len(skipped_mouths), 1, label)
                self.assertIn(UNPOSED_CONSERVATIVE_NOTE, skipped_mouths[0]["reason"])

            # Case 2: Straight-necked medium-mouth ceramic jar (mouth = 45% of belly, closed bottom)
            n_theta = 48
            thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
            jar_profile = [
                (0.00, 0.52),
                (0.08, 0.62),
                (0.22, 0.84),
                (0.42, 0.98),
                (0.56, 1.00),
                (0.72, 0.88),
                (0.84, 0.60),
                (0.90, 0.45),
                (0.95, 0.45),
                (1.00, 0.45),
            ]
            jar_rings = [
                np.column_stack(
                    [65.0 * rf * np.cos(thetas), 65.0 * rf * np.sin(thetas), np.full(n_theta, zf * 190.0)]
                )
                for zf, rf in jar_profile
            ]
            jar_v = np.vstack(jar_rings + [np.array([[0.0, 0.0, 0.0]])])
            bot_c = len(jar_profile) * n_theta
            jar_faces: list[tuple[int, int, int]] = []
            for r in range(len(jar_profile) - 1):
                b0, b1 = r * n_theta, (r + 1) * n_theta
                for s in range(n_theta):
                    sn = (s + 1) % n_theta
                    jar_faces.append((b0 + s, b0 + sn, b1 + sn))
                    jar_faces.append((b0 + s, b1 + sn, b1 + s))
            for s in range(n_theta):
                sn = (s + 1) % n_theta
                jar_faces.append((bot_c, sn, s))
            jar_f = np.asarray(jar_faces, dtype=np.int64)

            for label, angles in (
                ("jar_tilted", (45.0, 30.0, -10.0)),
                ("jar_upside_down", (180.0, 5.0, 0.0)),
            ):
                rot = rotation_matrix_from_xyz_deg(*angles)
                jpath = _write_indexed_stl(root / f"{label}.stl", jar_v @ rot.T, jar_f)
                prev_j = preview_repair_scan_model(
                    str(jpath), include_preview=False, has_confirmed_pose=False
                )
                self.assertEqual(prev_j["delta"]["open_mouth_skipped_count"], 1, f"{label}: {prev_j['holes']}")
                self.assertEqual(prev_j["delta"]["filled_hole_count"], 0, f"{label}: {prev_j['holes']}")
                self.assertFalse(prev_j["after"]["is_watertight"], label)
                self.assertEqual(prev_j["after"]["boundary_edges"], n_theta, label)

    def test_post_check_rollback_on_non_manifold_and_self_intersection(self) -> None:
        """Medium-risk a): Holes whose DP patch adds non-manifold edges or self-intersections are rolled back."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Case A (non-manifold rollback): 1-component manifold skewed box with open 4-edge top (4,5,6,7).
            # Diagonal (4,6) is strictly shorter than (5,7) so DP always chooses (4,6),
            # while a manifold arch connected from the bottom inner triangle (8,9,10) already uses
            # edge (4,6) with incidence 2 -> adding diagonal (4,6) raises incidence to 3 -> rollback!
            nm_v = np.array(
                [
                    [0.0, 0.0, 0.0],      # 0
                    [50.0, 0.0, 0.0],     # 1
                    [30.0, 40.0, 0.0],    # 2
                    [-20.0, 40.0, 0.0],   # 3
                    [0.0, 0.0, 40.0],     # 4
                    [50.0, 0.0, 40.0],    # 5
                    [30.0, 40.0, 40.0],   # 6
                    [-20.0, 40.0, 40.0],  # 7
                    [10.0, 15.0, 0.0],    # 8
                    [25.0, 15.0, 0.0],    # 9
                    [18.0, 25.0, 0.0],    # 10
                    [15.0, 20.0, 65.0],   # 11
                ],
                dtype=np.float64,
            )
            nm_faces = np.asarray(
                [
                    (0, 1, 5), (0, 5, 4),
                    (1, 2, 6), (1, 6, 5),
                    (2, 3, 7), (2, 7, 6),
                    (3, 0, 4), (3, 4, 7),
                    (0, 8, 1), (1, 8, 9), (1, 9, 2), (2, 9, 10), (2, 10, 3), (3, 10, 8), (3, 8, 0),
                    (8, 9, 6), (8, 6, 4),
                    (9, 10, 11), (9, 11, 6),
                    (10, 8, 4), (10, 4, 11),
                    (4, 6, 11),
                ],
                dtype=np.int64,
            )
            nm_path = _write_indexed_stl(root / "nm_rollback.stl", nm_v, nm_faces)

            prev_nm = preview_repair_scan_model(
                str(nm_path),
                options={"fill_open_mouth": True, "max_hole_diameter_ratio": 1.5},
                include_preview=False,
                has_confirmed_pose=True,
                pose_rotation_deg=(0.0, 0.0, 0.0),
            )
            self.assertEqual(prev_nm["delta"]["filled_hole_count"], 0)
            self.assertEqual(prev_nm["delta"]["rollback_hole_count"], 1)
            self.assertEqual(prev_nm["after"]["non_manifold_edges"], 0)
            self.assertEqual(prev_nm["holes"][0]["status"], "skipped")
            self.assertEqual(prev_nm["holes"][0]["reason_code"], "POST_CHECK_NON_MANIFOLD_ROLLBACK")

            # Case B (self-intersection rollback): 1-component manifold open cube with a solid
            # manifold column rising from bottom inner triangle (8,9,10) straight through the z=40
            # top opening up to z=65 -> DP patch at z=40 pierces the column -> rollback!
            si_v = np.array(
                [
                    [0.0, 0.0, 0.0],     # 0
                    [40.0, 0.0, 0.0],    # 1
                    [40.0, 40.0, 0.0],   # 2
                    [0.0, 40.0, 0.0],    # 3
                    [0.0, 0.0, 40.0],    # 4
                    [40.0, 0.0, 40.0],   # 5
                    [40.0, 40.0, 40.0],  # 6
                    [0.0, 40.0, 40.0],   # 7
                    [15.0, 15.0, 0.0],   # 8
                    [25.0, 15.0, 0.0],   # 9
                    [20.0, 25.0, 0.0],   # 10
                    [15.0, 15.0, 65.0],  # 11
                    [25.0, 15.0, 65.0],  # 12
                    [20.0, 25.0, 65.0],  # 13
                ],
                dtype=np.float64,
            )
            si_faces = np.asarray(
                [
                    (0, 1, 5), (0, 5, 4),
                    (1, 2, 6), (1, 6, 5),
                    (2, 3, 7), (2, 7, 6),
                    (3, 0, 4), (3, 4, 7),
                    (0, 8, 1), (1, 8, 9), (1, 9, 2), (2, 9, 10), (2, 10, 3), (3, 10, 8), (3, 8, 0),
                    (8, 9, 12), (8, 12, 11),
                    (9, 10, 13), (9, 13, 12),
                    (10, 8, 11), (10, 11, 13),
                    (11, 12, 13),
                ],
                dtype=np.int64,
            )
            si_path = _write_indexed_stl(root / "self_intersect_rollback.stl", si_v, si_faces)
            prev_si = preview_repair_scan_model(
                str(si_path),
                options={"fill_open_mouth": True, "max_hole_diameter_ratio": 1.5},
                include_preview=False,
                has_confirmed_pose=True,
                pose_rotation_deg=(0.0, 0.0, 0.0),
            )
            self.assertEqual(prev_si["delta"]["filled_hole_count"], 0)
            self.assertEqual(prev_si["delta"]["rollback_hole_count"], 1)
            self.assertEqual(prev_si["delta"]["added_hole_faces"], 0)
            self.assertEqual(prev_si["holes"][0]["status"], "skipped")
            self.assertEqual(
                prev_si["holes"][0]["reason_code"], "POST_CHECK_SELF_INTERSECTION_ROLLBACK"
            )

    def test_coarse_mesh_near_surface_piece_not_mistakenly_deleted(self) -> None:
        """Medium-risk e): On a coarse 100mm-edge wall, a piece 1.5mm from face center is protected."""
        with tempfile.TemporaryDirectory() as td:
            # Coarse 100 x 100 x 100 mm cube (only 12 triangles; vertices are >= 70 mm from face centers!)
            cube_v = np.array(
                [
                    [-50.0, -50.0, 0.0],
                    [50.0, -50.0, 0.0],
                    [50.0, 50.0, 0.0],
                    [-50.0, 50.0, 0.0],
                    [-50.0, -50.0, 100.0],
                    [50.0, -50.0, 100.0],
                    [50.0, 50.0, 100.0],
                    [-50.0, 50.0, 100.0],
                ],
                dtype=np.float64,
            )
            cube_f = np.array(
                [
                    [0, 2, 1], [0, 3, 2],
                    [4, 5, 6], [4, 6, 7],
                    [0, 1, 5], [0, 5, 4],
                    [1, 2, 6], [1, 6, 5],
                    [2, 3, 7], [2, 7, 6],
                    [3, 0, 4], [3, 4, 7],
                ],
                dtype=np.int64,
            )
            # Subdivide cube a bit on one side? Wait: face_ratio of 8-face octahedron vs 12-face cube would be
            # 8/20 = 40% (>2%)! To test the EXACT distance rule on a coarse large wall while keeping fragment
            # face_ratio < 2%, build a fine body + one giant 100x100 mm flat coarse side wall, OR add a
            # fine dense base (600 faces) with a giant 120 mm coarse top cap (2 triangles)!
            # Build a 600-face box whose +X wall is ONLY 2 coarse triangles (100x100 mm), while -X wall has
            # 600 triangles so the 8-face octahedron has face_ratio < 1.3% (passes is_small check!).
            body_v, body_f, _ = build_bottle_mesh(120.0, 120.0, 120.0, radial_segments=32, num_rings=10)
            # Flatten body into a box? Even cleaner: weld a 100x100 coarse plate onto the bottle side, or
            # create a 20x20 subdivided bottom + 2-triangle coarse top plate of a 120x120x120 cube!
            # Actually: simply place a coarse 120x120x120 cube whose bottom face is a 20x20 grid (800 tris)
            # and top face (z=120) is ONLY 2 giant triangles (vertices at ±60, ±60, 120 -> 84.8 mm from center (0,0,120)!)
            # Connect bottom grid cleanly? Even simpler: subdivide ONLY the 4 side walls? No, we only need
            # a 1-component mesh where z=120 has 2 giant triangles!
            # Easy: build a pyramid/prism? Even easier: start from the 12-tri cube and subdivide ONLY bottom
            # triangles recursively by inserting centroids inside the bottom face (no T-junctions)!
            verts_list = cube_v.tolist()
            faces_list = cube_f.tolist()
            # Subdivide triangle 0 ([0,2,1]) and triangle 1 ([0,3,2]) internally 1->3 repeatedly (pure manifold!)
            to_sub = [0, 1]
            remaining_f = faces_list[2:]
            sub_tris = [faces_list[0], faces_list[1]]
            for _ in range(5):  # 2 * 3^5 = 486 triangles on bottom face -> total ~500 faces!
                next_tris = []
                for a, b, c in sub_tris:
                    mid = [
                        (verts_list[a][0] + verts_list[b][0] + verts_list[c][0]) / 3.0,
                        (verts_list[a][1] + verts_list[b][1] + verts_list[c][1]) / 3.0,
                        (verts_list[a][2] + verts_list[b][2] + verts_list[c][2]) / 3.0,
                    ]
                    m_idx = len(verts_list)
                    verts_list.append(mid)
                    next_tris.append([a, b, m_idx])
                    next_tris.append([b, c, m_idx])
                    next_tris.append([c, a, m_idx])
                sub_tris = next_tris
            main_v = np.asarray(verts_list, dtype=np.float64)
            main_f = np.asarray(remaining_f + sub_tris, dtype=np.int64)

            # Near piece: 2 mm radius octahedron centered at (0, 0, 103.5) -> lowest vertex at z=101.5,
            # which is ONLY 1.5 mm from the center of the coarse 100x100 top face (z=100),
            # while distance to nearest top-face corner vertex (±50, ±50, 100) is 70.7 mm!
            near_v, near_f = _make_octahedron_fragment(np.array([0.0, 0.0, 103.5]), radius_mm=2.0)
            # Far piece: 2 mm radius octahedron centered at (0, 0, 120.0) -> 18.0 mm above z=100!
            far_v, far_f = _make_octahedron_fragment(np.array([0.0, 0.0, 120.0]), radius_mm=2.0)

            off1 = main_v.shape[0]
            off2 = off1 + near_v.shape[0]
            all_v = np.vstack([main_v, near_v, far_v])
            all_f = np.vstack([main_f, near_f + off1, far_f + off2])
            coarse_path = _write_indexed_stl(Path(td) / "coarse_wall_near_piece.stl", all_v, all_f)

            prev = preview_repair_scan_model(str(coarse_path), include_preview=False)
            self.assertEqual(prev["delta"]["removed_fragment_count"], 1)
            self.assertEqual(prev["delta"]["preserved_part_count"], 1)
            near_comp = [c for c in prev["components"] if c["reason_code"] == "NEAR_BODY_PROTECTED"]
            self.assertEqual(len(near_comp), 1)
            self.assertAlmostEqual(near_comp[0]["distance_to_main_mm"], 1.5, delta=0.1)

    def test_large_500k_face_mesh_preview_performance(self) -> None:
        """Medium-risk f): 500k-face defective mesh preview completes smoothly and produces watertight output."""
        import time

        with tempfile.TemporaryDirectory() as td:
            v, f, meta = build_bottle_mesh(120.0, 120.0, 240.0, radial_segments=512, num_rings=490)
            tags = meta["face_tags"]
            keep = np.ones(f.shape[0], dtype=bool)
            for i, (reg, r, s) in enumerate(tags):
                if reg == "side" and 200 <= r <= 201 and 50 <= s <= 53:
                    keep[i] = False
            f_broken = f[keep].copy()
            rng = np.random.default_rng(2026)
            flip_idx = rng.choice(f_broken.shape[0], size=20_000, replace=False)
            f_broken[flip_idx] = f_broken[flip_idx][:, [0, 2, 1]]
            fv1, ff1 = _make_octahedron_fragment(np.array([90.0, 0.0, 120.0]), radius_mm=3.5)
            fv2, ff2 = _make_octahedron_fragment(np.array([-90.0, 80.0, 60.0]), radius_mm=3.5)
            off1 = v.shape[0]
            off2 = off1 + fv1.shape[0]
            all_v = np.vstack([v, fv1, fv2])
            all_f = np.vstack([f_broken, ff1 + off1, ff2 + off2])
            self.assertGreaterEqual(all_f.shape[0], 500_000)

            stl_path = _write_indexed_stl(Path(td) / "bottle_500k.stl", all_v, all_f)
            t0 = time.perf_counter()
            prev = preview_repair_scan_model(
                str(stl_path),
                include_preview=True,
                has_confirmed_pose=True,
                pose_rotation_deg=(0.0, 0.0, 0.0),
            )
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 30.0, f"500k-face repair preview took too long: {elapsed:.2f}s")
            self.assertTrue(prev["after"]["is_watertight"])
            self.assertEqual(prev["delta"]["removed_fragment_count"], 2)
            self.assertEqual(prev["delta"]["filled_hole_count"], 1)
            self.assertAlmostEqual(prev["after"]["bbox_mm"]["length_x_mm"], 120.0, delta=0.1)
            self.assertAlmostEqual(prev["after"]["bbox_mm"]["height_z_mm"], 240.0, delta=0.1)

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
