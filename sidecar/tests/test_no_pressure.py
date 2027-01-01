"""Synthetic relic chain tests for no-pressure zone avoidance (millimetres)."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import ezdxf
import numpy as np

from packstudio_sidecar.dxf_export import export_layered_dxf
from packstudio_sidecar.job_sheet import generate_job_sheet_pdf
from packstudio_sidecar.layers import generate_layer_plan
from packstudio_sidecar.no_pressure import (
    evaluate_no_pressure_zone_compliance,
    expand_no_pressure_zone_mm,
    layer_plan_is_scan_slice,
    no_pressure_zone_to_polyline_mm,
    polygon_covers_zone_mm,
)
from packstudio_sidecar.outsource_pack import export_outsource_package
from packstudio_sidecar.pdf_fonts import extract_pdf_embedded_text
from packstudio_sidecar.rules_engine import check_design_rationality
from packstudio_sidecar.server import handle_request


def _rect_base() -> list[list[float]]:
    return [
        [50.0, 50.0],
        [150.0, 50.0],
        [150.0, 110.0],
        [50.0, 110.0],
    ]


def _rim_rect_zone() -> dict:
    return {
        "id": "npz-rim",
        "name": "右侧彩绘",
        "notes": "口沿彩绘不可受压",
        "shape": "rect",
        "clearance_mm": 5.0,
        "layer_scope": "specific",
        "layer_indices": [2],
        "min_x_mm": 145.0,
        "min_y_mm": 70.0,
        "max_x_mm": 158.0,
        "max_y_mm": 90.0,
    }


def _rim_polygon_zone() -> dict:
    return {
        "id": "npz-ear",
        "name": "左侧耳饰",
        "notes": "突出耳饰不可贴棉",
        "shape": "polygon",
        "clearance_mm": 4.0,
        "layer_scope": "all",
        "layer_indices": [],
        "points_mm": [[42.0, 72.0], [52.0, 70.0], [54.0, 88.0], [43.0, 90.0]],
    }


def _rules_payload(zones, plan) -> dict:
    layers = plan["layers"] if plan else []
    return {
        "gaps": [{"label": "外扩间隙", "gap_mm": 4.0}],
        "offset_mm": 4.0,
        "artifact_height_mm": 90.0,
        "total_liner_height_mm": 90.0,
        "material_name": "无酸 EPE 珍珠棉",
        "material_status": "active",
        "kerf_mm": 0.2,
        "contours": [
            {
                "label": layer["layer_code"],
                "layer_index": layer["layer_index"],
                "layer_code": layer["layer_code"],
                "polyline_mm": layer["polyline_mm"],
                "support_blocks": [],
                "no_pressure_zones_applied": layer.get("no_pressure_zones_applied") or [],
            }
            for layer in layers
        ],
        "no_pressure_zones": zones,
        "no_pressure_layers": [
            {
                "layer_index": layer["layer_index"],
                "layer_code": layer["layer_code"],
                "polyline_mm": layer["polyline_mm"],
                "no_pressure_zones_applied": layer.get("no_pressure_zones_applied") or [],
            }
            for layer in layers
        ],
        "layer_plan": plan,
    }


class NoPressureZoneChainTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)
        self.base = _rect_base()
        self.baseline = generate_layer_plan(self.base, 90.0, 30.0, 4.0, 0.5)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _assert_layer_covers_zone(self, layer: dict, zone: dict) -> None:
        expanded = expand_no_pressure_zone_mm(
            no_pressure_zone_to_polyline_mm(zone), float(zone["clearance_mm"])
        )
        self.assertTrue(
            polygon_covers_zone_mm(
                np.asarray(layer["polyline_mm"], dtype=np.float64),
                expanded,
                boundary_tolerance_mm=1.0,
            ),
            f"{layer['layer_code']} 未覆盖禁压区及避让间隙",
        )

    def test_rect_zone_specific_layer_avoidance_and_unaffected_layers(self) -> None:
        zone = _rim_rect_zone()
        plan = generate_layer_plan(self.base, 90.0, 30.0, 4.0, 0.5, no_pressure_zones=[zone])
        self.assertEqual(plan["layer_count"], 3)
        avoided = plan["layers"][1]
        self.assertNotEqual(avoided["polyline_mm"], self.baseline["layers"][1]["polyline_mm"])
        self.assertGreater(avoided["bbox_mm"]["max_x_mm"], self.baseline["layers"][1]["bbox_mm"]["max_x_mm"] + 4.0)
        self._assert_layer_covers_zone(avoided, zone)
        rec = avoided["no_pressure_zones_applied"][0]
        self.assertEqual(rec["status"], "applied")
        self.assertTrue(rec["covered"])
        self.assertGreaterEqual(rec["clearance_mm"], 5.0)
        for idx in (0, 2):
            self.assertEqual(
                plan["layers"][idx]["polyline_mm"],
                self.baseline["layers"][idx]["polyline_mm"],
            )
            self.assertEqual(plan["layers"][idx]["no_pressure_zones_applied"], [])

    def test_polygon_zone_all_layers_avoidance(self) -> None:
        zone = _rim_polygon_zone()
        plan = generate_layer_plan(self.base, 90.0, 30.0, 4.0, 0.5, no_pressure_zones=[zone])
        for layer, base_layer in zip(plan["layers"], self.baseline["layers"]):
            self.assertNotEqual(layer["polyline_mm"], base_layer["polyline_mm"])
            self._assert_layer_covers_zone(layer, zone)
            self.assertTrue(layer["has_no_pressure_avoidance"])

    def test_yellow_card_when_effective_layer_not_avoided_and_clears_after_regen(self) -> None:
        zone = _rim_rect_zone()
        stale = check_design_rationality(_rules_payload([zone], self.baseline))
        yellow = [item for item in stale["items"] if item["code"] == "no_pressure_zone_unavoided"]
        self.assertEqual(len(yellow), 1)
        self.assertEqual(yellow[0]["severity"], "yellow")
        self.assertIn("禁压区", yellow[0]["title"] + yellow[0]["message"])
        self.assertNotIn("no_pressure", yellow[0]["message"])

        plan = generate_layer_plan(self.base, 90.0, 30.0, 4.0, 0.5, no_pressure_zones=[zone])
        ok = check_design_rationality(_rules_payload([zone], plan))
        self.assertFalse(any(item["code"] == "no_pressure_zone_unavoided" for item in ok["items"]))

        no_plan = evaluate_no_pressure_zone_compliance([zone], layers=[], layer_plan=None)
        self.assertFalse(no_plan["passed"])
        self.assertIn("尚未生成分层方案", no_plan["summary_message"])

    def test_legacy_task_without_zone_field_is_compatible(self) -> None:
        plan = generate_layer_plan(self.base, 90.0, 30.0, 4.0, 0.5)
        self.assertEqual(plan["no_pressure_zones"], [])
        report = evaluate_no_pressure_zone_compliance(None, layers=plan["layers"], layer_plan=plan)
        self.assertTrue(report["passed"])
        rules = check_design_rationality(_rules_payload([], plan))
        self.assertFalse(any(item["code"] == "no_pressure_zone_unavoided" for item in rules["items"]))

    def test_dxf_and_job_sheet_keep_avoidance_trail(self) -> None:
        zones = [_rim_rect_zone(), _rim_polygon_zone()]
        plan = generate_layer_plan(self.base, 90.0, 30.0, 4.0, 0.5, no_pressure_zones=zones)
        dxf_path = self.tmp_path / "liner_layers.dxf"
        exported = export_layered_dxf(
            output_path=str(dxf_path),
            export_mode="multi_layer",
            layers=plan["layers"],
            project_name="合成梅瓶",
            task_code="PS-NPZ-001",
            artifact_height_mm=90.0,
            sheet_thickness_mm=30.0,
            tolerance_mm=0.5,
        )
        self.assertGreaterEqual(exported["total_no_pressure_zone_count"], 1)
        doc = ezdxf.readfile(str(dxf_path))
        layer_names = {layer.dxf.name for layer in doc.layers}
        self.assertTrue(
            "NO_PRESSURE_ZONE" in layer_names or any(name.endswith("NO_PRESSURE_ZONE") for name in layer_names)
        )
        npz_entities = [
            entity
            for entity in doc.modelspace()
            if entity.dxf.layer == "NO_PRESSURE_ZONE"
            or str(entity.dxf.layer).endswith("NO_PRESSURE_ZONE")
        ]
        self.assertGreaterEqual(len(npz_entities), 1)
        cut_l2 = [
            entity
            for entity in doc.modelspace()
            if entity.dxftype() == "LWPOLYLINE" and entity.dxf.layer == "L2_CUT"
        ]
        self.assertEqual(len(cut_l2), 1)
        xs = [p[0] for p in cut_l2[0].get_points("xy")]
        self.assertGreater(max(xs) - min(xs), 108.0)

        pdf_path = self.tmp_path / "jobsheet.pdf"
        pdf_res = generate_job_sheet_pdf(
            output_path=str(pdf_path),
            task_code="PS-NPZ-001",
            project_name="合成梅瓶",
            contour_summary={
                "base_contour": {"polyline_mm": self.base, "bbox_mm": {"width_mm": 100, "height_mm": 60}},
                "offset_contour": {
                    "polyline_mm": self.baseline["layers"][0]["polyline_mm"],
                    "bbox_mm": self.baseline["layers"][0]["bbox_mm"],
                },
            },
            layer_plan=plan,
            no_pressure_zones=zones,
            offset_mm=4.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(pdf_res["no_pressure_zone_count"], 2)
        self.assertGreaterEqual(pdf_res["no_pressure_effective_layer_count"], 1)
        text = extract_pdf_embedded_text(pdf_path.read_bytes())
        self.assertIn("禁压区", text)
        self.assertIn("避让间隙", text)
        self.assertIn("右侧彩绘", text)
        self.assertIn("左侧耳饰", text)
        self.assertNotIn("NO_PRESSURE_ZONE", text)
        self.assertNotIn("already_clear", text)

    def test_scan_slice_job_sheet_and_outsource_ignore_leftover_photo_zones(self) -> None:
        leftover = [_rim_rect_zone()]
        scan_plan = {
            "unit": "mm",
            "slice_source": "scan_slice",
            "artifact_height_mm": 90.0,
            "sheet_thickness_mm": 30.0,
            "layer_count": 1,
            "total_liner_height_mm": 30.0,
            "height_excess_mm": 0.0,
            "default_offset_mm": 4.0,
            "tolerance_mm": 0.5,
            "no_pressure_zones": leftover,
            "layers": [
                {
                    "layer_index": 1,
                    "layer_code": "L1",
                    "z_start_mm": 0.0,
                    "z_end_mm": 30.0,
                    "thickness_mm": 30.0,
                    "scale_ratio": 1.0,
                    "scale_source": "scan_slice",
                    "offset_mm": 4.0,
                    "bbox_mm": {
                        "min_x_mm": 50.0,
                        "min_y_mm": 50.0,
                        "max_x_mm": 150.0,
                        "max_y_mm": 110.0,
                        "width_mm": 100.0,
                        "height_mm": 60.0,
                    },
                    "area_mm2": 6000.0,
                    "perimeter_mm": 320.0,
                    "raw_vertex_count": 4,
                    "polyline_mm": self.base,
                    "bezier_segments_mm": [],
                    "support_blocks": [],
                }
            ],
        }
        self.assertTrue(layer_plan_is_scan_slice(scan_plan))

        pdf_path = self.tmp_path / "scan_leftover_jobsheet.pdf"
        pdf_res = generate_job_sheet_pdf(
            output_path=str(pdf_path),
            task_code="PS-NPZ-SCAN",
            project_name="合成扫描切片",
            contour_summary=None,
            layer_plan=scan_plan,
            no_pressure_zones=leftover,
            offset_mm=4.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(pdf_res["no_pressure_zone_count"], 0)
        text = extract_pdf_embedded_text(pdf_path.read_bytes())
        self.assertNotIn("右侧彩绘", text)
        self.assertNotIn("禁压区", text)

        zip_path = self.tmp_path / "scan_leftover_outsource.zip"
        zip_res = export_outsource_package(
            output_path=str(zip_path),
            task_code="PS-NPZ-SCAN",
            project_name="合成扫描切片",
            layer_plan=scan_plan,
            no_pressure_zones=leftover,
            offset_mm=4.0,
            tolerance_mm=0.5,
        )
        self.assertTrue(zip_path.is_file())
        with zipfile.ZipFile(zip_path) as zf:
            bom_name = next(name for name in zf.namelist() if name.endswith(".json") and name.startswith("bom/"))
            bom = json.loads(zf.read(bom_name).decode("utf-8"))
            self.assertEqual(bom.get("no_pressure_zones"), [])
            pdf_name = next(name for name in zf.namelist() if name.endswith(".pdf"))
            zip_pdf_text = extract_pdf_embedded_text(zf.read(pdf_name))
        self.assertNotIn("右侧彩绘", zip_pdf_text)
        self.assertNotIn("禁压区", zip_pdf_text)
        self.assertEqual(zip_res["pdf_page_count"], 1)

    def test_rpc_generate_layer_plan_accepts_zones(self) -> None:
        resp, _ = handle_request(
            {
                "id": 41,
                "method": "generate_layer_plan",
                "params": {
                    "base_polyline_mm": self.base,
                    "artifact_height_mm": 90.0,
                    "sheet_thickness_mm": 30.0,
                    "default_offset_mm": 4.0,
                    "tolerance_mm": 0.5,
                    "no_pressure_zones": [_rim_rect_zone()],
                },
            }
        )
        self.assertTrue(resp["ok"])
        plan = resp["result"]
        self.assertEqual(plan["no_pressure_zone_avoidance"]["avoided_layer_codes"], ["L2"])
        self.assertEqual(
            plan["layers"][0]["polyline_mm"],
            self.baseline["layers"][0]["polyline_mm"],
        )
