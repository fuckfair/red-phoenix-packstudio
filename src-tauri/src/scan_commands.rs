//! Tauri command handlers for 3D scan model import, unit-conversion confirmation,
//! Three.js preview loading, built-in demo bottle STL import, and watch-folder control.

use crate::db::{CaptureProject, DatabaseState};
use crate::scan_models_db::{
    backfill_task_dims_conn, delete_scan_model_conn, find_scan_models_by_filename_conn,
    get_scan_model_conn, get_task_dims_mm_conn, list_task_scan_models_conn,
    load_scan_watch_settings_conn, reset_scan_model_pose_conn, revert_scan_model_repair_conn,
    save_repaired_scan_model_conn, save_scan_model_pose_conn, save_scan_watch_settings_conn,
    save_task_scan_model_conn, set_active_scan_model_conn, task_has_scan_layer_plan_conn,
    MatchingScanModelSummary, NewRepairedScanModelRecord, NewTaskScanModelRecord, TaskScanModel,
    DEFAULT_SCANNER_MODEL,
};
use crate::scan_watcher::{is_supported_scan_filename, ScanWatchConfig, ScanWatcherManager};
use crate::sidecar::SidecarManager;
use crate::tasks_db::{TaskDetail, TaskInput};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};
use tauri_plugin_dialog::DialogExt;

#[derive(Clone)]
pub struct ScanModelsPaths {
    pub scan_models_dir: PathBuf,
}

