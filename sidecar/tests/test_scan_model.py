"""Unit tests for 3D scan model import (STL/OBJ/PLY), unit validation,
point-cloud PLY rejection, and synthetic bottle STL demo generation.
"""

from __future__ import annotations

import base64
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from packstudio_sidecar.scan_model import (
    DEMO_BOTTLE_HEIGHT_Z_MM,
    DEMO_BOTTLE_LENGTH_X_MM,
    DEMO_BOTTLE_WIDTH_Y_MM,
    ScanModelError,
    generate_demo_bottle_stl,
    inspect_scan_model,
)
from packstudio_sidecar.server import handle_request


def _write_box_ascii_stl(path: Path, lx: float, wy: float, hz: float) -> None:
    """Write a simple axis-aligned box ASCII STL from (0,0,0) to (lx, wy, hz)."""
    v = [
        (0.0, 0.0, 0.0),
        (lx, 0.0, 0.0),
        (lx, wy, 0.0),
        (0.0, wy, 0.0),
        (0.0, 0.0, hz),
        (lx, 0.0, hz),
        (lx, wy, hz),
        (0.0, wy, hz),
    ]
    tris = [
        (0, 2, 1),
        (0, 3, 2),
        (4, 5, 6),
        (4, 6, 7),
        (0, 1, 5),
        (0, 5, 4),
        (2, 3, 7),
        (2, 7, 6),
        (1, 2, 6),
        (1, 6, 5),
        (3, 0, 4),
        (3, 4, 7),
    ]
    lines = ["solid test_box"]
    for a, b, c in tris:
        lines.append("  facet normal 0 0 1")
        lines.append("    outer loop")
        for idx in (a, b, c):
            x, y, z = v[idx]
            lines.append(f"      vertex {x:.6f} {y:.6f} {z:.6f}")
        lines.append("    endloop")
        lines.append("  endfacet")
    lines.append("endsolid test_box")
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_box_obj(path: Path, lx: float, wy: float, hz: float) -> None:
    """Write a box OBJ with quads (to test fan triangulation + negative indices)."""
    text = f"""# Test box OBJ
v 0 0 0
v {lx} 0 0
v {lx} {wy} 0
v 0 {wy} 0
v 0 0 {hz}
v {lx} 0 {hz}
v {lx} {wy} {hz}
v 0 {wy} {hz}
f 1/1/1 2/2/1 3/3/1 4/4/1
f 5 6 7 8
f 1 2 6 5
f 2 3 7 6
f 3 4 8 7
f -4 -8 -5 -1
"""
    path.write_text(text, encoding="utf-8")


def _write_binary_le_ply_mesh(path: Path, lx: float, wy: float, hz: float) -> None:
    verts = [
        (0.0, 0.0, 0.0),
        (lx, 0.0, 0.0),
        (lx, wy, 0.0),
        (0.0, wy, 0.0),
        (0.0, 0.0, hz),
    ]
    faces = [
        (0, 2, 1),
        (0, 3, 2),
        (0, 1, 4),
        (1, 2, 4),
        (2, 3, 4),
        (3, 0, 4),
    ]
    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {len(verts)}\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "property uchar red\n"
        "property uchar green\n"
        "property uchar blue\n"
        f"element face {len(faces)}\n"
        "property list uchar int vertex_indices\n"
        "end_header\n"
    ).encode("ascii")
    body = bytearray()
    for x, y, z in verts:
        body.extend(struct.pack("<fffBBB", x, y, z, 200, 180, 160))
    for a, b, c in faces:
        body.extend(struct.pack("<Biii", 3, a, b, c))
    path.write_bytes(header + bytes(body))


def _write_point_cloud_ply(path: Path) -> None:
    text = """ply
format ascii 1.0
comment Revo Scan raw fused point cloud without mesh
element vertex 4
property float x
property float y
property float z
element face 0
property list uchar int vertex_indices
end_header
0 0 0
100 0 0
0 100 0
0 0 200
"""
    path.write_text(text, encoding="utf-8")


