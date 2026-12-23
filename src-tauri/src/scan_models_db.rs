//! SQLite persistence for imported 3D scan models per packaging task and watch-folder settings.
//! All bounding box dimensions are stored strictly in millimetres (mm).

use crate::db::{get_setting_conn, set_setting_conn};
use crate::tasks_db::insert_audit_log_conn;
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::json;

pub const SETTING_SCAN_WATCH_ENABLED: &str = "scan_watch.enabled";
pub const SETTING_SCAN_WATCH_DIR: &str = "scan_watch.dir";
pub const DEFAULT_SCANNER_MODEL: &str = "POP 4";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskScanModel {
    pub id: i64,
    pub task_id: i64,
    pub version_no: i64,
    pub is_active: bool,
    pub source_filename: String,
    pub source_path: String,
    pub stored_path: String,
    pub file_format: String,
    pub file_size_bytes: i64,
    pub scanner_model: String,
    pub vertex_count: i64,
    pub face_count: i64,
    pub unit_scale_factor: f64,
    pub unit_note: String,
    pub raw_length_x_mm: f64,
    pub raw_width_y_mm: f64,
    pub raw_height_z_mm: f64,
    pub length_x_mm: f64,
    pub width_y_mm: f64,
    pub height_z_mm: f64,
    pub bbox_min_x_mm: f64,
    pub bbox_min_y_mm: f64,
    pub bbox_min_z_mm: f64,
    pub bbox_max_x_mm: f64,
    pub bbox_max_y_mm: f64,
    pub bbox_max_z_mm: f64,
    pub is_demo: bool,
    pub imported_at: String,
    pub updated_at: String,
    // Non-destructive pose stored as XYZ rotation (degrees); original file is never rewritten.
    pub pose_rotation_x_deg: f64,
    pub pose_rotation_y_deg: f64,
    pub pose_rotation_z_deg: f64,
    /// "none" (raw import orientation) | "auto" (confirmed auto suggestion) | "manual"
    pub pose_source: String,
    pub upright_length_mm: Option<f64>,
    pub upright_width_mm: Option<f64>,
    pub upright_height_mm: Option<f64>,
    pub pose_confirmed_at: Option<String>,
    // Non-destructive mesh repair metadata (migration 0020)
    pub is_repaired: bool,
    pub parent_model_id: Option<i64>,
    pub repair_summary_json: Option<String>,
    pub repaired_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MatchingScanModelSummary {
    pub id: i64,
    pub task_id: i64,
    pub task_code: String,
    pub artifact_name: String,
    pub version_no: i64,
    pub source_filename: String,
    pub imported_at: String,
}

#[derive(Debug, Clone)]
pub struct NewTaskScanModelRecord {
    pub task_id: i64,
    pub source_filename: String,
    pub source_path: String,
    pub stored_path: String,
    pub file_format: String,
    pub file_size_bytes: i64,
    pub scanner_model: String,
    pub vertex_count: i64,
    pub face_count: i64,
    pub unit_scale_factor: f64,
    pub unit_note: String,
    pub raw_length_x_mm: f64,
    pub raw_width_y_mm: f64,
    pub raw_height_z_mm: f64,
    pub length_x_mm: f64,
    pub width_y_mm: f64,
    pub height_z_mm: f64,
    pub bbox_min_x_mm: f64,
    pub bbox_min_y_mm: f64,
    pub bbox_min_z_mm: f64,
    pub bbox_max_x_mm: f64,
    pub bbox_max_y_mm: f64,
    pub bbox_max_z_mm: f64,
    pub is_demo: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PersistedScanWatchSettings {
    pub enabled: bool,
    pub watch_dir: String,
}


trait ScanModelActorExt {
    fn assignee_or_empty(&self, conn: &Connection) -> Result<String, String>;
}

impl ScanModelActorExt for TaskScanModel {
    fn assignee_or_empty(&self, conn: &Connection) -> Result<String, String> {
        let assignee: Option<String> = conn
            .query_row(
                "SELECT assignee FROM packaging_tasks WHERE id = ?1",
                params![self.task_id],
                |row| row.get(0),
            )
            .optional()
            .map_err(|err| format!("查询任务负责人失败：{err}"))?;
        Ok(assignee.unwrap_or_default())
    }
}

const SCAN_MODEL_COLUMNS: &str = "id, task_id, version_no, is_active, source_filename, source_path, \
    stored_path, file_format, file_size_bytes, scanner_model, vertex_count, face_count, \
    unit_scale_factor, unit_note, raw_length_x_mm, raw_width_y_mm, raw_height_z_mm, \
    length_x_mm, width_y_mm, height_z_mm, bbox_min_x_mm, bbox_min_y_mm, bbox_min_z_mm, \
    bbox_max_x_mm, bbox_max_y_mm, bbox_max_z_mm, is_demo, imported_at, updated_at, \
    pose_rotation_x_deg, pose_rotation_y_deg, pose_rotation_z_deg, pose_source, \
    upright_length_mm, upright_width_mm, upright_height_mm, pose_confirmed_at, \
    is_repaired, parent_model_id, repair_summary_json, repaired_at";

fn row_to_scan_model(row: &Row<'_>) -> rusqlite::Result<TaskScanModel> {
    Ok(TaskScanModel {
        id: row.get(0)?,
        task_id: row.get(1)?,
        version_no: row.get(2)?,
        is_active: row.get::<_, i64>(3)? != 0,
        source_filename: row.get(4)?,
        source_path: row.get(5)?,
        stored_path: row.get(6)?,
        file_format: row.get(7)?,
        file_size_bytes: row.get(8)?,
        scanner_model: row.get(9)?,
        vertex_count: row.get(10)?,
        face_count: row.get(11)?,
        unit_scale_factor: row.get(12)?,
        unit_note: row.get(13)?,
        raw_length_x_mm: row.get(14)?,
        raw_width_y_mm: row.get(15)?,
        raw_height_z_mm: row.get(16)?,
        length_x_mm: row.get(17)?,
        width_y_mm: row.get(18)?,
        height_z_mm: row.get(19)?,
        bbox_min_x_mm: row.get(20)?,
        bbox_min_y_mm: row.get(21)?,
        bbox_min_z_mm: row.get(22)?,
        bbox_max_x_mm: row.get(23)?,
        bbox_max_y_mm: row.get(24)?,
        bbox_max_z_mm: row.get(25)?,
        is_demo: row.get::<_, i64>(26)? != 0,
        imported_at: row.get(27)?,
        updated_at: row.get(28)?,
        pose_rotation_x_deg: row.get(29)?,
        pose_rotation_y_deg: row.get(30)?,
        pose_rotation_z_deg: row.get(31)?,
        pose_source: row.get(32)?,
        upright_length_mm: row.get(33)?,
        upright_width_mm: row.get(34)?,
        upright_height_mm: row.get(35)?,
        pose_confirmed_at: row.get(36)?,
        is_repaired: row.get::<_, i64>(37)? != 0,
        parent_model_id: row.get(38)?,
        repair_summary_json: row.get(39)?,
        repaired_at: row.get(40)?,
    })
}

pub fn load_scan_watch_settings_conn(
    conn: &Connection,
) -> Result<PersistedScanWatchSettings, String> {
    let enabled = get_setting_conn(conn, SETTING_SCAN_WATCH_ENABLED)?
        .map(|v| matches!(v.trim().to_ascii_lowercase().as_str(), "1" | "true" | "yes"))
        .unwrap_or(false);
    let watch_dir = get_setting_conn(conn, SETTING_SCAN_WATCH_DIR)?
        .map(|s| s.trim().to_string())
        .unwrap_or_default();
    Ok(PersistedScanWatchSettings { enabled, watch_dir })
}

pub fn save_scan_watch_settings_conn(
    conn: &Connection,
    enabled: bool,
    watch_dir: &str,
) -> Result<PersistedScanWatchSettings, String> {
    let trimmed = watch_dir.trim();
    set_setting_conn(
        conn,
        SETTING_SCAN_WATCH_ENABLED,
        if enabled { "true" } else { "false" },
    )?;
    set_setting_conn(conn, SETTING_SCAN_WATCH_DIR, trimmed)?;
    Ok(PersistedScanWatchSettings {
        enabled,
        watch_dir: trimmed.to_string(),
    })
}

pub fn list_task_scan_models_conn(
    conn: &Connection,
    task_id: i64,
) -> Result<Vec<TaskScanModel>, String> {
    let sql = format!(
        "SELECT {SCAN_MODEL_COLUMNS} FROM task_scan_models
         WHERE task_id = ?1
         ORDER BY is_active DESC, version_no DESC, id DESC"
    );
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("查询任务三维模型列表失败：{err}"))?;
    let rows = stmt
        .query_map(params![task_id], row_to_scan_model)
        .map_err(|err| format!("读取任务三维模型记录失败：{err}"))?;

    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("解析任务三维模型记录失败：{err}"))?);
    }
    Ok(out)
}