#[derive(Debug, Clone, Serialize)]
pub struct ScanModelInspectResponse {
    pub inspect: Value,
    pub matching_models: Vec<MatchingScanModelSummary>,
    pub has_same_name_in_task: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct ScanModelWithPreviewResponse {
    pub model: TaskScanModel,
    pub inspect: Value,
}

#[derive(Debug, Clone, Serialize)]
pub struct CreateTaskAndImportScanResponse {
    pub detail: TaskDetail,
    pub model: TaskScanModel,
    pub inspect: Value,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ImportScanModelInput {
    pub task_id: i64,
    pub file_path: String,
    #[serde(default = "default_scale_factor")]
    pub scale_factor: f64,
    #[serde(default)]
    pub unit_note: String,
    #[serde(default)]
    pub scanner_model: String,
    /// "new_version" (default) or "overwrite"
    #[serde(default = "default_conflict_mode")]
    pub conflict_mode: String,
    #[serde(default)]
    pub is_demo: bool,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CreateTaskWithScanInput {
    pub file_path: String,
    pub artifact_name: String,
    pub task_code: String,
    #[serde(default)]
    pub artifact_type: String,
    #[serde(default = "default_scale_factor")]
    pub scale_factor: f64,
    #[serde(default)]
    pub unit_note: String,
    #[serde(default)]
    pub scanner_model: String,
    #[serde(default)]
    pub notes: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SaveScanWatchConfigInput {
    pub enabled: bool,
    pub watch_dir: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SaveScanModelPoseInput {
    pub model_id: i64,
    #[serde(default)]
    pub rotation_x_deg: f64,
    #[serde(default)]
    pub rotation_y_deg: f64,
    #[serde(default)]
    pub rotation_z_deg: f64,
    /// "auto" (confirmed auto suggestion) or "manual"
    pub source: String,
    #[serde(default = "default_true")]
    pub backfill_task_dims: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct SaveScanModelPoseResponse {
    pub model: TaskScanModel,
    pub inspect: Value,
    pub dims_backfilled: bool,
    pub task_dims_mm: Option<Value>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ApplyThreePointPoseInput {
    pub model_id: i64,
    #[serde(default)]
    pub points_mm: Vec<Vec<f64>>,
    #[serde(default = "default_true")]
    pub backfill_task_dims: bool,
    /// false computes the upright pose for preview and does not write it.
    #[serde(default = "default_true")]
    pub commit: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct ApplyThreePointPoseResponse {
    pub model: TaskScanModel,
    pub inspect: Value,
    pub angles_deg: Value,
    pub plane_normal_current: Value,
    pub triangle_area_mm2: f64,
    pub dims_backfilled: bool,
    pub task_dims_mm: Option<Value>,
    pub after_bbox_mm: Option<Value>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct GenerateScanLayerPlanInput {
    pub task_id: i64,
    #[serde(default)]
    pub model_id: Option<i64>,
    #[serde(default)]
    pub material_id: Option<i64>,
    pub sheet_thickness_mm: f64,
    #[serde(default)]
    pub default_offset_mm: f64,
    #[serde(default = "default_tolerance_mm")]
    pub tolerance_mm: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct GenerateScanLayerPlanResponse {
    pub plan: Value,
    pub material_id: Option<i64>,
    pub project: CaptureProject,
}

#[derive(Debug, Clone, Serialize)]
pub struct ResetScanModelPoseResponse {
    pub model: TaskScanModel,
    pub inspect: Value,
    pub dims_restored: bool,
    pub task_dims_mm: Option<Value>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ScanRepairOptionsInput {
    #[serde(default = "default_true")]
    pub remove_duplicates_and_degenerates: bool,
    #[serde(default = "default_true")]
    pub remove_floating_fragments: bool,
    #[serde(default = "default_true")]
    pub fix_normals: bool,
    #[serde(default = "default_true")]
    pub fill_holes: bool,
    #[serde(default)]
    pub fill_open_mouth: bool,
    #[serde(default = "default_max_hole_edges")]
    pub max_hole_edges: i64,
}

impl Default for ScanRepairOptionsInput {
    fn default() -> Self {
        Self {
            remove_duplicates_and_degenerates: true,
            remove_floating_fragments: true,
            fix_normals: true,
            fill_holes: true,
            fill_open_mouth: false,
            max_hole_edges: 256,
        }
    }
}

fn default_max_hole_edges() -> i64 {
    256
}

#[derive(Debug, Clone, Deserialize)]
pub struct PreviewRepairScanModelInput {
    pub model_id: i64,
    #[serde(default)]
    pub options: ScanRepairOptionsInput,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ApplyRepairScanModelInput {
    pub model_id: i64,
    #[serde(default)]
    pub options: ScanRepairOptionsInput,
}

#[derive(Debug, Clone, Serialize)]
pub struct DownstreamInvalidationStatus {
    pub had_pose: bool,
    pub had_layer_plan: bool,
    pub requires_redo: bool,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct PreviewRepairScanModelResponse {
    pub source_model_id: i64,
    pub preview: Value,
    pub downstream_warning: DownstreamInvalidationStatus,
}

#[derive(Debug, Clone, Serialize)]
pub struct ApplyRepairScanModelResponse {
    pub model: TaskScanModel,
    pub inspect: Value,
    pub repair_report: Value,
    pub downstream_invalidated: DownstreamInvalidationStatus,
}

#[derive(Debug, Clone, Serialize)]
pub struct RevertRepairScanModelResponse {
    pub model: TaskScanModel,
    pub inspect: Value,
    pub reverted_from_model_id: i64,
    pub downstream_invalidated: DownstreamInvalidationStatus,
}

fn default_true() -> bool {
    true
}

fn default_scale_factor() -> f64 {
    1.0
}

fn default_conflict_mode() -> String {
    "new_version".to_string()
}

fn default_tolerance_mm() -> f64 {
    0.5
}

async fn run_blocking<T, F>(f: F) -> Result<T, String>
where
    T: Send + 'static,
    F: FnOnce() -> Result<T, String> + Send + 'static,
{
    tauri::async_runtime::spawn_blocking(f)
        .await
        .map_err(|err| format!("三维扫描后台任务异常中断：{err}"))?
}

fn sanitize_stem(filename: &str) -> String {
    let stem = Path::new(filename)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("scan_model");
    let cleaned: String = stem
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .take(40)
        .collect();
    if cleaned.trim_matches('_').is_empty() {
        "scan_model".to_string()
    } else {
        cleaned
    }
}

fn cleanup_managed_scan_file(scan_models_dir: &Path, stored_path: &str) {
    let target = PathBuf::from(stored_path);
    if target.starts_with(scan_models_dir) && target.is_file() {
        let _ = fs::remove_file(&target);
    }
}

/// RAII guard that automatically removes newly created files on ANY error / early-return
/// path unless explicitly committed after SQLite persistence succeeds.
struct OrphanFileGuard {
    path: PathBuf,
    committed: bool,
}

impl OrphanFileGuard {
    fn new(path: PathBuf) -> Self {
        Self {
            path,
            committed: false,
        }
    }

    fn commit(&mut self) {
        self.committed = true;
    }
}

impl Drop for OrphanFileGuard {
    fn drop(&mut self) {
        if !self.committed && self.path.is_file() {
            let _ = fs::remove_file(&self.path);
        }
    }
}

fn format_unit_note(scale_factor: f64, custom_note: &str) -> String {
    let trimmed = custom_note.trim();
    if !trimmed.is_empty() {
        return trimmed.to_string();
    }
    if (scale_factor - 1.0).abs() < 1e-9 {
        "mm (原值)".to_string()
    } else if (scale_factor - 1000.0).abs() < 1e-6 {
        "m → mm (×1000 确认换算)".to_string()
    } else if (scale_factor - 10.0).abs() < 1e-6 {
        "cm → mm (×10 确认换算)".to_string()
    } else if (scale_factor - 25.4).abs() < 1e-6 {
        "in → mm (×25.4 确认换算)".to_string()
    } else {
        format!("自定义换算 (×{scale_factor:.4} → mm)")
    }
}

fn extract_f64(val: &Value, key: &str) -> Result<f64, String> {
    val.get(key)
        .and_then(|v| v.as_f64())
        .ok_or_else(|| format!("侧车解析结果缺少字段：{key}"))
}

fn extract_i64(val: &Value, key: &str) -> Result<i64, String> {
    val.get(key)
        .and_then(|v| v.as_i64())
        .ok_or_else(|| format!("侧车解析结果缺少整数字段：{key}"))
}

fn model_pose_angles(model: &TaskScanModel) -> [f64; 3] {
    if model.pose_source == "none" {
        [0.0, 0.0, 0.0]
    } else {
        [
            model.pose_rotation_x_deg,
            model.pose_rotation_y_deg,
            model.pose_rotation_z_deg,
        ]
    }
}

fn build_loaded_inspect(
    model: &TaskScanModel,
    database: &DatabaseState,
    sidecar: &SidecarManager,
) -> Result<Value, String> {
    let (task_l, task_w, task_h, _) =
        database.with_conn(|conn| get_task_dims_mm_conn(conn, model.task_id))?;
    let angles = model_pose_angles(model);
    let inspect = sidecar.inspect_scan_model(json!({
        "file_path": model.stored_path,
        "scale_factor": model.unit_scale_factor,
        "include_preview": true,
        "task_dims_mm": {
            "length_mm": task_l,
            "width_mm": task_w,
            "height_mm": task_h,
        },
        "pose_rotation_deg": [angles[0], angles[1], angles[2]],
    }))?;
    Ok(inspect)
}

pub(crate) fn import_scan_model_core(
    input: &ImportScanModelInput,
    database: &DatabaseState,
    sidecar: &SidecarManager,
    scan_paths: &ScanModelsPaths,
    override_source_filename: Option<&str>,
) -> Result<ScanModelWithPreviewResponse, String> {
    let src_path = PathBuf::from(input.file_path.trim());
    if !src_path.is_file() {
        return Err(format!("待导入的三维模型文件不存在：{}", src_path.display()));
    }

    let source_filename = override_source_filename
        .map(|s| s.to_string())
        .or_else(|| {
            src_path
                .file_name()
                .map(|s| s.to_string_lossy().to_string())
        })
        .unwrap_or_else(|| "scan_model.stl".to_string());

    let fmt = is_supported_scan_filename(&source_filename)
        .ok_or_else(|| "仅支持 STL / OBJ / PLY 格式的三维模型文件。".to_string())?;

    let (task_l, task_w, task_h, is_locked) =
        database.with_conn(|conn| get_task_dims_mm_conn(conn, input.task_id))?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能导入新的三维扫描模型；请先「新建版本」后再导入。".to_string());
    }

    let task_dims = json!({
        "length_mm": task_l,
        "width_mm": task_w,
        "height_mm": task_h,
    });

    // 1. Parse & inspect via Python sidecar BEFORE copying/committing
    let inspect = sidecar.inspect_scan_model(json!({
        "file_path": src_path.display().to_string(),
        "scale_factor": input.scale_factor,
        "include_preview": true,
        "task_dims_mm": task_dims,
    }))?;

    let raw_bbox = inspect
        .get("raw_bbox_mm")
        .ok_or_else(|| "侧车未返回 raw_bbox_mm".to_string())?;
    let bbox = inspect
        .get("bbox_mm")
        .ok_or_else(|| "侧车未返回 bbox_mm".to_string())?;

    // 2. Copy file into managed app data directory (<app_data>/scan_models/)
    fs::create_dir_all(&scan_paths.scan_models_dir)
        .map_err(|err| format!("创建三维模型存储目录失败：{err}"))?;

    let epoch_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let safe_stem = sanitize_stem(&source_filename);
    let dest_path = scan_paths
        .scan_models_dir
        .join(format!("task_{}_{}_{}.{}", input.task_id, epoch_ms, safe_stem, fmt));
    let mut dest_guard = OrphanFileGuard::new(dest_path.clone());

    fs::copy(&src_path, &dest_path)
        .map_err(|err| format!("复制三维模型至应用数据目录失败：{err}"))?;

    let file_size_bytes = fs::metadata(&dest_path)
        .map(|m| m.len() as i64)
        .unwrap_or(0);

    let scanner_model = if input.scanner_model.trim().is_empty() {
        DEFAULT_SCANNER_MODEL.to_string()
    } else {
        input.scanner_model.trim().to_string()
    };

    let record = NewTaskScanModelRecord {
        task_id: input.task_id,
        source_filename,
        source_path: src_path.display().to_string(),
        stored_path: dest_path.display().to_string(),
        file_format: fmt.to_string(),
        file_size_bytes,
        scanner_model,
        vertex_count: extract_i64(&inspect, "vertex_count")?,
        face_count: extract_i64(&inspect, "face_count")?,
        unit_scale_factor: input.scale_factor,
        unit_note: format_unit_note(input.scale_factor, &input.unit_note),
        raw_length_x_mm: extract_f64(raw_bbox, "length_x_mm")?,
        raw_width_y_mm: extract_f64(raw_bbox, "width_y_mm")?,
        raw_height_z_mm: extract_f64(raw_bbox, "height_z_mm")?,
        length_x_mm: extract_f64(bbox, "length_x_mm")?,
        width_y_mm: extract_f64(bbox, "width_y_mm")?,
        height_z_mm: extract_f64(bbox, "height_z_mm")?,
        bbox_min_x_mm: extract_f64(bbox, "min_x_mm")?,
        bbox_min_y_mm: extract_f64(bbox, "min_y_mm")?,
        bbox_min_z_mm: extract_f64(bbox, "min_z_mm")?,
        bbox_max_x_mm: extract_f64(bbox, "max_x_mm")?,
        bbox_max_y_mm: extract_f64(bbox, "max_y_mm")?,
        bbox_max_z_mm: extract_f64(bbox, "max_z_mm")?,
        is_demo: input.is_demo,
    };

    let conflict_mode = if input.conflict_mode == "overwrite" {
        "overwrite"
    } else {
        "new_version"
    };

    let (saved_model, replaced_old_path) =
        database.with_conn(|conn| save_task_scan_model_conn(conn, &record, conflict_mode))?;
    dest_guard.commit();

    if let Some(old_path) = replaced_old_path {
        cleanup_managed_scan_file(&scan_paths.scan_models_dir, &old_path);
    }

    Ok(ScanModelWithPreviewResponse {
        model: saved_model,
        inspect,
    })
}

#[tauri::command]
pub async fn pick_scan_model_file(app: tauri::AppHandle) -> Result<Option<String>, String> {
    let picked = run_blocking(move || {
        Ok(app
            .dialog()
            .file()
            .set_title("选择三维扫描模型文件（STL / OBJ / PLY）")
            .add_filter("三维扫描模型 (STL / OBJ / PLY)", &["stl", "obj", "ply"])
            .blocking_pick_file()
            .and_then(|fp| fp.into_path().ok())
            .map(|p| p.display().to_string()))
    })
    .await?;
    Ok(picked)
}

#[tauri::command]
pub async fn pick_scan_watch_directory(app: tauri::AppHandle) -> Result<Option<String>, String> {
    let picked = run_blocking(move || {
        Ok(app
            .dialog()
            .file()
            .set_title("选择 Revo Scan 导出监听目录")
            .blocking_pick_folder()
            .and_then(|fp| fp.into_path().ok())
            .map(|p| p.display().to_string()))
    })
    .await?;
    Ok(picked)
}

#[tauri::command]
pub async fn inspect_scan_model_file(
    file_path: String,
    scale_factor: Option<f64>,
    task_id: Option<i64>,
    include_preview: Option<bool>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<ScanModelInspectResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let scale = scale_factor.unwrap_or(1.0);
    let want_preview = include_preview.unwrap_or(true);

    run_blocking(move || {
        let task_dims = if let Some(tid) = task_id {
            if let Ok((l, w, h, _)) = database.with_conn(|conn| get_task_dims_mm_conn(conn, tid)) {
                Some(json!({ "length_mm": l, "width_mm": w, "height_mm": h }))
            } else {
                None
            }
        } else {
            None
        };

        let inspect = sidecar.inspect_scan_model(json!({
            "file_path": file_path,
            "scale_factor": scale,
            "include_preview": want_preview,
            "task_dims_mm": task_dims,
        }))?;

        let filename = inspect
            .get("filename")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();

        let matching_models = if !filename.is_empty() {
            database
                .with_conn(|conn| find_scan_models_by_filename_conn(conn, &filename))
                .unwrap_or_default()
        } else {
            Vec::new()
        };

        let has_same_name_in_task = task_id
            .map(|tid| matching_models.iter().any(|m| m.task_id == tid))
            .unwrap_or(false);

        Ok(ScanModelInspectResponse {
            inspect,
            matching_models,
            has_same_name_in_task,
        })
    })
    .await
}

#[tauri::command]
pub async fn import_task_scan_model(
    input: ImportScanModelInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    scan_paths: tauri::State<'_, ScanModelsPaths>,
) -> Result<ScanModelWithPreviewResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let scan_paths = scan_paths.inner().clone();
    run_blocking(move || import_scan_model_core(&input, &database, &sidecar, &scan_paths, None))
        .await
}

#[tauri::command]
pub async fn import_demo_bottle_scan_model(
    task_id: i64,
    conflict_mode: Option<String>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    scan_paths: tauri::State<'_, ScanModelsPaths>,
) -> Result<ScanModelWithPreviewResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let scan_paths = scan_paths.inner().clone();
    let mode = conflict_mode.unwrap_or_else(|| "new_version".to_string());

    run_blocking(move || {
        fs::create_dir_all(&scan_paths.scan_models_dir)
            .map_err(|err| format!("创建演示模型目录失败：{err}"))?;
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let temp_stl = scan_paths
            .scan_models_dir
            .join(format!("_tmp_demo_bottle_{epoch_ms}.stl"));
        let _temp_guard = OrphanFileGuard::new(temp_stl.clone());

        let gen = sidecar.generate_demo_bottle_stl(json!({
            "output_path": temp_stl.display().to_string(),
        }))?;
        let preset_name = gen
            .get("preset_filename")
            .and_then(|v| v.as_str())
            .unwrap_or("POP4_演示瓶体_梅瓶.stl")
            .to_string();

        let input = ImportScanModelInput {
            task_id,
            file_path: temp_stl.display().to_string(),
            scale_factor: 1.0,
            unit_note: "mm (演示瓶体预置 120×120×240 mm)".to_string(),
            scanner_model: DEFAULT_SCANNER_MODEL.to_string(),
            conflict_mode: mode,
            is_demo: true,
        };
        import_scan_model_core(
            &input,
            &database,
            &sidecar,
            &scan_paths,
            Some(&preset_name),
        )
    })
    .await
}

#[tauri::command]
pub fn list_task_scan_models(
    task_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<Vec<TaskScanModel>, String> {
    database.with_conn(|conn| list_task_scan_models_conn(conn, task_id))
}

#[tauri::command]
pub async fn load_scan_model_preview(
    model_id: i64,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<ScanModelWithPreviewResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let model = database.with_conn(|conn| get_scan_model_conn(conn, model_id))?;
        let inspect = build_loaded_inspect(&model, &database, &sidecar)?;
        Ok(ScanModelWithPreviewResponse { model, inspect })
    })
    .await
}

#[tauri::command]
pub async fn suggest_scan_model_pose(
    model_id: i64,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let model = database.with_conn(|conn| get_scan_model_conn(conn, model_id))?;
        let suggestion = sidecar.suggest_scan_model_pose(json!({
            "file_path": model.stored_path,
            "scale_factor": model.unit_scale_factor,
            "include_preview": true,
        }))?;
        Ok(suggestion)
    })
    .await
}

#[tauri::command]
pub async fn save_scan_model_pose(
    input: SaveScanModelPoseInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<SaveScanModelPoseResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let model = database.with_conn(|conn| get_scan_model_conn(conn, input.model_id))?;
        let (task_l, task_w, task_h, is_locked) =
            database.with_conn(|conn| get_task_dims_mm_conn(conn, model.task_id))?;
        if is_locked {
            return Err("当前任务已定稿锁定，不能修改扫描模型姿态；请先「新建版本」。".to_string());
        }
        let source = input.source.trim().to_ascii_lowercase();
        if source != "auto" && source != "manual" {
            return Err(format!("不支持的姿态来源：{}（仅支持 auto / manual）", input.source));
        }
        let angles = [input.rotation_x_deg, input.rotation_y_deg, input.rotation_z_deg];
        for (val, label) in [
            (angles[0], "X 轴角度"),
            (angles[1], "Y 轴角度"),
            (angles[2], "Z 轴角度"),
        ] {
            if !val.is_finite() || val.abs() > 3600.0 {
                return Err(format!("{label}必须为 ±3600° 以内的有限数值"));
            }
        }
        // Authoritative bounding box computed with the exact shared pose transform.
        let view = sidecar.inspect_scan_model(json!({
            "file_path": model.stored_path,
            "scale_factor": model.unit_scale_factor,
            "include_preview": false,
            "task_dims_mm": {
                "length_mm": task_l,
                "width_mm": task_w,
                "height_mm": task_h,
            },
            "pose_rotation_deg": [angles[0], angles[1], angles[2]],
        }))?;
        let bbox = view
            .get("bbox_mm")
            .ok_or_else(|| "侧车未返回摆正后包围盒".to_string())?;
        let upright_l = extract_f64(bbox, "length_x_mm")?;
        let upright_w = extract_f64(bbox, "width_y_mm")?;
        let upright_h = extract_f64(bbox, "height_z_mm")?;

        let saved_model = database.with_conn(|conn| {
            save_scan_model_pose_conn(
                conn,
                model.id,
                angles[0],
                angles[1],
                angles[2],
                &source,
                upright_l,
                upright_w,
                upright_h,
                "",
            )
        })?;

        let mut dims_backfilled = false;
        let mut task_dims_mm: Option<Value> = None;
        if input.backfill_task_dims {
            let detail = database.with_conn(|conn| {
                backfill_task_dims_conn(
                    conn,
                    saved_model.task_id,
                    saved_model.id,
                    upright_l,
                    upright_w,
                    upright_h,
                    "",
                    "摆正后尺寸回填任务",
                )
            })?;
            dims_backfilled = true;
            task_dims_mm = Some(json!({
                "length_mm": detail.task.length_mm,
                "width_mm": detail.task.width_mm,
                "height_mm": detail.task.height_mm,
                "model_mm": {
                    "length_x_mm": upright_l,
                    "width_y_mm": upright_w,
                    "height_z_mm": upright_h,
                }
            }));
        }
        let refreshed = database.with_conn(|conn| get_scan_model_conn(conn, input.model_id))?;
        let inspect = build_loaded_inspect(&refreshed, &database, &sidecar)?;
        Ok(SaveScanModelPoseResponse {
            model: refreshed,
            inspect,
            dims_backfilled,
            task_dims_mm,
        })
    })
    .await
}

#[tauri::command]
pub async fn apply_scan_model_three_point_pose(
    input: ApplyThreePointPoseInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<ApplyThreePointPoseResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        if input.points_mm.len() != 3 {
            return Err("三点定底面必须提供恰好 3 个点。".to_string());
        }
        let model = database.with_conn(|conn| get_scan_model_conn(conn, input.model_id))?;
        let (_, _, _, is_locked) =
            database.with_conn(|conn| get_task_dims_mm_conn(conn, model.task_id))?;
        if is_locked {
            return Err("当前任务已定稿锁定，不能修改扫描模型姿态；请先「新建版本」。".to_string());
        }
        let current_angles = model_pose_angles(&model);
        let computed = sidecar.pose_from_three_points(json!({
            "file_path": model.stored_path,
            "scale_factor": model.unit_scale_factor,
            "points_mm": input.points_mm,
            "current_pose_rotation_deg": [current_angles[0], current_angles[1], current_angles[2]],
            "include_preview": false,
        }))?;
        let angles_arr = computed
            .get("angles_deg")
            .and_then(|v| v.as_array())
            .ok_or_else(|| "侧车未返回三点定底面姿态角度".to_string())?;
        if angles_arr.len() != 3 {
            return Err("侧车返回的姿态角度格式无效。".to_string());
        }
        let rx = angles_arr[0]
            .as_f64()
            .ok_or_else(|| "三点定底面 X 角度无效".to_string())?;
        let ry = angles_arr[1]
            .as_f64()
            .ok_or_else(|| "三点定底面 Y 角度无效".to_string())?;
        let rz = angles_arr[2]
            .as_f64()
            .ok_or_else(|| "三点定底面 Z 角度无效".to_string())?;
        let bbox = computed
            .get("after_bbox_mm")
            .ok_or_else(|| "侧车未返回三点定底面摆正后包围盒".to_string())?;
        let upright_l = extract_f64(bbox, "length_x_mm")?;
        let upright_w = extract_f64(bbox, "width_y_mm")?;
        let upright_h = extract_f64(bbox, "height_z_mm")?;
        let plane_normal_current = computed
            .get("plane_normal_current")
            .cloned()
            .unwrap_or(json!([]));
        let triangle_area_mm2 = computed
            .get("triangle_area_mm2")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);
        let after_bbox_mm = Some(bbox.clone());

        if !input.commit {
            let inspect = build_loaded_inspect(&model, &database, &sidecar)?;
            return Ok(ApplyThreePointPoseResponse {
                model,
                inspect,
                angles_deg: json!([rx, ry, rz]),
                plane_normal_current,
                triangle_area_mm2,
                dims_backfilled: false,
                task_dims_mm: None,
                after_bbox_mm,
            });
        }

        let saved_model = database.with_conn(|conn| {
            save_scan_model_pose_conn(
                conn,
                model.id,
                rx,
                ry,
                rz,
                "manual",
                upright_l,
                upright_w,
                upright_h,
                "",
            )
        })?;

        let mut dims_backfilled = false;
        let mut task_dims_mm: Option<Value> = None;
        if input.backfill_task_dims {
            let detail = database.with_conn(|conn| {
                backfill_task_dims_conn(
                    conn,
                    saved_model.task_id,
                    saved_model.id,
                    upright_l,
                    upright_w,
                    upright_h,
                    "",
                    "三点定底面扶正后尺寸回填任务",
                )
            })?;
            dims_backfilled = true;
            task_dims_mm = Some(json!({
                "length_mm": detail.task.length_mm,
                "width_mm": detail.task.width_mm,
                "height_mm": detail.task.height_mm,
                "model_mm": {
                    "length_x_mm": upright_l,
                    "width_y_mm": upright_w,
                    "height_z_mm": upright_h,
                }
            }));
        }
        let refreshed = database.with_conn(|conn| get_scan_model_conn(conn, input.model_id))?;
        let inspect = build_loaded_inspect(&refreshed, &database, &sidecar)?;
        Ok(ApplyThreePointPoseResponse {
            model: refreshed,
            inspect,
            angles_deg: json!([rx, ry, rz]),
            plane_normal_current,
            triangle_area_mm2,
            dims_backfilled,
            task_dims_mm,
            after_bbox_mm,
        })
    })
    .await
}

#[tauri::command]
pub async fn reset_scan_model_pose(
    model_id: i64,
    actor: Option<String>,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<ResetScanModelPoseResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let actor_str = actor.unwrap_or_default();
    run_blocking(move || {
        let model = database.with_conn(|conn| get_scan_model_conn(conn, model_id))?;
        let (_, _, _, is_locked) =
            database.with_conn(|conn| get_task_dims_mm_conn(conn, model.task_id))?;
        if is_locked {
            return Err("当前任务已定稿锁定，不能重置扫描模型姿态；请先「新建版本」。".to_string());
        }
        let (_new_model, dims_restored, task_dims_mm) = database.with_conn(|conn| {
            let (old_model, new_model) =
                reset_scan_model_pose_conn(conn, model_id, &actor_str)?;
            let mut dims_restored = false;
            let mut task_dims_mm: Option<Value> = None;
            if old_model.pose_source != "none" {
                if let (Some(ul), Some(uw), Some(uh)) = (
                    old_model.upright_length_mm,
                    old_model.upright_width_mm,
                    old_model.upright_height_mm,
                ) {
                    if let Ok((tl, tw, th, _)) = get_task_dims_mm_conn(conn, old_model.task_id) {
                        let matches = |current: Option<f64>, expected: f64| {
                            current
                                .map(|v| (v - expected).abs() <= 0.5)
                                .unwrap_or(false)
                        };
                        if matches(tl, ul) && matches(tw, uw) && matches(th, uh) {
                            if let Ok(detail) = backfill_task_dims_conn(
                                conn,
                                old_model.task_id,
                                old_model.id,
                                old_model.length_x_mm,
                                old_model.width_y_mm,
                                old_model.height_z_mm,
                                &actor_str,
                                "重置姿态恢复原始包围盒尺寸",
                            ) {
                                dims_restored = true;
                                task_dims_mm = Some(json!({
                                    "length_mm": detail.task.length_mm,
                                    "width_mm": detail.task.width_mm,
                                    "height_mm": detail.task.height_mm,
                                }));
                            }
                        }
                    }
                }
            }
            Ok((new_model, dims_restored, task_dims_mm))
        })?;
        let refreshed = database.with_conn(|conn| get_scan_model_conn(conn, model_id))?;
        let inspect = build_loaded_inspect(&refreshed, &database, &sidecar)?;
        Ok(ResetScanModelPoseResponse {
            model: refreshed,
            inspect,
            dims_restored,
            task_dims_mm,
        })
    })
    .await
}

#[tauri::command]
pub async fn generate_scan_model_layer_plan(
    input: GenerateScanLayerPlanInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<GenerateScanLayerPlanResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let detail = database.get_task_detail(input.task_id)?;
        if detail.task.is_locked {
            return Err("当前任务已定稿锁定，不能生成或修改分层设计；请先「新建版本」。".to_string());
        }
        let model = match input.model_id {
            Some(mid) => {
                let found = database.with_conn(|conn| get_scan_model_conn(conn, mid))?;
                if found.task_id != input.task_id {
                    return Err("指定三维模型不属于当前任务，无法用于切片分层。".to_string());
                }
                found
            }
            None => {
                let models =
                    database.with_conn(|conn| list_task_scan_models_conn(conn, input.task_id))?;
                models
                    .iter()
                    .find(|m| m.is_active)
                    .or_else(|| models.first())
                    .cloned()
                    .ok_or_else(|| {
                        "当前任务尚未导入三维扫描模型，请先在「扫描模型」页导入并摆正模型。"
                            .to_string()
                    })?
            }
        };
        let angles = model_pose_angles(&model);
        let plan = sidecar.generate_scan_model_layer_plan(json!({
            "file_path": model.stored_path,
            "scale_factor": model.unit_scale_factor,
            "pose_rotation_deg": [angles[0], angles[1], angles[2]],
            "sheet_thickness_mm": input.sheet_thickness_mm,
            "default_offset_mm": input.default_offset_mm,
            "tolerance_mm": input.tolerance_mm,
        }))?;
        let artifact_height_mm = plan
            .get("artifact_height_mm")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);
        let sheet_thickness_mm = plan
            .get("sheet_thickness_mm")
            .and_then(|v| v.as_f64())
            .unwrap_or(input.sheet_thickness_mm);

