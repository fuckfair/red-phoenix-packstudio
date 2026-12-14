"""Unit and end-to-end tests for ArUco calibration board PDF, quality checks, and rectification."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from packstudio_sidecar.calibration import (
    ARUCO_DICT_ID,
    ARUCO_REQUIRED_IDS,
    CALIBRATION_BOARD_PRESETS,
    MM_TO_PT,
    QUALITY_MAX_OVEREXPOSED_RATIO,
    QUALITY_MIN_LAPLACIAN_VAR,
    auto_calibrate_aruco,
    compute_height_compensation,
    generate_calibration_board_pdf,
    generate_marker_pads_pdf,
    get_calibration_board_presets,
)
from packstudio_sidecar.contour import calibrate_scale, process_photo_contour
from packstudio_sidecar.pdf_fonts import extract_pdf_embedded_text
from packstudio_sidecar.server import handle_request


def _render_synthetic_board_scene(
    *,
    paper_size: str = "A4",
    px_per_mm: float = 6.0,
    paper_gray: int = 232,
    sample_w_mm: float = 110.0,
    sample_h_mm: float = 65.0,
    occlude_id: int | None = None,
) -> tuple[np.ndarray, dict[int, tuple[float, float]]]:
    """Render an exact synthetic top-down board scene with 4 ArUco markers and a centered dark sample."""
    spec = CALIBRATION_BOARD_PRESETS[paper_size]
    w_px = int(round(spec.page_width_mm * px_per_mm))
    h_px = int(round(spec.page_height_mm * px_per_mm))
    img = np.full((h_px, w_px, 3), paper_gray, dtype=np.uint8)

    dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT_ID)
    marker_px = int(round(spec.marker_size_mm * px_per_mm))
    centers_mm = spec.marker_centers_top_down_mm()
    centers_px: dict[int, tuple[float, float]] = {}

    for mid in ARUCO_REQUIRED_IDS:
        cx_mm, cy_mm = centers_mm[mid]
        cx_px = cx_mm * px_per_mm
        cy_px = cy_mm * px_per_mm
        centers_px[mid] = (cx_px, cy_px)
        x0 = int(round(cx_px - marker_px * 0.5))
        y0 = int(round(cy_px - marker_px * 0.5))
        marker_gray = cv2.aruco.generateImageMarker(dictionary, mid, marker_px)
        marker_bgr = cv2.cvtColor(marker_gray, cv2.COLOR_GRAY2BGR)
        # Match realistic printed paper white level
        marker_bgr[marker_gray >= 128] = (paper_gray, paper_gray, paper_gray)
        marker_bgr[marker_gray < 128] = (18, 18, 18)
        img[y0 : y0 + marker_px, x0 : x0 + marker_px] = marker_bgr

    # Draw dark rectangular artifact centered on the board
    cx_board = w_px * 0.5
    cy_board = h_px * 0.5
    sw_px = sample_w_mm * px_per_mm
    sh_px = sample_h_mm * px_per_mm
    sx0 = int(round(cx_board - sw_px * 0.5))
    sy0 = int(round(cy_board - sh_px * 0.5))
    sx1 = int(round(cx_board + sw_px * 0.5)) - 1
    sy1 = int(round(cy_board + sh_px * 0.5)) - 1
    cv2.rectangle(img, (sx0, sy0), (sx1, sy1), (36, 40, 44), thickness=-1)

    if occlude_id is not None and occlude_id in centers_px:
        ox, oy = centers_px[occlude_id]
        pad = int(round(marker_px * 0.65))
        cv2.rectangle(
            img,
            (int(ox - pad), int(oy - pad)),
            (int(ox + pad), int(oy + pad)),
            (120, 120, 120),
            thickness=-1,
        )

    return img, centers_px


class ArucoCalibrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_generate_a4_and_a3_pdfs_exact_geometry_and_contents(self) -> None:
        for paper_size in ("A4", "A3"):
            spec = CALIBRATION_BOARD_PRESETS[paper_size]
            out_path = self.tmp_path / f"board_{paper_size}"  # Omit .pdf to test auto-append
            res = generate_calibration_board_pdf(str(out_path), paper_size=paper_size)

            pdf_file = Path(res["file_path"])
            self.assertTrue(pdf_file.is_file())
            self.assertEqual(pdf_file.suffix.lower(), ".pdf")
            self.assertEqual(res["paper_size"], paper_size)
            self.assertEqual(res["unit"], "mm")
            self.assertEqual(res["marker_ids"], [0, 1, 2, 3])
            self.assertEqual(res["verification_ruler_mm"], 100.0)

            raw = pdf_file.read_bytes()
            self.assertTrue(raw.startswith(b"%PDF-1.4\n"))
            self.assertIn(b"%%EOF", raw[-32:])

            # Verify exact MediaBox dimensions in pt
            expected_w_pt = spec.page_width_mm * MM_TO_PT
            expected_h_pt = spec.page_height_mm * MM_TO_PT
            expected_box = f"/MediaBox [0 0 {expected_w_pt:.4f} {expected_h_pt:.4f}]".encode("ascii")
            self.assertIn(expected_box, raw)

            # Verify embedded TrueType CJK font subset (no unembedded STSong-Light)
            self.assertNotIn(b"/STSong-Light", raw)
            self.assertIn(b"/Subtype /CIDFontType2", raw)
            self.assertIn(b"/FontFile2", raw)
            self.assertIn(b"/ToUnicode", raw)
            self.assertTrue(res["embedded_fonts"])

            # Verify extracted Unicode text (Chinese + ASCII) via ToUnicode CMap
            extracted_text = extract_pdf_embedded_text(raw)
            self.assertIn("100%", extracted_text)
            self.assertIn("100 mm", extracted_text)
            self.assertIn("100 mm 校验尺", extracted_text)
            self.assertIn("标定板", extracted_text)
            self.assertIn("打印说明", extracted_text)
            self.assertIn(f"{spec.marker_center_dx_mm:.1f} mm", extracted_text)
            self.assertIn(f"{spec.marker_center_dy_mm:.1f} mm", extracted_text)
            self.assertIn("DICT_4X4_50", extracted_text)

            # On macOS with sips available, rasterize PDF and confirm all 4 ArUco markers detect cleanly.
            if shutil.which("sips") is not None:
                png_path = self.tmp_path / f"rendered_{paper_size}.png"
                subprocess.run(
                    ["sips", "-s", "format", "png", str(pdf_file), "--out", str(png_path)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                rect_path = self.tmp_path / f"rect_pdf_{paper_size}.png"
                cal = auto_calibrate_aruco(
                    image_path=str(png_path),
                    output_image_path=str(rect_path),
                    marker_center_dx_mm=spec.marker_center_dx_mm,
                    marker_center_dy_mm=spec.marker_center_dy_mm,
                    board_preset=paper_size,
                )
                self.assertTrue(cal["success"], f"{paper_size} PDF failed ArUco detection: {cal}")
                self.assertEqual(cal["detected_marker_ids"], [0, 1, 2, 3])
                self.assertLess(cal["reprojection_error_px"], 0.05)

        with self.assertRaises(ValueError):
            generate_calibration_board_pdf(str(self.tmp_path / "bad.pdf"), paper_size="LETTER")

    def test_perspective_tilted_photo_matches_manual_calibration_within_2mm(self) -> None:
        spec = CALIBRATION_BOARD_PRESETS["A4"]
        true_w_mm = 110.0
        true_h_mm = 65.0
        upright_img, centers_px = _render_synthetic_board_scene(
            paper_size="A4",
            px_per_mm=6.0,
            paper_gray=232,
            sample_w_mm=true_w_mm,
            sample_h_mm=true_h_mm,
        )

        # Save upright reference photo and run existing manual 2-point calibration + contour pipeline.
        upright_path = self.tmp_path / "upright_ref.png"
        cv2.imwrite(str(upright_path), upright_img)
        manual_cal = calibrate_scale(
            list(centers_px[0]),
            list(centers_px[1]),
            actual_length_mm=spec.marker_center_dx_mm,
        )
        manual_contour = process_photo_contour(
            image_path=str(upright_path),
            px_per_mm=manual_cal["px_per_mm"],
            threshold=130,
            foreground_mode="dark",
            offset_mm=0.0,
            tolerance_mm=0.5,
        )
        manual_bbox = manual_contour["base_contour"]["bbox_mm"]

        # Simulate an oblique smartphone camera shot (perspective tilt + rotation + dark desk border).
        h_u, w_u = upright_img.shape[:2]
        src_quad = np.array(
            [[0, 0], [w_u - 1, 0], [w_u - 1, h_u - 1], [0, h_u - 1]],
            dtype=np.float32,
        )
        dst_quad = np.array(
            [[260, 190], [1610, 120], [1740, 1180], [160, 1240]],
            dtype=np.float32,
        )
        H_sim = cv2.getPerspectiveTransform(src_quad, dst_quad)
        tilted_photo = cv2.warpPerspective(
            upright_img,
            H_sim,
            (1900, 1400),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(48, 52, 58),
        )
        tilted_path = self.tmp_path / "tilted_board.jpg"
        cv2.imwrite(str(tilted_path), tilted_photo, [int(cv2.IMWRITE_JPEG_QUALITY), 95])

        rect_path = self.tmp_path / "rectified_board.png"
        auto_cal = auto_calibrate_aruco(
            image_path=str(tilted_path),
            output_image_path=str(rect_path),
            marker_center_dx_mm=spec.marker_center_dx_mm,
            marker_center_dy_mm=spec.marker_center_dy_mm,
            board_preset="A4",
        )

        self.assertTrue(auto_cal["success"], f"Auto calibration failed: {auto_cal}")
        self.assertTrue(auto_cal["quality"]["passed"], f"Quality unexpectedly failed: {auto_cal['quality']}")
        self.assertEqual(auto_cal["detected_marker_ids"], [0, 1, 2, 3])
        self.assertEqual(auto_cal["missing_marker_ids"], [])
        self.assertIsNotNone(auto_cal["px_per_mm"])
        self.assertIsNotNone(auto_cal["homography_matrix"])
        self.assertLess(auto_cal["reprojection_error_px"], 0.05)
        self.assertTrue(rect_path.is_file())

        # Run existing contour pipeline on the perspective-rectified orthophoto.
        auto_contour = process_photo_contour(
            image_path=str(rect_path),
            px_per_mm=auto_cal["px_per_mm"],
            threshold=auto_cal["inspect"]["suggested_threshold"],
            foreground_mode="auto",
            offset_mm=0.0,
            tolerance_mm=0.5,
        )
        auto_bbox = auto_contour["base_contour"]["bbox_mm"]

        # Acceptance criterion: error vs manual calibration <= 2.0 mm (and vs true physical size <= 2.0 mm).
        err_vs_manual_w = abs(auto_bbox["width_mm"] - manual_bbox["width_mm"])
        err_vs_manual_h = abs(auto_bbox["height_mm"] - manual_bbox["height_mm"])
        self.assertLessEqual(err_vs_manual_w, 2.0, f"auto={auto_bbox}, manual={manual_bbox}")
        self.assertLessEqual(err_vs_manual_h, 2.0, f"auto={auto_bbox}, manual={manual_bbox}")
        self.assertLessEqual(abs(auto_bbox["width_mm"] - true_w_mm), 2.0)
        self.assertLessEqual(abs(auto_bbox["height_mm"] - true_h_mm), 2.0)

    def test_rotated_180_board_auto_rectifies_upright(self) -> None:
        spec = CALIBRATION_BOARD_PRESETS["A4"]
        upright_img, _ = _render_synthetic_board_scene(
            paper_size="A4", px_per_mm=5.0, sample_w_mm=100.0, sample_h_mm=50.0
        )
        rotated = cv2.rotate(upright_img, cv2.ROTATE_180)
        rot_path = self.tmp_path / "rotated_180.png"
        cv2.imwrite(str(rot_path), rotated)

        rect_path = self.tmp_path / "rotated_rectified.png"
        cal = auto_calibrate_aruco(
            image_path=str(rot_path),
            output_image_path=str(rect_path),
            marker_center_dx_mm=spec.marker_center_dx_mm,
            marker_center_dy_mm=spec.marker_center_dy_mm,
            board_preset="A4",
        )
        self.assertTrue(cal["success"])
        contour = process_photo_contour(
            image_path=str(rect_path),
            px_per_mm=cal["px_per_mm"],
            threshold=130,
            foreground_mode="dark",
        )
        bbox = contour["base_contour"]["bbox_mm"]
        self.assertLessEqual(abs(bbox["width_mm"] - 100.0), 1.5)
        self.assertLessEqual(abs(bbox["height_mm"] - 50.0), 1.5)

    def test_occluded_marker_reports_missing_corner_and_fails_cleanly(self) -> None:
        spec = CALIBRATION_BOARD_PRESETS["A4"]
        img, _ = _render_synthetic_board_scene(paper_size="A4", px_per_mm=5.0, occlude_id=2)
        photo_path = self.tmp_path / "occluded_id2.png"
        cv2.imwrite(str(photo_path), img)

        rect_path = self.tmp_path / "should_not_exist.png"
        cal = auto_calibrate_aruco(
            image_path=str(photo_path),
            output_image_path=str(rect_path),
            marker_center_dx_mm=spec.marker_center_dx_mm,
            marker_center_dy_mm=spec.marker_center_dy_mm,
            board_preset="A4",
        )

        self.assertFalse(cal["success"])
        self.assertEqual(cal["detected_marker_ids"], [0, 1, 3])
        self.assertEqual(cal["missing_marker_ids"], [2])
        self.assertFalse(cal["quality"]["passed"])
        self.assertFalse(cal["quality"]["markers"]["passed"])
        self.assertIn("ID 2", cal["failure_reason"])
        self.assertIn("右下", cal["failure_reason"])
        self.assertIn("遮挡", cal["failure_reason"])
        self.assertIn("缺角", cal["failure_reason"])
        self.assertIn("手动", cal["failure_reason"])
        guidance = cal["quality"]["markers"]["guidance"]
        self.assertEqual(guidance[0]["marker_id"], 2)
        self.assertIn("右下标记（ID 2）未检出，检查遮挡/反光", guidance[0]["message"])
        self.assertFalse(rect_path.exists())

    def test_quality_check_flags_blur_and_glare(self) -> None:
        spec = CALIBRATION_BOARD_PRESETS["A4"]
        sharp_img, _ = _render_synthetic_board_scene(paper_size="A4", px_per_mm=5.0, paper_gray=230)

        # 1. Severe blur -> Laplacian variance below threshold
        blurred = cv2.GaussianBlur(sharp_img, (41, 41), 12.0)
        blur_path = self.tmp_path / "blurred.png"
        cv2.imwrite(str(blur_path), blurred)
        cal_blur = auto_calibrate_aruco(
            image_path=str(blur_path),
            output_image_path=str(self.tmp_path / "blur_rect.png"),
            marker_center_dx_mm=spec.marker_center_dx_mm,
            marker_center_dy_mm=spec.marker_center_dy_mm,
        )
        self.assertFalse(cal_blur["quality"]["passed"])
        self.assertFalse(cal_blur["quality"]["blur"]["passed"])
        self.assertLess(cal_blur["quality"]["blur"]["laplacian_var"], QUALITY_MIN_LAPLACIAN_VAR)
        issue_codes_blur = {item["code"] for item in cal_blur["quality"]["issues"]}
        self.assertIn("blur", issue_codes_blur)

        # 2. Strong specular glare -> > 15% overexposed pixels (>= 250)
        glare_img = sharp_img.copy()
        h, w = glare_img.shape[:2]
        # Blow out a central band (~30% of image area) without hiding the 4 corner markers
        glare_img[int(h * 0.25) : int(h * 0.75), int(w * 0.2) : int(w * 0.8)] = 255
        glare_path = self.tmp_path / "glare.png"
        cv2.imwrite(str(glare_path), glare_img)
        cal_glare = auto_calibrate_aruco(
            image_path=str(glare_path),
            output_image_path=str(self.tmp_path / "glare_rect.png"),
            marker_center_dx_mm=spec.marker_center_dx_mm,
            marker_center_dy_mm=spec.marker_center_dy_mm,
        )
        self.assertTrue(cal_glare["success"])  # Markers still intact
        self.assertFalse(cal_glare["quality"]["passed"])
        self.assertFalse(cal_glare["quality"]["glare"]["passed"])
        self.assertGreater(cal_glare["quality"]["glare"]["overexposed_ratio"], QUALITY_MAX_OVEREXPOSED_RATIO)
        issue_codes_glare = {item["code"] for item in cal_glare["quality"]["issues"]}
        self.assertIn("glare", issue_codes_glare)

    def test_rpc_calibration_endpoints(self) -> None:
        resp_presets, should_exit = handle_request({"id": 100, "method": "get_calibration_board_presets"})
        self.assertFalse(should_exit)
        self.assertTrue(resp_presets["ok"])
        self.assertEqual(resp_presets["result"]["aruco_dict"], "DICT_4X4_50")
        self.assertIn("A4", resp_presets["result"]["presets"])
        self.assertIn("A3", resp_presets["result"]["presets"])
        self.assertEqual(
            resp_presets["result"]["quality_thresholds"]["min_laplacian_var"],
            QUALITY_MIN_LAPLACIAN_VAR,
        )
        self.assertEqual(get_calibration_board_presets()["unit"], "mm")

        pdf_out = self.tmp_path / "rpc_board_a4.pdf"
        resp_pdf, _ = handle_request(
            {
                "id": 101,
                "method": "generate_calibration_board_pdf",
                "params": {"output_path": str(pdf_out), "paper_size": "A4"},
            }
        )
        self.assertTrue(resp_pdf["ok"])
        self.assertTrue(pdf_out.is_file())

        img, _ = _render_synthetic_board_scene(paper_size="A4", px_per_mm=5.0)
        img_path = self.tmp_path / "rpc_scene.png"
        rect_path = self.tmp_path / "rpc_scene_rect.png"
        cv2.imwrite(str(img_path), img)
        resp_cal, _ = handle_request(
            {
                "id": 102,
                "method": "auto_calibrate_aruco",
                "params": {
                    "image_path": str(img_path),
                    "output_image_path": str(rect_path),
                    "marker_center_dx_mm": 240.0,
                    "marker_center_dy_mm": 150.0,
                    "board_preset": "A4",
                },
            }
        )
        self.assertTrue(resp_cal["ok"])
        self.assertTrue(resp_cal["result"]["success"])
        self.assertTrue(rect_path.is_file())

    def test_marker_pads_pdf_embeds_chinese_orientation_and_ruler(self) -> None:
        for size_mm, pages, page_w, page_h in (
            (40.0, 1, 210.0, 297.0),
            (80.0, 2, 297.0, 210.0),
        ):
            out_path = self.tmp_path / f"pads_{int(size_mm)}"
            res = generate_marker_pads_pdf(str(out_path), marker_size_mm=size_mm)
            pdf_file = Path(res["file_path"])
            raw = pdf_file.read_bytes()
            self.assertTrue(raw.startswith(b"%PDF-1.4\n"))
            self.assertEqual(res["page_count"], pages)
            self.assertEqual(res["verification_ruler_mm"], 100.0)
            self.assertEqual(res["marker_ids"], [0, 1, 2, 3])
            self.assertNotIn(b"/STSong-Light", raw)
            self.assertIn(b"/FontFile2", raw)
            self.assertTrue(res["embedded_fonts"])
            expected_box = f"/MediaBox [0 0 {page_w * MM_TO_PT:.4f} {page_h * MM_TO_PT:.4f}]".encode(
                "ascii"
            )
            self.assertIn(expected_box, raw)
            text = extract_pdf_embedded_text(raw)
            self.assertIn("独立", text)
            self.assertIn("朝上 TOP", text)
            self.assertIn("编号 ID 2", text)
            self.assertIn("右下", text)
            self.assertIn("100%", text)
            self.assertIn("100 mm", text)
            self.assertIn(f"{size_mm:.0f} mm", text)

        with self.assertRaises(ValueError):
            generate_marker_pads_pdf(str(self.tmp_path / "bad_pads.pdf"), marker_size_mm=50)

    def test_standalone_marker_pads_bbox_within_2mm(self) -> None:
        true_w_mm = 120.0
        true_h_mm = 80.0
        dx_mm = 400.0
        dy_mm = 300.0
        upright = _render_marker_pad_scene(
            dx_mm=dx_mm,
            dy_mm=dy_mm,
            marker_size_mm=40.0,
            px_per_mm=6.0,
            sample_w_mm=true_w_mm,
            sample_h_mm=true_h_mm,
        )
        h_u, w_u = upright.shape[:2]
        src = np.float32([[0, 0], [w_u - 1, 0], [w_u - 1, h_u - 1], [0, h_u - 1]])
        dst = np.float32(
            [
                [w_u * 0.06, h_u * 0.04],
                [w_u * 0.94, h_u * 0.02],
                [w_u * 0.97, h_u * 0.96],
                [w_u * 0.03, h_u * 0.93],
            ]
        )
        homography = cv2.getPerspectiveTransform(src, dst)
        tilted = cv2.warpPerspective(
            upright, homography, (w_u, h_u), borderValue=(232, 232, 232)
        )
        photo_path = self.tmp_path / "pads_tilted.png"
        rect_path = self.tmp_path / "pads_rectified.png"
        cv2.imwrite(str(photo_path), tilted)

        cal = auto_calibrate_aruco(
            image_path=str(photo_path),
            output_image_path=str(rect_path),
            marker_center_dx_mm=dx_mm,
            marker_center_dy_mm=dy_mm,
            calibration_mode="marker_pads",
            marker_size_mm=40.0,
            preset_name="小型器物垫 · 400×300 档",
            mat_spec="500×400 mm 哑光灰背景垫",
        )
        self.assertTrue(cal["success"], cal.get("failure_reason"))
        self.assertEqual(cal["calibration_mode"], "marker_pads")
        self.assertEqual(cal["calibration_mode_label"], "独立标记板")
        self.assertEqual(cal["preset_name"], "小型器物垫 · 400×300 档")
        self.assertLess(cal["reprojection_error_px"], 0.05)

        contour = process_photo_contour(
            image_path=str(rect_path),
            px_per_mm=cal["px_per_mm"],
            threshold=130,
            foreground_mode="dark",
            offset_mm=0.0,
            tolerance_mm=0.5,
        )
        bbox = contour["base_contour"]["bbox_mm"]
        self.assertLessEqual(abs(bbox["width_mm"] - true_w_mm), 2.0)
        self.assertLessEqual(abs(bbox["height_mm"] - true_h_mm), 2.0)

    def test_occluded_marker_pad_names_the_missing_corner(self) -> None:
        img = _render_marker_pad_scene(occlude_id=2)
        photo_path = self.tmp_path / "pads_occluded.png"
        cv2.imwrite(str(photo_path), img)
        cal = auto_calibrate_aruco(
            image_path=str(photo_path),
            output_image_path=str(self.tmp_path / "pads_occluded_rect.png"),
            marker_center_dx_mm=400.0,
            marker_center_dy_mm=300.0,
            calibration_mode="marker_pads",
            marker_size_mm=40.0,
        )
        self.assertFalse(cal["success"])
        self.assertEqual(cal["missing_marker_ids"], [2])
        self.assertIn("右下标记（ID 2）未检出，检查遮挡/反光", cal["failure_reason"])
        self.assertTrue(any("重拍" in tip or "遮挡" in tip for tip in cal["quality"]["retake_tips"]))

    def test_height_compensation_corrects_300mm_sample_within_2_percent(self) -> None:
        apparent_w = 120.0
        apparent_h = 96.0
        true_w = 100.0
        true_h = 80.0
        px_per_mm = 8.0
        artifact_h = 300.0
        distance = 1800.0
        img = _render_dark_rectangle(apparent_w, apparent_h, px_per_mm)
        photo_path = self.tmp_path / "tall_top.png"
        cv2.imwrite(str(photo_path), img)

        raw = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=px_per_mm,
            threshold=128,
            foreground_mode="dark",
            height_compensation_enabled=False,
            artifact_height_mm=artifact_h,
            shooting_distance_mm=distance,
        )
        raw_bbox = raw["base_contour"]["bbox_mm"]
        self.assertLessEqual(abs(raw_bbox["width_mm"] - apparent_w), 1.0)
        self.assertIsNone(raw["height_compensation"])

        corrected = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=px_per_mm,
            threshold=128,
            foreground_mode="dark",
            height_compensation_enabled=True,
            artifact_height_mm=artifact_h,
            shooting_distance_mm=distance,
        )
        report = corrected["height_compensation"]
        self.assertTrue(report["enabled"])
        self.assertFalse(report["ratio_warning"])
        self.assertAlmostEqual(report["compensation_factor"], (distance - artifact_h) / distance, places=4)
        self.assertIn("(1800.0 - 300.0) / 1800.0", report["formula_expression"])
        self.assertIn("(D - H) / D", report["formula_explanation"])
        bbox = corrected["base_contour"]["bbox_mm"]
        self.assertLessEqual(abs(bbox["width_mm"] - true_w) / true_w, 0.02)
        self.assertLessEqual(abs(bbox["height_mm"] - true_h) / true_h, 0.02)
        self.assertAlmostEqual(report["compensated_bbox_mm"]["width_mm"], bbox["width_mm"], places=3)
        self.assertGreater(report["raw_bbox_mm"]["width_mm"], bbox["width_mm"])

        near = compute_height_compensation(artifact_h, 1200.0, enabled=True)
        self.assertTrue(near["ratio_warning"])
        self.assertIn("5 倍", near["warning_message"])
        self.assertAlmostEqual(near["compensation_factor"], 900.0 / 1200.0, places=4)

        resp, should_exit = handle_request(
            {
                "id": 210,
                "method": "compute_height_compensation",
                "params": {
                    "artifact_height_mm": artifact_h,
                    "shooting_distance_mm": distance,
                    "enabled": True,
                    "base_px_per_mm": px_per_mm,
                    "raw_width_mm": apparent_w,
                    "raw_height_mm": apparent_h,
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"])
        self.assertAlmostEqual(resp["result"]["compensated_bbox_mm"]["width_mm"], true_w, places=2)
        self.assertAlmostEqual(resp["result"]["compensated_bbox_mm"]["height_mm"], true_h, places=2)


def _render_marker_pad_scene(
    *,
    dx_mm: float = 400.0,
    dy_mm: float = 300.0,
    marker_size_mm: float = 40.0,
    px_per_mm: float = 6.0,
    sample_w_mm: float = 120.0,
    sample_h_mm: float = 80.0,
    margin_mm: float = 70.0,
    paper_gray: int = 232,
    occlude_id: int | None = None,
) -> np.ndarray:
    """Top-down scene with four standalone ArUco pads outside a known dark sample."""
    canvas_w_mm = dx_mm + marker_size_mm + margin_mm * 2.0
    canvas_h_mm = dy_mm + marker_size_mm + margin_mm * 2.0
    w_px = int(round(canvas_w_mm * px_per_mm))
    h_px = int(round(canvas_h_mm * px_per_mm))
    img = np.full((h_px, w_px, 3), paper_gray, dtype=np.uint8)
    dictionary = cv2.aruco.getPredefinedDictionary(ARUCO_DICT_ID)
    marker_px = int(round(marker_size_mm * px_per_mm))
    left = (margin_mm + marker_size_mm * 0.5) * px_per_mm
    top = (margin_mm + marker_size_mm * 0.5) * px_per_mm
    centers = {
        0: (left, top),
        1: (left + dx_mm * px_per_mm, top),
        2: (left + dx_mm * px_per_mm, top + dy_mm * px_per_mm),
        3: (left, top + dy_mm * px_per_mm),
    }
    for mid, (cx, cy) in centers.items():
        x0 = int(round(cx - marker_px * 0.5))
        y0 = int(round(cy - marker_px * 0.5))
        marker_gray = cv2.aruco.generateImageMarker(dictionary, mid, marker_px)
        marker_bgr = cv2.cvtColor(marker_gray, cv2.COLOR_GRAY2BGR)
        marker_bgr[marker_gray >= 128] = (paper_gray, paper_gray, paper_gray)
        marker_bgr[marker_gray < 128] = (18, 18, 18)
        img[y0 : y0 + marker_px, x0 : x0 + marker_px] = marker_bgr
        if occlude_id == mid:
            pad = int(round(marker_px * 0.7))
            cv2.rectangle(
                img,
                (int(cx - pad), int(cy - pad)),
                (int(cx + pad), int(cy + pad)),
                (paper_gray, paper_gray, paper_gray),
                thickness=-1,
            )

    cx = left + dx_mm * px_per_mm * 0.5
    cy = top + dy_mm * px_per_mm * 0.5
    hw = sample_w_mm * px_per_mm * 0.5
    hh = sample_h_mm * px_per_mm * 0.5
    cv2.rectangle(
        img,
        (int(round(cx - hw)), int(round(cy - hh))),
        (int(round(cx + hw)) - 1, int(round(cy + hh)) - 1),
        (36, 40, 44),
        thickness=-1,
    )
    return img


def _render_dark_rectangle(width_mm: float, height_mm: float, px_per_mm: float) -> np.ndarray:
    margin_mm = 40.0
    w_px = int(round((width_mm + margin_mm * 2.0) * px_per_mm))
    h_px = int(round((height_mm + margin_mm * 2.0) * px_per_mm))
    img = np.full((h_px, w_px, 3), 236, dtype=np.uint8)
    x0 = int(round(margin_mm * px_per_mm))
    y0 = int(round(margin_mm * px_per_mm))
    x1 = int(round((margin_mm + width_mm) * px_per_mm)) - 1
    y1 = int(round((margin_mm + height_mm) * px_per_mm)) - 1
    cv2.rectangle(img, (x0, y0), (x1, y1), (32, 32, 32), thickness=-1)
    return img


if __name__ == "__main__":
    unittest.main()
