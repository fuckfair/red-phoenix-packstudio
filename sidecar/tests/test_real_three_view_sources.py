"""Real-photo integrity and gated acceptance tests; synthetic evidence is labeled."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from packstudio_sidecar.contour import inspect_image, load_image_bgr, process_photo_contour

DATA = Path(__file__).parent / "data" / "real_three_view"


def _missing_fields(metadata: dict) -> list[str]:
    gaps: list[str] = []
    dimensions = metadata.get("dimensions_mm")
    if not isinstance(dimensions, dict):
        gaps.append("dimensions_mm")
    else:
        for axis in ("width_mm", "height_mm", "depth_mm"):
            if not isinstance(dimensions.get(axis), (int, float)):
                gaps.append(f"dimensions_mm.{axis}")
    views = metadata.get("views")
    if not isinstance(views, list):
        return gaps + ["views"]
    roles = {v.get("view_role") for v in views if isinstance(v, dict)}
    for role in ("front", "side", "top"):
        if role not in roles:
            gaps.append(f"{role}_view")
    if metadata.get("tolerance_mm") is None:
        gaps.append("tolerance_mm")
    calibration = metadata.get("calibration_reference")
    truth = metadata.get("ground_truth_contour")
    if not isinstance(calibration, dict):
        gaps.append("calibration_reference")
    elif not calibration.get("source"):
        gaps.append("calibration_reference.source")
    elif not isinstance(calibration.get("px_per_mm"), (int, float)) or calibration["px_per_mm"] <= 0:
        gaps.append("calibration_reference.px_per_mm")
    if not isinstance(truth, dict):
        gaps.append("ground_truth_contour")
    elif not truth.get("source"):
        gaps.append("ground_truth_contour.source")
    elif calibration and calibration.get("source") == truth.get("source"):
        gaps.append("ground_truth_contour.source_independent_from_calibration")
    for view in views:
        role = view.get("view_role", "unclassified")
        if not view.get("file"):
            gaps.append(f"{role}.file")
        if not view.get("calibration_reference"):
            gaps.append(f"{role}.calibration_reference")
        elif not isinstance(view["calibration_reference"].get("px_per_mm"), (int, float)) or view["calibration_reference"]["px_per_mm"] <= 0:
            gaps.append(f"{role}.calibration_reference.px_per_mm")
        view_calibration = view.get("calibration_reference") or {}
        if not view_calibration.get("source"):
            gaps.append(f"{role}.calibration_reference.source")
        elif isinstance(truth, dict) and truth.get("source") == view_calibration["source"]:
            gaps.append(f"{role}.calibration_reference.source_independent_from_ground_truth")
        if not isinstance(truth, dict):
            continue
        view_truth = truth.get("views", {}).get(role)
        if not isinstance(view_truth, dict):
            gaps.append(f"ground_truth_contour.views.{role}")
            continue
        bbox = view_truth.get("bbox_mm")
        if not isinstance(bbox, dict):
            gaps.append(f"ground_truth_contour.views.{role}.bbox_mm")
        else:
            for axis in ("width_mm", "height_mm"):
                if not isinstance(bbox.get(axis), (int, float)):
                    gaps.append(f"ground_truth_contour.views.{role}.bbox_mm.{axis}")
    return sorted(set(gaps))


def _dimension_report(case: str, view: str, measured, truth, tolerance_mm, missing=()):
    gaps = list(missing)
    if measured is None:
        gaps.append("measured_bbox_mm")
    if truth is None:
        gaps.append("truth_bbox_mm")
    if tolerance_mm is None:
        gaps.append("tolerance_mm")
    for name, bbox in (("measured_bbox_mm", measured), ("truth_bbox_mm", truth)):
        if bbox is not None:
            for axis in ("width_mm", "height_mm"):
                if not isinstance(bbox, dict) or not isinstance(bbox.get(axis), (int, float)):
                    gaps.append(f"{name}.{axis}")
    if gaps:
        return {"case": case, "view": view, "status": "unmeasurable", "missing": sorted(set(gaps))}
    delta = {axis: round(measured[axis] - truth[axis], 4) for axis in ("width_mm", "height_mm")}
    within = all(abs(value) <= tolerance_mm for value in delta.values())
    return {"case": case, "view": view, "status": "within_tolerance" if within else "out_of_tolerance", "delta_mm": delta, "tolerance_mm": tolerance_mm}


def _observed_protrusions(contour: dict, expected_features: list[dict]) -> list[str]:
    """Detect only declared feature windows against the pipeline's fitted contour."""
    points = np.asarray(contour["polyline_mm"], dtype=float)
    found = []
    for feature in expected_features:
        x0, y0, x1, y1 = feature["region_bbox_mm"]
        if np.any((points[:, 0] >= x0) & (points[:, 0] <= x1) & (points[:, 1] >= y0) & (points[:, 1] <= y1)):
            found.append(feature["id"])
    return found