class ScanModelTests(unittest.TestCase):
    def test_demo_bottle_stl_has_exact_preset_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "demo_bottle.stl"
            gen = generate_demo_bottle_stl(str(out))
            self.assertTrue(out.is_file())
            self.assertEqual(gen["unit"], "mm")
            self.assertEqual(gen["scanner_model"], "POP 4")
            self.assertAlmostEqual(gen["bbox_mm"]["length_x_mm"], DEMO_BOTTLE_LENGTH_X_MM, places=2)
            self.assertAlmostEqual(gen["bbox_mm"]["width_y_mm"], DEMO_BOTTLE_WIDTH_Y_MM, places=2)
            self.assertAlmostEqual(gen["bbox_mm"]["height_z_mm"], DEMO_BOTTLE_HEIGHT_Z_MM, places=2)
            self.assertGreater(gen["vertex_count"], 500)
            self.assertGreater(gen["face_count"], 1000)

            inspected = inspect_scan_model(str(out), include_preview=True)
            self.assertEqual(inspected["file_format"], "stl")
            self.assertEqual(inspected["format_variant"], "stl_binary")
            self.assertEqual(inspected["unit_check"]["status"], "ok")
            self.assertAlmostEqual(inspected["bbox_mm"]["length_x_mm"], 120.0, places=2)
            self.assertAlmostEqual(inspected["bbox_mm"]["width_y_mm"], 120.0, places=2)
            self.assertAlmostEqual(inspected["bbox_mm"]["height_z_mm"], 240.0, places=2)
            self.assertIsNotNone(inspected["preview_mesh"])
            v_bytes = base64.b64decode(inspected["preview_mesh"]["vertices_f32_b64"])
            verts = np.frombuffer(v_bytes, dtype="<f4").reshape(-1, 3)
            self.assertEqual(verts.shape[0], inspected["preview_mesh"]["preview_vertex_count"])

    def test_ascii_stl_obj_and_binary_ply_parsing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stl_path = Path(tmp) / "box.stl"
            _write_box_ascii_stl(stl_path, 150.0, 90.0, 210.0)
            res_stl = inspect_scan_model(str(stl_path))
            self.assertEqual(res_stl["format_variant"], "stl_ascii")
            self.assertEqual(res_stl["vertex_count"], 8)
            self.assertEqual(res_stl["face_count"], 12)
            self.assertAlmostEqual(res_stl["bbox_mm"]["length_x_mm"], 150.0, places=2)
            self.assertAlmostEqual(res_stl["bbox_mm"]["width_y_mm"], 90.0, places=2)
            self.assertAlmostEqual(res_stl["bbox_mm"]["height_z_mm"], 210.0, places=2)
            self.assertEqual(res_stl["unit_check"]["status"], "ok")

            obj_path = Path(tmp) / "box.obj"
            _write_box_obj(obj_path, 180.0, 120.0, 260.0)
            res_obj = inspect_scan_model(str(obj_path))
            self.assertEqual(res_obj["file_format"], "obj")
            self.assertEqual(res_obj["vertex_count"], 8)
            self.assertEqual(res_obj["face_count"], 12)  # 6 quads -> 12 triangles
            self.assertAlmostEqual(res_obj["bbox_mm"]["height_z_mm"], 260.0, places=2)

            ply_path = Path(tmp) / "pyramid.ply"
            _write_binary_le_ply_mesh(ply_path, 140.0, 140.0, 190.0)
            res_ply = inspect_scan_model(str(ply_path))
            self.assertEqual(res_ply["file_format"], "ply")
            self.assertEqual(res_ply["format_variant"], "binary_little_endian")
            self.assertEqual(res_ply["vertex_count"], 5)
            self.assertEqual(res_ply["face_count"], 6)
            self.assertAlmostEqual(res_ply["bbox_mm"]["height_z_mm"], 190.0, places=2)

    def test_point_cloud_ply_rejected_with_revo_scan_guidance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pc_path = Path(tmp) / "cloud.ply"
            _write_point_cloud_ply(pc_path)
            with self.assertRaises(ScanModelError) as ctx:
                inspect_scan_model(str(pc_path))
            self.assertEqual(ctx.exception.code, "POINT_CLOUD_UNSUPPORTED")
            self.assertIn("Revo Scan", ctx.exception.message)
            self.assertIn("建网", ctx.exception.message)

            # Verify RPC response preserves structured error code
            resp, should_exit = handle_request(
                {"id": 99, "method": "inspect_scan_model", "params": {"file_path": str(pc_path)}}
            )
            self.assertFalse(should_exit)
            self.assertFalse(resp["ok"])
            self.assertEqual(resp["error"]["code"], "POINT_CLOUD_UNSUPPORTED")
            self.assertIn("Revo Scan", resp["error"]["message"])

    def test_unit_anomaly_detection_and_explicit_conversion_never_silent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Suspected meters (0.12 x 0.12 x 0.24 m)
            meters_stl = Path(tmp) / "vase_in_meters.stl"
            _write_box_ascii_stl(meters_stl, 0.12, 0.12, 0.24)

            raw_res = inspect_scan_model(str(meters_stl), scale_factor=1.0)
            self.assertEqual(raw_res["unit_check"]["status"], "warning")
            self.assertEqual(raw_res["unit_check"]["suspected_unit"], "m")
            self.assertEqual(raw_res["unit_check"]["suggested_scale_factor"], 1000.0)
            # Must NOT silently rescale!
            self.assertAlmostEqual(raw_res["bbox_mm"]["height_z_mm"], 0.24, places=3)

            # Explicit operator confirmation with scale_factor = 1000
            scaled_res = inspect_scan_model(str(meters_stl), scale_factor=1000.0)
            self.assertAlmostEqual(scaled_res["bbox_mm"]["length_x_mm"], 120.0, places=2)
            self.assertAlmostEqual(scaled_res["bbox_mm"]["height_z_mm"], 240.0, places=2)

            # 2. Suspected centimeters (12 x 12 x 24 cm)
            cm_stl = Path(tmp) / "vase_in_cm.stl"
            _write_box_ascii_stl(cm_stl, 12.0, 12.0, 24.0)
            cm_res = inspect_scan_model(str(cm_stl), scale_factor=1.0)
            self.assertEqual(cm_res["unit_check"]["status"], "warning")
            self.assertEqual(cm_res["unit_check"]["suspected_unit"], "cm")
            self.assertEqual(cm_res["unit_check"]["suggested_scale_factor"], 10.0)
            # Not silently scaled
            self.assertAlmostEqual(cm_res["bbox_mm"]["height_z_mm"], 24.0, places=2)

            # 3. RPC generate_demo_bottle_stl roundtrip
            demo_out = Path(tmp) / "rpc_demo.stl"
            resp, _ = handle_request(
                {
                    "id": 100,
                    "method": "generate_demo_bottle_stl",
                    "params": {"output_path": str(demo_out)},
                }
            )
            self.assertTrue(resp["ok"])
            self.assertAlmostEqual(resp["result"]["bbox_mm"]["height_z_mm"], 240.0, places=2)

    def test_large_mesh_voxel_lod_decimation_preserves_original_counts_and_bbox(self) -> None:
        """Dense mesh > max_preview_triangles is voxel-decimated smoothly without touching source data."""
        from packstudio_sidecar.scan_model import _build_preview_mesh

        # Build a dense 120x120x240 mm cylindrical shell (~200k triangles)
        n_theta = 320
        n_rings = 320
        thetas = np.linspace(0.0, 2.0 * np.pi, n_theta, endpoint=False)
        zs = np.linspace(0.0, 240.0, n_rings)
        cos_t, sin_t = np.cos(thetas), np.sin(thetas)
        verts = np.empty((n_rings * n_theta, 3), dtype=np.float32)
        for r, z in enumerate(zs):
            rad = 45.0 + 15.0 * np.sin(np.pi * z / 240.0)
            b = r * n_theta
            verts[b : b + n_theta, 0] = rad * cos_t
            verts[b : b + n_theta, 1] = rad * sin_t
            verts[b : b + n_theta, 2] = z

        r_idx = np.arange(n_rings - 1, dtype=np.uint32)[:, None]
        s_idx = np.arange(n_theta, dtype=np.uint32)[None, :]
        sn_idx = (s_idx + 1) % n_theta
        a = r_idx * n_theta + s_idx
        b = r_idx * n_theta + sn_idx
        c = (r_idx + 1) * n_theta + sn_idx
        d = (r_idx + 1) * n_theta + s_idx
        f1 = np.stack([a, b, c], axis=-1).reshape(-1, 3)
        f2 = np.stack([a, c, d], axis=-1).reshape(-1, 3)
        faces = np.vstack([f1, f2])
        self.assertGreater(faces.shape[0], 200_000)

        preview = _build_preview_mesh(verts, faces, max_preview_triangles=40_000)
        self.assertTrue(preview["is_decimated"])
        self.assertEqual(preview["decimation_method"], "voxel_clustering")
        self.assertIsNone(preview["decimation_warning"])
        self.assertGreater(preview["preview_triangle_count"], 5_000)
        self.assertLessEqual(preview["preview_triangle_count"], 40_000)

        v_bytes = base64.b64decode(preview["vertices_f32_b64"])
        pv = np.frombuffer(v_bytes, dtype="<f4").reshape(-1, 3)
        self.assertEqual(pv.shape[0], preview["preview_vertex_count"])
        span = np.max(pv, axis=0) - np.min(pv, axis=0)
        self.assertAlmostEqual(float(span[0]), 120.0, delta=3.0)
        self.assertAlmostEqual(float(span[1]), 120.0, delta=3.0)
        self.assertAlmostEqual(float(span[2]), 240.0, delta=3.0)

    def test_voxel_lod_fallback_reports_explicit_warning_and_never_silent(self) -> None:
        """When extreme geometry distribution triggers stride fallback, warning must be surfaced explicitly."""
        from packstudio_sidecar.scan_model import (
            STRIDE_FALLBACK_DECIMATION_WARNING,
            _build_preview_mesh,
        )

        # Dense tiny cluster inside [0, 0.05] mm + one distant outlier vertex at 1000 mm:
        # voxel cell_size (~100 mm) collapses the entire micro-patch into a single voxel,
        # forcing valid_faces == 0 and exercising the deterministic stride_fallback branch.
        rng = np.random.default_rng(29)
        n_tris = 1_200
        patch_verts = rng.uniform(0.0, 0.05, size=(n_tris * 3, 3)).astype(np.float32)
        outlier = np.array([[1000.0, 1000.0, 1000.0]], dtype=np.float32)
        verts = np.vstack([patch_verts, outlier])
        faces = np.arange(n_tris * 3, dtype=np.uint32).reshape(n_tris, 3)

        preview = _build_preview_mesh(verts, faces, max_preview_triangles=200)
        self.assertTrue(preview["is_decimated"])
        self.assertEqual(preview["decimation_method"], "stride_fallback")
        self.assertEqual(preview["decimation_warning"], STRIDE_FALLBACK_DECIMATION_WARNING)
        self.assertIn("均匀抽稀", preview["decimation_warning"])
        self.assertIn("原始模型", preview["decimation_warning"])
        self.assertGreater(preview["preview_triangle_count"], 0)
        self.assertLessEqual(preview["preview_triangle_count"], 200)


if __name__ == "__main__":
    unittest.main()
