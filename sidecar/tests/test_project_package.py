"""Unit tests for PackStudio portable project archive (.rppack) export & unpack."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import cv2
import numpy as np

from packstudio_sidecar.contour import process_photo_contour
from packstudio_sidecar.layers import generate_layer_plan
from packstudio_sidecar.nesting import nest_layers_on_sheets
from packstudio_sidecar.project_package import export_rppack, unpack_rppack
from packstudio_sidecar.server import handle_request


def _write_sample_png(path: Path, width: int = 400, height: int = 300) -> bytes:
    img = np.full((height, width, 3), 245, dtype=np.uint8)
    cv2.rectangle(img, (90, 70), (310, 230), (35, 35, 35), thickness=-1)
    ok, encoded = cv2.imencode(".png", img)
    assert ok
    data = encoded.tobytes()
    path.write_bytes(data)
    return data


class ProjectPackageTest(unittest.TestCase):
    def test_export_and_unpack_full_rppack_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory(prefix="packstudio_rppack_test_") as tmp_str:
            tmp = Path(tmp_str)
            orig_photo = tmp / "bronze_vessel.png"
            rect_photo = tmp / "bronze_vessel_rectified.png"
            trial_photo = tmp / "trial_fit_01.png"

            orig_bytes = _write_sample_png(orig_photo, 400, 300)
            rect_bytes = _write_sample_png(rect_photo, 400, 300)
            trial_bytes = _write_sample_png(trial_photo, 200, 150)

            contour = process_photo_contour(
                image_path=str(orig_photo),
                px_per_mm=2.0,
                threshold=128,
                foreground_mode="auto",
                offset_mm=4.0,
                tolerance_mm=0.5,
            )
            layer_plan = generate_layer_plan(
                base_polyline_mm=contour["base_contour"]["polyline_mm"],
                artifact_height_mm=90.0,
                sheet_thickness_mm=30.0,
                default_offset_mm=4.0,
                tolerance_mm=0.5,
            )
            nesting = nest_layers_on_sheets(
                layers=layer_plan["layers"],
                sheet_length_mm=1200.0,
                sheet_width_mm=1000.0,
                margin_mm=10.0,
                part_gap_mm=10.0,
                kerf_mm=0.2,
                allow_rotation=True,
            )

            task = {
                "task_uid": "11111111-2222-3333-4444-555555555555",
                "task_group_uid": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "version_no": 1,
                "artifact_name": "西周青铜鼎",
                "task_code": "RP-2026-001",
                "artifact_type": "青铜器",
                "length_mm": 110.0,
                "width_mm": 80.0,
                "height_mm": 90.0,
                "weight_g": 2450.0,
                "packaging_level": "grade_1",
                "status": "finalized",
                "assignee": "张工",
                "notes": "耳部需留 4mm 缓冲间隙",
                "is_locked": True,
                "finalized_at": "2026-12-11 19:30:00",
                "finalized_by": "张工",
                "finalized_material_name": "无酸缓冲EVA-35",
                "finalized_material_status": "active",
                "finalize_forced": False,
                "finalize_override_reason": "",
            }
            design_params = {
                "name": "RP-2026-001 西周青铜鼎",
                "photo_filename": "bronze_vessel.png",
                "photo_width_px": 400,
                "photo_height_px": 300,
                "px_per_mm": 2.0,
                "threshold_value": 128,
                "foreground_mode": "auto",
                "offset_mm": 4.0,
                "tolerance_mm": 0.5,
                "contour_result_json": json.dumps(contour, ensure_ascii=False),
                "manual_control_points_json": None,
                "show_base_contour": True,
                "show_offset_contour": True,
                "show_bbox": True,
                "edit_nodes_mode": False,
                "calibration_mode": "auto",
                "board_preset": "A4",
                "marker_center_dx_mm": 240.0,
                "marker_center_dy_mm": 150.0,
                "rectified_width_px": 400,
                "rectified_height_px": 300,
                "layer_design_json": json.dumps(
                    {
                        "artifact_height_mm": 90.0,
                        "material_id": 7,
                        "sheet_thickness_mm": 30.0,
                        "export_mode": "multi_layer",
                        "plan": layer_plan,
                    },
                    ensure_ascii=False,
                ),
                "nesting_design_json": json.dumps(
                    {
                        "equipment_id": 3,
                        "sheet_length_mm": 1200.0,
                        "sheet_width_mm": 1000.0,
                        "margin_mm": 10.0,
                        "part_gap_mm": 10.0,
                        "allow_rotation": True,
                        "result": nesting,
                    },
                    ensure_ascii=False,
                ),
            }
            material = {
                "id": 7,
                "name": "无酸缓冲EVA-35",
                "material_type": "cushion",
                "grade": "EVA-35",
                "supplier": "文保材料甲",
                "density_kg_m3": 35.0,
                "thickness_specs_mm": [10.0, 20.0, 30.0, 50.0],
                "ph_value": 7.0,
                "test_report_no": "ODD-2026-01",
                "test_report_valid_until": "2029-12-31",
                "status": "active",
            }
            equipment = {
                "id": 3,
                "name": "精雕振动刀-1号",
                "equipment_type": "oscillating_knife",
                "model": "OK-2516",
                "bed_length_mm": 2500.0,
                "bed_width_mm": 1600.0,
                "max_thickness_mm": 50.0,
                "kerf_mm": 0.2,
                "output_format": "dxf",
                "status": "active",
            }
            trials = [
                {
                    "recorded_at": "2026-12-11 19:20:00",
                    "fit_rating": "good",
                    "gap_adjustment_mm": 0.5,
                    "notes": "试装贴合良好",
                    "operator": "李工",
                    "photo_path": str(trial_photo),
                    "photo_filename": "trial_fit_01.png",
                }
            ]
            audits = [
                {
                    "action": "finalized",
                    "actor": "张工",
                    "material_name": "无酸缓冲EVA-35",
                    "material_status": "active",
                    "reason": "材料已定版校验通过",
                    "details_json": None,
                    "created_at": "2026-12-11 19:30:00",
                }
            ]

            rppack_path = tmp / "RP-2026-001_v1.rppack"
            exp_res = export_rppack(
                output_path=str(rppack_path),
                task=task,
                design_params=design_params,
                material=material,
                equipment=equipment,
                trial_fittings=trials,
                audit_logs=audits,
                original_photo_path=str(orig_photo),
                rectified_photo_path=str(rect_photo),
            )

            self.assertTrue(rppack_path.is_file())
            self.assertEqual(exp_res["unit"], "mm")
            self.assertTrue(exp_res["has_original_photo"])
            self.assertTrue(exp_res["has_rectified_photo"])
            self.assertGreaterEqual(exp_res["drawing_count"], 2)  # layered + nested sheet DXF
            self.assertTrue(exp_res["has_job_sheet"])
            self.assertEqual(exp_res["trial_count"], 1)

            # Inspect ZIP structure directly
            with zipfile.ZipFile(rppack_path, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("manifest.json", names)
                self.assertIn("task/task.json", names)
                self.assertIn("task/design_params.json", names)
                self.assertIn("task/material_snapshot.json", names)
                self.assertIn("task/equipment_snapshot.json", names)
                self.assertIn("task/trial_fittings.json", names)
                self.assertIn("task/audit_logs.json", names)
                self.assertTrue(any(n.startswith("media/original/") for n in names))
                self.assertTrue(any(n.startswith("media/rectified/") for n in names))
                self.assertTrue(any(n.startswith("media/trials/") for n in names))
                self.assertTrue(any(n.startswith("drawings/") and n.endswith(".dxf") for n in names))
                pdf_entries = [n for n in names if n.startswith("job_sheet/") and n.endswith(".pdf")]
                self.assertEqual(len(pdf_entries), 1)
                self.assertTrue(zf.read(pdf_entries[0]).startswith(b"%PDF-1.4"))

            # Unpack into a clean directory and verify full lossless restore
            extract_dir = tmp / "unpacked"
            unpacked = unpack_rppack(str(rppack_path), str(extract_dir))
            self.assertEqual(unpacked["task"]["task_code"], "RP-2026-001")
            self.assertEqual(unpacked["task"]["artifact_name"], "西周青铜鼎")
            self.assertEqual(unpacked["task"]["status"], "finalized")
            self.assertTrue(unpacked["task"]["is_locked"])
            self.assertEqual(unpacked["material_snapshot"]["name"], "无酸缓冲EVA-35")
            self.assertEqual(unpacked["equipment_snapshot"]["name"], "精雕振动刀-1号")
            self.assertEqual(len(unpacked["trial_fittings"]), 1)
            self.assertEqual(unpacked["trial_fittings"][0]["fit_rating"], "good")
            self.assertEqual(len(unpacked["audit_logs"]), 1)

            self.assertEqual(Path(unpacked["extracted_original_photo_path"]).read_bytes(), orig_bytes)
            self.assertEqual(Path(unpacked["extracted_rectified_photo_path"]).read_bytes(), rect_bytes)
            self.assertEqual(
                Path(unpacked["trial_fittings"][0]["extracted_photo_path"]).read_bytes(),
                trial_bytes,
            )

    def test_unpack_rejects_corrupted_checksum_and_zip_slip(self) -> None:
        with tempfile.TemporaryDirectory(prefix="packstudio_rppack_sec_") as tmp_str:
            tmp = Path(tmp_str)
            rppack_path = tmp / "valid.rppack"
            export_rppack(
                output_path=str(rppack_path),
                task={"artifact_name": "玉璧", "task_code": "RP-0002", "version_no": 1},
                design_params={"name": "RP-0002 玉璧"},
            )

            # Tamper with task/task.json without updating manifest SHA-256
            tampered_path = tmp / "tampered.rppack"
            with zipfile.ZipFile(rppack_path, "r") as zin, zipfile.ZipFile(
                tampered_path, "w", compression=zipfile.ZIP_DEFLATED
            ) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "task/task.json":
                        data = data + b" "
                    zout.writestr(item, data)

            with self.assertRaises(ValueError):
                unpack_rppack(str(tampered_path), str(tmp / "out_tampered"))

            # Zip-slip malicious archive
            slip_path = tmp / "slip.rppack"
            with zipfile.ZipFile(slip_path, "w") as zout:
                zout.writestr("../escape.txt", b"evil")
                zout.writestr("manifest.json", json.dumps({"format": "rppack", "format_version": 1}))

            with self.assertRaises(ValueError):
                unpack_rppack(str(slip_path), str(tmp / "out_slip"))

    def test_rpc_export_and_unpack_rppack(self) -> None:
        with tempfile.TemporaryDirectory(prefix="packstudio_rppack_rpc_") as tmp_str:
            tmp = Path(tmp_str)
            out_file = tmp / "rpc_test.rppack"

            exp_resp, should_exit = handle_request(
                {
                    "id": 101,
                    "method": "export_rppack",
                    "params": {
                        "output_path": str(out_file),
                        "task": {
                            "artifact_name": "青花梅瓶",
                            "task_code": "RP-0099",
                            "version_no": 1,
                            "status": "draft",
                        },
                        "design_params": {"name": "RP-0099 青花梅瓶", "offset_mm": 3.0},
                    },
                }
            )
            self.assertFalse(should_exit)
            self.assertTrue(exp_resp["ok"], exp_resp)
            self.assertTrue(out_file.is_file())

            unp_resp, _ = handle_request(
                {
                    "id": 102,
                    "method": "unpack_rppack",
                    "params": {
                        "rppack_path": str(out_file),
                        "extract_dir": str(tmp / "rpc_unpacked"),
                    },
                }
            )
            self.assertTrue(unp_resp["ok"], unp_resp)
            self.assertEqual(unp_resp["result"]["task"]["task_code"], "RP-0099")
            self.assertEqual(unp_resp["result"]["design_params"]["offset_mm"], 3.0)

    def test_rpc_export_to_readonly_dir_returns_chinese_permission_error(self) -> None:
        import os
        import stat

        if hasattr(os, "geteuid") and os.geteuid() == 0:
            self.skipTest("Root user bypasses chmod read-only directory checks")

        with tempfile.TemporaryDirectory(prefix="packstudio_ro_test_") as tmp_str:
            ro_dir = Path(tmp_str) / "readonly_dir"
            ro_dir.mkdir()
            target_file = ro_dir / "blocked.rppack"
            if os.name == "nt":
                # On Windows, chmod(0o555) on a directory only sets FILE_ATTRIBUTE_READONLY,
                # which does not block creating files inside it. Marking the target file
                # read-only triggers a real Win32 PermissionError on atomic replace.
                target_file.write_bytes(b"locked")
                target_file.chmod(stat.S_IREAD)
            else:
                ro_dir.chmod(0o555)
            try:
                resp, _ = handle_request(
                    {
                        "id": 103,
                        "method": "export_rppack",
                        "params": {
                            "output_path": str(target_file),
                            "task": {"artifact_name": "权限测试", "task_code": "RP-PERM", "version_no": 1},
                            "design_params": {"name": "权限测试"},
                        },
                    }
                )
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["error"]["code"], "PERMISSION_DENIED")
                self.assertIn("无写入", resp["error"]["message"])
            finally:
                if os.name == "nt":
                    if target_file.exists():
                        target_file.chmod(stat.S_IWRITE | stat.S_IREAD)
                else:
                    ro_dir.chmod(0o755)


if __name__ == "__main__":
    unittest.main()
