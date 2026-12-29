"""Real-photo integrity and gated acceptance tests; synthetic evidence is labeled."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

from packstudio_sidecar.contour import (
    calibrate_scale,
    inspect_image,
    load_image_bgr,
    process_photo_contour,
)

DATA = Path(__file__).parent / "data" / "real_three_view"
REQUIRED_VIEW_ROLES = ("front", "side", "top")
VALID_FOREGROUND_MODES = ("auto", "dark", "light")


def _is_finite_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _is_finite_positive_number(value: object) -> bool:
    return _is_finite_number(value) and value > 0


def _is_nonempty_str(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_valid_point_px(point: object) -> bool:
    return (
        isinstance(point, (list, tuple))
        and len(point) == 2
        and _is_finite_number(point[0])
        and _is_finite_number(point[1])
    )


def _resolve_calibration_px_per_mm(calibration: dict, prefix: str) -> tuple[float | None, list[str]]:
    has_px = calibration.get("px_per_mm") is not None
    has_two_point = calibration.get("two_point_calibration") is not None

    if has_px and has_two_point:
        return None, [f"{prefix}.px_per_mm_conflicts_with_two_point_calibration"]

    if not has_px and not has_two_point:
        return None, [f"{prefix}.px_per_mm"]

    if has_px:
        px_per_mm = calibration["px_per_mm"]
        if not _is_finite_positive_number(px_per_mm):
            return None, [f"{prefix}.px_per_mm"]
        return float(px_per_mm), []

    two_point = calibration["two_point_calibration"]
    two_point_prefix = f"{prefix}.two_point_calibration"
    if not isinstance(two_point, dict):
        return None, [two_point_prefix]

    sub_gaps: list[str] = []
    point1_px = two_point.get("point1_px")
    point2_px = two_point.get("point2_px")
    actual_length_mm = two_point.get("actual_length_mm")
    if not _is_valid_point_px(point1_px):
        sub_gaps.append(f"{two_point_prefix}.point1_px")
    if not _is_valid_point_px(point2_px):
        sub_gaps.append(f"{two_point_prefix}.point2_px")
    if not _is_finite_positive_number(actual_length_mm):
        sub_gaps.append(f"{two_point_prefix}.actual_length_mm")
    if sub_gaps:
        return None, sub_gaps

    try:
        calibrated = calibrate_scale(point1_px, point2_px, actual_length_mm)
    except ValueError:
        return None, [f"{two_point_prefix}.distinct_endpoints"]

    resolved_px_per_mm = calibrated.get("px_per_mm")
    if not _is_finite_positive_number(resolved_px_per_mm):
        return None, [two_point_prefix]
    return float(resolved_px_per_mm), []


def _validate_expected_protrusion_features(feature_spec: object) -> list[str]:
    if feature_spec is None:
        return []
    if not isinstance(feature_spec, list):
        return ["ground_truth_contour.expected_protrusion_features"]
    gaps: list[str] = []
    for idx, feature in enumerate(feature_spec):
        prefix = f"ground_truth_contour.expected_protrusion_features[{idx}]"
        if not isinstance(feature, dict):
            gaps.append(prefix)
            continue
        if not _is_nonempty_str(feature.get("id")):
            gaps.append(f"{prefix}.id")
        bbox = feature.get("region_bbox_mm")
        if (
            not isinstance(bbox, (list, tuple))
            or len(bbox) != 4
            or not all(_is_finite_number(coord) for coord in bbox)
            or not (bbox[0] < bbox[2] and bbox[1] < bbox[3])
        ):
            gaps.append(f"{prefix}.region_bbox_mm")
    return gaps


def _missing_fields(metadata: dict, folder: Path | None = None) -> list[str]:
    gaps: list[str] = []
    dimensions = metadata.get("dimensions_mm")
    if not isinstance(dimensions, dict):
        gaps.append("dimensions_mm")
    else:
        for axis in ("width_mm", "height_mm", "depth_mm"):
            if not _is_finite_positive_number(dimensions.get(axis)):
                gaps.append(f"dimensions_mm.{axis}")
    views = metadata.get("views")
    if not isinstance(views, list):
        return sorted(set(gaps + ["views"]))

    role_counts: dict[str, int] = {}
    roles_by_path: dict[Path, list[str]] = {}
    base_dir = folder if folder is not None else Path(".")
    for view in views:
        if not isinstance(view, dict):
            continue
        role = view.get("view_role")
        if role in REQUIRED_VIEW_ROLES:
            role_counts[role] = role_counts.get(role, 0) + 1
            file_ref = view.get("file")
            if _is_nonempty_str(file_ref):
                resolved = (base_dir / file_ref).resolve()
                roles_by_path.setdefault(resolved, []).append(role)
    for role in REQUIRED_VIEW_ROLES:
        if role_counts.get(role, 0) == 0:
            gaps.append(f"{role}_view")
        elif role_counts[role] > 1:
            gaps.append(f"views.duplicate_role:{role}")
    for matched_roles in roles_by_path.values():
        unique_roles = sorted(set(matched_roles))
        if len(unique_roles) > 1:
            gaps.append(f"views.duplicate_file:{','.join(unique_roles)}")

    if not _is_finite_positive_number(metadata.get("tolerance_mm")):
        gaps.append("tolerance_mm")

    calibration = metadata.get("calibration_reference")
    truth = metadata.get("ground_truth_contour")
    if not isinstance(calibration, dict):
        gaps.append("calibration_reference")
    else:
        if not _is_nonempty_str(calibration.get("source")):
            gaps.append("calibration_reference.source")
        _, cal_gaps = _resolve_calibration_px_per_mm(calibration, "calibration_reference")
        gaps.extend(cal_gaps)

    if not isinstance(truth, dict):
        gaps.append("ground_truth_contour")
    else:
        if not _is_nonempty_str(truth.get("source")):
            gaps.append("ground_truth_contour.source")
        elif (
            isinstance(calibration, dict)
            and _is_nonempty_str(calibration.get("source"))
            and calibration["source"].strip() == truth["source"].strip()
        ):
            gaps.append("ground_truth_contour.source_independent_from_calibration")
        gaps.extend(_validate_expected_protrusion_features(truth.get("expected_protrusion_features")))

    for idx, view in enumerate(views):
        if not isinstance(view, dict):
            gaps.append(f"views[{idx}]")
            continue
        raw_role = view.get("view_role")
        role = raw_role if _is_nonempty_str(raw_role) else "unclassified"
        if not _is_nonempty_str(view.get("file")):
            gaps.append(f"{role}.file")

        if view.get("threshold") is not None:
            threshold = view["threshold"]
            if not _is_finite_number(threshold) or not (0 <= threshold <= 255):
                gaps.append(f"{role}.threshold")

        if view.get("foreground_mode") is not None:
            fg_mode = view["foreground_mode"]
            if not isinstance(fg_mode, str) or fg_mode not in VALID_FOREGROUND_MODES:
                gaps.append(f"{role}.foreground_mode")

        view_calibration = view.get("calibration_reference")
        if not isinstance(view_calibration, dict) or not view_calibration:
            gaps.append(f"{role}.calibration_reference")
            gaps.append(f"{role}.calibration_reference.source")
        else:
            _, view_cal_gaps = _resolve_calibration_px_per_mm(
                view_calibration, f"{role}.calibration_reference"
            )
            gaps.extend(view_cal_gaps)
            if not _is_nonempty_str(view_calibration.get("source")):
                gaps.append(f"{role}.calibration_reference.source")
            elif (
                isinstance(truth, dict)
                and _is_nonempty_str(truth.get("source"))
                and truth["source"].strip() == view_calibration["source"].strip()
            ):
                gaps.append(f"{role}.calibration_reference.source_independent_from_ground_truth")

        if not isinstance(truth, dict):
            continue
        truth_views = truth.get("views")
        view_truth = truth_views.get(role) if isinstance(truth_views, dict) else None
        if not isinstance(view_truth, dict):
            gaps.append(f"ground_truth_contour.views.{role}")
            continue
        bbox = view_truth.get("bbox_mm")
        if not isinstance(bbox, dict):
            gaps.append(f"ground_truth_contour.views.{role}.bbox_mm")
        else:
            for axis in ("width_mm", "height_mm"):
                if not _is_finite_positive_number(bbox.get(axis)):
                    gaps.append(f"ground_truth_contour.views.{role}.bbox_mm.{axis}")
    return sorted(set(gaps))


def _dimension_report(case: str, view: str, measured, truth, tolerance_mm, missing=()):
    gaps = list(missing)
    if measured is None:
        gaps.append("measured_bbox_mm")
    if truth is None:
        gaps.append("truth_bbox_mm")
    if not _is_finite_positive_number(tolerance_mm):
        gaps.append("tolerance_mm")
    for name, bbox in (("measured_bbox_mm", measured), ("truth_bbox_mm", truth)):
        if bbox is not None:
            for axis in ("width_mm", "height_mm"):
                if not isinstance(bbox, dict) or not _is_finite_positive_number(bbox.get(axis)):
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
    gaps = _missing_fields(metadata, folder=folder)
    reports = {"case": case, "views": [], "protrusion": None, "missing": gaps}
    if gaps:
        raw_views = metadata.get("views")
        for view in raw_views if isinstance(raw_views, list) else []:
            raw_role = view.get("view_role") if isinstance(view, dict) else None
            role = raw_role if _is_nonempty_str(raw_role) else "unclassified"
            reports["views"].append(_dimension_report(case, role, None, None, metadata.get("tolerance_mm"), gaps))
        reports["protrusion"] = _protrusion_report(case, None, None, gaps)
        return reports

    calibration = metadata["calibration_reference"]
    truth = metadata["ground_truth_contour"]
    if calibration["source"].strip() == truth["source"].strip():
        reports["missing"].append("ground_truth_contour.source_independent_from_calibration")
        return reports
    contours = {}
    for view in metadata["views"]:
        view_role = view["view_role"]
        photo = folder / view["file"]
        px_per_mm, cal_gaps = _resolve_calibration_px_per_mm(
            view["calibration_reference"],
            f"{view_role}.calibration_reference",
        )
        if cal_gaps or px_per_mm is None:
            reports["missing"].extend(cal_gaps)
            reports["views"].append(
                _dimension_report(case, view_role, None, None, metadata["tolerance_mm"], cal_gaps)
            )
            continue
        process_kwargs: dict[str, object] = {"px_per_mm": px_per_mm}
        if view.get("threshold") is not None:
            process_kwargs["threshold"] = view["threshold"]
        if view.get("foreground_mode") is not None:
            process_kwargs["foreground_mode"] = view["foreground_mode"]
        result = process_photo_contour(str(photo), **process_kwargs)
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

    def test_gate_diagnostics_positive_tolerance_and_missing_bbox_fields(self):
        # Synthetic gate diagnostic unit test (not real-photo acceptance).
        measured = {"width_mm": 10.0, "height_mm": 5.0}
        zero_tol = _dimension_report("synthetic_zero_tol", "front", measured, measured, 0)
        self.assertEqual(zero_tol["status"], "unmeasurable")
        self.assertIn("tolerance_mm", zero_tol["missing"])
        self.assertNotIn("delta_mm", zero_tol)

        pos_tol = _dimension_report("synthetic_pos_tol", "front", measured, measured, 0.5)
        self.assertEqual(pos_tol["status"], "within_tolerance")
        cases = [
            (None, measured, 1, "measured_bbox_mm"),
            ({"height_mm": 5}, measured, 1, "measured_bbox_mm.width_mm"),
            ({"width_mm": 10}, measured, 1, "measured_bbox_mm.height_mm"),
            (measured, {"height_mm": 5}, 1, "truth_bbox_mm.width_mm"),
        ]
        for got, truth, tolerance, field in cases:
            with self.subTest(field=field):
                result = _dimension_report("synthetic_missing", "front", got, truth, tolerance)
                self.assertEqual(result["status"], "unmeasurable")
                self.assertIn(field, result["missing"])
                self.assertNotIn("delta_mm", result)
        metadata = {
            "dimensions_mm": {"width_mm": 1, "height_mm": 1, "depth_mm": 1},
            "tolerance_mm": 0.5,
            "calibration_reference": {"source": "ruler", "px_per_mm": 2},
            "ground_truth_contour": {"source": "survey", "views": {role: {"bbox_mm": {"width_mm": 1, "height_mm": 1}} for role in ("front", "side", "top")}},
            "views": [{"view_role": role, "file": f"{role}.png", "calibration_reference": {"source": "ruler", "px_per_mm": 2}} for role in ("front", "side", "top")],
        }
        self.assertEqual(_missing_fields(metadata), [])
        metadata["views"][0]["calibration_reference"].pop("px_per_mm")
        self.assertIn("front.calibration_reference.px_per_mm", _missing_fields(metadata))
        metadata["views"][0]["calibration_reference"]["px_per_mm"] = 2.0
        metadata["views"][0]["calibration_reference"].pop("source")
        self.assertIn("front.calibration_reference.source", _missing_fields(metadata))
        metadata["views"][0]["calibration_reference"]["source"] = metadata["ground_truth_contour"]["source"]
        self.assertIn("front.calibration_reference.source_independent_from_ground_truth", _missing_fields(metadata))

    def test_synthetic_duplicate_view_files_are_rejected(self):
        # Synthetic gate hardening test: duplicate view paths (exact, ./, .., symlink) must fail closed.
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            base_metadata = self._ready_synthetic_fixture(folder)
            (folder / "sub").mkdir()

            duplicate_variants = [
                ("exact_same_filename", "front.png"),
                ("dot_relative_path", "./front.png"),
                ("parent_traversal_path", "sub/../front.png"),
            ]
            for label, side_file in duplicate_variants:
                with self.subTest(variant=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["views"][1]["file"] = side_file
                    with mock.patch(f"{__name__}.process_photo_contour") as mocked_pipeline:
                        report = _run_acceptance(f"synthetic_dup_{label}", folder, metadata)
                    mocked_pipeline.assert_not_called()
                    self.assertIn("views.duplicate_file:front,side", report["missing"])
                    self.assertTrue(all(v["status"] == "unmeasurable" for v in report["views"]))
                    self.assertEqual(report["protrusion"]["status"], "unmeasurable")

            # All three roles pointing to equivalent paths of the same file.
            all_same = copy.deepcopy(base_metadata)
            all_same["views"][1]["file"] = "./front.png"
            all_same["views"][2]["file"] = "sub/../front.png"
            all_same_report = _run_acceptance("synthetic_dup_all_three", folder, all_same)
            self.assertIn("views.duplicate_file:front,side,top", all_same_report["missing"])

            # Symlink pointing to the same image file (when supported by OS permissions).
            symlink_path = folder / "front_alias.png"
            try:
                symlink_path.symlink_to(folder / "front.png")
            except OSError:
                pass
            else:
                sym_metadata = copy.deepcopy(base_metadata)
                sym_metadata["views"][1]["file"] = symlink_path.name
                sym_report = _run_acceptance("synthetic_dup_symlink", folder, sym_metadata)
                self.assertIn("views.duplicate_file:front,side", sym_report["missing"])

    def test_synthetic_numeric_fields_reject_bool_nonfinite_nonpositive_and_strings(self):
        # Synthetic gate hardening test: strict finite positive number checks across all numeric metadata fields.
        invalid_positive_values = [
            ("zero", 0),
            ("negative", -1),
            ("string", "1.0"),
            ("bool_true", True),
            ("bool_false", False),
            ("nan", float("nan")),
            ("pos_inf", float("inf")),
            ("neg_inf", float("-inf")),
            ("none", None),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            base_metadata = self._ready_synthetic_fixture(folder)
            measured = {"width_mm": 50.0, "height_mm": 30.0}

            for label, bad_val in invalid_positive_values:
                with self.subTest(field="tolerance_mm", value=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["tolerance_mm"] = bad_val
                    report = _run_acceptance(f"synthetic_bad_tol_{label}", folder, metadata)
                    self.assertIn("tolerance_mm", report["missing"])
                    self.assertTrue(all(v["status"] == "unmeasurable" for v in report["views"]))
                    dim_report = _dimension_report("synthetic_bad_tol", "front", measured, measured, bad_val)
                    self.assertEqual(dim_report["status"], "unmeasurable")
                    self.assertIn("tolerance_mm", dim_report["missing"])

                with self.subTest(field="dimensions_mm.width_mm", value=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["dimensions_mm"]["width_mm"] = bad_val
                    self.assertIn("dimensions_mm.width_mm", _missing_fields(metadata, folder=folder))

                with self.subTest(field="ground_truth_contour.views.front.bbox_mm.width_mm", value=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["ground_truth_contour"]["views"]["front"]["bbox_mm"]["width_mm"] = bad_val
                    self.assertIn(
                        "ground_truth_contour.views.front.bbox_mm.width_mm",
                        _missing_fields(metadata, folder=folder),
                    )

                with self.subTest(field="calibration_reference.px_per_mm", value=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["calibration_reference"]["px_per_mm"] = bad_val
                    self.assertIn("calibration_reference.px_per_mm", _missing_fields(metadata, folder=folder))

                with self.subTest(field="front.calibration_reference.px_per_mm", value=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["views"][0]["calibration_reference"]["px_per_mm"] = bad_val
                    self.assertIn("front.calibration_reference.px_per_mm", _missing_fields(metadata, folder=folder))

            # _dimension_report also rejects bool/NaN/Inf/non-positive bbox values.
            for label, bad_val in invalid_positive_values:
                if bad_val is None:
                    continue
                with self.subTest(field="dimension_report_bbox", value=label):
                    bad_bbox = {"width_mm": bad_val, "height_mm": 30.0}
                    dim_report = _dimension_report("synthetic_bad_bbox", "front", bad_bbox, measured, 0.6)
                    self.assertEqual(dim_report["status"], "unmeasurable")
                    self.assertIn("measured_bbox_mm.width_mm", dim_report["missing"])

    def test_synthetic_two_point_calibration_conversion_conflict_and_invalid_inputs(self):
        # Synthetic gate hardening test: optional two_point_calibration reuses contour.calibrate_scale.
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            base_metadata = self._ready_synthetic_fixture(folder)

            # 1) Valid two-point calibration (horizontal & diagonal -> 100 px / 50 mm = 2.0 px/mm).
            two_pt_metadata = copy.deepcopy(base_metadata)
            two_pt_metadata["calibration_reference"].pop("px_per_mm")
            two_pt_metadata["calibration_reference"]["two_point_calibration"] = {
                "point1_px": [10.0, 20.0],
                "point2_px": [110.0, 20.0],
                "actual_length_mm": 50.0,
            }
            two_point_specs = [
                {"point1_px": [0.0, 0.0], "point2_px": [100.0, 0.0], "actual_length_mm": 50.0},
                {"point1_px": [10.0, 20.0], "point2_px": [70.0, 100.0], "actual_length_mm": 50.0},  # 60-80-100 triangle
                {"point1_px": [5.0, 15.0], "point2_px": [5.0, 95.0], "actual_length_mm": 40.0},
            ]
            for view, spec in zip(two_pt_metadata["views"], two_point_specs):
                view["calibration_reference"].pop("px_per_mm")
                view["calibration_reference"]["two_point_calibration"] = spec

            with (
                mock.patch(f"{__name__}.calibrate_scale", wraps=calibrate_scale) as spy_calibrate,
                mock.patch(f"{__name__}.process_photo_contour", wraps=process_photo_contour) as spy_process,
            ):
                report = _run_acceptance("synthetic_two_point_valid", folder, two_pt_metadata)

            self.assertEqual(report["missing"], [])
            self.assertEqual([v["status"] for v in report["views"]], ["within_tolerance"] * 3)
            self.assertEqual(report["protrusion"]["status"], "no_expected_protrusion_loss")
            self.assertGreaterEqual(spy_calibrate.call_count, 3)
            self.assertEqual(spy_process.call_count, 3)
            for call in spy_process.call_args_list:
                self.assertAlmostEqual(call.kwargs["px_per_mm"], 2.0, places=6)

            # 2) Ambiguous config: both px_per_mm and two_point_calibration must fail closed.
            view_conflict = copy.deepcopy(base_metadata)
            view_conflict["views"][0]["calibration_reference"]["two_point_calibration"] = {
                "point1_px": [0.0, 0.0],
                "point2_px": [100.0, 0.0],
                "actual_length_mm": 50.0,
            }
            conflict_report = _run_acceptance("synthetic_view_scale_conflict", folder, view_conflict)
            self.assertIn(
                "front.calibration_reference.px_per_mm_conflicts_with_two_point_calibration",
                conflict_report["missing"],
            )
            self.assertTrue(all(v["status"] == "unmeasurable" for v in conflict_report["views"]))

            top_conflict = copy.deepcopy(base_metadata)
            top_conflict["calibration_reference"]["two_point_calibration"] = {
                "point1_px": [0.0, 0.0],
                "point2_px": [100.0, 0.0],
                "actual_length_mm": 50.0,
            }
            top_conflict_report = _run_acceptance("synthetic_top_scale_conflict", folder, top_conflict)
            self.assertIn(
                "calibration_reference.px_per_mm_conflicts_with_two_point_calibration",
                top_conflict_report["missing"],
            )

            # 3) Invalid two-point inputs: coincident endpoints, bad point shape/types, non-positive length.
            invalid_two_point_cases = [
                (
                    "coincident_points",
                    {"point1_px": [25.0, 25.0], "point2_px": [25.0, 25.0], "actual_length_mm": 50.0},
                    "front.calibration_reference.two_point_calibration.distinct_endpoints",
                ),
                (
                    "point1_wrong_length",
                    {"point1_px": [25.0], "point2_px": [125.0, 25.0], "actual_length_mm": 50.0},
                    "front.calibration_reference.two_point_calibration.point1_px",
                ),
                (
                    "point1_nan",
                    {"point1_px": [float("nan"), 0.0], "point2_px": [100.0, 0.0], "actual_length_mm": 50.0},
                    "front.calibration_reference.two_point_calibration.point1_px",
                ),
                (
                    "point2_bool",
                    {"point1_px": [0.0, 0.0], "point2_px": [True, 100.0], "actual_length_mm": 50.0},
                    "front.calibration_reference.two_point_calibration.point2_px",
                ),
                (
                    "negative_length",
                    {"point1_px": [0.0, 0.0], "point2_px": [100.0, 0.0], "actual_length_mm": -10.0},
                    "front.calibration_reference.two_point_calibration.actual_length_mm",
                ),
                (
                    "zero_length",
                    {"point1_px": [0.0, 0.0], "point2_px": [100.0, 0.0], "actual_length_mm": 0},
                    "front.calibration_reference.two_point_calibration.actual_length_mm",
                ),
                (
                    "bool_length",
                    {"point1_px": [0.0, 0.0], "point2_px": [100.0, 0.0], "actual_length_mm": True},
                    "front.calibration_reference.two_point_calibration.actual_length_mm",
                ),
                (
                    "inf_length",
                    {"point1_px": [0.0, 0.0], "point2_px": [100.0, 0.0], "actual_length_mm": float("inf")},
                    "front.calibration_reference.two_point_calibration.actual_length_mm",
                ),
                (
                    "non_dict_spec",
                    [[0.0, 0.0], [100.0, 0.0], 50.0],
                    "front.calibration_reference.two_point_calibration",
                ),
            ]
            for label, bad_spec, expected_gap in invalid_two_point_cases:
                with self.subTest(invalid_two_point=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["views"][0]["calibration_reference"].pop("px_per_mm")
                    metadata["views"][0]["calibration_reference"]["two_point_calibration"] = bad_spec
                    bad_report = _run_acceptance(f"synthetic_bad_2pt_{label}", folder, metadata)
                    self.assertIn(expected_gap, bad_report["missing"])
                    self.assertTrue(all(v["status"] == "unmeasurable" for v in bad_report["views"]))

    def test_synthetic_per_view_threshold_and_foreground_mode_passthrough_and_validation(self):
        # Synthetic gate hardening test: optional per-view threshold & foreground_mode pass-through and validation.
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            base_metadata = self._ready_synthetic_fixture(folder)

            # 1) Omitted threshold/foreground_mode must NOT be passed to process_photo_contour (default preserved).
            with mock.patch(f"{__name__}.process_photo_contour", wraps=process_photo_contour) as spy_process:
                default_report = _run_acceptance("synthetic_default_seg", folder, base_metadata)
            self.assertEqual([v["status"] for v in default_report["views"]], ["within_tolerance"] * 3)
            self.assertEqual(spy_process.call_count, 3)
            for call in spy_process.call_args_list:
                self.assertNotIn("threshold", call.kwargs)
                self.assertNotIn("foreground_mode", call.kwargs)

            # 2) Valid custom threshold & foreground_mode are forwarded and functionally effective.
            # Draw a light subject (220) on a bright-gray background (140): auto mode sees median >= 128 -> "dark"
            # and default threshold=128 fails to isolate the bright object, whereas threshold=180 & mode="light" succeeds.
            light_front = np.full((120, 200, 3), 140, dtype=np.uint8)
            cv2.rectangle(light_front, (30, 25), (30 + 100 - 1, 25 + 60 - 1), (220, 220, 220), -1)
            cv2.imwrite(str(folder / "front_light.png"), light_front)

            custom_metadata = copy.deepcopy(base_metadata)
            custom_metadata["views"][0]["file"] = "front_light.png"
            custom_metadata["views"][0]["threshold"] = 180
            custom_metadata["views"][0]["foreground_mode"] = "light"
            custom_metadata["views"][1]["threshold"] = 128
            custom_metadata["views"][1]["foreground_mode"] = "dark"
            custom_metadata["views"][2]["foreground_mode"] = "auto"

            with mock.patch(f"{__name__}.process_photo_contour", wraps=process_photo_contour) as spy_process:
                custom_report = _run_acceptance("synthetic_custom_seg", folder, custom_metadata)
            self.assertEqual(custom_report["missing"], [])
            self.assertEqual([v["status"] for v in custom_report["views"]], ["within_tolerance"] * 3)
            front_call, side_call, top_call = spy_process.call_args_list
            self.assertEqual(front_call.kwargs["threshold"], 180)
            self.assertEqual(front_call.kwargs["foreground_mode"], "light")
            self.assertEqual(side_call.kwargs["threshold"], 128)
            self.assertEqual(side_call.kwargs["foreground_mode"], "dark")
            self.assertNotIn("threshold", top_call.kwargs)
            self.assertEqual(top_call.kwargs["foreground_mode"], "auto")

            # Boundary valid thresholds (0 and 255) pass schema validation.
            for valid_thr in (0, 255, 127.5):
                with self.subTest(valid_threshold=valid_thr):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["views"][0]["threshold"] = valid_thr
                    self.assertEqual(_missing_fields(metadata, folder=folder), [])

            # 3) Invalid threshold values must be rejected.
            for label, bad_thr in [
                ("negative", -1),
                ("above_255", 256),
                ("bool_true", True),
                ("bool_false", False),
                ("string", "128"),
                ("nan", float("nan")),
                ("inf", float("inf")),
            ]:
                with self.subTest(invalid_threshold=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["views"][0]["threshold"] = bad_thr
                    bad_report = _run_acceptance(f"synthetic_bad_thr_{label}", folder, metadata)
                    self.assertIn("front.threshold", bad_report["missing"])
                    self.assertTrue(all(v["status"] == "unmeasurable" for v in bad_report["views"]))

            # 4) Invalid foreground_mode values must be rejected without silent fallback.
            for label, bad_mode in [
                ("unsupported_str", "bright"),
                ("uppercase", "AUTO"),
                ("empty_str", ""),
                ("int", 1),
                ("bool", True),
            ]:
                with self.subTest(invalid_foreground_mode=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["views"][0]["foreground_mode"] = bad_mode
                    bad_report = _run_acceptance(f"synthetic_bad_mode_{label}", folder, metadata)
                    self.assertIn("front.foreground_mode", bad_report["missing"])
                    self.assertTrue(all(v["status"] == "unmeasurable" for v in bad_report["views"]))

    def test_synthetic_expected_protrusion_features_validation_and_missing_contract(self):
        # Synthetic gate hardening test: expected_protrusion_features schema validation & absent-value contract.
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            base_metadata = self._ready_synthetic_fixture(folder)

            # Absent expected_protrusion_features keeps original unmeasurable protrusion contract.
            absent_metadata = copy.deepcopy(base_metadata)
            absent_metadata["ground_truth_contour"].pop("expected_protrusion_features")
            absent_report = _run_acceptance("synthetic_absent_protrusions", folder, absent_metadata)
            self.assertEqual([v["status"] for v in absent_report["views"]], ["within_tolerance"] * 3)
            self.assertEqual(absent_report["protrusion"]["status"], "unmeasurable")
            self.assertIn(
                "ground_truth_contour.expected_protrusion_features",
                absent_report["protrusion"]["missing"],
            )

            # Invalid region_bbox_mm ordering / types / length and empty id are intercepted.
            invalid_feature_cases = [
                (
                    "x0_greater_than_x1",
                    [{"id": "tab", "region_bbox_mm": [20.0, 5.0, 10.0, 15.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "x0_equals_x1",
                    [{"id": "tab", "region_bbox_mm": [10.0, 5.0, 10.0, 15.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "y0_greater_than_y1",
                    [{"id": "tab", "region_bbox_mm": [5.0, 20.0, 15.0, 10.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "y0_equals_y1",
                    [{"id": "tab", "region_bbox_mm": [5.0, 10.0, 15.0, 10.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "wrong_length",
                    [{"id": "tab", "region_bbox_mm": [5.0, 10.0, 15.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "nan_coord",
                    [{"id": "tab", "region_bbox_mm": [5.0, 10.0, float("nan"), 20.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "inf_coord",
                    [{"id": "tab", "region_bbox_mm": [5.0, 10.0, float("inf"), 20.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "bool_coord",
                    [{"id": "tab", "region_bbox_mm": [False, 0.0, True, 10.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].region_bbox_mm",
                ),
                (
                    "empty_id",
                    [{"id": "   ", "region_bbox_mm": [5.0, 10.0, 15.0, 20.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].id",
                ),
                (
                    "non_string_id",
                    [{"id": 123, "region_bbox_mm": [5.0, 10.0, 15.0, 20.0]}],
                    "ground_truth_contour.expected_protrusion_features[0].id",
                ),
                (
                    "non_list_spec",
                    {"id": "tab", "region_bbox_mm": [5.0, 10.0, 15.0, 20.0]},
                    "ground_truth_contour.expected_protrusion_features",
                ),
            ]
            for label, bad_features, expected_gap in invalid_feature_cases:
                with self.subTest(invalid_protrusion_feature=label):
                    metadata = copy.deepcopy(base_metadata)
                    metadata["ground_truth_contour"]["expected_protrusion_features"] = bad_features
                    bad_report = _run_acceptance(f"synthetic_bad_feat_{label}", folder, metadata)
                    self.assertIn(expected_gap, bad_report["missing"])
                    self.assertEqual(bad_report["protrusion"]["status"], "unmeasurable")
                    self.assertTrue(all(v["status"] == "unmeasurable" for v in bad_report["views"]))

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
