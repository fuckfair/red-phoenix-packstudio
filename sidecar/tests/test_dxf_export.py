"""Unit tests for PackStudio ezdxf DXF export (mm units, layers, orientation, accuracy)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cv2
import ezdxf
import numpy as np

from packstudio_sidecar.contour import process_photo_contour
from packstudio_sidecar.dxf_export import export_contour_dxf
from packstudio_sidecar.server import handle_request


class DxfExportTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_exported_dxf_layers_units_metadata_and_exact_dimensions(self) -> None:
        # 5.0 px/mm: 120mm x 80mm dark rectangle on bright background; +5mm offset -> ~130mm x 90mm
        img = np.full((900, 1200, 3), 245, dtype=np.uint8)
        cv2.rectangle(img, (200, 200), (799, 599), (40, 45, 50), thickness=-1)
        photo_path = self.tmp_path / "rect.png"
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

        out_file = self.tmp_path / "bronze_vessel_offset.dxf"
        summary = export_contour_dxf(
            output_path=str(out_file),
            polyline_mm=offset_contour["polyline_mm"],
            project_name="青铜鼎正射取型",
            task_code="PS-0007",
            offset_mm=5.0,
            tolerance_mm=0.5,
            exported_at="2026-12-11 12:40:00",
        )

        self.assertTrue(out_file.is_file())
        self.assertEqual(summary["unit"], "mm")
        self.assertEqual(summary["layers"], ["CUT", "MARK", "DIM"])
        self.assertTrue(summary["is_closed"])
        self.assertGreaterEqual(summary["vertex_count"], 4)

        # Read DXF back with ezdxf and audit strictly (zero errors).
        doc = ezdxf.readfile(str(out_file))
        auditor = doc.audit()
        self.assertFalse(auditor.has_errors, f"DXF audit errors: {auditor.errors}")

        # Verify millimetre header variables.
        self.assertEqual(doc.header.get("$INSUNITS"), 4)
        self.assertEqual(doc.header.get("$MEASUREMENT"), 1)
        self.assertEqual(doc.header.get("$PROJECTNAME"), "青铜鼎正射取型")

        custom_map = dict(doc.header.custom_vars.properties)
        self.assertEqual(custom_map.get("PACKSTUDIO_PROJECT"), "青铜鼎正射取型")
        self.assertEqual(custom_map.get("PACKSTUDIO_TASK_CODE"), "PS-0007")
        self.assertEqual(custom_map.get("PACKSTUDIO_EXPORTED_AT"), "2026-12-11 12:40:00")
        self.assertIn("5.00", custom_map.get("PACKSTUDIO_OFFSET_MM", ""))
        self.assertEqual(custom_map.get("PACKSTUDIO_UNIT"), "mm")

        # Verify fixed layers exist.
        for layer_name in ("CUT", "MARK", "DIM"):
            self.assertIn(layer_name, doc.layers)

        msp = doc.modelspace()

        # Verify CUT layer: single closed LWPOLYLINE with exact width/height <= 0.01 mm vs UI bbox.
        cut_entities = list(msp.query('*[layer=="CUT"]'))
        self.assertEqual(len(cut_entities), 1)
        cut_poly = cut_entities[0]
        self.assertEqual(cut_poly.dxftype(), "LWPOLYLINE")
        self.assertTrue(cut_poly.closed)

        pts = np.asarray([(p[0], p[1]) for p in cut_poly.get_points("xy")], dtype=np.float64)
        dxf_w = float(np.max(pts[:, 0]) - np.min(pts[:, 0]))
        dxf_h = float(np.max(pts[:, 1]) - np.min(pts[:, 1]))
        ui_w = float(offset_contour["bbox_mm"]["width_mm"])
        ui_h = float(offset_contour["bbox_mm"]["height_mm"])

        self.assertAlmostEqual(float(np.min(pts[:, 0])), 0.0, places=3)
        self.assertAlmostEqual(float(np.min(pts[:, 1])), 0.0, places=3)
        self.assertLessEqual(abs(dxf_w - ui_w), 0.01)
        self.assertLessEqual(abs(dxf_h - ui_h), 0.01)
        self.assertAlmostEqual(summary["bbox_mm"]["width_mm"], dxf_w, places=3)
        self.assertAlmostEqual(summary["bbox_mm"]["height_mm"], dxf_h, places=3)

        # Verify MARK layer: center crosshair (2 lines) + task code & metadata text.
        mark_lines = list(msp.query('LINE[layer=="MARK"]'))
        self.assertEqual(len(mark_lines), 2)
        cx, cy = dxf_w * 0.5, dxf_h * 0.5
        midpoints = [
            (
                0.5 * (line.dxf.start.x + line.dxf.end.x),
                0.5 * (line.dxf.start.y + line.dxf.end.y),
            )
            for line in mark_lines
        ]
        for mx, my in midpoints:
            self.assertAlmostEqual(mx, cx, delta=0.01)
            self.assertAlmostEqual(my, cy, delta=0.01)

        mark_texts = [t.dxf.text for t in msp.query('TEXT[layer=="MARK"]')]
        joined_mark = "\n".join(mark_texts)
        self.assertIn("PS-0007", mark_texts)
        self.assertIn("青铜鼎正射取型", joined_mark)
        self.assertIn("2026-12-11 12:40:00", joined_mark)
        self.assertIn("+5.00 mm", joined_mark)

        # Verify DIM layer: 2 rendered linear DIMENSION entities matching width & height.
        dims = list(msp.query('DIMENSION[layer=="DIM"]'))
        self.assertEqual(len(dims), 2)
        measurements = sorted(float(d.get_measurement()) for d in dims)
        expected_sorted = sorted([dxf_w, dxf_h])
        self.assertLessEqual(abs(measurements[0] - expected_sorted[0]), 0.01)
        self.assertLessEqual(abs(measurements[1] - expected_sorted[1]), 0.01)
        rendered_dim_texts: list[str] = []
        for dim in dims:
            # Rendered anonymous block must contain geometry and exact 1:1 mm text (no 100x scale bug).
            ventities = list(dim.virtual_entities())
            self.assertGreater(len(ventities), 0)
            for ve in ventities:
                if ve.dxftype() in ("MTEXT", "TEXT"):
                    rendered_dim_texts.append(ve.dxf.text)
        self.assertIn(f"{dxf_w:.2f} mm", rendered_dim_texts)
        self.assertIn(f"{dxf_h:.2f} mm", rendered_dim_texts)

    def test_y_axis_flip_preserves_upright_photo_orientation(self) -> None:
        # Asymmetric L-shape in image coordinates (+Y down):
        # Top-left arm is narrow (x in [10, 40], y in [20, 60]);
        # Bottom base is wide (x in [10, 110], y in [60, 100]).
        # Width = 100 mm, Height = 80 mm.
        img_poly = [
            [10.0, 20.0],
            [40.0, 20.0],
            [40.0, 60.0],
            [110.0, 60.0],
            [110.0, 100.0],
            [10.0, 100.0],
        ]
        out_file = self.tmp_path / "asymmetric_L.dxf"
        export_contour_dxf(
            output_path=str(out_file),
            polyline_mm=img_poly,
            project_name="L形样品",
            task_code="PS-0002",
            offset_mm=0.0,
        )

        doc = ezdxf.readfile(str(out_file))
        cut_poly = list(doc.modelspace().query('LWPOLYLINE[layer=="CUT"]'))[0]
        pts = [(round(p[0], 3), round(p[1], 3)) for p in cut_poly.get_points("xy")]

        # In CAD (+Y up): top edge (y=80) must be narrow [0..30], bottom edge (y=0) must be wide [0..100].
        top_xs = sorted(x for x, y in pts if abs(y - 80.0) < 0.01)
        bottom_xs = sorted(x for x, y in pts if abs(y - 0.0) < 0.01)
        self.assertEqual(top_xs, [0.0, 30.0])
        self.assertEqual(bottom_xs, [0.0, 100.0])

    def test_rpc_export_dxf_appends_extension_and_handles_invalid_inputs(self) -> None:
        out_no_ext = self.tmp_path / "rpc_output"
        resp, should_exit = handle_request(
            {
                "id": 99,
                "method": "export_dxf",
                "params": {
                    "output_path": str(out_no_ext),
                    "polyline_mm": [[0.0, 0.0], [80.0, 0.0], [80.0, 50.0], [0.0, 50.0]],
                    "project_name": "玉璧\n测试",
                    "task_code": "PS-0099",
                    "offset_mm": 3.5,
                    "tolerance_mm": 0.4,
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"], resp)
        saved_path = Path(resp["result"]["file_path"])
        self.assertEqual(saved_path.suffix, ".dxf")
        self.assertTrue(saved_path.is_file())
        self.assertEqual(resp["result"]["project_name"], "玉璧 测试")
        self.assertAlmostEqual(resp["result"]["bbox_mm"]["width_mm"], 80.0, places=3)
        self.assertAlmostEqual(resp["result"]["bbox_mm"]["height_mm"], 50.0, places=3)

        # Invalid contour (< 3 points) should return INVALID_PARAMS.
        bad_resp, _ = handle_request(
            {
                "id": 100,
                "method": "export_dxf",
                "params": {
                    "output_path": str(self.tmp_path / "bad.dxf"),
                    "polyline_mm": [[0.0, 0.0], [10.0, 0.0]],
                    "project_name": "Bad",
                    "task_code": "PS-0100",
                },
            }
        )
        self.assertFalse(bad_resp["ok"])
        self.assertEqual(bad_resp["error"]["code"], "INVALID_PARAMS")


if __name__ == "__main__":
    unittest.main()