        let existing_mat_id = detail
            .project
            .layer_design_json
            .as_deref()
            .and_then(|s| serde_json::from_str::<Value>(s).ok())
            .and_then(|v| v.get("material_id").and_then(|id| id.as_i64()));
        let effective_material_id = input
            .material_id
            .or(detail.task.material_id)
            .or(existing_mat_id);

        let layer_design = json!({
            "artifact_height_mm": artifact_height_mm,
            "material_id": effective_material_id,
            "sheet_thickness_mm": sheet_thickness_mm,
            "export_mode": "multi_layer",
            "plan": plan.clone(),
            "selected_layer_index": 1,
            "show_layer_preview": true,
        });
        let layer_design_json = serde_json::to_string(&layer_design)
            .map_err(|err| format!("序列化扫描切片分层设计失败：{err}"))?;
        let project = database.save_scan_layer_design(
            detail.project.id,
            &layer_design_json,
            Some(input.default_offset_mm),
        )?;
        Ok(GenerateScanLayerPlanResponse {
            plan,
            material_id: effective_material_id,
            project,
        })
    })
    .await
}

fn repair_options_to_json(opts: &ScanRepairOptionsInput) -> Value {
    json!({
        "remove_duplicates_and_degenerates": opts.remove_duplicates_and_degenerates,
        "remove_floating_fragments": opts.remove_floating_fragments,
        "fix_normals": opts.fix_normals,
        "fill_holes": opts.fill_holes,
        "fill_open_mouth": opts.fill_open_mouth,
        "max_hole_edges": opts.max_hole_edges,
    })
}

