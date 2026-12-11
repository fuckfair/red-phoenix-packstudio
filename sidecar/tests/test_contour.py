"""Unit tests for OpenCV contour extraction, calibration, spline fitting, and outward offset."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from packstudio_sidecar.contour import (
    calibrate_scale,
    inspect_image,
    offset_polygon_outward_mm,
    process_photo_contour,
    refit_manual_contour,
    simplify_and_fit_spline,
)
from packstudio_sidecar.server import handle_request


class ContourPipelineTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_calibrate_scale_exact(self) -> None:
        res = calibrate_scale([100.0, 200.0], [400.0, 600.0], actual_length_mm=100.0)
        # 3-4-5 right triangle: distance = 500 px over 100 mm => 5 px/mm
        self.assertAlmostEqual(res["pixel_distance_px"], 500.0, places=4)
        self.assertAlmostEqual(res["px_per_mm"], 5.0, places=6)
        self.assertAlmostEqual(res["mm_per_px"], 0.2, places=6)

        with self.assertRaises(ValueError):
            calibrate_scale([10.0, 10.0], [10.0, 10.0], 50.0)

        with self.assertRaises(ValueError):
            calibrate_scale([0.0, 0.0], [100.0, 0.0], 0.0)

    def test_rectangle_sample_photo_accuracy_and_5mm_offset(self) -> None:
        # 5.0 px/mm scale: 120mm x 80mm dark object on bright background (600px x 400px).
        px_per_mm = 5.0
        img = np.full((900, 1200, 3), 245, dtype=np.uint8)
        # Main subject: x in [200, 800), y in [200, 600) => 600px x 400px = 120mm x 80mm
        cv2.rectangle(img, (200, 200), (799, 599), (45, 52, 60), thickness=-1)
        # Smaller ruler bar to the right (500px x 30px = 100mm x 6mm)
        cv2.rectangle(img, (900, 150), (930, 650), (30, 30, 30), thickness=-1)

        photo_path = self.tmp_path / "sample_rect.png"
        cv2.imwrite(str(photo_path), img)

        meta = inspect_image(str(photo_path))
        self.assertEqual(meta["width_px"], 1200)
        self.assertEqual(meta["height_px"], 900)
        self.assertEqual(meta["suggested_foreground_mode"], "dark")

        cal = calibrate_scale([915.0, 150.0], [915.0, 650.0], actual_length_mm=100.0)
        self.assertAlmostEqual(cal["px_per_mm"], px_per_mm, places=4)

        result = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=cal["px_per_mm"],
            threshold=meta["suggested_threshold"],
            foreground_mode="auto",
            offset_mm=5.0,
            tolerance_mm=0.5,
        )

        self.assertEqual(result["unit"], "mm")
        self.assertEqual(result["resolved_foreground_mode"], "dark")

        base = result["base_contour"]
        self.assertLessEqual(base["max_error_mm"], 0.5)
        self.assertLess(abs(base["bbox_mm"]["width_mm"] - 120.0), 1.0)
        self.assertLess(abs(base["bbox_mm"]["height_mm"] - 80.0), 1.0)

        offset = result["offset_contour"]
        self.assertIsNotNone(offset)
        self.assertLessEqual(offset["max_error_mm"], 0.5)

        delta_w = offset["bbox_mm"]["width_mm"] - base["bbox_mm"]["width_mm"]
        delta_h = offset["bbox_mm"]["height_mm"] - base["bbox_mm"]["height_mm"]
        self.assertAlmostEqual(delta_w, 10.0, delta=0.35)
        self.assertAlmostEqual(delta_h, 10.0, delta=0.35)

    def test_curved_light_artifact_on_dark_background(self) -> None:
        # 4.0 px/mm scale: bright ellipse 160mm x 100mm (axes 320px x 200px) on dark velvet.
        px_per_mm = 4.0
        img = np.full((800, 1000, 3), 18, dtype=np.uint8)
        cv2.ellipse(img, (500, 400), (320, 200), 0, 0, 360, (235, 232, 225), thickness=-1)

        photo_path = self.tmp_path / "sample_porcelain.jpg"
        cv2.imwrite(str(photo_path), img, [int(cv2.IMWRITE_JPEG_QUALITY), 95])

        result = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=px_per_mm,
            threshold=120,
            foreground_mode="auto",
            offset_mm=5.0,
            tolerance_mm=0.5,
        )

        self.assertEqual(result["resolved_foreground_mode"], "light")
        base = result["base_contour"]
        offset = result["offset_contour"]
        self.assertIsNotNone(offset)

        # Simplification must significantly compress raw pixel contour while respecting 0.5mm bound.
        self.assertLess(base["simplified_point_count"], base["raw_point_count"] * 0.25)
        self.assertLessEqual(base["max_error_mm"], 0.5)
        self.assertLessEqual(offset["max_error_mm"], 0.5)

        # Accuracy vs true 160mm x 100mm dimensions.
        self.assertLess(abs(base["bbox_mm"]["width_mm"] - 160.0), 1.5)
        self.assertLess(abs(base["bbox_mm"]["height_mm"] - 100.0), 1.5)

        # +5mm offset increases width and height by ~10mm.
        delta_w = offset["bbox_mm"]["width_mm"] - base["bbox_mm"]["width_mm"]
        delta_h = offset["bbox_mm"]["height_mm"] - base["bbox_mm"]["height_mm"]
        self.assertAlmostEqual(delta_w, 10.0, delta=0.4)
        self.assertAlmostEqual(delta_h, 10.0, delta=0.4)

    def test_concave_l_shape_outward_offset_and_tight_tolerance(self) -> None:
        # Concave L-shape: outer span 100mm x 80mm.
        l_shape = np.array(
            [
                [0.0, 0.0],
                [100.0, 0.0],
                [100.0, 30.0],
                [35.0, 30.0],
                [35.0, 80.0],
                [0.0, 80.0],
            ],
            dtype=np.float64,
        )
        expanded = offset_polygon_outward_mm(l_shape, offset_mm=5.0)
        fitted = simplify_and_fit_spline(expanded, tolerance_mm=0.2)

        self.assertLessEqual(fitted["max_error_mm"], 0.2)
        self.assertAlmostEqual(fitted["bbox_mm"]["width_mm"], 110.0, delta=0.2)
        self.assertAlmostEqual(fitted["bbox_mm"]["height_mm"], 90.0, delta=0.2)

    def test_rpc_endpoints_over_handle_request(self) -> None:
        img = np.full((400, 400, 3), 250, dtype=np.uint8)
        cv2.circle(img, (200, 200), 100, (30, 30, 30), thickness=-1)
        photo_path = self.tmp_path / "circle.png"
        cv2.imwrite(str(photo_path), img)

        resp_inspect, should_exit = handle_request(
            {"id": 1, "method": "inspect_image", "params": {"image_path": str(photo_path)}}
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp_inspect["ok"])
        self.assertEqual(resp_inspect["result"]["width_px"], 400)

        resp_cal, _ = handle_request(
            {
                "id": 2,
                "method": "calibrate_scale",
                "params": {
                    "point1_px": [0.0, 0.0],
                    "point2_px": [200.0, 0.0],
                    "actual_length_mm": 100.0,
                },
            }
        )
        self.assertTrue(resp_cal["ok"])
        self.assertAlmostEqual(resp_cal["result"]["px_per_mm"], 2.0, places=4)

        resp_extract, _ = handle_request(
            {
                "id": 3,
                "method": "extract_contour",
                "params": {
                    "image_path": str(photo_path),
                    "px_per_mm": 2.0,
                    "threshold": 128,
                    "foreground_mode": "auto",
                    "offset_mm": 5.0,
                    "tolerance_mm": 0.5,
                },
            }
        )
        self.assertTrue(resp_extract["ok"])
        base_bbox = resp_extract["result"]["base_contour"]["bbox_mm"]
        offset_bbox = resp_extract["result"]["offset_contour"]["bbox_mm"]
        # Radius 100px at 2px/mm => diameter 100mm
        self.assertLess(abs(base_bbox["width_mm"] - 100.0), 1.5)
        self.assertLess(abs(base_bbox["height_mm"] - 100.0), 1.5)
        self.assertAlmostEqual(offset_bbox["width_mm"] - base_bbox["width_mm"], 10.0, delta=0.4)
        self.assertAlmostEqual(offset_bbox["height_mm"] - base_bbox["height_mm"], 10.0, delta=0.4)
        self.assertTrue(math.isfinite(resp_extract["result"]["base_contour"]["area_mm2"]))

    def test_reflective_photo_closing_and_hole_fill(self) -> None:
        # Simulate a glossy dark ceramic on white desk with specular edge notch,
        # large bright interior glare hole, internal clutter, and detached background dust.
        px_per_mm = 5.0
        img = np.full((900, 1200, 3), 245, dtype=np.uint8)
        # Main subject: 120mm x 80mm => 600px x 400px at [200..800) x [200..600)
        cv2.rectangle(img, (200, 200), (799, 599), (40, 42, 48), thickness=-1)
        # Bright specular notch cutting 10px wide across the top edge
        cv2.rectangle(img, (480, 195), (490, 240), (250, 250, 250), thickness=-1)
        # Large bright glare hole inside the subject + dark speck inside the glare hole
        cv2.circle(img, (500, 400), 65, (248, 248, 248), thickness=-1)
        cv2.circle(img, (500, 400), 18, (35, 35, 35), thickness=-1)
        # Detached clutter / small ruler fragment outside
        cv2.rectangle(img, (930, 200), (960, 500), (35, 35, 35), thickness=-1)

        photo_path = self.tmp_path / "reflective_sample.png"
        cv2.imwrite(str(photo_path), img)

        result = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=px_per_mm,
            threshold=140,
            foreground_mode="dark",
            offset_mm=5.0,
            tolerance_mm=0.5,
        )

        base = result["base_contour"]
        # Area should match filled 120mm x 80mm = 9600 mm^2 (no interior glare hole deducted).
        self.assertGreater(base["area_mm2"], 9200.0)
        self.assertLess(abs(base["bbox_mm"]["width_mm"] - 120.0), 1.5)
        self.assertLess(abs(base["bbox_mm"]["height_mm"] - 80.0), 1.5)

        # Ensure contour did not dive deeply into the top edge specular notch (min_y stays near 40mm).
        poly = np.asarray(base["polyline_mm"], dtype=np.float64)
        top_span = poly[(poly[:, 0] > 90.0) & (poly[:, 0] < 105.0) & (poly[:, 1] < 60.0)]
        self.assertGreater(len(top_span), 0)
        self.assertLess(float(np.max(top_span[:, 1])), 43.0)

    def test_downsampled_preview_matches_full_resolution_mm(self) -> None:
        # High-res 2400 x 1800 photo (10 px/mm): 120mm x 80mm subject => 1200px x 800px
        img = np.full((1800, 2400, 3), 240, dtype=np.uint8)
        cv2.rectangle(img, (400, 400), (1599, 1199), (35, 35, 35), thickness=-1)
        photo_path = self.tmp_path / "highres.jpg"
        cv2.imwrite(str(photo_path), img, [int(cv2.IMWRITE_JPEG_QUALITY), 95])

        preview = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=10.0,
            threshold=140,
            foreground_mode="dark",
            offset_mm=5.0,
            tolerance_mm=0.5,
            preview_max_dim=1200,
        )
        full = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=10.0,
            threshold=140,
            foreground_mode="dark",
            offset_mm=5.0,
            tolerance_mm=0.5,
            preview_max_dim=None,
        )

        self.assertTrue(preview["is_preview"])
        self.assertEqual(preview["compute_width_px"], 1200)
        self.assertEqual(preview["image_width_px"], 2400)
        self.assertFalse(full["is_preview"])
        self.assertEqual(full["compute_width_px"], 2400)

        self.assertLess(
            abs(preview["base_contour"]["bbox_mm"]["width_mm"] - full["base_contour"]["bbox_mm"]["width_mm"]),
            0.8,
        )
        self.assertLess(
            abs(preview["base_contour"]["bbox_mm"]["height_mm"] - full["base_contour"]["bbox_mm"]["height_mm"]),
            0.8,
        )

    def test_manual_node_refit_and_offset(self) -> None:
        # Start with a 100mm x 60mm rectangle and drag one corner outward by +10mm in X.
        nodes = [
            [10.0, 10.0],
            [120.0, 10.0],  # Dragged from 110.0 -> 120.0
            [110.0, 70.0],
            [10.0, 70.0],
        ]
        res = refit_manual_contour(
            control_points_mm=nodes,
            px_per_mm=5.0,
            image_width_px=1000,
            image_height_px=800,
            offset_mm=5.0,
            tolerance_mm=0.5,
        )
        self.assertTrue(res["is_manual_edited"])
        self.assertAlmostEqual(res["base_contour"]["bbox_mm"]["width_mm"], 110.0, delta=0.2)
        self.assertAlmostEqual(res["base_contour"]["bbox_mm"]["height_mm"], 60.0, delta=0.2)
        self.assertIsNotNone(res["offset_contour"])
        self.assertAlmostEqual(
            res["offset_contour"]["bbox_mm"]["width_mm"] - res["base_contour"]["bbox_mm"]["width_mm"],
            10.0,
            delta=0.35,
        )

        # Verify RPC endpoint for refit_manual_contour
        rpc_resp, should_exit = handle_request(
            {
                "id": 42,
                "method": "refit_manual_contour",
                "params": {
                    "control_points_mm": nodes,
                    "px_per_mm": 5.0,
                    "image_width_px": 1000,
                    "image_height_px": 800,
                    "offset_mm": 5.0,
                    "tolerance_mm": 0.5,
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(rpc_resp["ok"])
        self.assertTrue(rpc_resp["result"]["is_manual_edited"])


if __name__ == "__main__":
    unittest.main()