pub fn get_scan_model_conn(conn: &Connection, model_id: i64) -> Result<TaskScanModel, String> {
    let sql = format!("SELECT {SCAN_MODEL_COLUMNS} FROM task_scan_models WHERE id = ?1");
    conn.query_row(&sql, params![model_id], row_to_scan_model)
        .optional()
        .map_err(|err| format!("查询三维模型失败：{err}"))?
        .ok_or_else(|| format!("未找到编号为 {model_id} 的三维扫描模型"))
}

pub fn find_scan_models_by_filename_conn(
    conn: &Connection,
    filename: &str,
) -> Result<Vec<MatchingScanModelSummary>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT m.id, m.task_id, t.task_code, t.artifact_name, m.version_no, m.source_filename, m.imported_at
             FROM task_scan_models m
             JOIN packaging_tasks t ON t.id = m.task_id
             WHERE LOWER(m.source_filename) = LOWER(?1)
             ORDER BY m.is_active DESC, m.imported_at DESC, m.id DESC",
        )
        .map_err(|err| format!("按文件名查询三维模型失败：{err}"))?;
    let rows = stmt
        .query_map(params![filename], |row| {
            Ok(MatchingScanModelSummary {
                id: row.get(0)?,
                task_id: row.get(1)?,
                task_code: row.get(2)?,
                artifact_name: row.get(3)?,
                version_no: row.get(4)?,
                source_filename: row.get(5)?,
                imported_at: row.get(6)?,
            })
        })
        .map_err(|err| format!("读取同名三维模型列表失败：{err}"))?;

    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("解析同名三维模型失败：{err}"))?);
    }
    Ok(out)
}

