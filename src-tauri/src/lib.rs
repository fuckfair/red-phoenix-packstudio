mod db;
mod sidecar;

use db::{
    CaptureProject, DatabaseState, DatabaseStatus, EquipmentInput, EquipmentProfile,
    MaterialInput, MaterialProfile, SaveCaptureProjectInput,
};
use serde::Serialize;
use serde_json::Value;
use sidecar::{resolve_sidecar_dir, SidecarManager, SidecarVersionInfo};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{Manager, RunEvent};
use tauri_plugin_dialog::DialogExt;

struct AppPaths {
    photos_dir: PathBuf,
}

#[derive(Debug, Serialize)]
struct ImportPhotoResponse {
    project: CaptureProject,
    inspect: Value,
}

#[derive(Debug, Serialize)]
struct AutoCalibrateResponse {
    project: CaptureProject,
    calibration: Value,
}

#[tauri::command]
fn get_sidecar_version(
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<SidecarVersionInfo, String> {
    sidecar.get_version()
}

#[tauri::command]
fn get_db_status(database: tauri::State<'_, DatabaseState>) -> Result<DatabaseStatus, String> {
    database.status()
}

#[tauri::command]
fn list_capture_projects(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<CaptureProject>, String> {
    database.list_capture_projects()
}

#[tauri::command]
fn create_capture_project(
    name: String,
    database: tauri::State<'_, DatabaseState>,
) -> Result<CaptureProject, String> {
    database.create_capture_project(&name)
}

#[tauri::command]
fn save_capture_project(
    input: SaveCaptureProjectInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<CaptureProject, String> {
    database.save_capture_project(&input)
}

#[tauri::command]
fn delete_capture_project(
    project_id: i64,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<(), String> {
    let (old_photo, old_rectified) = database.delete_capture_project(project_id)?;
    if let Some(photo_path) = old_photo {
        cleanup_managed_photo(&paths.photos_dir, &photo_path);
    }
    if let Some(rect_path) = old_rectified {
        cleanup_managed_photo(&paths.photos_dir, &rect_path);
    }
    Ok(())
}

#[tauri::command]
fn import_capture_photo(
    request: tauri::ipc::Request<'_>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<ImportPhotoResponse, String> {
    let headers = request.headers();
    let project_id: i64 = headers
        .get("x-project-id")
        .and_then(|v| v.to_str().ok())
        .ok_or_else(|| "missing x-project-id header".to_string())?
        .parse()
        .map_err(|_| "invalid x-project-id header".to_string())?;

    let encoded_name = headers
        .get("x-photo-filename")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("photo.png");
    let filename = percent_decode_utf8(encoded_name).unwrap_or_else(|_| "photo.png".to_string());

    let ext = validate_image_extension(&filename)?;
    let bytes = match request.body() {
        tauri::ipc::InvokeBody::Raw(data) => data.as_slice(),
        tauri::ipc::InvokeBody::Json(_) => {
            return Err("expected raw binary image payload".to_string())
        }
    };

    if bytes.is_empty() {
        return Err("导入的照片文件为空".to_string());
    }
    if bytes.len() > 64 * 1024 * 1024 {
        return Err("导入的照片超过 64MB 上限，请压缩后再试".to_string());
    }

    let existing = database.get_capture_project(project_id)?;

    fs::create_dir_all(&paths.photos_dir)
        .map_err(|err| format!("failed to create capture photos directory: {err}"))?;

    let epoch_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let dest_path = paths
        .photos_dir
        .join(format!("project_{project_id}_{epoch_ms}.{ext}"));

    fs::write(&dest_path, bytes)
        .map_err(|err| format!("failed to save imported photo: {err}"))?;

    let dest_str = dest_path.display().to_string();
    let inspect = match sidecar.inspect_image(&dest_str) {
        Ok(val) => val,
        Err(err) => {
            let _ = fs::remove_file(&dest_path);
            return Err(format!("无法解析照片文件：{err}"));
        }
    };

    let width_px = inspect
        .get("width_px")
        .and_then(|v| v.as_i64())
        .ok_or_else(|| "sidecar did not return width_px".to_string())?;
    let height_px = inspect
        .get("height_px")
        .and_then(|v| v.as_i64())
        .ok_or_else(|| "sidecar did not return height_px".to_string())?;
    let suggested_threshold = inspect
        .get("suggested_threshold")
        .and_then(|v| v.as_i64())
        .unwrap_or(128);

    let updated = database.update_capture_project_photo(
        project_id,
        &dest_str,
        &filename,
        width_px,
        height_px,
        suggested_threshold,
    )?;

    if let Some(old_path) = existing.photo_path {
        if old_path != dest_str {
            cleanup_managed_photo(&paths.photos_dir, &old_path);
        }
    }
    if let Some(old_rect_path) = existing.rectified_photo_path {
        cleanup_managed_photo(&paths.photos_dir, &old_rect_path);
    }

    Ok(ImportPhotoResponse {
        project: updated,
        inspect,
    })
}

fn resolve_active_photo_path(
    project: &CaptureProject,
    use_rectified: Option<bool>,
) -> Result<String, String> {
    let want_rectified = match use_rectified {
        Some(flag) => flag,
        None => project.calibration_mode == "auto" && project.rectified_photo_path.is_some(),
    };
    if want_rectified {
        project
            .rectified_photo_path
            .clone()
            .ok_or_else(|| "当前项目尚未生成正射校正图像".to_string())
    } else {
        project
            .photo_path
            .clone()
            .ok_or_else(|| "当前项目尚未导入照片".to_string())
    }
}

#[tauri::command]
fn read_capture_photo_bytes(
    project_id: i64,
    use_rectified: Option<bool>,
    database: tauri::State<'_, DatabaseState>,
) -> Result<tauri::ipc::Response, String> {
    let project = database.get_capture_project(project_id)?;
    let photo_path = resolve_active_photo_path(&project, use_rectified)?;
    let bytes = fs::read(&photo_path)
        .map_err(|err| format!("无法读取项目照片文件 ({photo_path}): {err}"))?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
fn inspect_capture_photo(
    project_id: i64,
    use_rectified: Option<bool>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let project = database.get_capture_project(project_id)?;
    let photo_path = resolve_active_photo_path(&project, use_rectified)?;
    sidecar.inspect_image(&photo_path)
}

#[tauri::command]
fn calibrate_capture_scale(
    point1_px: [f64; 2],
    point2_px: [f64; 2],
    actual_length_mm: f64,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.calibrate_scale(point1_px, point2_px, actual_length_mm)
}

#[tauri::command]
fn get_calibration_board_presets(
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.get_calibration_board_presets()
}

#[tauri::command]
async fn pick_calibration_board_pdf_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    let safe_name = sanitize_default_filename_with_ext(&default_filename, "pdf", "packstudio_aruco_board.pdf");
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("保存 ArUco 标定板 PDF")
        .set_file_name(&safe_name)
        .set_can_create_directories(true)
        .add_filter("PDF 文档", &["pdf"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径不是有效的本地文件路径: {err}"))?;
            let has_pdf_ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("pdf"))
                .unwrap_or(false);
            if !has_pdf_ext {
                path.set_extension("pdf");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
fn generate_calibration_board_pdf(
    output_path: String,
    paper_size: String,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.generate_calibration_board_pdf(&output_path, &paper_size)
}

#[tauri::command]
fn auto_calibrate_capture_photo(
    project_id: i64,
    board_preset: String,
    marker_center_dx_mm: f64,
    marker_center_dy_mm: f64,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<AutoCalibrateResponse, String> {
    let existing = database.get_capture_project(project_id)?;
    let orig_photo_path = existing
        .photo_path
        .clone()
        .ok_or_else(|| "当前项目尚未导入照片".to_string())?;

    fs::create_dir_all(&paths.photos_dir)
        .map_err(|err| format!("failed to create capture photos directory: {err}"))?;

    let epoch_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let rect_dest = paths
        .photos_dir
        .join(format!("project_{project_id}_{epoch_ms}_rectified.png"));
    let rect_dest_str = rect_dest.display().to_string();

    let calibration = sidecar.auto_calibrate_aruco(
        &orig_photo_path,
        &rect_dest_str,
        marker_center_dx_mm,
        marker_center_dy_mm,
        &board_preset,
    )?;

    let success = calibration
        .get("success")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    let params_snapshot = serde_json::json!({
        "success": success,
        "failure_reason": calibration.get("failure_reason").cloned().unwrap_or(Value::Null),
        "aruco_dict": calibration.get("aruco_dict").cloned().unwrap_or(Value::Null),
        "board_preset": calibration.get("board_preset").cloned().unwrap_or(Value::Null),
        "marker_center_dx_mm": calibration.get("marker_center_dx_mm").cloned().unwrap_or(Value::Null),
        "marker_center_dy_mm": calibration.get("marker_center_dy_mm").cloned().unwrap_or(Value::Null),
        "detected_marker_ids": calibration.get("detected_marker_ids").cloned().unwrap_or(Value::Null),
        "missing_marker_ids": calibration.get("missing_marker_ids").cloned().unwrap_or(Value::Null),
        "detected_markers": calibration.get("detected_markers").cloned().unwrap_or(Value::Null),
        "quality": calibration.get("quality").cloned().unwrap_or(Value::Null),
        "homography_matrix": calibration.get("homography_matrix").cloned().unwrap_or(Value::Null),
        "reprojection_error_px": calibration.get("reprojection_error_px").cloned().unwrap_or(Value::Null),
        "auto_px_per_mm": calibration.get("px_per_mm").cloned().unwrap_or(Value::Null),
    });
    let params_json = serde_json::to_string(&params_snapshot)
        .map_err(|err| format!("failed to serialize calibration params: {err}"))?;

    let updated = if success {
        let rect_w = calibration.get("rectified_width_px").and_then(|v| v.as_i64());
        let rect_h = calibration.get("rectified_height_px").and_then(|v| v.as_i64());
        let px_per_mm = calibration.get("px_per_mm").and_then(|v| v.as_f64());
        let suggested_threshold = calibration
            .get("inspect")
            .and_then(|v| v.get("suggested_threshold"))
            .and_then(|v| v.as_i64());

        let saved = database.update_capture_project_auto_calibration(
            project_id,
            &board_preset,
            marker_center_dx_mm,
            marker_center_dy_mm,
            Some(&rect_dest_str),
            rect_w,
            rect_h,
            px_per_mm,
            suggested_threshold,
            Some(&params_json),
            true,
        )?;

        if let Some(old_rect) = existing.rectified_photo_path {
            if old_rect != rect_dest_str {
                cleanup_managed_photo(&paths.photos_dir, &old_rect);
            }
        }
        saved
    } else {
        let _ = fs::remove_file(&rect_dest);
        let saved = database.update_capture_project_auto_calibration(
            project_id,
            &board_preset,
            marker_center_dx_mm,
            marker_center_dy_mm,
            None,
            None,
            None,
            None,
            None,
            Some(&params_json),
            false,
        )?;
        if let Some(old_rect) = existing.rectified_photo_path {
            cleanup_managed_photo(&paths.photos_dir, &old_rect);
        }
        saved
    };

    Ok(AutoCalibrateResponse {
        project: updated,
        calibration,
    })
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn extract_capture_contour(
    project_id: i64,
    px_per_mm: f64,
    threshold: i64,
    foreground_mode: String,
    offset_mm: f64,
    tolerance_mm: f64,
    preview_max_dim: Option<i64>,
    use_rectified: Option<bool>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let project = database.get_capture_project(project_id)?;
    let photo_path = resolve_active_photo_path(&project, use_rectified)?;
    sidecar.extract_contour(
        &photo_path,
        px_per_mm,
        threshold,
        &foreground_mode,
        offset_mm,
        tolerance_mm,
        preview_max_dim,
    )
}

#[tauri::command]
fn refit_capture_manual_contour(
    control_points_mm: Vec<[f64; 2]>,
    px_per_mm: f64,
    image_width_px: i64,
    image_height_px: i64,
    threshold: i64,
    foreground_mode: String,
    resolved_foreground_mode: String,
    offset_mm: f64,
    tolerance_mm: f64,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.refit_manual_contour(
        &control_points_mm,
        px_per_mm,
        image_width_px,
        image_height_px,
        threshold,
        &foreground_mode,
        &resolved_foreground_mode,
        offset_mm,
        tolerance_mm,
    )
}

#[tauri::command]
async fn pick_dxf_save_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    let safe_name = sanitize_default_dxf_filename(&default_filename);
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("导出轮廓 DXF")
        .set_file_name(&safe_name)
        .set_can_create_directories(true)
        .add_filter("DXF 图纸", &["dxf"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径不是有效的本地文件路径: {err}"))?;
            let has_dxf_ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("dxf"))
                .unwrap_or(false);
            if !has_dxf_ext {
                path.set_extension("dxf");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
fn list_materials(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<MaterialProfile>, String> {
    database.list_materials()
}

#[tauri::command]
fn create_material(
    input: MaterialInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<MaterialProfile, String> {
    database.create_material(&input)
}

#[tauri::command]
fn update_material(
    id: i64,
    input: MaterialInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<MaterialProfile, String> {
    database.update_material(id, &input)
}

#[tauri::command]
fn delete_material(
    id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    database.delete_material(id)
}

#[tauri::command]
fn list_equipment(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<EquipmentProfile>, String> {
    database.list_equipment()
}

#[tauri::command]
fn create_equipment(
    input: EquipmentInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<EquipmentProfile, String> {
    database.create_equipment(&input)
}

#[tauri::command]
fn update_equipment(
    id: i64,
    input: EquipmentInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<EquipmentProfile, String> {
    database.update_equipment(id, &input)
}

#[tauri::command]
fn delete_equipment(
    id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    database.delete_equipment(id)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn nest_layers(
    layers: Value,
    sheet_length_mm: f64,
    sheet_width_mm: f64,
    margin_mm: f64,
    part_gap_mm: f64,
    kerf_mm: f64,
    allow_rotation: bool,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.nest_layers(
        &layers,
        sheet_length_mm,
        sheet_width_mm,
        margin_mm,
        part_gap_mm,
        kerf_mm,
        allow_rotation,
    )
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn export_nested_dxf(
    output_path: String,
    nesting_result: Value,
    project_name: String,
    task_code: String,
    material_name: String,
    material_status: String,
    equipment_name: String,
    chord_tolerance_mm: Option<f64>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.export_nested_dxf(
        &output_path,
        &nesting_result,
        &project_name,
        &task_code,
        &material_name,
        &material_status,
        &equipment_name,
        chord_tolerance_mm,
    )
}

#[tauri::command]
async fn pick_job_sheet_pdf_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    let safe_name =
        sanitize_default_filename_with_ext(&default_filename, "pdf", "packstudio_jobsheet.pdf");
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("保存作业单 PDF")
        .set_file_name(&safe_name)
        .set_can_create_directories(true)
        .add_filter("PDF 文档", &["pdf"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径不是有效的本地文件路径: {err}"))?;
            let has_pdf_ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("pdf"))
                .unwrap_or(false);
            if !has_pdf_ext {
                path.set_extension("pdf");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
async fn pick_outsource_zip_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    let safe_name =
        sanitize_default_filename_with_ext(&default_filename, "zip", "packstudio_outsource.zip");
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("导出外协包 (ZIP)")
        .set_file_name(&safe_name)
        .set_can_create_directories(true)
        .add_filter("ZIP 压缩包", &["zip"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径不是有效的本地文件路径: {err}"))?;
            let has_zip_ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("zip"))
                .unwrap_or(false);
            if !has_zip_ext {
                path.set_extension("zip");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

fn resolve_optional_photo_for_report(
    project_id: Option<i64>,
    database: &DatabaseState,
) -> (Option<String>, Option<String>) {
    let Some(pid) = project_id else {
        return (None, None);
    };
    let Ok(project) = database.get_capture_project(pid) else {
        return (None, None);
    };
    let photo_path = if project.calibration_mode == "auto" && project.rectified_photo_path.is_some()
    {
        project.rectified_photo_path.or(project.photo_path)
    } else {
        project.photo_path
    };
    (photo_path, project.photo_filename)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn generate_job_sheet_pdf(
    output_path: String,
    project_id: Option<i64>,
    task_code: String,
    project_name: String,
    contour_summary: Option<Value>,
    material: Option<Value>,
    equipment: Option<Value>,
    layer_plan: Option<Value>,
    nesting_result: Option<Value>,
    offset_mm: f64,
    tolerance_mm: f64,
    chord_tolerance_mm: Option<f64>,
    calibration_mode: String,
    px_per_mm: Option<f64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let (photo_path, photo_filename) = resolve_optional_photo_for_report(project_id, &database);
    sidecar.generate_job_sheet_pdf(
        &output_path,
        &task_code,
        &project_name,
        photo_path.as_deref(),
        photo_filename.as_deref(),
        contour_summary.as_ref(),
        material.as_ref(),
        equipment.as_ref(),
        layer_plan.as_ref(),
        nesting_result.as_ref(),
        offset_mm,
        tolerance_mm,
        chord_tolerance_mm,
        &calibration_mode,
        px_per_mm,
    )
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn export_outsource_package(
    output_path: String,
    project_id: Option<i64>,
    task_code: String,
    project_name: String,
    contour_summary: Option<Value>,
    material: Option<Value>,
    equipment: Option<Value>,
    layer_plan: Option<Value>,
    nesting_result: Option<Value>,
    offset_mm: f64,
    tolerance_mm: f64,
    chord_tolerance_mm: Option<f64>,
    calibration_mode: String,
    px_per_mm: Option<f64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let (photo_path, photo_filename) = resolve_optional_photo_for_report(project_id, &database);
    sidecar.export_outsource_package(
        &output_path,
        &task_code,
        &project_name,
        photo_path.as_deref(),
        photo_filename.as_deref(),
        contour_summary.as_ref(),
        material.as_ref(),
        equipment.as_ref(),
        layer_plan.as_ref(),
        nesting_result.as_ref(),
        offset_mm,
        tolerance_mm,
        chord_tolerance_mm,
        &calibration_mode,
        px_per_mm,
    )
}

#[tauri::command]
fn generate_layer_plan(
    base_polyline_mm: Vec<[f64; 2]>,
    artifact_height_mm: f64,
    sheet_thickness_mm: f64,
    default_offset_mm: f64,
    tolerance_mm: f64,
    layer_overrides: Option<Value>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.generate_layer_plan(
        &base_polyline_mm,
        artifact_height_mm,
        sheet_thickness_mm,
        default_offset_mm,
        tolerance_mm,
        layer_overrides.as_ref(),
    )
}

#[tauri::command]
async fn pick_dxf_export_directory(
    window: tauri::Window,
    app: tauri::AppHandle,
) -> Result<Option<String>, String> {
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("选择分层 DXF 导出目录（一层一个文件）")
        .set_can_create_directories(true)
        .blocking_pick_folder();

    match selected {
        None => Ok(None),
        Some(dir_path) => {
            let path = dir_path
                .into_path()
                .map_err(|err| format!("所选目录不是有效的本地路径: {err}"))?;
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn export_capture_dxf(
    output_path: String,
    polyline_mm: Vec<[f64; 2]>,
    project_name: String,
    task_code: String,
    offset_mm: f64,
    tolerance_mm: f64,
    chord_tolerance_mm: Option<f64>,
    material_name: Option<String>,
    material_status: Option<String>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.export_dxf(
        &output_path,
        &polyline_mm,
        &project_name,
        &task_code,
        offset_mm,
        tolerance_mm,
        chord_tolerance_mm,
        material_name.as_deref(),
        material_status.as_deref(),
    )
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
fn export_layered_dxf(
    output_path: String,
    export_mode: String,
    layers: Value,
    project_name: String,
    task_code: String,
    artifact_height_mm: f64,
    sheet_thickness_mm: f64,
    tolerance_mm: f64,
    chord_tolerance_mm: Option<f64>,
    material_name: String,
    material_status: String,
    filename_prefix: Option<String>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    sidecar.export_layered_dxf(
        &output_path,
        &export_mode,
        &layers,
        &project_name,
        &task_code,
        artifact_height_mm,
        sheet_thickness_mm,
        tolerance_mm,
        chord_tolerance_mm,
        &material_name,
        &material_status,
        filename_prefix.as_deref(),
    )
}

fn sanitize_default_dxf_filename(input: &str) -> String {
    sanitize_default_filename_with_ext(input, "dxf", "packstudio_contour.dxf")
}

fn sanitize_default_filename_with_ext(input: &str, ext: &str, fallback: &str) -> String {
    let trimmed = input.trim();
    let cleaned: String = trimmed
        .chars()
        .map(|c| match c {
            '/' | '\\' | ':' | '*' | '?' | '"' | '<' | '>' | '|' | '\r' | '\n' => '_',
            _ => c,
        })
        .collect();
    let stem = cleaned.trim_matches(|c| c == '.' || c == ' ');
    if stem.is_empty() {
        return fallback.to_string();
    }
    let suffix = format!(".{ext}");
    if stem.to_ascii_lowercase().ends_with(&suffix) {
        stem.to_string()
    } else {
        format!("{stem}{suffix}")
    }
}

fn validate_image_extension(filename: &str) -> Result<&'static str, String> {
    let ext = Path::new(filename)
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "jpg" | "jpeg" => Ok("jpg"),
        "png" => Ok("png"),
        _ => Err("仅支持导入 JPG / PNG 格式照片".to_string()),
    }
}

fn cleanup_managed_photo(photos_dir: &Path, photo_path: &str) {
    let candidate = Path::new(photo_path);
    if candidate.starts_with(photos_dir) {
        let _ = fs::remove_file(candidate);
    }
}

fn percent_decode_utf8(input: &str) -> Result<String, String> {
    let bytes = input.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' && i + 2 < bytes.len() {
            let hi = (bytes[i + 1] as char).to_digit(16);
            let lo = (bytes[i + 2] as char).to_digit(16);
            if let (Some(h), Some(l)) = (hi, lo) {
                out.push(((h << 4) | l) as u8);
                i += 3;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8(out).map_err(|err| format!("invalid utf-8 filename: {err}"))
}

fn resolve_db_path(app: &tauri::App) -> Result<PathBuf, String> {
    if let Ok(custom) = env::var("PACKSTUDIO_DB_PATH") {
        return Ok(PathBuf::from(custom));
    }
    let data_dir = app
        .path()
        .app_data_dir()
        .map_err(|err| format!("failed to resolve app data directory: {err}"))?;
    Ok(data_dir.join("packstudio.db"))
}

fn resolve_photos_dir(db_path: &Path) -> PathBuf {
    db_path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."))
        .join("capture_photos")
}

pub fn run() {
    let sidecar_manager = SidecarManager::new(resolve_sidecar_dir());

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(sidecar_manager)
        .setup(|app| {
            let db_path = resolve_db_path(app)?;
            let photos_dir = resolve_photos_dir(&db_path);
            let db_state = DatabaseState::open_and_migrate(db_path)?;
            app.manage(db_state);
            app.manage(AppPaths { photos_dir });

            // Best-effort pre-warm of the Python sidecar; UI call will retry if needed.
            let _ = app.state::<SidecarManager>().start();
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_sidecar_version,
            get_db_status,
            list_capture_projects,
            create_capture_project,
            save_capture_project,
            delete_capture_project,
            import_capture_photo,
            read_capture_photo_bytes,
            inspect_capture_photo,
            calibrate_capture_scale,
            get_calibration_board_presets,
            pick_calibration_board_pdf_path,
            generate_calibration_board_pdf,
            auto_calibrate_capture_photo,
            extract_capture_contour,
            refit_capture_manual_contour,
            pick_dxf_save_path,
            pick_dxf_export_directory,
            export_capture_dxf,
            list_materials,
            create_material,
            update_material,
            delete_material,
            list_equipment,
            create_equipment,
            update_equipment,
            delete_equipment,
            generate_layer_plan,
            export_layered_dxf,
            nest_layers,
            export_nested_dxf,
            pick_job_sheet_pdf_path,
            pick_outsource_zip_path,
            generate_job_sheet_pdf,
            export_outsource_package
        ])
        .build(tauri::generate_context!())
        .expect("error while building PackStudio Tauri application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            app_handle.state::<SidecarManager>().shutdown();
        }
    });
}
