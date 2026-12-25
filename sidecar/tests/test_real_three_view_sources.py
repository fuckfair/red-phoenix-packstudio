"""Integrity checks for the real-photo candidate pack (not dimensional acceptance)."""
import hashlib
import json
import unittest
from pathlib import Path

import cv2


DATA = Path(__file__).parent / "data" / "real_three_view"


class RealThreeViewSourceIntegrityTest(unittest.TestCase):
    def test_cc0_candidate_images_and_metadata_are_consistent(self):
        cases = ["ma4172", "chazen_dish"]
        for case in cases:
            with self.subTest(case=case):
                folder = DATA / case
                metadata = json.loads((folder / "metadata.json").read_text())
                image_path = folder / "photo.jpg"
                self.assertTrue(image_path.is_file())
                self.assertEqual(metadata["real_deviation_test_ready"], False)
                self.assertIsNone(metadata["dimensions_mm"])
                self.assertIsNone(metadata["calibration_reference"])
                self.assertTrue(metadata["missing"])
                self.assertEqual(len(metadata["views"]), 1)
                view = metadata["views"][0]
                self.assertEqual(view["license"], "CC0 1.0")
                self.assertIn("commons.wikimedia.org/wiki/File:", view["source_page"])
                self.assertEqual(hashlib.sha256(image_path.read_bytes()).hexdigest(), view["sha256"])
                decoded = cv2.imread(str(image_path))
                self.assertIsNotNone(decoded)
                self.assertEqual([decoded.shape[1], decoded.shape[0]], view["image_size_px"])

    def test_unready_real_cases_skip_acceptance_but_run_single_image_stage(self):
        """Run image inspection; skip metric acceptance until evidence fields exist."""
        from packstudio_sidecar.contour import inspect_image, process_photo_contour

        for case in ["ma4172", "chazen_dish"]:
            with self.subTest(case=case):
                folder = DATA / case
                metadata = json.loads((folder / "metadata.json").read_text())
                photo = folder / "photo.jpg"
                inspected = inspect_image(str(photo))
                self.assertGreater(inspected["width_px"], 0)
                self.assertGreater(inspected["height_px"], 0)

                required = {
                    "dimensions_mm": metadata.get("dimensions_mm"),
                    "front_view": next((v for v in metadata["views"] if v.get("view_role") == "front"), None),
                    "side_view": next((v for v in metadata["views"] if v.get("view_role") == "side"), None),
                    "top_view": next((v for v in metadata["views"] if v.get("view_role") == "top"), None),
                    "calibration_reference": metadata.get("calibration_reference"),
                    "ground_truth_contour": metadata.get("ground_truth_contour"),
                    "tolerance_mm": metadata.get("tolerance_mm"),
                }
                gaps = [key for key, value in required.items() if not value]
                print(f"{case}: single-image inspect={inspected['width_px']}x{inspected['height_px']}px; acceptance gaps={gaps}")
                if gaps:
                    with self.assertRaisesRegex(ValueError, "calibrate scale"):
                        process_photo_contour(str(photo), px_per_mm=0)
                    self.skipTest(f"{case}: real dimensional acceptance unavailable; missing {', '.join(gaps)}")

                # Ready records must provide evidence; dimensions are checked using
                # the explicitly supplied calibration and truth (never inferred here).
                scale = metadata["calibration_reference"]["px_per_mm"]
                result = process_photo_contour(str(photo), px_per_mm=scale)
                measured = result["base_contour"]["bbox_mm"]
                truth = metadata["ground_truth_contour"]["bbox_mm"]
                tolerance = metadata["tolerance_mm"]
                for axis in ("width_mm", "height_mm"):
                    self.assertLessEqual(abs(measured[axis] - truth[axis]), tolerance)

    def test_synthetic_fixture_exercises_contour_dimensions(self):
        """Synthetic control only: this is not evidence about the artifacts."""
        import numpy as np
        from packstudio_sidecar.contour import process_photo_contour

        path = DATA / "synthetic_control.png"
        image = np.full((160, 220, 3), 240, dtype=np.uint8)
        cv2.rectangle(image, (60, 50), (159, 109), (30, 30, 30), -1)
        self.assertTrue(cv2.imwrite(str(path), image))
        try:
            result = process_photo_contour(str(path), px_per_mm=2.0, tolerance_mm=0.5)
            bounds = result["base_contour"]["bbox_mm"]
            self.assertAlmostEqual(bounds["width_mm"], 50.0, delta=0.5)
            self.assertAlmostEqual(bounds["height_mm"], 30.0, delta=0.5)
            print(f"synthetic control only: width={bounds['width_mm']}mm height={bounds['height_mm']}mm")
        finally:
            path.unlink(missing_ok=True)