pub fn get_task_dims_mm_conn(
    conn: &Connection,
    task_id: i64,
) -> Result<(Option<f64>, Option<f64>, Option<f64>, bool), String> {
    conn.query_row(
        "SELECT length_mm, width_mm, height_mm, is_locked FROM packaging_tasks WHERE id = ?1",
        params![task_id],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get::<_, i64>(3)? != 0)),
    )
    .optional()
    .map_err(|err| format!("查询任务尺寸失败：{err}"))?
    .ok_or_else(|| format!("未找到任务 ID={task_id}"))
}

/// Insert a new scan model version or overwrite an existing same-name model on the same task.
/// Returns `(saved_model, replaced_old_stored_path)`.
pub fn save_task_scan_model_conn(
    conn: &mut Connection,
    record: &NewTaskScanModelRecord,
    conflict_mode: &str,
) -> Result<(TaskScanModel, Option<String>), String> {
    let (_, _, _, is_locked) = get_task_dims_mm_conn(conn, record.task_id)?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能覆盖或导入新的三维扫描模型；请先「新建版本」后再导入。".to_string());
    }

    let scanner = if record.scanner_model.trim().is_empty() {
        DEFAULT_SCANNER_MODEL.to_string()
    } else {
        record.scanner_model.trim().to_string()
    };

    let tx = conn
        .transaction()
        .map_err(|err| format!("开启三维模型事务失败：{err}"))?;

    // Check whether the task already has a model with the same source_filename
    let existing_same_name: Option<(i64, i64, String)> = tx
        .query_row(
            "SELECT id, version_no, stored_path FROM task_scan_models
             WHERE task_id = ?1 AND LOWER(source_filename) = LOWER(?2)
             ORDER BY is_active DESC, version_no DESC, id DESC
             LIMIT 1",
            params![record.task_id, record.source_filename],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )
        .optional()
        .map_err(|err| format!("检查同名三维模型失败：{err}"))?;

    let mut replaced_old_path: Option<String> = None;
    let saved_id: i64;
    let saved_version: i64;
    let action_code: &str;

    if conflict_mode == "overwrite" {
        if let Some((existing_id, existing_ver, old_path)) = existing_same_name {
            tx.execute(
                "UPDATE task_scan_models SET is_active = 0 WHERE task_id = ?1",
                params![record.task_id],
            )
            .map_err(|err| format!("重置激活模型标记失败：{err}"))?;

            tx.execute(
                "UPDATE task_scan_models
                 SET is_active = 1,
                     source_filename = ?1,
                     source_path = ?2,
                     stored_path = ?3,
                     file_format = ?4,
                     file_size_bytes = ?5,
                     scanner_model = ?6,
                     vertex_count = ?7,
                     face_count = ?8,
                     unit_scale_factor = ?9,
                     unit_note = ?10,
                     raw_length_x_mm = ?11,
                     raw_width_y_mm = ?12,
                     raw_height_z_mm = ?13,
                     length_x_mm = ?14,
                     width_y_mm = ?15,
                     height_z_mm = ?16,
                     bbox_min_x_mm = ?17,
                     bbox_min_y_mm = ?18,
                     bbox_min_z_mm = ?19,
                     bbox_max_x_mm = ?20,
                     bbox_max_y_mm = ?21,
                     bbox_max_z_mm = ?22,
                     is_demo = ?23,
                     pose_rotation_x_deg = 0.0,
                     pose_rotation_y_deg = 0.0,
                     pose_rotation_z_deg = 0.0,
                     pose_source = 'none',
                     upright_length_mm = NULL,
                     upright_width_mm = NULL,
                     upright_height_mm = NULL,
                     pose_confirmed_at = NULL,
                     imported_at = datetime('now'),
                     updated_at = datetime('now')
                 WHERE id = ?24",
                params![
                    record.source_filename,
                    record.source_path,
                    record.stored_path,
                    record.file_format,
                    record.file_size_bytes,
                    scanner,
                    record.vertex_count,
                    record.face_count,
                    record.unit_scale_factor,
                    record.unit_note,
                    record.raw_length_x_mm,
                    record.raw_width_y_mm,
                    record.raw_height_z_mm,
                    record.length_x_mm,
                    record.width_y_mm,
                    record.height_z_mm,
                    record.bbox_min_x_mm,
                    record.bbox_min_y_mm,
                    record.bbox_min_z_mm,
                    record.bbox_max_x_mm,
                    record.bbox_max_y_mm,
                    record.bbox_max_z_mm,
                    if record.is_demo { 1 } else { 0 },
                    existing_id,
                ],
            )
            .map_err(|err| format!("覆盖更新三维模型失败：{err}"))?;

            if old_path != record.stored_path {
                replaced_old_path = Some(old_path);
            }
            saved_id = existing_id;
            saved_version = existing_ver;
            action_code = "scan_model_overwritten";
        } else {
            // No existing same-name model -> insert as next version
            let next_ver: i64 = tx
                .query_row(
                    "SELECT COALESCE(MAX(version_no), 0) + 1 FROM task_scan_models WHERE task_id = ?1",
                    params![record.task_id],
                    |row| row.get(0),
                )
                .map_err(|err| format!("计算模型版本号失败：{err}"))?;

            tx.execute(
                "UPDATE task_scan_models SET is_active = 0 WHERE task_id = ?1",
                params![record.task_id],
            )
            .map_err(|err| format!("重置激活模型标记失败：{err}"))?;

            tx.execute(
                "INSERT INTO task_scan_models (
                    task_id, version_no, is_active, source_filename, source_path, stored_path,
                    file_format, file_size_bytes, scanner_model, vertex_count, face_count,
                    unit_scale_factor, unit_note, raw_length_x_mm, raw_width_y_mm, raw_height_z_mm,
                    length_x_mm, width_y_mm, height_z_mm, bbox_min_x_mm, bbox_min_y_mm, bbox_min_z_mm,
                    bbox_max_x_mm, bbox_max_y_mm, bbox_max_z_mm, is_demo
                 ) VALUES (
                    ?1, ?2, 1, ?3, ?4, ?5,
                    ?6, ?7, ?8, ?9, ?10,
                    ?11, ?12, ?13, ?14, ?15,
                    ?16, ?17, ?18, ?19, ?20, ?21,
                    ?22, ?23, ?24, ?25
                 )",
                params![
                    record.task_id,
                    next_ver,
                    record.source_filename,
                    record.source_path,
                    record.stored_path,
                    record.file_format,
                    record.file_size_bytes,
                    scanner,
                    record.vertex_count,
                    record.face_count,
                    record.unit_scale_factor,
                    record.unit_note,
                    record.raw_length_x_mm,
                    record.raw_width_y_mm,
                    record.raw_height_z_mm,
                    record.length_x_mm,
                    record.width_y_mm,
                    record.height_z_mm,
                    record.bbox_min_x_mm,
                    record.bbox_min_y_mm,
                    record.bbox_min_z_mm,
                    record.bbox_max_x_mm,
                    record.bbox_max_y_mm,
                    record.bbox_max_z_mm,
                    if record.is_demo { 1 } else { 0 },
                ],
            )
            .map_err(|err| format!("保存三维模型失败：{err}"))?;

            saved_id = tx.last_insert_rowid();
            saved_version = next_ver;
            action_code = "scan_model_imported";
        }
    } else {
        // Default / "new_version": append as next version and mark active
        let next_ver: i64 = tx
            .query_row(
                "SELECT COALESCE(MAX(version_no), 0) + 1 FROM task_scan_models WHERE task_id = ?1",
                params![record.task_id],
                |row| row.get(0),
            )
            .map_err(|err| format!("计算模型版本号失败：{err}"))?;

        tx.execute(
            "UPDATE task_scan_models SET is_active = 0 WHERE task_id = ?1",
            params![record.task_id],
        )
        .map_err(|err| format!("重置激活模型标记失败：{err}"))?;

        tx.execute(
            "INSERT INTO task_scan_models (
                task_id, version_no, is_active, source_filename, source_path, stored_path,
                file_format, file_size_bytes, scanner_model, vertex_count, face_count,
                unit_scale_factor, unit_note, raw_length_x_mm, raw_width_y_mm, raw_height_z_mm,
                length_x_mm, width_y_mm, height_z_mm, bbox_min_x_mm, bbox_min_y_mm, bbox_min_z_mm,
                bbox_max_x_mm, bbox_max_y_mm, bbox_max_z_mm, is_demo
             ) VALUES (
                ?1, ?2, 1, ?3, ?4, ?5,
                ?6, ?7, ?8, ?9, ?10,
                ?11, ?12, ?13, ?14, ?15,
                ?16, ?17, ?18, ?19, ?20, ?21,
                ?22, ?23, ?24, ?25
             )",
            params![
                record.task_id,
                next_ver,
                record.source_filename,
                record.source_path,
                record.stored_path,
                record.file_format,
                record.file_size_bytes,
                scanner,
                record.vertex_count,
                record.face_count,
                record.unit_scale_factor,
                record.unit_note,
                record.raw_length_x_mm,
                record.raw_width_y_mm,
                record.raw_height_z_mm,
                record.length_x_mm,
                record.width_y_mm,
                record.height_z_mm,
                record.bbox_min_x_mm,
                record.bbox_min_y_mm,
                record.bbox_min_z_mm,
                record.bbox_max_x_mm,
                record.bbox_max_y_mm,
                record.bbox_max_z_mm,
                if record.is_demo { 1 } else { 0 },
            ],
        )
        .map_err(|err| format!("保存三维模型失败：{err}"))?;

        saved_id = tx.last_insert_rowid();
        saved_version = next_ver;
        action_code = "scan_model_imported";
    }

    let audit_details = json!({
        "model_id": saved_id,
        "version_no": saved_version,
        "source_filename": record.source_filename,
        "scanner_model": scanner,
        "vertex_count": record.vertex_count,
        "face_count": record.face_count,
        "unit_scale_factor": record.unit_scale_factor,
        "length_x_mm": record.length_x_mm,
        "width_y_mm": record.width_y_mm,
        "height_z_mm": record.height_z_mm,
    })
    .to_string();

    insert_audit_log_conn(
        &tx,
        record.task_id,
        action_code,
        "",
        "",
        "",
        &format!(
            "导入三维扫描模型 {} (v{}, {}, {:.1}×{:.1}×{:.1} mm)",
            record.source_filename,
            saved_version,
            scanner,
            record.length_x_mm,
            record.width_y_mm,
            record.height_z_mm
        ),
        Some(&audit_details),
    )?;

    tx.commit()
        .map_err(|err| format!("提交三维模型事务失败：{err}"))?;

    let saved = get_scan_model_conn(conn, saved_id)?;
    Ok((saved, replaced_old_path))
}