fn resolve_original_source_model(
    database: &DatabaseState,
    model: &TaskScanModel,
) -> Result<TaskScanModel, String> {
    if model.is_repaired {
        if let Some(pid) = model.parent_model_id {
            if let Ok(parent) = database.with_conn(|conn| get_scan_model_conn(conn, pid)) {
                return Ok(parent);
            }
        }
    }
    Ok(model.clone())
}

fn build_downstream_status(had_pose: bool, had_layer_plan: bool, applied: bool) -> DownstreamInvalidationStatus {
    let requires_redo = had_pose || had_layer_plan;
    let message = if !requires_redo {
        String::new()
    } else if applied {
        match (had_pose, had_layer_plan) {
            (true, true) => "已应用修复版模型；原有的摆正姿态与分层设计已失效，请重新摆正并生成分层。".to_string(),
            (true, false) => "已应用修复版模型；原有的摆正姿态已失效，请重新摆正模型。".to_string(),
            (false, true) => "已应用修复版模型；原有的分层设计已失效，请重新生成分层。".to_string(),
            (false, false) => String::new(),
        }
    } else {
        match (had_pose, had_layer_plan) {
            (true, true) => "当前任务已有摆正姿态和分层设计，确认应用修复后二者将失效，需要重新摆正并生成分层。".to_string(),
            (true, false) => "当前任务已有摆正姿态，确认应用修复后原有摆正将失效，需要重新摆正。".to_string(),
            (false, true) => "当前任务已有分层设计，确认应用修复后原有分层将失效，需要重新生成分层。".to_string(),
            (false, false) => String::new(),
        }
    };
    DownstreamInvalidationStatus {
        had_pose,
        had_layer_plan,
        requires_redo,
        message,
    }
}

