"""Hand-checkable tests for the material-saving rules engine (all lengths in mm)."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

from packstudio_sidecar.job_sheet import generate_job_sheet_pdf
from packstudio_sidecar.nesting import export_nested_sheet_dxf, nest_layers_on_sheets
from packstudio_sidecar.rules_engine import (
    build_cutting_hints,
    check_design_rationality,
    compare_material_schemes,
    detect_remnant_rectangles,
    plan_nesting_with_remnants,
)


def _rect(width: float, height: float, x: float = 0.0, y: float = 0.0) -> list[list[float]]:
    return [
        [x, y],
        [x + width, y],
        [x + width, y + height],
        [x, y + height],
    ]


class MaterialSchemeComparisonTests(unittest.TestCase):
    def test_two_thickness_stacks_match_hand_arithmetic(self) -> None:
        """60 mm artifact on a 120×80 sheet.

        A 100×50 rectangle with 5 mm gap fits one per sheet:
        - 30 mm → ceil(60/30) = 2 layers → 30+30 → 2 sheets
        - 20 mm → ceil(60/20) = 3 layers → 20+20+20 → 3 sheets
        Sheet area = 120 × 80 = 9600 mm²
        Consumable = sheet_count × 9600
        Cost at 100 元/㎡ = consumable / 1e6 × 100
        Contour area = layer_count × 5000
        Utilization = contour / consumable
        """
        result = compare_material_schemes(
            cut_polyline_mm=_rect(100, 50),
            artifact_height_mm=60,
            thickness_specs_mm=[30, 20],
            current_thickness_mm=30,
            sheet_length_mm=120,
            sheet_width_mm=80,
            margin_mm=0,
            part_gap_mm=5,
            kerf_mm=0,
            unit_price_cny_m2=100,
            sheet_specs_mm=[],
            current_rotation_mode="fixed",
            current_rotation_deg=0,
        )
        self.assertGreaterEqual(len(result["thickness_stacks"]), 2)
        self.assertIn("30+30", result["thickness_stacks"])
        self.assertIn("20+20+20", result["thickness_stacks"])
        self.assertFalse(result["mutates_drawing"])

        by_stack = {
            (item["stack_label"], item["rotation_label"]): item
            for item in result["schemes"]
            if item["sheet_length_mm"] == 120
        }
        thick = by_stack[("30+30", "0°")]
        thin = by_stack[("20+20+20", "0°")]

        self.assertEqual(thick["layer_count"], 2)
        self.assertEqual(thick["sheet_count"], 2)
        self.assertEqual(thick["consumable_area_mm2"], 19200)
        self.assertEqual(thick["contour_area_mm2"], 10000)
        self.assertAlmostEqual(thick["material_cost_cny"], 1.92, places=2)
        self.assertAlmostEqual(thick["utilization_pct"], round(10000 / 19200 * 100, 2), places=2)
        self.assertTrue(thick["feasible"])
        self.assertTrue(thick["is_current"])

        self.assertEqual(thin["layer_count"], 3)
        self.assertEqual(thin["sheet_count"], 3)
        self.assertEqual(thin["consumable_area_mm2"], 28800)
        self.assertEqual(thin["contour_area_mm2"], 15000)
        self.assertAlmostEqual(thin["material_cost_cny"], 2.88, places=2)
        self.assertAlmostEqual(thin["utilization_pct"], round(15000 / 28800 * 100, 2), places=2)

        self.assertEqual(result["recommended_scheme_id"], thick["scheme_id"])
        self.assertIn("30+30", result["recommendation_reason"])
        self.assertIn("1.92", result["recommendation_reason"])
        turned = by_stack[("30+30", "90°")]
        self.assertFalse(turned["feasible"])


class RemnantReuseTests(unittest.TestCase):
    def test_registerable_offcut_is_consumed_by_the_next_nest(self) -> None:
        """Sheet 1000×800, one part occupying [0,300]×[0,200].

        Largest free rectangle is the top strip 1000×600 (y=200).
        The non-overlapping remainder to its lower right is 700×200.
        """
        nesting = {
            "sheets": [
                {
                    "sheet_index": 1,
                    "sheet_length_mm": 1000,
                    "sheet_width_mm": 800,
                    "parts": [
                        {
                            "layer_code": "L1",
                            "bbox_mm": {
                                "min_x_mm": 0,
                                "min_y_mm": 0,
                                "max_x_mm": 300,
                                "max_y_mm": 200,
                            },
                        }
                    ],
                }
            ]
        }
        found = detect_remnant_rectangles(
            nesting,
            remnant_min_mm=200,
            material_id=3,
            material_name="EPE-DEFAULT",
            thickness_mm=30,
            source_batch_code="B-1",
            source_task_id=9,
        )
        self.assertGreaterEqual(found["count"], 1)
        top = found["remnants"][0]
        self.assertEqual(top["length_mm"], 1000)
        self.assertEqual(top["width_mm"], 600)
        self.assertEqual(top["origin_y_mm"], 200)
        self.assertEqual(top["thickness_mm"], 30)
        self.assertEqual(top["source_batch_code"], "B-1")
        second = next(item for item in found["remnants"] if item["length_mm"] == 700)
        self.assertEqual(second["width_mm"], 200)

        inventory = [
            {
                "id": 7,
                "status": "available",
                "material_id": 3,
                "thickness_mm": 30,
                "length_mm": top["length_mm"],
                "width_mm": top["width_mm"],
            }
        ]
        layers = [
            {
                "layer_index": 1,
                "layer_code": "L1",
                "thickness_mm": 30,
                "offset_mm": 0,
                "scale_ratio": 1,
                "z_start_mm": 0,
                "z_end_mm": 30,
                "polyline_mm": _rect(100, 80),
                "support_blocks": [],
            }
        ]
        planned = plan_nesting_with_remnants(
            layers=layers,
            remnants=inventory,
            sheet_length_mm=2000,
            sheet_width_mm=1200,
            margin_mm=0,
            part_gap_mm=0,
            kerf_mm=0,
            allow_rotation=False,
            forced_rotation_deg=0,
            required_thickness_mm=30,
            material_id=3,
        )
        self.assertEqual(planned["used_remnant_ids"], [7])
        self.assertEqual(planned["sheet_count"], 1)
        self.assertEqual(planned["sheets"][0]["source_kind"], "remnant")
        self.assertEqual(planned["sheets"][0]["sheet_length_mm"], 1000)
        self.assertEqual(planned["sheets"][0]["sheet_width_mm"], 600)
        self.assertEqual(planned["total_sheet_area_mm2"], 600000)
        self.assertFalse(planned["mutates_drawing"])

        too_small = plan_nesting_with_remnants(
            layers=layers,
            remnants=[{**inventory[0], "length_mm": 30, "width_mm": 30}],
            sheet_length_mm=2000,
            sheet_width_mm=1200,
            margin_mm=0,
            part_gap_mm=0,
            kerf_mm=0,
            allow_rotation=False,
            forced_rotation_deg=0,
            required_thickness_mm=30,
            material_id=3,
        )
        self.assertEqual(too_small["used_remnant_ids"], [])
        self.assertEqual(too_small["sheets"][0]["source_kind"], "new")
        self.assertEqual(too_small["sheets"][0]["sheet_length_mm"], 2000)


class CuttingHintTests(unittest.TestCase):
    def test_order_common_edge_and_oversize_marks(self) -> None:
        nesting = {
            "kerf_mm": 1.0,
            "sheets": [
                {
                    "sheet_index": 1,
                    "sheet_length_mm": 400,
                    "sheet_width_mm": 200,
                    "parts": [
                        {
                            "layer_code": "L1",
                            "area_mm2": 5000,
                            "placed_width_mm": 100,
                            "placed_height_mm": 50,
                            "placed_polyline_mm": _rect(100, 50, 0, 0),
                            "placed_support_blocks": [
                                {
                                    "label": "S1",
                                    "width_mm": 10,
                                    "height_mm": 8,
                                }
                            ],
                        },
                        {
                            "layer_code": "L2",
                            "area_mm2": 2000,
                            "placed_width_mm": 40,
                            "placed_height_mm": 50,
                            "placed_polyline_mm": _rect(40, 50, 100.4, 0),
                            "placed_support_blocks": [],
                        },
                    ],
                }
            ],
            "unplaced_layers": [
                {
                    "layer_code": "L9",
                    "width_mm": 3000,
                    "height_mm": 400,
                    "reason": "超出",
                }
            ],
        }
        hints = build_cutting_hints(
            nesting,
            kerf_mm=1.0,
            bed_length_mm=2500,
            bed_width_mm=1600,
            common_edge_gap_mm=1.0,
        )
        kinds = [item["kind"] for item in hints["orders"]]
        self.assertEqual(kinds[0], "inner")
        self.assertLess(
            hints["orders"][0]["sequence"],
            next(item["sequence"] for item in hints["orders"] if item["kind"] == "outer"),
        )
        outer = [item for item in hints["orders"] if item["kind"] == "outer"]
        self.assertEqual([item["part_code"] for item in outer], ["L2", "L1"])
        self.assertTrue(hints["common_edges"])
        self.assertLess(hints["common_edges"][0]["gap_mm"], 1.0)
        self.assertTrue(any(item["part_code"] == "L9" for item in hints["oversize"]))
        self.assertTrue(any("CUT-ORDER" in line for line in hints["summary_lines"]))
        self.assertTrue(any("COMMON-EDGE" in line for line in hints["summary_lines"]))
        self.assertTrue(any("OVERSIZE-SPLICE" in line for line in hints["summary_lines"]))

    def test_nested_dxf_and_job_sheet_carry_the_hint_text(self) -> None:
        layers = [
            {
                "layer_index": 1,
                "layer_code": "L1",
                "thickness_mm": 30,
                "offset_mm": 5,
                "scale_ratio": 1,
                "z_start_mm": 0,
                "z_end_mm": 30,
                "polyline_mm": _rect(80, 40),
                "support_blocks": [],
            }
        ]
        nested = nest_layers_on_sheets(
            layers,
            sheet_length_mm=300,
            sheet_width_mm=200,
            margin_mm=5,
            part_gap_mm=5,
            kerf_mm=0.5,
            allow_rotation=False,
            forced_rotation_deg=0,
        )
        with tempfile.TemporaryDirectory() as tmp:
            dxf_path = Path(tmp) / "nest.dxf"
            export_nested_sheet_dxf(
                output_path=str(dxf_path),
                nesting_result=nested,
                project_name="规则试算",
                task_code="PS-RULE",
                material_name="EPE-DEFAULT",
                material_status="draft",
                equipment_name="振动刀-默认",
                bed_length_mm=2500,
                bed_width_mm=1600,
            )
            dxf_text = dxf_path.read_text(encoding="utf-8", errors="ignore")
            self.assertIn("CUT-ORDER", dxf_text)
            self.assertIn("COMMON-EDGE", dxf_text)
            self.assertIn("OVERSIZE-SPLICE", dxf_text)

            pdf_path = Path(tmp) / "job.pdf"
            pdf = generate_job_sheet_pdf(
                output_path=str(pdf_path),
                task_code="PS-RULE",
                project_name="规则试算",
                nesting_result=nested,
                equipment={"name": "振动刀-默认", "kerf_mm": 0.5, "bed_length_mm": 2500, "bed_width_mm": 1600},
                offset_mm=5,
                generated_at="2026-12-14 12:00",
            )
            self.assertEqual(pdf["page_count"], 1)
            self.assertIn("CUT-ORDER", pdf["cutting_hint_summary"])


class RationalityCheckTests(unittest.TestCase):
    def test_one_millimetre_gap_is_a_blocking_red_item(self) -> None:
        report = check_design_rationality(
            {
                "offset_mm": 1.0,
                "gaps": [{"label": "外扩间隙", "gap_mm": 1.0}],
                "artifact_height_mm": 60,
                "total_liner_height_mm": 60,
                "material_name": "EPE-A",
                "material_status": "active",
                "kerf_mm": 0.2,
                "contours": [{"label": "L1", "polyline_mm": _rect(100, 50), "support_blocks": []}],
            }
        )
        self.assertTrue(report["blocks_finalize"])
        self.assertFalse(report["requires_acknowledgement"])
        red = [item for item in report["items"] if item["severity"] == "red"]
        self.assertTrue(any(item["code"] == "gap_too_small" for item in red))
        self.assertLess(red[0]["measured_mm"], 2.0)

    def test_yellow_gap_self_intersection_feature_and_support(self) -> None:
        wide = check_design_rationality(
            {
                "gaps": [{"label": "外扩间隙", "gap_mm": 20}],
                "artifact_height_mm": 60,
                "total_liner_height_mm": 90,
                "material_status": "draft",
                "material_name": "EPE-DEFAULT",
                "kerf_mm": 2,
                "contours": [
                    {
                        "label": "基准轮廓",
                        "polyline_mm": [[0, 0], [10, 10], [0, 10], [10, 0]],
                        "support_blocks": [],
                    },
                    {
                        "label": "L1",
                        "polyline_mm": _rect(10, 1),
                        "support_blocks": [
                            {
                                "shape": "rect",
                                "center_x_mm": 200,
                                "center_y_mm": 200,
                                "width_mm": 10,
                                "height_mm": 8,
                                "label": "S1",
                            }
                        ],
                    },
                ],
            }
        )
        codes = {item["code"] for item in wide["items"]}
        self.assertIn("gap_too_large", codes)
        self.assertIn("layer_height_mismatch", codes)
        self.assertIn("material_not_finalized", codes)
        self.assertIn("contour_self_intersection", codes)
        self.assertIn("feature_narrower_than_kerf", codes)
        self.assertIn("support_outside_contour", codes)
        self.assertTrue(wide["blocks_finalize"])
        yellow = [item for item in wide["items"] if item["severity"] == "yellow"]
        self.assertTrue(yellow)
        self.assertTrue(any(item["severity"] == "red" for item in wide["items"]))

    def test_short_stack_is_red_and_exact_stack_is_clean(self) -> None:
        short = check_design_rationality(
            {
                "gaps": [{"label": "外扩间隙", "gap_mm": 5}],
                "artifact_height_mm": 60,
                "total_liner_height_mm": 30,
                "material_status": "active",
                "material_name": "EPE-A",
                "kerf_mm": 0.2,
                "contours": [{"label": "L1", "polyline_mm": _rect(80, 40)}],
            }
        )
        mismatch = next(item for item in short["items"] if item["code"] == "layer_height_mismatch")
        self.assertEqual(mismatch["severity"], "red")

        clean = check_design_rationality(
            {
                "gaps": [{"label": "外扩间隙", "gap_mm": 5}],
                "artifact_height_mm": 60,
                "total_liner_height_mm": 60,
                "material_status": "active",
                "material_name": "EPE-A",
                "kerf_mm": 0.2,
                "contours": [{"label": "L1", "polyline_mm": _rect(80, 40)}],
            }
        )
        self.assertEqual(clean["items"], [])
        self.assertFalse(clean["blocks_finalize"])
        self.assertFalse(math.isnan(clean["red_count"]))

    def test_scan_slicing_warnings_emit_yellow_cards_and_ignore_legacy_policy_note(self) -> None:
        base = {
            "gaps": [{"label": "外扩间隙", "gap_mm": 5}],
            "artifact_height_mm": 90,
            "total_liner_height_mm": 90,
            "material_status": "active",
            "material_name": "EPE-A",
            "kerf_mm": 0.2,
            "contours": [{"label": "L1", "polyline_mm": _rect(80, 40)}],
        }
        flagged = check_design_rationality(
            {
                **base,
                "slicing_warnings": {
                    "empty_fallback_layers": [2],
                    "empty_fallback_sources": {"L2": "L1"},
                    "empty_fallback_warning": True,
                    "multi_component_layers": [3],
                    "multi_component_warning": True,
                    "minor_component_layers": [1],
                    "dropped_minor_component_total": 2,
                },
            }
        )
        self.assertFalse(flagged["blocks_finalize"])
        self.assertTrue(flagged["requires_acknowledgement"])
        self.assertEqual(flagged["red_count"], 0)
        self.assertEqual(flagged["yellow_count"], 2)
        by_code = {item["code"]: item for item in flagged["items"]}
        self.assertIn("scan_slice_empty_fallback", by_code)
        self.assertEqual(by_code["scan_slice_empty_fallback"]["severity"], "yellow")
        self.assertIn("L2（沿用 L1）", by_code["scan_slice_empty_fallback"]["message"])
        self.assertIn("scan_slice_multi_component_hull", by_code)
        self.assertEqual(by_code["scan_slice_multi_component_hull"]["severity"], "yellow")
        self.assertIn("二维凸包外包合并", by_code["scan_slice_multi_component_hull"]["message"])
        self.assertIn("可能放大凹陷处空隙", by_code["scan_slice_multi_component_hull"]["message"])

        # Legacy plan containing ONLY the old unconditional L307 policy sentence must NOT trigger yellow.
        legacy_clean = check_design_rationality(
            {
                **base,
                "layer_plan": {
                    "multi_component_layers": [],
                    "multi_component_warning": False,
                    "warnings": [
                        "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。"
                    ],
                    "layers": [
                        {"layer_index": 1, "layer_code": "L1", "is_multi_component": False, "warning": None}
                    ],
                },
            }
        )
        self.assertEqual(legacy_clean["items"], [])
        self.assertEqual(legacy_clean["yellow_count"], 0)

        # Minor-island-only diagnostics must NOT trigger major convex-hull merge yellow card.
        minor_only = check_design_rationality(
            {
                **base,
                "slicing_warnings": {
                    "empty_fallback_layers": [],
                    "empty_fallback_warning": False,
                    "multi_component_layers": [],
                    "multi_component_warning": False,
                    "minor_component_layers": [1],
                    "dropped_minor_component_total": 2,
                },
            }
        )
        self.assertEqual(minor_only["items"], [])
        self.assertEqual(minor_only["yellow_count"], 0)


if __name__ == "__main__":
    unittest.main()