def _protrusion_report(case: str, expected, observed, missing=()):
    gaps = list(missing)
    if expected is None:
        gaps.append("expected_protrusions")
    if observed is None:
        gaps.append("observed_protrusions_from_pipeline_contour")
    if gaps:
        return {"case": case, "status": "unmeasurable", "missing": sorted(set(gaps))}
    lost = sorted(set(expected) - set(observed))
    return {"case": case, "status": "protrusion_loss" if lost else "no_expected_protrusion_loss", "lost_protrusions": lost, "expected": sorted(set(expected)), "observed": sorted(set(observed))}


def _run_acceptance(case: str, folder: Path, metadata: dict) -> dict:
    gaps = _missing_fields(metadata)
    reports = {"case": case, "views": [], "protrusion": None, "missing": gaps}
    if gaps:
        for view in metadata.get("views", []):
            reports["views"].append(_dimension_report(case, view.get("view_role", "unclassified"), None, None, metadata.get("tolerance_mm"), gaps))
        reports["protrusion"] = _protrusion_report(case, None, None, gaps)
        return reports

    calibration = metadata["calibration_reference"]
    truth = metadata["ground_truth_contour"]
    if calibration["source"] == truth["source"]:
        reports["missing"].append("ground_truth_contour.source_independent_from_calibration")
        return reports
    contours = {}
    for view in metadata["views"]:
        view_role = view["view_role"]
        photo = folder / view["file"]
        result = process_photo_contour(str(photo), px_per_mm=view["calibration_reference"]["px_per_mm"])
        measured = result["base_contour"]["bbox_mm"]
        expected = truth["views"][view_role]["bbox_mm"]
        report = _dimension_report(case, view_role, measured, expected, metadata["tolerance_mm"])
        reports["views"].append(report)
        contours[view_role] = result["base_contour"]

    feature_spec = truth.get("expected_protrusion_features")
    if feature_spec is None:
        reports["protrusion"] = _protrusion_report(case, None, None, ["ground_truth_contour.expected_protrusion_features"])
    else:
        front = contours.get("front")
        observed = _observed_protrusions(front, feature_spec) if front is not None else None
        expected = [feature["id"] for feature in feature_spec]
        reports["protrusion"] = _protrusion_report(case, expected, observed)
    return reports


