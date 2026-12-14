"""Acceptance and unit tests for PackStudio Slice 11:
Three-view profile extraction, auto per-layer X/Y scaling with explicit fallback,
support block contours on DXF SUPPORT layer, and placement orientation record in Job Sheet PDF.
"""

from __future__ import annotations

import csv
import io
import json
import math
import tempfile
import unittest
import zipfile
from pathlib import Path

import cv2
import ezdxf
import numpy as np

from packstudio_sidecar.contour import process_photo_contour
from packstudio_sidecar.dxf_export import export_layered_dxf
from packstudio_sidecar.job_sheet import generate_job_sheet_pdf
from packstudio_sidecar.layers import generate_layer_plan
from packstudio_sidecar.nesting import export_nested_sheet_dxf, nest_layers_on_sheets
from packstudio_sidecar.outsource_pack import export_outsource_package
from packstudio_sidecar.pdf_fonts import extract_pdf_embedded_text
from packstudio_sidecar.profile import extract_height_profile
from packstudio_sidecar.project_package import export_rppack, unpack_rppack
from packstudio_sidecar.server import handle_request


def _make_tapered_bottle_view_photo(
    path: Path,
    bottom_width_mm: float,
    top_width_mm: float,
    height_mm: float,
    px_per_mm: float = 4.0,
) -> tuple[int, int]:
    """Render a clean light-background silhouette photo of an upright tapered bottle
    (wide bottom, narrow neck/top) where Y increases downward in image coordinates.
    """
    img_w = int(round((max(bottom_width_mm, top_width_mm) + 80.0) * px_per_mm))
    img_h = int(round((height_mm + 80.0) * px_per_mm))
    img = np.full((img_h, img_w, 3), 240, dtype=np.uint8)

    cx = img_w * 0.5
    y_top = 40.0 * px_per_mm
    y_bot = y_top + height_mm * px_per_mm

    # Smoothly tapered bottle profile: wide base -> belly -> shoulder -> narrow neck
    profile_fracs = [
        (0.00, top_width_mm * 0.50),       # rim (narrow)
        (0.25, top_width_mm * 0.54),       # neck
        (0.45, (top_width_mm * 0.35 + bottom_width_mm * 0.65) * 0.50),  # shoulder
        (0.75, bottom_width_mm * 0.48),    # lower belly
        (1.00, bottom_width_mm * 0.50),    # wide bottom
    ]

    left_pts = []
    right_pts = []
    for frac, half_w_mm in profile_fracs:
        y_px = y_top + frac * (y_bot - y_top)
        hw_px = half_w_mm * px_per_mm
        left_pts.append([int(round(cx - hw_px)), int(round(y_px))])
        right_pts.append([int(round(cx + hw_px)), int(round(y_px))])

    poly = np.array(left_pts + list(reversed(right_pts)), dtype=np.int32)
    cv2.fillPoly(img, [poly], (55, 72, 96))
    cv2.imwrite(str(path), img)
    return img_w, img_h


def _make_top_view_oval_mm(
    width_mm: float = 100.0,
    depth_mm: float = 80.0,
    cx: float = 100.0,
    cy: float = 100.0,
    n_pts: int = 48,
) -> list[list[float]]:
    pts: list[list[float]] = []
    for k in range(n_pts):
        theta = (2.0 * math.pi * k) / n_pts
        pts.append(
            [
                round(cx + (width_mm * 0.5) * math.cos(theta), 4),
                round(cy + (depth_mm * 0.5) * math.sin(theta), 4),
            ]
        )
    return pts


def _make_orientation_photo(path: Path) -> None:
    img = np.full((300, 420, 3), 232, dtype=np.uint8)
    cv2.rectangle(img, (130, 50), (290, 250), (85, 110, 145), -1)
    cv2.arrowedLine(img, (210, 210), (210, 90), (245, 245, 245), 6, tipLength=0.25)
    cv2.imwrite(str(path), img)


class ThreeViewAndSupportAcceptanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_tapered_bottle_three_view_auto_scaling_is_bottom_wide_top_narrow(self) -> None:
        """Acceptance criterion #1:
        A tapered bottle (narrow top 40mm, wide bottom 100mm, height 120mm)
        photographed in front & side views must yield auto-profile per-layer
        scales that strictly decrease from bottom (L1) to top (L4) ("上小下大"),
        mark layers as auto_profile, and switch edited layers to manual.
        """
        px_per_mm = 4.0
        front_path = self.tmp_path / "bottle_front.png"
        side_path = self.tmp_path / "bottle_side.png"

        # Slightly oval bottle: front 100->40mm, side 80->32mm, both 120mm tall
        _make_tapered_bottle_view_photo(front_path, 100.0, 40.0, 120.0, px_per_mm)
        _make_tapered_bottle_view_photo(side_path, 80.0, 32.0, 120.0, px_per_mm)

        front_contour = process_photo_contour(
            image_path=str(front_path),
            px_per_mm=px_per_mm,
            offset_mm=0.0,
            tolerance_mm=0.5,
        )
        side_contour = process_photo_contour(
            image_path=str(side_path),
            px_per_mm=px_per_mm,
            offset_mm=0.0,
            tolerance_mm=0.5,
        )

        front_poly = front_contour["base_contour"]["polyline_mm"]
        side_poly = side_contour["base_contour"]["polyline_mm"]

        profile = extract_height_profile(
            front_polyline_mm=front_poly,
            side_polyline_mm=side_poly,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
            top_bbox_mm={"width_mm": 100.0, "height_mm": 80.0},
        )

        self.assertTrue(profile["success"], msg=f"Unexpected failure: {profile}")
        self.assertFalse(profile["fallback_to_manual"])
        self.assertEqual(profile["mode"], "dual_view")
        self.assertEqual(profile["layer_count"], 4)
        self.assertAlmostEqual(profile["measured_height_mm"], 120.0, delta=3.0)

        layer_scales = profile["layer_scales"]
        self.assertEqual(len(layer_scales), 4)

        # Bottom layer L1 must be ~1.0; top layer L4 must be ~0.4-0.55 ("上小下大")
        sx = [ls["scale_x_ratio"] for ls in layer_scales]
        sy = [ls["scale_y_ratio"] for ls in layer_scales]
        self.assertGreater(sx[0], sx[1])
        self.assertGreater(sx[1], sx[2])
        self.assertGreater(sx[2], sx[3])
        self.assertGreater(sy[0], sy[1])
        self.assertGreater(sy[1], sy[2])
        self.assertGreater(sy[2], sy[3])
        self.assertGreater(sx[0], 0.90)
        self.assertLess(sx[3], 0.65)

        # Generate layer plan from top view contour + auto profile scales
        top_poly = _make_top_view_oval_mm(100.0, 80.0)
        plan = generate_layer_plan(
            base_polyline_mm=top_poly,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.5,
            profile_layer_scales=layer_scales,
            profile_mode=profile["mode"],
        )

        self.assertEqual(plan["layer_count"], 4)
        self.assertEqual(plan["profile_mode"], "dual_view")
        widths = [ly["bbox_mm"]["width_mm"] for ly in plan["layers"]]
        depths = [ly["bbox_mm"]["height_mm"] for ly in plan["layers"]]
        # Strictly bottom-wide, top-narrow
        self.assertGreater(widths[0], widths[1])
        self.assertGreater(widths[1], widths[2])
        self.assertGreater(widths[2], widths[3])
        self.assertGreater(depths[0], depths[1])
        self.assertGreater(depths[1], depths[2])
        self.assertGreater(depths[2], depths[3])
        for ly in plan["layers"]:
            self.assertEqual(ly["scale_source"], "auto_profile")

        # Manual override on L2 marks only L2 as manual; other layers stay auto_profile
        edited_plan = generate_layer_plan(
            base_polyline_mm=top_poly,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.5,
            profile_layer_scales=layer_scales,
            profile_mode=profile["mode"],
            layer_overrides=[
                {
                    "layer_index": 2,
                    "scale_x_ratio": 0.92,
                    "scale_y_ratio": 0.88,
                    "offset_mm": 6.0,
                    "scale_source": "manual",
                }
            ],
        )
        sources = [ly["scale_source"] for ly in edited_plan["layers"]]
        self.assertEqual(sources, ["auto_profile", "manual", "auto_profile", "auto_profile"])
        self.assertAlmostEqual(edited_plan["layers"][1]["scale_x_ratio"], 0.92, places=4)
        self.assertAlmostEqual(edited_plan["layers"][1]["scale_y_ratio"], 0.88, places=4)

        # Also verify RPC handler works end-to-end
        rpc_resp, should_exit = handle_request(
            {
                "id": 101,
                "method": "extract_height_profile",
                "params": {
                    "front_polyline_mm": front_poly,
                    "side_polyline_mm": side_poly,
                    "artifact_height_mm": 120.0,
                    "sheet_thickness_mm": 30.0,
                    "top_bbox_mm": {"width_mm": 100.0, "height_mm": 80.0},
                },
            }
        )
        self.assertFalse(should_exit)
        self.assertTrue(rpc_resp["ok"], rpc_resp)
        self.assertTrue(rpc_resp["result"]["success"])

    def test_profile_extraction_failure_explicitly_falls_back_to_manual(self) -> None:
        """Constraint check:
        When profile extraction fails (missing views, tiny contour, or severe
        front/side height inconsistency > 35%), return success=False,
        fallback_to_manual=True, and a clear Chinese failure_reason — never silent bad scales.
        """
        # Case 1: no views at all
        res_empty = extract_height_profile(
            front_polyline_mm=None,
            side_polyline_mm=None,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
        )
        self.assertFalse(res_empty["success"])
        self.assertTrue(res_empty["fallback_to_manual"])
        self.assertEqual(res_empty["layer_scales"], [])
        self.assertTrue(len(res_empty["failure_reason"]) > 5)

        # Case 2: degenerate / tiny contour (< 5mm)
        tiny_poly = [[0.0, 0.0], [2.0, 0.0], [2.0, 2.0], [0.0, 2.0]]
        res_tiny = extract_height_profile(
            front_polyline_mm=tiny_poly,
            side_polyline_mm=None,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
        )
        self.assertFalse(res_tiny["success"])
        self.assertTrue(res_tiny["fallback_to_manual"])
        self.assertIn("轮廓尺寸过小", res_tiny["failure_reason"])

        # Case 3: front height 120mm vs side height 50mm -> > 35% mismatch => explicit fail
        front_120 = [[0.0, 0.0], [80.0, 0.0], [80.0, 120.0], [0.0, 120.0]]
        side_50 = [[0.0, 0.0], [80.0, 0.0], [80.0, 50.0], [0.0, 50.0]]
        res_mismatch = extract_height_profile(
            front_polyline_mm=front_120,
            side_polyline_mm=side_50,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
        )
        self.assertFalse(res_mismatch["success"])
        self.assertTrue(res_mismatch["fallback_to_manual"])
        self.assertEqual(res_mismatch["layer_scales"], [])
        self.assertIn("超出 35% 容许上限", res_mismatch["failure_reason"])

        # Case 4: moderate 20% height difference -> succeeds with warning
        side_96 = [[0.0, 0.0], [70.0, 0.0], [70.0, 96.0], [0.0, 96.0]]
        res_warn = extract_height_profile(
            front_polyline_mm=front_120,
            side_polyline_mm=side_96,
            artifact_height_mm=120.0,
            sheet_thickness_mm=30.0,
        )
        self.assertTrue(res_warn["success"])
        self.assertTrue(any("偏差" in w for w in res_warn["warnings"]))

    def test_support_blocks_export_to_dxf_support_layer_in_all_modes(self) -> None:
        """Acceptance criterion #2:
        Support blocks (rect, circle, polygon) added to a layer must be exported
        into a dedicated SUPPORT CAD layer as valid closed polylines in multi_layer,
        per_file, and nested_sheet DXF outputs.
        """
        top_poly = _make_top_view_oval_mm(120.0, 90.0)
        support_blocks_l1 = [
            {
                "id": "sup-1",
                "name": "底部矩形托块",
                "shape": "rect",
                "center_x_mm": 90.0,
                "center_y_mm": 100.0,
                "width_mm": 30.0,
                "height_mm": 18.0,
                "assembly_order": 1,
                "notes": "承托器足底圈",
            },
            {
                "id": "sup-2",
                "name": "侧面圆形靠垫",
                "shape": "circle",
                "center_x_mm": 135.0,
                "center_y_mm": 100.0,
                "radius_mm": 12.0,
                "assembly_order": 2,
                "notes": "防晃动定位",
            },
        ]
        support_blocks_l2 = [
            {
                "id": "sup-3",
                "name": "颈部异形支撑",
                "shape": "polygon",
                "points_mm": [
                    [70.0, 80.0],
                    [95.0, 80.0],
                    [100.0, 96.0],
                    [65.0, 96.0],
                ],
                "assembly_order": 3,
                "notes": "托住细颈拐点",
            }
        ]

        plan = generate_layer_plan(
            base_polyline_mm=top_poly,
            artifact_height_mm=60.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.5,
            layer_overrides=[
                {"layer_index": 1, "support_blocks": support_blocks_l1},
                {"layer_index": 2, "support_blocks": support_blocks_l2},
            ],
        )

        self.assertEqual(len(plan["layers"][0]["support_blocks"]), 2)
        self.assertEqual(len(plan["layers"][1]["support_blocks"]), 1)

        # 1) Multi-layer DXF
        multi_path = self.tmp_path / "support_multi.dxf"
        multi_res = export_layered_dxf(
            output_path=str(multi_path),
            export_mode="multi_layer",
            layers=plan["layers"],
            project_name="青花梅瓶",
            task_code="PS-0011",
            artifact_height_mm=60.0,
            sheet_thickness_mm=30.0,
            tolerance_mm=0.5,
        )
        self.assertTrue(multi_path.is_file())
        self.assertEqual(multi_res["total_support_block_count"], 3)

        doc_multi = ezdxf.readfile(str(multi_path))
        self.assertFalse(doc_multi.audit().has_errors)
        self.assertIn("SUPPORT", doc_multi.layers)
        support_entities = [
            e for e in doc_multi.modelspace() if e.dxf.layer == "SUPPORT" and e.dxftype() == "LWPOLYLINE"
        ]
        self.assertEqual(len(support_entities), 3)
        for ent in support_entities:
            self.assertTrue(ent.closed)

        # 2) Per-file DXF
        per_file_base = self.tmp_path / "support_single.dxf"
        per_res = export_layered_dxf(
            output_path=str(per_file_base),
            export_mode="per_file",
            layers=plan["layers"],
            project_name="青花梅瓶",
            task_code="PS-0011",
            artifact_height_mm=60.0,
            sheet_thickness_mm=30.0,
            tolerance_mm=0.5,
        )
        self.assertEqual(len(per_res["output_files"]), 2)
        doc_l1 = ezdxf.readfile(per_res["output_files"][0])
        self.assertFalse(doc_l1.audit().has_errors)
        self.assertIn("SUPPORT", doc_l1.layers)
        l1_sup = [e for e in doc_l1.modelspace() if e.dxf.layer == "SUPPORT"]
        self.assertEqual(len(l1_sup), 2)

        # 3) Nested sheet DXF
        nesting = nest_layers_on_sheets(
            layers=plan["layers"],
            sheet_length_mm=1000.0,
            sheet_width_mm=600.0,
            part_gap_mm=10.0,
            margin_mm=10.0,
        )
        self.assertEqual(nesting["sheet_count"], 1)
        nested_path = self.tmp_path / "support_nested.dxf"
        export_nested_sheet_dxf(
            output_path=str(nested_path),
            nesting_result=nesting,
            project_name="青花梅瓶",
            task_code="PS-0011",
        )
        doc_nested = ezdxf.readfile(str(nested_path))
        self.assertFalse(doc_nested.audit().has_errors)
        self.assertIn("SUPPORT", doc_nested.layers)
        nested_sup = [
            e for e in doc_nested.modelspace() if e.dxf.layer == "SUPPORT" and e.dxftype() == "LWPOLYLINE"
        ]
        self.assertEqual(len(nested_sup), 3)

    def test_orientation_record_and_support_blocks_in_job_sheet_outsource_and_rppack(self) -> None:
        """Acceptance criterion #3:
        Placement orientation record (notes + photo + decided_by + conservator disclaimer)
        and support block positions & assembly order appear on the single-page A4 Job Sheet PDF,
        in Outsource ZIP BOM, and survive .rppack packaging.
        """
        top_poly = _make_top_view_oval_mm(100.0, 80.0)
        orientation_photo = self.tmp_path / "orientation_ref.png"
        front_photo = self.tmp_path / "front_ref.png"
        side_photo = self.tmp_path / "side_ref.png"
        _make_orientation_photo(orientation_photo)
        _make_tapered_bottle_view_photo(front_photo, 100.0, 40.0, 90.0)
        _make_tapered_bottle_view_photo(side_photo, 80.0, 32.0, 90.0)

        plan = generate_layer_plan(
            base_polyline_mm=top_poly,
            artifact_height_mm=90.0,
            sheet_thickness_mm=30.0,
            default_offset_mm=5.0,
            tolerance_mm=0.5,
            layer_overrides=[
                {
                    "layer_index": 1,
                    "scale_x_ratio": 1.0,
                    "scale_y_ratio": 1.0,
                    "scale_source": "auto_profile",
                    "support_blocks": [
                        {
                            "id": "sup-a",
                            "label": "S1",
                            "shape": "rect",
                            "center_x_mm": 100.0,
                            "center_y_mm": 100.0,
                            "width_mm": 28.0,
                            "height_mm": 16.0,
                            "assembly_order": 1,
                            "notes": "先垫底层",
                        }
                    ],
                },
                {
                    "layer_index": 3,
                    "scale_x_ratio": 0.55,
                    "scale_y_ratio": 0.52,
                    "scale_source": "manual",
                    "support_blocks": [
                        {
                            "id": "sup-b",
                            "label": "S2",
                            "shape": "circle",
                            "center_x_mm": 100.0,
                            "center_y_mm": 100.0,
                            "radius_mm": 10.0,
                            "assembly_order": 2,
                            "notes": "最后轻靠",
                        }
                    ],
                },
            ],
        )

        contour_summary = {
            "unit": "mm",
            "offset_mm": 5.0,
            "tolerance_mm": 0.5,
            "px_per_mm": 4.0,
            "base_contour": {
                "bbox_mm": {
                    "min_x_mm": 50.0,
                    "min_y_mm": 60.0,
                    "max_x_mm": 150.0,
                    "max_y_mm": 140.0,
                    "width_mm": 100.0,
                    "height_mm": 80.0,
                },
                "obb_mm": {"length_mm": 100.0, "width_mm": 80.0, "angle_deg": 0.0},
                "area_mm2": 6280.0,
                "perimeter_mm": 284.0,
                "polyline_mm": top_poly,
            },
            "offset_contour": {
                "bbox_mm": plan["layers"][0]["bbox_mm"],
                "area_mm2": plan["layers"][0]["area_mm2"],
                "perimeter_mm": plan["layers"][0]["perimeter_mm"],
                "polyline_mm": plan["layers"][0]["polyline_mm"],
            },
        }
        orientation_record = {
            "orientation_notes": "正立摆放，器口朝上，青花开光面朝向箱体正面",
            "orientation_decided_by": "王修复师（文保科技部）",
            "orientation_photo_path": str(orientation_photo),
            "orientation_photo_filename": orientation_photo.name,
        }

        pdf_path = self.tmp_path / "jobsheet_three_view.pdf"
        pdf_res = generate_job_sheet_pdf(
            output_path=str(pdf_path),
            task_code="PS-0011",
            project_name="青花梅瓶（三视图验收）",
            contour_summary=contour_summary,
            material={
                "name": "EPE-30",
                "density_kg_m3": 30.0,
                "thickness_specs_mm": [30.0],
                "sheet_length_mm": 1000.0,
                "sheet_width_mm": 600.0,
                "status": "active",
            },
            equipment={
                "name": "振动刀-默认",
                "cutting_method": "oscillating_knife",
                "kerf_mm": 0.2,
                "min_feature_mm": 5.0,
            },
            layer_plan=plan,
            nesting_result=None,
            offset_mm=5.0,
            tolerance_mm=0.5,
            calibration_mode="manual",
            px_per_mm=4.0,
            orientation_record=orientation_record,
        )

        self.assertTrue(pdf_path.is_file())
        self.assertEqual(pdf_res["page_count"], 1)
        self.assertTrue(pdf_res["has_orientation_record"])
        self.assertTrue(pdf_res["has_orientation_photo"])
        self.assertEqual(pdf_res["support_block_count"], 2)

        text = extract_pdf_embedded_text(pdf_path.read_bytes())
        self.assertIn("摆放朝向记录", text)
        self.assertIn("由文物保护人员决定", text)
        self.assertIn("不提供朝向建议", text)
        self.assertIn("王修复师", text)
        self.assertIn("正立摆放", text)
        self.assertIn("SUPPORT", text)
        self.assertIn("#1", text)
        self.assertIn("#2", text)
        self.assertIn("先垫底层", text)
        self.assertIn("最后轻靠", text)
        self.assertIn("L1·S1", text)
        self.assertIn("L3·S2", text)

        # Outsource ZIP BOM includes orientation_record & support_blocks
        zip_path = self.tmp_path / "outsource_three_view.zip"
        export_outsource_package(
            output_path=str(zip_path),
            task_code="PS-0011",
            project_name="青花梅瓶（三视图验收）",
            contour_summary=contour_summary,
            material={"name": "EPE-30", "status": "active", "thickness_specs_mm": [30.0]},
            equipment={"name": "振动刀-默认", "cutting_method": "oscillating_knife"},
            layer_plan=plan,
            nesting_result=None,
            offset_mm=5.0,
            tolerance_mm=0.5,
            calibration_mode="manual",
            px_per_mm=4.0,
            orientation_record=orientation_record,
        )
        with zipfile.ZipFile(zip_path, "r") as zf:
            bom_json_name = [n for n in zf.namelist() if n.startswith("bom/") and n.endswith(".json")][0]
            bom_data = json.loads(zf.read(bom_json_name).decode("utf-8"))
            self.assertEqual(
                bom_data["orientation_record"]["orientation_decided_by"],
                "王修复师（文保科技部）",
            )
            total_bom_supports = sum(
                len(lyr.get("support_blocks") or [])
                for lyr in bom_data["layer_summary"]["layers"]
            )
            self.assertEqual(total_bom_supports, 2)
            bom_csv_name = [n for n in zf.namelist() if n.startswith("bom/") and n.endswith(".csv")][0]
            csv_text = zf.read(bom_csv_name).decode("utf-8-sig")
            rows = list(csv.reader(io.StringIO(csv_text)))
            flat = "\n".join(",".join(r) for r in rows)
            self.assertIn("由文物保护人员决定", flat)
            self.assertIn("SUPPORT", flat)

        # .rppack export & unpack preserves front, side, and orientation photos
        rppack_path = self.tmp_path / "PS-0011.rppack"
        export_rppack(
            output_path=str(rppack_path),
            task={
                "task_uid": "uid-three-view-01",
                "version_group_uid": "grp-three-view-01",
                "version_no": 1,
                "task_code": "PS-0011",
                "artifact_name": "青花梅瓶",
                "orientation_notes": orientation_record["orientation_notes"],
                "orientation_decided_by": orientation_record["orientation_decided_by"],
                "orientation_photo_path": str(orientation_photo),
                "orientation_photo_filename": orientation_photo.name,
            },
            design_params={
                "name": "青花梅瓶",
                "offset_mm": 5.0,
                "tolerance_mm": 0.5,
                "calibration_mode": "manual",
                "px_per_mm": 4.0,
                "front_photo_path": str(front_photo),
                "front_photo_filename": front_photo.name,
                "side_photo_path": str(side_photo),
                "side_photo_filename": side_photo.name,
                "contour_json": json.dumps(contour_summary, ensure_ascii=False),
                "layer_plan_json": json.dumps(plan, ensure_ascii=False),
            },
            material={"name": "EPE-30", "status": "active", "thickness_specs_mm": [30.0]},
            equipment={"name": "振动刀-默认", "cutting_method": "oscillating_knife"},
            trial_fittings=[],
            audit_logs=[],
        )

        unpack_dir = self.tmp_path / "unpacked"
        unpacked = unpack_rppack(str(rppack_path), str(unpack_dir))
        self.assertTrue(Path(unpacked["extracted_front_photo_path"]).is_file())
        self.assertTrue(Path(unpacked["extracted_side_photo_path"]).is_file())
        self.assertTrue(Path(unpacked["extracted_orientation_photo_path"]).is_file())
        self.assertEqual(
            unpacked["task"]["orientation_decided_by"],
            "王修复师（文保科技部）",
        )


if __name__ == "__main__":
    unittest.main()
