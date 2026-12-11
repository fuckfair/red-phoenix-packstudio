"""Unit tests for layered liner generation, per-layer scale/gap edits, DXF export modes,
material-unfinalized markers, and 0.1mm chord-height decimation.
"""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import cv2
import ezdxf
import numpy as np

from packstudio_sidecar.contour import (
    _point_to_closed_polygon_distances,
    process_photo_contour,
)
from packstudio_sidecar.dxf_export import (
    MATERIAL_UNFINALIZED_TAG,
    decimate_closed_polyline_mm,
    export_contour_dxf,
    export_layered_dxf,
)
from packstudio_sidecar.layers import compute_layer_count, generate_layer_plan
from packstudio_sidecar.server import handle_request


class LayeredLinerTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _sample_rect_base_polyline(self) -> list[list[float]]:
        # 100mm x 60mm rectangle centered at (100, 80)
        return [
            [50.0, 50.0],
            [150.0, 50.0],
            [150.0, 110.0],
            [50.0, 110.0],
        ]

    def test_layer_count_calculation_exact_and_ceiling(self) -> None:
        # Acceptance criterion: 90mm height / 30mm sheet => exactly 3 layers.
        self.assertEqual(compute_layer_count(90.0, 30.0), 3)
        self.assertEqual(compute_layer_count(90.0, 10.0), 9)
        self.assertEqual(compute_layer_count(100.0, 30.0), 4)
        self.assertEqual(compute_layer_count(15.0, 50.0), 1)
        with self.assertRaises(ValueError):
            compute_layer_count(0.0, 30.0)
        with self.assertRaises(ValueError):
            compute_layer_count(90.0, 0.0)

    def test_90mm_height_30mm_sheet_generates_3_layers_and_per_layer_gap_scale_edits(self) -> None:
        base_poly = self._sample_rect_base_polyline()

        # Default plan: all 3 layers match +5mm outward offset (110mm x 70mm).
        default_plan = generate_layer_plan(
            base_polyline_mm=base_poly,
            artifact_height_mm=90.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.3,
        )
        self.assertEqual(default_plan["layer_count"], 3)
        self.assertEqual(default_plan["total_liner_height_mm"], 90.0)
        self.assertEqual(default_plan["height_excess_mm"], 0.0)
        self.assertEqual(len(default_plan["layers"]), 3)
        for i, layer in enumerate(default_plan["layers"], start=1):
            self.assertEqual(layer["layer_code"], f"L{i}")
            self.assertAlmostEqual(layer["z_start_mm"], (i - 1) * 30.0, places=3)
            self.assertAlmostEqual(layer["z_end_mm"], i * 30.0, places=3)
            self.assertAlmostEqual(layer["bbox_mm"]["width_mm"], 110.0, delta=0.4)
            self.assertAlmostEqual(layer["bbox_mm"]["height_mm"], 70.0, delta=0.4)

        # Independently edit gap & scale per layer:
        # L1: scale 1.0, gap +5mm  -> 110 x 70 mm
        # L2: scale 1.0, gap +12mm -> 124 x 84 mm
        # L3: scale 0.8, gap +2mm  -> (80 + 4) x (48 + 4) = 84 x 52 mm
        edited_plan = generate_layer_plan(
            base_polyline_mm=base_poly,
            artifact_height_mm=90.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.3,
            layer_overrides=[
                {"layer_index": 1, "scale_ratio": 1.0, "offset_mm": 5.0},
                {"layer_index": 2, "scale_ratio": 1.0, "offset_mm": 12.0},
                {"layer_index": 3, "scale_ratio": 0.8, "offset_mm": 2.0},
            ],
        )
        l1, l2, l3 = edited_plan["layers"]
        self.assertAlmostEqual(l1["bbox_mm"]["width_mm"], 110.0, delta=0.4)
        self.assertAlmostEqual(l1["bbox_mm"]["height_mm"], 70.0, delta=0.4)
        self.assertAlmostEqual(l2["bbox_mm"]["width_mm"], 124.0, delta=0.5)
        self.assertAlmostEqual(l2["bbox_mm"]["height_mm"], 84.0, delta=0.5)
        self.assertAlmostEqual(l3["bbox_mm"]["width_mm"], 84.0, delta=0.4)
        self.assertAlmostEqual(l3["bbox_mm"]["height_mm"], 52.0, delta=0.4)

        # Export Mode A: multi_layer (one DXF file with L1_CUT, L2_CUT, L3_CUT...) + draft material
        multi_path = self.tmp_path / "vessel_layers_multi.dxf"
        multi_res = export_layered_dxf(
            output_path=str(multi_path),
            export_mode="multi_layer",
            layers=edited_plan["layers"],
            project_name="青铜壶分层内衬",
            task_code="PS-0010",
            artifact_height_mm=90.0,
            sheet_thickness_mm=30.0,
            tolerance_mm=0.3,
            chord_tolerance_mm=0.1,
            material_name="EPE-DEFAULT",
            material_status="draft",
            exported_at="2026-12-11 15:00:00",
        )
        self.assertTrue(multi_path.is_file())
        self.assertEqual(multi_res["layer_count"], 3)
        self.assertTrue(multi_res["material_unfinalized"])
        self.assertLessEqual(multi_res["max_chord_error_mm"], 0.1)
        self.assertLessEqual(multi_res["max_bbox_error_mm"], 0.1)

        doc = ezdxf.readfile(str(multi_path))
        self.assertFalse(doc.audit().has_errors)
        custom_vars = dict(doc.header.custom_vars.properties)
        self.assertEqual(custom_vars.get("PACKSTUDIO_MATERIAL_UNFINALIZED"), MATERIAL_UNFINALIZED_TAG)

        msp = doc.modelspace()
        expected_dims = [
            ("L1", l1["bbox_mm"]["width_mm"], l1["bbox_mm"]["height_mm"]),
            ("L2", l2["bbox_mm"]["width_mm"], l2["bbox_mm"]["height_mm"]),
            ("L3", l3["bbox_mm"]["width_mm"], l3["bbox_mm"]["height_mm"]),
        ]
        for code, exp_w, exp_h in expected_dims:
            cut_ents = list(msp.query(f'LWPOLYLINE[layer=="{code}_CUT"]'))
            self.assertEqual(len(cut_ents), 1)
            self.assertTrue(cut_ents[0].closed)
            pts = np.asarray([(p[0], p[1]) for p in cut_ents[0].get_points("xy")], dtype=np.float64)
            actual_w = float(np.max(pts[:, 0]) - np.min(pts[:, 0]))
            actual_h = float(np.max(pts[:, 1]) - np.min(pts[:, 1]))
            self.assertLessEqual(abs(actual_w - exp_w), 0.1)
            self.assertLessEqual(abs(actual_h - exp_h), 0.1)

            mark_texts = "\n".join(t.dxf.text for t in msp.query(f'TEXT[layer=="{code}_MARK"]'))
            self.assertIn(code, mark_texts)
            self.assertIn(MATERIAL_UNFINALIZED_TAG, mark_texts)

        # Export Mode B: per_file (one DXF file per layer) with finalized active material -> no unfinalized tag
        per_file_dir = self.tmp_path / "per_file_out"
        per_file_dir.mkdir()
        per_res = export_layered_dxf(
            output_path=str(per_file_dir),
            export_mode="per_file",
            layers=edited_plan["layers"],
            project_name="青铜壶定版",
            task_code="PS-0011",
            artifact_height_mm=90.0,
            sheet_thickness_mm=30.0,
            tolerance_mm=0.3,
            chord_tolerance_mm=0.1,
            material_name="无酸EPE-30",
            material_status="active",
            filename_prefix="PS-0011_vessel",
            exported_at="2026-12-11 15:05:00",
        )
        self.assertEqual(len(per_res["output_files"]), 3)
        self.assertFalse(per_res["material_unfinalized"])

        for file_path_str, (code, exp_w, exp_h) in zip(per_res["output_files"], expected_dims):
            fp = Path(file_path_str)
            self.assertTrue(fp.is_file())
            self.assertIn(f"_{code}.dxf", fp.name)
            self.assertNotIn(MATERIAL_UNFINALIZED_TAG, fp.name)

            fdoc = ezdxf.readfile(str(fp))
            self.assertFalse(fdoc.audit().has_errors)
            fmsp = fdoc.modelspace()
            cut_poly = list(fmsp.query('LWPOLYLINE[layer=="CUT"]'))[0]
            self.assertTrue(cut_poly.closed)
            pts = np.asarray([(p[0], p[1]) for p in cut_poly.get_points("xy")], dtype=np.float64)
            w = float(np.max(pts[:, 0]) - np.min(pts[:, 0]))
            h = float(np.max(pts[:, 1]) - np.min(pts[:, 1]))
            self.assertLessEqual(abs(w - exp_w), 0.1)
            self.assertLessEqual(abs(h - exp_h), 0.1)

            mark_joined = "\n".join(t.dxf.text for t in fmsp.query('TEXT[layer=="MARK"]'))
            self.assertIn(code, mark_joined)
            self.assertNotIn(MATERIAL_UNFINALIZED_TAG, mark_joined)

    def test_dxf_decimation_reduces_curved_vertices_within_0_1mm_chord_and_size_error(self) -> None:
        # Dense circle: radius 50mm (100 x 100 mm), 720 vertices -> should decimate sharply within <= 0.1mm
        angles = np.linspace(0.0, 2.0 * math.pi, 720, endpoint=False)
        circle_pts = np.column_stack([50.0 + 50.0 * np.cos(angles), 50.0 + 50.0 * np.sin(angles)])

        dec_pts, raw_n, dec_n, max_chord_err, bbox_err = decimate_closed_polyline_mm(
            circle_pts, chord_tolerance_mm=0.1
        )
        self.assertEqual(raw_n, 720)
        self.assertLess(dec_n, 100)
        self.assertGreaterEqual(dec_n, 24)
        self.assertLessEqual(max_chord_err, 0.1)
        self.assertLessEqual(bbox_err, 0.1)

        # Independently verify chord error against original 720 points.
        independent_err = float(np.max(_point_to_closed_polygon_distances(circle_pts, dec_pts)))
        self.assertLessEqual(independent_err, 0.1)

        # Also test full photo extraction -> curved ellipse -> export_contour_dxf decimation report.
        img = np.full((800, 1000, 3), 245, dtype=np.uint8)
        cv2.ellipse(img, (500, 400), (250, 150), 0, 0, 360, (35, 35, 35), thickness=-1)
        photo_path = self.tmp_path / "ellipse.png"
        cv2.imwrite(str(photo_path), img)

        extracted = process_photo_contour(
            image_path=str(photo_path),
            px_per_mm=5.0,
            threshold=128,
            foreground_mode="auto",
            offset_mm=5.0,
            tolerance_mm=0.5,
        )
        offset_contour = extracted["offset_contour"]
        self.assertIsNotNone(offset_contour)

        out_dxf = self.tmp_path / "ellipse_decimated.dxf"
        summary = export_contour_dxf(
            output_path=str(out_dxf),
            polyline_mm=offset_contour["polyline_mm"],
            project_name="玉佩椭圆",
            task_code="PS-0020",
            offset_mm=5.0,
            tolerance_mm=0.5,
            chord_tolerance_mm=0.1,
            material_name="EPE-DEFAULT",
            material_status="draft",
        )
        self.assertGreater(summary["raw_vertex_count"], summary["decimated_vertex_count"])
        self.assertEqual(summary["vertex_count"], summary["decimated_vertex_count"])
        self.assertLessEqual(summary["max_chord_error_mm"], 0.1)
        self.assertLessEqual(summary["bbox_error_mm"], 0.1)
        self.assertTrue(summary["material_unfinalized"])

        doc = ezdxf.readfile(str(out_dxf))
        self.assertFalse(doc.audit().has_errors)
        cut_poly = list(doc.modelspace().query('LWPOLYLINE[layer=="CUT"]'))[0]
        self.assertEqual(len(cut_poly), summary["decimated_vertex_count"])
        pts = np.asarray([(p[0], p[1]) for p in cut_poly.get_points("xy")], dtype=np.float64)
        dxf_w = float(np.max(pts[:, 0]) - np.min(pts[:, 0]))
        dxf_h = float(np.max(pts[:, 1]) - np.min(pts[:, 1]))
        self.assertLessEqual(abs(dxf_w - offset_contour["bbox_mm"]["width_mm"]), 0.1)
        self.assertLessEqual(abs(dxf_h - offset_contour["bbox_mm"]["height_mm"]), 0.1)

    def test_rpc_generate_layer_plan_and_export_layered_dxf(self) -> None:
        resp, should_exit = handle_request(
            {
                "id": 201,
                "method": "generate_layer_plan",
                "params": {
                    "base_polyline_mm": self._sample_rect_base_polyline(),
                    "artifact_height_mm": 90.0,
                    "sheet_thickness_mm": 30.0,
                    "default_offset_mm": 5.0,
                    "tolerance_mm": 0.4,
                    "layer_overrides": [
                        {"layer_index": 2, "scale_ratio": 1.0, "offset_mm": 10.0}
                    ],
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"], resp)
        plan = resp["result"]
        self.assertEqual(plan["layer_count"], 3)

        out_dir = self.tmp_path / "rpc_per_file"
        out_dir.mkdir()
        exp_resp, _ = handle_request(
            {
                "id": 202,
                "method": "export_layered_dxf",
                "params": {
                    "output_path": str(out_dir),
                    "export_mode": "per_file",
                    "layers": plan["layers"],
                    "project_name": "RPC分层测试",
                    "task_code": "PS-0202",
                    "artifact_height_mm": 90.0,
                    "sheet_thickness_mm": 30.0,
                    "tolerance_mm": 0.4,
                    "chord_tolerance_mm": 0.1,
                    "material_name": "EPE-DEFAULT",
                    "material_status": "draft",
                },
            }
        )
        self.assertTrue(exp_resp["ok"], exp_resp)
        self.assertEqual(len(exp_resp["result"]["output_files"]), 3)
        self.assertTrue(exp_resp["result"]["material_unfinalized"])
        for fpath in exp_resp["result"]["output_files"]:
            self.assertIn(MATERIAL_UNFINALIZED_TAG, Path(fpath).name)


if __name__ == "__main__":
    unittest.main()
