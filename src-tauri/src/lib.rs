#![recursion_limit = "256"]

mod backup;
mod batches_db;
mod db;
mod demo_data;
mod loading_db;
mod rules_db;
mod scan_commands;
mod scan_models_db;
mod scan_watcher;
mod sidecar;
mod standard_data;
mod tasks_db;

use backup::{
    BackupConfig, BackupEntrySummary, BackupPaths, BackupScheduler, CreateBackupResult,
    RestorePreview, RestoreResult, UpdateBackupConfigInput,
};
use batches_db::{
    build_monthly_cost_report_csv, CostReportMonthOption, MonthlyCostReport, NestingBatchDetail,
    NestingBatchSummary, SaveNestingBatchInput,
};
use db::{
    CalibrationPreset, CalibrationPresetInput, CaptureProject, DatabaseState, DatabaseStatus,
    EquipmentInput, EquipmentProfile, MaterialInput, MaterialProfile, SaveCaptureProjectInput,
};
use loading_db::{
    LoadingPlanDetail, LoadingPlanSummary, OuterCrateInput, OuterCrateProfile, SaveLoadingPlanInput,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use rules_db::{
    RegisterRemnantInput, RulesThresholds, ThicknessAssignment,
};
use sidecar::{resolve_sidecar_config, SidecarManager, SidecarVersionInfo};
#[cfg(test)]
use sidecar::resolve_sidecar_dir;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use tasks_db::{
    FinalizeTaskInput, ImportedAuditLogRecord, ImportedTaskPackage, ImportedTrialRecord,
    PackagingTask, SaveTaskBoxDesignPayload, TaskDetail, TaskInput, TrialFittingInput,
    TrialFittingRecord,
};
use tauri::{Emitter, Manager, RunEvent};
use tauri_plugin_dialog::DialogExt;

#[derive(Clone)]
struct AppPaths {
    photos_dir: PathBuf,
    trial_photos_dir: PathBuf,
    rppack_staging_dir: PathBuf,
}

async fn run_blocking<T, F>(f: F) -> Result<T, String>
where
    T: Send + 'static,
    F: FnOnce() -> Result<T, String> + Send + 'static,
{
    tauri::async_runtime::spawn_blocking(f)
        .await
        .map_err(|err| format!("后台计算任务异常中断：{err}"))?
}

#[derive(Debug, Serialize)]
struct ImportRppackResponse {
    detail: TaskDetail,
    source_filename: String,
    material_created: bool,
    equipment_created: bool,
    uid_reassigned: bool,
    drawing_count: usize,
    has_job_sheet: bool,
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
async fn get_sidecar_version(
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<SidecarVersionInfo, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || sidecar.get_version()).await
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
    let old_photos = database.delete_capture_project(project_id)?;
    for photo_path in old_photos {
        cleanup_managed_photo(&paths.photos_dir, &photo_path);
    }
    Ok(())
}

#[tauri::command]
async fn import_capture_photo(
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
        tauri::ipc::InvokeBody::Raw(data) => data.to_vec(),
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

    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let paths = paths.inner().clone();
    run_blocking(move || {
        let existing = database.get_capture_project(project_id)?;

        fs::create_dir_all(&paths.photos_dir)
            .map_err(|err| format!("无法创建照片缓存目录：{err}"))?;

        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let dest_path = paths
            .photos_dir
            .join(format!("project_{project_id}_{epoch_ms}.{ext}"));

        fs::write(&dest_path, &bytes).map_err(|err| format!("保存导入照片失败：{err}"))?;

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
    })
    .await
}

fn uses_rectified_calibration(mode: &str) -> bool {
    mode == "auto" || mode == "marker_pads"
}

fn resolve_active_photo_path(
    project: &CaptureProject,
    use_rectified: Option<bool>,
) -> Result<String, String> {
    let want_rectified = match use_rectified {
        Some(flag) => flag,
        None => {
            uses_rectified_calibration(&project.calibration_mode)
                && project.rectified_photo_path.is_some()
        }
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
async fn import_capture_view_photo(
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

    let view_kind = headers
        .get("x-view-kind")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("front")
        .trim()
        .to_ascii_lowercase();
    if view_kind != "front" && view_kind != "side" {
        return Err(format!("不支持的视图类型：{view_kind}（仅支持 front/side）"));
    }

    let encoded_name = headers
        .get("x-photo-filename")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("view.png");
    let filename = percent_decode_utf8(encoded_name).unwrap_or_else(|_| "view.png".to_string());
    let ext = validate_image_extension(&filename)?;

    let bytes = match request.body() {
        tauri::ipc::InvokeBody::Raw(data) => data.to_vec(),
        tauri::ipc::InvokeBody::Json(_) => {
            return Err("expected raw binary image payload".to_string())
        }
    };
    if bytes.is_empty() {
        return Err("导入的视图照片文件为空".to_string());
    }
    if bytes.len() > 64 * 1024 * 1024 {
        return Err("导入的照片超过 64MB 上限，请压缩后再试".to_string());
    }

    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let paths = paths.inner().clone();
    run_blocking(move || {
        let existing = database.get_capture_project(project_id)?;
        fs::create_dir_all(&paths.photos_dir)
            .map_err(|err| format!("无法创建照片缓存目录：{err}"))?;

        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let dest_path = paths
            .photos_dir
            .join(format!("project_{project_id}_{view_kind}_{epoch_ms}.{ext}"));
        fs::write(&dest_path, &bytes).map_err(|err| format!("保存视图照片失败：{err}"))?;

        let dest_str = dest_path.display().to_string();
        let inspect = match sidecar.inspect_image(&dest_str) {
            Ok(val) => val,
            Err(err) => {
                let _ = fs::remove_file(&dest_path);
                return Err(format!("无法解析视图照片文件：{err}"));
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

        let updated = match database.update_capture_project_view_photo(
            project_id,
            &view_kind,
            &dest_str,
            &filename,
            width_px,
            height_px,
        ) {
            Ok(proj) => proj,
            Err(err) => {
                let _ = fs::remove_file(&dest_path);
                return Err(err);
            }
        };

        let old_path = if view_kind == "front" {
            existing.front_photo_path
        } else {
            existing.side_photo_path
        };
        if let Some(old_p) = old_path {
            if old_p != dest_str {
                cleanup_managed_photo(&paths.photos_dir, &old_p);
            }
        }

        Ok(ImportPhotoResponse {
            project: updated,
            inspect,
        })
    })
    .await
}

#[tauri::command]
fn read_capture_view_photo_bytes(
    project_id: i64,
    view_kind: String,
    database: tauri::State<'_, DatabaseState>,
) -> Result<tauri::ipc::Response, String> {
    let project = database.get_capture_project(project_id)?;
    let photo_path = match view_kind.trim() {
        "front" => project
            .front_photo_path
            .ok_or_else(|| "当前项目尚未导入正面视图照片".to_string())?,
        "side" => project
            .side_photo_path
            .ok_or_else(|| "当前项目尚未导入侧面视图照片".to_string())?,
        other => return Err(format!("不支持的视图类型：{other}")),
    };
    let bytes = fs::read(&photo_path)
        .map_err(|err| format!("无法读取视图照片文件 ({photo_path}): {err}"))?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
fn clear_capture_view_photo(
    project_id: i64,
    view_kind: String,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<CaptureProject, String> {
    let (updated, old_path) = database.clear_capture_project_view_photo(project_id, view_kind.trim())?;
    if let Some(old_p) = old_path {
        cleanup_managed_photo(&paths.photos_dir, &old_p);
    }
    Ok(updated)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn extract_view_contour(
    project_id: i64,
    view_kind: String,
    px_per_mm: f64,
    threshold: i64,
    foreground_mode: String,
    tolerance_mm: f64,
    preview_max_dim: Option<i64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let project = database.get_capture_project(project_id)?;
        let photo_path = match view_kind.trim() {
            "front" => project
                .front_photo_path
                .ok_or_else(|| "当前项目尚未导入正面视图照片".to_string())?,
            "side" => project
                .side_photo_path
                .ok_or_else(|| "当前项目尚未导入侧面视图照片".to_string())?,
            other => return Err(format!("不支持的视图类型：{other}")),
        };
        sidecar.extract_contour(
            &photo_path,
            px_per_mm,
            threshold,
            &foreground_mode,
            0.0,
            tolerance_mm,
            preview_max_dim,
        )
    })
    .await
}

#[tauri::command]
async fn extract_height_profile(
    artifact_height_mm: f64,
    sheet_thickness_mm: f64,
    front_polyline_mm: Option<Value>,
    side_polyline_mm: Option<Value>,
    top_bbox_mm: Option<Value>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        sidecar.extract_height_profile(
            artifact_height_mm,
            sheet_thickness_mm,
            front_polyline_mm.as_ref(),
            side_polyline_mm.as_ref(),
            top_bbox_mm.as_ref(),
        )
    })
    .await
}

#[tauri::command]
async fn generate_visual_hull_3d(
    app: tauri::AppHandle,
    payload: Value,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        sidecar.generate_visual_hull_3d(payload, |percent, stage| {
            let _ = app.emit(
                "visual-hull-progress",
                json!({
                    "percent": percent,
                    "stage": stage,
                }),
            );
        })
    })
    .await
}

#[tauri::command]
async fn pick_stl_save_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    const TAG: &str = "近似模型-三视图生成-非测量级";
    let base_name = sanitize_default_filename_with_ext(
        &default_filename,
        "stl",
        "packstudio_近似模型-三视图生成-非测量级.stl",
    );
    let safe_name = if base_name.contains(TAG) {
        base_name
    } else {
        let stem = base_name
            .strip_suffix(".stl")
            .or_else(|| base_name.strip_suffix(".STL"))
            .unwrap_or(&base_name);
        format!("{stem}_{TAG}.stl")
    };
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("导出近似三维模型 STL（非测量级）")
        .set_file_name(&safe_name)
        .set_can_create_directories(true)
        .add_filter("STL 三维模型（近似预览）", &["stl"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径不是有效的本地文件路径: {err}"))?;
            let has_stl_ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("stl"))
                .unwrap_or(false);
            if !has_stl_ext {
                path.set_extension("stl");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
async fn export_visual_hull_stl(
    payload: Value,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || sidecar.export_visual_hull_stl(payload)).await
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
async fn inspect_capture_photo(
    project_id: i64,
    use_rectified: Option<bool>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let project = database.get_capture_project(project_id)?;
        let photo_path = resolve_active_photo_path(&project, use_rectified)?;
        sidecar.inspect_image(&photo_path)
    })
    .await
}

#[tauri::command]
async fn calibrate_capture_scale(
    point1_px: [f64; 2],
    point2_px: [f64; 2],
    actual_length_mm: f64,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || sidecar.calibrate_scale(point1_px, point2_px, actual_length_mm)).await
}

#[tauri::command]
async fn get_calibration_board_presets(
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || sidecar.get_calibration_board_presets()).await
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
async fn generate_calibration_board_pdf(
    output_path: String,
    paper_size: String,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || sidecar.generate_calibration_board_pdf(&output_path, &paper_size)).await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn auto_calibrate_capture_photo(
    project_id: i64,
    board_preset: String,
    marker_center_dx_mm: f64,
    marker_center_dy_mm: f64,
    calibration_mode: Option<String>,
    marker_size_mm: Option<f64>,
    preset_name: Option<String>,
    mat_spec: Option<String>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<AutoCalibrateResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let paths = paths.inner().clone();
    run_blocking(move || {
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

        let norm_mode = if calibration_mode.as_deref() == Some("marker_pads") {
            "marker_pads"
        } else {
            "auto"
        };

        let calibration = sidecar.auto_calibrate_aruco(
            &orig_photo_path,
            &rect_dest_str,
            marker_center_dx_mm,
            marker_center_dy_mm,
            &board_preset,
            norm_mode,
            marker_size_mm,
            preset_name.as_deref(),
            mat_spec.as_deref(),
        )?;

        let success = calibration
            .get("success")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);

        let params_snapshot = serde_json::json!({
            "success": success,
            "failure_reason": calibration.get("failure_reason").cloned().unwrap_or(Value::Null),
            "calibration_mode": calibration.get("calibration_mode").cloned().unwrap_or(Value::Null),
            "calibration_mode_label": calibration.get("calibration_mode_label").cloned().unwrap_or(Value::Null),
            "aruco_dict": calibration.get("aruco_dict").cloned().unwrap_or(Value::Null),
            "board_preset": calibration.get("board_preset").cloned().unwrap_or(Value::Null),
            "marker_size_mm": calibration.get("marker_size_mm").cloned().unwrap_or(Value::Null),
            "preset_name": calibration.get("preset_name").cloned().unwrap_or(Value::Null),
            "mat_spec": calibration.get("mat_spec").cloned().unwrap_or(Value::Null),
            "marker_center_dx_mm": calibration.get("marker_center_dx_mm").cloned().unwrap_or(Value::Null),
            "marker_center_dy_mm": calibration.get("marker_center_dy_mm").cloned().unwrap_or(Value::Null),
            "detected_marker_ids": calibration.get("detected_marker_ids").cloned().unwrap_or(Value::Null),
            "missing_marker_ids": calibration.get("missing_marker_ids").cloned().unwrap_or(Value::Null),
            "detected_markers": calibration.get("detected_markers").cloned().unwrap_or(Value::Null),
            "quality": calibration.get("quality").cloned().unwrap_or(Value::Null),
            "shooting_guidance": calibration.get("shooting_guidance").cloned().unwrap_or(Value::Null),
            "scale_check": calibration.get("scale_check").cloned().unwrap_or(Value::Null),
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
                norm_mode,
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
                norm_mode,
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

        let mode_label = calibration
            .get("calibration_mode_label")
            .and_then(|v| v.as_str())
            .unwrap_or(if norm_mode == "marker_pads" {
                "独立标记板"
            } else {
                "整板标定"
            });
        let failure = calibration
            .get("failure_reason")
            .and_then(|v| v.as_str())
            .unwrap_or("标记未齐或拍摄质量不合格");
        let reason = if success {
            let px = calibration
                .get("px_per_mm")
                .and_then(|v| v.as_f64())
                .unwrap_or(0.0);
            format!(
                "标定成功（{mode_label}）：中心距 {marker_center_dx_mm:.1}×{marker_center_dy_mm:.1} mm，{px:.4} px/mm"
            )
        } else {
            format!("标定失败（{mode_label}）：{failure}")
        };
        let audit_details = json!({
            "calibration_mode": norm_mode,
            "calibration_mode_label": mode_label,
            "board_preset": board_preset,
            "marker_size_mm": calibration.get("marker_size_mm").cloned().unwrap_or(Value::Null),
            "preset_name": calibration.get("preset_name").cloned().unwrap_or(Value::Null),
            "mat_spec": calibration.get("mat_spec").cloned().unwrap_or(Value::Null),
            "marker_center_dx_mm": marker_center_dx_mm,
            "marker_center_dy_mm": marker_center_dy_mm,
            "px_per_mm": calibration.get("px_per_mm").cloned().unwrap_or(Value::Null),
            "success": success,
            "failure_reason": calibration.get("failure_reason").cloned().unwrap_or(Value::Null),
            "missing_marker_ids": calibration.get("missing_marker_ids").cloned().unwrap_or(Value::Null),
            "detected_marker_ids": calibration.get("detected_marker_ids").cloned().unwrap_or(Value::Null),
        });
        let audit_json = serde_json::to_string(&audit_details)
            .map_err(|err| format!("failed to serialize calibration audit: {err}"))?;
        database.record_project_calibration_audit(
            project_id,
            "calibration_recorded",
            "",
            &reason,
            Some(&audit_json),
        )?;

        Ok(AutoCalibrateResponse {
            project: updated,
            calibration,
        })
    })
    .await
}

#[tauri::command]
async fn generate_marker_pads_pdf(
    output_path: String,
    marker_size_mm: f64,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || sidecar.generate_marker_pads_pdf(&output_path, marker_size_mm)).await
}

#[tauri::command]
fn list_calibration_presets(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<CalibrationPreset>, String> {
    database.list_calibration_presets()
}

#[tauri::command]
fn create_calibration_preset(
    input: CalibrationPresetInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<CalibrationPreset, String> {
    database.create_calibration_preset(&input)
}

#[tauri::command]
fn update_calibration_preset(
    id: i64,
    input: CalibrationPresetInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<CalibrationPreset, String> {
    database.update_calibration_preset(id, &input)
}

#[tauri::command]
fn delete_calibration_preset(
    id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    database.delete_calibration_preset(id)
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn extract_capture_contour(
    project_id: i64,
    px_per_mm: f64,
    threshold: i64,
    foreground_mode: String,
    offset_mm: f64,
    tolerance_mm: f64,
    preview_max_dim: Option<i64>,
    use_rectified: Option<bool>,
    height_compensation_enabled: Option<bool>,
    artifact_height_mm: Option<f64>,
    shooting_distance_mm: Option<f64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let project = database.get_capture_project(project_id)?;
        let photo_path = resolve_active_photo_path(&project, use_rectified)?;
        if height_compensation_enabled.unwrap_or(false) {
            sidecar.extract_contour_with_compensation(
                &photo_path,
                px_per_mm,
                threshold,
                &foreground_mode,
                offset_mm,
                tolerance_mm,
                preview_max_dim,
                true,
                artifact_height_mm,
                shooting_distance_mm,
            )
        } else {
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
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn refit_capture_manual_contour(
    control_points_mm: Vec<[f64; 2]>,
    px_per_mm: f64,
    image_width_px: i64,
    image_height_px: i64,
    threshold: i64,
    foreground_mode: String,
    resolved_foreground_mode: String,
    offset_mm: f64,
    tolerance_mm: f64,
    height_compensation_enabled: Option<bool>,
    artifact_height_mm: Option<f64>,
    shooting_distance_mm: Option<f64>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        if height_compensation_enabled.unwrap_or(false) {
            sidecar.refit_manual_contour_with_compensation(
                &control_points_mm,
                px_per_mm,
                image_width_px,
                image_height_px,
                threshold,
                &foreground_mode,
                &resolved_foreground_mode,
                offset_mm,
                tolerance_mm,
                true,
                artifact_height_mm,
                shooting_distance_mm,
            )
        } else {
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
    })
    .await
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
async fn nest_layers(
    layers: Value,
    sheet_length_mm: f64,
    sheet_width_mm: f64,
    margin_mm: f64,
    part_gap_mm: f64,
    kerf_mm: f64,
    allow_rotation: bool,
    forced_rotation_deg: Option<i64>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        sidecar.nest_layers(
            &layers,
            sheet_length_mm,
            sheet_width_mm,
            margin_mm,
            part_gap_mm,
            kerf_mm,
            allow_rotation,
            forced_rotation_deg,
        )
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn export_nested_dxf(
    output_path: String,
    nesting_result: Value,
    project_name: String,
    task_code: String,
    material_name: String,
    material_status: String,
    equipment_name: String,
    chord_tolerance_mm: Option<f64>,
    bed_length_mm: Option<f64>,
    bed_width_mm: Option<f64>,
    common_edge_gap_mm: Option<f64>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        sidecar.export_nested_dxf(
            &output_path,
            &nesting_result,
            &project_name,
            &task_code,
            &material_name,
            &material_status,
            &equipment_name,
            chord_tolerance_mm,
            bed_length_mm,
            bed_width_mm,
            common_edge_gap_mm,
        )
    })
    .await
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
    let photo_path = if uses_rectified_calibration(&project.calibration_mode)
        && project.rectified_photo_path.is_some()
    {
        project.rectified_photo_path.or(project.photo_path)
    } else {
        project.photo_path
    };
    (photo_path, project.photo_filename)
}

fn resolve_optional_box_design_for_report(
    project_id: Option<i64>,
    explicit_box_design: Option<Value>,
    database: &DatabaseState,
) -> Option<Value> {
    if explicit_box_design.is_some() {
        return explicit_box_design;
    }
    let pid = project_id?;
    let task = database.get_task_by_capture_project(pid).ok()??;
    let raw = task.box_design_json?;
    serde_json::from_str::<Value>(&raw).ok()
}

fn task_material_cost_value(task: &PackagingTask) -> Option<Value> {
    if task.material_area_mm2.is_none()
        && task.material_cost_cny.is_none()
        && task.material_unit_price_cny_m2.is_none()
    {
        return None;
    }
    Some(json!({
        "material_area_mm2": task.material_area_mm2,
        "unit_price_cny_m2": task.material_unit_price_cny_m2,
        "material_cost_cny": task.material_cost_cny,
        "batch_code": task.cost_source_batch_code,
    }))
}

fn resolve_optional_material_cost_for_report(
    project_id: Option<i64>,
    database: &DatabaseState,
) -> Option<Value> {
    let pid = project_id?;
    let task = database.get_task_by_capture_project(pid).ok()??;
    task_material_cost_value(&task)
}

fn task_orientation_record_value(task: &PackagingTask) -> Option<Value> {
    if task.orientation_notes.trim().is_empty()
        && task.orientation_decided_by.trim().is_empty()
        && task.orientation_photo_path.is_none()
    {
        return None;
    }
    Some(json!({
        "orientation_notes": task.orientation_notes,
        "orientation_decided_by": task.orientation_decided_by,
        "orientation_photo_path": task.orientation_photo_path,
        "orientation_photo_filename": task.orientation_photo_filename,
    }))
}

fn resolve_optional_orientation_for_report(
    project_id: Option<i64>,
    database: &DatabaseState,
) -> Option<Value> {
    let pid = project_id?;
    let task = database.get_task_by_capture_project(pid).ok()??;
    task_orientation_record_value(&task)
}

fn layer_plan_is_scan_slice(plan: Option<&Value>) -> bool {
    let Some(plan) = plan else {
        return false;
    };
    if plan.get("slice_source").and_then(|v| v.as_str()) == Some("scan_slice") {
        return true;
    }
    plan.get("layers")
        .and_then(|v| v.as_array())
        .map(|layers| {
            layers.iter().any(|layer| {
                layer.get("scale_source").and_then(|v| v.as_str()) == Some("scan_slice")
            })
        })
        .unwrap_or(false)
}

fn no_pressure_zones_for_layer_plan(
    plan: Option<&Value>,
    zones: Option<Value>,
) -> Option<Value> {
    if layer_plan_is_scan_slice(plan) {
        return Some(json!([]));
    }
    zones
}

fn no_pressure_zones_from_saved_layer_design(layer_design: Option<&Value>) -> Option<Value> {
    let layer_design = layer_design?;
    let plan = layer_design.get("plan").filter(|value| !value.is_null());
    let zones = layer_design
        .get("no_pressure_zones")
        .cloned()
        .filter(|value| value.is_array());
    no_pressure_zones_for_layer_plan(plan, zones)
}

fn resolve_optional_no_pressure_zones_for_report(
    project_id: Option<i64>,
    explicit_zones: Option<Value>,
    database: &DatabaseState,
) -> Option<Value> {
    if explicit_zones.is_some() {
        return explicit_zones;
    }
    let pid = project_id?;
    let project = database.get_capture_project(pid).ok()?;
    project
        .layer_design_json
        .as_deref()
        .and_then(|s| serde_json::from_str::<Value>(s).ok())
        .and_then(|v| v.get("no_pressure_zones").cloned())
        .filter(|v| v.is_array())
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn generate_job_sheet_pdf(
    output_path: String,
    project_id: Option<i64>,
    task_code: String,
    project_name: String,
    contour_summary: Option<Value>,
    material: Option<Value>,
    equipment: Option<Value>,
    layer_plan: Option<Value>,
    nesting_result: Option<Value>,
    box_design: Option<Value>,
    no_pressure_zones: Option<Value>,
    offset_mm: f64,
    tolerance_mm: f64,
    chord_tolerance_mm: Option<f64>,
    calibration_mode: String,
    px_per_mm: Option<f64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let (photo_path, photo_filename) = resolve_optional_photo_for_report(project_id, &database);
        let resolved_box =
            resolve_optional_box_design_for_report(project_id, box_design, &database);
        let resolved_cost = resolve_optional_material_cost_for_report(project_id, &database);
        let resolved_orientation = resolve_optional_orientation_for_report(project_id, &database);
        let resolved_np_zones = no_pressure_zones_for_layer_plan(
            layer_plan.as_ref(),
            resolve_optional_no_pressure_zones_for_report(project_id, no_pressure_zones, &database),
        );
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
            resolved_box.as_ref(),
            resolved_cost.as_ref(),
            resolved_orientation.as_ref(),
            resolved_np_zones.as_ref(),
            offset_mm,
            tolerance_mm,
            chord_tolerance_mm,
            &calibration_mode,
            px_per_mm,
        )
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn export_outsource_package(
    output_path: String,
    project_id: Option<i64>,
    task_code: String,
    project_name: String,
    contour_summary: Option<Value>,
    material: Option<Value>,
    equipment: Option<Value>,
    layer_plan: Option<Value>,
    nesting_result: Option<Value>,
    box_design: Option<Value>,
    no_pressure_zones: Option<Value>,
    offset_mm: f64,
    tolerance_mm: f64,
    chord_tolerance_mm: Option<f64>,
    calibration_mode: String,
    px_per_mm: Option<f64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let (photo_path, photo_filename) = resolve_optional_photo_for_report(project_id, &database);
        let resolved_box =
            resolve_optional_box_design_for_report(project_id, box_design, &database);
        let resolved_cost = resolve_optional_material_cost_for_report(project_id, &database);
        let resolved_orientation = resolve_optional_orientation_for_report(project_id, &database);
        let resolved_np_zones = no_pressure_zones_for_layer_plan(
            layer_plan.as_ref(),
            resolve_optional_no_pressure_zones_for_report(project_id, no_pressure_zones, &database),
        );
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
            resolved_box.as_ref(),
            resolved_cost.as_ref(),
            resolved_orientation.as_ref(),
            resolved_np_zones.as_ref(),
            offset_mm,
            tolerance_mm,
            chord_tolerance_mm,
            &calibration_mode,
            px_per_mm,
        )
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn calculate_box_dimensions(
    liner_length_mm: f64,
    liner_width_mm: f64,
    liner_height_mm: f64,
    side_buffer_mm: f64,
    vertical_buffer_mm: Option<f64>,
    wall_thickness_mm: f64,
    lid_height_ratio: f64,
    weight_g: Option<f64>,
    selected_box_type: Option<String>,
    liner_source: Option<String>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    let src = liner_source.unwrap_or_else(|| "manual".to_string());
    run_blocking(move || {
        sidecar.calculate_box_dimensions(
            liner_length_mm,
            liner_width_mm,
            liner_height_mm,
            side_buffer_mm,
            vertical_buffer_mm,
            wall_thickness_mm,
            lid_height_ratio,
            weight_g,
            selected_box_type.as_deref(),
            &src,
        )
    })
    .await
}

#[derive(Debug, Clone, Deserialize)]
struct SaveTaskBoxDesignInput {
    task_id: i64,
    liner_length_mm: f64,
    liner_width_mm: f64,
    liner_height_mm: f64,
    side_buffer_mm: f64,
    vertical_buffer_mm: Option<f64>,
    wall_thickness_mm: f64,
    lid_height_ratio: f64,
    selected_box_type: Option<String>,
    #[serde(default = "default_liner_source")]
    liner_source: String,
    #[serde(default = "default_label_orientation")]
    label_orientation: String,
    #[serde(default = "default_label_fragile")]
    label_fragile: bool,
    #[serde(default)]
    actor: String,
}

fn default_liner_source() -> String {
    "manual".to_string()
}

fn default_label_orientation() -> String {
    "this_way_up".to_string()
}

fn default_label_fragile() -> bool {
    true
}

#[tauri::command]
async fn save_task_box_design(
    input: SaveTaskBoxDesignInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<TaskDetail, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_task_detail(input.task_id)?;
        if detail.task.is_locked {
            return Err(format!(
                "任务 {} (v{}) 已定稿锁定，不能修改箱体/囊匣计算参数；如需调整请先新建版本。",
                detail.task.task_code, detail.task.version_no
            ));
        }

        let calc = sidecar.calculate_box_dimensions(
            input.liner_length_mm,
            input.liner_width_mm,
            input.liner_height_mm,
            input.side_buffer_mm,
            input.vertical_buffer_mm,
            input.wall_thickness_mm,
            input.lid_height_ratio,
            detail.task.weight_g,
            input.selected_box_type.as_deref(),
            &input.liner_source,
        )?;

        let inner = calc
            .get("inner_mm")
            .ok_or_else(|| "箱体计算结果缺少 inner_mm".to_string())?;
        let outer = calc
            .get("outer_mm")
            .ok_or_else(|| "箱体计算结果缺少 outer_mm".to_string())?;

        let unit_inner_length_mm = inner
            .get("length_mm")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| "箱体计算结果缺少 inner_mm.length_mm".to_string())?;
        let unit_inner_width_mm = inner
            .get("width_mm")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| "箱体计算结果缺少 inner_mm.width_mm".to_string())?;
        let unit_inner_height_mm = inner
            .get("height_mm")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| "箱体计算结果缺少 inner_mm.height_mm".to_string())?;

        let unit_outer_length_mm = outer
            .get("length_mm")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| "箱体计算结果缺少 outer_mm.length_mm".to_string())?;
        let unit_outer_width_mm = outer
            .get("width_mm")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| "箱体计算结果缺少 outer_mm.width_mm".to_string())?;
        let unit_outer_height_mm = outer
            .get("height_mm")
            .and_then(|v| v.as_f64())
            .ok_or_else(|| "箱体计算结果缺少 outer_mm.height_mm".to_string())?;

        let box_type = calc
            .get("selected_box_type")
            .and_then(|v| v.as_str())
            .unwrap_or("clamshell_case")
            .to_string();

        let box_design_json = serde_json::to_string(&calc)
            .map_err(|err| format!("failed to serialize box design JSON: {err}"))?;

        let payload = SaveTaskBoxDesignPayload {
            box_design_json,
            unit_outer_length_mm,
            unit_outer_width_mm,
            unit_outer_height_mm,
            unit_inner_length_mm,
            unit_inner_width_mm,
            unit_inner_height_mm,
            box_type,
            label_orientation: input.label_orientation,
            label_fragile: input.label_fragile,
            actor: input.actor,
        };
        database.save_task_box_design(input.task_id, &payload)
    })
    .await
}