pub fn set_active_scan_model_conn(
    conn: &mut Connection,
    task_id: i64,
    model_id: i64,
) -> Result<TaskScanModel, String> {
    let target = get_scan_model_conn(conn, model_id)?;
    if target.task_id != task_id {
        return Err("指定三维模型不属于当前任务。".to_string());
    }
    let tx = conn
        .transaction()
        .map_err(|err| format!("开启切换模型事务失败：{err}"))?;
    tx.execute(
        "UPDATE task_scan_models SET is_active = 0 WHERE task_id = ?1",
        params![task_id],
    )
    .map_err(|err| format!("更新模型激活态失败：{err}"))?;
    tx.execute(
        "UPDATE task_scan_models SET is_active = 1, updated_at = datetime('now') WHERE id = ?1",
        params![model_id],
    )
    .map_err(|err| format!("激活指定三维模型失败：{err}"))?;
    tx.commit()
        .map_err(|err| format!("提交切换模型事务失败：{err}"))?;
    get_scan_model_conn(conn, model_id)
}

pub fn delete_scan_model_conn(conn: &mut Connection, model_id: i64) -> Result<String, String> {
    let existing = get_scan_model_conn(conn, model_id)?;
    let (_, _, _, is_locked) = get_task_dims_mm_conn(conn, existing.task_id)?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能删除已存档的三维扫描模型。".to_string());
    }

    let repaired_children: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM task_scan_models WHERE parent_model_id = ?1 AND is_repaired = 1",
            params![model_id],
            |row| row.get(0),
        )
        .map_err(|err| format!("检查修复版子版本失败：{err}"))?;
    if repaired_children > 0 {
        return Err(format!(
            "该原始模型存在 {repaired_children} 个已修复子版本，为保证可撤销恢复原始版，禁止删除原始模型；请先撤销或删除对应的修复版后再试。"
        ));
    }

    let tx = conn
        .transaction()
        .map_err(|err| format!("开启删除模型事务失败：{err}"))?;
    tx.execute("DELETE FROM task_scan_models WHERE id = ?1", params![model_id])
        .map_err(|err| format!("删除三维模型记录失败：{err}"))?;

    if existing.is_active {
        let fallback_id: Option<i64> = tx
            .query_row(
                "SELECT id FROM task_scan_models WHERE task_id = ?1 ORDER BY version_no DESC, id DESC LIMIT 1",
                params![existing.task_id],
                |row| row.get(0),
            )
            .optional()
            .map_err(|err| format!("查找备选模型版本失败：{err}"))?;
        if let Some(fid) = fallback_id {
            tx.execute(
                "UPDATE task_scan_models SET is_active = 1 WHERE id = ?1",
                params![fid],
            )
            .map_err(|err| format!("更新备选激活模型失败：{err}"))?;
        }
    }

    tx.commit()
        .map_err(|err| format!("提交删除模型事务失败：{err}"))?;
    Ok(existing.stored_path)
}


