"""Unit and acceptance tests for Three-View Visual Hull 3D preview & binary STL export (mm)."""

from __future__ import annotations

import base64
import io
import json
import math
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from packstudio_sidecar.layers import generate_layer_plan
from packstudio_sidecar.profile import extract_height_profile
from packstudio_sidecar.server import handle_request, serve_stdio
from packstudio_sidecar.visual_hull import (
    STL_APPROX_FILENAME_TAG,
    export_visual_hull_stl,
    generate_visual_hull_3d,
)


def _circle_poly_mm(cx: float, cy: float, rx: float, ry: float, n: int = 36) -> list[list[float]]:
    pts: list[list[float]] = []
    for i in range(n):
        a = (2.0 * math.pi * i) / n
        pts.append([round(cx + rx * math.cos(a), 3), round(cy + ry * math.sin(a), 3)])
    return pts


def _demo_vase_elevation_mm() -> list[list[float]]:
    """Matches src-tauri/src/demo_data.rs build_vase_elevation_pts() (150mm base -> 69mm rim, 120mm tall)."""
    return [
        [85.5, 35.0],
        [154.5, 35.0],
        [162.0, 55.0],
        [176.0, 78.0],
        [188.0, 112.0],
        [195.0, 155.0],
        [45.0, 155.0],
        [52.0, 112.0],
        [64.0, 78.0],
        [78.0, 55.0],
    ]


