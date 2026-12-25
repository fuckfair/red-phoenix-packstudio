"""Integrity checks for the real-photo candidate pack (not dimensional acceptance)."""
import hashlib
import json
import unittest
from pathlib import Path

import cv2


DATA = Path(__file__).parent / "data" / "real_three_view"


def _dimension_report(case, view_name, measured, truth, tolerance_mm, missing=()):
    if missing or measured is None or truth is None or tolerance_mm is None:
        return {"case": case, "view": view_name, "status": "unmeasurable", "missing": list(missing)}
    errors = {axis: round(measured[axis] - truth[axis], 4) for axis in ("width_mm", "height_mm")}
    within = all(abs(error) <= tolerance_mm for error in errors.values())
    return {"case": case, "view": view_name, "status": "within_tolerance" if within else "out_of_tolerance", "delta_mm": errors, "tolerance_mm": tolerance_mm}


def _protrusion_report(case, expected, observed, evidence_missing=()):
    if evidence_missing or expected is None or observed is None:
        return {"case": case, "status": "unmeasurable", "missing": list(evidence_missing)}
    lost = sorted(set(expected) - set(observed))
    return {"case": case, "status": "protrusion_loss" if lost else "no_expected_protrusion_loss", "lost_protrusions": lost}


class RealThreeViewSourceIntegrityTest(unittest.TestCase):
    def test_cc0_candidate_images_and_metadata_are_consistent(self):
        cases = ["ma4172", "chazen_dish"]
        for case in cases:
            with self.subTest(case=case):
                folder = DATA / case
                metadata = json.loads((folder / "metadata.json").read_text())
                image_path = folder / "photo.jpg"
                self.assertTrue(image_path.is_file())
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
                    "independent_calibration_reference": metadata.get("calibration_reference"),
                    "ground_truth_contour": metadata.get("ground_truth_contour"),
                    "tolerance_mm": metadata.get("tolerance_mm"),
                }
                gaps = [key for key, value in required.items() if not value]
                print(f"{case}: single-image inspect={inspected['width_px']}x{inspected['height_px']}px; acceptance gaps={gaps}")
                for view in metadata["views"]:
                    report = _dimension_report(case, view.get("view_role", "unclassified"), None, None, None, gaps)
                    print("per-view deviation report: " + json.dumps(report, sort_keys=True))
                print("irregular protrusion report: " + json.dumps(_protrusion_report(case, None, None, gaps), sort_keys=True))
                if gaps:
                    with self.assertRaisesRegex(ValueError, "calibrate scale"):
                        process_photo_contour(str(photo), px_per_mm=0)
                    self.skipTest(f"{case}: real dimensional acceptance unavailable; missing {', '.join(gaps)}")

                # Ready records must provide evidence; dimensions are checked using
                # the explicitly supplied calibration and truth (never inferred here).
                calibration = metadata["calibration_reference"]
                truth = metadata["ground_truth_contour"]
                if calibration.get("source") == truth.get("source"):
                    self.fail("calibration must be independent from dimensional ground truth")
                role_set = {view.get("view_role") for view in metadata["views"]}
                self.assertTrue({"front", "side", "top"}.issubset(role_set))
                for view in metadata["views"]:
                    self.assertTrue(view.get("file"), "each view needs its own photo")
                    self.assertTrue(view.get("calibration_reference"), "each view needs independent calibration")
                    view_path = folder / view["file"]
                    result = process_photo_contour(str(view_path), px_per_mm=view["calibration_reference"]["px_per_mm"])
                    measured = result["base_contour"]["bbox_mm"]
                    expected = truth["views"][view["view_role"]]["bbox_mm"]
                    report = _dimension_report(case, view["view_role"], measured, expected, metadata["tolerance_mm"])
                    print("per-view deviation report: " + json.dumps(report, sort_keys=True))
                    self.assertEqual(report["status"], "within_tolerance", report)
                expected_protrusions = truth.get("expected_protrusions")
                observed_protrusions = metadata.get("observed_protrusions")
                protrusion = _protrusion_report(case, expected_protrusions, observed_protrusions, ())
                print("irregular protrusion report: " + json.dumps(protrusion, sort_keys=True))
                self.assertNotEqual(protrusion["status"], "unmeasurable")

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

    def test_synthetic_acceptance_entry_reports_oversize_missing_data_and_lost_protrusion(self):
        """All results here are synthetic controls, never real-object acceptance."""
        from packstudio_sidecar.contour import process_photo_contour
        import numpy as np

        path = DATA / "synthetic_protrusion_control.png"
        image = np.full((180, 240, 3), 240, dtype=np.uint8)
        # The contour deliberately lacks the expected right-side tab/protrusion.
        cv2.rectangle(image, (50, 60), (149, 119), (20, 20, 20), -1)
        self.assertTrue(cv2.imwrite(str(path), image))
        try:
            measured_result = process_photo_contour(str(path), px_per_mm=2.0)
            measured = measured_result["base_contour"]["bbox_mm"]
            # A deliberate synthetic truth smaller than the pipeline output proves over-tolerance reporting.
            oversize = _dimension_report("synthetic", "front", measured, {"width_mm": 40.0, "height_mm": 20.0}, 1.0)
            lost = _protrusion_report("synthetic", ["right_tab"], [], ())
            absent = _dimension_report("synthetic_missing", "front", None, None, None, ["calibration", "ground_truth"])
            print("synthetic report only: " + json.dumps({"dimension": oversize, "protrusion": lost, "missing": absent}, sort_keys=True))
            self.assertEqual(oversize["status"], "out_of_tolerance")
            self.assertEqual(lost["lost_protrusions"], ["right_tab"])
            self.assertEqual(absent["status"], "unmeasurable")
            self.assertNotIn("delta_mm", absent)
        finally:
            path.unlink(missing_ok=True)
