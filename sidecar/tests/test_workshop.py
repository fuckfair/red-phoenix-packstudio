"""Unit tests for PackStudio Slice 5: Nesting, Collision Check, QR, Job Sheet PDF, Outsource ZIP."""

from __future__ import annotations

import csv
import io
import json
import re
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

import cv2
import ezdxf
from fontTools.ttLib import TTFont
import numpy as np

from packstudio_sidecar.job_sheet import generate_job_sheet_pdf
from packstudio_sidecar.layers import generate_layer_plan
from packstudio_sidecar.nesting import (
    evaluate_process_warnings,
    export_nested_sheet_dxf,
    nest_layers_on_sheets,
    polygons_overlap_and_distance_mm,
    verify_sheet_collisions,
)
from packstudio_sidecar.outsource_pack import export_outsource_package
from packstudio_sidecar.pdf_fonts import extract_pdf_embedded_text
from packstudio_sidecar.qrcode_gen import generate_qr_matrix
from packstudio_sidecar.server import handle_request


def _make_sample_contour_mm(width_mm: float = 120.0, height_mm: float = 90.0) -> list[list[float]]:
    """Build a rounded-corner-like closed contour in mm (image +Y down coords)."""
    cx, cy = 100.0, 80.0
    hw, hh = width_mm * 0.5, height_mm * 0.5
    pts: list[list[float]] = []
    for k in range(36):
        theta = (2.0 * np.pi * k) / 36.0
        # Superellipse-like relic outline
        ct = float(np.cos(theta))
        st = float(np.sin(theta))
        x = cx + hw * (abs(ct) ** 0.7) * (1.0 if ct >= 0 else -1.0)
        y = cy + hh * (abs(st) ** 0.7) * (1.0 if st >= 0 else -1.0)
        pts.append([round(x, 4), round(y, 4)])
    return pts


def _make_sample_photo(path: Path) -> None:
    img = np.full((360, 480, 3), 235, dtype=np.uint8)
    cv2.ellipse(img, (240, 180), (120, 85), 0, 0, 360, (60, 85, 110), -1)
    cv2.imwrite(str(path), img)


def _extract_embedded_ttf_streams(pdf_bytes: bytes) -> list[bytes]:
    """Extract and decompress all /FontFile2 TrueType streams from a PDF."""
    ttfs: list[bytes] = []
    for m in re.finditer(rb"/FontFile2\s+(\d+)\s+0\s+R", pdf_bytes):
        obj_id = m.group(1)
        om = re.search(
            obj_id + rb"\s+0\s+obj\b.*?stream\r?\n(.*?)\r?\n?endstream\s*endobj",
            pdf_bytes,
            flags=re.DOTALL,
        )
        if om:
            raw_stream = om.group(1)
            try:
                ttfs.append(zlib.decompress(raw_stream))
            except zlib.error:
                ttfs.append(zlib.decompress(raw_stream.rstrip(b"\r\n")))
    return ttfs


class WorkshopSliceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base_poly = _make_sample_contour_mm(120.0, 90.0)
        self.layer_plan = generate_layer_plan(
            base_polyline_mm=self.base_poly,
            artifact_height_mm=90.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.5,
            layer_overrides=[
                {"layer_index": 1, "scale_ratio": 1.0, "offset_mm": 5.0},
                {"layer_index": 2, "scale_ratio": 1.05, "offset_mm": 8.0},
                {"layer_index": 3, "scale_ratio": 0.92, "offset_mm": 4.0},
            ],
        )
        self.contour_summary = {
            "unit": "mm",
            "offset_mm": 5.0,
            "tolerance_mm": 0.5,
            "px_per_mm": 4.0,
            "base_contour": {
                "bbox_mm": {
                    "min_x_mm": 40.0,
                    "min_y_mm": 35.0,
                    "max_x_mm": 160.0,
                    "max_y_mm": 125.0,
                    "width_mm": 120.0,
                    "height_mm": 90.0,
                },
                "obb_mm": {"length_mm": 120.0, "width_mm": 90.0, "angle_deg": 0.0},
                "area_mm2": 9320.0,
                "perimeter_mm": 362.4,
                "polyline_mm": self.base_poly,
            },
            "offset_contour": {
                "bbox_mm": self.layer_plan["layers"][0]["bbox_mm"],
                "area_mm2": self.layer_plan["layers"][0]["area_mm2"],
                "perimeter_mm": self.layer_plan["layers"][0]["perimeter_mm"],
                "polyline_mm": self.layer_plan["layers"][0]["polyline_mm"],
            },
        }
        self.epe_material = {
            "id": 1,
            "name": "EPE-DEFAULT",
            "material_type": "cushion",
            "grade": "EPE-DEFAULT",
            "supplier": "待定（内置占位档案）",
            "density_kg_m3": 25.0,
            "thickness_specs_mm": [10.0, 20.0, 30.0, 50.0],
            "ph_value": 7.0,
            "test_report_no": "",
            "test_report_valid_until": "",
            "status": "draft",
        }
        self.knife_equipment = {
            "id": 1,
            "name": "振动刀-默认",
            "equipment_type": "oscillating_knife",
            "model": "待定（内置占位档案）",
            "bed_length_mm": 2500.0,
            "bed_width_mm": 1600.0,
            "max_thickness_mm": 50.0,
            "kerf_mm": 0.2,
            "output_format": "dxf",
            "status": "draft",
        }
        self.outsource_equipment = {
            "id": 2,
            "name": "外协-默认",
            "equipment_type": "outsource",
            "model": "待定（内置占位档案）",
            "bed_length_mm": 2000.0,
            "bed_width_mm": 1200.0,
            "max_thickness_mm": 100.0,
            "kerf_mm": 0.0,
            "output_format": "outsource_zip",
            "status": "draft",
        }

    def test_3_layers_nest_on_single_sheet_without_overlap(self) -> None:
        """Acceptance #1: 3-layer contours pack onto 1 sheet with 0 overlap and valid nested DXF."""
        self.assertEqual(self.layer_plan["layer_count"], 3)

        nested = nest_layers_on_sheets(
            layers=self.layer_plan["layers"],
            sheet_length_mm=600.0,
            sheet_width_mm=400.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
            kerf_mm=0.2,
            allow_rotation=True,
        )

        self.assertEqual(nested["unit"], "mm")
        self.assertEqual(nested["sheet_count"], 1)
        self.assertEqual(nested["placed_count"], 3)
        self.assertEqual(nested["unplaced_count"], 0)
        self.assertFalse(nested["split_required"])
        self.assertTrue(nested["collision_check"]["passed"])
        self.assertEqual(nested["collision_check"]["overlap_pair_count"], 0)
        self.assertEqual(nested["collision_check"]["out_of_bounds_count"], 0)
        self.assertGreater(nested["overall_utilization_pct"], 0.0)
        self.assertGreaterEqual(nested["collision_check"]["min_clearance_mm"], 10.19)

        # Independently verify pairwise exact polygon non-overlap on sheet 1
        parts = nested["sheets"][0]["parts"]
        self.assertEqual(len(parts), 3)
        for i in range(len(parts)):
            for j in range(i + 1, len(parts)):
                pa = np.asarray(parts[i]["placed_polyline_mm"], dtype=np.float64)
                pb = np.asarray(parts[j]["placed_polyline_mm"], dtype=np.float64)
                overlaps, dist_mm = polygons_overlap_and_distance_mm(pa, pb)
                self.assertFalse(overlaps, f"{parts[i]['layer_code']} overlaps {parts[j]['layer_code']}")
                self.assertGreaterEqual(dist_mm, 10.19)

        # Verify nested sheet DXF export
        with tempfile.TemporaryDirectory() as tmp:
            dxf_path = Path(tmp) / "nested_sheet.dxf"
            dxf_res = export_nested_sheet_dxf(
                output_path=str(dxf_path),
                nesting_result=nested,
                project_name="青铜器三层排版",
                task_code="PS-0001",
                material_name="EPE-DEFAULT",
                material_status="draft",
                equipment_name="振动刀-默认",
            )
            self.assertEqual(dxf_res["sheet_count"], 1)
            self.assertTrue(dxf_path.is_file())

            doc = ezdxf.readfile(str(dxf_path))
            self.assertEqual(doc.header["$INSUNITS"], 4)  # mm
            msp = doc.modelspace()
            cut_polys = [e for e in msp if e.dxftype() == "LWPOLYLINE" and e.dxf.layer == "CUT"]
            self.assertEqual(len(cut_polys), 3)
            for poly in cut_polys:
                self.assertTrue(poly.closed)

    def test_nesting_splits_across_sheets_and_flags_oversized(self) -> None:
        """When one sheet cannot hold all 3 layers, nesting explicitly reports and splits sheets."""
        split_res = nest_layers_on_sheets(
            layers=self.layer_plan["layers"],
            sheet_length_mm=240.0,
            sheet_width_mm=200.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
            kerf_mm=0.0,
            allow_rotation=True,
        )
        self.assertGreater(split_res["sheet_count"], 1)
        self.assertTrue(split_res["split_required"])
        self.assertEqual(split_res["placed_count"], 3)
        self.assertTrue(split_res["collision_check"]["passed"])
        self.assertTrue(any("分板" in m for m in split_res["messages"]))

        # When a single contour cannot fit on an empty sheet, report unplaced explicitly
        tiny_res = nest_layers_on_sheets(
            layers=self.layer_plan["layers"],
            sheet_length_mm=100.0,
            sheet_width_mm=100.0,
            margin_mm=5.0,
            part_gap_mm=5.0,
            kerf_mm=0.0,
            allow_rotation=True,
        )
        self.assertTrue(tiny_res["has_unplaced"])
        self.assertEqual(tiny_res["unplaced_count"], 3)
        self.assertFalse(tiny_res["collision_check"]["passed"])
        self.assertTrue(any("未能排入" in m for m in tiny_res["messages"]))

    def test_collision_verifier_catches_overlapping_and_contained_polygons(self) -> None:
        sq_a = [[10.0, 10.0], [110.0, 10.0], [110.0, 110.0], [10.0, 110.0]]
        sq_overlap = [[80.0, 80.0], [180.0, 80.0], [180.0, 180.0], [80.0, 180.0]]
        sq_inside = [[30.0, 30.0], [60.0, 30.0], [60.0, 60.0], [30.0, 60.0]]

        rep1 = verify_sheet_collisions(
            [
                {"layer_code": "L1", "placed_polyline_mm": sq_a},
                {"layer_code": "L2", "placed_polyline_mm": sq_overlap},
            ],
            sheet_length_mm=300.0,
            sheet_width_mm=300.0,
        )
        self.assertFalse(rep1["passed"])
        self.assertEqual(rep1["overlap_pair_count"], 1)

        rep2 = verify_sheet_collisions(
            [
                {"layer_code": "L1", "placed_polyline_mm": sq_a},
                {"layer_code": "L2", "placed_polyline_mm": sq_inside},
            ],
            sheet_length_mm=300.0,
            sheet_width_mm=300.0,
        )
        self.assertFalse(rep2["passed"])
        self.assertEqual(rep2["overlap_pair_count"], 1)

    def test_laser_epe_warning_and_cnc_notice(self) -> None:
        laser_eq = {
            "name": "CO2激光机-1",
            "equipment_type": "laser",
            "max_thickness_mm": 20.0,
        }
        warns = evaluate_process_warnings(laser_eq, self.epe_material, sheet_thickness_mm=30.0)
        codes = {w["code"] for w in warns}
        self.assertIn("laser_epe_warning", codes)
        self.assertIn("exceeds_max_thickness", codes)
        self.assertIn("material_unfinalized", codes)

        cnc_eq = {
            "name": "三轴数控铣",
            "equipment_type": "cnc_mill",
            "max_thickness_mm": 80.0,
        }
        cnc_warns = evaluate_process_warnings(cnc_eq, self.epe_material, sheet_thickness_mm=30.0)
        cnc_codes = {w["code"] for w in cnc_warns}
        self.assertIn("cnc_profile_only", cnc_codes)
        self.assertNotIn("laser_epe_warning", cnc_codes)

    def test_qr_code_decodes_exact_task_code_with_opencv(self) -> None:
        detector = cv2.QRCodeDetector()
        for task_code in ("PS-0001", "PS-2026-0088", "RP-BRONZE-DING-03"):
            matrix = generate_qr_matrix(task_code)
            n = len(matrix)
            scale = 8
            pad = 4
            img = np.full(((n + 2 * pad) * scale, (n + 2 * pad) * scale), 255, dtype=np.uint8)
            for r in range(n):
                for c in range(n):
                    if matrix[r][c]:
                        img[
                            (r + pad) * scale : (r + pad + 1) * scale,
                            (c + pad) * scale : (c + pad + 1) * scale,
                        ] = 0
            decoded, _, _ = detector.detectAndDecode(img)
            self.assertEqual(decoded, task_code)

    def test_job_sheet_pdf_single_page_complete_info(self) -> None:
        """Acceptance #2: Single-page Job Sheet PDF contains photo, contour/dims, BOM, layers, clearance, equipment, checklist, QR."""
        nested = nest_layers_on_sheets(
            layers=self.layer_plan["layers"],
            sheet_length_mm=600.0,
            sheet_width_mm=400.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
            kerf_mm=0.2,
            allow_rotation=True,
        )

        with tempfile.TemporaryDirectory() as tmp:
            photo_path = Path(tmp) / "relic_sample.png"
            _make_sample_photo(photo_path)
            pdf_path = Path(tmp) / "PS-2026-0088_jobsheet.pdf"

            res = generate_job_sheet_pdf(
                output_path=str(pdf_path),
                task_code="PS-2026-0088",
                project_name="商代青铜爵内衬",
                photo_path=str(photo_path),
                photo_filename="relic_sample.png",
                contour_summary=self.contour_summary,
                material=self.epe_material,
                equipment=self.knife_equipment,
                layer_plan=self.layer_plan,
                nesting_result=nested,
                offset_mm=5.0,
                tolerance_mm=0.5,
                chord_tolerance_mm=0.1,
                calibration_mode="auto",
                px_per_mm=4.0,
                generated_at="2026-12-11 16:30",
            )

            self.assertTrue(pdf_path.is_file())
            self.assertEqual(res["page_count"], 1)
            self.assertEqual(res["qr_content"], "PS-2026-0088")
            self.assertTrue(res["has_sample_photo"])
            self.assertEqual(res["equipment_name"], "振动刀-默认")
            self.assertEqual(res["layer_count"], 3)

            raw = pdf_path.read_bytes()
            self.assertTrue(raw.startswith(b"%PDF-1.4"))
            self.assertIn(b"/Count 1", raw)
            self.assertIn(b"/Subtype /Image", raw)
            self.assertIn(b"/Filter /DCTDecode", raw)

            # Verify TrueType CJK font subset is genuinely embedded (no unembedded STSong-Light!)
            self.assertNotIn(b"/STSong-Light", raw)
            self.assertNotIn(b"/UniGB-UTF16-H", raw)
            self.assertIn(b"/Subtype /CIDFontType2", raw)
            self.assertIn(b"/CIDToGIDMap /Identity", raw)
            self.assertIn(b"/FontFile2", raw)
            self.assertIn(b"/ToUnicode", raw)
            self.assertTrue(res["embedded_fonts"])

            ttf_streams = _extract_embedded_ttf_streams(raw)
            self.assertGreaterEqual(len(ttf_streams), 1)
            for ttf_bytes in ttf_streams:
                tt = TTFont(io.BytesIO(ttf_bytes))
                self.assertIn("glyf", tt)
                self.assertIn("hmtx", tt)
                tt.close()

            # Verify full Chinese + ASCII text extracts cleanly via ToUnicode CMap (pdftotext equivalent)
            extracted_text = extract_pdf_embedded_text(raw)
            for expected_str in (
                "PackStudio 包装生产作业单",
                "PS-2026-0088",
                "商代青铜爵内衬",
                "一、样品照片",
                "二、轮廓图与关键尺寸",
                "三、间隙与排版参数",
                "+5.00 mm",
                "四、加工设备档案",
                "振动刀-默认",
                "五、材料表",
                "EPE-DEFAULT",
                "材料未定版",
                "六、分层表",
                "L1",
                "L2",
                "L3",
                "七、试装验收勾选栏",
                "试装合格，准予包装放行",
            ):
                self.assertIn(
                    expected_str,
                    extracted_text,
                    f"Expected '{expected_str}' in extracted Job Sheet PDF text",
                )

    def test_outsource_package_zip_extracts_complete_files(self) -> None:
        """Acceptance #3: Outsource ZIP unpacks with complete DXF + Job Sheet PDF + Material BOM."""
        nested = nest_layers_on_sheets(
            layers=self.layer_plan["layers"],
            sheet_length_mm=600.0,
            sheet_width_mm=400.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
            kerf_mm=0.0,
            allow_rotation=True,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            photo_path = tmp_dir / "relic_sample.png"
            _make_sample_photo(photo_path)
            zip_path = tmp_dir / "PS-2026-0088_outsource.zip"

            # Exercise through stdio RPC handler as well
            resp, should_exit = handle_request(
                {
                    "id": 99,
                    "method": "export_outsource_package",
                    "params": {
                        "output_path": str(zip_path),
                        "task_code": "PS-2026-0088",
                        "project_name": "商代青铜爵内衬",
                        "photo_path": str(photo_path),
                        "photo_filename": "relic_sample.png",
                        "contour_summary": self.contour_summary,
                        "material": self.epe_material,
                        "equipment": self.outsource_equipment,
                        "layer_plan": self.layer_plan,
                        "nesting_result": nested,
                        "offset_mm": 5.0,
                        "tolerance_mm": 0.5,
                        "chord_tolerance_mm": 0.1,
                        "calibration_mode": "auto",
                        "px_per_mm": 4.0,
                    },
                }
            )
            self.assertFalse(should_exit)
            self.assertTrue(resp["ok"], resp)
            res = resp["result"]
            self.assertTrue(zip_path.is_file())
            self.assertGreater(res["file_size_bytes"], 1000)

            extract_dir = tmp_dir / "unpacked"
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = zf.namelist()
                zf.extractall(extract_dir)

            dxf_entries = [n for n in names if n.startswith("dxf/") and n.endswith(".dxf")]
            pdf_entries = [n for n in names if n.startswith("pdf/") and n.endswith(".pdf")]
            csv_entries = [n for n in names if n.startswith("bom/") and n.endswith(".csv")]
            json_entries = [n for n in names if n.startswith("bom/") and n.endswith(".json")]

            self.assertGreaterEqual(len(dxf_entries), 2)  # layered DXF + nested sheet DXF
            self.assertEqual(len(pdf_entries), 1)
            self.assertEqual(len(csv_entries), 1)
            self.assertEqual(len(json_entries), 1)
            self.assertIn("清单说明.txt", names)

            # Verify every extracted DXF is valid mm R2010
            for dxf_rel in dxf_entries:
                doc = ezdxf.readfile(str(extract_dir / dxf_rel))
                self.assertEqual(doc.header["$INSUNITS"], 4)

            # Verify extracted Job Sheet PDF (with embedded CJK font subset & ToUnicode)
            pdf_bytes = (extract_dir / pdf_entries[0]).read_bytes()
            self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
            self.assertIn(b"/Count 1", pdf_bytes)
            self.assertIn(b"/Subtype /Image", pdf_bytes)
            self.assertIn(b"/FontFile2", pdf_bytes)
            self.assertNotIn(b"/STSong-Light", pdf_bytes)
            pdf_text = extract_pdf_embedded_text(pdf_bytes)
            self.assertIn("PS-2026-0088", pdf_text)
            self.assertIn("包装生产作业单", pdf_text)
            self.assertIn("外协-默认", pdf_text)
            self.assertIn("试装验收勾选栏", pdf_text)

            # Verify extracted Material BOM CSV & JSON
            csv_text = (extract_dir / csv_entries[0]).read_text(encoding="utf-8-sig")
            rows = list(csv.reader(csv_text.splitlines()))
            flat_csv = "\n".join(",".join(r) for r in rows)
            self.assertIn("EPE-DEFAULT", flat_csv)
            self.assertIn("外协-默认", flat_csv)
            self.assertIn("L1", flat_csv)
            self.assertIn("L2", flat_csv)
            self.assertIn("L3", flat_csv)

            bom_data = json.loads((extract_dir / json_entries[0]).read_text(encoding="utf-8"))
            self.assertEqual(bom_data["unit"], "mm")
            self.assertEqual(bom_data["task_code"], "PS-2026-0088")
            self.assertEqual(bom_data["layer_summary"]["layer_count"], 3)
            self.assertTrue(bom_data["material_unfinalized"])

    def test_job_sheet_and_outsource_zip_trace_scan_slicing_warnings_and_compat_legacy(self) -> None:
        scan_plan = {
            **self.layer_plan,
            "slice_source": "scan_slice",
            "empty_fallback_layers": [2],
            "empty_fallback_warning": True,
            "multi_component_layers": [3],
            "multi_component_warning": True,
            "minor_component_layers": [1],
            "dropped_minor_component_total": 2,
            "layers": [
                {
                    **self.layer_plan["layers"][0],
                    "scale_source": "scan_slice",
                    "is_empty_fallback": False,
                    "is_multi_component": False,
                    "dropped_minor_component_count": 2,
                    "warning": None,
                },
                {
                    **self.layer_plan["layers"][1],
                    "scale_source": "scan_slice",
                    "is_empty_fallback": True,
                    "fallback_from_layer_index": 1,
                    "fallback_from_layer_code": "L1",
                    "is_multi_component": False,
                    "dropped_minor_component_count": 0,
                    "warning": "L2 在 Z 30.0–60.0 mm 区间内无有效截面，已沿用相邻层 L1 外轮廓，请复核贴合度。",
                },
                {
                    **self.layer_plan["layers"][2],
                    "scale_source": "scan_slice",
                    "is_empty_fallback": False,
                    "is_multi_component": True,
                    "component_count": 2,
                    "major_component_count": 2,
                    "dropped_minor_component_count": 0,
                    "merge_strategy": "convex_hull",
                    "warning": "L3 截面存在 2 个不连通主区域，已采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。",
                },
            ],
        }
        nested = nest_layers_on_sheets(
            layers=scan_plan["layers"],
            sheet_length_mm=600.0,
            sheet_width_mm=400.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
            kerf_mm=0.2,
            allow_rotation=True,
        )

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "scan_warn_jobsheet.pdf"
            res = generate_job_sheet_pdf(
                output_path=str(pdf_path),
                task_code="PS-SCAN-WARN",
                project_name="双耳青铜壶",
                contour_summary=None,
                material=self.epe_material,
                equipment=self.knife_equipment,
                layer_plan=scan_plan,
                nesting_result=nested,
                offset_mm=5.0,
                tolerance_mm=0.5,
                generated_at="2026-12-24 17:30",
            )
            self.assertEqual(res["page_count"], 1)
            warn_codes = {w["code"] for w in res["warnings"]}
            self.assertIn("scan_slice_empty_fallback", warn_codes)
            self.assertIn("scan_slice_multi_component_hull", warn_codes)
            self.assertIn("scan_slice_minor_components", warn_codes)

            extracted = extract_pdf_embedded_text(pdf_path.read_bytes())
            for expected in (
                "切片工艺提示",
                "空层沿用邻层",
                "L2←L1",
                "二维凸包外包合并",
                "可能放大凹陷处空隙",
                "微小分离岛诊断",
                "2 处",
            ):
                self.assertIn(expected, extracted)

            # Outsource ZIP passes layer_plan through to PDF + BOM CSV/JSON + manifest
            zip_path = Path(tmp) / "scan_warn_outsource.zip"
            zip_res = export_outsource_package(
                output_path=str(zip_path),
                task_code="PS-SCAN-WARN",
                project_name="双耳青铜壶",
                contour_summary=None,
                material=self.epe_material,
                equipment=self.outsource_equipment,
                layer_plan=scan_plan,
                nesting_result=nested,
                offset_mm=5.0,
                tolerance_mm=0.5,
                exported_at="2026-12-24 17:30:00",
            )
            zip_warn_codes = {w["code"] for w in zip_res["warnings"]}
            self.assertIn("scan_slice_empty_fallback", zip_warn_codes)
            self.assertIn("scan_slice_multi_component_hull", zip_warn_codes)
            self.assertIn("scan_slice_minor_components", zip_warn_codes)
            with zipfile.ZipFile(zip_path, "r") as zf:
                manifest = zf.read("清单说明.txt").decode("utf-8")
                self.assertIn("可能放大凹陷处空隙", manifest)
                self.assertIn("空层沿用邻层", manifest)
                pdf_entry = next(n for n in zf.namelist() if n.endswith(".pdf"))
                pdf_text = extract_pdf_embedded_text(zf.read(pdf_entry))
                self.assertIn("切片工艺提示", pdf_text)
                self.assertIn("可能放大凹陷处空隙", pdf_text)

            # Legacy layer_plan with only old L307 policy note must render cleanly without false alerts
            legacy_plan = {
                **self.layer_plan,
                "slice_source": "scan_slice",
                "warnings": [
                    "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。"
                ],
            }
            legacy_pdf_path = Path(tmp) / "legacy_clean_jobsheet.pdf"
            legacy_res = generate_job_sheet_pdf(
                output_path=str(legacy_pdf_path),
                task_code="PS-LEGACY-CLEAN",
                project_name="历史正常扫描件",
                contour_summary=None,
                material=self.epe_material,
                equipment=self.knife_equipment,
                layer_plan=legacy_plan,
                nesting_result=nested,
                offset_mm=5.0,
                tolerance_mm=0.5,
                generated_at="2026-12-24 17:31",
            )
            self.assertEqual(legacy_res["page_count"], 1)
            legacy_codes = {w["code"] for w in legacy_res["warnings"]}
            self.assertNotIn("scan_slice_empty_fallback", legacy_codes)
            self.assertNotIn("scan_slice_multi_component_hull", legacy_codes)
            legacy_text = extract_pdf_embedded_text(legacy_pdf_path.read_bytes())
            self.assertNotIn("切片工艺提示", legacy_text)


if __name__ == "__main__":
    unittest.main()