class RealThreeViewSourceIntegrityTest(unittest.TestCase):
    def test_cc0_candidate_images_and_metadata_are_consistent(self):
        for case in ("ma4172", "chazen_dish"):
            with self.subTest(case=case):
                folder = DATA / case
                metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
                image_path = folder / "photo.jpg"
                self.assertTrue(image_path.is_file())
                self.assertIsNone(metadata["dimensions_mm"])
                self.assertIsNone(metadata["calibration_reference"])
                self.assertTrue(metadata["missing"])
                view = metadata["views"][0]
                self.assertEqual(view["license"], "CC0 1.0")
                self.assertIn("commons.wikimedia.org/wiki/File:", view["source_page"])
                self.assertEqual(hashlib.sha256(image_path.read_bytes()).hexdigest(), view["sha256"])
                decoded = load_image_bgr(str(image_path))
                self.assertEqual([decoded.shape[1], decoded.shape[0]], view["image_size_px"])

    def test_real_single_image_stage_and_missing_evidence_reports(self):
        for case in ("ma4172", "chazen_dish"):
            with self.subTest(case=case):
                folder = DATA / case
                metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
                photo = folder / "photo.jpg"
                inspected = inspect_image(str(photo))
                self.assertGreater(inspected["width_px"], 0)
                report = _run_acceptance(case, folder, metadata)
                self.assertTrue(report["missing"])
                self.assertTrue(all(view["status"] == "unmeasurable" for view in report["views"]))
                self.assertEqual(report["protrusion"]["status"], "unmeasurable")
                print("real candidate report (not acceptance): " + json.dumps(report, sort_keys=True))
                self.skipTest(f"{case}: real acceptance unavailable; missing {', '.join(report['missing'])}")

    def _ready_synthetic_fixture(self, folder: Path):
        views = []
        view_truth = {}
        for role, size_px, bbox_mm in (("front", (200, 120), (50.0, 30.0)), ("side", (160, 120), (40.0, 30.0)), ("top", (200, 160), (50.0, 40.0))):
            path = folder / f"{role}.png"
            image = np.full((size_px[1], size_px[0], 3), 240, dtype=np.uint8)
            px_per_mm = 2.0
            width, height = (int(round(mm * px_per_mm)) for mm in bbox_mm)
            x0, y0 = 30, 25
            cv2.rectangle(image, (x0, y0), (x0 + width - 1, y0 + height - 1), (25, 25, 25), -1)
            cv2.imwrite(str(path), image)
            views.append({"view_role": role, "file": path.name, "calibration_reference": {"px_per_mm": px_per_mm, "source": "synthetic_scale_fixture"}})
            view_truth[role] = {"bbox_mm": {"width_mm": bbox_mm[0], "height_mm": bbox_mm[1]}}
        return {"dimensions_mm": {"width_mm": 50, "height_mm": 30, "depth_mm": 40}, "views": views, "calibration_reference": {"source": "synthetic ruler fixture", "px_per_mm": 2.0}, "ground_truth_contour": {"source": "independent synthetic CAD fixture", "views": view_truth, "expected_protrusion_features": []}, "tolerance_mm": 0.6}

    def test_complete_three_distinct_view_fixture_uses_full_acceptance_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            metadata = self._ready_synthetic_fixture(folder)
            self.assertEqual(len({view["file"] for view in metadata["views"]}), 3)
            report = _run_acceptance("synthetic_ready", folder, metadata)
            self.assertEqual([view["status"] for view in report["views"]], ["within_tolerance"] * 3)
            self.assertEqual(report["protrusion"]["status"], "no_expected_protrusion_loss")

            metadata["ground_truth_contour"]["views"]["front"]["bbox_mm"]["width_mm"] = 40.0
            oversize = _run_acceptance("synthetic_oversize", folder, metadata)
            self.assertEqual(oversize["views"][0]["status"], "out_of_tolerance")

            metadata["ground_truth_contour"]["source"] = metadata["calibration_reference"]["source"]
            same_source = _run_acceptance("synthetic_same_source", folder, metadata)
            self.assertIn("ground_truth_contour.source_independent_from_calibration", same_source["missing"])

    def test_gate_diagnostics_zero_tolerance_and_missing_bbox_fields(self):
        measured = {"width_mm": 10.0, "height_mm": 5.0}
        report = _dimension_report("zero_tol", "front", measured, measured, 0)
        self.assertEqual(report["status"], "within_tolerance")
        cases = [
            (None, measured, 1, "measured_bbox_mm"),
            ({"height_mm": 5}, measured, 1, "measured_bbox_mm.width_mm"),
            ({"width_mm": 10}, measured, 1, "measured_bbox_mm.height_mm"),
            (measured, {"height_mm": 5}, 1, "truth_bbox_mm.width_mm"),
        ]
        for got, truth, tolerance, field in cases:
            with self.subTest(field=field):
                result = _dimension_report("missing", "front", got, truth, tolerance)
                self.assertEqual(result["status"], "unmeasurable")
                self.assertIn(field, result["missing"])
                self.assertNotIn("delta_mm", result)
        metadata = {
            "dimensions_mm": {"width_mm": 1, "height_mm": 1, "depth_mm": 1},
            "tolerance_mm": 0,
            "calibration_reference": {"source": "ruler", "px_per_mm": 2},
            "ground_truth_contour": {"source": "survey", "views": {role: {"bbox_mm": {"width_mm": 1, "height_mm": 1}} for role in ("front", "side", "top")}},
            "views": [{"view_role": role, "file": f"{role}.png", "calibration_reference": {"source": "ruler", "px_per_mm": 2}} for role in ("front", "side", "top")],
        }
        metadata["views"][0]["calibration_reference"].pop("px_per_mm")
        self.assertIn("front.calibration_reference.px_per_mm", _missing_fields(metadata))
        metadata["views"][0]["calibration_reference"]["px_per_mm"] = 2.0
        metadata["views"][0]["calibration_reference"].pop("source")
        self.assertIn("front.calibration_reference.source", _missing_fields(metadata))
        metadata["views"][0]["calibration_reference"]["source"] = metadata["ground_truth_contour"]["source"]
        self.assertIn("front.calibration_reference.source_independent_from_ground_truth", _missing_fields(metadata))

    def test_protrusion_detection_uses_fitted_pipeline_contour_and_distinguishes_empty(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            feature_region = [62.0, 19.0, 71.0, 28.0]
            results = []
            for has_tab in (False, True):
                image = np.full((100, 160, 3), 240, dtype=np.uint8)
                cv2.rectangle(image, (20, 20), (119, 79), (20, 20, 20), -1)
                if has_tab:
                    cv2.rectangle(image, (120, 45), (139, 54), (20, 20, 20), -1)
                path = folder / f"tab_{has_tab}.png"
                cv2.imwrite(str(path), image)
                result = process_photo_contour(str(path), px_per_mm=2.0)
                observed = _observed_protrusions(result["base_contour"], [{"id": "right_tab", "region_bbox_mm": feature_region}])
                results.append(observed)
            self.assertEqual(results, [[], ["right_tab"]])
            self.assertEqual(_protrusion_report("empty", [], [])["status"], "no_expected_protrusion_loss")
            self.assertEqual(_protrusion_report("missing", None, [])["status"], "unmeasurable")
            self.assertEqual(_protrusion_report("missing_obs", ["right_tab"], None)["status"], "unmeasurable")
