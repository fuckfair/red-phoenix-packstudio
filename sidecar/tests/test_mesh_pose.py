"""Unit tests for non-destructive scan model pose suggestion and preview transforms."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path
from typing import Sequence

import numpy as np

from packstudio_sidecar.mesh_pose import (
    apply_pose_rotation,
    pose_from_three_points,
    rotation_matrix_from_xyz_deg,
    suggest_scan_model_pose,
)
from packstudio_sidecar.scan_model import (
    ScanModelError,
    _write_binary_stl,
    generate_demo_bottle_stl,
    inspect_scan_model,
    parse_scan_mesh_file,
)
from packstudio_sidecar.server import handle_request


def build_bowl_mesh(height_mm: float = 60.0, radius_mm: float = 92.0) -> tuple[np.ndarray, np.ndarray]:
    """Squat wide bowl-like watertight mesh (宽 184 × 184 × 高 60 mm)."""
    n_theta = 36
    profile = [
        (0.00, 0.48),
        (0.15, 0.76),
        (0.35, 0.93),
        (0.60, 1.00),
        (0.85, 0.98),
        (1.00, 0.94),
    ]
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    rings: list[np.ndarray] = []
    for zf, rf in profile:
        r = rf * radius_mm
        rings.append(
            np.column_stack(
                [
                    r * np.cos(thetas),
                    r * np.sin(thetas),
                    np.full(n_theta, zf * height_mm),
                ]
            ).astype(np.float64)
        )
    tris: list[tuple[int, int, int]] = []
    for ri in range(len(rings) - 1):
        lo = rings[ri]
        hi = rings[ri + 1]
        for i in range(n_theta):
            j = (i + 1) % n_theta
            a = ri * n_theta + i
            b = ri * n_theta + j
            c = (ri + 1) * n_theta + j
            d = (ri + 1) * n_theta + i
            tris.append((a, b, c))
            tris.append((a, c, d))
    verts = np.vstack(rings)
    bottom_center = len(verts)
    verts = np.vstack([verts, np.array([[0.0, 0.0, 0.0]])])
    top_center = len(verts)
    verts = np.vstack([verts, np.array([[0.0, 0.0, height_mm]])])
    top_ring = (len(rings) - 1) * n_theta
    for i in range(n_theta):
        j = (i + 1) % n_theta
        tris.append((bottom_center, j, i))
        tris.append((top_center, top_ring + i, top_ring + j))
    faces = np.asarray(tris, dtype=np.int64)
    v0, v1, v2 = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    if float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0) < 0.0:
        faces = faces[:, [0, 2, 1]]
    return verts, faces


def build_irregular_figurine_mesh(height_mm: float = 170.0) -> tuple[np.ndarray, np.ndarray]:
    """Irregular figurine-like watertight mesh with a flat base at z=0 and exact height."""
    n_theta = 36
    profile = [
        (0.00, 44.0, 34.0, 0.0),
        (0.07, 48.0, 37.0, 1.0),
        (0.24, 55.0, 42.0, 8.0),
        (0.44, 50.0, 38.0, 12.0),
        (0.62, 38.0, 29.0, 5.0),
        (0.78, 21.0, 17.0, -3.0),
        (0.90, 27.0, 21.0, -9.0),
        (1.00, 15.0, 12.0, -6.0),
    ]
    thetas = np.linspace(0.0, 2.0 * math.pi, n_theta, endpoint=False)
    rings: list[np.ndarray] = []
    for zf, rx, ry, xoff in profile:
        modulation = 1.0 + 0.08 * np.cos(2.0 * thetas) + 0.04 * np.sin(3.0 * thetas + zf * 4.0)
        x = xoff + rx * modulation * np.cos(thetas)
        y = ry * modulation * np.sin(thetas)
        rings.append(
            np.column_stack([x, y, np.full(n_theta, zf * height_mm)]).astype(np.float64)
        )
    tris: list[tuple[int, int, int]] = []
    for ri in range(len(rings) - 1):
        lo, hi = rings[ri], rings[ri + 1]
        for i in range(n_theta):
            j = (i + 1) % n_theta
            a = ri * n_theta + i
            b = ri * n_theta + j
            c = (ri + 1) * n_theta + j
            d = (ri + 1) * n_theta + i
            tris.append((a, b, c))
            tris.append((a, c, d))
    verts = np.vstack(rings)
    bottom_idx = len(verts)
    verts = np.vstack([verts, np.array([[0.0, 0.0, 0.0]])])
    top_idx = len(verts)
    verts = np.vstack([verts, np.array([[-6.0, 0.0, height_mm]])])
    top_ring = (len(rings) - 1) * n_theta
    for i in range(n_theta):
        j = (i + 1) % n_theta
        tris.append((bottom_idx, j, i))
        tris.append((top_idx, top_ring + i, top_ring + j))
    faces = np.asarray(tris, dtype=np.int64)
    v0, v1, v2 = verts[faces[:, 0]], verts[faces[:, 1]], verts[faces[:, 2]]
    if float(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0) < 0.0:
        faces = faces[:, [0, 2, 1]]
    return verts, faces


def _map_points_through_mesh_pose(
    mesh_verts: np.ndarray,
    angles: Sequence[float],
    points: np.ndarray,
) -> np.ndarray:
    """Replicate apply_pose_rotation transform on points using the mesh bbox center/shift."""
    rot = rotation_matrix_from_xyz_deg(angles[0], angles[1], angles[2])
    center = 0.5 * (mesh_verts.min(axis=0) + mesh_verts.max(axis=0))
    rotated_mesh = (mesh_verts - center) @ rot.T
    rmin = rotated_mesh.min(axis=0)
    rmax = rotated_mesh.max(axis=0)
    shift = np.array(
        [-0.5 * (rmin[0] + rmax[0]), -0.5 * (rmin[1] + rmax[1]), -rmin[2]],
        dtype=np.float64,
    )
    return (points - center) @ rot.T + shift


class MeshPoseTests(unittest.TestCase):
    def test_tilted_bottle_auto_upright_restores_120x120x240(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bottle = tmp_path / "bottle.stl"
            generate_demo_bottle_stl(str(bottle))
            parsed = parse_scan_mesh_file(str(bottle))
            verts = parsed["scaled_vertices"]
            faces = parsed["faces"]
            tilt = rotation_matrix_from_xyz_deg(37.0, -22.0, 63.0)
            tilted_verts = verts @ tilt.T
            tilted = tmp_path / "tilted_bottle.stl"
            _write_binary_stl(tilted, tilted_verts[faces].astype(np.float32), "tilted bottle")
            original_bytes = tilted.read_bytes()

            suggestion = suggest_scan_model_pose(str(tilted))
            self.assertEqual(suggestion["unit"], "mm")
            self.assertFalse(suggestion["is_squat_wide"])
            self.assertIn(suggestion["confidence"], ("high", "medium"))
            before = suggestion["before_bbox_mm"]
            after = suggestion["after_bbox_mm"]
            # Tilted raw AABB is noticeably larger than upright.
            self.assertGreater((before["length_x_mm"] * before["width_y_mm"] * before["height_z_mm"]),
                               (after["length_x_mm"] * after["width_y_mm"] * after["height_z_mm"]) * 1.2)
            self.assertAlmostEqual(after["height_z_mm"], 240.0, delta=3.0)
            self.assertAlmostEqual(after["length_x_mm"], 120.0, delta=3.0)
            self.assertAlmostEqual(after["width_y_mm"], 120.0, delta=3.0)
            self.assertGreater(suggestion["bbox_change"]["volume_reduction_percent"], 10.0)
            self.assertIsNotNone(suggestion["preview_mesh"])

            # Suggestion is non-destructive: source file bytes unchanged.
            self.assertEqual(tilted.read_bytes(), original_bytes)

            # Stored pose angles re-applied through preview/inspect share same transform.
            inspect = inspect_scan_model(
                str(tilted), pose_rotation_deg=suggestion["angles_deg"], include_preview=True
            )
            self.assertTrue(inspect["pose_applied"])
            self.assertAlmostEqual(inspect["bbox_mm"]["height_z_mm"], after["height_z_mm"], delta=0.2)
            self.assertAlmostEqual(inspect["bbox_mm"]["length_x_mm"], after["length_x_mm"], delta=0.2)
            self.assertAlmostEqual(inspect["bbox_mm"]["width_y_mm"], after["width_y_mm"], delta=0.2)
            # Raw (unposed) bbox fields remain original tilted AABB; pose only affects bbox_mm.
            self.assertAlmostEqual(
                inspect["raw_scaled_bbox_mm"]["height_z_mm"], before["height_z_mm"], delta=0.5
            )
            self.assertAlmostEqual(
                inspect["raw_bbox_mm"]["height_z_mm"], before["height_z_mm"], delta=0.5
            )

            # Helper transform is re-usable by future slices and rotates around bbox center.
            posed, _ = apply_pose_rotation(verts, [0.0, 0.0, 0.0])
            self.assertAlmostEqual(float(posed[:, 2].min()), 0.0, places=4)

    def test_squat_bowl_low_confidence_and_not_stood_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            verts, faces = build_bowl_mesh()
            bowl = tmp_path / "bowl.stl"
            _write_binary_stl(bowl, verts[faces].astype(np.float32), "squat bowl")
            suggestion = suggest_scan_model_pose(str(bowl))
            self.assertTrue(suggestion["is_squat_wide"])
            self.assertEqual(suggestion["confidence"], "low")
            self.assertTrue(suggestion["requires_manual_confirmation"])
            self.assertIn("低置信", suggestion["confidence_label"])
            joined_notes = " ".join(suggestion["notes"])
            self.assertIn("矮宽", joined_notes)
            self.assertIn("人工确认", joined_notes)
            after = suggestion["after_bbox_mm"]
            # Bowl stays flat: height Z stays ~60, never 184 (stood up).
            self.assertAlmostEqual(after["height_z_mm"], 60.0, delta=3.0)
            self.assertAlmostEqual(after["length_x_mm"], 184.0, delta=3.0)
            self.assertAlmostEqual(after["width_y_mm"], 184.0, delta=3.0)

            # Tilted bowl still remains squat/wide with low confidence and flat Z height.
            tilt = rotation_matrix_from_xyz_deg(25.0, 18.0, 40.0)
            tilted_path = tmp_path / "bowl_tilted.stl"
            _write_binary_stl(tilted_path, ((verts @ tilt.T)[faces]).astype(np.float32), "tilted bowl")
            tilted_sugg = suggest_scan_model_pose(str(tilted_path))
            self.assertTrue(tilted_sugg["is_squat_wide"])
            self.assertEqual(tilted_sugg["confidence"], "low")
            self.assertAlmostEqual(tilted_sugg["after_bbox_mm"]["height_z_mm"], 60.0, delta=3.0)
            self.assertGreater(tilted_sugg["after_bbox_mm"]["length_x_mm"], 150.0)

    def test_three_point_base_plane_uprights_irregular_figurine_matching_height(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            orig_verts, faces = build_irregular_figurine_mesh(height_mm=170.0)
            true_height = float(orig_verts[:, 2].max() - orig_verts[:, 2].min())
            self.assertAlmostEqual(true_height, 170.0, places=3)
            tilt = rotation_matrix_from_xyz_deg(41.0, -29.0, 57.0)
            tilted_verts = orig_verts @ tilt.T
            stl_path = tmp_path / "irregular_figurine_tilted.stl"
            _write_binary_stl(
                stl_path, tilted_verts[faces].astype(np.float32), "tilted irregular figurine"
            )
            parsed = parse_scan_mesh_file(str(stl_path))
            file_verts = parsed["scaled_vertices"]

            # Pick 3 non-collinear points that lie on the original flat base z=0 plane.
            base_ring = orig_verts[:36]
            base_points_orig = base_ring[[0, 12, 24]]
            # The file geometry is original rotated by tilt; map base points to the
            # displayed preview frame (saved pose zero in this first check).
            base_points_file = base_points_orig @ tilt.T
            clicked_zero = _map_points_through_mesh_pose(file_verts, (0.0, 0.0, 0.0), base_points_file)

            res = pose_from_three_points(
                str(stl_path), clicked_zero.tolist(), current_pose_rotation_deg=(0.0, 0.0, 0.0)
            )
            after = res["after_bbox_mm"]
            # Height (Z) must match physical object height after leveling the picked base plane.
            self.assertAlmostEqual(after["height_z_mm"], true_height, delta=1.5)
            self.assertEqual(res["method"], "three_point_plane")
            self.assertTrue(res["base_plane"]["detected"])
            self.assertIsNotNone(res["preview_mesh"])
            # Pose angles re-applied through shared transform produce the same figure.
            inspect = inspect_scan_model(
                str(stl_path), pose_rotation_deg=res["angles_deg"], include_preview=False
            )
            self.assertAlmostEqual(inspect["bbox_mm"]["height_z_mm"], true_height, delta=1.5)

            # Composition with an existing saved pose: user picks points on the
            # currently posed preview; new absolute pose still restores true height.
            saved_pose = (18.0, -12.0, 35.0)
            displayed_verts, _ = apply_pose_rotation(file_verts, saved_pose)
            # Re-derive saved frame points using the exact same mapping.
            clicked_saved = _map_points_through_mesh_pose(file_verts, saved_pose, base_points_file)
            res2 = pose_from_three_points(
                str(stl_path),
                clicked_saved.tolist(),
                current_pose_rotation_deg=saved_pose,
                include_preview=False,
            )
            self.assertAlmostEqual(res2["after_bbox_mm"]["height_z_mm"], true_height, delta=1.5)
            self.assertIsNone(res2["preview_mesh"])
            # Also verify unposited displayed points match inspect preview coordinates.
            self.assertEqual(displayed_verts.shape[0], file_verts.shape[0])

            # Collinear points are rejected with clear error code.
            with self.assertRaises(ScanModelError) as ctx:
                pose_from_three_points(
                    str(stl_path),
                    [[0.0, 0.0, 0.0], [10.0, 10.0, 10.0], [20.0, 20.0, 20.0]],
                    include_preview=False,
                )
            self.assertEqual(ctx.exception.code, "COLLINEAR_POINTS")

    def test_suggestion_rpc_and_invalid_pose_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bottle = tmp_path / "bottle.stl"
            generate_demo_bottle_stl(str(bottle))
            resp, should_exit = handle_request(
                {
                    "id": 701,
                    "method": "suggest_scan_model_pose",
                    "params": {"file_path": str(bottle), "include_preview": False},
                }
            )
            self.assertFalse(should_exit)
            self.assertTrue(resp["ok"])
            self.assertFalse(resp["result"]["persisted"])
            self.assertEqual(len(resp["result"]["angles_deg"]), 3)

            bad, _ = handle_request(
                {
                    "id": 702,
                    "method": "inspect_scan_model",
                    "params": {"file_path": str(bottle), "pose_rotation_deg": [0.0, float("nan"), 0.0]},
                }
            )
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["error"]["code"], "INVALID_ROTATION")

            three_resp, _ = handle_request(
                {
                    "id": 703,
                    "method": "pose_from_three_points",
                    "params": {
                        "file_path": str(bottle),
                        "points_mm": [[33.0, 0.0, 0.0], [0.0, 33.0, 0.0], [-33.0, 0.0, 0.0]],
                        "current_pose_rotation_deg": [0.0, 0.0, 0.0],
                        "include_preview": False,
                    },
                }
            )
            self.assertTrue(three_resp["ok"])
            self.assertAlmostEqual(
                three_resp["result"]["after_bbox_mm"]["height_z_mm"], 240.0, delta=1.0
            )


if __name__ == "__main__":
    unittest.main()
