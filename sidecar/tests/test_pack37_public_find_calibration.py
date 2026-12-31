"""Reproducible evidence for the Pack-37 public-find view calibration check."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from packstudio_sidecar import contour


DATA = Path(__file__).parent / "data" / "real_three_view" / "public_finds"


def _run_view(image: np.ndarray, crop_xyxy: tuple[int, int, int, int], px_per_mm: float):
    x0, y0, x1, y1 = crop_xyxy
    cropped = image[y0:y1, x0:x1].copy()
    # Exercise the public path with a lossless, original-scale temporary crop.
    with tempfile.TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / "view.png"
        if not cv2.imwrite(str(path), cropped):
            raise AssertionError("failed to write temporary lossless view crop")
        inspected = contour.inspect_image(str(path))
        result = contour.process_photo_contour(
            str(path),
            px_per_mm=px_per_mm,
            threshold=inspected["suggested_threshold"],
            foreground_mode="auto",
        )
    return cropped, inspected, result


def _run_full_image(image: np.ndarray, px_per_mm: float, preview_max_dim: int | None = None):
    # Exercise the public read-from-disk path with a lossless, original-scale full-frame PNG.
    with tempfile.TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / "view.png"
        if not cv2.imwrite(str(path), image):
            raise AssertionError("failed to write temporary lossless full-frame image")
        inspected = contour.inspect_image(str(path))
        result = contour.process_photo_contour(
            str(path),
            px_per_mm=px_per_mm,
            threshold=inspected["suggested_threshold"],
            foreground_mode="auto",
            preview_max_dim=preview_max_dim,
        )
    return inspected, result


class Pack37PublicFindCalibrationTest(unittest.TestCase):
    def test_sources_and_measured_views(self):
        metadata = json.loads((DATA / "metadata.json").read_text(encoding="utf-8"))
        cases = {entry["find_id"]: entry for entry in metadata["cases"]}

        for find_id in (594432, 796466):
            case = cases[find_id]
            image_path = DATA / case["image_file"]
            raw = image_path.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), case["image_sha256"])
            image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
            self.assertIsNotNone(image)
            self.assertEqual([image.shape[1], image.shape[0]], case["image_size_px"])

            scale = case["calibration"]["px_per_mm"]
            ruler = case["calibration"]
            measured_scale = contour.calibrate_scale(
                ruler["endpoint1_px"], ruler["endpoint2_px"], ruler["ruler_interval_mm"]
            )
            self.assertEqual(measured_scale["px_per_mm"], scale)

            outputs = {}
            for view in case["views"]:
                cropped, inspected, result = _run_view(
                    image, tuple(view["crop_xyxy_px"]), scale
                )
                outputs[view["role"]] = result
                bbox = result["base_contour"]["bbox_mm"]
                self.assertEqual(inspected["suggested_threshold"], view["inspect_threshold"])
                self.assertEqual(inspected["suggested_foreground_mode"], "dark")
                self.assertEqual(result["resolved_foreground_mode"], "dark")
                self.assertEqual(result["candidate_contour_count"], view["candidate_count"])
                expected_bbox = view["measured_bbox_mm"]
                self.assertAlmostEqual(bbox["width_mm"], expected_bbox["width"], places=4)
                self.assertAlmostEqual(bbox["height_mm"], expected_bbox["height"], places=4)
                actual_xyxy = [
                    bbox["min_x_mm"] * scale,
                    bbox["min_y_mm"] * scale,
                    bbox["max_x_mm"] * scale,
                    bbox["max_y_mm"] * scale,
                ]
                for actual, expected in zip(actual_xyxy, view["selected_bbox_xyxy_crop_px"]):
                    self.assertAlmostEqual(actual, expected, delta=0.1)
                self.assertGreater(bbox["min_x_mm"], 0)
                self.assertGreater(bbox["min_y_mm"], 0)
                self.assertLess(bbox["max_x_mm"] * scale, cropped.shape[1])
                self.assertLess(bbox["max_y_mm"] * scale, cropped.shape[0])
                for axis, measured_key, truth_key in (
                    ("width", "width_mm", "width"),
                    ("height", "height_mm", "height"),
                ):
                    measured = bbox[measured_key]
                    truth = view["reference_bbox_mm"][truth_key]
                    tolerance = max(truth * 0.05, 2.0)
                    self.assertLessEqual(abs(measured - truth), tolerance, (find_id, view["role"], axis))

            if find_id == 594432:
                protrusion = case["protrusion_evidence"]
                contour_px = np.asarray(outputs["wide face, apparent front/three-quarter view"]["base_contour"]["polyline_mm"]) * scale
                y0, y1 = protrusion["band_y_px"]
                cap_band = contour_px[(contour_px[:, 1] >= y0) & (contour_px[:, 1] <= y1)]
                self.assertEqual(len(cap_band), protrusion["fitted_boundary_point_count"])
                actual_span = [float(cap_band[:, 0].min()), float(cap_band[:, 0].max())]
                for actual, expected in zip(actual_span, protrusion["x_span_px"]):
                    self.assertAlmostEqual(actual, expected, delta=0.1)
                self.assertAlmostEqual(actual_span[1] - actual_span[0], protrusion["span_px"], delta=0.1)

        spindle = cases[116195]
        self.assertEqual(spindle["license"], "CC BY-SA 4.0")
        self.assertIn("creativecommons.org/licenses/by-sa/4.0", spindle["license_url"])
        self.assertIn("Caroline McDonald", spindle["author_attribution"])
        self.assertIn("Portable Antiquities Scheme", spindle["author_attribution"])
        self.assertIn("CC BY-SA 4.0", spindle["modification"])

        for view in spindle["views"]:
            image_path = DATA / view["image_file"]
            raw = image_path.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), view["image_sha256"])
            self.assertEqual(hashlib.sha1(raw).hexdigest(), view["image_sha1"])
            image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
            self.assertIsNotNone(image)
            self.assertEqual([image.shape[1], image.shape[0]], view["image_size_px"])

            ruler = view["calibration"]
            scale = ruler["px_per_mm"]
            measured_scale = contour.calibrate_scale(
                ruler["endpoint1_px"], ruler["endpoint2_px"], ruler["ruler_interval_mm"]
            )
            self.assertEqual(measured_scale["px_per_mm"], scale)

            inspected, result = _run_full_image(image, scale)
            _, preview = _run_full_image(image, scale, preview_max_dim=1200)
            bbox = result["base_contour"]["bbox_mm"]
            preview_bbox = preview["base_contour"]["bbox_mm"]

            self.assertEqual(inspected["suggested_threshold"], view["inspect_threshold"])
            self.assertEqual(inspected["suggested_foreground_mode"], view["inspect_polarity"])
            self.assertEqual(result["resolved_foreground_mode"], view["inspect_polarity"])
            self.assertEqual(result["candidate_contour_count"], view["candidate_count"])

            expected_bbox = view["measured_bbox_mm"]
            self.assertAlmostEqual(bbox["width_mm"], expected_bbox["width"], places=4)
            self.assertAlmostEqual(bbox["height_mm"], expected_bbox["height"], places=4)
            self.assertAlmostEqual(bbox["width_mm"], preview_bbox["width_mm"], delta=0.3)
            self.assertAlmostEqual(bbox["height_mm"], preview_bbox["height_mm"], delta=0.3)

            actual_xyxy = [
                bbox["min_x_mm"] * scale,
                bbox["min_y_mm"] * scale,
                bbox["max_x_mm"] * scale,
                bbox["max_y_mm"] * scale,
            ]
            for actual, expected in zip(actual_xyxy, view["selected_bbox_xyxy_px"]):
                self.assertAlmostEqual(actual, expected, delta=0.1)
            # Confirm the selected subject stays cleanly above the bottom ruler strip.
            self.assertGreater(actual_xyxy[0], 0.0)
            self.assertGreater(actual_xyxy[1], 0.0)
            self.assertLess(actual_xyxy[2], image.shape[1])
            self.assertLess(actual_xyxy[3], 1400.0)

            for axis, measured_key, truth_key in (
                ("width", "width_mm", "width"),
                ("height", "height_mm", "height"),
            ):
                measured = bbox[measured_key]
                truth = view["reference_bbox_mm"][truth_key]
                tolerance = max(truth * 0.05, 2.0)
                self.assertLessEqual(abs(measured - truth), tolerance, (116195, view["role"], axis))

            # Preserve pack-38 RETR_EXTERNAL solid hole-filling on the perforated top view.
            self.assertAlmostEqual(
                result["base_contour"]["area_mm2"], view["filled_area_mm2"], delta=1.0
            )
            if view["role"] == "top":
                self.assertGreater(result["base_contour"]["area_mm2"], 650.0)

        self.assertIsNone(cases[957429]["source_page"])
        self.assertTrue(cases[957429]["missing_evidence"])


if __name__ == "__main__":
    unittest.main()