fn build_revert_downstream_status(had_pose: bool, had_layer_plan: bool) -> DownstreamInvalidationStatus {
    let requires_redo = had_pose || had_layer_plan;
    let message = match (had_pose, had_layer_plan) {
        (true, true) => "已撤销修复；修复版上的摆正姿态与分层设计已失效，请重新摆正并生成分层。".to_string(),
        (true, false) => "已撤销修复；修复版上的摆正姿态已失效，请重新确认摆正。".to_string(),
        (false, true) => "已撤销修复；原有分层设计已失效，请重新生成分层。".to_string(),
        (false, false) => String::new(),
    };
    DownstreamInvalidationStatus {
        had_pose,
        had_layer_plan,
        requires_redo,
        message,
    }
}

fn effective_pose_for_repair(current: &TaskScanModel, source: &TaskScanModel) -> (bool, [f64; 3]) {
    if current.pose_source != "none" {
        (true, model_pose_angles(current))
    } else if source.pose_source != "none" {
        (true, model_pose_angles(source))
    } else {
        (false, [0.0, 0.0, 0.0])
    }
}

pub(crate) fn preview_repair_scan_model_core(
    input: &PreviewRepairScanModelInput,
    database: &DatabaseState,
    sidecar: &SidecarManager,
) -> Result<PreviewRepairScanModelResponse, String> {
    let current_model = database.with_conn(|conn| get_scan_model_conn(conn, input.model_id))?;
    let source_model = resolve_original_source_model(database, &current_model)?;
    let (has_confirmed_pose, pose_angles) = effective_pose_for_repair(&current_model, &source_model);
    let had_pose = has_confirmed_pose;
    let had_layer_plan =
        database.with_conn(|conn| task_has_scan_layer_plan_conn(conn, current_model.task_id))?;

    let preview = sidecar.preview_repair_scan_model(json!({
        "file_path": source_model.stored_path,
        "scale_factor": source_model.unit_scale_factor,
        "options": repair_options_to_json(&input.options),
        "include_preview": true,
        "has_confirmed_pose": has_confirmed_pose,
        "pose_rotation_deg": [pose_angles[0], pose_angles[1], pose_angles[2]],
    }))?;

    Ok(PreviewRepairScanModelResponse {
        source_model_id: source_model.id,
        preview,
        downstream_warning: build_downstream_status(had_pose, had_layer_plan, false),
    })
}

pub(crate) fn apply_repair_scan_model_core(
    input: &ApplyRepairScanModelInput,
    database: &DatabaseState,
    sidecar: &SidecarManager,
    scan_paths: &ScanModelsPaths,
) -> Result<ApplyRepairScanModelResponse, String> {
    let current_model = database.with_conn(|conn| get_scan_model_conn(conn, input.model_id))?;
    let (_, _, _, is_locked) =
        database.with_conn(|conn| get_task_dims_mm_conn(conn, current_model.task_id))?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能应用网格修复；请先「新建版本」后再修复。".to_string());
    }

    let source_model = resolve_original_source_model(database, &current_model)?;
    let (has_confirmed_pose, pose_angles) = effective_pose_for_repair(&current_model, &source_model);
    let had_pose = has_confirmed_pose;

    fs::create_dir_all(&scan_paths.scan_models_dir)
        .map_err(|err| format!("创建修复模型存储目录失败：{err}"))?;

    let epoch_ms = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis())
        .unwrap_or(0);
    let safe_stem = sanitize_stem(&source_model.source_filename);
    let dest_path = scan_paths.scan_models_dir.join(format!(
        "task_{}_{}_{}_repaired.stl",
        source_model.task_id, epoch_ms, safe_stem
    ));
    // RAII orphan cleanup guard: deletes dest_path on ANY failure before SQLite commit.
    let mut dest_guard = OrphanFileGuard::new(dest_path.clone());

    let repair_report = sidecar.repair_scan_mesh_to_file(json!({
        "file_path": source_model.stored_path,
        "output_path": dest_path.display().to_string(),
        "scale_factor": source_model.unit_scale_factor,
        "options": repair_options_to_json(&input.options),
        "include_preview": false,
        "has_confirmed_pose": has_confirmed_pose,
        "pose_rotation_deg": [pose_angles[0], pose_angles[1], pose_angles[2]],
    }))?;

    let bbox = repair_report
        .get("bbox_mm")
        .ok_or_else(|| "侧车未返回修复后包围盒尺寸".to_string())?;
    let vertex_count = extract_i64(&repair_report, "vertex_count")?;
    let face_count = extract_i64(&repair_report, "face_count")?;
    let file_size_bytes = fs::metadata(&dest_path)
        .map(|m| m.len() as i64)
        .unwrap_or_else(|_| repair_report["file_size_bytes"].as_i64().unwrap_or(0));

    let base_stem = Path::new(&source_model.source_filename)
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("model");
    let repaired_display_name = format!("{base_stem}_已修复.stl");

    let summary_obj = json!({
        "options": repair_report.get("options"),
        "before": repair_report.get("before"),
        "after": repair_report.get("after"),
        "delta": repair_report.get("delta"),
        "components": repair_report.get("components"),
        "holes": repair_report.get("holes"),
        "warnings": repair_report.get("warnings"),
    });
    let summary_json = serde_json::to_string(&summary_obj)
        .map_err(|err| format!("序列化修复报告失败：{err}"))?;

    let filled_holes = repair_report["delta"]["filled_hole_count"].as_i64().unwrap_or(0);
    let removed_frags = repair_report["delta"]["removed_fragment_count"].as_i64().unwrap_or(0);
    let filled_area = repair_report["delta"]["filled_hole_area_mm2"].as_f64().unwrap_or(0.0);

    let record = NewRepairedScanModelRecord {
        parent_model_id: source_model.id,
        task_id: source_model.task_id,
        source_filename: repaired_display_name.clone(),
        source_path: source_model.source_path.clone(),
        stored_path: dest_path.display().to_string(),
        file_size_bytes,
        scanner_model: source_model.scanner_model.clone(),
        vertex_count,
        face_count,
        length_x_mm: extract_f64(bbox, "length_x_mm")?,
        width_y_mm: extract_f64(bbox, "width_y_mm")?,
        height_z_mm: extract_f64(bbox, "height_z_mm")?,
        bbox_min_x_mm: extract_f64(bbox, "min_x_mm")?,
        bbox_min_y_mm: extract_f64(bbox, "min_y_mm")?,
        bbox_min_z_mm: extract_f64(bbox, "min_z_mm")?,
        bbox_max_x_mm: extract_f64(bbox, "max_x_mm")?,
        bbox_max_y_mm: extract_f64(bbox, "max_y_mm")?,
        bbox_max_z_mm: extract_f64(bbox, "max_z_mm")?,
        is_demo: source_model.is_demo,
        repair_summary_json: summary_json,
        audit_summary_text: format!(
            "应用网格修复：{}（清理碎片 {} 处、补洞 {} 处共 {:.1} mm²，修复后 {:.1}×{:.1}×{:.1} mm）",
            repaired_display_name,
            removed_frags,
            filled_holes,
            filled_area,
            extract_f64(bbox, "length_x_mm")?,
            extract_f64(bbox, "width_y_mm")?,
            extract_f64(bbox, "height_z_mm")?,
        ),
    };

    let (saved_model, had_layer_plan) =
        database.with_conn(|conn| save_repaired_scan_model_conn(conn, &record))?;
    dest_guard.commit();

    let inspect = build_loaded_inspect(&saved_model, database, sidecar)?;
    Ok(ApplyRepairScanModelResponse {
        model: saved_model,
        inspect,
        repair_report,
        downstream_invalidated: build_downstream_status(had_pose, had_layer_plan, true),
    })
}

pub(crate) fn revert_scan_model_repair_core(
    model_id: i64,
    database: &DatabaseState,
    sidecar: &SidecarManager,
) -> Result<RevertRepairScanModelResponse, String> {
    let repaired_before = database.with_conn(|conn| get_scan_model_conn(conn, model_id))?;
    let had_pose = repaired_before.pose_source != "none";
    let (restored, had_layer_plan) =
        database.with_conn(|conn| revert_scan_model_repair_conn(conn, model_id))?;
    let inspect = build_loaded_inspect(&restored, database, sidecar)?;
    Ok(RevertRepairScanModelResponse {
        model: restored,
        inspect,
        reverted_from_model_id: model_id,
        downstream_invalidated: build_revert_downstream_status(had_pose, had_layer_plan),
    })
}

#[tauri::command]
pub async fn inspect_scan_model_health(
    model_id: i64,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<Value, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || {
        let model = database.with_conn(|conn| get_scan_model_conn(conn, model_id))?;
        let has_confirmed_pose = model.pose_source != "none";
        let angles = model_pose_angles(&model);
        sidecar.inspect_scan_mesh_health(json!({
            "file_path": model.stored_path,
            "scale_factor": model.unit_scale_factor,
            "has_confirmed_pose": has_confirmed_pose,
            "pose_rotation_deg": [angles[0], angles[1], angles[2]],
        }))
    })
    .await
}

