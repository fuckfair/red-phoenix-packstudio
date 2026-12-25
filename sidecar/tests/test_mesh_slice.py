"""Unit tests for 3D scan mesh Z-slicing into layered liner designs (strictly mm)."""

from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from packstudio_sidecar.dxf_export import export_layered_dxf
from packstudio_sidecar.job_sheet import generate_job_sheet_pdf
from packstudio_sidecar.mesh_slice import generate_scan_model_layer_plan
from packstudio_sidecar.nesting import nest_layers_on_sheets
from packstudio_sidecar.scan_model import (
    DEMO_BOTTLE_HEIGHT_Z_MM,
    DEMO_BOTTLE_LENGTH_X_MM,
    DEMO_BOTTLE_WIDTH_Y_MM,
    _write_binary_stl,
    generate_demo_bottle_stl,
)
from packstudio_sidecar.server import handle_request


def _write_irregular_figurine_stl(
    output_path: Path,
    height_mm: float = 150.0,
    levels: int = 20,
    radial_segments: int = 48,
) -> None:
    """Build a watertight non-circular figurine-like mesh (asymmetric lobes per Z)."""
    thetas = np.linspace(0.0, 2.0 * math.pi, radial_segments, endpoint=False)
    zs = np.linspace(0.0, height_mm, levels)
    rings: list[np.ndarray] = []
    for z in zs:
        t = z / height_mm
        base = 0.55 + 0.35 * math.sin(math.pi * min(1.0, max(0.0, t * 0.95 + 0.05)))
        lobe = 1.0 + 0.18 * np.sin(3.0 * thetas + 0.8 * math.sin(t * 5.0)) + 0.08 * np.cos(
            2.0 * thetas
        )
        rx = base * 42.0 * (1.0 + 0.12 * math.sin(t * 4.0))
        ry = base * 32.0
        x = rx * lobe * np.cos(thetas) + 4.0 * math.sin(t * 6.0)
        y = ry * lobe * np.sin(thetas) - 3.0 * math.cos(t * 4.0)
        rings.append(
            np.column_stack([x, y, np.full(radial_segments, z)]).astype(np.float32)
        )

    tris: list[np.ndarray] = []
    for i in range(len(rings) - 1):
        lo = rings[i]
        hi = rings[i + 1]
        lo_next = np.roll(lo, -1, axis=0)
        hi_next = np.roll(hi, -1, axis=0)
        tris.append(np.stack([lo, lo_next, hi_next], axis=1))
        tris.append(np.stack([lo, hi_next, hi], axis=1))
    bottom = rings[0]
    bottom_next = np.roll(bottom, -1, axis=0)
    bottom_center = np.broadcast_to(np.array([[0.0, 0.0, 0.0]], dtype=np.float32), bottom.shape)
    tris.append(np.stack([bottom_center, bottom_next, bottom], axis=1))
    top = rings[-1]
    top_next = np.roll(top, -1, axis=0)
    top_center = np.broadcast_to(
        np.array([[0.0, 0.0, height_mm]], dtype=np.float32), top.shape
    )
    tris.append(np.stack([top_center, top, top_next], axis=1))
    _write_binary_stl(output_path, np.concatenate(tris, axis=0), "PackStudio test figurine mm")


def _write_boxes_stl(
    output_path: Path,
    boxes: list[tuple[float, float, float, float, float, float]],
    header: str = "PackStudio test boxes mm",
) -> None:
    """Write an STL consisting of axis-aligned closed boxes (x0, x1, y0, y1, z0, z1)."""
    tris: list[np.ndarray] = []
    faces = [
        (0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4), (2, 3, 7), (2, 7, 6),
        (1, 2, 6), (1, 6, 5), (3, 0, 4), (3, 4, 7),
    ]
    for x0, x1, y0, y1, z0, z1 in boxes:
        v = np.array(
            [
                [x0, y0, z0],
                [x1, y0, z0],
                [x1, y1, z0],
                [x0, y1, z0],
                [x0, y0, z1],
                [x1, y0, z1],
                [x1, y1, z1],
                [x0, y1, z1],
            ],
            dtype=np.float32,
        )
        tris.extend(np.stack([v[a], v[b], v[c]], axis=0) for a, b, c in faces)
    _write_binary_stl(output_path, np.stack(tris, axis=0), header)