#[tauri::command]
async fn pick_label_pdf_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    let safe_name =
        sanitize_default_filename_with_ext(&default_filename, "pdf", "packstudio_labels.pdf");
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("保存包装单元标签 PDF")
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
#[allow(clippy::too_many_arguments)]
async fn generate_task_labels_pdf(
    output_path: String,
    task_ids: Vec<i64>,
    layout_mode: String,
    a4_preset: String,
    thermal_width_mm: f64,
    thermal_height_mm: f64,
    copies_per_task: i64,
    show_cut_guides: bool,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        if task_ids.is_empty() {
            return Err("请至少选择一个任务后再导出标签 PDF。".to_string());
        }
        let mut items: Vec<Value> = Vec::with_capacity(task_ids.len());
        for tid in task_ids {
            let detail = database.get_task_detail(tid)?;
            let t = &detail.task;
            let parsed_box: Option<Value> = t
                .box_design_json
                .as_deref()
                .and_then(|s| serde_json::from_str::<Value>(s).ok());
            let lid_outer_height_mm = parsed_box
                .as_ref()
                .and_then(|b| b.get("lid_split_mm"))
                .and_then(|s| s.get("lid_outer_height_mm"))
                .and_then(|v| v.as_f64());
            let base_outer_height_mm = parsed_box
                .as_ref()
                .and_then(|b| b.get("lid_split_mm"))
                .and_then(|s| s.get("base_outer_height_mm"))
                .and_then(|v| v.as_f64());
            items.push(json!({
                "task_id": t.id,
                "task_code": t.task_code,
                "artifact_name": t.artifact_name,
                "artifact_type": t.artifact_type,
                "version_no": t.version_no,
                "packaging_level": t.packaging_level,
                "weight_g": t.weight_g,
                "length_mm": t.length_mm,
                "width_mm": t.width_mm,
                "height_mm": t.height_mm,
                "unit_outer_length_mm": t.unit_outer_length_mm,
                "unit_outer_width_mm": t.unit_outer_width_mm,
                "unit_outer_height_mm": t.unit_outer_height_mm,
                "box_type": t.box_type,
                "lid_outer_height_mm": lid_outer_height_mm,
                "base_outer_height_mm": base_outer_height_mm,
                "label_orientation": t.label_orientation,
                "label_fragile": t.label_fragile,
            }));
        }
        let items_val = Value::Array(items);
        sidecar.generate_labels_pdf(
            &output_path,
            &items_val,
            &layout_mode,
            &a4_preset,
            thermal_width_mm,
            thermal_height_mm,
            copies_per_task,
            show_cut_guides,
        )
    })
    .await
}

#[tauri::command]
async fn export_task_job_sheet_pdf(
    task_id: i64,
    output_path: String,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_task_detail(task_id)?;
        let (photo_path, photo_filename) =
            resolve_optional_photo_for_report(Some(detail.project.id), &database);
        let contour_summary: Option<Value> = detail
            .project
            .contour_result_json
            .as_deref()
            .and_then(|s| serde_json::from_str(s).ok());
        let layer_design_val: Option<Value> = detail
            .project
            .layer_design_json
            .as_deref()
            .and_then(|s| serde_json::from_str::<Value>(s).ok());
        let layer_plan: Option<Value> = layer_design_val
            .as_ref()
            .and_then(|v| v.get("plan").cloned())
            .filter(|v| !v.is_null());
        let no_pressure_zones = no_pressure_zones_from_saved_layer_design(layer_design_val.as_ref());
        let nesting_result: Option<Value> = detail
            .project
            .nesting_design_json
            .as_deref()
            .and_then(|s| serde_json::from_str::<Value>(s).ok())
            .and_then(|v| v.get("result").cloned())
            .filter(|v| !v.is_null());
        let box_design: Option<Value> = detail
            .task
            .box_design_json
            .as_deref()
            .and_then(|s| serde_json::from_str(s).ok());
        let mat_val = detail
            .material
            .as_ref()
            .and_then(|m| serde_json::to_value(m).ok());
        let eq_val = detail
            .equipment
            .as_ref()
            .and_then(|e| serde_json::to_value(e).ok());
        let cost_val = task_material_cost_value(&detail.task);
        let orientation_val = task_orientation_record_value(&detail.task);

        sidecar.generate_job_sheet_pdf(
            &output_path,
            &detail.task.task_code,
            &detail.task.artifact_name,
            photo_path.as_deref(),
            photo_filename.as_deref(),
            contour_summary.as_ref(),
            mat_val.as_ref(),
            eq_val.as_ref(),
            layer_plan.as_ref(),
            nesting_result.as_ref(),
            box_design.as_ref(),
            cost_val.as_ref(),
            orientation_val.as_ref(),
            no_pressure_zones.as_ref(),
            detail.project.offset_mm,
            detail.project.tolerance_mm,
            Some(0.1),
            &detail.project.calibration_mode,
            detail.project.px_per_mm,
        )
    })
    .await
}

#[allow(clippy::too_many_arguments)]
fn execute_multi_task_nesting(
    task_ids: &[i64],
    equipment_id: Option<i64>,
    sheet_length_mm: f64,
    sheet_width_mm: f64,
    margin_mm: f64,
    part_gap_mm: f64,
    allow_rotation: bool,
    forced_rotation_deg: Option<i64>,
    database: &DatabaseState,
    sidecar: &SidecarManager,
) -> Result<Value, String> {
    if task_ids.is_empty() {
        return Err("请至少勾选 1 个任务再执行多任务拼板。".to_string());
    }

    let equipment_list = database.list_equipment()?;
    let selected_eq = equipment_id
        .and_then(|eid| equipment_list.iter().find(|e| e.id == eid).cloned());
    let kerf_mm = selected_eq.as_ref().map(|e| e.kerf_mm).unwrap_or(0.0);
    let eq_val = selected_eq
        .as_ref()
        .and_then(|e| serde_json::to_value(e).ok());

    let mut task_payloads: Vec<Value> = Vec::with_capacity(task_ids.len());
    for &tid in task_ids {
        let detail = database.get_task_detail(tid)?;
        let layer_design: Option<Value> = detail
            .project
            .layer_design_json
            .as_deref()
            .and_then(|s| serde_json::from_str::<Value>(s).ok());
        let plan = layer_design
            .as_ref()
            .and_then(|v| v.get("plan"))
            .filter(|v| !v.is_null());
        let layers = plan
            .and_then(|p| p.get("layers"))
            .and_then(|v| v.as_array())
            .filter(|arr| !arr.is_empty())
            .ok_or_else(|| {
                format!(
                    "任务 {}（{}）尚未生成分层方案，请先在「取型」页生成分层后再参与拼板。",
                    detail.task.task_code, detail.task.artifact_name
                )
            })?;
        let sheet_thickness_mm = plan
            .and_then(|p| p.get("sheet_thickness_mm"))
            .and_then(|v| v.as_f64())
            .or_else(|| {
                layer_design
                    .as_ref()
                    .and_then(|v| v.get("sheet_thickness_mm"))
                    .and_then(|v| v.as_f64())
            })
            .or_else(|| {
                layers
                    .first()
                    .and_then(|l| l.get("thickness_mm"))
                    .and_then(|v| v.as_f64())
            })
            .unwrap_or(30.0);

        let mat_val = match &detail.material {
            Some(m) => serde_json::to_value(m).unwrap_or_else(|_| json!({})),
            None => json!({
                "id": Value::Null,
                "name": "未指定材料",
                "grade": "",
                "status": "draft",
                "unit_price_cny_m2": Value::Null,
            }),
        };

        task_payloads.push(json!({
            "task_id": detail.task.id,
            "task_code": detail.task.task_code,
            "artifact_name": detail.task.artifact_name,
            "version_no": detail.task.version_no,
            "status": detail.task.status,
            "sheet_thickness_mm": sheet_thickness_mm,
            "material": mat_val,
            "layers": layers,
        }));
    }

    let tasks_val = Value::Array(task_payloads);
    sidecar.nest_multi_task_layers(
        &tasks_val,
        sheet_length_mm,
        sheet_width_mm,
        margin_mm,
        part_gap_mm,
        kerf_mm,
        allow_rotation,
        eq_val.as_ref(),
        forced_rotation_deg,
    )
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn run_multi_task_nesting(
    task_ids: Vec<i64>,
    equipment_id: Option<i64>,
    sheet_length_mm: f64,
    sheet_width_mm: f64,
    margin_mm: f64,
    part_gap_mm: f64,
    allow_rotation: bool,
    forced_rotation_deg: Option<i64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        execute_multi_task_nesting(
            &task_ids,
            equipment_id,
            sheet_length_mm,
            sheet_width_mm,
            margin_mm,
            part_gap_mm,
            allow_rotation,
            forced_rotation_deg,
            &database,
            &sidecar,
        )
    })
    .await
}

