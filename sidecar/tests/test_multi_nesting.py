from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import ezdxf
import numpy as np

from packstudio_sidecar.job_sheet import generate_job_sheet_pdf
from packstudio_sidecar.multi_nesting import (
    export_multi_task_nested_dxf,
    nest_multi_task_layers,
)
from packstudio_sidecar.nesting import polygons_overlap_and_distance_mm
from packstudio_sidecar.server import handle_request


def _rect_poly(w_mm: float, h_mm: float) -> list[list[float]]:
    return [
        [0.0, 0.0],
        [w_mm, 0.0],
        [w_mm, h_mm],
        [0.0, h_mm],
    ]


def _make_layers(w_mm: float, h_mm: float, count: int, thickness_mm: float = 30.0) -> list[dict]:
    layers = []
    for idx in range(1, count + 1):
        layers.append(
            {
                "layer_index": idx,
                "layer_code": f"L{idx}",
                "thickness_mm": thickness_mm,
                "offset_mm": 2.0,
                "scale_ratio": 1.0,
                "z_start_mm": (idx - 1) * thickness_mm,
                "z_end_mm": idx * thickness_mm,
                "polyline_mm": _rect_poly(w_mm, h_mm),
            }
        )
    return layers


class MultiTaskNestingTests(unittest.TestCase):
    def test_three_tasks_nesting_higher_utilization_exact_cost_and_clean_dxf(self) -> None:
        """Acceptance: 3 tasks same material & thickness -> 1 sheet vs 3 single sheets, exact hand-calc cost & DXF MARK."""
        mat_epe30 = {
            "id": 10,
            "name": "馆藏EPE-30",
            "grade": "EPE-30A",
            "status": "active",
            "unit_price_cny_m2": 60.0,
        }
        tasks = [
            {
                "task_id": 1,
                "task_code": "RP-2026-001",
                "artifact_name": "青铜爵",
                "version_no": 1,
                "status": "finalized",
                "sheet_thickness_mm": 30.0,
                "material": mat_epe30,
                "layers": _make_layers(300.0, 200.0, 2, 30.0),  # bbox sum = 120,000 mm²
            },
            {
                "task_id": 2,
                "task_code": "RP-2026-002",
                "artifact_name": "白釉碗",
                "version_no": 1,
                "status": "finalized",
                "sheet_thickness_mm": 30.0,
                "material": mat_epe30,
                "layers": _make_layers(200.0, 200.0, 2, 30.0),  # bbox sum = 80,000 mm²
            },
            {
                "task_id": 3,
                "task_code": "RP-2026-003",
                "artifact_name": "玉圭",
                "version_no": 1,
                "status": "designing",  # unfinalized!
                "sheet_thickness_mm": 30.0,
                "material": mat_epe30,
                "layers": _make_layers(400.0, 150.0, 2, 30.0),  # bbox sum = 120,000 mm²
            },
        ]

        res = nest_multi_task_layers(
            tasks=tasks,
            sheet_length_mm=1200.0,
            sheet_width_mm=1000.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
            kerf_mm=0.2,
            allow_rotation=True,
        )

        # 1. Grouping & Sheet saving
        self.assertEqual(res["group_count"], 1)
        self.assertEqual(res["total_sheet_count"], 1)
        self.assertEqual(res["comparison"]["single_task_total_sheets"], 3)
        self.assertEqual(res["comparison"]["sheets_saved"], 2)

        # 2. Utilization significantly higher than single-task (3x higher!)
        self.assertGreater(
            res["overall_utilization_pct"],
            res["comparison"]["single_task_overall_utilization_pct"] * 2.5,
        )
        self.assertTrue(res["collision_check"]["passed"])
        self.assertEqual(res["collision_check"]["overlap_pair_count"], 0)
        self.assertEqual(res["collision_check"]["out_of_bounds_count"], 0)

        # 3. Unfinalized task warning present
        self.assertTrue(res["has_unfinalized_tasks"])
        self.assertEqual(len(res["unfinalized_tasks"]), 1)
        self.assertEqual(res["unfinalized_tasks"][0]["task_code"], "RP-2026-003")
        self.assertTrue(any(w["code"] == "unfinalized_tasks_in_batch" for w in res["warnings"]))

        # 4. Exact hand-calculated consumable area & material cost allocation (material only, no labor)
        # Sheet area = 1200 * 1000 = 1,200,000 mm² = 1.2 m², total bbox = 320,000 mm²
        # T1: 120k/320k = 37.5% -> 450,000 mm² = 0.45 m² -> 0.45 * 60 = 27.00
        # T2: 80k/320k  = 25.0% -> 300,000 mm² = 0.30 m² -> 0.30 * 60 = 18.00
        # T3: 120k/320k = 37.5% -> 450,000 mm² = 0.45 m² -> 0.45 * 60 = 27.00
        alloc_by_code = {a["task_code"]: a for a in res["task_allocations"]}
        self.assertAlmostEqual(alloc_by_code["RP-2026-001"]["allocated_area_mm2"], 450000.0, places=2)
        self.assertAlmostEqual(alloc_by_code["RP-2026-001"]["allocated_area_m2"], 0.45, places=6)
        self.assertAlmostEqual(alloc_by_code["RP-2026-001"]["material_cost_cny"], 27.00, places=2)

        self.assertAlmostEqual(alloc_by_code["RP-2026-002"]["allocated_area_mm2"], 300000.0, places=2)
        self.assertAlmostEqual(alloc_by_code["RP-2026-002"]["allocated_area_m2"], 0.30, places=6)
        self.assertAlmostEqual(alloc_by_code["RP-2026-002"]["material_cost_cny"], 18.00, places=2)

        self.assertAlmostEqual(alloc_by_code["RP-2026-003"]["allocated_area_mm2"], 450000.0, places=2)
        self.assertAlmostEqual(alloc_by_code["RP-2026-003"]["allocated_area_m2"], 0.45, places=6)
        self.assertAlmostEqual(alloc_by_code["RP-2026-003"]["material_cost_cny"], 27.00, places=2)

        self.assertAlmostEqual(res["total_allocated_area_m2"], 1.2, places=6)
        self.assertAlmostEqual(res["total_material_cost_cny"], 72.0, places=2)

        # 5. Export DXF per sheet & verify CUT non-overlap and MARK task ownership
        with tempfile.TemporaryDirectory() as tmp:
            exp = export_multi_task_nested_dxf(
                output_dir=tmp,
                multi_nesting_result=res,
                batch_code="PB-20261214-001",
                equipment_name="振动刀-1号",
            )
            self.assertEqual(exp["sheet_count"], 1)
            dxf_path = Path(exp["output_files"][0])
            self.assertTrue(dxf_path.is_file())

            doc = ezdxf.readfile(str(dxf_path))
            self.assertEqual(doc.header["$INSUNITS"], 4)  # mm
            msp = doc.modelspace()

            cut_polys = []
            for ent in msp.query("LWPOLYLINE[layer=='CUT']"):
                self.assertTrue(ent.closed)
                pts = np.asarray([(p[0], p[1]) for p in ent.get_points()], dtype=np.float64)
                cut_polys.append(pts)
            self.assertEqual(len(cut_polys), 6)

            # Independent polygon-polygon overlap verification on exported DXF CUT contours
            for i in range(len(cut_polys)):
                for j in range(i + 1, len(cut_polys)):
                    overlaps, dist_mm = polygons_overlap_and_distance_mm(cut_polys[i], cut_polys[j])
                    self.assertFalse(overlaps, f"CUT contours {i} and {j} must not overlap")
                    self.assertGreaterEqual(dist_mm, 10.0)

            mark_texts = [ent.dxf.text for ent in msp.query("TEXT[layer=='MARK']")]
            joined_marks = "\n".join(mark_texts)
            for tc in ("RP-2026-001", "RP-2026-002", "RP-2026-003"):
                self.assertIn(f"{tc} L1", joined_marks)
                self.assertIn(f"{tc} L2", joined_marks)
            self.assertIn("未定稿", joined_marks)

    def test_grouping_enforces_same_material_and_same_thickness_only(self) -> None:
        """Different materials or different thicknesses MUST be placed on separate sheets."""
        mat_a = {"id": 1, "name": "EPE-A", "grade": "A", "status": "active", "unit_price_cny_m2": 50.0}
        mat_b = {"id": 2, "name": "EVA-B", "grade": "B", "status": "active", "unit_price_cny_m2": 90.0}

        tasks = [
            {
                "task_id": 11,
                "task_code": "T-A30",
                "artifact_name": "器物A30",
                "version_no": 1,
                "status": "finalized",
                "sheet_thickness_mm": 30.0,
                "material": mat_a,
                "layers": _make_layers(150.0, 150.0, 1, 30.0),
            },
            {
                "task_id": 12,
                "task_code": "T-A20",
                "artifact_name": "器物A20",
                "version_no": 1,
                "status": "finalized",
                "sheet_thickness_mm": 20.0,  # same material, different thickness
                "material": mat_a,
                "layers": _make_layers(150.0, 150.0, 1, 20.0),
            },
            {
                "task_id": 13,
                "task_code": "T-B30",
                "artifact_name": "器物B30",
                "version_no": 1,
                "status": "finalized",
                "sheet_thickness_mm": 30.0,  # different material, same thickness
                "material": mat_b,
                "layers": _make_layers(150.0, 150.0, 1, 30.0),
            },
        ]

        res = nest_multi_task_layers(
            tasks=tasks,
            sheet_length_mm=1200.0,
            sheet_width_mm=1000.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
        )
        self.assertEqual(res["group_count"], 3)
        self.assertEqual(res["total_sheet_count"], 3)
        self.assertFalse(res["has_unfinalized_tasks"])
        for grp in res["groups"]:
            self.assertEqual(grp["task_count"], 1)
            self.assertEqual(grp["sheet_count"], 1)

    def test_job_sheet_includes_material_cost_and_rpc_methods_work(self) -> None:
        mat = {"id": 1, "name": "EPE-30", "grade": "E30", "status": "active", "unit_price_cny_m2": 60.0}
        rpc_resp, should_exit = handle_request(
            {
                "id": 99,
                "method": "nest_multi_task_layers",
                "params": {
                    "tasks": [
                        {
                            "task_id": 1,
                            "task_code": "RPC-1",
                            "artifact_name": "测试件1",
                            "version_no": 1,
                            "status": "finalized",
                            "sheet_thickness_mm": 30.0,
                            "material": mat,
                            "layers": _make_layers(200.0, 200.0, 2, 30.0),
                        }
                    ],
                    "sheet_length_mm": 1000.0,
                    "sheet_width_mm": 1000.0,
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(rpc_resp["ok"])
        self.assertEqual(rpc_resp["result"]["total_sheet_count"], 1)
        self.assertAlmostEqual(rpc_resp["result"]["total_material_cost_cny"], 60.0, places=2)

        with tempfile.TemporaryDirectory() as tmp:
            pdf_out = Path(tmp) / "jobsheet_cost.pdf"
            pdf_res = generate_job_sheet_pdf(
                output_path=str(pdf_out),
                task_code="RPC-1",
                project_name="测试件1",
                material=mat,
                material_cost={
                    "material_area_mm2": 450000.0,
                    "unit_price_cny_m2": 60.0,
                    "material_cost_cny": 27.0,
                    "batch_code": "PB-20261214-001",
                },
            )
            self.assertTrue(pdf_out.is_file())
            self.assertEqual(pdf_res["page_count"], 1)
            self.assertTrue(pdf_res["has_material_cost"])


if __name__ == "__main__":
    unittest.main()