/// Persist a confirmed pose rotation (non-destructive; never modifies scan files).
/// ``source`` must be "auto" or "manual".
pub fn save_scan_model_pose_conn(
    conn: &mut Connection,
    model_id: i64,
    rotation_x_deg: f64,
    rotation_y_deg: f64,
    rotation_z_deg: f64,
    source: &str,
    upright_length_mm: f64,
    upright_width_mm: f64,
    upright_height_mm: f64,
    actor: &str,
) -> Result<TaskScanModel, String> {
    let source_norm = source.trim().to_ascii_lowercase();
    if source_norm != "auto" && source_norm != "manual" {
        return Err(format!("不支持的姿态来源：{source}（仅支持 auto / manual）"));
    }
    for (val, label) in [
        (rotation_x_deg, "X 轴角度"),
        (rotation_y_deg, "Y 轴角度"),
        (rotation_z_deg, "Z 轴角度"),
    ] {
        if !val.is_finite() || val.abs() > 3600.0 {
            return Err(format!("{label}必须为 ±3600° 以内的有限数值"));
        }
    }
    for (val, label) in [
        (upright_length_mm, "摆正后长 (X)"),
        (upright_width_mm, "摆正后宽 (Y)"),
        (upright_height_mm, "摆正后高 (Z)"),
    ] {
        if !val.is_finite() || val <= 0.0 {
            return Err(format!("{label}必须为大于 0 的毫米数值"));
        }
    }
    let existing = get_scan_model_conn(conn, model_id)?;
    let (_, _, _, is_locked) = get_task_dims_mm_conn(conn, existing.task_id)?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能修改扫描模型姿态；请先「新建版本」。".to_string());
    }
    let effective_actor = if actor.trim().is_empty() {
        existing.assignee_or_empty(conn)?
    } else {
        actor.trim().to_string()
    };
    let tx = conn
        .transaction()
        .map_err(|err| format!("开启扫描模型姿态事务失败：{err}"))?;
    tx.execute(
        "UPDATE task_scan_models
         SET pose_rotation_x_deg = ?1,
             pose_rotation_y_deg = ?2,
             pose_rotation_z_deg = ?3,
             pose_source = ?4,
             upright_length_mm = ?5,
             upright_width_mm = ?6,
             upright_height_mm = ?7,
             pose_confirmed_at = datetime('now'),
             updated_at = datetime('now')
         WHERE id = ?8",
        params![
            rotation_x_deg,
            rotation_y_deg,
            rotation_z_deg,
            source_norm,
            upright_length_mm,
            upright_width_mm,
            upright_height_mm,
            model_id,
        ],
    )
    .map_err(|err| format!("保存扫描模型姿态失败：{err}"))?;

    let details = json!({
        "model_id": model_id,
        "pose_source": source_norm,
        "pose_rotation_deg": [rotation_x_deg, rotation_y_deg, rotation_z_deg],
        "upright_length_mm": upright_length_mm,
        "upright_width_mm": upright_width_mm,
        "upright_height_mm": upright_height_mm,
    })
    .to_string();
    insert_audit_log_conn(
        &tx,
        existing.task_id,
        "scan_pose_saved",
        &effective_actor,
        "",
        "",
        &format!(
            "确认扫描模型 {} v{} 摆正姿态（{}，X {:.1}° / Y {:.1}° / Z {:.1}°，摆正后 {:.1}×{:.1}×{:.1} mm）",
            existing.source_filename,
            existing.version_no,
            if source_norm == "auto" { "自动建议" } else { "手动微调" },
            rotation_x_deg,
            rotation_y_deg,
            rotation_z_deg,
            upright_length_mm,
            upright_width_mm,
            upright_height_mm,
        ),
        Some(&details),
    )?;
    tx.commit()
        .map_err(|err| format!("提交扫描模型姿态事务失败：{err}"))?;
    get_scan_model_conn(conn, model_id)
}