#[tauri::command]
fn save_nesting_batch(
    input: SaveNestingBatchInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<NestingBatchDetail, String> {
    database.save_nesting_batch(&input)
}

#[tauri::command]
fn list_nesting_batches(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<NestingBatchSummary>, String> {
    database.list_nesting_batches()
}

#[tauri::command]
fn get_nesting_batch_detail(
    batch_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<NestingBatchDetail, String> {
    database.get_nesting_batch_detail(batch_id)
}

#[tauri::command]
fn delete_nesting_batch(
    batch_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    database.delete_nesting_batch(batch_id)
}

#[tauri::command]
async fn pick_multi_dxf_export_directory(
    window: tauri::Window,
    app: tauri::AppHandle,
) -> Result<Option<String>, String> {
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("选择多任务拼板 DXF 导出目录（按板输出）")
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
async fn export_multi_task_nested_dxf(
    output_dir: String,
    multi_nesting_result: Value,
    batch_code: String,
    equipment_name: String,
    chord_tolerance_mm: Option<f64>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        sidecar.export_multi_task_nested_dxf(
            &output_dir,
            &multi_nesting_result,
            &batch_code,
            &equipment_name,
            chord_tolerance_mm,
        )
    })
    .await
}

#[tauri::command]
async fn export_saved_batch_dxf(
    batch_id: i64,
    output_dir: String,
    chord_tolerance_mm: Option<f64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_nesting_batch_detail(batch_id)?;
        let parsed: Value = serde_json::from_str(&detail.result_json)
            .map_err(|err| format!("历史批次拼板数据解析失败：{err}"))?;
        sidecar.export_multi_task_nested_dxf(
            &output_dir,
            &parsed,
            &detail.batch.batch_code,
            &detail.batch.equipment_name,
            chord_tolerance_mm,
        )
    })
    .await
}

