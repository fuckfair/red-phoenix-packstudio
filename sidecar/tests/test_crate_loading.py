"""Unit & acceptance tests for PackStudio Slice 10: Outer Crate 3D Loading & Work Order PDF."""

from __future__ import annotations

import io
import re
import tempfile
import unittest
import zlib
from pathlib import Path

from fontTools.ttLib import TTFont

from packstudio_sidecar.crate_loading import solve_crate_loading
from packstudio_sidecar.loading_pdf import generate_loading_work_order_pdf
from packstudio_sidecar.pdf_fonts import extract_pdf_embedded_text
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


class CrateLoadingAndPdfTest(unittest.TestCase):
    def _sample_six_items(self) -> list[dict]:
        return [
            {
                "item_uid": "U1",
                "source_type": "task",
                "task_id": 101,
                "task_code": "RP-2026-001",
                "label_name": "青花龙纹梅瓶",
                "length_mm": 420.0,
                "width_mm": 320.0,
                "height_mm": 280.0,
                "weight_g": 28000.0,  # explicit g -> 28.0 kg conversion
                "orientation_rule": "this_way_up",
                "stackable": True,
                "fragility_level": "normal",
            },
            {
                "item_uid": "U2",
                "source_type": "task",
                "task_id": 102,
                "task_code": "RP-2026-002",
                "label_name": "商代青铜鼎",
                "length_mm": 420.0,
                "width_mm": 320.0,
                "height_mm": 280.0,
                "weight_kg": 32.0,
                "orientation_rule": "no_invert",
                "stackable": True,
                "fragility_level": "low",
            },
            {
                "item_uid": "U3",
                "source_type": "task",
                "task_id": 103,
                "task_code": "RP-2026-003",
                "label_name": "唐三彩骏马",
                "length_mm": 420.0,
                "width_mm": 310.0,
                "height_mm": 280.0,
                "weight_kg": 24.0,
                "orientation_rule": "this_way_up",
                "stackable": True,
                "fragility_level": "normal",
            },
            {
                "item_uid": "U4",
                "source_type": "task",
                "task_id": 104,
                "task_code": "RP-2026-004",
                "label_name": "汉代白玉璧",
                "length_mm": 380.0,
                "width_mm": 300.0,
                "height_mm": 220.0,
                "weight_kg": 14.0,
                "orientation_rule": "any",
                "stackable": True,
                "fragility_level": "normal",
            },
            {
                "item_uid": "U5",
                "source_type": "task",
                "task_id": 105,
                "task_code": "RP-2026-005",
                "label_name": "明代漆木盒",
                "length_mm": 360.0,
                "width_mm": 290.0,
                "height_mm": 240.0,
                "weight_kg": 12.0,
                "orientation_rule": "this_way_up",
                "stackable": False,
                "fragility_level": "high",
            },
            {
                "item_uid": "U6",
                "source_type": "manual",
                "task_id": None,
                "task_code": "MANUAL-01",
                "label_name": "展具温湿配件箱",
                "length_mm": 300.0,
                "width_mm": 260.0,
                "height_mm": 200.0,
                "weight_kg": 9.5,
                "orientation_rule": "any",
                "stackable": True,
                "fragility_level": "low",
            },
        ]

    def test_acceptance_six_items_single_crate_no_overlap_orientation_and_centered_cog(self) -> None:
        """Acceptance #1: 6 different-sized units pack into 1 crate with zero overlap,
        all orientation & stacking constraints satisfied, and CoG near crate center.
        """
        crates = [
            {
                "crate_id": 1,
                "name": "标准木箱-中型",
                "crate_type": "wooden_crate",
                "inner_length_mm": 900.0,
                "inner_width_mm": 680.0,
                "inner_height_mm": 660.0,
                "max_payload_kg": 200.0,
                "tare_weight_kg": 32.0,
                "quantity": 1,
            }
        ]
        items = self._sample_six_items()
        res = solve_crate_loading(crates, items, gap_mm=20.0)

        self.assertEqual(res["unit"], "mm")
        self.assertEqual(res["weight_unit"], "kg")
        self.assertIn("1000", res["weight_conversion_note"])
        self.assertTrue(res["summary"]["all_placed"])
        self.assertEqual(res["summary"]["total_item_count"], 6)
        self.assertEqual(res["summary"]["placed_item_count"], 6)
        self.assertEqual(res["summary"]["unplaced_item_count"], 0)
        self.assertEqual(res["summary"]["used_crate_count"], 1)
        self.assertAlmostEqual(res["summary"]["total_placed_weight_kg"], 119.5, places=2)

        # Hard constraint verification
        ver = res["verification"]
        self.assertTrue(ver["passed"])
        self.assertTrue(ver["no_silent_drop_ok"])
        self.assertEqual(ver["total_overlap_pairs"], 0)
        self.assertEqual(ver["total_orientation_violations"], 0)
        self.assertEqual(ver["total_stacking_violations"], 0)
        self.assertEqual(ver["total_heavy_bottom_violations"], 0)
        self.assertTrue(ver["all_weights_within_limit"])

        crate_plan = res["crates"][0]
        self.assertGreaterEqual(crate_plan["layer_count"], 2)
        self.assertTrue(crate_plan["verification"]["passed"])
        self.assertGreaterEqual(crate_plan["verification"]["min_clearance_mm"], 19.95)

        # Verify orientation rules individually on every placed box
        for p in crate_plan["placements"]:
            if p["orientation_rule"] in ("this_way_up", "no_invert"):
                self.assertTrue(p["is_upright"])
                self.assertFalse(p["is_inverted"])
                self.assertAlmostEqual(p["placed_height_mm"], p["orig_height_mm"], places=2)
            if p["item_uid"] == "U1":
                self.assertAlmostEqual(p["weight_kg"], 28.0, places=3)
                self.assertAlmostEqual(p["weight_source_g"], 28000.0, places=1)

        # Center of gravity near geometric center (within 10% of half-span on both X & Y)
        cog = crate_plan["center_of_gravity"]
        self.assertLessEqual(abs(cog["offset_x_pct"]), 10.0)
        self.assertLessEqual(abs(cog["offset_y_pct"]), 10.0)
        self.assertEqual(cog["balance_rating"], "balanced")

        # Filler volume accounting invariant
        filler = crate_plan["filler_materials"]
        self.assertAlmostEqual(
            filler["items_volume_mm3"] + filler["total_void_volume_mm3"],
            filler["crate_inner_volume_mm3"],
            places=1,
        )
        self.assertEqual(len(filler["materials"]), 3)

    def test_acceptance_oversize_item_reported_explicitly_never_silent(self) -> None:
        """Acceptance #2: Deliberately add an oversized item -> explicitly reported as unplaced
        with clear reason & larger-crate recommendation, never silently dropped.
        """
        crates = [
            {
                "crate_id": 1,
                "name": "标准木箱-大型",
                "crate_type": "wooden_crate",
                "inner_length_mm": 1200.0,
                "inner_width_mm": 800.0,
                "inner_height_mm": 800.0,
                "max_payload_kg": 300.0,
                "tare_weight_kg": 45.0,
                "quantity": 1,
            }
        ]
        items = self._sample_six_items() + [
            {
                "item_uid": "U_OVERSIZE",
                "source_type": "manual",
                "task_id": None,
                "task_code": "BIG-999",
                "label_name": "超大石碑造像",
                "length_mm": 1450.0,
                "width_mm": 900.0,
                "height_mm": 850.0,
                "weight_kg": 60.0,
                "orientation_rule": "this_way_up",
                "stackable": False,
                "fragility_level": "high",
            }
        ]
        res = solve_crate_loading(crates, items, gap_mm=20.0)

        self.assertFalse(res["summary"]["all_placed"])
        self.assertEqual(res["summary"]["total_item_count"], 7)
        self.assertEqual(res["summary"]["placed_item_count"], 6)
        self.assertEqual(res["summary"]["unplaced_item_count"], 1)
        self.assertTrue(res["verification"]["no_silent_drop_ok"])
        self.assertTrue(res["verification"]["all_crates_valid"])

        self.assertEqual(len(res["unplaced_items"]), 1)
        u = res["unplaced_items"][0]
        self.assertEqual(u["task_code"], "BIG-999")
        self.assertEqual(u["reason_code"], "OVERSIZE_DIMENSIONS")
        self.assertIn("1450", u["reason"])
        self.assertIn("更大外箱", u["suggestion"])
        self.assertTrue(any("BIG-999" in rec for rec in res["recommendations"]))

    def test_hard_constraints_non_stackable_heavy_bottom_and_multi_crate_priority(self) -> None:
        """Verify non-stackable protection, payload limit, and optimization order (fewer crates > higher utilization)."""
        # Two crates available: 1 medium + 1 large; 2 items fit in 1 medium -> should pick ONLY 1 medium crate (higher utilization)
        crates = [
            {
                "crate_id": 1,
                "name": "大箱",
                "crate_type": "wooden_crate",
                "inner_length_mm": 1200.0,
                "inner_width_mm": 800.0,
                "inner_height_mm": 800.0,
                "max_payload_kg": 300.0,
                "quantity": 1,
            },
            {
                "crate_id": 2,
                "name": "中箱",
                "crate_type": "flight_case",
                "inner_length_mm": 800.0,
                "inner_width_mm": 500.0,
                "inner_height_mm": 500.0,
                "max_payload_kg": 100.0,
                "quantity": 1,
            },
        ]
        items = [
            {
                "item_uid": "A",
                "source_type": "manual",
                "task_code": "T-A",
                "label_name": "不可压重件",
                "length_mm": 360.0,
                "width_mm": 400.0,
                "height_mm": 220.0,
                "weight_kg": 30.0,
                "orientation_rule": "this_way_up",
                "stackable": False,
                "fragility_level": "high",
            },
            {
                "item_uid": "B",
                "source_type": "manual",
                "task_code": "T-B",
                "label_name": "常规轻件",
                "length_mm": 360.0,
                "width_mm": 400.0,
                "height_mm": 220.0,
                "weight_kg": 15.0,
                "orientation_rule": "this_way_up",
                "stackable": True,
                "fragility_level": "low",
            },
        ]
        res = solve_crate_loading(crates, items, gap_mm=20.0)
        self.assertTrue(res["summary"]["all_placed"])
        self.assertEqual(res["summary"]["used_crate_count"], 1)
        # Should pick the tighter 中箱 for higher utilization
        self.assertEqual(res["crates"][0]["name"], "中箱")
        self.assertTrue(res["verification"]["passed"])

        # Now test payload overflow splits cleanly across 2 crates instead of overloading 1 crate
        heavy_items = [
            {
                "item_uid": f"H{i}",
                "source_type": "manual",
                "task_code": f"HV-{i}",
                "label_name": f"石雕-{i}",
                "length_mm": 400.0,
                "width_mm": 350.0,
                "height_mm": 300.0,
                "weight_kg": 65.0,
                "orientation_rule": "this_way_up",
                "stackable": True,
                "fragility_level": "normal",
            }
            for i in range(1, 3)
        ]
        two_flight_cases = [
            {
                "crate_id": 3,
                "name": "航空箱-100kg",
                "crate_type": "flight_case",
                "inner_length_mm": 1000.0,
                "inner_width_mm": 700.0,
                "inner_height_mm": 650.0,
                "max_payload_kg": 100.0,
                "quantity": 2,
            }
        ]
        res_split = solve_crate_loading(two_flight_cases, heavy_items, gap_mm=20.0)
        self.assertTrue(res_split["summary"]["all_placed"])
        self.assertEqual(res_split["summary"]["used_crate_count"], 2)
        for c in res_split["crates"]:
            self.assertLessEqual(c["total_weight_kg"], 100.0)
            self.assertTrue(c["verification"]["passed"])

    def test_acceptance_work_order_pdf_embedded_cjk_and_complete_checklist(self) -> None:
        """Acceptance #3: Loading Work Order PDF has embedded TrueType CJK font,
        complete Chinese text, layer floor plans, full checklist, orientation/fragile marks,
        weight/CoG summary, and field verification notice.
        """
        crates = [
            {
                "crate_id": 1,
                "name": "标准木箱-中型",
                "crate_type": "wooden_crate",
                "inner_length_mm": 900.0,
                "inner_width_mm": 680.0,
                "inner_height_mm": 660.0,
                "max_payload_kg": 200.0,
                "tare_weight_kg": 32.0,
                "quantity": 1,
            }
        ]
        loading_res = solve_crate_loading(crates, self._sample_six_items(), gap_mm=20.0)

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / "loading_work_order.pdf"
            meta = {
                "plan_code": "LP-20261214-001",
                "plan_name": "冬季外展专车装载单",
                "shipment_no": "SF-ART-20261214",
                "created_by": "王工",
                "notes": "需恒温气垫车运输，装箱前逐件复核。",
            }
            pdf_res = generate_loading_work_order_pdf(
                output_path=str(pdf_path),
                plan_meta=meta,
                loading_result=loading_res,
                generated_at="2026-12-14 17:30",
            )
            self.assertTrue(pdf_path.is_file())
            self.assertEqual(pdf_res["checklist_item_count"], 6)
            self.assertGreaterEqual(pdf_res["layer_count"], 2)
            self.assertLessEqual(pdf_res["max_overflow_mm"], 0.6)
            self.assertTrue(len(pdf_res["embedded_fonts"]) >= 1)

            pdf_bytes = pdf_path.read_bytes()
            self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))

            # Embedded TrueType font subset parseable via fontTools
            ttf_streams = _extract_embedded_ttf_streams(pdf_bytes)
            self.assertGreaterEqual(len(ttf_streams), 1)
            tt = TTFont(io.BytesIO(ttf_streams[0]))
            self.assertIn("glyf", tt)
            tt.close()

            # Complete Chinese text extraction via /ToUnicode CMap
            extracted = extract_pdf_embedded_text(pdf_bytes)
            for must_have in (
                "外箱装载作业单",
                "冬季外展专车装载单",
                "LP-20261214-001",
                "SF-ART-20261214",
                "不替代现场判断",
                "装箱前请务必逐件复核",
                "标准木箱-中型",
                "逐件装箱勾选清单",
                "RP-2026-001",
                "青花龙纹梅瓶",
                "RP-2026-002",
                "RP-2026-003",
                "RP-2026-004",
                "RP-2026-005",
                "MANUAL-01",
                "此面朝上",
                "严禁倒置",
                "禁压",
                "极易碎",
                "填充缓冲材料估算清单",
                "装箱执行人",
                "现场复核人",
            ):
                self.assertIn(must_have, extracted, f"Missing '{must_have}' in extracted PDF text")

    def test_rpc_handlers_solve_and_pdf(self) -> None:
        """Verify stdio JSON-RPC methods ``solve_crate_loading`` and ``generate_loading_work_order_pdf``."""
        crates = [
            {
                "name": "航空减震箱-标准",
                "crate_type": "flight_case",
                "inner_length_mm": 1100.0,
                "inner_width_mm": 750.0,
                "inner_height_mm": 700.0,
                "max_payload_kg": 150.0,
                "quantity": 1,
            }
        ]
        resp, should_exit = handle_request(
            {
                "id": 91,
                "method": "solve_crate_loading",
                "params": {
                    "crates": crates,
                    "items": self._sample_six_items(),
                    "gap_mm": 20.0,
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"], resp)
        self.assertEqual(resp["result"]["summary"]["placed_item_count"], 6)

        with tempfile.TemporaryDirectory() as tmp:
            out_pdf = Path(tmp) / "rpc_work_order.pdf"
            resp2, _ = handle_request(
                {
                    "id": 92,
                    "method": "generate_loading_work_order_pdf",
                    "params": {
                        "output_path": str(out_pdf),
                        "plan_meta": {"plan_code": "LP-RPC-001", "plan_name": "RPC验收单"},
                        "loading_result": resp["result"],
                    },
                }
            )
            self.assertTrue(resp2["ok"], resp2)
            self.assertTrue(out_pdf.is_file())
            self.assertEqual(resp2["result"]["checklist_item_count"], 6)


if __name__ == "__main__":
    unittest.main()
