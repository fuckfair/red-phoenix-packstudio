"""Unit & acceptance tests for PackStudio Slice 8: Box/Clamshell calculation & Unit Label PDF."""

from __future__ import annotations

import io
import json
import re
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

import cv2
import numpy as np
from fontTools.ttLib import TTFont

from packstudio_sidecar.box_calc import (
    calculate_box_dimensions,
    evaluate_gbt_23862_box_tier,
)
from packstudio_sidecar.job_sheet import generate_job_sheet_pdf
from packstudio_sidecar.label_pdf import generate_labels_pdf
from packstudio_sidecar.outsource_pack import export_outsource_package
from packstudio_sidecar.pdf_fonts import extract_pdf_embedded_text
from packstudio_sidecar.project_package import export_rppack, unpack_rppack
from packstudio_sidecar.qrcode_gen import generate_qr_matrix
from packstudio_sidecar.server import handle_request


def _extract_embedded_ttf_streams(pdf_bytes: bytes) -> list[bytes]:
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


class BoxCalculationAndLabelTest(unittest.TestCase):
    def test_hand_calculated_box_inner_outer_and_buffer_sync(self) -> None:
        """Acceptance #1 & #2: Exact hand-verifiable math and synchronous update on buffer change."""
        res1 = calculate_box_dimensions(
            liner_length_mm=300.0,
            liner_width_mm=200.0,
            liner_height_mm=120.0,
            side_buffer_mm=20.0,
            vertical_buffer_mm=20.0,
            wall_thickness_mm=10.0,
            lid_height_ratio=0.25,
            weight_g=12500.0,  # 12.5 kg -> 囊匣
        )
        self.assertEqual(res1["unit"], "mm")
        self.assertEqual(res1["inner_mm"], {"length_mm": 340.0, "width_mm": 240.0, "height_mm": 160.0})
        self.assertEqual(res1["outer_mm"], {"length_mm": 360.0, "width_mm": 260.0, "height_mm": 180.0})
        self.assertEqual(res1["lid_split_mm"]["lid_outer_height_mm"], 45.0)
        self.assertEqual(res1["lid_split_mm"]["base_outer_height_mm"], 135.0)
        self.assertEqual(res1["recommended_box_type"], "clamshell_case")
        self.assertEqual(res1["recommended_box_label"], "囊匣")
        self.assertFalse(res1["over_limit"])

        # Formulas must explicitly list liner + 2*buffer + 2*wall
        formula_map = {f["key"]: f for f in res1["formulas"]}
        self.assertIn("300.00", formula_map["outer_length_mm"]["expression"])
        self.assertIn("20.00", formula_map["outer_length_mm"]["expression"])
        self.assertIn("10.00", formula_map["outer_length_mm"]["expression"])
        self.assertEqual(formula_map["outer_length_mm"]["result_mm"], 360.0)

        # Modify buffer margin from 20 mm to 35 mm (+15 per side -> +30 total)
        res2 = calculate_box_dimensions(
            liner_length_mm=300.0,
            liner_width_mm=200.0,
            liner_height_mm=120.0,
            side_buffer_mm=35.0,
            vertical_buffer_mm=25.0,
            wall_thickness_mm=10.0,
            lid_height_ratio=0.30,
            weight_g=12500.0,
        )
        self.assertEqual(res2["inner_mm"], {"length_mm": 370.0, "width_mm": 270.0, "height_mm": 170.0})
        self.assertEqual(res2["outer_mm"], {"length_mm": 390.0, "width_mm": 290.0, "height_mm": 190.0})
        self.assertEqual(res2["lid_split_mm"]["lid_outer_height_mm"], 57.0)
        self.assertEqual(res2["lid_split_mm"]["base_outer_height_mm"], 133.0)

    def test_gbt_23862_weight_tiers_and_over_limit_warning(self) -> None:
        """GB/T 23862 boundary checks: <=30kg 囊匣, 30-200kg 木箱, 200-500kg 滑木箱, >500kg 超档警告."""
        t1 = evaluate_gbt_23862_box_tier(30000.0)  # 30.0 kg exact
        self.assertEqual(t1["recommended_box_type"], "clamshell_case")
        self.assertEqual(t1["recommended_box_label"], "囊匣")
        self.assertFalse(t1["over_limit"])

        t2_low = evaluate_gbt_23862_box_tier(30001.0)
        self.assertEqual(t2_low["recommended_box_type"], "wooden_crate")
        self.assertEqual(t2_low["recommended_box_label"], "木箱")
        self.assertFalse(t2_low["over_limit"])

        t2_high = evaluate_gbt_23862_box_tier(200000.0)  # 200.0 kg exact
        self.assertEqual(t2_high["recommended_box_type"], "wooden_crate")
        self.assertFalse(t2_high["over_limit"])

        t3_low = evaluate_gbt_23862_box_tier(200001.0)
        self.assertEqual(t3_low["recommended_box_type"], "skid_wooden_crate")
        self.assertEqual(t3_low["recommended_box_label"], "滑木箱")
        self.assertFalse(t3_low["over_limit"])

        t3_high = evaluate_gbt_23862_box_tier(500000.0)  # 500.0 kg exact
        self.assertEqual(t3_high["recommended_box_type"], "skid_wooden_crate")
        self.assertFalse(t3_high["over_limit"])

        t_over = evaluate_gbt_23862_box_tier(500001.0)  # > 500 kg
        self.assertEqual(t_over["recommended_box_type"], "over_limit")
        self.assertTrue(t_over["over_limit"])
        self.assertTrue(any(w["level"] == "danger" and "500 kg" in w["message"] for w in t_over["warnings"]))

        # Downgrade warning when choosing clamshell for 100 kg wooden crate artifact
        downgraded = calculate_box_dimensions(
            liner_length_mm=400.0,
            liner_width_mm=300.0,
            liner_height_mm=200.0,
            side_buffer_mm=20.0,
            wall_thickness_mm=10.0,
            lid_height_ratio=0.25,
            weight_g=100000.0,
            selected_box_type="clamshell_case",
        )
        self.assertTrue(
            any(w["code"] == "box_type_below_gbt_23862_tier" for w in downgraded["warnings"])
        )

    def test_job_sheet_pdf_includes_box_calculation_and_over_limit_badge(self) -> None:
        box = calculate_box_dimensions(
            liner_length_mm=400.0,
            liner_width_mm=300.0,
            liner_height_mm=200.0,
            side_buffer_mm=50.0,
            vertical_buffer_mm=50.0,
            wall_thickness_mm=30.0,
            lid_height_ratio=0.20,
            weight_g=620000.0,  # 620 kg -> over limit!
        )
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "jobsheet_box.pdf"
            res = generate_job_sheet_pdf(
                output_path=str(pdf_path),
                task_code="RP-2026-088",
                project_name="战国大型青铜编钟",
                box_design=box,
                generated_at="2026-12-14 10:00",
            )
            self.assertEqual(res["page_count"], 1)
            self.assertTrue(res["has_box_design"])
            raw = pdf_path.read_bytes()
            self.assertIn(b"/Count 1", raw)
            text = extract_pdf_embedded_text(raw)
            for expected in (
                "八、箱体 / 囊匣尺寸计算",
                "560.0 × 460.0 × 360.0 mm",  # outer: 400+100+60=560, 300+100+60=460, 200+100+60=360
                "500.0 × 400.0 × 300.0 mm",  # inner: 400+100=500, 300+100=400, 200+100=300
                "72.0 / 288.0 mm",  # lid 20% of 360 = 72, base = 288
                "超档警告",
                "GB/T 23862",
            ):
                self.assertIn(expected, text, f"Missing '{expected}' in job sheet PDF text")

    def test_a4_multi_up_batch_labels_pdf_cjk_qr_and_zero_overflow(self) -> None:
        """Acceptance #3: A4 multi-up batch label PDF with complete CJK, scannable QR, zero overflow."""
        items = [
            {
                "task_code": f"RP-2026-{i:03d}",
                "artifact_name": (
                    f"西周青铜饕餮纹大方鼎极长名称测试防溢出编号{i}"
                    if i == 1
                    else f"唐代三彩釉陶马第{i}号"
                ),
                "artifact_type": "青铜器" if i % 2 == 1 else "陶瓷器",
                "version_no": 1,
                "packaging_level": "grade_1" if i % 2 == 1 else "grade_2",
                "weight_g": 18500.0 if i < 9 else 550000.0,
                "unit_outer_length_mm": 360.0,
                "unit_outer_width_mm": 260.0,
                "unit_outer_height_mm": 180.0,
                "lid_outer_height_mm": 45.0,
                "base_outer_height_mm": 135.0,
                "box_type": "clamshell_case" if i < 9 else "over_limit",
                "label_orientation": ["this_way_up", "keep_flat", "no_invert"][(i - 1) % 3],
                "label_fragile": (i % 3 != 0),
            }
            for i in range(1, 11)  # 10 tasks -> 2 pages on A4 2x4
        ]

        with tempfile.TemporaryDirectory() as tmp:
            for preset, expected_pages in (("a4_2x4", 2), ("a4_2x3", 2), ("a4_2x5", 1)):
                pdf_path = Path(tmp) / f"labels_{preset}.pdf"
                res = generate_labels_pdf(
                    output_path=str(pdf_path),
                    items=items,
                    layout_mode="a4_grid",
                    a4_preset=preset,
                    copies_per_task=1,
                    show_cut_guides=True,
                    generated_at="2026-12-14",
                )
                self.assertTrue(pdf_path.is_file())
                self.assertEqual(res["page_count"], expected_pages)
                self.assertEqual(res["label_count"], 10)
                self.assertFalse(res["overflow_detected"], f"Overflow detected on {preset}: {res['max_overflow_mm']}")
                self.assertEqual(res["max_overflow_mm"], 0.0)

                raw = pdf_path.read_bytes()
                self.assertTrue(raw.startswith(b"%PDF-1.4"))
                self.assertIn(f"/Count {expected_pages}".encode("ascii"), raw)
                self.assertNotIn(b"/STSong-Light", raw)
                self.assertIn(b"/Subtype /CIDFontType2", raw)
                self.assertIn(b"/FontFile2", raw)
                self.assertIn(b"/ToUnicode", raw)

                ttfs = _extract_embedded_ttf_streams(raw)
                self.assertGreaterEqual(len(ttfs), 1)
                for ttf_bytes in ttfs:
                    tt = TTFont(io.BytesIO(ttf_bytes))
                    self.assertIn("glyf", tt)
                    tt.close()

                extracted = extract_pdf_embedded_text(raw)
                # Every task code from page 1 AND page 2 must be present!
                for i in range(1, 11):
                    self.assertIn(f"RP-2026-{i:03d}", extracted)
                self.assertIn("360.0 × 260.0 × 180.0 mm", extracted)
                self.assertIn("18.50 kg", extracted)
                self.assertIn("此面朝上", extracted)
                self.assertIn("平放禁侧", extracted)
                self.assertIn("严禁倒置", extracted)
                self.assertIn("易碎轻放", extracted)
                self.assertIn("超档(>500kg)", extracted)

        # Verify QR matrices decode with OpenCV QRCodeDetector
        detector = cv2.QRCodeDetector()
        for code in ("RP-2026-001", "RP-2026-010"):
            mat = generate_qr_matrix(code)
            n = len(mat)
            scale = 8
            pad = 4
            img = np.full(((n + 2 * pad) * scale, (n + 2 * pad) * scale), 255, dtype=np.uint8)
            for r in range(n):
                for c in range(n):
                    if mat[r][c]:
                        img[
                            (r + pad) * scale : (r + pad + 1) * scale,
                            (c + pad) * scale : (c + pad + 1) * scale,
                        ] = 0
            decoded, _, _ = detector.detectAndDecode(img)
            self.assertEqual(decoded, code)

    def test_thermal_single_configurable_sizes_and_copies(self) -> None:
        """Thermal single-label mode supports landscape, portrait (100x150), and compact (70x50) with zero overflow."""
        items = [
            {
                "task_code": "RP-TH-001",
                "artifact_name": "明代青花缠枝莲纹梅瓶",
                "artifact_type": "陶瓷器",
                "version_no": 2,
                "packaging_level": "grade_1",
                "weight_g": 4200.0,
                "unit_outer_length_mm": 280.0,
                "unit_outer_width_mm": 280.0,
                "unit_outer_height_mm": 420.0,
                "lid_outer_height_mm": 105.0,
                "base_outer_height_mm": 315.0,
                "box_type": "clamshell_case",
                "label_orientation": "this_way_up",
                "label_fragile": True,
            },
            {
                "task_code": "RP-TH-002",
                "artifact_name": "清代紫檀雕花插屏",
                "artifact_type": "漆木器",
                "version_no": 1,
                "packaging_level": "grade_2",
                "weight_g": 85000.0,
                "unit_outer_length_mm": 720.0,
                "unit_outer_width_mm": 540.0,
                "unit_outer_height_mm": 210.0,
                "lid_outer_height_mm": 42.0,
                "base_outer_height_mm": 168.0,
                "box_type": "wooden_crate",
                "label_orientation": "keep_flat",
                "label_fragile": True,
            },
        ]

        with tempfile.TemporaryDirectory() as tmp:
            for tw, th in ((100.0, 70.0), (100.0, 150.0), (80.0, 60.0), (70.0, 50.0)):
                pdf_path = Path(tmp) / f"thermal_{int(tw)}x{int(th)}.pdf"
                res = generate_labels_pdf(
                    output_path=str(pdf_path),
                    items=items,
                    layout_mode="thermal_single",
                    thermal_width_mm=tw,
                    thermal_height_mm=th,
                    copies_per_task=2,
                    generated_at="2026-12-14",
                )
                self.assertEqual(res["page_count"], 4)  # 2 tasks * 2 copies
                self.assertEqual(res["label_count"], 4)
                self.assertEqual(res["page_width_mm"], tw)
                self.assertEqual(res["page_height_mm"], th)
                self.assertFalse(res["overflow_detected"], f"Overflow on {tw}x{th}: {res['max_overflow_mm']}")
                raw = pdf_path.read_bytes()
                self.assertIn(b"/Count 4", raw)
                extracted = extract_pdf_embedded_text(raw)
                self.assertIn("RP-TH-001", extracted)
                self.assertIn("RP-TH-002", extracted)
                self.assertIn("明代青花缠枝莲纹梅瓶", extracted)
                self.assertIn("280.0 × 280.0 × 420.0 mm", extracted)
                self.assertIn("85.00 kg", extracted)

    def test_rpc_endpoints_and_rppack_box_roundtrip(self) -> None:
        resp, should_exit = handle_request(
            {
                "id": 101,
                "method": "calculate_box_dimensions",
                "params": {
                    "liner_length_mm": 250.0,
                    "liner_width_mm": 180.0,
                    "liner_height_mm": 100.0,
                    "side_buffer_mm": 20.0,
                    "wall_thickness_mm": 10.0,
                    "lid_height_ratio": 0.25,
                    "weight_g": 45000.0,
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"], resp)
        box = resp["result"]
        self.assertEqual(box["outer_mm"], {"length_mm": 310.0, "width_mm": 240.0, "height_mm": 160.0})
        self.assertEqual(box["recommended_box_type"], "wooden_crate")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            label_pdf = tmp_dir / "rpc_labels.pdf"
            l_resp, _ = handle_request(
                {
                    "id": 102,
                    "method": "generate_labels_pdf",
                    "params": {
                        "output_path": str(label_pdf),
                        "layout_mode": "thermal_single",
                        "thermal_width_mm": 100.0,
                        "thermal_height_mm": 70.0,
                        "copies_per_task": 1,
                        "items": [
                            {
                                "task_code": "RP-RPC-01",
                                "artifact_name": "宋代官窑青瓷瓶",
                                "weight_g": 45000.0,
                                "unit_outer_length_mm": 310.0,
                                "unit_outer_width_mm": 240.0,
                                "unit_outer_height_mm": 160.0,
                                "box_type": "wooden_crate",
                                "label_orientation": "this_way_up",
                                "label_fragile": True,
                            }
                        ],
                    },
                }
            )
            self.assertTrue(l_resp["ok"], l_resp)
            self.assertTrue(label_pdf.is_file())
            self.assertFalse(l_resp["result"]["overflow_detected"])

            # Verify .rppack export & unpack preserves box_design_json and unit_outer_*_mm
            rppack_path = tmp_dir / "box_roundtrip.rppack"
            task_dict = {
                "task_uid": "uid-box-1",
                "task_group_uid": "grp-box-1",
                "version_no": 1,
                "artifact_name": "宋代官窑青瓷瓶",
                "task_code": "RP-RPC-01",
                "artifact_type": "陶瓷器",
                "length_mm": 220.0,
                "width_mm": 160.0,
                "height_mm": 90.0,
                "weight_g": 45000.0,
                "packaging_level": "grade_1",
                "status": "finalized",
                "is_locked": True,
                "box_design_json": json.dumps(box, ensure_ascii=False),
                "unit_outer_length_mm": 310.0,
                "unit_outer_width_mm": 240.0,
                "unit_outer_height_mm": 160.0,
                "unit_inner_length_mm": 290.0,
                "unit_inner_width_mm": 220.0,
                "unit_inner_height_mm": 140.0,
                "box_type": "wooden_crate",
                "label_orientation": "no_invert",
                "label_fragile": True,
            }
            export_rppack(
                output_path=str(rppack_path),
                task=task_dict,
                design_params={"name": "RP-RPC-01 宋代官窑青瓷瓶", "offset_mm": 5.0, "tolerance_mm": 0.5},
            )
            unpacked = unpack_rppack(str(rppack_path), str(tmp_dir / "unpacked"))
            self.assertEqual(unpacked["task"]["unit_outer_length_mm"], 310.0)
            self.assertEqual(unpacked["task"]["box_type"], "wooden_crate")
            self.assertEqual(unpacked["task"]["label_orientation"], "no_invert")
            self.assertTrue(unpacked["task"]["box_design_json"])

            # Verify embedded Job Sheet PDF inside .rppack includes box outer dimensions
            with zipfile.ZipFile(rppack_path, "r") as zf:
                pdf_member = unpacked["manifest"]["contents"]["job_sheet_pdf"]
                pdf_text = extract_pdf_embedded_text(zf.read(pdf_member))
                self.assertIn("310.0 × 240.0 × 160.0 mm", pdf_text)

            # Verify outsource ZIP includes box design in BOM JSON & CSV
            zip_path = tmp_dir / "outsource_box.zip"
            out_res = export_outsource_package(
                output_path=str(zip_path),
                task_code="RP-RPC-01",
                project_name="宋代官窑青瓷瓶",
                contour_summary={
                    "base_contour": {
                        "bbox_mm": {"width_mm": 220.0, "height_mm": 160.0},
                        "polyline_mm": [[0.0, 0.0], [220.0, 0.0], [220.0, 160.0], [0.0, 160.0]],
                    }
                },
                box_design=box,
            )
            self.assertTrue(zip_path.is_file())
            with zipfile.ZipFile(zip_path, "r") as zf:
                json_entry = [n for n in out_res["bom_files"] if n.endswith(".json")][0]
                bom_json = json.loads(zf.read(json_entry).decode("utf-8"))
                self.assertEqual(bom_json["box_design"]["outer_mm"]["length_mm"], 310.0)


if __name__ == "__main__":
    unittest.main()