/// Reset stored pose back to original raw import orientation. Returns (old_model, new_model).
pub fn reset_scan_model_pose_conn(
    conn: &mut Connection,
    model_id: i64,
    actor: &str,
) -> Result<(TaskScanModel, TaskScanModel), String> {
    let existing = get_scan_model_conn(conn, model_id)?;
    let (_, _, _, is_locked) = get_task_dims_mm_conn(conn, existing.task_id)?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能重置扫描模型姿态；请先「新建版本」。".to_string());
    }
    let effective_actor = if actor.trim().is_empty() {
        existing.assignee_or_empty(conn)?
    } else {
        actor.trim().to_string()
    };
    let tx = conn
        .transaction()
        .map_err(|err| format!("开启重置姿态事务失败：{err}"))?;
    tx.execute(
        "UPDATE task_scan_models
         SET pose_rotation_x_deg = 0.0,
             pose_rotation_y_deg = 0.0,
             pose_rotation_z_deg = 0.0,
             pose_source = 'none',
             upright_length_mm = NULL,
             upright_width_mm = NULL,
             upright_height_mm = NULL,
             pose_confirmed_at = NULL,
             updated_at = datetime('now')
         WHERE id = ?1",
        params![model_id],
    )
    .map_err(|err| format!("重置扫描模型姿态失败：{err}"))?;

    let details = json!({
        "model_id": model_id,
        "previous_pose_source": existing.pose_source,
        "previous_pose_rotation_deg": [
            existing.pose_rotation_x_deg,
            existing.pose_rotation_y_deg,
            existing.pose_rotation_z_deg,
        ],
        "previous_upright_mm": [
            existing.upright_length_mm,
            existing.upright_width_mm,
            existing.upright_height_mm,
        ],
    })
    .to_string();
    insert_audit_log_conn(
        &tx,
        existing.task_id,
        "scan_pose_reset",
        &effective_actor,
        "",
        "",
        &format!(
            "重置扫描模型 {} v{} 姿态，恢复原始导入方向",
            existing.source_filename, existing.version_no
        ),
        Some(&details),
    )?;
    tx.commit()
        .map_err(|err| format!("提交重置姿态事务失败：{err}"))?;
    let updated = get_scan_model_conn(conn, model_id)?;
    Ok((existing, updated))
}

/// Backfill explicit upright/restored dimensions to the packaging task and record audit log.
pub fn backfill_task_dims_conn(
    conn: &mut Connection,
    task_id: i64,
    model_id: i64,
    length_mm: f64,
    width_mm: f64,
    height_mm: f64,
    actor: &str,
    reason_label: &str,
) -> Result<crate::tasks_db::TaskDetail, String> {
    for (val, label) in [
        (length_mm, "回填长 (X)"),
        (width_mm, "回填宽 (Y)"),
        (height_mm, "回填高 (Z)"),
    ] {
        if !val.is_finite() || val <= 0.0 {
            return Err(format!("{label}必须为大于 0 的毫米数值"));
        }
    }
    let model = get_scan_model_conn(conn, model_id)?;
    if model.task_id != task_id {
        return Err("指定三维模型不属于当前任务。".to_string());
    }
    let existing = crate::tasks_db::get_task_conn(conn, task_id)?;
    if existing.is_locked {
        return Err(format!(
            "任务 {} (v{}) 已定稿锁定，不能回填尺寸；请先新建版本。",
            existing.task_code, existing.version_no
        ));
    }
    let input = crate::tasks_db::TaskInput {
        artifact_name: existing.artifact_name.clone(),
        task_code: existing.task_code.clone(),
        artifact_type: existing.artifact_type.clone(),
        length_mm: Some(length_mm),
        width_mm: Some(width_mm),
        height_mm: Some(height_mm),
        weight_g: existing.weight_g,
        packaging_level: existing.packaging_level.clone(),
        status: existing.status.clone(),
        assignee: existing.assignee.clone(),
        notes: existing.notes.clone(),
        orientation_notes: existing.orientation_notes.clone(),
        orientation_decided_by: existing.orientation_decided_by.clone(),
        material_id: existing.material_id,
        equipment_id: existing.equipment_id,
    };
    let _ = crate::tasks_db::update_task_conn(conn, task_id, &input)?;

    let effective_actor = if actor.trim().is_empty() {
        existing.assignee.as_str()
    } else {
        actor.trim()
    };
    let details = json!({
        "model_id": model_id,
        "source_filename": model.source_filename,
        "length_mm": length_mm,
        "width_mm": width_mm,
        "height_mm": height_mm,
        "previous_length_mm": existing.length_mm,
        "previous_width_mm": existing.width_mm,
        "previous_height_mm": existing.height_mm,
    })
    .to_string();
    insert_audit_log_conn(
        conn,
        task_id,
        "scan_dims_backfilled",
        effective_actor,
        "",
        "",
        &format!(
            "{}：{}（长 {:.1} × 宽 {:.1} × 高 {:.1} mm）",
            reason_label, model.source_filename, length_mm, width_mm, height_mm
        ),
        Some(&details),
    )?;
    crate::tasks_db::get_task_detail_conn(conn, task_id)
}