class VisualHull3DTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_demo_vase_generates_tapered_bottle_within_5mm_and_aligns_layers(self) -> None:
        """Acceptance: demo bottle produces narrow-top/wide-bottom bottle,
        bbox deviation <= 5mm, and per-layer cutting planes align with layer contours.
        """
        top_poly = _circle_poly_mm(120.0, 95.0, 75.0, 75.0, n=20)
        front_poly = _demo_vase_elevation_mm()
        side_poly = _demo_vase_elevation_mm()

        profile = extract_height_profile(
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
            front_polyline_mm=front_poly,
            side_polyline_mm=side_poly,
            top_bbox_mm={"width_mm": 150.0, "height_mm": 150.0},
        )
        self.assertTrue(profile["success"])
        plan = generate_layer_plan(
            base_polyline_mm=top_poly,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.5,
            profile_layer_scales=profile["layer_scales"],
            profile_mode=profile["mode"],
        )

        progress_events: list[tuple[int, str]] = []
        res = generate_visual_hull_3d(
            top_polyline_mm=top_poly,
            front_polyline_mm=front_poly,
            side_polyline_mm=side_poly,
            voxel_size_mm=2.0,
            top_px_per_mm=2.0,
            front_px_per_mm=2.0,
            side_px_per_mm=2.0,
            layer_plan=plan,
            progress_cb=lambda pct, stage: progress_events.append((pct, stage)),
        )

        self.assertEqual(res["unit"], "mm")
        self.assertTrue(res["is_approximate"])
        self.assertFalse(res["measurement_grade"])
        self.assertFalse(res["cutting_reference_allowed"])
        self.assertIn("非测量级", res["disclaimer"])
        self.assertIn("三维扫描", res["disclaimer"])

        # Progress callback fired monotonically and reached 100
        self.assertGreaterEqual(len(progress_events), 5)
        self.assertEqual(progress_events[-1][0], 100)
        pcts = [p for p, _ in progress_events]
        self.assertEqual(pcts, sorted(pcts))

        # Bounding box deviation <= 5mm (actually <= 2.5mm at 2mm resolution)
        bbox = res["model_bbox_mm"]
        dev = res["bbox_deviation_mm"]
        self.assertTrue(dev["within_threshold"], msg=f"Unexpected bbox deviation: {dev}")
        self.assertLessEqual(dev["max_abs_deviation_mm"], 5.0)
        self.assertAlmostEqual(bbox["length_x_mm"], 150.0, delta=3.0)
        self.assertAlmostEqual(bbox["width_y_mm"], 150.0, delta=3.0)
        self.assertAlmostEqual(bbox["height_z_mm"], 120.0, delta=3.0)

        # Verify narrow-top / wide-bottom bottle silhouette from decoded mesh vertices
        verts = np.frombuffer(
            base64.b64decode(res["mesh"]["vertices_f32_b64"]), dtype="<f4"
        ).reshape((-1, 3))
        low_band = verts[(verts[:, 2] >= 5.0) & (verts[:, 2] <= 25.0)]
        mid_band = verts[(verts[:, 2] >= 55.0) & (verts[:, 2] <= 75.0)]
        top_band = verts[(verts[:, 2] >= 100.0) & (verts[:, 2] <= 118.0)]
        w_low = float(np.max(low_band[:, 0]) - np.min(low_band[:, 0]))
        w_mid = float(np.max(mid_band[:, 0]) - np.min(mid_band[:, 0]))
        w_top = float(np.max(top_band[:, 0]) - np.min(top_band[:, 0]))
        self.assertGreater(w_low, w_mid)
        self.assertGreater(w_mid, w_top)
        self.assertGreater(w_low, 130.0)
        self.assertLess(w_top, 95.0)

        # Per-layer validation: all 4 layers align within <= 5.0mm
        lv = res["layer_validation"]
        self.assertEqual(lv["layer_count"], 4)
        self.assertEqual(lv["warning_count"], 0, msg=f"Layer warnings: {lv['layers']}")
        for item in lv["layers"]:
            self.assertTrue(item["has_hull_section"])
            self.assertFalse(item["exceeds_threshold"])
            self.assertLessEqual(item["max_deviation_mm"], 5.0)
            self.assertGreaterEqual(len(item["hull_section_centered_mm"]), 4)
            self.assertGreaterEqual(len(item["design_centered_mm"]), 4)

    def test_layer_deviation_over_5mm_triggers_yellow_warning(self) -> None:
        """When a layer's scale is significantly off, validation flags > 5mm warning."""
        top_poly = _circle_poly_mm(120.0, 95.0, 75.0, 75.0, n=32)
        front_poly = _demo_vase_elevation_mm()
        side_poly = _demo_vase_elevation_mm()

        plan_bad = generate_layer_plan(
            base_polyline_mm=top_poly,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.5,
            layer_overrides=[
                {"layer_index": 3, "scale_x_ratio": 0.45, "scale_y_ratio": 0.45, "scale_source": "manual"}
            ],
        )

        res = generate_visual_hull_3d(
            top_polyline_mm=top_poly,
            front_polyline_mm=front_poly,
            side_polyline_mm=side_poly,
            voxel_size_mm=2.0,
            top_px_per_mm=2.0,
            front_px_per_mm=2.0,
            side_px_per_mm=2.0,
            layer_plan=plan_bad,
        )
        lv = res["layer_validation"]
        self.assertGreaterEqual(lv["warning_count"], 1)
        l3 = next(item for item in lv["layers"] if item["layer_index"] == 3)
        self.assertTrue(l3["exceeds_threshold"])
        self.assertGreater(l3["max_deviation_mm"], 5.0)
        self.assertIn("标定", l3["warning_message"])
        self.assertIn("缩放", l3["warning_message"])

    def test_missing_views_and_calibration_and_unclosed_contours_fail_explicitly(self) -> None:
        """Missing side/front/top view, missing calibration, or unclosed contour must error explicitly."""
        top_poly = _circle_poly_mm(100.0, 100.0, 50.0, 40.0)
        front_poly = _demo_vase_elevation_mm()
        side_poly = _demo_vase_elevation_mm()

        # Missing side view
        with self.assertRaises(ValueError) as ctx_side:
            generate_visual_hull_3d(
                top_polyline_mm=top_poly,
                front_polyline_mm=front_poly,
                side_polyline_mm=None,
            )
        self.assertIn("侧面图", str(ctx_side.exception))

        # Missing front view
        with self.assertRaises(ValueError) as ctx_front:
            generate_visual_hull_3d(
                top_polyline_mm=top_poly,
                front_polyline_mm=[],
                side_polyline_mm=side_poly,
            )
        self.assertIn("正面图", str(ctx_front.exception))

        # Missing calibration on front view
        with self.assertRaises(ValueError) as ctx_cal:
            generate_visual_hull_3d(
                top_polyline_mm=top_poly,
                front_polyline_mm=front_poly,
                side_polyline_mm=side_poly,
                top_px_per_mm=2.0,
                front_px_per_mm=0.0,
                side_px_per_mm=2.0,
            )
        self.assertIn("正面图", str(ctx_cal.exception))
        self.assertIn("标定", str(ctx_cal.exception))

        # Explicitly unclosed contour flag
        with self.assertRaises(ValueError) as ctx_closed:
            generate_visual_hull_3d(
                top_polyline_mm=top_poly,
                front_polyline_mm=front_poly,
                side_polyline_mm=side_poly,
                top_closed=False,
            )
        self.assertIn("未闭合", str(ctx_closed.exception))

        # Open dense arc with huge closing gap (missing half of circle)
        open_arc = [
            [round(100.0 + 50.0 * math.cos(math.pi * i / 20.0), 3),
             round(100.0 + 50.0 * math.sin(math.pi * i / 20.0), 3)]
            for i in range(21)
        ]
        with self.assertRaises(ValueError) as ctx_gap:
            generate_visual_hull_3d(
                top_polyline_mm=open_arc,
                front_polyline_mm=front_poly,
                side_polyline_mm=side_poly,
            )
        self.assertIn("未闭合", str(ctx_gap.exception))

    def test_stl_export_filename_marker_and_binary_format(self) -> None:
        """Exported binary STL enforces required filename marker and valid binary layout."""
        top_poly = _circle_poly_mm(120.0, 95.0, 75.0, 75.0, n=24)
        front_poly = _demo_vase_elevation_mm()
        side_poly = _demo_vase_elevation_mm()

        built = generate_visual_hull_3d(
            top_polyline_mm=top_poly,
            front_polyline_mm=front_poly,
            side_polyline_mm=side_poly,
            voxel_size_mm=3.0,
            top_px_per_mm=2.0,
            front_px_per_mm=2.0,
            side_px_per_mm=2.0,
        )

        # Even if caller omits tag, exporter appends the mandatory approximate-model tag
        raw_target = self.tmp_path / "DEMO-PS-V1-VASE.stl"
        exp = export_visual_hull_stl(
            output_path=str(raw_target),
            vertices_f32_b64=built["mesh"]["vertices_f32_b64"],
            indices_u32_b64=built["mesh"]["indices_u32_b64"],
            task_code="DEMO-PS-V1-VASE",
        )
        out_file = Path(exp["output_path"])
        self.assertTrue(out_file.is_file())
        self.assertIn(STL_APPROX_FILENAME_TAG, out_file.name)
        self.assertTrue(out_file.name.endswith(".stl"))

        data = out_file.read_bytes()
        self.assertGreater(len(data), 84)
        tri_count = struct.unpack("<I", data[80:84])[0]
        self.assertEqual(tri_count, built["mesh"]["triangle_count"])
        self.assertEqual(len(data), 84 + 50 * tri_count)
        self.assertIn(b"NON-MEASUREMENT", data[:80])

    def test_stdio_streaming_progress_and_rpc_methods(self) -> None:
        """Stdio server emits progress messages when stream_progress=True, followed by final result."""
        top_poly = _circle_poly_mm(120.0, 95.0, 60.0, 60.0, n=24)
        front_poly = _demo_vase_elevation_mm()
        side_poly = _demo_vase_elevation_mm()

        req = {
            "id": 77,
            "method": "generate_visual_hull_3d",
            "stream_progress": True,
            "params": {
                "top_polyline_mm": top_poly,
                "front_polyline_mm": front_poly,
                "side_polyline_mm": side_poly,
                "voxel_size_mm": 4.0,
                "top_px_per_mm": 2.0,
                "front_px_per_mm": 2.0,
                "side_px_per_mm": 2.0,
            },
        }
        stdin_buf = io.StringIO(json.dumps(req) + "\n")
        stdout_buf = io.StringIO()
        rc = serve_stdio(stdin=stdin_buf, stdout=stdout_buf)
        self.assertEqual(rc, 0)

        lines = [json.loads(ln) for ln in stdout_buf.getvalue().splitlines() if ln.strip()]
        self.assertGreaterEqual(len(lines), 3)
        progress_msgs = [m for m in lines if m.get("type") == "progress"]
        self.assertGreaterEqual(len(progress_msgs), 2)
        self.assertTrue(all(m["id"] == 77 for m in progress_msgs))
        final_msg = lines[-1]
        self.assertEqual(final_msg["id"], 77)
        self.assertTrue(final_msg["ok"])
        self.assertGreater(final_msg["result"]["mesh"]["triangle_count"], 100)

        # Direct handle_request for STL export
        stl_out = self.tmp_path / f"vase_{STL_APPROX_FILENAME_TAG}.stl"
        resp, should_exit = handle_request(
            {
                "id": 78,
                "method": "export_visual_hull_stl",
                "params": {
                    "output_path": str(stl_out),
                    "vertices_f32_b64": final_msg["result"]["mesh"]["vertices_f32_b64"],
                    "indices_u32_b64": final_msg["result"]["mesh"]["indices_u32_b64"],
                    "task_code": "DEMO-PS-V1-VASE",
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"], resp)
        self.assertTrue(Path(resp["result"]["output_path"]).is_file())


if __name__ == "__main__":
    unittest.main()