def _write_two_lobe_stl(output_path: Path, height_mm: float = 80.0) -> None:
    """Two disconnected boxes in one cross-section -> multi-component union warning."""
    _write_boxes_stl(
        output_path,
        [
            (-35.0, -10.0, -10.0, 10.0, 0.0, height_mm),
            (15.0, 55.0, -8.0, 8.0, 0.0, height_mm),
        ],
        "PackStudio test two lobes mm",
    )


class MeshSliceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_demo_bottle_240mm_sliced_30mm_gives_8_layers_and_max_outline_120_plus_gap(self) -> None:
        stl_path = self.tmp_path / "demo_bottle.stl"
        gen = generate_demo_bottle_stl(str(stl_path))
        self.assertAlmostEqual(gen["bbox_mm"]["length_x_mm"], DEMO_BOTTLE_LENGTH_X_MM, places=1)
        self.assertAlmostEqual(gen["bbox_mm"]["width_y_mm"], DEMO_BOTTLE_WIDTH_Y_MM, places=1)
        self.assertAlmostEqual(gen["bbox_mm"]["height_z_mm"], DEMO_BOTTLE_HEIGHT_Z_MM, places=1)

        gap_mm = 5.0
        plan = generate_scan_model_layer_plan(
            file_path=str(stl_path),
            scale_factor=1.0,
            pose_rotation_deg=[0.0, 0.0, 0.0],
            sheet_thickness_mm=30.0,
            default_offset_mm=gap_mm,
            tolerance_mm=0.5,
        )
        self.assertEqual(plan["slice_source"], "scan_slice")
        self.assertEqual(plan["layer_count"], 8)
        self.assertAlmostEqual(plan["artifact_height_mm"], 240.0, places=2)
        self.assertAlmostEqual(plan["total_liner_height_mm"], 240.0, places=2)
        self.assertEqual(len(plan["layers"]), 8)
        self.assertEqual(plan["multi_component_layers"], [])

        max_w = 0.0
        max_h = 0.0
        for idx, layer in enumerate(plan["layers"], start=1):
            self.assertEqual(layer["layer_code"], f"L{idx}")
            self.assertAlmostEqual(layer["z_start_mm"], (idx - 1) * 30.0, places=3)
            self.assertAlmostEqual(layer["z_end_mm"], idx * 30.0, places=3)
            self.assertEqual(layer["scale_source"], "scan_slice")
            self.assertAlmostEqual(layer["offset_mm"], gap_mm, places=3)
            self.assertGreaterEqual(len(layer["polyline_mm"]), 3)
            self.assertGreaterEqual(len(layer["section_polyline_mm"]), 3)
            max_w = max(max_w, layer["bbox_mm"]["width_mm"])
            max_h = max(max_h, layer["bbox_mm"]["height_mm"])

        # Max layer outline ≈ 120 mm + 2 * clearance gap.
        expected_max = 120.0 + 2.0 * gap_mm
        self.assertAlmostEqual(max_w, expected_max, delta=1.0)
        self.assertAlmostEqual(max_h, expected_max, delta=1.0)

        # Section (unoffset) max outline ≈ 120 mm; cavity not carved -> single outer loop.
        max_sec_w = max(layer["section_bbox_mm"]["width_mm"] for layer in plan["layers"])
        self.assertAlmostEqual(max_sec_w, 120.0, delta=1.0)
        self.assertFalse(plan["multi_component_warning"])
        self.assertFalse(plan["empty_fallback_warning"])
        self.assertEqual(plan["empty_fallback_layers"], [])
        self.assertEqual(plan["minor_component_layers"], [])
        self.assertEqual(plan["dropped_minor_component_total"], 0)
        # Normal single-component model with no empty layers must have empty warnings
        # and keep general policy text strictly inside policy_notes.
        self.assertEqual(plan["warnings"], [])
        self.assertTrue(plan["policy_notes"])
        self.assertTrue(any("未挖内孔" in note for note in plan["policy_notes"]))

    def test_irregular_figurine_layer_count_and_height_match(self) -> None:
        stl_path = self.tmp_path / "irregular_figurine.stl"
        height_mm = 150.0
        _write_irregular_figurine_stl(stl_path, height_mm=height_mm)

        plan = generate_scan_model_layer_plan(
            file_path=str(stl_path),
            scale_factor=1.0,
            pose_rotation_deg=[0.0, 0.0, 0.0],
            sheet_thickness_mm=30.0,
            default_offset_mm=4.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(plan["layer_count"], 5)
        self.assertAlmostEqual(plan["artifact_height_mm"], height_mm, delta=0.5)
        self.assertAlmostEqual(plan["total_liner_height_mm"], 150.0, places=2)
        self.assertEqual(len(plan["layers"]), plan["layer_count"])
        for layer in plan["layers"]:
            self.assertEqual(layer["scale_source"], "scan_slice")
            self.assertGreater(layer["bbox_mm"]["width_mm"], 4.0)
            self.assertGreater(layer["bbox_mm"]["height_mm"], 4.0)
            self.assertGreaterEqual(len(layer["polyline_mm"]), 3)

        # 150 mm with a 50 mm sheet -> 3 full layers (height exactly matches 5 * 30 or 3 * 50).
        plan50 = generate_scan_model_layer_plan(
            file_path=str(stl_path),
            scale_factor=1.0,
            pose_rotation_deg=[0.0, 0.0, 0.0],
            sheet_thickness_mm=50.0,
            default_offset_mm=4.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(plan50["layer_count"], 3)
        self.assertAlmostEqual(plan50["total_liner_height_mm"], 150.0, places=2)

    def test_pose_rotation_is_applied_before_slicing(self) -> None:
        # Fixture taller along raw Y: rotate X by 90° -> upright Z height becomes 150.
        stl_path = self.tmp_path / "tilted_figurine.stl"
        _write_irregular_figurine_stl(stl_path, height_mm=150.0)
        raw_plan = generate_scan_model_layer_plan(
            file_path=str(stl_path),
            pose_rotation_deg=[0.0, 0.0, 0.0],
            sheet_thickness_mm=50.0,
            default_offset_mm=2.0,
        )
        rotated_plan = generate_scan_model_layer_plan(
            file_path=str(stl_path),
            pose_rotation_deg=[90.0, 0.0, 0.0],
            sheet_thickness_mm=50.0,
            default_offset_mm=2.0,
        )
        # Rotating a 150 mm tall model 90° about X makes Z extent ~80-90 mm rather than 150 mm.
        self.assertNotAlmostEqual(
            rotated_plan["artifact_height_mm"], raw_plan["artifact_height_mm"], delta=1.0
        )
        self.assertEqual(
            rotated_plan["layer_count"],
            max(1, math.ceil(rotated_plan["artifact_height_mm"] / 50.0 - 1e-9)),
        )

    def test_multi_component_cross_section_unions_and_warns(self) -> None:
        stl_path = self.tmp_path / "two_lobes.stl"
        _write_two_lobe_stl(stl_path, height_mm=80.0)
        plan = generate_scan_model_layer_plan(
            file_path=str(stl_path),
            pose_rotation_deg=[0.0, 0.0, 0.0],
            sheet_thickness_mm=40.0,
            default_offset_mm=2.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(plan["layer_count"], 2)
        self.assertTrue(plan["multi_component_warning"])
        self.assertEqual(plan["multi_component_layers"], [1, 2])
        self.assertFalse(plan["empty_fallback_warning"])
        self.assertEqual(plan["empty_fallback_layers"], [])
        self.assertEqual(plan["dropped_minor_component_total"], 0)
        self.assertTrue(plan["policy_notes"])
        for layer in plan["layers"]:
            self.assertTrue(layer["is_multi_component"])
            self.assertEqual(layer["component_count"], 2)
            self.assertEqual(layer["major_component_count"], 2)
            self.assertEqual(layer["dropped_minor_component_count"], 0)
            self.assertEqual(layer["merge_strategy"], "convex_hull")
            self.assertIn("二维凸包外包合并", layer["warning"])
            self.assertIn("可能放大凹陷处空隙", layer["warning"])
            # Union outer envelope spans the two lobes: width ~ 90 mm + 2 * 2 mm gap.
            self.assertGreater(layer["bbox_mm"]["width_mm"], 80.0)
            self.assertLess(layer["bbox_mm"]["width_mm"], 105.0)
        self.assertEqual(len(plan["warnings"]), 2)
        self.assertTrue(all("可能放大凹陷处空隙" in w for w in plan["warnings"]))

    def test_empty_middle_layer_falls_back_to_neighbor_and_l1_empty_raises(self) -> None:
        # Solid bottom [0, 30] and solid top [60, 90], with an empty gap across L2 (30, 60).
        gap_stl = self.tmp_path / "empty_middle_layer.stl"
        _write_boxes_stl(
            gap_stl,
            [
                (-25.0, 25.0, -20.0, 20.0, 0.0, 30.0),
                (-18.0, 18.0, -15.0, 15.0, 60.0, 90.0),
            ],
            "PackStudio empty middle layer mm",
        )
        plan = generate_scan_model_layer_plan(
            file_path=str(gap_stl),
            pose_rotation_deg=[0.0, 0.0, 15.0],
            sheet_thickness_mm=30.0,
            default_offset_mm=3.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(plan["layer_count"], 3)
        self.assertTrue(plan["empty_fallback_warning"])
        self.assertEqual(plan["empty_fallback_layers"], [2])
        self.assertFalse(plan["multi_component_warning"])
        self.assertEqual(len(plan["warnings"]), 1)

        l1, l2, l3 = plan["layers"]
        self.assertFalse(l1["is_empty_fallback"])
        self.assertIsNone(l1["fallback_from_layer_index"])
        self.assertIsNone(l1["fallback_from_layer_code"])

        self.assertTrue(l2["is_empty_fallback"])
        self.assertEqual(l2["fallback_from_layer_index"], 1)
        self.assertEqual(l2["fallback_from_layer_code"], "L1")
        self.assertFalse(l2["is_multi_component"])
        self.assertEqual(l2["merge_strategy"], "none")
        self.assertIn("沿用相邻层 L1", l2["warning"])
        self.assertAlmostEqual(l2["bbox_mm"]["width_mm"], l1["bbox_mm"]["width_mm"], delta=0.5)

        self.assertFalse(l3["is_empty_fallback"])
        self.assertIsNone(l3["warning"])

        # L1 empty (only horizontal plates at z=0 and z=60, no vertical walls in L1) must raise.
        l1_empty_stl = self.tmp_path / "l1_empty.stl"
        tris = np.array(
            [
                [[0.0, 0.0, 0.0], [40.0, 0.0, 0.0], [40.0, 40.0, 0.0]],
                [[0.0, 0.0, 60.0], [40.0, 0.0, 60.0], [40.0, 40.0, 60.0]],
            ],
            dtype=np.float32,
        )
        _write_binary_stl(l1_empty_stl, tris, "PackStudio l1 empty mm")
        with self.assertRaises(ValueError) as ctx:
            generate_scan_model_layer_plan(
                file_path=str(l1_empty_stl),
                sheet_thickness_mm=30.0,
                default_offset_mm=2.0,
            )
        self.assertIn("L1", str(ctx.exception))

    def test_minor_disconnected_island_recorded_without_convex_hull_warning(self) -> None:
        # Main block 80x80 = 6400 mm² (1% threshold = 64 mm²) + minor detached island 4x4 = 16 mm².
        minor_stl = self.tmp_path / "minor_island.stl"
        _write_boxes_stl(
            minor_stl,
            [
                (-40.0, 40.0, -40.0, 40.0, 0.0, 60.0),
                (52.0, 56.0, -2.0, 2.0, 0.0, 60.0),
            ],
            "PackStudio minor island mm",
        )
        plan = generate_scan_model_layer_plan(
            file_path=str(minor_stl),
            pose_rotation_deg=[0.0, 0.0, 0.0],
            sheet_thickness_mm=30.0,
            default_offset_mm=2.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(plan["layer_count"], 2)
        self.assertFalse(plan["multi_component_warning"])
        self.assertEqual(plan["multi_component_layers"], [])
        self.assertEqual(plan["warnings"], [])
        self.assertEqual(plan["minor_component_layers"], [1, 2])
        self.assertEqual(plan["dropped_minor_component_total"], 2)
        self.assertEqual(len(plan["diagnostic_notes"]), 2)
        for layer in plan["layers"]:
            self.assertFalse(layer["is_multi_component"])
            self.assertEqual(layer["merge_strategy"], "none")
            self.assertEqual(layer["component_count"], 2)
            self.assertEqual(layer["major_component_count"], 1)
            self.assertEqual(layer["dropped_minor_component_count"], 1)
            self.assertIsNone(layer["warning"])

    def test_scan_slice_plan_flows_into_nesting_layered_dxf_and_job_sheet(self) -> None:
        stl_path = self.tmp_path / "chain_bottle.stl"
        generate_demo_bottle_stl(str(stl_path))
        plan = generate_scan_model_layer_plan(
            file_path=str(stl_path),
            pose_rotation_deg=[0.0, 0.0, 0.0],
            sheet_thickness_mm=30.0,
            default_offset_mm=4.0,
            tolerance_mm=0.5,
        )
        nested = nest_layers_on_sheets(
            layers=plan["layers"],
            sheet_length_mm=1200.0,
            sheet_width_mm=1000.0,
            margin_mm=10.0,
            part_gap_mm=10.0,
        )
        self.assertEqual(nested["placed_count"], 8)
        self.assertEqual(nested["unplaced_count"], 0)

        dxf_path = self.tmp_path / "scan_layers.dxf"
        dxf_res = export_layered_dxf(
            output_path=str(dxf_path),
            export_mode="multi_layer",
            layers=plan["layers"],
            project_name="扫描切片瓶体",
            task_code="RP-SCAN-SLICE",
            artifact_height_mm=plan["artifact_height_mm"],
            sheet_thickness_mm=plan["sheet_thickness_mm"],
            tolerance_mm=plan["tolerance_mm"],
            material_name="EPE-DEFAULT",
            material_status="draft",
            exported_at="2026-12-17 10:00:00",
        )
        self.assertEqual(dxf_res["layer_count"], 8)
        self.assertTrue(dxf_path.is_file())

        pdf_path = self.tmp_path / "scan_job_sheet.pdf"
        pdf_res = generate_job_sheet_pdf(
            output_path=str(pdf_path),
            task_code="RP-SCAN-SLICE",
            project_name="扫描切片瓶体",
            contour_summary=None,
            layer_plan=plan,
            nesting_result=nested,
            offset_mm=4.0,
            tolerance_mm=0.5,
            generated_at="2026-12-17 10:00:00",
        )
        self.assertTrue(pdf_path.is_file())
        self.assertEqual(pdf_res["page_count"], 1)
        self.assertEqual(pdf_res["layer_count"], 8)
        self.assertTrue(pdf_res["has_sample_photo"] is False)

    def test_rpc_generate_scan_model_layer_plan(self) -> None:
        stl_path = self.tmp_path / "rpc_bottle.stl"
        generate_demo_bottle_stl(str(stl_path))
        resp, should_exit = handle_request(
            {
                "id": 901,
                "method": "generate_scan_model_layer_plan",
                "params": {
                    "file_path": str(stl_path),
                    "scale_factor": 1.0,
                    "pose_rotation_deg": [0.0, 0.0, 0.0],
                    "sheet_thickness_mm": 30.0,
                    "default_offset_mm": 3.0,
                    "tolerance_mm": 0.5,
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(resp["ok"], resp)
        result = resp["result"]
        self.assertEqual(result["layer_count"], 8)
        self.assertEqual(result["layers"][0]["scale_source"], "scan_slice")


if __name__ == "__main__":
    unittest.main()