/// Check whether the packaging task currently has a scan-derived layer design saved
/// (never matches photo-mode layer designs).
pub fn task_has_scan_layer_plan_conn(conn: &Connection, task_id: i64) -> Result<bool, String> {
    let raw: Option<String> = conn
        .query_row(
            "SELECT p.layer_design_json
             FROM packaging_tasks t
             JOIN capture_projects p ON p.id = t.capture_project_id
             WHERE t.id = ?1",
            params![task_id],
            |row| row.get(0),
        )
        .optional()
        .map_err(|err| format!("查询任务扫描分层状态失败：{err}"))?
        .flatten();
    let Some(json_str) = raw else {
        return Ok(false);
    };
    let Ok(val) = serde_json::from_str::<serde_json::Value>(&json_str) else {
        return Ok(false);
    };
    Ok(val
        .get("plan")
        .and_then(|p| p.get("slice_source"))
        .and_then(|s| s.as_str())
        == Some("scan_slice"))
}

/// Clear stale scan-derived layer & nesting designs when a repaired model is applied or reverted.
/// Strictly touches ONLY scan_slice designs; photo-mode designs are never altered.
pub fn clear_scan_layer_design_if_scan_slice_conn(
    conn: &Connection,
    task_id: i64,
) -> Result<bool, String> {
    if !task_has_scan_layer_plan_conn(conn, task_id)? {
        return Ok(false);
    }
    let project_id: Option<i64> = conn
        .query_row(
            "SELECT capture_project_id FROM packaging_tasks WHERE id = ?1",
            params![task_id],
            |row| row.get(0),
        )
        .optional()
        .map_err(|err| format!("查询任务关联取型项目失败：{err}"))?
        .flatten();
    if let Some(pid) = project_id {
        conn.execute(
            "UPDATE capture_projects
             SET layer_design_json = NULL,
                 nesting_design_json = NULL,
                 updated_at = datetime('now')
             WHERE id = ?1",
            params![pid],
        )
        .map_err(|err| format!("清理失效的扫描分层设计失败：{err}"))?;
        return Ok(true);
    }
    Ok(false)
}

#[derive(Debug, Clone)]
pub struct NewRepairedScanModelRecord {
    pub parent_model_id: i64,
    pub task_id: i64,
    pub source_filename: String,
    pub source_path: String,
    pub stored_path: String,
    pub file_size_bytes: i64,
    pub scanner_model: String,
    pub vertex_count: i64,
    pub face_count: i64,
    pub length_x_mm: f64,
    pub width_y_mm: f64,
    pub height_z_mm: f64,
    pub bbox_min_x_mm: f64,
    pub bbox_min_y_mm: f64,
    pub bbox_min_z_mm: f64,
    pub bbox_max_x_mm: f64,
    pub bbox_max_y_mm: f64,
    pub bbox_max_z_mm: f64,
    pub is_demo: bool,
    pub repair_summary_json: String,
    pub audit_summary_text: String,
}

