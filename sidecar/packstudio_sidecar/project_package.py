"""Portable local project archive (.rppack) exporter & importer for PackStudio.

A ``.rppack`` file is a standard ZIP container holding:
- ``manifest.json`` — format metadata, task summary, content map, and SHA-256 checksums
- ``task/task.json`` — artifact & task metadata, version, status, lock & finalization audit fields
- ``task/design_params.json`` — full capture/calibration/contour/layer/nesting parameters (mm)
- ``task/material_snapshot.json`` — bound material profile snapshot for cross-machine restore
- ``task/equipment_snapshot.json`` — bound equipment profile snapshot for cross-machine restore
- ``task/trial_fittings.json`` — trial fitting records (rating, gap adjustment mm, notes, photo refs)
- ``task/audit_logs.json`` — immutable audit trail (including unfinalized material override reason)
- ``media/original/...`` — original orthophoto (lossless copy)
- ``media/rectified/...`` — perspective-rectified orthophoto (if available)
- ``media/trials/...`` — uploaded trial fitting photos (if any)
- ``drawings/...`` — generated DXF drawings (layered / nested / contour, mm)
- ``job_sheet/...`` — generated single-page A4 Job Sheet PDF

All physical dimensions are strictly in millimetres (mm).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Mapping, Sequence

from . import SERVICE_NAME, __version__
from .dxf_export import (
    DEFAULT_DXF_CHORD_TOLERANCE_MM,
    MATERIAL_UNFINALIZED_TAG,
    _is_material_unfinalized,
    _sanitize_filename_stem,
    export_contour_dxf,
    export_layered_dxf,
)
from .job_sheet import generate_job_sheet_pdf
from .nesting import export_nested_sheet_dxf

RPPACK_FORMAT = "rppack"
RPPACK_FORMAT_VERSION = 1
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png"}


def _normalize_rppack_output_path(output_path: str) -> Path:
    raw = str(output_path).strip()
    if not raw:
        raise ValueError("output_path must not be empty.")
    path = Path(raw).expanduser()
    if path.suffix.lower() != ".rppack":
        path = path.with_suffix(".rppack")
    if not path.parent.exists():
        raise FileNotFoundError(f"导出目录不存在：{path.parent}")
    return path


def _safe_filename(raw_name: str | None, fallback: str) -> str:
    candidate = Path(str(raw_name or "")).name.strip()
    if not candidate:
        return fallback
    stem = _sanitize_filename_stem(Path(candidate).stem, fallback=Path(fallback).stem)
    ext = Path(candidate).suffix.lower()
    if not ext or len(ext) > 10:
        ext = Path(fallback).suffix.lower()
    return f"{stem}{ext}"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_optional_json(raw: Any) -> Any:
    if raw is None:
        return None
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        trimmed = raw.strip()
        if not trimmed:
            return None
        try:
            return json.loads(trimmed)
        except json.JSONDecodeError:
            return None
    return None


def _validate_archive_member_path(member_name: str) -> PurePosixPath:
    if "\x00" in member_name or "\\" in member_name:
        raise ValueError(f"非法的归档文件路径：{member_name!r}")
    p = PurePosixPath(member_name)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"检测到路径穿越风险，拒绝解包：{member_name!r}")
    if any(part.endswith(":") for part in p.parts):
        raise ValueError(f"检测到非法盘符路径，拒绝解包：{member_name!r}")
    return p


def _strip_machine_paths_from_design(design_params: Mapping[str, Any]) -> dict[str, Any]:
    """Produce portable design_params dict with machine-specific absolute paths removed."""
    cleaned = dict(design_params)
    cleaned.pop("photo_path", None)
    cleaned.pop("rectified_photo_path", None)
    cleaned.pop("front_photo_path", None)
    cleaned.pop("side_photo_path", None)
    return cleaned


def export_rppack(
    output_path: str,
    task: Mapping[str, Any],
    design_params: Mapping[str, Any],
    material: Mapping[str, Any] | None = None,
    equipment: Mapping[str, Any] | None = None,
    trial_fittings: Sequence[Mapping[str, Any]] | None = None,
    audit_logs: Sequence[Mapping[str, Any]] | None = None,
    original_photo_path: str | None = None,
    rectified_photo_path: str | None = None,
    chord_tolerance_mm: float = DEFAULT_DXF_CHORD_TOLERANCE_MM,
    exported_at: str | None = None,
) -> dict[str, Any]:
    """Export a complete self-contained ``.rppack`` project archive (ZIP container)."""
    dest_path = _normalize_rppack_output_path(output_path)

    task_code = str(task.get("task_code") or "PS-0001").strip() or "PS-0001"
    artifact_name = str(task.get("artifact_name") or design_params.get("name") or "未命名文物").strip()
    version_no = int(task.get("version_no") or 1)
    safe_time = (
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not exported_at or not str(exported_at).strip()
        else str(exported_at).strip()
    )

    mat = dict(material) if material else None
    eq = dict(equipment) if equipment else None
    mat_name = str((mat or {}).get("name") or "EPE-DEFAULT")
    mat_status = str((mat or {}).get("status") or "draft")
    is_unfinalized = _is_material_unfinalized(mat_status)
    eq_name = str((eq or {}).get("name") or "振动刀-默认")

    prefix = _sanitize_filename_stem(f"{task_code}_{artifact_name}_v{version_no}", fallback="packstudio_task")
    unfinalized_suffix = f"_{MATERIAL_UNFINALIZED_TAG}" if is_unfinalized else ""

    contour_summary = _parse_optional_json(design_params.get("contour_result_json"))
    layer_design = _parse_optional_json(design_params.get("layer_design_json"))
    nesting_design = _parse_optional_json(design_params.get("nesting_design_json"))
    layer_plan = layer_design.get("plan") if isinstance(layer_design, dict) else None
    nesting_result = nesting_design.get("result") if isinstance(nesting_design, dict) else None
    box_design = _parse_optional_json(task.get("box_design_json"))

    offset_mm = float(design_params.get("offset_mm") or 0.0)
    tolerance_mm = float(design_params.get("tolerance_mm") or 0.5)
    calibration_mode = str(design_params.get("calibration_mode") or "auto")
    raw_px = design_params.get("px_per_mm")
    px_per_mm = float(raw_px) if raw_px is not None else None

    # Entries to bundle: list of (archive_path, source_file_path_or_bytes)
    staged_entries: list[tuple[str, Path | bytes]] = []
    file_records: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="packstudio_rppack_") as tmp_dir_str:
        tmp_dir = Path(tmp_dir_str)
        drawings_dir = tmp_dir / "drawings"
        job_sheet_dir = tmp_dir / "job_sheet"
        drawings_dir.mkdir()
        job_sheet_dir.mkdir()

        # 1. Media: original photo & perspective-rectified photo
        orig_archive_path: str | None = None
        if original_photo_path:
            orig_src = Path(original_photo_path)
            if orig_src.is_file():
                orig_name = _safe_filename(
                    design_params.get("photo_filename") or orig_src.name,
                    f"original{orig_src.suffix.lower() or '.png'}",
                )
                orig_archive_path = f"media/original/{orig_name}"
                staged_entries.append((orig_archive_path, orig_src))

        rect_archive_path: str | None = None
        if rectified_photo_path:
            rect_src = Path(rectified_photo_path)
            if rect_src.is_file():
                rect_name = _safe_filename(
                    rect_src.name,
                    "rectified.png",
                )
                rect_archive_path = f"media/rectified/{rect_name}"
                staged_entries.append((rect_archive_path, rect_src))

        front_archive_path: str | None = None
        raw_front_path = design_params.get("front_photo_path")
        if raw_front_path:
            front_src = Path(str(raw_front_path))
            if front_src.is_file():
                front_name = _safe_filename(
                    design_params.get("front_photo_filename") or front_src.name,
                    f"front{front_src.suffix.lower() or '.png'}",
                )
                front_archive_path = f"media/front/{front_name}"
                staged_entries.append((front_archive_path, front_src))

        side_archive_path: str | None = None
        raw_side_path = design_params.get("side_photo_path")
        if raw_side_path:
            side_src = Path(str(raw_side_path))
            if side_src.is_file():
                side_name = _safe_filename(
                    design_params.get("side_photo_filename") or side_src.name,
                    f"side{side_src.suffix.lower() or '.png'}",
                )
                side_archive_path = f"media/side/{side_name}"
                staged_entries.append((side_archive_path, side_src))

        orientation_archive_path: str | None = None
        raw_orient_path = task.get("orientation_photo_path")
        if raw_orient_path:
            orient_src = Path(str(raw_orient_path))
            if orient_src.is_file():
                orient_name = _safe_filename(
                    task.get("orientation_photo_filename") or orient_src.name,
                    f"orientation{orient_src.suffix.lower() or '.png'}",
                )
                orientation_archive_path = f"media/orientation/{orient_name}"
                staged_entries.append((orientation_archive_path, orient_src))

        # 2. Media & metadata: trial fitting records
        portable_trials: list[dict[str, Any]] = []
        trial_photo_manifest: list[dict[str, Any]] = []
        for idx, trial in enumerate(trial_fittings or [], start=1):
            t_copy = {
                "recorded_at": str(trial.get("recorded_at") or ""),
                "fit_rating": str(trial.get("fit_rating") or "good"),
                "gap_adjustment_mm": float(trial.get("gap_adjustment_mm") or 0.0),
                "notes": str(trial.get("notes") or ""),
                "operator": str(trial.get("operator") or ""),
                "photo_filename": trial.get("photo_filename"),
                "photo_archive_path": None,
            }
            t_photo = trial.get("photo_path")
            if t_photo:
                t_src = Path(str(t_photo))
                if t_src.is_file():
                    safe_t_name = _safe_filename(
                        trial.get("photo_filename") or t_src.name,
                        f"trial_{idx}{t_src.suffix.lower() or '.png'}",
                    )
                    t_arch = f"media/trials/trial_{idx:02d}_{safe_t_name}"
                    t_copy["photo_archive_path"] = t_arch
                    t_copy["photo_filename"] = trial.get("photo_filename") or safe_t_name
                    staged_entries.append((t_arch, t_src))
                    trial_photo_manifest.append(
                        {
                            "index": idx,
                            "archive_path": t_arch,
                            "filename": t_copy["photo_filename"],
                        }
                    )
            portable_trials.append(t_copy)

        # 3. Drawings (DXF files generated from current design state, mm)
        drawing_archive_paths: list[str] = []
        layers_list = list((layer_plan or {}).get("layers") or []) if isinstance(layer_plan, dict) else []
        if layers_list:
            layered_dxf_path = drawings_dir / f"{prefix}_分层{unfinalized_suffix}.dxf"
            export_layered_dxf(
                output_path=str(layered_dxf_path),
                export_mode="multi_layer",
                layers=layers_list,
                project_name=artifact_name,
                task_code=task_code,
                artifact_height_mm=float(layer_plan.get("artifact_height_mm", 90.0)),
                sheet_thickness_mm=float(layer_plan.get("sheet_thickness_mm", 30.0)),
                tolerance_mm=tolerance_mm,
                chord_tolerance_mm=float(chord_tolerance_mm),
                material_name=mat_name,
                material_status=mat_status,
                exported_at=safe_time,
            )
            arch = f"drawings/{layered_dxf_path.name}"
            staged_entries.append((arch, layered_dxf_path))
            drawing_archive_paths.append(arch)

            if isinstance(nesting_result, dict) and nesting_result.get("sheets"):
                nested_res = export_nested_sheet_dxf(
                    output_path=str(drawings_dir),
                    nesting_result=nesting_result,
                    project_name=artifact_name,
                    task_code=task_code,
                    material_name=mat_name,
                    material_status=mat_status,
                    equipment_name=eq_name,
                    chord_tolerance_mm=float(chord_tolerance_mm),
                    exported_at=safe_time,
                )
                for fpath in nested_res["output_files"]:
                    fp = Path(fpath)
                    arch = f"drawings/{fp.name}"
                    staged_entries.append((arch, fp))
                    drawing_archive_paths.append(arch)
        elif isinstance(contour_summary, dict):
            target_c = contour_summary.get("offset_contour") or contour_summary.get("base_contour")
            if isinstance(target_c, dict) and target_c.get("polyline_mm"):
                single_dxf_path = drawings_dir / f"{prefix}_轮廓{unfinalized_suffix}.dxf"
                export_contour_dxf(
                    output_path=str(single_dxf_path),
                    polyline_mm=target_c["polyline_mm"],
                    project_name=artifact_name,
                    task_code=task_code,
                    offset_mm=offset_mm,
                    tolerance_mm=tolerance_mm,
                    chord_tolerance_mm=float(chord_tolerance_mm),
                    material_name=mat_name,
                    material_status=mat_status,
                    exported_at=safe_time,
                )
                arch = f"drawings/{single_dxf_path.name}"
                staged_entries.append((arch, single_dxf_path))
                drawing_archive_paths.append(arch)

        # 4. Job Sheet PDF (single-page A4)
        report_photo_path = (
            rectified_photo_path
            if calibration_mode == "auto" and rectified_photo_path and Path(rectified_photo_path).is_file()
            else original_photo_path
        )
        job_sheet_archive_path: str | None = None
        pdf_path = job_sheet_dir / f"{prefix}_作业单{unfinalized_suffix}.pdf"
        task_material_cost = (
            {
                "material_area_mm2": task.get("material_area_mm2"),
                "unit_price_cny_m2": task.get("material_unit_price_cny_m2"),
                "material_cost_cny": task.get("material_cost_cny"),
                "batch_code": task.get("cost_source_batch_code") or "",
            }
            if task.get("material_area_mm2") is not None or task.get("material_cost_cny") is not None
            else None
        )
        orientation_record = (
            {
                "orientation_notes": str(task.get("orientation_notes") or ""),
                "orientation_decided_by": str(task.get("orientation_decided_by") or ""),
                "orientation_photo_path": str(raw_orient_path) if raw_orient_path else None,
                "orientation_photo_filename": task.get("orientation_photo_filename"),
            }
            if (
                str(task.get("orientation_notes") or "").strip()
                or str(task.get("orientation_decided_by") or "").strip()
                or raw_orient_path
            )
            else None
        )
        generate_job_sheet_pdf(
            output_path=str(pdf_path),
            task_code=task_code,
            project_name=artifact_name,
            photo_path=report_photo_path if report_photo_path and Path(report_photo_path).is_file() else None,
            photo_filename=design_params.get("photo_filename"),
            contour_summary=contour_summary if isinstance(contour_summary, dict) else None,
            material=mat,
            equipment=eq,
            layer_plan=layer_plan if isinstance(layer_plan, dict) else None,
            nesting_result=nesting_result if isinstance(nesting_result, dict) else None,
            box_design=box_design if isinstance(box_design, dict) else None,
            material_cost=task_material_cost,
            orientation_record=orientation_record,
            offset_mm=offset_mm,
            tolerance_mm=tolerance_mm,
            chord_tolerance_mm=float(chord_tolerance_mm),
            calibration_mode=calibration_mode,
            px_per_mm=px_per_mm,
            generated_at=safe_time,
        )
        job_sheet_archive_path = f"job_sheet/{pdf_path.name}"
        staged_entries.append((job_sheet_archive_path, pdf_path))

        # 5. Structured JSON payloads inside task/
        task_payload = {
            "task_uid": str(task.get("task_uid") or ""),
            "task_group_uid": str(task.get("task_group_uid") or ""),
            "version_no": version_no,
            "artifact_name": artifact_name,
            "task_code": task_code,
            "artifact_type": str(task.get("artifact_type") or ""),
            "length_mm": task.get("length_mm"),
            "width_mm": task.get("width_mm"),
            "height_mm": task.get("height_mm"),
            "weight_g": task.get("weight_g"),
            "packaging_level": str(task.get("packaging_level") or "grade_2"),
            "status": str(task.get("status") or "draft"),
            "assignee": str(task.get("assignee") or ""),
            "notes": str(task.get("notes") or ""),
            "is_locked": bool(task.get("is_locked", False)),
            "finalized_at": task.get("finalized_at"),
            "finalized_by": str(task.get("finalized_by") or ""),
            "finalized_material_name": str(task.get("finalized_material_name") or ""),
            "finalized_material_status": str(task.get("finalized_material_status") or ""),
            "finalize_forced": bool(task.get("finalize_forced", False)),
            "finalize_override_reason": str(task.get("finalize_override_reason") or ""),
            "box_design_json": task.get("box_design_json"),
            "unit_outer_length_mm": task.get("unit_outer_length_mm"),
            "unit_outer_width_mm": task.get("unit_outer_width_mm"),
            "unit_outer_height_mm": task.get("unit_outer_height_mm"),
            "unit_inner_length_mm": task.get("unit_inner_length_mm"),
            "unit_inner_width_mm": task.get("unit_inner_width_mm"),
            "unit_inner_height_mm": task.get("unit_inner_height_mm"),
            "box_type": str(task.get("box_type") or ""),
            "label_orientation": str(task.get("label_orientation") or "this_way_up"),
            "label_fragile": bool(task.get("label_fragile", True)),
            "material_area_mm2": task.get("material_area_mm2"),
            "material_cost_cny": task.get("material_cost_cny"),
            "material_unit_price_cny_m2": task.get("material_unit_price_cny_m2"),
            "cost_material_name": str(task.get("cost_material_name") or ""),
            "cost_sheet_thickness_mm": task.get("cost_sheet_thickness_mm"),
            "cost_source_batch_code": str(task.get("cost_source_batch_code") or ""),
            "cost_updated_at": task.get("cost_updated_at"),
            "orientation_notes": str(task.get("orientation_notes") or ""),
            "orientation_decided_by": str(task.get("orientation_decided_by") or ""),
            "orientation_photo_filename": task.get("orientation_photo_filename"),
            "created_at": str(task.get("created_at") or ""),
            "updated_at": str(task.get("updated_at") or ""),
        }
        design_payload = _strip_machine_paths_from_design(design_params)
        audit_payload = [
            {
                "action": str(log.get("action") or ""),
                "actor": str(log.get("actor") or ""),
                "material_name": str(log.get("material_name") or ""),
                "material_status": str(log.get("material_status") or ""),
                "reason": str(log.get("reason") or ""),
                "details_json": log.get("details_json"),
                "created_at": str(log.get("created_at") or ""),
            }
            for log in (audit_logs or [])
        ]

        staged_entries.append(
            ("task/task.json", json.dumps(task_payload, ensure_ascii=False, indent=2).encode("utf-8"))
        )
        staged_entries.append(
            (
                "task/design_params.json",
                json.dumps(design_payload, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        )
        if mat is not None:
            staged_entries.append(
                (
                    "task/material_snapshot.json",
                    json.dumps(mat, ensure_ascii=False, indent=2).encode("utf-8"),
                )
            )
        if eq is not None:
            staged_entries.append(
                (
                    "task/equipment_snapshot.json",
                    json.dumps(eq, ensure_ascii=False, indent=2).encode("utf-8"),
                )
            )
        staged_entries.append(
            (
                "task/trial_fittings.json",
                json.dumps(portable_trials, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        )
        staged_entries.append(
            (
                "task/audit_logs.json",
                json.dumps(audit_payload, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        )

        # Compute SHA-256 and sizes for manifest integrity records
        for arch_path, source in staged_entries:
            if isinstance(source, bytes):
                size_bytes = len(source)
                digest = _sha256_bytes(source)
            else:
                size_bytes = source.stat().st_size
                digest = _sha256_file(source)
            file_records.append(
                {
                    "path": arch_path,
                    "size_bytes": size_bytes,
                    "sha256": digest,
                }
            )

        manifest = {
            "format": RPPACK_FORMAT,
            "format_version": RPPACK_FORMAT_VERSION,
            "app": "PackStudio",
            "service": SERVICE_NAME,
            "app_version": __version__,
            "unit": "mm",
            "exported_at": safe_time,
            "task_summary": {
                "task_uid": task_payload["task_uid"],
                "task_group_uid": task_payload["task_group_uid"],
                "version_no": version_no,
                "task_code": task_code,
                "artifact_name": artifact_name,
                "artifact_type": task_payload["artifact_type"],
                "status": task_payload["status"],
                "is_locked": task_payload["is_locked"],
                "assignee": task_payload["assignee"],
                "packaging_level": task_payload["packaging_level"],
                "length_mm": task_payload["length_mm"],
                "width_mm": task_payload["width_mm"],
                "height_mm": task_payload["height_mm"],
                "weight_g": task_payload["weight_g"],
                "unit_outer_length_mm": task_payload["unit_outer_length_mm"],
                "unit_outer_width_mm": task_payload["unit_outer_width_mm"],
                "unit_outer_height_mm": task_payload["unit_outer_height_mm"],
                "box_type": task_payload["box_type"],
            },
            "material_summary": (
                {
                    "name": mat.get("name"),
                    "status": mat.get("status"),
                    "material_type": mat.get("material_type"),
                    "grade": mat.get("grade"),
                }
                if mat
                else None
            ),
            "equipment_summary": (
                {
                    "name": eq.get("name"),
                    "equipment_type": eq.get("equipment_type"),
                    "output_format": eq.get("output_format"),
                }
                if eq
                else None
            ),
            "contents": {
                "task_json": "task/task.json",
                "design_params_json": "task/design_params.json",
                "material_snapshot_json": "task/material_snapshot.json" if mat is not None else None,
                "equipment_snapshot_json": "task/equipment_snapshot.json" if eq is not None else None,
                "trial_fittings_json": "task/trial_fittings.json",
                "audit_logs_json": "task/audit_logs.json",
                "original_photo": orig_archive_path,
                "rectified_photo": rect_archive_path,
                "front_photo": front_archive_path,
                "side_photo": side_archive_path,
                "orientation_photo": orientation_archive_path,
                "trial_photos": trial_photo_manifest,
                "drawings": drawing_archive_paths,
                "job_sheet_pdf": job_sheet_archive_path,
            },
            "files": file_records,
        }

        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")

        # Write atomically via temp file in destination directory
        tmp_zip = dest_path.with_name(f".{dest_path.name}.tmp")
        try:
            with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", manifest_bytes)
                for arch_path, source in staged_entries:
                    if isinstance(source, bytes):
                        zf.writestr(arch_path, source)
                    else:
                        zf.write(source, arcname=arch_path)
            tmp_zip.replace(dest_path)
        finally:
            if tmp_zip.exists():
                tmp_zip.unlink(missing_ok=True)

    archive_entries = ["manifest.json"] + [item[0] for item in staged_entries]
    return {
        "file_path": str(dest_path),
        "unit": "mm",
        "file_size_bytes": int(dest_path.stat().st_size),
        "task_code": task_code,
        "artifact_name": artifact_name,
        "version_no": version_no,
        "exported_at": safe_time,
        "has_original_photo": orig_archive_path is not None,
        "has_rectified_photo": rect_archive_path is not None,
        "drawing_count": len(drawing_archive_paths),
        "drawings": drawing_archive_paths,
        "has_job_sheet": job_sheet_archive_path is not None,
        "job_sheet_pdf": job_sheet_archive_path,
        "trial_count": len(portable_trials),
        "audit_log_count": len(audit_payload),
        "archive_entries": archive_entries,
    }


def unpack_rppack(
    rppack_path: str,
    extract_dir: str,
) -> dict[str, Any]:
    """Validate and unpack a ``.rppack`` archive into ``extract_dir`` for import."""
    src_path = Path(str(rppack_path).strip()).expanduser()
    if not src_path.is_file():
        raise FileNotFoundError(f"项目文件不存在：{src_path}")

    out_dir = Path(str(extract_dir).strip()).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)

    if not zipfile.is_zipfile(src_path):
        raise ValueError("所选文件不是有效的 .rppack（ZIP）项目文件。")

    with zipfile.ZipFile(src_path, "r") as zf:
        names = zf.namelist()
        for name in names:
            _validate_archive_member_path(name)

        if "manifest.json" not in names:
            raise ValueError("项目文件缺少 manifest.json，无法导入。")

        try:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"无法解析 manifest.json：{exc}") from exc

        if not isinstance(manifest, dict):
            raise ValueError("manifest.json 格式无效。")
        if manifest.get("format") != RPPACK_FORMAT:
            raise ValueError(f"不支持的项目文件格式：{manifest.get('format')!r}")
        fmt_ver = manifest.get("format_version")
        if fmt_ver != RPPACK_FORMAT_VERSION:
            raise ValueError(f"不支持的 .rppack 版本：{fmt_ver!r}（当前支持 v{RPPACK_FORMAT_VERSION}）")

        # Verify SHA-256 integrity of every declared file
        for record in manifest.get("files") or []:
            rel = str(record.get("path") or "")
            expected_sha = str(record.get("sha256") or "")
            _validate_archive_member_path(rel)
            if rel not in names:
                raise ValueError(f"项目文件损坏：缺少清单声明的文件 {rel}")
            if expected_sha:
                actual_sha = _sha256_bytes(zf.read(rel))
                if actual_sha != expected_sha:
                    raise ValueError(f"项目文件校验失败（SHA-256 不匹配）：{rel}")

        contents = manifest.get("contents") or {}

        def _read_json_member(member_path: str | None, required: bool = False) -> Any:
            if not member_path:
                if required:
                    raise ValueError("manifest.json 缺少必需内容路径。")
                return None
            _validate_archive_member_path(member_path)
            if member_path not in names:
                if required:
                    raise ValueError(f"项目文件缺少必需数据：{member_path}")
                return None
            return json.loads(zf.read(member_path).decode("utf-8"))

        task_data = _read_json_member(contents.get("task_json") or "task/task.json", required=True)
        design_params = _read_json_member(
            contents.get("design_params_json") or "task/design_params.json", required=True
        )
        material_snapshot = _read_json_member(contents.get("material_snapshot_json"), required=False)
        equipment_snapshot = _read_json_member(contents.get("equipment_snapshot_json"), required=False)
        trial_fittings = _read_json_member(
            contents.get("trial_fittings_json") or "task/trial_fittings.json", required=False
        ) or []
        audit_logs = _read_json_member(
            contents.get("audit_logs_json") or "task/audit_logs.json", required=False
        ) or []

        def _extract_media(member_path: str | None, subdir: str, fallback_name: str) -> str | None:
            if not member_path:
                return None
            rel = _validate_archive_member_path(member_path)
            if member_path not in names:
                return None
            ext = rel.suffix.lower()
            if ext not in ALLOWED_IMAGE_EXTS:
                raise ValueError(f"不支持的图片格式（{member_path}），仅支持 JPG/PNG。")
            target_dir = out_dir / subdir
            target_dir.mkdir(parents=True, exist_ok=True)
            safe_name = _safe_filename(rel.name, fallback_name)
            target_file = target_dir / safe_name
            with zf.open(member_path, "r") as src_f, target_file.open("wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f)
            return str(target_file)

        extracted_original = _extract_media(
            contents.get("original_photo"), "original", "original.png"
        )
        extracted_rectified = _extract_media(
            contents.get("rectified_photo"), "rectified", "rectified.png"
        )
        extracted_front = _extract_media(
            contents.get("front_photo"), "front", "front.png"
        )
        extracted_side = _extract_media(
            contents.get("side_photo"), "side", "side.png"
        )
        extracted_orientation = _extract_media(
            contents.get("orientation_photo"), "orientation", "orientation.png"
        )

        extracted_trials: list[dict[str, Any]] = []
        for idx, trial in enumerate(trial_fittings, start=1):
            if not isinstance(trial, dict):
                continue
            t_out = dict(trial)
            arch_photo = trial.get("photo_archive_path")
            t_out["extracted_photo_path"] = _extract_media(
                str(arch_photo) if arch_photo else None,
                "trials",
                f"trial_{idx:02d}.png",
            )
            extracted_trials.append(t_out)

        drawings = list(contents.get("drawings") or [])
        job_sheet_pdf = contents.get("job_sheet_pdf")

    return {
        "unit": "mm",
        "source_filename": src_path.name,
        "manifest": manifest,
        "task": task_data,
        "design_params": design_params,
        "material_snapshot": material_snapshot,
        "equipment_snapshot": equipment_snapshot,
        "trial_fittings": extracted_trials,
        "audit_logs": audit_logs,
        "extracted_original_photo_path": extracted_original,
        "extracted_rectified_photo_path": extracted_rectified,
        "extracted_front_photo_path": extracted_front,
        "extracted_side_photo_path": extracted_side,
        "extracted_orientation_photo_path": extracted_orientation,
        "drawing_count": len(drawings),
        "drawings": drawings,
        "has_job_sheet": bool(job_sheet_pdf and job_sheet_pdf in names),
    }
