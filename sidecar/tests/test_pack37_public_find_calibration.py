"""Reproducible evidence for the Pack-37 public-find view calibration check."""
from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from packstudio_sidecar import contour


DATA = Path(__file__).parent / "data" / "real_three_view" / "public_finds"


def _run_view(image: np.ndarray, crop_xyxy: tuple[int, int, int, int], px_per_mm: float):
    x0, y0, x1, y1 = crop_xyxy
    cropped = image[y0:y1, x0:x1].copy()
    gray = cv2.cvtColor(cropped, cv2.COLOR_BGR2GRAY)
    cache = contour._CachedImage(
        width_px=cropped.shape[1],
        height_px=cropped.shape[0],
        gray_full=gray,
    )
    # inspect_image and process_photo_contour use their normal implementations; only image
    # acquisition is replaced so the documented, unscaled crop remains in memory.
    with patch.object(contour, "_get_cached_image", return_value=cache):
        inspected = contour.inspect_image("<in-memory-original-scale-crop>")
        result = contour.process_photo_contour(
            "<in-memory-original-scale-crop>",
            px_per_mm=px_per_mm,
            threshold=inspected["suggested_threshold"],
            foreground_mode="auto",
        )
    return cropped, inspected, result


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
                contour_px = np.asarray(outputs["wide face, apparent front/three-quarter view"]["base_contour"]["polyline_mm"]) * scale
                cap_band = contour_px[(contour_px[:, 1] >= 200) & (contour_px[:, 1] <= 650)]
                self.assertGreater(len(cap_band), 0)
                self.assertGreater(float(cap_band[:, 0].max() - cap_band[:, 0].min()), 600.0)

        self.assertIsNone(cases[116195]["image_file"])
        self.assertIsNotNone(cases[116195]["license_status"])
        self.assertIsNone(cases[957429]["source_page"])
        self.assertTrue(cases[957429]["missing_evidence"])


if __name__ == "__main__":
    unittest.main()