/// Persist a confirmed repaired scan model as a new active version linked to its untouched parent.
/// Invalidates any existing scan_slice layer plan and returns (saved_model, invalidated_layer_plan).
pub fn save_repaired_scan_model_conn(
    conn: &mut Connection,
    record: &NewRepairedScanModelRecord,
) -> Result<(TaskScanModel, bool), String> {
    let (_, _, _, is_locked) = get_task_dims_mm_conn(conn, record.task_id)?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能应用网格修复；请先「新建版本」后再修复。".to_string());
    }

    let parent = get_scan_model_conn(conn, record.parent_model_id)?;
    if parent.task_id != record.task_id {
        return Err("原始扫描模型不属于当前任务，无法保存修复版本。".to_string());
    }

    let actor = parent.assignee_or_empty(conn)?;
    let tx = conn
        .transaction()
        .map_err(|err| format!("开启修复模型事务失败：{err}"))?;

    let next_ver: i64 = tx
        .query_row(
            "SELECT COALESCE(MAX(version_no), 0) + 1 FROM task_scan_models WHERE task_id = ?1",
            params![record.task_id],
            |row| row.get(0),
        )
        .map_err(|err| format!("计算修复模型版本号失败：{err}"))?;

    tx.execute(
        "UPDATE task_scan_models SET is_active = 0 WHERE task_id = ?1",
        params![record.task_id],
    )
    .map_err(|err| format!("重置激活模型标记失败：{err}"))?;

    tx.execute(
        "INSERT INTO task_scan_models (
            task_id, version_no, is_active, source_filename, source_path, stored_path,
            file_format, file_size_bytes, scanner_model, vertex_count, face_count,
            unit_scale_factor, unit_note, raw_length_x_mm, raw_width_y_mm, raw_height_z_mm,
            length_x_mm, width_y_mm, height_z_mm, bbox_min_x_mm, bbox_min_y_mm, bbox_min_z_mm,
            bbox_max_x_mm, bbox_max_y_mm, bbox_max_z_mm, is_demo,
            pose_rotation_x_deg, pose_rotation_y_deg, pose_rotation_z_deg, pose_source,
            upright_length_mm, upright_width_mm, upright_height_mm, pose_confirmed_at,
            is_repaired, parent_model_id, repair_summary_json, repaired_at
         ) VALUES (
            ?1, ?2, 1, ?3, ?4, ?5,
            'stl', ?6, ?7, ?8, ?9,
            1.0, 'mm (修复版)', ?10, ?11, ?12,
            ?13, ?14, ?15, ?16, ?17, ?18,
            ?19, ?20, ?21, ?22,
            0.0, 0.0, 0.0, 'none',
            NULL, NULL, NULL, NULL,
            1, ?23, ?24, datetime('now')
         )",
        params![
            record.task_id,
            next_ver,
            record.source_filename,
            record.source_path,
            record.stored_path,
            record.file_size_bytes,
            record.scanner_model,
            record.vertex_count,
            record.face_count,
            record.length_x_mm,
            record.width_y_mm,
            record.height_z_mm,
            record.length_x_mm,
            record.width_y_mm,
            record.height_z_mm,
            record.bbox_min_x_mm,
            record.bbox_min_y_mm,
            record.bbox_min_z_mm,
            record.bbox_max_x_mm,
            record.bbox_max_y_mm,
            record.bbox_max_z_mm,
            if record.is_demo { 1 } else { 0 },
            record.parent_model_id,
            record.repair_summary_json,
        ],
    )
    .map_err(|err| format!("保存修复版三维模型失败：{err}"))?;

    let saved_id = tx.last_insert_rowid();
    let invalidated_layer_plan = clear_scan_layer_design_if_scan_slice_conn(&tx, record.task_id)?;

    insert_audit_log_conn(
        &tx,
        record.task_id,
        "scan_model_repaired",
        &actor,
        "",
        "",
        &record.audit_summary_text,
        Some(&record.repair_summary_json),
    )?;

    tx.commit()
        .map_err(|err| format!("提交修复模型事务失败：{err}"))?;

    let saved = get_scan_model_conn(conn, saved_id)?;
    Ok((saved, invalidated_layer_plan))
}

/// Revert an active repaired model back to its untouched original parent model record.
/// Returns (restored_original_model, invalidated_layer_plan).
pub fn revert_scan_model_repair_conn(
    conn: &mut Connection,
    repaired_model_id: i64,
) -> Result<(TaskScanModel, bool), String> {
    let repaired = get_scan_model_conn(conn, repaired_model_id)?;
    if !repaired.is_repaired {
        return Err("当前模型已经是原始版本，无需撤销修复。".to_string());
    }
    let parent_id = repaired
        .parent_model_id
        .ok_or_else(|| "未找到该修复版对应的原始模型记录，无法撤销恢复。".to_string())?;
    let (_, _, _, is_locked) = get_task_dims_mm_conn(conn, repaired.task_id)?;
    if is_locked {
        return Err("当前任务已定稿锁定，不能撤销网格修复；请先「新建版本」。".to_string());
    }

    let parent = get_scan_model_conn(conn, parent_id)?;
    if parent.task_id != repaired.task_id {
        return Err("原始模型不属于当前任务，无法恢复。".to_string());
    }

    let actor = repaired.assignee_or_empty(conn)?;
    let tx = conn
        .transaction()
        .map_err(|err| format!("开启撤销修复事务失败：{err}"))?;

    tx.execute(
        "UPDATE task_scan_models SET is_active = 0 WHERE task_id = ?1",
        params![repaired.task_id],
    )
    .map_err(|err| format!("重置激活模型标记失败：{err}"))?;

    tx.execute(
        "UPDATE task_scan_models SET is_active = 1, updated_at = datetime('now') WHERE id = ?1",
        params![parent_id],
    )
    .map_err(|err| format!("恢复原始模型激活状态失败：{err}"))?;

    let invalidated_layer_plan =
        clear_scan_layer_design_if_scan_slice_conn(&tx, repaired.task_id)?;

    let details = json!({
        "reverted_from_model_id": repaired.id,
        "reverted_from_version_no": repaired.version_no,
        "restored_model_id": parent.id,
        "restored_version_no": parent.version_no,
        "invalidated_layer_plan": invalidated_layer_plan,
    })
    .to_string();

    insert_audit_log_conn(
        &tx,
        repaired.task_id,
        "scan_model_repair_reverted",
        &actor,
        "",
        "",
        &format!(
            "撤销修复版 {} (v{})，恢复原始模型 {} (v{})",
            repaired.source_filename, repaired.version_no, parent.source_filename, parent.version_no
        ),
        Some(&details),
    )?;

    tx.commit()
        .map_err(|err| format!("提交撤销修复事务失败：{err}"))?;

    let restored = get_scan_model_conn(conn, parent_id)?;
    Ok((restored, invalidated_layer_plan))
}