#[tauri::command]
fn list_cost_report_months(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<CostReportMonthOption>, String> {
    database.list_cost_report_months()
}

#[tauri::command]
fn get_monthly_cost_report(
    month: String,
    database: tauri::State<'_, DatabaseState>,
) -> Result<MonthlyCostReport, String> {
    database.get_monthly_cost_report(&month)
}

#[tauri::command]
async fn pick_cost_report_csv_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    let safe_name =
        sanitize_default_filename_with_ext(&default_filename, "csv", "packstudio_cost_report.csv");
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("导出月度耗材成本报表 (CSV)")
        .set_file_name(&safe_name)
        .set_can_create_directories(true)
        .add_filter("CSV 表格文件", &["csv"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径不是有效的本地文件路径: {err}"))?;
            let has_csv_ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("csv"))
                .unwrap_or(false);
            if !has_csv_ext {
                path.set_extension("csv");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

#[derive(Debug, Serialize)]
struct CostReportCsvExportResult {
    file_path: String,
    month: String,
    task_count: i64,
    material_group_count: i64,
    total_area_m2: f64,
    total_cost_cny: f64,
    file_size_bytes: usize,
}

#[tauri::command]
async fn export_monthly_cost_report_csv(
    month: String,
    output_path: String,
    database: tauri::State<'_, DatabaseState>,
) -> Result<CostReportCsvExportResult, String> {
    let database = database.inner().clone();
    run_blocking(move || {
        let report = database.get_monthly_cost_report(&month)?;
        let csv_content = build_monthly_cost_report_csv(&report);
        let mut path = PathBuf::from(output_path.trim());
        if path.as_os_str().is_empty() {
            return Err("导出 CSV 路径不能为空".to_string());
        }
        let has_csv = path
            .extension()
            .and_then(|e| e.to_str())
            .map(|e| e.eq_ignore_ascii_case("csv"))
            .unwrap_or(false);
        if !has_csv {
            path.set_extension("csv");
        }
        if let Some(parent) = path.parent() {
            if !parent.as_os_str().is_empty() && !parent.exists() {
                return Err(format!("导出目录不存在：{}", parent.display()));
            }
        }
        let bytes = csv_content.as_bytes();
        fs::write(&path, bytes).map_err(|err| format!("写入成本报表 CSV 失败：{err}"))?;
        let canonical = fs::canonicalize(&path).unwrap_or(path);
        Ok(CostReportCsvExportResult {
            file_path: canonical.display().to_string(),
            month: report.month,
            task_count: report.total_task_count,
            material_group_count: report.total_material_groups,
            total_area_m2: report.total_area_m2,
            total_cost_cny: report.total_cost_cny,
            file_size_bytes: bytes.len(),
        })
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn generate_layer_plan(
    base_polyline_mm: Vec<[f64; 2]>,
    artifact_height_mm: f64,
    sheet_thickness_mm: f64,
    default_offset_mm: f64,
    tolerance_mm: f64,
    layer_overrides: Option<Value>,
    profile_layer_scales: Option<Value>,
    profile_mode: Option<String>,
    profile_fallback_reason: Option<String>,
    no_pressure_zones: Option<Value>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        sidecar.generate_layer_plan(
            &base_polyline_mm,
            artifact_height_mm,
            sheet_thickness_mm,
            default_offset_mm,
            tolerance_mm,
            layer_overrides.as_ref(),
            profile_layer_scales.as_ref(),
            profile_mode.as_deref(),
            profile_fallback_reason.as_deref(),
            no_pressure_zones.as_ref(),
        )
    })
    .await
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
async fn export_capture_dxf(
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
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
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
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn export_layered_dxf(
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
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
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
    })
    .await
}

#[tauri::command]
fn preview_clean_old_data(
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<standard_data::CleanupPreview, String> {
    database.preview_clean_old_data(&paths.photos_dir, &paths.trial_photos_dir)
}

#[tauri::command]
async fn backup_and_reset_to_standard(
    app: tauri::AppHandle,
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<standard_data::BackupAndCleanReport, String> {
    let app_version = app.package_info().version.to_string();
    let database = database.inner().clone();
    let backup_paths = backup_paths.inner().clone();
    run_blocking(move || standard_data::backup_and_clean(&database, &backup_paths, &app_version, false)).await
}

#[tauri::command]
async fn backup_clean_and_import_demo(
    app: tauri::AppHandle,
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<standard_data::BackupAndCleanReport, String> {
    let app_version = app.package_info().version.to_string();
    let database = database.inner().clone();
    let backup_paths = backup_paths.inner().clone();
    run_blocking(move || standard_data::backup_and_clean(&database, &backup_paths, &app_version, true)).await
}

#[tauri::command]
fn import_demo_dataset(
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<demo_data::DemoImportReport, String> {
    database.import_demo_dataset(&paths.photos_dir)
}

#[tauri::command]
fn clear_demo_dataset(
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<demo_data::DemoClearReport, String> {
    database.clear_demo_dataset(&paths.photos_dir)
}

#[tauri::command]
fn list_tasks(database: tauri::State<'_, DatabaseState>) -> Result<Vec<PackagingTask>, String> {
    database.list_tasks()
}

#[tauri::command]
fn get_task_detail(
    task_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<TaskDetail, String> {
    database.get_task_detail(task_id)
}

#[tauri::command]
fn get_task_by_capture_project(
    project_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<Option<PackagingTask>, String> {
    database.get_task_by_capture_project(project_id)
}

#[tauri::command]
fn create_task(
    input: TaskInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<TaskDetail, String> {
    database.create_task(&input)
}

#[tauri::command]
fn update_task(
    id: i64,
    input: TaskInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<TaskDetail, String> {
    database.update_task(id, &input)
}

#[tauri::command]
fn set_task_capture_mode(
    task_id: i64,
    mode: String,
    database: tauri::State<'_, DatabaseState>,
) -> Result<PackagingTask, String> {
    database.set_task_capture_mode(task_id, &mode)
}

#[tauri::command]
fn delete_task(
    task_id: i64,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<(), String> {
    let files = database.delete_task(task_id)?;
    for p in [
        files.photo_path,
        files.rectified_photo_path,
        files.front_photo_path,
        files.side_photo_path,
        files.orientation_photo_path,
    ]
    .into_iter()
    .flatten()
    {
        cleanup_managed_photo(&paths.photos_dir, &p);
    }
    for trial_photo in files.trial_photo_paths {
        cleanup_managed_photo(&paths.trial_photos_dir, &trial_photo);
    }
    Ok(())
}

fn thresholds_json(database: &DatabaseState) -> Result<Value, String> {
    let thresholds = database.load_rules_thresholds()?;
    serde_json::to_value(&thresholds).map_err(|err| format!("规则阈值无法序列化：{err}"))
}

fn run_rationality_check(
    database: &DatabaseState,
    sidecar: &SidecarManager,
    payload: Value,
) -> Result<Value, String> {
    let thresholds = thresholds_json(database)?;
    let mut body = payload;
    if let Some(obj) = body.as_object_mut() {
        obj.insert("thresholds".to_string(), thresholds.clone());
    }
    sidecar
        .call(
            "check_design_rationality",
            Some(json!({
                "payload": body,
                "thresholds": thresholds,
            })),
        )
        .map_err(|err| format!("合理性检查未能完成，已中止：{err}"))
}

fn task_compare_record(detail: &TaskDetail) -> Result<Value, String> {
    let design: Value = detail
        .project
        .layer_design_json
        .as_deref()
        .and_then(|text| serde_json::from_str(text).ok())
        .ok_or_else(|| format!("任务 {} 还没有分层方案。", detail.task.task_code))?;
    let plan = design
        .get("plan")
        .filter(|v| !v.is_null())
        .ok_or_else(|| format!("任务 {} 还没有分层方案。", detail.task.task_code))?;
    let layers = plan
        .get("layers")
        .and_then(|v| v.as_array())
        .filter(|rows| !rows.is_empty())
        .ok_or_else(|| format!("任务 {} 的分层轮廓为空。", detail.task.task_code))?;
    let polyline = layers[0]
        .get("polyline_mm")
        .cloned()
        .filter(|v| v.as_array().map(|rows| rows.len()).unwrap_or(0) >= 3)
        .ok_or_else(|| format!("任务 {} 的切割轮廓无效。", detail.task.task_code))?;
    let height = plan
        .get("artifact_height_mm")
        .and_then(|v| v.as_f64())
        .or_else(|| design.get("artifact_height_mm").and_then(|v| v.as_f64()))
        .or(detail.task.height_mm)
        .ok_or_else(|| format!("任务 {} 缺少器物高度。", detail.task.task_code))?;
    let thickness = plan
        .get("sheet_thickness_mm")
        .and_then(|v| v.as_f64())
        .or_else(|| design.get("sheet_thickness_mm").and_then(|v| v.as_f64()))
        .or_else(|| layers[0].get("thickness_mm").and_then(|v| v.as_f64()))
        .unwrap_or(30.0);
    let material = match &detail.material {
        Some(material) => serde_json::to_value(material).unwrap_or_else(|_| json!({})),
        None => json!({
            "id": Value::Null,
            "name": "未指定材料",
            "grade": "",
            "status": "draft",
            "unit_price_cny_m2": Value::Null,
            "thickness_specs_mm": [],
        }),
    };
    let specs = material
        .get("thickness_specs_mm")
        .cloned()
        .unwrap_or_else(|| json!([]));
    Ok(json!({
        "task_id": detail.task.id,
        "task_code": detail.task.task_code,
        "artifact_name": detail.task.artifact_name,
        "version_no": detail.task.version_no,
        "status": detail.task.status,
        "cut_polyline_mm": polyline,
        "artifact_height_mm": height,
        "current_thickness_mm": thickness,
        "thickness_specs_mm": specs,
        "material": material,
        "unit_price_cny_m2": material.get("unit_price_cny_m2").cloned().unwrap_or(Value::Null),
    }))
}

#[tauri::command]
fn get_rules_thresholds(
    database: tauri::State<'_, DatabaseState>,
) -> Result<RulesThresholds, String> {
    database.load_rules_thresholds()
}

#[tauri::command]
fn save_rules_thresholds(
    input: RulesThresholds,
    database: tauri::State<'_, DatabaseState>,
) -> Result<RulesThresholds, String> {
    database.save_rules_thresholds(&input)
}

#[tauri::command]
async fn compare_material_schemes(
    params: Value,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let thresholds = thresholds_json(&database)?;
        let mut body = params;
        let obj = body
            .as_object_mut()
            .ok_or_else(|| "省料对比参数无效。".to_string())?;
        if !obj.contains_key("thresholds") {
            obj.insert("thresholds".to_string(), thresholds);
        }
        sidecar.call("compare_material_schemes", Some(body))
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn compare_batch_schemes(
    task_ids: Vec<i64>,
    sheet_length_mm: f64,
    sheet_width_mm: f64,
    margin_mm: f64,
    part_gap_mm: f64,
    allow_rotation: bool,
    equipment_id: Option<i64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        if task_ids.is_empty() {
            return Err("请至少勾选 1 个任务再试算省料方案。".to_string());
        }
        let mut tasks = Vec::with_capacity(task_ids.len());
        for id in &task_ids {
            let detail = database.get_task_detail(*id)?;
            tasks.push(task_compare_record(&detail)?);
        }
        let equipment = equipment_id.and_then(|id| {
            database
                .list_equipment()
                .ok()
                .and_then(|rows| rows.into_iter().find(|item| item.id == id))
        });
        let thresholds = database.load_rules_thresholds()?;
        sidecar.call(
            "compare_batch_schemes",
            Some(json!({
                "tasks": tasks,
                "sheet_length_mm": sheet_length_mm,
                "sheet_width_mm": sheet_width_mm,
                "margin_mm": margin_mm,
                "part_gap_mm": part_gap_mm,
                "kerf_mm": equipment.as_ref().map(|item| item.kerf_mm).unwrap_or(0.0),
                "max_thickness_mm": equipment.as_ref().map(|item| item.max_thickness_mm),
                "sheet_specs_mm": thresholds.sheet_specs_mm,
                "current_rotation_mode": if allow_rotation { "auto" } else { "fixed" },
                "current_rotation_deg": if allow_rotation { Value::Null } else { json!(0) },
                "thresholds": thresholds,
            })),
        )
    })
    .await
}

#[tauri::command]
fn list_remnant_stock(
    status: Option<String>,
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<rules_db::RemnantStock>, String> {
    database.list_remnants(status.as_deref())
}

#[tauri::command]
fn register_remnant(
    input: RegisterRemnantInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<rules_db::RemnantStock, String> {
    database.register_remnant(&input)
}

#[tauri::command]
fn consume_remnants(
    remnant_ids: Vec<i64>,
    consumed_by_task_id: Option<i64>,
    consumed_by_batch_code: Option<String>,
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<rules_db::RemnantStock>, String> {
    database.consume_remnants(
        &remnant_ids,
        consumed_by_task_id,
        consumed_by_batch_code.as_deref().unwrap_or(""),
    )
}

#[tauri::command]
async fn detect_remnant_rectangles(
    nesting_result: Value,
    material_id: Option<i64>,
    material_name: String,
    thickness_mm: Option<f64>,
    source_batch_code: String,
    source_task_id: Option<i64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let thresholds = database.load_rules_thresholds()?;
        sidecar.call(
            "detect_remnant_rectangles",
            Some(json!({
                "nesting_result": nesting_result,
                "remnant_min_mm": thresholds.remnant_min_mm,
                "material_id": material_id,
                "material_name": material_name,
                "thickness_mm": thickness_mm,
                "source_batch_code": source_batch_code,
                "source_task_id": source_task_id,
            })),
        )
    })
    .await
}

#[tauri::command]
#[allow(clippy::too_many_arguments)]
async fn plan_nesting_with_remnants(
    layers: Value,
    sheet_length_mm: f64,
    sheet_width_mm: f64,
    margin_mm: f64,
    part_gap_mm: f64,
    kerf_mm: f64,
    allow_rotation: bool,
    forced_rotation_deg: Option<i64>,
    required_thickness_mm: Option<f64>,
    material_id: Option<i64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let remnants = database.list_remnants(Some("available"))?;
        sidecar.call(
            "plan_nesting_with_remnants",
            Some(json!({
                "layers": layers,
                "remnants": remnants,
                "sheet_length_mm": sheet_length_mm,
                "sheet_width_mm": sheet_width_mm,
                "margin_mm": margin_mm,
                "part_gap_mm": part_gap_mm,
                "kerf_mm": kerf_mm,
                "allow_rotation": allow_rotation,
                "forced_rotation_deg": forced_rotation_deg,
                "required_thickness_mm": required_thickness_mm,
                "material_id": material_id,
            })),
        )
    })
    .await
}

#[tauri::command]
fn apply_scheme_thicknesses(
    assignments: Vec<ThicknessAssignment>,
    database: tauri::State<'_, DatabaseState>,
) -> Result<usize, String> {
    database.apply_thickness_assignments(&assignments)
}

#[tauri::command]
async fn check_design_rationality(
    payload: Value,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || run_rationality_check(&database, &sidecar, payload)).await
}

#[tauri::command]
async fn check_task_rationality(
    task_id: i64,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_task_detail(task_id)?;
        let payload = rules_db::build_rationality_payload(&detail);
        let mut report = run_rationality_check(&database, &sidecar, payload)?;
        if let Some(obj) = report.as_object_mut() {
            obj.insert("task_id".to_string(), json!(task_id));
            obj.insert("task_code".to_string(), json!(detail.task.task_code));
        }
        Ok(report)
    })
    .await
}

#[tauri::command]
async fn check_tasks_rationality(
    task_ids: Vec<i64>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        if task_ids.is_empty() {
            return Err("没有要检查的任务。".to_string());
        }
        let mut items = Vec::new();
        let mut red_count = 0i64;
        let mut yellow_count = 0i64;
        for task_id in &task_ids {
            let detail = database.get_task_detail(*task_id)?;
            let payload = rules_db::build_rationality_payload(&detail);
            let report = run_rationality_check(&database, &sidecar, payload)?;
            red_count += report.get("red_count").and_then(|v| v.as_i64()).unwrap_or(0);
            yellow_count += report.get("yellow_count").and_then(|v| v.as_i64()).unwrap_or(0);
            if let Some(rows) = report.get("items").and_then(|v| v.as_array()) {
                for row in rows {
                    let mut copy = row.clone();
                    if let Some(obj) = copy.as_object_mut() {
                        let title = obj
                            .get("title")
                            .and_then(|v| v.as_str())
                            .unwrap_or("检查项")
                            .to_string();
                        let task_code = detail.task.task_code.clone();
                        obj.insert("title".to_string(), json!(format!("{task_code} · {title}")));
                        obj.insert("task_id".to_string(), json!(detail.task.id));
                    }
                    items.push(copy);
                }
            }
        }
        let blocks = red_count > 0;
        Ok(json!({
            "unit": "mm",
            "engine": "rules",
            "mutates_drawing": false,
            "task_ids": task_ids,
            "items": items,
            "red_count": red_count,
            "yellow_count": yellow_count,
            "blocks_finalize": blocks,
            "requires_acknowledgement": yellow_count > 0 && !blocks,
            "summary": if blocks {
                "存在红色项，不能定稿或导出。"
            } else if yellow_count > 0 {
                "存在黄色项，确认并留痕后可以放行。"
            } else {
                "合理性检查通过。"
            },
        }))
    })
    .await
}

#[tauri::command]
async fn acknowledge_rules_export(
    task_ids: Vec<i64>,
    actor: String,
    reason: String,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        if task_ids.is_empty() {
            return Err("没有要留痕的任务。".to_string());
        }
        if reason.trim().chars().count() < 2 {
            return Err("黄色项放行需要至少 2 个字的理由。".to_string());
        }
        for task_id in &task_ids {
            let detail = database.get_task_detail(*task_id)?;
            let payload = rules_db::build_rationality_payload(&detail);
            let report = run_rationality_check(&database, &sidecar, payload)?;
            let decision = rules_db::gate_rationality_report(&report, true, &reason)?;
            database.insert_rules_audit(
                *task_id,
                "rules_yellow_acknowledged_export",
                &actor,
                &reason,
                &decision.summary,
            )?;
        }
        Ok(json!({ "acknowledged": true, "task_ids": task_ids }))
    })
    .await
}

#[tauri::command]
async fn finalize_task(
    input: FinalizeTaskInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<TaskDetail, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_task_detail(input.task_id)?;
        let payload = rules_db::build_rationality_payload(&detail);
        let report = run_rationality_check(&database, &sidecar, payload)?;
        let decision =
            rules_db::gate_rationality_report(&report, input.acknowledge_yellow, &input.override_reason)?;
        let mut gated = input.clone();
        if decision.force_unfinalized {
            gated.force_unfinalized = true;
        }
        let saved = database.finalize_task(&gated)?;
        if decision.yellow_count > 0 {
            database.insert_rules_audit(
                gated.task_id,
                "rules_yellow_acknowledged",
                &gated.actor,
                &gated.override_reason,
                &decision.summary,
            )?;
        }
        Ok(saved)
    })
    .await
}

#[tauri::command]
fn mark_task_packed(
    task_id: i64,
    actor: String,
    database: tauri::State<'_, DatabaseState>,
) -> Result<TaskDetail, String> {
    database.mark_task_packed(task_id, &actor)
}

fn copy_managed_photo_for_clone(
    src_path: Option<&str>,
    dest_dir: &Path,
    prefix: &str,
) -> Result<Option<String>, String> {
    let Some(raw) = src_path else {
        return Ok(None);
    };
    let src = Path::new(raw);
    if !src.is_file() {
        return Ok(None);
    }
    fs::create_dir_all(dest_dir)
        .map_err(|err| format!("failed to create photos directory: {err}"))?;
    let ext = src
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .filter(|e| matches!(e.as_str(), "jpg" | "jpeg" | "png"))
        .unwrap_or_else(|| "png".to_string());
    let epoch_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let dest = dest_dir.join(format!("{prefix}_{epoch_ms}.{ext}"));
    fs::copy(src, &dest).map_err(|err| format!("failed to copy photo {}: {err}", src.display()))?;
    Ok(Some(dest.display().to_string()))
}

#[tauri::command]
async fn create_task_version(
    source_task_id: i64,
    actor: String,
    version_note: String,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<TaskDetail, String> {
    let database = database.inner().clone();
    let paths = paths.inner().clone();
    run_blocking(move || {
        let source = database.get_task_detail(source_task_id)?;
        let copied_photo = copy_managed_photo_for_clone(
            source.project.photo_path.as_deref(),
            &paths.photos_dir,
            &format!("ver_src{source_task_id}_orig"),
        )?;
        let copied_rect = copy_managed_photo_for_clone(
            source.project.rectified_photo_path.as_deref(),
            &paths.photos_dir,
            &format!("ver_src{source_task_id}_rectified"),
        )?;
        let copied_front = copy_managed_photo_for_clone(
            source.project.front_photo_path.as_deref(),
            &paths.photos_dir,
            &format!("ver_src{source_task_id}_front"),
        )?;
        let copied_side = copy_managed_photo_for_clone(
            source.project.side_photo_path.as_deref(),
            &paths.photos_dir,
            &format!("ver_src{source_task_id}_side"),
        )?;
        let copied_orient = copy_managed_photo_for_clone(
            source.task.orientation_photo_path.as_deref(),
            &paths.photos_dir,
            &format!("ver_src{source_task_id}_orient"),
        )?;

        match database.create_task_version(
            source_task_id,
            &actor,
            &version_note,
            copied_photo.as_deref(),
            copied_rect.as_deref(),
            copied_front.as_deref(),
            copied_side.as_deref(),
            copied_orient.as_deref(),
        ) {
            Ok(detail) => Ok(detail),
            Err(err) => {
                for p in [copied_photo, copied_rect, copied_front, copied_side, copied_orient]
                    .into_iter()
                    .flatten()
                {
                    cleanup_managed_photo(&paths.photos_dir, &p);
                }
                Err(err)
            }
        }
    })
    .await
}

#[tauri::command]
async fn upload_task_orientation_photo(
    request: tauri::ipc::Request<'_>,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<TaskDetail, String> {
    let headers = request.headers();
    let task_id: i64 = headers
        .get("x-task-id")
        .and_then(|v| v.to_str().ok())
        .ok_or_else(|| "missing x-task-id header".to_string())?
        .parse()
        .map_err(|_| "invalid x-task-id header".to_string())?;

    let encoded_name = headers
        .get("x-photo-filename")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("orientation.png");
    let filename = percent_decode_utf8(encoded_name).unwrap_or_else(|_| "orientation.png".to_string());
    let ext = validate_image_extension(&filename)?;

    let bytes = match request.body() {
        tauri::ipc::InvokeBody::Raw(data) => data.to_vec(),
        tauri::ipc::InvokeBody::Json(_) => {
            return Err("expected raw binary image payload".to_string())
        }
    };
    if bytes.is_empty() {
        return Err("朝向照片文件为空".to_string());
    }
    if bytes.len() > 64 * 1024 * 1024 {
        return Err("朝向照片超过 64MB 上限，请压缩后再试".to_string());
    }

    let database = database.inner().clone();
    let paths = paths.inner().clone();
    run_blocking(move || {
        let existing = database.get_task_detail(task_id)?;
        if existing.task.is_locked {
            return Err("任务已定稿锁定，不能上传或修改摆放朝向照片；如需修改请先新建版本。".to_string());
        }

        fs::create_dir_all(&paths.photos_dir)
            .map_err(|err| format!("无法创建照片目录：{err}"))?;

        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let dest_path = paths
            .photos_dir
            .join(format!("task_{task_id}_orientation_{epoch_ms}.{ext}"));
        fs::write(&dest_path, &bytes).map_err(|err| format!("保存朝向照片失败：{err}"))?;

        let dest_str = dest_path.display().to_string();
        match database.update_task_orientation_photo(task_id, &dest_str, &filename) {
            Ok(updated) => {
                if let Some(old_path) = existing.task.orientation_photo_path {
                    if old_path != dest_str {
                        cleanup_managed_photo(&paths.photos_dir, &old_path);
                    }
                }
                Ok(updated)
            }
            Err(err) => {
                let _ = fs::remove_file(&dest_path);
                Err(err)
            }
        }
    })
    .await
}

#[tauri::command]
fn read_task_orientation_photo_bytes(
    task_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<tauri::ipc::Response, String> {
    let detail = database.get_task_detail(task_id)?;
    let photo_path = detail
        .task
        .orientation_photo_path
        .ok_or_else(|| "该任务尚未上传摆放朝向照片".to_string())?;
    let bytes = fs::read(&photo_path)
        .map_err(|err| format!("无法读取摆放朝向照片文件 ({photo_path}): {err}"))?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
fn clear_task_orientation_photo(
    task_id: i64,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<TaskDetail, String> {
    let (updated, old_path) = database.clear_task_orientation_photo(task_id)?;
    if let Some(old_p) = old_path {
        cleanup_managed_photo(&paths.photos_dir, &old_p);
    }
    Ok(updated)
}

#[tauri::command]
fn create_trial_fitting(
    input: TrialFittingInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<TrialFittingRecord, String> {
    database.create_trial_fitting(&input)
}

#[tauri::command]
async fn upload_trial_fitting_photo(
    request: tauri::ipc::Request<'_>,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<TrialFittingRecord, String> {
    let headers = request.headers();
    let trial_id: i64 = headers
        .get("x-trial-id")
        .and_then(|v| v.to_str().ok())
        .ok_or_else(|| "missing x-trial-id header".to_string())?
        .parse()
        .map_err(|_| "invalid x-trial-id header".to_string())?;

    let encoded_name = headers
        .get("x-photo-filename")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("trial.png");
    let filename = percent_decode_utf8(encoded_name).unwrap_or_else(|_| "trial.png".to_string());
    let ext = validate_image_extension(&filename)?;

    let bytes = match request.body() {
        tauri::ipc::InvokeBody::Raw(data) => data.to_vec(),
        tauri::ipc::InvokeBody::Json(_) => {
            return Err("expected raw binary image payload".to_string())
        }
    };
    if bytes.is_empty() {
        return Err("试装照片文件为空".to_string());
    }
    if bytes.len() > 64 * 1024 * 1024 {
        return Err("试装照片超过 64MB 上限，请压缩后再试".to_string());
    }

    let database = database.inner().clone();
    let paths = paths.inner().clone();
    run_blocking(move || {
        let existing = database.get_trial_fitting(trial_id)?;
        let task_detail = database.get_task_detail(existing.task_id)?;
        if task_detail.task.is_locked {
            return Err("任务已定稿锁定，不能上传或修改试装照片。".to_string());
        }

        fs::create_dir_all(&paths.trial_photos_dir)
            .map_err(|err| format!("failed to create trial photos directory: {err}"))?;

        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let dest_path = paths
            .trial_photos_dir
            .join(format!("task_{}_trial_{}_{epoch_ms}.{ext}", existing.task_id, trial_id));
        fs::write(&dest_path, &bytes).map_err(|err| format!("保存试装照片失败：{err}"))?;

        let dest_str = dest_path.display().to_string();
        match database.update_trial_fitting_photo(trial_id, &dest_str, &filename) {
            Ok(updated) => {
                if let Some(old_path) = existing.photo_path {
                    if old_path != dest_str {
                        cleanup_managed_photo(&paths.trial_photos_dir, &old_path);
                    }
                }
                Ok(updated)
            }
            Err(err) => {
                let _ = fs::remove_file(&dest_path);
                Err(err)
            }
        }
    })
    .await
}

#[tauri::command]
fn read_trial_fitting_photo_bytes(
    trial_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<tauri::ipc::Response, String> {
    let record = database.get_trial_fitting(trial_id)?;
    let photo_path = record
        .photo_path
        .ok_or_else(|| "该试装记录尚未上传照片".to_string())?;
    let bytes = fs::read(&photo_path)
        .map_err(|err| format!("无法读取试装照片文件 ({photo_path}): {err}"))?;
    Ok(tauri::ipc::Response::new(bytes))
}

#[tauri::command]
fn delete_trial_fitting(
    trial_id: i64,
    database: tauri::State<'_, DatabaseState>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<(), String> {
    let old_photo = database.delete_trial_fitting(trial_id)?;
    if let Some(photo_path) = old_photo {
        cleanup_managed_photo(&paths.trial_photos_dir, &photo_path);
    }
    Ok(())
}

#[tauri::command]
fn apply_trial_gap_adjustment(
    task_id: i64,
    trial_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<TaskDetail, String> {
    database.apply_trial_gap_adjustment(task_id, trial_id)
}

#[tauri::command]
async fn pick_rppack_save_path(
    window: tauri::Window,
    app: tauri::AppHandle,
    default_filename: String,
) -> Result<Option<String>, String> {
    let safe_name =
        sanitize_default_filename_with_ext(&default_filename, "rppack", "packstudio_project.rppack");
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("导出 PackStudio 项目文件 (.rppack)")
        .set_file_name(&safe_name)
        .set_can_create_directories(true)
        .add_filter("PackStudio 项目文件", &["rppack"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径不是有效的本地文件路径: {err}"))?;
            let has_ext = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("rppack"))
                .unwrap_or(false);
            if !has_ext {
                path.set_extension("rppack");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
async fn pick_rppack_open_path(
    window: tauri::Window,
    app: tauri::AppHandle,
) -> Result<Option<String>, String> {
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("导入 PackStudio 项目文件 (.rppack)")
        .add_filter("PackStudio 项目文件", &["rppack"])
        .blocking_pick_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let path = file_path
                .into_path()
                .map_err(|err| format!("所选文件不是有效的本地文件路径: {err}"))?;
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
async fn export_task_rppack(
    task_id: i64,
    output_path: String,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_task_detail(task_id)?;
        let task_val = serde_json::to_value(&detail.task)
            .map_err(|err| format!("failed to serialize task: {err}"))?;
        let design_val = serde_json::to_value(&detail.project)
            .map_err(|err| format!("failed to serialize project: {err}"))?;
        let mat_val = match &detail.material {
            Some(m) => Some(
                serde_json::to_value(m)
                    .map_err(|err| format!("failed to serialize material: {err}"))?,
            ),
            None => None,
        };
        let eq_val = match &detail.equipment {
            Some(e) => Some(
                serde_json::to_value(e)
                    .map_err(|err| format!("failed to serialize equipment: {err}"))?,
            ),
            None => None,
        };
        let trials_val = serde_json::to_value(&detail.trial_fittings)
            .map_err(|err| format!("failed to serialize trial fittings: {err}"))?;
        let audits_val = serde_json::to_value(&detail.audit_logs)
            .map_err(|err| format!("failed to serialize audit logs: {err}"))?;

        let result = sidecar.export_rppack(
            &output_path,
            &task_val,
            &design_val,
            mat_val.as_ref(),
            eq_val.as_ref(),
            &trials_val,
            &audits_val,
            detail.project.photo_path.as_deref(),
            detail.project.rectified_photo_path.as_deref(),
            Some(0.1),
        )?;

        let exported_file = result
            .get("file_path")
            .and_then(|v| v.as_str())
            .unwrap_or(&output_path);
        let _ = database.record_task_audit_log(
            task_id,
            "rppack_exported",
            &detail.task.assignee,
            detail.material.as_ref().map(|m| m.name.as_str()).unwrap_or(""),
            detail.material.as_ref().map(|m| m.status.as_str()).unwrap_or(""),
            &format!(
                "导出项目文件 {}",
                Path::new(exported_file)
                    .file_name()
                    .and_then(|s| s.to_str())
                    .unwrap_or(exported_file)
            ),
            Some(&json!({ "file_path": exported_file }).to_string()),
        );

        Ok(result)
    })
    .await
}

fn parse_material_snapshot(val: &Value) -> Option<MaterialInput> {
    let obj = val.as_object()?;
    let name = obj.get("name")?.as_str()?.trim().to_string();
    if name.is_empty() {
        return None;
    }
    let specs: Vec<f64> = obj
        .get("thickness_specs_mm")
        .and_then(|v| v.as_array())
        .map(|arr| {
            arr.iter()
                .filter_map(|x| x.as_f64())
                .filter(|x| x.is_finite() && *x > 0.0)
                .collect()
        })
        .unwrap_or_else(|| vec![10.0, 20.0, 30.0, 50.0]);
    Some(MaterialInput {
        name,
        material_type: obj
            .get("material_type")
            .and_then(|v| v.as_str())
            .unwrap_or("cushion")
            .to_string(),
        grade: obj
            .get("grade")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        supplier: obj
            .get("supplier")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        density_kg_m3: obj.get("density_kg_m3").and_then(|v| v.as_f64()),
        thickness_specs_mm: if specs.is_empty() {
            vec![10.0, 20.0, 30.0, 50.0]
        } else {
            specs
        },
        ph_value: obj.get("ph_value").and_then(|v| v.as_f64()),
        test_report_no: obj
            .get("test_report_no")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        test_report_valid_until: obj
            .get("test_report_valid_until")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        status: obj
            .get("status")
            .and_then(|v| v.as_str())
            .unwrap_or("draft")
            .to_string(),
        unit_price_cny_m2: obj.get("unit_price_cny_m2").and_then(|v| v.as_f64()),
    })
}

fn parse_equipment_snapshot(val: &Value) -> Option<EquipmentInput> {
    let obj = val.as_object()?;
    let name = obj.get("name")?.as_str()?.trim().to_string();
    if name.is_empty() {
        return None;
    }
    Some(EquipmentInput {
        name,
        equipment_type: obj
            .get("equipment_type")
            .and_then(|v| v.as_str())
            .unwrap_or("oscillating_knife")
            .to_string(),
        model: obj
            .get("model")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        bed_length_mm: obj
            .get("bed_length_mm")
            .and_then(|v| v.as_f64())
            .unwrap_or(2500.0),
        bed_width_mm: obj
            .get("bed_width_mm")
            .and_then(|v| v.as_f64())
            .unwrap_or(1600.0),
        max_thickness_mm: obj
            .get("max_thickness_mm")
            .and_then(|v| v.as_f64())
            .unwrap_or(50.0),
        kerf_mm: obj.get("kerf_mm").and_then(|v| v.as_f64()).unwrap_or(0.0),
        output_format: obj
            .get("output_format")
            .and_then(|v| v.as_str())
            .unwrap_or("dxf")
            .to_string(),
        status: obj
            .get("status")
            .and_then(|v| v.as_str())
            .unwrap_or("draft")
            .to_string(),
    })
}

fn import_rppack_into_database(
    rppack_path: &str,
    database: &DatabaseState,
    sidecar: &SidecarManager,
    paths: &AppPaths,
) -> Result<ImportRppackResponse, String> {
    let epoch_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let staging_dir = paths.rppack_staging_dir.join(format!("import_{epoch_ms}"));
    fs::create_dir_all(&staging_dir)
        .map_err(|err| format!("failed to create rppack staging directory: {err}"))?;

    let unpack_res = sidecar.unpack_rppack(rppack_path, &staging_dir.display().to_string());
    let unpacked = match unpack_res {
        Ok(v) => v,
        Err(err) => {
            let _ = fs::remove_dir_all(&staging_dir);
            return Err(err);
        }
    };

    let mut copied_files: Vec<PathBuf> = Vec::new();
    let result = (|| -> Result<ImportRppackResponse, String> {
        let task_obj = unpacked
            .get("task")
            .and_then(|v| v.as_object())
            .ok_or_else(|| "项目文件缺少 task 数据".to_string())?;
        let design_obj = unpacked
            .get("design_params")
            .and_then(|v| v.as_object())
            .ok_or_else(|| "项目文件缺少 design_params 数据".to_string())?;

        let orig_photo_dest = copy_managed_photo_for_clone(
            unpacked
                .get("extracted_original_photo_path")
                .and_then(|v| v.as_str()),
            &paths.photos_dir,
            &format!("rppack_{epoch_ms}_orig"),
        )?;
        if let Some(ref p) = orig_photo_dest {
            copied_files.push(PathBuf::from(p));
        }

        let rect_photo_dest = copy_managed_photo_for_clone(
            unpacked
                .get("extracted_rectified_photo_path")
                .and_then(|v| v.as_str()),
            &paths.photos_dir,
            &format!("rppack_{epoch_ms}_rectified"),
        )?;
        if let Some(ref p) = rect_photo_dest {
            copied_files.push(PathBuf::from(p));
        }

        let front_photo_dest = copy_managed_photo_for_clone(
            unpacked
                .get("extracted_front_photo_path")
                .and_then(|v| v.as_str()),
            &paths.photos_dir,
            &format!("rppack_{epoch_ms}_front"),
        )?;
        if let Some(ref p) = front_photo_dest {
            copied_files.push(PathBuf::from(p));
        }

        let side_photo_dest = copy_managed_photo_for_clone(
            unpacked
                .get("extracted_side_photo_path")
                .and_then(|v| v.as_str()),
            &paths.photos_dir,
            &format!("rppack_{epoch_ms}_side"),
        )?;
        if let Some(ref p) = side_photo_dest {
            copied_files.push(PathBuf::from(p));
        }

        let orient_photo_dest = copy_managed_photo_for_clone(
            unpacked
                .get("extracted_orientation_photo_path")
                .and_then(|v| v.as_str()),
            &paths.photos_dir,
            &format!("rppack_{epoch_ms}_orient"),
        )?;
        if let Some(ref p) = orient_photo_dest {
            copied_files.push(PathBuf::from(p));
        }

        let mut imported_trials: Vec<ImportedTrialRecord> = Vec::new();
        if let Some(arr) = unpacked.get("trial_fittings").and_then(|v| v.as_array()) {
            for (idx, item) in arr.iter().enumerate() {
                let Some(t) = item.as_object() else {
                    continue;
                };
                let trial_photo_dest = copy_managed_photo_for_clone(
                    t.get("extracted_photo_path").and_then(|v| v.as_str()),
                    &paths.trial_photos_dir,
                    &format!("rppack_{epoch_ms}_trial_{idx}"),
                )?;
                if let Some(ref p) = trial_photo_dest {
                    copied_files.push(PathBuf::from(p));
                }
                imported_trials.push(ImportedTrialRecord {
                    recorded_at: t
                        .get("recorded_at")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                    fit_rating: t
                        .get("fit_rating")
                        .and_then(|v| v.as_str())
                        .unwrap_or("good")
                        .to_string(),
                    gap_adjustment_mm: t
                        .get("gap_adjustment_mm")
                        .and_then(|v| v.as_f64())
                        .unwrap_or(0.0),
                    notes: t
                        .get("notes")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                    operator: t
                        .get("operator")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                    photo_path: trial_photo_dest,
                    photo_filename: t
                        .get("photo_filename")
                        .and_then(|v| v.as_str())
                        .map(|s| s.to_string()),
                });
            }
        }

        let mut imported_audits: Vec<ImportedAuditLogRecord> = Vec::new();
        if let Some(arr) = unpacked.get("audit_logs").and_then(|v| v.as_array()) {
            for item in arr {
                let Some(a) = item.as_object() else {
                    continue;
                };
                imported_audits.push(ImportedAuditLogRecord {
                    action: a
                        .get("action")
                        .and_then(|v| v.as_str())
                        .unwrap_or("event")
                        .to_string(),
                    actor: a
                        .get("actor")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                    material_name: a
                        .get("material_name")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                    material_status: a
                        .get("material_status")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                    reason: a
                        .get("reason")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                    details_json: a
                        .get("details_json")
                        .and_then(|v| v.as_str())
                        .map(|s| s.to_string()),
                    created_at: a
                        .get("created_at")
                        .and_then(|v| v.as_str())
                        .unwrap_or("")
                        .to_string(),
                });
            }
        }

        let artifact_name = task_obj
            .get("artifact_name")
            .and_then(|v| v.as_str())
            .unwrap_or("导入文物任务")
            .to_string();
        let task_code = task_obj
            .get("task_code")
            .and_then(|v| v.as_str())
            .unwrap_or("PS-IMPORT")
            .to_string();
        let project_name = design_obj
            .get("name")
            .and_then(|v| v.as_str())
            .filter(|s| !s.trim().is_empty())
            .map(|s| s.to_string())
            .unwrap_or_else(|| format!("{task_code} {artifact_name}"));

        let source_filename = unpacked
            .get("source_filename")
            .and_then(|v| v.as_str())
            .unwrap_or("project.rppack")
            .to_string();

        let pkg = ImportedTaskPackage {
            task_uid: task_obj
                .get("task_uid")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            task_group_uid: task_obj
                .get("task_group_uid")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            version_no: task_obj
                .get("version_no")
                .and_then(|v| v.as_i64())
                .unwrap_or(1),
            artifact_name,
            task_code,
            artifact_type: task_obj
                .get("artifact_type")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            length_mm: task_obj.get("length_mm").and_then(|v| v.as_f64()),
            width_mm: task_obj.get("width_mm").and_then(|v| v.as_f64()),
            height_mm: task_obj.get("height_mm").and_then(|v| v.as_f64()),
            weight_g: task_obj.get("weight_g").and_then(|v| v.as_f64()),
            packaging_level: task_obj
                .get("packaging_level")
                .and_then(|v| v.as_str())
                .unwrap_or("grade_2")
                .to_string(),
            status: task_obj
                .get("status")
                .and_then(|v| v.as_str())
                .unwrap_or("designing")
                .to_string(),
            assignee: task_obj
                .get("assignee")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            notes: task_obj
                .get("notes")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            is_locked: task_obj
                .get("is_locked")
                .and_then(|v| v.as_bool())
                .unwrap_or(false),
            finalized_at: task_obj
                .get("finalized_at")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            finalized_by: task_obj
                .get("finalized_by")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            finalized_material_name: task_obj
                .get("finalized_material_name")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            finalized_material_status: task_obj
                .get("finalized_material_status")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            finalize_forced: task_obj
                .get("finalize_forced")
                .and_then(|v| v.as_bool())
                .unwrap_or(false),
            finalize_override_reason: task_obj
                .get("finalize_override_reason")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            box_design_json: task_obj
                .get("box_design_json")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            unit_outer_length_mm: task_obj.get("unit_outer_length_mm").and_then(|v| v.as_f64()),
            unit_outer_width_mm: task_obj.get("unit_outer_width_mm").and_then(|v| v.as_f64()),
            unit_outer_height_mm: task_obj.get("unit_outer_height_mm").and_then(|v| v.as_f64()),
            unit_inner_length_mm: task_obj.get("unit_inner_length_mm").and_then(|v| v.as_f64()),
            unit_inner_width_mm: task_obj.get("unit_inner_width_mm").and_then(|v| v.as_f64()),
            unit_inner_height_mm: task_obj.get("unit_inner_height_mm").and_then(|v| v.as_f64()),
            box_type: task_obj
                .get("box_type")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            label_orientation: task_obj
                .get("label_orientation")
                .and_then(|v| v.as_str())
                .unwrap_or("this_way_up")
                .to_string(),
            label_fragile: task_obj
                .get("label_fragile")
                .and_then(|v| v.as_bool())
                .unwrap_or(true),
            material_area_mm2: task_obj.get("material_area_mm2").and_then(|v| v.as_f64()),
            material_cost_cny: task_obj.get("material_cost_cny").and_then(|v| v.as_f64()),
            material_unit_price_cny_m2: task_obj
                .get("material_unit_price_cny_m2")
                .and_then(|v| v.as_f64()),
            cost_material_name: task_obj
                .get("cost_material_name")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            cost_sheet_thickness_mm: task_obj
                .get("cost_sheet_thickness_mm")
                .and_then(|v| v.as_f64()),
            cost_source_batch_code: task_obj
                .get("cost_source_batch_code")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            cost_updated_at: task_obj
                .get("cost_updated_at")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            orientation_notes: task_obj
                .get("orientation_notes")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            orientation_decided_by: task_obj
                .get("orientation_decided_by")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            orientation_photo_path: orient_photo_dest,
            orientation_photo_filename: task_obj
                .get("orientation_photo_filename")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            project_name,
            photo_path: orig_photo_dest,
            photo_filename: design_obj
                .get("photo_filename")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            photo_width_px: design_obj.get("photo_width_px").and_then(|v| v.as_i64()),
            photo_height_px: design_obj.get("photo_height_px").and_then(|v| v.as_i64()),
            calibration_p1_x_px: design_obj
                .get("calibration_p1_x_px")
                .and_then(|v| v.as_f64()),
            calibration_p1_y_px: design_obj
                .get("calibration_p1_y_px")
                .and_then(|v| v.as_f64()),
            calibration_p2_x_px: design_obj
                .get("calibration_p2_x_px")
                .and_then(|v| v.as_f64()),
            calibration_p2_y_px: design_obj
                .get("calibration_p2_y_px")
                .and_then(|v| v.as_f64()),
            calibration_length_mm: design_obj
                .get("calibration_length_mm")
                .and_then(|v| v.as_f64()),
            px_per_mm: design_obj.get("px_per_mm").and_then(|v| v.as_f64()),
            threshold_value: design_obj
                .get("threshold_value")
                .and_then(|v| v.as_i64())
                .unwrap_or(128),
            foreground_mode: design_obj
                .get("foreground_mode")
                .and_then(|v| v.as_str())
                .unwrap_or("auto")
                .to_string(),
            offset_mm: design_obj
                .get("offset_mm")
                .and_then(|v| v.as_f64())
                .unwrap_or(0.0),
            tolerance_mm: design_obj
                .get("tolerance_mm")
                .and_then(|v| v.as_f64())
                .unwrap_or(0.5),
            contour_result_json: design_obj
                .get("contour_result_json")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            manual_control_points_json: design_obj
                .get("manual_control_points_json")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            show_base_contour: design_obj
                .get("show_base_contour")
                .and_then(|v| v.as_bool())
                .unwrap_or(true),
            show_offset_contour: design_obj
                .get("show_offset_contour")
                .and_then(|v| v.as_bool())
                .unwrap_or(true),
            show_bbox: design_obj
                .get("show_bbox")
                .and_then(|v| v.as_bool())
                .unwrap_or(true),
            edit_nodes_mode: design_obj
                .get("edit_nodes_mode")
                .and_then(|v| v.as_bool())
                .unwrap_or(true),
            calibration_mode: design_obj
                .get("calibration_mode")
                .and_then(|v| v.as_str())
                .unwrap_or("auto")
                .to_string(),
            board_preset: design_obj
                .get("board_preset")
                .and_then(|v| v.as_str())
                .unwrap_or("A4")
                .to_string(),
            marker_center_dx_mm: design_obj
                .get("marker_center_dx_mm")
                .and_then(|v| v.as_f64())
                .unwrap_or(240.0),
            marker_center_dy_mm: design_obj
                .get("marker_center_dy_mm")
                .and_then(|v| v.as_f64())
                .unwrap_or(150.0),
            rectified_photo_path: rect_photo_dest,
            rectified_width_px: design_obj.get("rectified_width_px").and_then(|v| v.as_i64()),
            rectified_height_px: design_obj
                .get("rectified_height_px")
                .and_then(|v| v.as_i64()),
            calibration_params_json: design_obj
                .get("calibration_params_json")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            layer_design_json: design_obj
                .get("layer_design_json")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            nesting_design_json: design_obj
                .get("nesting_design_json")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            front_photo_path: front_photo_dest,
            front_photo_filename: design_obj
                .get("front_photo_filename")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            front_photo_width_px: design_obj.get("front_photo_width_px").and_then(|v| v.as_i64()),
            front_photo_height_px: design_obj.get("front_photo_height_px").and_then(|v| v.as_i64()),
            side_photo_path: side_photo_dest,
            side_photo_filename: design_obj
                .get("side_photo_filename")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            side_photo_width_px: design_obj.get("side_photo_width_px").and_then(|v| v.as_i64()),
            side_photo_height_px: design_obj.get("side_photo_height_px").and_then(|v| v.as_i64()),
            three_view_json: design_obj
                .get("three_view_json")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            material_snapshot: unpacked
                .get("material_snapshot")
                .and_then(parse_material_snapshot),
            equipment_snapshot: unpacked
                .get("equipment_snapshot")
                .and_then(parse_equipment_snapshot),
            trial_fittings: imported_trials,
            audit_logs: imported_audits,
            source_filename: source_filename.clone(),
        };

        let outcome = database.import_task_package(&pkg)?;
        let drawing_count = unpacked
            .get("drawing_count")
            .and_then(|v| v.as_u64())
            .unwrap_or(0) as usize;
        let has_job_sheet = unpacked
            .get("has_job_sheet")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);

        Ok(ImportRppackResponse {
            detail: outcome.detail,
            source_filename,
            material_created: outcome.material_created,
            equipment_created: outcome.equipment_created,
            uid_reassigned: outcome.uid_reassigned,
            drawing_count,
            has_job_sheet,
        })
    })();

    let _ = fs::remove_dir_all(&staging_dir);
    if result.is_err() {
        for f in copied_files {
            let _ = fs::remove_file(f);
        }
    }
    result
}

#[tauri::command]
async fn import_task_rppack(
    rppack_path: String,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<ImportRppackResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let paths = paths.inner().clone();
    run_blocking(move || import_rppack_into_database(&rppack_path, &database, &sidecar, &paths))
        .await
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

fn resolve_data_subdir(db_path: &Path, subdir: &str) -> PathBuf {
    db_path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."))
        .join(subdir)
}

#[derive(Debug, Serialize)]
struct AppRuntimeInfo {
    product_name: String,
    version: String,
    identifier: String,
    publisher: String,
    target_os: String,
    target_arch: String,
    sidecar_mode: String,
    sidecar_path: String,
    db_path: String,
    photos_dir: String,
    trial_photos_dir: String,
    updater_status: String,
    unit: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
struct WorkspaceSessionState {
    active_tab: String,
    selected_task_id: Option<i64>,
    active_capture_project_id: Option<i64>,
    task_draft_json: Option<String>,
    #[serde(default)]
    wizard_draft_json: Option<String>,
}

const SETTING_SESSION_ACTIVE_TAB: &str = "session.active_tab";
const SETTING_SESSION_SELECTED_TASK_ID: &str = "session.selected_task_id";
const SETTING_SESSION_ACTIVE_PROJECT_ID: &str = "session.active_capture_project_id";
const SETTING_SESSION_TASK_DRAFT_JSON: &str = "session.task_draft_json";
const SETTING_SESSION_WIZARD_DRAFT_JSON: &str = "session.wizard_draft_json";

#[tauri::command]
fn get_app_info(
    app: tauri::AppHandle,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    paths: tauri::State<'_, AppPaths>,
) -> Result<AppRuntimeInfo, String> {
    let pkg = app.package_info();
    let (sidecar_mode, sidecar_path) = sidecar.runtime_mode_info();
    Ok(AppRuntimeInfo {
        product_name: pkg.name.clone(),
        version: pkg.version.to_string(),
        identifier: app.config().identifier.clone(),
        publisher: "Red Phoenix".to_string(),
        target_os: std::env::consts::OS.to_string(),
        target_arch: std::env::consts::ARCH.to_string(),
        sidecar_mode: sidecar_mode.to_string(),
        sidecar_path,
        db_path: database.db_path().display().to_string(),
        photos_dir: paths.photos_dir.display().to_string(),
        trial_photos_dir: paths.trial_photos_dir.display().to_string(),
        updater_status: "disabled_manual_upgrade_reserved".to_string(),
        unit: "mm".to_string(),
    })
}

#[tauri::command]
fn list_outer_crates(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<OuterCrateProfile>, String> {
    database.list_outer_crates()
}

#[tauri::command]
fn create_outer_crate(
    input: OuterCrateInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<OuterCrateProfile, String> {
    database.create_outer_crate(&input)
}

#[tauri::command]
fn update_outer_crate(
    id: i64,
    input: OuterCrateInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<OuterCrateProfile, String> {
    database.update_outer_crate(id, &input)
}

#[tauri::command]
fn delete_outer_crate(
    id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    database.delete_outer_crate(id)
}

#[tauri::command]
async fn solve_crate_loading(
    crates: Value,
    items: Value,
    gap_mm: f64,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || sidecar.solve_crate_loading(&crates, &items, gap_mm)).await
}

#[tauri::command]
fn save_loading_plan(
    input: SaveLoadingPlanInput,
    database: tauri::State<'_, DatabaseState>,
) -> Result<LoadingPlanDetail, String> {
    database.save_loading_plan(&input)
}

#[tauri::command]
fn list_loading_plans(
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<LoadingPlanSummary>, String> {
    database.list_loading_plans()
}

#[tauri::command]
fn get_loading_plan_detail(
    plan_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<LoadingPlanDetail, String> {
    database.get_loading_plan_detail(plan_id)
}

#[tauri::command]
fn delete_loading_plan(
    plan_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    database.delete_loading_plan(plan_id)
}

#[tauri::command]
async fn pick_loading_pdf_path(
    default_filename: String,
    window: tauri::Window,
    app: tauri::AppHandle,
) -> Result<Option<String>, String> {
    let suggested = if default_filename.trim().is_empty() {
        "PackStudio_装箱作业单.pdf".to_string()
    } else if default_filename.to_lowercase().ends_with(".pdf") {
        default_filename
    } else {
        format!("{default_filename}.pdf")
    };
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title("保存外箱装箱作业单 PDF")
        .set_file_name(&suggested)
        .add_filter("PDF 文档", &["pdf"])
        .blocking_save_file();

    match selected {
        None => Ok(None),
        Some(file_path) => {
            let mut path = file_path
                .into_path()
                .map_err(|err| format!("所选保存路径无效：{err}"))?;
            let has_pdf = path
                .extension()
                .and_then(|e| e.to_str())
                .map(|e| e.eq_ignore_ascii_case("pdf"))
                .unwrap_or(false);
            if !has_pdf {
                path.set_extension("pdf");
            }
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
async fn export_loading_work_order_pdf(
    output_path: String,
    plan_meta: Value,
    loading_result: Value,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        sidecar.generate_loading_work_order_pdf(&output_path, &plan_meta, &loading_result)
    })
    .await
}

#[tauri::command]
async fn export_saved_loading_plan_pdf(
    plan_id: i64,
    output_path: String,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_loading_plan_detail(plan_id)?;
        let loading_result: Value = serde_json::from_str(&detail.result_json)
            .map_err(|err| format!("解析已保存装载方案 JSON 失败：{err}"))?;
        let plan_meta = json!({
            "plan_code": detail.plan.plan_code,
            "plan_name": detail.plan.plan_name,
            "shipment_no": detail.plan.shipment_no,
            "created_by": detail.plan.created_by,
            "notes": detail.plan.notes,
        });
        sidecar.generate_loading_work_order_pdf(&output_path, &plan_meta, &loading_result)
    })
    .await
}

#[tauri::command]
fn get_workspace_session(
    database: tauri::State<'_, DatabaseState>,
) -> Result<WorkspaceSessionState, String> {
    let active_tab = database
        .get_setting(SETTING_SESSION_ACTIVE_TAB)?
        .filter(|s| {
            matches!(
                s.as_str(),
                "wizard"
                    | "tasks"
                    | "capture"
                    | "batch_nesting"
                    | "crate_loading"
                    | "reports"
                    | "materials"
                    | "equipment"
                    | "guide"
                    | "settings"
            )
        })
        .unwrap_or_else(|| "wizard".to_string());
    let selected_task_id = database
        .get_setting(SETTING_SESSION_SELECTED_TASK_ID)?
        .and_then(|s| s.parse::<i64>().ok());
    let active_capture_project_id = database
        .get_setting(SETTING_SESSION_ACTIVE_PROJECT_ID)?
        .and_then(|s| s.parse::<i64>().ok());
    let task_draft_json = database
        .get_setting(SETTING_SESSION_TASK_DRAFT_JSON)?
        .filter(|s| !s.trim().is_empty());
    let wizard_draft_json = database
        .get_setting(SETTING_SESSION_WIZARD_DRAFT_JSON)?
        .filter(|s| !s.trim().is_empty());

    Ok(WorkspaceSessionState {
        active_tab,
        selected_task_id,
        active_capture_project_id,
        task_draft_json,
        wizard_draft_json,
    })
}

#[tauri::command]
fn save_workspace_session(
    state: WorkspaceSessionState,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    let tab = match state.active_tab.as_str() {
        "wizard"
        | "tasks"
        | "capture"
        | "batch_nesting"
        | "crate_loading"
        | "reports"
        | "materials"
        | "equipment"
        | "guide"
        | "settings" => state.active_tab.as_str(),
        _ => "wizard",
    };
    database.set_setting(SETTING_SESSION_ACTIVE_TAB, tab)?;
    match state.selected_task_id {
        Some(id) => database.set_setting(SETTING_SESSION_SELECTED_TASK_ID, &id.to_string())?,
        None => database.delete_setting(SETTING_SESSION_SELECTED_TASK_ID)?,
    }
    match state.active_capture_project_id {
        Some(id) => database.set_setting(SETTING_SESSION_ACTIVE_PROJECT_ID, &id.to_string())?,
        None => database.delete_setting(SETTING_SESSION_ACTIVE_PROJECT_ID)?,
    }
    match state.task_draft_json {
        Some(ref raw) if !raw.trim().is_empty() => {
            database.set_setting(SETTING_SESSION_TASK_DRAFT_JSON, raw)?
        }
        _ => database.delete_setting(SETTING_SESSION_TASK_DRAFT_JSON)?,
    }
    match state.wizard_draft_json {
        Some(ref raw) if !raw.trim().is_empty() => {
            database.set_setting(SETTING_SESSION_WIZARD_DRAFT_JSON, raw)?
        }
        _ => database.delete_setting(SETTING_SESSION_WIZARD_DRAFT_JSON)?,
    }
    Ok(())
}

#[tauri::command]
fn save_task_draft(
    draft_json: Option<String>,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    match draft_json {
        Some(ref raw) if !raw.trim().is_empty() => {
            database.set_setting(SETTING_SESSION_TASK_DRAFT_JSON, raw)
        }
        _ => database.delete_setting(SETTING_SESSION_TASK_DRAFT_JSON),
    }
}

#[tauri::command]
fn save_wizard_draft(
    draft_json: Option<String>,
    database: tauri::State<'_, DatabaseState>,
) -> Result<(), String> {
    match draft_json {
        Some(ref raw) if !raw.trim().is_empty() => {
            database.set_setting(SETTING_SESSION_WIZARD_DRAFT_JSON, raw)
        }
        _ => database.delete_setting(SETTING_SESSION_WIZARD_DRAFT_JSON),
    }
}

#[tauri::command]
fn get_backup_config(
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<BackupConfig, String> {
    backup::get_backup_config(&database, &backup_paths)
}

#[tauri::command]
fn save_backup_config(
    input: UpdateBackupConfigInput,
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<BackupConfig, String> {
    backup::save_backup_config(&database, &backup_paths, &input)
}

#[tauri::command]
async fn pick_backup_directory(
    window: tauri::Window,
    app: tauri::AppHandle,
    title: Option<String>,
) -> Result<Option<String>, String> {
    let dialog_title = title.unwrap_or_else(|| "选择备份目录（支持本地磁盘或 NAS 共享目录）".to_string());
    let selected = app
        .dialog()
        .file()
        .set_parent(&window)
        .set_title(&dialog_title)
        .set_can_create_directories(true)
        .blocking_pick_folder();

    match selected {
        None => Ok(None),
        Some(folder) => {
            let path = folder
                .into_path()
                .map_err(|err| format!("所选目录不是有效的本地/共享路径: {err}"))?;
            Ok(Some(path.display().to_string()))
        }
    }
}

#[tauri::command]
async fn create_backup_now(
    target_dir: Option<String>,
    kind: Option<String>,
    app: tauri::AppHandle,
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<CreateBackupResult, String> {
    let app_version = app.package_info().version.to_string();
    let database = database.inner().clone();
    let backup_paths = backup_paths.inner().clone();
    let resolved_kind = match kind.as_deref() {
        Some("auto") => "auto".to_string(),
        _ => "manual".to_string(),
    };
    let target_override = target_dir
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .map(PathBuf::from);
    run_blocking(move || {
        backup::create_backup(
            &database,
            &backup_paths,
            target_override.as_deref(),
            &resolved_kind,
            &app_version,
        )
    })
    .await
}

#[tauri::command]
async fn list_backups(
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<Vec<BackupEntrySummary>, String> {
    let database = database.inner().clone();
    let backup_paths = backup_paths.inner().clone();
    run_blocking(move || backup::list_backups(&database, &backup_paths)).await
}

#[tauri::command]
async fn inspect_backup_dir(
    backup_path: String,
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<RestorePreview, String> {
    let database = database.inner().clone();
    let backup_paths = backup_paths.inner().clone();
    let dir = PathBuf::from(backup_path.trim());
    run_blocking(move || backup::inspect_backup(&database, &backup_paths, &dir)).await
}

#[tauri::command]
async fn restore_from_backup(
    backup_path: String,
    confirmed: bool,
    app: tauri::AppHandle,
    database: tauri::State<'_, DatabaseState>,
    backup_paths: tauri::State<'_, BackupPaths>,
) -> Result<RestoreResult, String> {
    let app_version = app.package_info().version.to_string();
    let database = database.inner().clone();
    let backup_paths = backup_paths.inner().clone();
    let dir = PathBuf::from(backup_path.trim());
    run_blocking(move || {
        backup::restore_backup(&database, &backup_paths, &dir, confirmed, &app_version)
    })
    .await
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let resource_dir = app.path().resource_dir().ok();
            let sidecar_config = resolve_sidecar_config(resource_dir.as_deref());
            let sidecar_manager = SidecarManager::from_config(sidecar_config);
            app.manage(sidecar_manager);

            let db_path = resolve_db_path(app)?;
            let photos_dir = resolve_data_subdir(&db_path, "capture_photos");
            let trial_photos_dir = resolve_data_subdir(&db_path, "trial_photos");
            let rppack_staging_dir = resolve_data_subdir(&db_path, "rppack_staging");
            let scan_models_dir = resolve_data_subdir(&db_path, "scan_models");
            let default_backup_dir = resolve_data_subdir(&db_path, "backups");
            let pre_restore_dir = resolve_data_subdir(&db_path, "pre_restore_backups");

            let db_state = DatabaseState::open_and_migrate(db_path)?;
            let backup_paths = BackupPaths {
                photos_dir: photos_dir.clone(),
                trial_photos_dir: trial_photos_dir.clone(),
                default_backup_dir,
                pre_restore_dir,
            };

            let app_version = app.package_info().version.to_string();
            let scheduler =
                BackupScheduler::start(db_state.clone(), backup_paths.clone(), app_version);
            let scan_watcher =
                scan_watcher::ScanWatcherManager::start(app.handle().clone(), db_state.clone());

            app.manage(db_state);
            app.manage(AppPaths {
                photos_dir,
                trial_photos_dir,
                rppack_staging_dir,
            });
            app.manage(scan_commands::ScanModelsPaths { scan_models_dir });
            app.manage(scan_watcher);
            app.manage(backup_paths);
            app.manage(scheduler);

            // Best-effort pre-warm of the Python sidecar; UI call will retry if needed.
            let _ = app.state::<SidecarManager>().start();
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            get_app_info,
            get_workspace_session,
            save_workspace_session,
            save_task_draft,
            save_wizard_draft,
            get_backup_config,
            save_backup_config,
            pick_backup_directory,
            create_backup_now,
            list_backups,
            inspect_backup_dir,
            restore_from_backup,
            get_sidecar_version,
            get_db_status,
            list_capture_projects,
            create_capture_project,
            save_capture_project,
            delete_capture_project,
            import_capture_photo,
            import_capture_view_photo,
            read_capture_photo_bytes,
            read_capture_view_photo_bytes,
            clear_capture_view_photo,
            inspect_capture_photo,
            calibrate_capture_scale,
            get_calibration_board_presets,
            pick_calibration_board_pdf_path,
            generate_calibration_board_pdf,
            generate_marker_pads_pdf,
            list_calibration_presets,
            create_calibration_preset,
            update_calibration_preset,
            delete_calibration_preset,
            auto_calibrate_capture_photo,
            extract_capture_contour,
            extract_view_contour,
            extract_height_profile,
            generate_visual_hull_3d,
            pick_stl_save_path,
            export_visual_hull_stl,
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
            get_rules_thresholds,
            save_rules_thresholds,
            compare_material_schemes,
            compare_batch_schemes,
            list_remnant_stock,
            register_remnant,
            consume_remnants,
            detect_remnant_rectangles,
            plan_nesting_with_remnants,
            apply_scheme_thicknesses,
            check_design_rationality,
            check_task_rationality,
            check_tasks_rationality,
            acknowledge_rules_export,
            run_multi_task_nesting,
            save_nesting_batch,
            list_nesting_batches,
            get_nesting_batch_detail,
            delete_nesting_batch,
            pick_multi_dxf_export_directory,
            export_multi_task_nested_dxf,
            export_saved_batch_dxf,
            list_cost_report_months,
            get_monthly_cost_report,
            pick_cost_report_csv_path,
            export_monthly_cost_report_csv,
            list_outer_crates,
            create_outer_crate,
            update_outer_crate,
            delete_outer_crate,
            solve_crate_loading,
            save_loading_plan,
            list_loading_plans,
            get_loading_plan_detail,
            delete_loading_plan,
            pick_loading_pdf_path,
            export_loading_work_order_pdf,
            export_saved_loading_plan_pdf,
            pick_job_sheet_pdf_path,
            pick_outsource_zip_path,
            pick_label_pdf_path,
            generate_job_sheet_pdf,
            export_outsource_package,
            export_task_job_sheet_pdf,
            calculate_box_dimensions,
            save_task_box_design,
            generate_task_labels_pdf,
            preview_clean_old_data,
            backup_and_reset_to_standard,
            backup_clean_and_import_demo,
            import_demo_dataset,
            clear_demo_dataset,
            list_tasks,
            get_task_detail,
            get_task_by_capture_project,
            create_task,
            update_task,
            set_task_capture_mode,
            delete_task,
            finalize_task,
            mark_task_packed,
            create_task_version,
            upload_task_orientation_photo,
            read_task_orientation_photo_bytes,
            clear_task_orientation_photo,
            create_trial_fitting,
            upload_trial_fitting_photo,
            read_trial_fitting_photo_bytes,
            delete_trial_fitting,
            apply_trial_gap_adjustment,
            pick_rppack_save_path,
            pick_rppack_open_path,
            export_task_rppack,
            import_task_rppack,
            scan_commands::pick_scan_model_file,
            scan_commands::pick_scan_watch_directory,
            scan_commands::inspect_scan_model_file,
            scan_commands::import_task_scan_model,
            scan_commands::import_demo_bottle_scan_model,
            scan_commands::list_task_scan_models,
            scan_commands::load_scan_model_preview,
            scan_commands::suggest_scan_model_pose,
            scan_commands::save_scan_model_pose,
            scan_commands::apply_scan_model_three_point_pose,
            scan_commands::reset_scan_model_pose,
            scan_commands::generate_scan_model_layer_plan,
            scan_commands::inspect_scan_model_health,
            scan_commands::preview_repair_scan_model,
            scan_commands::apply_repair_scan_model,
            scan_commands::revert_scan_model_repair,
            scan_commands::set_active_task_scan_model,
            scan_commands::delete_task_scan_model,
            scan_commands::create_task_and_import_scan_model,
            scan_commands::get_scan_watch_config,
            scan_commands::save_scan_watch_config
        ])
        .build(tauri::generate_context!())
        .expect("error while building PackStudio Tauri application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            app_handle.state::<scan_watcher::ScanWatcherManager>().shutdown();
            app_handle.state::<BackupScheduler>().shutdown();
            app_handle.state::<SidecarManager>().shutdown();
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write_minimal_png(path: &Path) {
        // Generate a real valid PNG via OpenCV or minimal valid 1x1 PNG?
        // Better: write a crisp 400x300 RGB PNG using a tiny uncompressed zlib-stored PNG encoder
        // or let Python sidecar / BMP? Wait: validate_image_extension accepts .png/.jpg,
        // and OpenCV reads standard PNGs cleanly. Let's encode a valid 320x240 RGB PNG with a dark rectangle!
        let width: u32 = 320;
        let height: u32 = 240;
        let mut raw = Vec::with_capacity((height * (1 + width * 3)) as usize);
        for y in 0..height {
            raw.push(0u8); // filter type 0 (None)
            for x in 0..width {
                let inside = x >= 80 && x < 240 && y >= 60 && y < 180;
                let c: u8 = if inside { 30 } else { 245 };
                raw.push(c);
                raw.push(c);
                raw.push(c);
            }
        }

        // Build minimal uncompressed zlib stream (RFC 1950 + stored DEFLATE blocks + Adler-32)
        let mut zlib = Vec::new();
        zlib.push(0x78);
        zlib.push(0x01);
        let mut offset = 0usize;
        while offset < raw.len() {
            let chunk_len = (raw.len() - offset).min(65535);
            let is_last = offset + chunk_len >= raw.len();
            zlib.push(if is_last { 0x01 } else { 0x00 });
            let len_u16 = chunk_len as u16;
            zlib.extend_from_slice(&len_u16.to_le_bytes());
            zlib.extend_from_slice(&(!len_u16).to_le_bytes());
            zlib.extend_from_slice(&raw[offset..offset + chunk_len]);
            offset += chunk_len;
        }
        let mut s1: u32 = 1;
        let mut s2: u32 = 0;
        for &b in &raw {
            s1 = (s1 + b as u32) % 65521;
            s2 = (s2 + s1) % 65521;
        }
        let adler = (s2 << 16) | s1;
        zlib.extend_from_slice(&adler.to_be_bytes());

        fn crc32(data: &[u8]) -> u32 {
            let mut crc: u32 = 0xFFFF_FFFF;
            for &b in data {
                crc ^= b as u32;
                for _ in 0..8 {
                    let mask = (crc & 1).wrapping_neg();
                    crc = (crc >> 1) ^ (0xEDB8_8320 & mask);
                }
            }
            !crc
        }

        fn push_chunk(out: &mut Vec<u8>, chunk_type: &[u8; 4], payload: &[u8]) {
            out.extend_from_slice(&(payload.len() as u32).to_be_bytes());
            let start = out.len();
            out.extend_from_slice(chunk_type);
            out.extend_from_slice(payload);
            let crc = crc32(&out[start..]);
            out.extend_from_slice(&crc.to_be_bytes());
        }

        let mut png = Vec::new();
        png.extend_from_slice(&[137, 80, 78, 71, 13, 10, 26, 10]);
        let mut ihdr = Vec::new();
        ihdr.extend_from_slice(&width.to_be_bytes());
        ihdr.extend_from_slice(&height.to_be_bytes());
        ihdr.extend_from_slice(&[8, 2, 0, 0, 0]); // 8-bit RGB
        push_chunk(&mut png, b"IHDR", &ihdr);
        push_chunk(&mut png, b"IDAT", &zlib);
        push_chunk(&mut png, b"IEND", &[]);
        fs::write(path, png).expect("write test png");
    }

    #[test]
    fn scan_slice_report_drops_leftover_photo_no_pressure_zones() {
        let leftover = json!([{
            "id": "npz-rim",
            "name": "右侧彩绘",
            "shape": "rect",
            "clearance_mm": 5.0
        }]);
        let scan_plan = json!({
            "slice_source": "scan_slice",
            "layers": [{
                "layer_index": 1,
                "layer_code": "L1",
                "scale_source": "scan_slice"
            }]
        });
        let photo_plan = json!({
            "layers": [{
                "layer_index": 1,
                "layer_code": "L1",
                "scale_source": "default"
            }]
        });

        assert!(layer_plan_is_scan_slice(Some(&scan_plan)));
        assert!(!layer_plan_is_scan_slice(Some(&photo_plan)));
        assert_eq!(
            no_pressure_zones_for_layer_plan(Some(&scan_plan), Some(leftover.clone())),
            Some(json!([]))
        );
        assert_eq!(
            no_pressure_zones_for_layer_plan(Some(&photo_plan), Some(leftover.clone())),
            Some(leftover.clone())
        );

        let leftover_scan_design = json!({
            "plan": scan_plan,
            "no_pressure_zones": leftover.clone()
        });
        let leftover_photo_design = json!({
            "plan": photo_plan,
            "no_pressure_zones": leftover.clone()
        });
        assert_eq!(
            no_pressure_zones_from_saved_layer_design(Some(&leftover_scan_design)),
            Some(json!([]))
        );
        assert_eq!(
            no_pressure_zones_from_saved_layer_design(Some(&leftover_photo_design)),
            Some(leftover)
        );
    }

    #[test]
    fn acceptance_full_lifecycle_export_rppack_delete_and_reimport_restores_all_state() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_acceptance_pack06_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        let db_path = root.join("packstudio.db");
        let paths = AppPaths {
            photos_dir: root.join("capture_photos"),
            trial_photos_dir: root.join("trial_photos"),
            rppack_staging_dir: root.join("rppack_staging"),
        };
        fs::create_dir_all(&paths.photos_dir).unwrap();
        fs::create_dir_all(&paths.trial_photos_dir).unwrap();

        let database = DatabaseState::open_and_migrate(db_path).expect("open db");
        let sidecar = SidecarManager::new(resolve_sidecar_dir());

        // 1. Create a finalized custom material & custom equipment
        let custom_mat = database
            .create_material(&MaterialInput {
                name: "馆藏无酸EVA-35".to_string(),
                material_type: "cushion".to_string(),
                grade: "EVA-35A".to_string(),
                supplier: "文保专供".to_string(),
                density_kg_m3: Some(35.0),
                thickness_specs_mm: vec![10.0, 20.0, 30.0, 50.0],
                ph_value: Some(7.0),
                test_report_no: "ODD-2026-888".to_string(),
                test_report_valid_until: "2029-12-31".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(75.0),
            })
            .expect("create active material");

        let custom_eq = database
            .create_equipment(&EquipmentInput {
                name: "精雕振动刀-2号".to_string(),
                equipment_type: "oscillating_knife".to_string(),
                model: "JD-2516".to_string(),
                bed_length_mm: 2500.0,
                bed_width_mm: 1600.0,
                max_thickness_mm: 50.0,
                kerf_mm: 0.2,
                output_format: "dxf".to_string(),
                status: "active".to_string(),
            })
            .expect("create equipment");

        // 2. Create task bound to custom material & equipment
        let created = database
            .create_task(&TaskInput {
                artifact_name: "明青花龙纹梅瓶".to_string(),
                task_code: "RP-2026-088".to_string(),
                artifact_type: "陶瓷器".to_string(),
                length_mm: Some(80.0),
                width_mm: Some(60.0),
                height_mm: Some(90.0),
                weight_g: Some(1850.0),
                packaging_level: "grade_1".to_string(),
                status: "draft".to_string(),
                assignee: "王工".to_string(),
                notes: "釉面脆弱，需加软质内衬".to_string(),
                orientation_notes: "器口朝上竖放，龙纹主面朝正面".to_string(),
                orientation_decided_by: "陈老师（文保修复部）".to_string(),
                material_id: Some(custom_mat.id),
                equipment_id: Some(custom_eq.id),
            })
            .expect("create task");

        // 3. Import original photo onto task's capture project & run full contour -> layers -> nesting
        let photo_dest = paths
            .photos_dir
            .join(format!("project_{}_orig.png", created.project.id));
        write_minimal_png(&photo_dest);
        let orig_photo_bytes = fs::read(&photo_dest).unwrap();

        let _with_photo = database
            .update_capture_project_photo(
                created.project.id,
                &photo_dest.display().to_string(),
                "meiping_ortho.png",
                320,
                240,
                128,
            )
            .expect("attach photo");

        let contour = sidecar
            .extract_contour(
                &photo_dest.display().to_string(),
                2.0,
                128,
                "auto",
                4.0,
                0.5,
                None,
            )
            .expect("extract contour");

        let base_poly: Vec<[f64; 2]> = contour["base_contour"]["polyline_mm"]
            .as_array()
            .unwrap()
            .iter()
            .map(|pt| [pt[0].as_f64().unwrap(), pt[1].as_f64().unwrap()])
            .collect();

        let layer_plan = sidecar
            .generate_layer_plan(&base_poly, 90.0, 30.0, 4.0, 0.5, None, None, None, None, None)
            .expect("generate layer plan");
        let nesting = sidecar
            .nest_layers(&layer_plan["layers"], 1200.0, 1000.0, 10.0, 10.0, 0.2, true, None)
            .expect("nest layers");

        let layer_design_json = json!({
            "artifact_height_mm": 90.0,
            "material_id": custom_mat.id,
            "sheet_thickness_mm": 30.0,
            "export_mode": "multi_layer",
            "plan": layer_plan,
        })
        .to_string();
        let nesting_design_json = json!({
            "equipment_id": custom_eq.id,
            "sheet_length_mm": 1200.0,
            "sheet_width_mm": 1000.0,
            "margin_mm": 10.0,
            "part_gap_mm": 10.0,
            "allow_rotation": true,
            "result": nesting,
        })
        .to_string();

        database
            .save_capture_project(&SaveCaptureProjectInput {
                id: created.project.id,
                name: "RP-2026-088 明青花龙纹梅瓶".to_string(),
                calibration_p1_x_px: Some(80.0),
                calibration_p1_y_px: Some(60.0),
                calibration_p2_x_px: Some(240.0),
                calibration_p2_y_px: Some(60.0),
                calibration_length_mm: Some(80.0),
                px_per_mm: Some(2.0),
                threshold_value: 128,
                foreground_mode: "auto".to_string(),
                offset_mm: 4.0,
                tolerance_mm: 0.5,
                contour_result_json: Some(contour.to_string()),
                manual_control_points_json: None,
                show_base_contour: true,
                show_offset_contour: true,
                show_bbox: true,
                edit_nodes_mode: true,
                calibration_mode: "manual".to_string(),
                board_preset: "A4".to_string(),
                marker_center_dx_mm: 240.0,
                marker_center_dy_mm: 150.0,
                calibration_params_json: None,
                layer_design_json: Some(layer_design_json),
                nesting_design_json: Some(nesting_design_json),
                three_view_json: None,
            })
            .expect("save design state");

        // 4. Add trial fitting record with trial photo
        let trial = database
            .create_trial_fitting(&TrialFittingInput {
                task_id: created.task.id,
                fit_rating: "good".to_string(),
                gap_adjustment_mm: 0.5,
                notes: "试装贴合顺畅，底部支撑稳固".to_string(),
                operator: "王工".to_string(),
            })
            .expect("create trial fitting");
        let trial_photo_dest = paths.trial_photos_dir.join("trial_1.png");
        write_minimal_png(&trial_photo_dest);
        let trial_photo_bytes = fs::read(&trial_photo_dest).unwrap();
        database
            .update_trial_fitting_photo(
                trial.id,
                &trial_photo_dest.display().to_string(),
                "trial_1.png",
            )
            .expect("attach trial photo");

        // 5. Finalize task (passes active material check, locks design)
        let finalized = database
            .finalize_task(&FinalizeTaskInput {
                task_id: created.task.id,
                actor: "王工".to_string(),
                force_unfinalized: false,
                override_reason: "".to_string(),
                acknowledge_yellow: false,
            })
            .expect("finalize task with active material");
        assert!(finalized.task.is_locked);
        assert_eq!(finalized.task.status, "finalized");

        // 6. Export .rppack
        let rppack_file = root.join("RP-2026-088_明青花龙纹梅瓶_v1.rppack");
        let exp_res = sidecar
            .export_rppack(
                &rppack_file.display().to_string(),
                &serde_json::to_value(&finalized.task).unwrap(),
                &serde_json::to_value(&finalized.project).unwrap(),
                finalized
                    .material
                    .as_ref()
                    .map(|m| serde_json::to_value(m).unwrap())
                    .as_ref(),
                finalized
                    .equipment
                    .as_ref()
                    .map(|e| serde_json::to_value(e).unwrap())
                    .as_ref(),
                &serde_json::to_value(&finalized.trial_fittings).unwrap(),
                &serde_json::to_value(&finalized.audit_logs).unwrap(),
                finalized.project.photo_path.as_deref(),
                finalized.project.rectified_photo_path.as_deref(),
                Some(0.1),
            )
            .expect("export .rppack should succeed");
        assert!(rppack_file.is_file());
        assert_eq!(exp_res["has_original_photo"].as_bool(), Some(true));
        assert_eq!(exp_res["has_job_sheet"].as_bool(), Some(true));
        assert!(exp_res["drawing_count"].as_u64().unwrap_or(0) >= 2);

        // 7. Delete local task, local photos, AND delete custom material/equipment (simulate fresh machine!)
        let deleted_files = database.delete_task(finalized.task.id).expect("delete task");
        if let Some(p) = deleted_files.photo_path {
            cleanup_managed_photo(&paths.photos_dir, &p);
        }
        for tp in deleted_files.trial_photo_paths {
            cleanup_managed_photo(&paths.trial_photos_dir, &tp);
        }
        database
            .delete_material(custom_mat.id)
            .expect("delete custom material");
        database
            .delete_equipment(custom_eq.id)
            .expect("delete custom equipment");

        assert!(database.list_tasks().unwrap().is_empty());
        assert!(!photo_dest.exists());
        assert!(!trial_photo_dest.exists());

        // 8. Re-import .rppack and verify COMPLETE restoration!
        let imported = import_rppack_into_database(
            &rppack_file.display().to_string(),
            &database,
            &sidecar,
            &paths,
        )
        .expect("import .rppack should succeed");

        assert!(imported.material_created);
        assert!(imported.equipment_created);
        assert!(!imported.uid_reassigned);
        assert!(imported.has_job_sheet);
        assert!(imported.drawing_count >= 2);

        let restored = imported.detail;
        assert_eq!(restored.task.task_code, "RP-2026-088");
        assert_eq!(restored.task.artifact_name, "明青花龙纹梅瓶");
        assert_eq!(restored.task.artifact_type, "陶瓷器");
        assert_eq!(restored.task.length_mm, Some(80.0));
        assert_eq!(restored.task.width_mm, Some(60.0));
        assert_eq!(restored.task.height_mm, Some(90.0));
        assert_eq!(restored.task.weight_g, Some(1850.0));
        assert_eq!(restored.task.packaging_level, "grade_1");
        assert_eq!(restored.task.status, "finalized");
        assert!(restored.task.is_locked);
        assert_eq!(restored.task.assignee, "王工");
        assert_eq!(restored.task.version_no, 1);
        assert_eq!(
            restored.material.as_ref().map(|m| m.name.as_str()),
            Some("馆藏无酸EVA-35")
        );
        assert_eq!(
            restored.equipment.as_ref().map(|e| e.name.as_str()),
            Some("精雕振动刀-2号")
        );

        // Verify original photo restored byte-for-byte on disk
        let restored_photo_path = restored
            .project
            .photo_path
            .as_deref()
            .expect("restored photo_path");
        assert_eq!(fs::read(restored_photo_path).unwrap(), orig_photo_bytes);
        assert!(restored.project.contour_result_json.is_some());
        assert!(restored.project.layer_design_json.is_some());
        assert!(restored.project.nesting_design_json.is_some());
        assert!((restored.project.offset_mm - 4.0).abs() < 1e-6);

        // Verify trial fitting & trial photo restored byte-for-byte
        assert_eq!(restored.trial_fittings.len(), 1);
        assert_eq!(restored.trial_fittings[0].fit_rating, "good");
        let restored_trial_photo = restored.trial_fittings[0]
            .photo_path
            .as_deref()
            .expect("restored trial photo");
        assert_eq!(fs::read(restored_trial_photo).unwrap(), trial_photo_bytes);

        // Verify audit trail restored + rppack_imported logged
        assert!(restored
            .audit_logs
            .iter()
            .any(|l| l.action == "finalized"));
        assert!(restored
            .audit_logs
            .iter()
            .any(|l| l.action == "rppack_imported"));

        // 9. Verify imported finalized task can spawn v2 to continue editing on the new machine!
        let copied_photo = copy_managed_photo_for_clone(
            restored.project.photo_path.as_deref(),
            &paths.photos_dir,
            "v2_orig",
        )
        .unwrap();
        let v2 = database
            .create_task_version(
                restored.task.id,
                "赵工",
                "新机器导入后新建 v2 继续微调",
                copied_photo.as_deref(),
                None,
                None,
                None,
                None,
            )
            .expect("create v2 on imported task");
        assert_eq!(v2.task.version_no, 2);
        assert!(!v2.task.is_locked);
        assert_eq!(v2.task.status, "designing");
        assert!(v2.project.photo_path.is_some());

        sidecar.shutdown();
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn acceptance_crash_recovery_after_hard_kill_preserves_tasks_design_and_session() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_crash_recovery_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        fs::create_dir_all(&root).unwrap();
        let db_path = root.join("packstudio.db");
        let photos_dir = root.join("capture_photos");
        fs::create_dir_all(&photos_dir).unwrap();

        // 1. Initialize database schema using PackStudio migrations
        {
            let db = DatabaseState::open_and_migrate(db_path.clone()).expect("init db");
            let task = db
                .create_task(&TaskInput {
                    artifact_name: "汉代彩绘陶壶".to_string(),
                    task_code: "CRASH-001".to_string(),
                    artifact_type: "陶瓷器".to_string(),
                    length_mm: Some(140.0),
                    width_mm: Some(140.0),
                    height_mm: Some(180.0),
                    weight_g: Some(1200.0),
                    packaging_level: "grade_1".to_string(),
                    status: "designing".to_string(),
                    assignee: "张工".to_string(),
                    notes: "崩溃恢复验收测试".to_string(),
                    orientation_notes: String::new(),
                    orientation_decided_by: String::new(),
                    material_id: None,
                    equipment_id: None,
                })
                .expect("create initial task");

            let photo_file = photos_dir.join("crash_photo.png");
            write_minimal_png(&photo_file);
            db.update_capture_project_photo(
                task.project.id,
                &photo_file.display().to_string(),
                "crash_photo.png",
                320,
                240,
                130,
            )
            .expect("attach photo");
        }

        // 2. Simulate an in-progress design process writing to SQLite WAL (with synchronous=FULL)
        //    and then getting HARD-KILLED (`os._exit(137)`, no connection close, no WAL checkpoint).
        let sidecar_dir = resolve_sidecar_dir();
        let py_bin = if cfg!(target_os = "windows") {
            let win = sidecar_dir.join(".venv").join("Scripts").join("python.exe");
            if win.exists() { win } else { PathBuf::from("python") }
        } else {
            let unix = sidecar_dir.join(".venv").join("bin").join("python");
            if unix.exists() { unix } else { PathBuf::from("python3") }
        };

        let crash_script = r#"
import os, sqlite3, sys
db_path = sys.argv[1]
conn = sqlite3.connect(db_path)
conn.execute("PRAGMA journal_mode = WAL;")
conn.execute("PRAGMA synchronous = FULL;")
conn.execute("PRAGMA wal_autocheckpoint = 0;")
conn.execute(
    """UPDATE capture_projects
       SET offset_mm = 7.5,
           tolerance_mm = 0.35,
           threshold_value = 144,
           calibration_p1_x_px = 42.5,
           calibration_p1_y_px = 68.0,
           px_per_mm = 2.5,
           layer_design_json = '{"artifact_height_mm":180,"sheet_thickness_mm":30,"selected_layer_index":2}',
           nesting_design_json = '{"sheet_length_mm":1200,"sheet_width_mm":1000,"active_sheet_index":1}'
       WHERE id = (SELECT capture_project_id FROM packaging_tasks WHERE task_code = 'CRASH-001')"""
)
conn.execute(
    "INSERT OR REPLACE INTO app_settings (key, value) VALUES ('session.active_tab', 'capture')"
)
conn.execute(
    """INSERT OR REPLACE INTO app_settings (key, value)
       VALUES ('session.selected_task_id', (SELECT CAST(id AS TEXT) FROM packaging_tasks WHERE task_code = 'CRASH-001'))"""
)
conn.execute(
    """INSERT OR REPLACE INTO app_settings (key, value)
       VALUES ('session.active_capture_project_id', (SELECT CAST(capture_project_id AS TEXT) FROM packaging_tasks WHERE task_code = 'CRASH-001'))"""
)
conn.commit()
# Hard kill immediately without closing SQLite or running WAL checkpoint!
os._exit(137)
"#;
        let status = std::process::Command::new(&py_bin)
            .arg("-c")
            .arg(crash_script)
            .arg(&db_path)
            .status()
            .expect("spawn crash simulation process");
        assert!(!status.success(), "simulated process should exit abnormally (hard kill)");

        // 3. Re-open database as PackStudio does on restart after crash
        let recovered_db =
            DatabaseState::open_and_migrate(db_path.clone()).expect("reopen after hard kill");
        let tasks = recovered_db.list_tasks().expect("list tasks after recovery");
        assert_eq!(tasks.len(), 1);
        assert_eq!(tasks[0].task_code, "CRASH-001");
        assert_eq!(tasks[0].artifact_name, "汉代彩绘陶壶");

        let detail = recovered_db
            .get_task_detail(tasks[0].id)
            .expect("get task detail after recovery");
        assert!((detail.project.offset_mm - 7.5).abs() < 1e-6);
        assert!((detail.project.tolerance_mm - 0.35).abs() < 1e-6);
        assert_eq!(detail.project.threshold_value, 144);
        assert_eq!(detail.project.calibration_p1_x_px, Some(42.5));
        assert_eq!(detail.project.px_per_mm, Some(2.5));
        assert!(detail
            .project
            .layer_design_json
            .as_deref()
            .unwrap_or("")
            .contains("\"selected_layer_index\":2"));
        assert!(detail
            .project
            .nesting_design_json
            .as_deref()
            .unwrap_or("")
            .contains("\"active_sheet_index\":1"));

        // Verify persisted workspace session state recovered cleanly
        assert_eq!(
            recovered_db.get_setting(SETTING_SESSION_ACTIVE_TAB).unwrap().as_deref(),
            Some("capture")
        );
        assert_eq!(
            recovered_db
                .get_setting(SETTING_SESSION_SELECTED_TASK_ID)
                .unwrap()
                .as_deref(),
            Some(tasks[0].id.to_string().as_str())
        );
        assert_eq!(
            recovered_db
                .get_setting(SETTING_SESSION_ACTIVE_PROJECT_ID)
                .unwrap()
                .as_deref(),
            Some(detail.project.id.to_string().as_str())
        );

        // Verify bundled sidecar runtime (if prepared) works over SidecarManager too
        let bundled_candidate = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("resources")
            .join("sidecar-runtime");
        if bundled_candidate.join("run_sidecar.py").is_file() {
            std::env::set_var("PACKSTUDIO_SIDECAR_BUNDLE_DIR", &bundled_candidate);
            let cfg = resolve_sidecar_config(None);
            std::env::remove_var("PACKSTUDIO_SIDECAR_BUNDLE_DIR");
            assert_eq!(cfg.mode_label(), "bundled_runtime");
            let bundled_mgr = SidecarManager::from_config(cfg);
            let ver = bundled_mgr.get_version().expect("bundled sidecar RPC");
            assert_eq!(ver.version, env!("CARGO_PKG_VERSION"));
            assert_eq!(ver.unit, "mm");
            bundled_mgr.shutdown();
        }

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn acceptance_multi_task_nesting_cost_allocation_batch_recall_and_monthly_report() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_acceptance_pack09_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        fs::create_dir_all(&root).unwrap();
        let db_path = root.join("packstudio.db");
        let database = DatabaseState::open_and_migrate(db_path).expect("open db");
        let sidecar = SidecarManager::new(resolve_sidecar_dir());

        // 1. Create two priced materials (CNY/m², material cost only)
        let mat_epe = database
            .create_material(&MaterialInput {
                name: "馆藏EPE-30".to_string(),
                material_type: "cushion".to_string(),
                grade: "EPE-30A".to_string(),
                supplier: "文保材料库".to_string(),
                density_kg_m3: Some(30.0),
                thickness_specs_mm: vec![20.0, 30.0, 50.0],
                ph_value: Some(7.0),
                test_report_no: "ODD-2026-30".to_string(),
                test_report_valid_until: "2029-12-31".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(60.0),
            })
            .expect("create EPE-30");

        let mat_eva = database
            .create_material(&MaterialInput {
                name: "馆藏EVA-20".to_string(),
                material_type: "cushion".to_string(),
                grade: "EVA-20B".to_string(),
                supplier: "文保材料库".to_string(),
                density_kg_m3: Some(45.0),
                thickness_specs_mm: vec![20.0, 30.0],
                ph_value: Some(7.0),
                test_report_no: "ODD-2026-20".to_string(),
                test_report_valid_until: "2029-12-31".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(100.0),
            })
            .expect("create EVA-20");

        let eq = database.list_equipment().expect("list equipment")[0].clone();

        let make_rect_layers_json = |mat_id: i64, w: f64, h: f64, count: usize, thick: f64| -> String {
            let mut layers = Vec::new();
            for i in 1..=count {
                layers.push(json!({
                    "layer_index": i,
                    "layer_code": format!("L{i}"),
                    "thickness_mm": thick,
                    "offset_mm": 2.0,
                    "scale_ratio": 1.0,
                    "z_start_mm": (i - 1) as f64 * thick,
                    "z_end_mm": i as f64 * thick,
                    "bbox_mm": {
                        "min_x_mm": 0.0, "min_y_mm": 0.0,
                        "max_x_mm": w, "max_y_mm": h,
                        "width_mm": w, "height_mm": h,
                    },
                    "area_mm2": w * h,
                    "perimeter_mm": 2.0 * (w + h),
                    "polyline_mm": [[0.0, 0.0], [w, 0.0], [w, h], [0.0, h]],
                }));
            }
            json!({
                "artifact_height_mm": count as f64 * thick,
                "material_id": mat_id,
                "sheet_thickness_mm": thick,
                "export_mode": "multi_layer",
                "plan": {
                    "unit": "mm",
                    "artifact_height_mm": count as f64 * thick,
                    "sheet_thickness_mm": thick,
                    "layer_count": count,
                    "total_liner_height_mm": count as f64 * thick,
                    "height_excess_mm": 0.0,
                    "default_offset_mm": 2.0,
                    "tolerance_mm": 0.5,
                    "layers": layers,
                }
            })
            .to_string()
        };

        let create_ready_task = |code: &str, name: &str, mat_id: i64, w: f64, h: f64, cnt: usize, thick: f64, finalize: bool| -> TaskDetail {
            let created = database
                .create_task(&TaskInput {
                    artifact_name: name.to_string(),
                    task_code: code.to_string(),
                    artifact_type: "陶瓷器".to_string(),
                    length_mm: Some(w),
                    width_mm: Some(h),
                    height_mm: Some(cnt as f64 * thick),
                    weight_g: Some(1000.0),
                    packaging_level: "grade_2".to_string(),
                    status: "designing".to_string(),
                    assignee: "张工".to_string(),
                    notes: "".to_string(),
                    orientation_notes: String::new(),
                    orientation_decided_by: String::new(),
                    material_id: Some(mat_id),
                    equipment_id: Some(eq.id),
                })
                .expect("create task");
            let ljson = make_rect_layers_json(mat_id, w, h, cnt, thick);
            database
                .save_capture_project(&SaveCaptureProjectInput {
                    id: created.project.id,
                    name: created.project.name.clone(),
                    calibration_p1_x_px: None,
                    calibration_p1_y_px: None,
                    calibration_p2_x_px: None,
                    calibration_p2_y_px: None,
                    calibration_length_mm: None,
                    px_per_mm: Some(2.0),
                    threshold_value: 128,
                    foreground_mode: "auto".to_string(),
                    offset_mm: 2.0,
                    tolerance_mm: 0.5,
                    contour_result_json: None,
                    manual_control_points_json: None,
                    show_base_contour: true,
                    show_offset_contour: true,
                    show_bbox: true,
                    edit_nodes_mode: true,
                    calibration_mode: "auto".to_string(),
                    board_preset: "A4".to_string(),
                    marker_center_dx_mm: 240.0,
                    marker_center_dy_mm: 150.0,
                    calibration_params_json: None,
                    layer_design_json: Some(ljson),
                    nesting_design_json: None,
                    three_view_json: None,
                })
                .expect("save layer design");
            if finalize {
                database
                    .finalize_task(&FinalizeTaskInput {
                        task_id: created.task.id,
                        actor: "张工".to_string(),
                        force_unfinalized: false,
                        override_reason: "".to_string(),
                        acknowledge_yellow: false,
                    })
                    .expect("finalize task")
            } else {
                database.get_task_detail(created.task.id).expect("reload task")
            }
        };

        // 2. Create 3 tasks for same material & thickness (2 finalized/locked + 1 designing/unfinalized)
        let t1 = create_ready_task("RP-N-001", "青铜爵", mat_epe.id, 300.0, 200.0, 2, 30.0, true);
        let t2 = create_ready_task("RP-N-002", "白釉碗", mat_epe.id, 200.0, 200.0, 2, 30.0, true);
        let t3 = create_ready_task("RP-N-003", "玉圭", mat_epe.id, 400.0, 150.0, 2, 30.0, false);

        // 3. Run multi-task nesting on 1200x1000 mm sheet (1.2 m²)
        let multi_res = execute_multi_task_nesting(
            &[t1.task.id, t2.task.id, t3.task.id],
            Some(eq.id),
            1200.0,
            1000.0,
            10.0,
            10.0,
            true,
            None,
            &database,
            &sidecar,
        )
        .expect("multi-task nesting should succeed");

        assert_eq!(multi_res["total_sheet_count"].as_i64(), Some(1));
        assert_eq!(multi_res["comparison"]["single_task_total_sheets"].as_i64(), Some(3));
        assert_eq!(multi_res["comparison"]["sheets_saved"].as_i64(), Some(2));
        assert!(
            multi_res["overall_utilization_pct"].as_f64().unwrap()
                > multi_res["comparison"]["single_task_overall_utilization_pct"]
                    .as_f64()
                    .unwrap()
                    * 2.5
        );
        assert_eq!(multi_res["collision_check"]["passed"].as_bool(), Some(true));
        assert_eq!(multi_res["collision_check"]["overlap_pair_count"].as_i64(), Some(0));
        assert_eq!(multi_res["has_unfinalized_tasks"].as_bool(), Some(true));

        // 4. Save production batch -> writes area & material cost to ALL 3 tasks (including locked finalized ones!)
        let saved_batch = database
            .save_nesting_batch(&SaveNestingBatchInput {
                batch_name: "三任务拼板验收批".to_string(),
                equipment_id: Some(eq.id),
                equipment_name: eq.name.clone(),
                notes: "验收测试".to_string(),
                created_by: "张工".to_string(),
                result_json: multi_res.to_string(),
                created_at_override: None,
            })
            .expect("save nesting batch should succeed");

        assert_eq!(saved_batch.batch.task_count, 3);
        assert_eq!(saved_batch.batch.total_sheet_count, 1);
        assert!(saved_batch.batch.has_unfinalized_tasks);
        assert!((saved_batch.batch.total_material_cost_cny - 72.0).abs() < 1e-6);

        let t1_after = database.get_task_detail(t1.task.id).unwrap();
        let t2_after = database.get_task_detail(t2.task.id).unwrap();
        let t3_after = database.get_task_detail(t3.task.id).unwrap();
        assert!((t1_after.task.material_area_mm2.unwrap() - 450000.0).abs() < 1e-2);
        assert!((t1_after.task.material_cost_cny.unwrap() - 27.0).abs() < 1e-2);
        assert!((t2_after.task.material_area_mm2.unwrap() - 300000.0).abs() < 1e-2);
        assert!((t2_after.task.material_cost_cny.unwrap() - 18.0).abs() < 1e-2);
        assert!((t3_after.task.material_area_mm2.unwrap() - 450000.0).abs() < 1e-2);
        assert!((t3_after.task.material_cost_cny.unwrap() - 27.0).abs() < 1e-2);
        assert_eq!(t1_after.task.cost_source_batch_code, saved_batch.batch.batch_code);

        // 5. Recall saved batch & re-export DXF
        let recalled = database
            .get_nesting_batch_detail(saved_batch.batch.id)
            .expect("recall batch");
        let recalled_val: Value = serde_json::from_str(&recalled.result_json).unwrap();
        let dxf_dir = root.join("dxf_out");
        fs::create_dir_all(&dxf_dir).unwrap();
        let dxf_exp = sidecar
            .export_multi_task_nested_dxf(
                &dxf_dir.display().to_string(),
                &recalled_val,
                &recalled.batch.batch_code,
                &recalled.batch.equipment_name,
                Some(0.1),
            )
            .expect("re-export DXF from recalled batch");
        assert_eq!(dxf_exp["sheet_count"].as_i64(), Some(1));
        assert!(Path::new(dxf_exp["primary_path"].as_str().unwrap()).is_file());

        // 6. Export Job Sheet PDF for t1 & confirm material cost is embedded
        let job_pdf = root.join("t1_jobsheet.pdf");
        let cost_val = task_material_cost_value(&t1_after.task);
        let mat_val = serde_json::to_value(t1_after.material.as_ref().unwrap()).unwrap();
        let pdf_res = sidecar
            .generate_job_sheet_pdf(
                &job_pdf.display().to_string(),
                &t1_after.task.task_code,
                &t1_after.task.artifact_name,
                None,
                None,
                None,
                Some(&mat_val),
                None,
                None,
                None,
                None,
                cost_val.as_ref(),
                None,
                None,
                2.0,
                0.5,
                Some(0.1),
                "auto",
                Some(2.0),
            )
            .expect("generate job sheet with cost");
        assert!(job_pdf.is_file());
        assert_eq!(pdf_res["has_material_cost"].as_bool(), Some(true));

        // 7. Create a 4th task in a historical month (2026-10) with EVA-20 (¥100/㎡) on 1000x1000 mm (1.0 m²)
        let t4 = create_ready_task("RP-N-004", "历史青花罐", mat_eva.id, 250.0, 250.0, 2, 20.0, true);
        let hist_res = execute_multi_task_nesting(
            &[t4.task.id],
            Some(eq.id),
            1000.0,
            1000.0,
            10.0,
            10.0,
            true,
            None,
            &database,
            &sidecar,
        )
        .expect("historical nesting");
        database
            .save_nesting_batch(&SaveNestingBatchInput {
                batch_name: "十月历史批次".to_string(),
                equipment_id: Some(eq.id),
                equipment_name: eq.name.clone(),
                notes: "".to_string(),
                created_by: "李工".to_string(),
                result_json: hist_res.to_string(),
                created_at_override: Some("2026-10-15 10:30:00".to_string()),
            })
            .expect("save historical batch");

        // 8. Verify monthly cost reports (current month + historical month) and CSV export
        let months = database.list_cost_report_months().expect("list months");
        assert!(months.iter().any(|m| m.month == saved_batch.batch.batch_month));
        assert!(months.iter().any(|m| m.month == "2026-10"));

        let cur_report = database
            .get_monthly_cost_report(&saved_batch.batch.batch_month)
            .expect("current month report");
        assert_eq!(cur_report.total_task_count, 3);
        assert_eq!(cur_report.total_material_groups, 1);
        assert!((cur_report.total_area_m2 - 1.2).abs() < 1e-6);
        assert!((cur_report.total_cost_cny - 72.0).abs() < 1e-2);
        assert_eq!(cur_report.materials[0].material_name, "馆藏EPE-30");
        assert_eq!(cur_report.materials[0].task_count, 3);

        let hist_report = database
            .get_monthly_cost_report("2026-10")
            .expect("historical month report");
        assert_eq!(hist_report.total_task_count, 1);
        assert!((hist_report.total_area_m2 - 1.0).abs() < 1e-6);
        assert!((hist_report.total_cost_cny - 100.0).abs() < 1e-2);
        assert_eq!(hist_report.materials[0].material_name, "馆藏EVA-20");

        let csv_text = build_monthly_cost_report_csv(&cur_report);
        assert!(csv_text.starts_with('\u{FEFF}'), "CSV must start with UTF-8 BOM for Excel");
        assert!(csv_text.contains("馆藏EPE-30"));
        assert!(csv_text.contains("RP-N-001"));
        assert!(csv_text.contains("27.00"));
        assert!(csv_text.contains("18.00"));
        assert!(csv_text.contains("72.00"));

        sidecar.shutdown();
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn acceptance_outer_crate_loading_crud_3d_solve_oversize_recall_and_pdf() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_acceptance_pack10_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        fs::create_dir_all(&root).unwrap();
        let db_path = root.join("packstudio.db");
        let database = DatabaseState::open_and_migrate(db_path).expect("open db");
        let sidecar = SidecarManager::new(resolve_sidecar_dir());

        // 1. Verify migration 12 seeded default outer crates & test full CRUD
        let initial_crates = database.list_outer_crates().expect("list seeded crates");
        assert!(initial_crates.len() >= 3);

        let created_crate = database
            .create_outer_crate(&OuterCrateInput {
                name: "验收定制木箱".to_string(),
                crate_type: "wooden_crate".to_string(),
                inner_length_mm: 900.0,
                inner_width_mm: 680.0,
                inner_height_mm: 660.0,
                max_payload_kg: 200.0,
                tare_weight_kg: 30.0,
                status: "active".to_string(),
                notes: "验收测试外箱".to_string(),
            })
            .expect("create outer crate");
        assert_eq!(created_crate.name, "验收定制木箱");

        let updated_crate = database
            .update_outer_crate(
                created_crate.id,
                &OuterCrateInput {
                    name: "验收定制木箱-改".to_string(),
                    crate_type: "flight_case".to_string(),
                    inner_length_mm: 920.0,
                    inner_width_mm: 680.0,
                    inner_height_mm: 660.0,
                    max_payload_kg: 220.0,
                    tare_weight_kg: 28.0,
                    status: "active".to_string(),
                    notes: "已更新为航空箱".to_string(),
                },
            )
            .expect("update outer crate");
        assert_eq!(updated_crate.crate_type, "flight_case");
        assert!((updated_crate.inner_length_mm - 920.0).abs() < 1e-6);

        // 2. Solve 6 different-sized items into 1 outer crate via sidecar
        let selected_crates = json!([
            {
                "crate_id": updated_crate.id,
                "name": updated_crate.name,
                "crate_type": updated_crate.crate_type,
                "inner_length_mm": updated_crate.inner_length_mm,
                "inner_width_mm": updated_crate.inner_width_mm,
                "inner_height_mm": updated_crate.inner_height_mm,
                "max_payload_kg": updated_crate.max_payload_kg,
                "tare_weight_kg": updated_crate.tare_weight_kg,
                "quantity": 1
            }
        ]);

        let six_items = json!([
            {"item_uid": "U1", "source_type": "task", "task_id": null, "task_code": "RP-10-001", "label_name": "青花梅瓶", "length_mm": 420.0, "width_mm": 320.0, "height_mm": 280.0, "weight_kg": 28.0, "weight_source_g": 28000.0, "orientation_rule": "this_way_up", "stackable": true, "fragility_level": "normal"},
            {"item_uid": "U2", "source_type": "task", "task_id": null, "task_code": "RP-10-002", "label_name": "青铜鼎", "length_mm": 420.0, "width_mm": 320.0, "height_mm": 280.0, "weight_kg": 32.0, "weight_source_g": 32000.0, "orientation_rule": "no_invert", "stackable": true, "fragility_level": "low"},
            {"item_uid": "U3", "source_type": "task", "task_id": null, "task_code": "RP-10-003", "label_name": "三彩马", "length_mm": 420.0, "width_mm": 310.0, "height_mm": 280.0, "weight_kg": 24.0, "weight_source_g": 24000.0, "orientation_rule": "this_way_up", "stackable": true, "fragility_level": "normal"},
            {"item_uid": "U4", "source_type": "task", "task_id": null, "task_code": "RP-10-004", "label_name": "白玉璧", "length_mm": 380.0, "width_mm": 300.0, "height_mm": 220.0, "weight_kg": 14.0, "weight_source_g": 14000.0, "orientation_rule": "any", "stackable": true, "fragility_level": "normal"},
            {"item_uid": "U5", "source_type": "task", "task_id": null, "task_code": "RP-10-005", "label_name": "漆木盒", "length_mm": 360.0, "width_mm": 290.0, "height_mm": 240.0, "weight_kg": 12.0, "weight_source_g": 12000.0, "orientation_rule": "this_way_up", "stackable": false, "fragility_level": "high"},
            {"item_uid": "U6", "source_type": "manual", "task_id": null, "task_code": "MANUAL-01", "label_name": "展具工具箱", "length_mm": 300.0, "width_mm": 260.0, "height_mm": 200.0, "weight_kg": 9.5, "weight_source_g": 9500.0, "orientation_rule": "any", "stackable": true, "fragility_level": "low"}
        ]);

        let solved = sidecar
            .solve_crate_loading(&selected_crates, &six_items, 20.0)
            .expect("solve 6 items");
        assert_eq!(solved["summary"]["all_placed"].as_bool(), Some(true));
        assert_eq!(solved["summary"]["placed_item_count"].as_i64(), Some(6));
        assert_eq!(solved["summary"]["used_crate_count"].as_i64(), Some(1));
        assert_eq!(solved["verification"]["passed"].as_bool(), Some(true));
        assert_eq!(solved["verification"]["total_overlap_pairs"].as_i64(), Some(0));
        assert_eq!(
            solved["verification"]["total_orientation_violations"].as_i64(),
            Some(0)
        );
        let cog = &solved["crates"][0]["center_of_gravity"];
        assert!(cog["offset_x_pct"].as_f64().unwrap().abs() <= 10.0);
        assert!(cog["offset_y_pct"].as_f64().unwrap().abs() <= 10.0);

        // 3. Deliberately include 1 oversize item -> must be explicitly reported unplaced
        let mut with_oversize = six_items.as_array().unwrap().clone();
        with_oversize.push(json!({
            "item_uid": "U_BIG",
            "source_type": "manual",
            "task_id": null,
            "task_code": "BIG-001",
            "label_name": "超大石刻",
            "length_mm": 1500.0,
            "width_mm": 900.0,
            "height_mm": 800.0,
            "weight_kg": 80.0,
            "orientation_rule": "this_way_up",
            "stackable": false,
            "fragility_level": "high"
        }));
        let oversize_res = sidecar
            .solve_crate_loading(&selected_crates, &Value::Array(with_oversize), 20.0)
            .expect("solve with oversize item");
        assert_eq!(oversize_res["summary"]["all_placed"].as_bool(), Some(false));
        assert_eq!(oversize_res["summary"]["placed_item_count"].as_i64(), Some(6));
        assert_eq!(oversize_res["summary"]["unplaced_item_count"].as_i64(), Some(1));
        assert_eq!(
            oversize_res["unplaced_items"][0]["task_code"].as_str(),
            Some("BIG-001")
        );
        assert_eq!(
            oversize_res["unplaced_items"][0]["reason_code"].as_str(),
            Some("OVERSIZE_DIMENSIONS")
        );

        // 4. Save loading plan -> list -> recall -> re-export work order PDF
        let saved = database
            .save_loading_plan(&SaveLoadingPlanInput {
                plan_name: "六件外展装载单".to_string(),
                shipment_no: "TR-2026-888".to_string(),
                gap_mm: 20.0,
                selected_crates_json: selected_crates.to_string(),
                items_json: six_items.to_string(),
                result_json: solved.to_string(),
                notes: "验收备注".to_string(),
                created_by: "张工".to_string(),
            })
            .expect("save loading plan");
        assert_eq!(saved.plan.placed_item_count, 6);
        assert_eq!(saved.plan.shipment_no, "TR-2026-888");
        assert_eq!(saved.items.len(), 6);

        let all_plans = database.list_loading_plans().expect("list plans");
        assert_eq!(all_plans.len(), 1);

        let recalled = database
            .get_loading_plan_detail(saved.plan.id)
            .expect("recall loading plan");
        let recalled_val: Value = serde_json::from_str(&recalled.result_json).unwrap();
        let pdf_path = root.join("recalled_work_order.pdf");
        let pdf_res = sidecar
            .generate_loading_work_order_pdf(
                &pdf_path.display().to_string(),
                &json!({
                    "plan_code": recalled.plan.plan_code,
                    "plan_name": recalled.plan.plan_name,
                    "shipment_no": recalled.plan.shipment_no,
                    "created_by": recalled.plan.created_by,
                    "notes": recalled.plan.notes,
                }),
                &recalled_val,
            )
            .expect("re-export work order pdf");
        assert!(pdf_path.is_file());
        assert_eq!(pdf_res["checklist_item_count"].as_i64(), Some(6));
        assert!(pdf_res["file_size_bytes"].as_u64().unwrap() > 1000);

        database
            .delete_loading_plan(saved.plan.id)
            .expect("delete loading plan");
        assert!(database.list_loading_plans().unwrap().is_empty());

        database
            .delete_outer_crate(updated_crate.id)
            .expect("delete outer crate");

        sidecar.shutdown();
        let _ = fs::remove_dir_all(&root);
    }
}