#[tauri::command]
pub async fn preview_repair_scan_model(
    input: PreviewRepairScanModelInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<PreviewRepairScanModelResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || preview_repair_scan_model_core(&input, &database, &sidecar)).await
}

#[tauri::command]
pub async fn apply_repair_scan_model(
    input: ApplyRepairScanModelInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    scan_paths: tauri::State<'_, ScanModelsPaths>,
) -> Result<ApplyRepairScanModelResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let scan_paths = scan_paths.inner().clone();
    run_blocking(move || apply_repair_scan_model_core(&input, &database, &sidecar, &scan_paths))
        .await
}

#[tauri::command]
pub async fn revert_scan_model_repair(
    model_id: i64,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
) -> Result<RevertRepairScanModelResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    run_blocking(move || revert_scan_model_repair_core(model_id, &database, &sidecar)).await
}

#[tauri::command]
pub fn set_active_task_scan_model(
    task_id: i64,
    model_id: i64,
    database: tauri::State<'_, DatabaseState>,
) -> Result<TaskScanModel, String> {
    database.with_conn(|conn| set_active_scan_model_conn(conn, task_id, model_id))
}

#[tauri::command]
pub fn delete_task_scan_model(
    model_id: i64,
    database: tauri::State<'_, DatabaseState>,
    scan_paths: tauri::State<'_, ScanModelsPaths>,
) -> Result<(), String> {
    let old_path = database.with_conn(|conn| delete_scan_model_conn(conn, model_id))?;
    cleanup_managed_scan_file(&scan_paths.scan_models_dir, &old_path);
    Ok(())
}

#[tauri::command]
pub async fn create_task_and_import_scan_model(
    input: CreateTaskWithScanInput,
    database: tauri::State<'_, DatabaseState>,
    sidecar: tauri::State<'_, SidecarManager>,
    scan_paths: tauri::State<'_, ScanModelsPaths>,
) -> Result<CreateTaskAndImportScanResponse, String> {
    let database = database.inner().clone();
    let sidecar = sidecar.inner().clone();
    let scan_paths = scan_paths.inner().clone();

    run_blocking(move || {
        // Pre-inspect first so we fail cleanly (e.g. point-cloud PLY) BEFORE creating a task!
        let inspect = sidecar.inspect_scan_model(json!({
            "file_path": input.file_path,
            "scale_factor": input.scale_factor,
            "include_preview": false,
        }))?;
        let bbox = inspect
            .get("bbox_mm")
            .ok_or_else(|| "侧车未返回包围盒尺寸".to_string())?;
        let lx = extract_f64(bbox, "length_x_mm")?;
        let wy = extract_f64(bbox, "width_y_mm")?;
        let hz = extract_f64(bbox, "height_z_mm")?;

        let detail = database.create_task(&TaskInput {
            artifact_name: input.artifact_name.trim().to_string(),
            task_code: input.task_code.trim().to_string(),
            artifact_type: if input.artifact_type.trim().is_empty() {
                "三维扫描文物".to_string()
            } else {
                input.artifact_type.trim().to_string()
            },
            length_mm: Some(lx),
            width_mm: Some(wy),
            height_mm: Some(hz),
            weight_g: None,
            packaging_level: "grade_2".to_string(),
            status: "draft".to_string(),
            assignee: String::new(),
            notes: input.notes.trim().to_string(),
            orientation_notes: String::new(),
            orientation_decided_by: String::new(),
            material_id: None,
            equipment_id: None,
        })?;
        database.set_task_capture_mode(detail.task.id, "scan")?;

        let imported = import_scan_model_core(
            &ImportScanModelInput {
                task_id: detail.task.id,
                file_path: input.file_path,
                scale_factor: input.scale_factor,
                unit_note: input.unit_note,
                scanner_model: input.scanner_model,
                conflict_mode: "new_version".to_string(),
                is_demo: false,
            },
            &database,
            &sidecar,
            &scan_paths,
            None,
        )?;

        let refreshed_detail = database.get_task_detail(detail.task.id)?;
        Ok(CreateTaskAndImportScanResponse {
            detail: refreshed_detail,
            model: imported.model,
            inspect: imported.inspect,
        })
    })
    .await
}

#[tauri::command]
pub fn get_scan_watch_config(
    database: tauri::State<'_, DatabaseState>,
    watcher: tauri::State<'_, ScanWatcherManager>,
) -> Result<ScanWatchConfig, String> {
    let persisted = database.with_conn(|conn| load_scan_watch_settings_conn(conn))?;
    Ok(watcher.status_config(persisted.enabled, persisted.watch_dir))
}

#[tauri::command]
pub fn save_scan_watch_config(
    input: SaveScanWatchConfigInput,
    database: tauri::State<'_, DatabaseState>,
    watcher: tauri::State<'_, ScanWatcherManager>,
) -> Result<ScanWatchConfig, String> {
    let trimmed = input.watch_dir.trim();
    if input.enabled && trimmed.is_empty() {
        return Err("启用文件夹监听前，请先选择 Revo Scan 导出目录。".to_string());
    }
    if input.enabled && !Path::new(trimmed).is_dir() {
        return Err(format!("所选监听目录不存在或不可访问：{trimmed}"));
    }

    let persisted =
        database.with_conn(|conn| save_scan_watch_settings_conn(conn, input.enabled, trimmed))?;
    watcher.update_config(persisted.enabled, persisted.watch_dir.clone());
    Ok(watcher.status_config(persisted.enabled, persisted.watch_dir))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sidecar::resolve_sidecar_dir;

    #[test]
    fn acceptance_scan_model_demo_import_unit_check_and_versioning() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_acceptance_pack18_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        fs::create_dir_all(&root).unwrap();

        let db_path = root.join("packstudio.db");
        let database = DatabaseState::open_and_migrate(db_path).expect("open db");
        let sidecar = SidecarManager::new(resolve_sidecar_dir());
        let scan_paths = ScanModelsPaths {
            scan_models_dir: root.join("scan_models"),
        };

        // 1. Create a task with dimensions 120 x 120 x 240 mm
        let created = database
            .create_task(&TaskInput {
                artifact_name: "青花梅瓶-扫描验收".to_string(),
                task_code: "RP-SCAN-001".to_string(),
                artifact_type: "陶瓷器".to_string(),
                length_mm: Some(120.0),
                width_mm: Some(120.0),
                height_mm: Some(240.0),
                weight_g: Some(1650.0),
                packaging_level: "grade_1".to_string(),
                status: "draft".to_string(),
                assignee: "张工".to_string(),
                notes: "".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: None,
                equipment_id: None,
            })
            .expect("create task");

        // 2. Generate built-in synthetic bottle STL & import into task
        let demo_stl = root.join("POP4_演示瓶体_梅瓶.stl");
        let gen = sidecar
            .generate_demo_bottle_stl(json!({ "output_path": demo_stl.display().to_string() }))
            .expect("generate demo bottle stl");
        assert!((gen["bbox_mm"]["length_x_mm"].as_f64().unwrap() - 120.0).abs() < 0.05);
        assert!((gen["bbox_mm"]["width_y_mm"].as_f64().unwrap() - 120.0).abs() < 0.05);
        assert!((gen["bbox_mm"]["height_z_mm"].as_f64().unwrap() - 240.0).abs() < 0.05);

        let v1 = import_scan_model_core(
            &ImportScanModelInput {
                task_id: created.task.id,
                file_path: demo_stl.display().to_string(),
                scale_factor: 1.0,
                unit_note: String::new(),
                scanner_model: "POP 4".to_string(),
                conflict_mode: "new_version".to_string(),
                is_demo: true,
            },
            &database,
            &sidecar,
            &scan_paths,
            None,
        )
        .expect("import demo stl v1");

        assert_eq!(v1.model.version_no, 1);
        assert_eq!(v1.model.scanner_model, "POP 4");
        assert_eq!(v1.model.source_filename, "POP4_演示瓶体_梅瓶.stl");
        assert!(Path::new(&v1.model.stored_path).is_file());
        assert!((v1.model.length_x_mm - 120.0).abs() < 0.05);
        assert!((v1.model.height_z_mm - 240.0).abs() < 0.05);

        // 3. Same-name file update: save as new version (v2), then overwrite v2
        let v2 = import_scan_model_core(
            &ImportScanModelInput {
                task_id: created.task.id,
                file_path: demo_stl.display().to_string(),
                scale_factor: 1.0,
                unit_note: String::new(),
                scanner_model: "POP 4".to_string(),
                conflict_mode: "new_version".to_string(),
                is_demo: true,
            },
            &database,
            &sidecar,
            &scan_paths,
            None,
        )
        .expect("import same-name as v2");
        assert_eq!(v2.model.version_no, 2);

        let v2_overwritten = import_scan_model_core(
            &ImportScanModelInput {
                task_id: created.task.id,
                file_path: demo_stl.display().to_string(),
                scale_factor: 1.0,
                unit_note: String::new(),
                scanner_model: "POP 4".to_string(),
                conflict_mode: "overwrite".to_string(),
                is_demo: true,
            },
            &database,
            &sidecar,
            &scan_paths,
            None,
        )
        .expect("overwrite same-name v2");
        assert_eq!(v2_overwritten.model.version_no, 2);
        assert_eq!(v2_overwritten.model.id, v2.model.id);

        let list = database
            .with_conn(|conn| list_task_scan_models_conn(conn, created.task.id))
            .unwrap();
        assert_eq!(list.len(), 2);

        // 4. Verify watch settings persistence in app_settings
        let saved_watch = database
            .with_conn(|conn| save_scan_watch_settings_conn(conn, true, &root.display().to_string()))
            .unwrap();
        assert!(saved_watch.enabled);
        let reloaded_watch = database
            .with_conn(|conn| load_scan_watch_settings_conn(conn))
            .unwrap();
        assert!(reloaded_watch.enabled);
        assert_eq!(reloaded_watch.watch_dir, root.display().to_string());

        // 5. Verify point-cloud PLY rejection message mentions Revo Scan
        let pc_ply = root.join("raw_cloud.ply");
        fs::write(
            &pc_ply,
            "ply\nformat ascii 1.0\nelement vertex 3\nproperty float x\nproperty float y\nproperty float z\nelement face 0\nend_header\n0 0 0\n1 0 0\n0 1 0\n",
        )
        .unwrap();
        let err = sidecar
            .inspect_scan_model(json!({ "file_path": pc_ply.display().to_string() }))
            .expect_err("point cloud PLY must be rejected");
        assert!(err.contains("Revo Scan"));

        sidecar.shutdown();
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn scan_model_pose_is_non_destructive_and_reset_restores_dims() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_scan_pose_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        fs::create_dir_all(&root).unwrap();
        let db_path = root.join("packstudio.db");
        let database = DatabaseState::open_and_migrate(db_path).expect("open db");
        let sidecar = SidecarManager::new(resolve_sidecar_dir());
        let scan_paths = ScanModelsPaths {
            scan_models_dir: root.join("scan_models"),
        };
        let created = database
            .create_task(&TaskInput {
                artifact_name: "异形摆件-姿态测试".to_string(),
                task_code: "RP-POSE-001".to_string(),
                artifact_type: "摆件".to_string(),
                length_mm: Some(120.0),
                width_mm: Some(120.0),
                height_mm: Some(240.0),
                weight_g: None,
                packaging_level: "grade_2".to_string(),
                status: "draft".to_string(),
                assignee: "张工".to_string(),
                notes: String::new(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: None,
                equipment_id: None,
            })
            .expect("create task");

        let demo_stl = root.join("demo_pose.stl");
        sidecar
            .generate_demo_bottle_stl(json!({ "output_path": demo_stl.display().to_string() }))
            .expect("generate stl");
        let imported = import_scan_model_core(
            &ImportScanModelInput {
                task_id: created.task.id,
                file_path: demo_stl.display().to_string(),
                scale_factor: 1.0,
                unit_note: String::new(),
                scanner_model: "POP 4".to_string(),
                conflict_mode: "new_version".to_string(),
                is_demo: false,
            },
            &database,
            &sidecar,
            &scan_paths,
            None,
        )
        .expect("import");
        let model = imported.model;
        assert_eq!(model.pose_source, "none");
        assert!(model.upright_length_mm.is_none());
        assert!(model.pose_confirmed_at.is_none());
        let stored_bytes = fs::read(&model.stored_path).expect("read stored file");

        // Auto suggestion is read-only: no DB pose/dims changes.
        let suggestion = sidecar
            .suggest_scan_model_pose(json!({
                "file_path": model.stored_path,
                "scale_factor": model.unit_scale_factor,
                "include_preview": false,
            }))
            .expect("suggest");
        assert!(suggestion["angles_deg"].is_array());
        let after_suggest = database
            .with_conn(|conn| get_scan_model_conn(conn, model.id))
            .unwrap();
        assert_eq!(after_suggest.pose_source, "none");
        assert!(after_suggest.pose_confirmed_at.is_none());
        let (tl, _tw, th, _) = database
            .with_conn(|conn| get_task_dims_mm_conn(conn, created.task.id))
            .unwrap();
        assert!((tl.unwrap() - 120.0).abs() < 0.05);
        assert!((th.unwrap() - 240.0).abs() < 0.05);

        // Save manual pose Y=25° -> rotation stored in DB, task dims backfilled, file untouched.
        let posed_view = sidecar
            .inspect_scan_model(json!({
                "file_path": model.stored_path,
                "scale_factor": model.unit_scale_factor,
                "include_preview": false,
                "pose_rotation_deg": [0.0, 25.0, 0.0],
            }))
            .expect("pose view");
        let posed_bbox = &posed_view["bbox_mm"];
        let ul = posed_bbox["length_x_mm"].as_f64().unwrap();
        let uw = posed_bbox["width_y_mm"].as_f64().unwrap();
        let uh = posed_bbox["height_z_mm"].as_f64().unwrap();
        assert!(ul > 130.0);
        let saved = database
            .with_conn(|conn| {
                save_scan_model_pose_conn(
                    conn, model.id, 0.0, 25.0, 0.0, "manual", ul, uw, uh, "张工",
                )
            })
            .expect("save pose");
        assert_eq!(saved.pose_source, "manual");
        assert!((saved.pose_rotation_y_deg - 25.0).abs() < 1e-6);
        assert!(saved.pose_confirmed_at.is_some());
        assert!((saved.upright_length_mm.unwrap() - ul).abs() < 0.01);
        let detail = database
            .with_conn(|conn| {
                backfill_task_dims_conn(
                    conn,
                    saved.task_id,
                    saved.id,
                    ul,
                    uw,
                    uh,
                    "张工",
                    "摆正后尺寸回填任务",
                )
            })
            .expect("backfill");
        assert!((detail.task.length_mm.unwrap() - ul).abs() < 0.01);
        assert_eq!(fs::read(&saved.stored_path).unwrap(), stored_bytes);
        let inspect = build_loaded_inspect(&saved, &database, &sidecar).expect("load inspect");
        assert_eq!(inspect["pose_applied"].as_bool(), Some(true));
        assert!((inspect["bbox_mm"]["length_x_mm"].as_f64().unwrap() - ul).abs() < 0.2);

        // Sidecar three-point base plane computation: pick 3 points on the flat bottle base.
        let three_pt = sidecar
            .pose_from_three_points(json!({
                "file_path": model.stored_path,
                "scale_factor": 1.0,
                "points_mm": [[20.0, 0.0, 0.0], [0.0, 20.0, 0.0], [-20.0, 0.0, 0.0]],
                "current_pose_rotation_deg": [0.0, 0.0, 0.0],
                "include_preview": false,
            }))
            .expect("three point pose");
        assert!(
            (three_pt["after_bbox_mm"]["height_z_mm"].as_f64().unwrap() - 240.0).abs() < 1.0
        );
        assert_eq!(three_pt["method"].as_str(), Some("three_point_plane"));

        // Reset pose -> pose cleared, bbox back to raw, task dims restored, file untouched.
        let (old_model, reset_model) = database
            .with_conn(|conn| reset_scan_model_pose_conn(conn, model.id, "张工"))
            .expect("reset pose");
        assert_eq!(old_model.pose_source, "manual");
        assert_eq!(reset_model.pose_source, "none");
        assert_eq!(reset_model.pose_rotation_y_deg, 0.0);
        assert!(reset_model.upright_length_mm.is_none());
        assert!(reset_model.pose_confirmed_at.is_none());
        assert_eq!(fs::read(&reset_model.stored_path).unwrap(), stored_bytes);
        let restored_detail = database
            .with_conn(|conn| {
                backfill_task_dims_conn(
                    conn,
                    reset_model.task_id,
                    reset_model.id,
                    reset_model.length_x_mm,
                    reset_model.width_y_mm,
                    reset_model.height_z_mm,
                    "张工",
                    "重置姿态恢复原始包围盒尺寸",
                )
            })
            .expect("restore dims");
        assert!((restored_detail.task.length_mm.unwrap() - 120.0).abs() < 0.05);
        assert!((restored_detail.task.height_mm.unwrap() - 240.0).abs() < 0.05);
        let reset_inspect =
            build_loaded_inspect(&reset_model, &database, &sidecar).expect("reset inspect");
        assert_eq!(reset_inspect["pose_applied"].as_bool(), Some(false));
        assert!((reset_inspect["bbox_mm"]["length_x_mm"].as_f64().unwrap() - 120.0).abs() < 0.2);

        sidecar.shutdown();
        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn scan_model_mesh_repair_two_stage_non_destructive_downstream_and_revert() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_mesh_repair_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        fs::create_dir_all(&root).unwrap();

        let db_path = root.join("packstudio.db");
        let database = DatabaseState::open_and_migrate(db_path).expect("open db");
        let sidecar = SidecarManager::new(resolve_sidecar_dir());
        let scan_paths = ScanModelsPaths {
            scan_models_dir: root.join("scan_models"),
        };

        let created = database
            .create_task(&TaskInput {
                artifact_name: "梅瓶-破损修复测试".to_string(),
                task_code: "RP-REPAIR-001".to_string(),
                artifact_type: "陶瓷器".to_string(),
                length_mm: Some(120.0),
                width_mm: Some(120.0),
                height_mm: Some(240.0),
                weight_g: Some(1500.0),
                packaging_level: "grade_1".to_string(),
                status: "draft".to_string(),
                assignee: "张工".to_string(),
                notes: String::new(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: None,
                equipment_id: None,
            })
            .expect("create task");

        // Build synthetic broken bottle STL via the spike generator script using the sidecar Python
        let repo_root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .to_path_buf();
        let spike_dir = root.join("spike_meshes");
        let py_bin = if cfg!(target_os = "windows") {
            repo_root.join("sidecar/.venv/Scripts/python.exe")
        } else {
            repo_root.join("sidecar/.venv/bin/python")
        };
        let gen_status = std::process::Command::new(&py_bin)
            .arg(repo_root.join("docs/spike/generate_defective_meshes.py"))
            .arg("--out-dir")
            .arg(&spike_dir)
            .status()
            .expect("run generate_defective_meshes.py");
        assert!(gen_status.success(), "generate_defective_meshes.py failed");

        let broken_stl = spike_dir.join("bottle_std_broken.stl");
        assert!(broken_stl.is_file());

        // 1. Import broken STL into task
        let imported = import_scan_model_core(
            &ImportScanModelInput {
                task_id: created.task.id,
                file_path: broken_stl.display().to_string(),
                scale_factor: 1.0,
                unit_note: String::new(),
                scanner_model: "POP 4".to_string(),
                conflict_mode: "new_version".to_string(),
                is_demo: false,
            },
            &database,
            &sidecar,
            &scan_paths,
            None,
        )
        .expect("import broken stl");
        let orig_model = imported.model;
        assert!(!orig_model.is_repaired);
        assert!(orig_model.length_x_mm > 160.0); // inflated by floating fragments
        let orig_bytes = fs::read(&orig_model.stored_path).expect("read original stored bytes");

        // Save a pose & scan layer plan on the original model so we can test downstream invalidation!
        let _ = database
            .with_conn(|conn| {
                save_scan_model_pose_conn(
                    conn,
                    orig_model.id,
                    0.0,
                    0.0,
                    15.0,
                    "manual",
                    orig_model.length_x_mm,
                    orig_model.width_y_mm,
                    orig_model.height_z_mm,
                    "张工",
                )
            })
            .expect("save initial pose");
        let fake_scan_layer_json = json!({
            "artifact_height_mm": orig_model.height_z_mm,
            "sheet_thickness_mm": 30.0,
            "plan": { "slice_source": "scan_slice", "layer_count": 9, "layers": [] }
        })
        .to_string();
        database
            .save_scan_layer_design(created.project.id, &fake_scan_layer_json, Some(5.0))
            .expect("save initial scan layer design");

        // 2. Stage A: Preview repair -> MUST NOT modify DB active model or original file!
        let preview_resp = preview_repair_scan_model_core(
            &PreviewRepairScanModelInput {
                model_id: orig_model.id,
                options: ScanRepairOptionsInput::default(),
            },
            &database,
            &sidecar,
        )
        .expect("preview repair");
        assert_eq!(preview_resp.source_model_id, orig_model.id);
        assert_eq!(preview_resp.preview["persisted"].as_bool(), Some(false));
        assert_eq!(preview_resp.preview["after"]["is_watertight"].as_bool(), Some(true));
        assert!(preview_resp.downstream_warning.had_pose);
        assert!(preview_resp.downstream_warning.had_layer_plan);
        assert!(preview_resp.downstream_warning.requires_redo);

        // Unconfirmed preview did NOT replace active model or alter original file
        let models_after_preview = database
            .with_conn(|conn| list_task_scan_models_conn(conn, created.task.id))
            .unwrap();
        assert_eq!(models_after_preview.len(), 1);
        assert_eq!(models_after_preview[0].id, orig_model.id);
        assert!(!models_after_preview[0].is_repaired);
        assert_eq!(fs::read(&orig_model.stored_path).unwrap(), orig_bytes);

        // 3. Stage B: Confirm apply repair -> new repaired record, original untouched, downstream invalidated!
        let applied = apply_repair_scan_model_core(
            &ApplyRepairScanModelInput {
                model_id: orig_model.id,
                options: ScanRepairOptionsInput::default(),
            },
            &database,
            &sidecar,
            &scan_paths,
        )
        .expect("apply repair");
        assert!(applied.model.is_repaired);
        assert_eq!(applied.model.parent_model_id, Some(orig_model.id));
        assert_eq!(applied.model.pose_source, "none");
        assert!(applied.model.repair_summary_json.is_some());
        assert!((applied.model.length_x_mm - 120.0).abs() < 0.05);
        assert!((applied.model.width_y_mm - 120.0).abs() < 0.05);
        assert!((applied.model.height_z_mm - 240.0).abs() < 0.05);
        assert!(applied.downstream_invalidated.had_pose);
        assert!(applied.downstream_invalidated.had_layer_plan);
        assert!(applied.downstream_invalidated.requires_redo);
        // Original file bytes completely unchanged!
        assert_eq!(fs::read(&orig_model.stored_path).unwrap(), orig_bytes);
        // Stale scan layer plan was cleared!
        let has_layers_after_apply = database
            .with_conn(|conn| task_has_scan_layer_plan_conn(conn, created.task.id))
            .unwrap();
        assert!(!has_layers_after_apply);

        // 4. Medium-risk b): Deleting original model while repaired child exists MUST be blocked!
        let del_err = database
            .with_conn(|conn| delete_scan_model_conn(conn, orig_model.id))
            .expect_err("deleting original model with repaired child must be forbidden");
        assert!(
            del_err.contains("已修复子版本") && del_err.contains("禁止删除"),
            "unexpected delete guard error: {del_err}"
        );

        // 5. Downstream on confirmed repaired model: slice (note: repaired model has NO pose yet!)
        let plan = sidecar
            .generate_scan_model_layer_plan(json!({
                "file_path": applied.model.stored_path,
                "scale_factor": applied.model.unit_scale_factor,
                "pose_rotation_deg": [0.0, 0.0, 0.0],
                "sheet_thickness_mm": 30.0,
                "default_offset_mm": 5.0,
                "tolerance_mm": 0.5,
            }))
            .expect("slice repaired model");
        assert_eq!(plan["layer_count"].as_i64(), Some(8));
        let max_layer_w = plan["layers"]
            .as_array()
            .unwrap()
            .iter()
            .map(|l| l["bbox_mm"]["width_mm"].as_f64().unwrap())
            .fold(0.0_f64, f64::max);
        assert!((max_layer_w - 130.0).abs() < 2.5, "max_layer_w={max_layer_w}");

        // Save scan layer plan ONLY (no pose on repaired model) to test accurate revert message (Medium-risk c)
        let repaired_layer_json = json!({
            "artifact_height_mm": 240.0,
            "sheet_thickness_mm": 30.0,
            "plan": { "slice_source": "scan_slice", "layer_count": 8, "layers": [] }
        })
        .to_string();
        database
            .save_scan_layer_design(created.project.id, &repaired_layer_json, Some(5.0))
            .expect("save scan layer design on repaired model");

        // 6. Undo / revert repair -> restores untouched original model & ONLY mentions layer invalidation!
        let reverted = revert_scan_model_repair_core(applied.model.id, &database, &sidecar)
            .expect("revert repair");
        assert_eq!(reverted.model.id, orig_model.id);
        assert!(!reverted.model.is_repaired);
        assert!(reverted.model.is_active);
        assert!(!reverted.downstream_invalidated.had_pose);
        assert!(reverted.downstream_invalidated.had_layer_plan);
        assert!(reverted.downstream_invalidated.message.contains("分层"));
        assert!(
            !reverted.downstream_invalidated.message.contains("摆正"),
            "revert message should only mention layers when pose was not set: {}",
            reverted.downstream_invalidated.message
        );
        assert_eq!(fs::read(&reverted.model.stored_path).unwrap(), orig_bytes);

        // 7. Medium-risk b) continued: once repaired child is deleted, original CAN be deleted cleanly
        let _ = database
            .with_conn(|conn| delete_scan_model_conn(conn, applied.model.id))
            .expect("deleting repaired child should succeed");
        let _ = database
            .with_conn(|conn| delete_scan_model_conn(conn, orig_model.id))
            .expect("deleting original after child removal should succeed");

        // 8. Medium-risk d): OrphanFileGuard cleans up files on error/drop unless committed
        let orphan_file = scan_paths.scan_models_dir.join("orphan_test_repaired.stl");
        fs::write(&orphan_file, b"partial").unwrap();
        {
            let _guard = OrphanFileGuard::new(orphan_file.clone());
            // dropped without commit()
        }
        assert!(!orphan_file.exists(), "uncommitted orphan file must be cleaned up on drop");

        sidecar.shutdown();
        let _ = fs::remove_dir_all(&root);
    }
}
