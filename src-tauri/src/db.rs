use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

pub struct Migration {
    pub version: i64,
    pub name: &'static str,
    pub sql: &'static str,
}

const MIGRATIONS: &[Migration] = &[
    Migration {
        version: 1,
        name: "0001_init",
        sql: include_str!("../migrations/0001_init.sql"),
    },
    Migration {
        version: 2,
        name: "0002_capture_projects",
        sql: include_str!("../migrations/0002_capture_projects.sql"),
    },
    Migration {
        version: 3,
        name: "0003_manual_contour_nodes",
        sql: include_str!("../migrations/0003_manual_contour_nodes.sql"),
    },
    Migration {
        version: 4,
        name: "0004_display_toggles",
        sql: include_str!("../migrations/0004_display_toggles.sql"),
    },
];

#[derive(Debug, Clone, Serialize)]
pub struct DatabaseStatus {
    pub db_path: String,
    pub sqlite_version: String,
    pub schema_version: i64,
    pub applied_migrations: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CaptureProject {
    pub id: i64,
    pub name: String,
    pub photo_path: Option<String>,
    pub photo_filename: Option<String>,
    pub photo_width_px: Option<i64>,
    pub photo_height_px: Option<i64>,
    pub calibration_p1_x_px: Option<f64>,
    pub calibration_p1_y_px: Option<f64>,
    pub calibration_p2_x_px: Option<f64>,
    pub calibration_p2_y_px: Option<f64>,
    pub calibration_length_mm: Option<f64>,
    pub px_per_mm: Option<f64>,
    pub threshold_value: i64,
    pub foreground_mode: String,
    pub offset_mm: f64,
    pub tolerance_mm: f64,
    pub contour_result_json: Option<String>,
    pub manual_control_points_json: Option<String>,
    pub show_base_contour: bool,
    pub show_offset_contour: bool,
    pub show_bbox: bool,
    pub edit_nodes_mode: bool,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SaveCaptureProjectInput {
    pub id: i64,
    pub name: String,
    pub calibration_p1_x_px: Option<f64>,
    pub calibration_p1_y_px: Option<f64>,
    pub calibration_p2_x_px: Option<f64>,
    pub calibration_p2_y_px: Option<f64>,
    pub calibration_length_mm: Option<f64>,
    pub px_per_mm: Option<f64>,
    pub threshold_value: i64,
    pub foreground_mode: String,
    pub offset_mm: f64,
    pub tolerance_mm: f64,
    pub contour_result_json: Option<String>,
    pub manual_control_points_json: Option<String>,
    pub show_base_contour: bool,
    pub show_offset_contour: bool,
    pub show_bbox: bool,
    pub edit_nodes_mode: bool,
}

const CAPTURE_PROJECT_COLUMNS: &str = "id, name, photo_path, photo_filename, photo_width_px, photo_height_px, \
    calibration_p1_x_px, calibration_p1_y_px, calibration_p2_x_px, calibration_p2_y_px, \
    calibration_length_mm, px_per_mm, threshold_value, foreground_mode, \
    offset_mm, tolerance_mm, contour_result_json, manual_control_points_json, \
    show_base_contour, show_offset_contour, show_bbox, edit_nodes_mode, created_at, updated_at";

fn row_to_capture_project(row: &Row<'_>) -> rusqlite::Result<CaptureProject> {
    Ok(CaptureProject {
        id: row.get(0)?,
        name: row.get(1)?,
        photo_path: row.get(2)?,
        photo_filename: row.get(3)?,
        photo_width_px: row.get(4)?,
        photo_height_px: row.get(5)?,
        calibration_p1_x_px: row.get(6)?,
        calibration_p1_y_px: row.get(7)?,
        calibration_p2_x_px: row.get(8)?,
        calibration_p2_y_px: row.get(9)?,
        calibration_length_mm: row.get(10)?,
        px_per_mm: row.get(11)?,
        threshold_value: row.get(12)?,
        foreground_mode: row.get(13)?,
        offset_mm: row.get(14)?,
        tolerance_mm: row.get(15)?,
        contour_result_json: row.get(16)?,
        manual_control_points_json: row.get(17)?,
        show_base_contour: row.get::<_, i64>(18)? != 0,
        show_offset_contour: row.get::<_, i64>(19)? != 0,
        show_bbox: row.get::<_, i64>(20)? != 0,
        edit_nodes_mode: row.get::<_, i64>(21)? != 0,
        created_at: row.get(22)?,
        updated_at: row.get(23)?,
    })
}

pub struct DatabaseState {
    db_path: PathBuf,
    conn: Mutex<Connection>,
}

impl DatabaseState {
    pub fn open_and_migrate(db_path: PathBuf) -> Result<Self, String> {
        if let Some(parent) = db_path.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)
                    .map_err(|err| format!("failed to create database directory: {err}"))?;
            }
        }

        let mut conn = Connection::open(&db_path).map_err(|err| {
            format!(
                "failed to open SQLite database at {}: {err}",
                db_path.display()
            )
        })?;

        configure_connection(&conn)?;
        run_migrations(&mut conn)?;

        Ok(Self {
            db_path,
            conn: Mutex::new(conn),
        })
    }

    pub fn status(&self) -> Result<DatabaseStatus, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        query_status(&conn, &self.db_path)
    }

    pub fn list_capture_projects(&self) -> Result<Vec<CaptureProject>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        list_capture_projects_conn(&conn)
    }

    pub fn create_capture_project(&self, name: &str) -> Result<CaptureProject, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        create_capture_project_conn(&conn, name)
    }

    pub fn get_capture_project(&self, id: i64) -> Result<CaptureProject, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        get_capture_project_conn(&conn, id)
    }

    pub fn update_capture_project_photo(
        &self,
        id: i64,
        photo_path: &str,
        photo_filename: &str,
        photo_width_px: i64,
        photo_height_px: i64,
        suggested_threshold: i64,
    ) -> Result<CaptureProject, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        update_capture_project_photo_conn(
            &conn,
            id,
            photo_path,
            photo_filename,
            photo_width_px,
            photo_height_px,
            suggested_threshold,
        )
    }

    pub fn save_capture_project(
        &self,
        input: &SaveCaptureProjectInput,
    ) -> Result<CaptureProject, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        save_capture_project_conn(&conn, input)
    }

    pub fn delete_capture_project(&self, id: i64) -> Result<Option<String>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        delete_capture_project_conn(&conn, id)
    }
}

fn list_capture_projects_conn(conn: &Connection) -> Result<Vec<CaptureProject>, String> {
    let sql = format!(
        "SELECT {CAPTURE_PROJECT_COLUMNS} FROM capture_projects ORDER BY updated_at DESC, id DESC"
    );
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare project list query: {err}"))?;
    let rows = stmt
        .query_map([], row_to_capture_project)
        .map_err(|err| format!("failed to query capture projects: {err}"))?;

    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read project row: {err}"))?);
    }
    Ok(out)
}

fn get_capture_project_conn(conn: &Connection, id: i64) -> Result<CaptureProject, String> {
    let sql = format!("SELECT {CAPTURE_PROJECT_COLUMNS} FROM capture_projects WHERE id = ?1");
    conn.query_row(&sql, params![id], row_to_capture_project)
        .optional()
        .map_err(|err| format!("failed to query capture project {id}: {err}"))?
        .ok_or_else(|| format!("capture project {id} not found"))
}

fn create_capture_project_conn(conn: &Connection, name: &str) -> Result<CaptureProject, String> {
    let trimmed = name.trim();
    let final_name = if trimmed.is_empty() {
        "未命名取型项目"
    } else {
        trimmed
    };

    conn.execute(
        "INSERT INTO capture_projects (name) VALUES (?1)",
        params![final_name],
    )
    .map_err(|err| format!("failed to create capture project: {err}"))?;
    let id = conn.last_insert_rowid();
    get_capture_project_conn(conn, id)
}

fn update_capture_project_photo_conn(
    conn: &Connection,
    id: i64,
    photo_path: &str,
    photo_filename: &str,
    photo_width_px: i64,
    photo_height_px: i64,
    suggested_threshold: i64,
) -> Result<CaptureProject, String> {
    let clamped_threshold = suggested_threshold.clamp(0, 255);
    let updated = conn
        .execute(
            "UPDATE capture_projects
             SET photo_path = ?1,
                 photo_filename = ?2,
                 photo_width_px = ?3,
                 photo_height_px = ?4,
                 calibration_p1_x_px = NULL,
                 calibration_p1_y_px = NULL,
                 calibration_p2_x_px = NULL,
                 calibration_p2_y_px = NULL,
                 px_per_mm = NULL,
                 threshold_value = ?5,
                 foreground_mode = 'auto',
                 contour_result_json = NULL,
                 manual_control_points_json = NULL,
                 updated_at = datetime('now')
             WHERE id = ?6",
            params![
                photo_path,
                photo_filename,
                photo_width_px,
                photo_height_px,
                clamped_threshold,
                id
            ],
        )
        .map_err(|err| format!("failed to update capture project photo: {err}"))?;

    if updated == 0 {
        return Err(format!("capture project {id} not found"));
    }
    get_capture_project_conn(conn, id)
}

fn save_capture_project_conn(
    conn: &Connection,
    input: &SaveCaptureProjectInput,
) -> Result<CaptureProject, String> {
    let name = input.name.trim();
    let final_name = if name.is_empty() {
        "未命名取型项目"
    } else {
        name
    };
    let clamped_threshold = input.threshold_value.clamp(0, 255);
    let mode = match input.foreground_mode.as_str() {
        "dark" | "light" | "auto" => input.foreground_mode.as_str(),
        _ => "auto",
    };
    let offset_mm = if input.offset_mm.is_finite() && input.offset_mm >= 0.0 {
        input.offset_mm
    } else {
        0.0
    };
    let tolerance_mm = if input.tolerance_mm.is_finite() && input.tolerance_mm > 0.0 {
        input.tolerance_mm
    } else {
        0.5
    };

    let updated = conn
        .execute(
            "UPDATE capture_projects
             SET name = ?1,
                 calibration_p1_x_px = ?2,
                 calibration_p1_y_px = ?3,
                 calibration_p2_x_px = ?4,
                 calibration_p2_y_px = ?5,
                 calibration_length_mm = ?6,
                 px_per_mm = ?7,
                 threshold_value = ?8,
                 foreground_mode = ?9,
                 offset_mm = ?10,
                 tolerance_mm = ?11,
                 contour_result_json = ?12,
                 manual_control_points_json = ?13,
                 show_base_contour = ?14,
                 show_offset_contour = ?15,
                 show_bbox = ?16,
                 edit_nodes_mode = ?17,
                 updated_at = datetime('now')
             WHERE id = ?18",
            params![
                final_name,
                input.calibration_p1_x_px,
                input.calibration_p1_y_px,
                input.calibration_p2_x_px,
                input.calibration_p2_y_px,
                input.calibration_length_mm,
                input.px_per_mm,
                clamped_threshold,
                mode,
                offset_mm,
                tolerance_mm,
                input.contour_result_json,
                input.manual_control_points_json,
                if input.show_base_contour { 1i64 } else { 0i64 },
                if input.show_offset_contour { 1i64 } else { 0i64 },
                if input.show_bbox { 1i64 } else { 0i64 },
                if input.edit_nodes_mode { 1i64 } else { 0i64 },
                input.id
            ],
        )
        .map_err(|err| format!("failed to save capture project: {err}"))?;

    if updated == 0 {
        return Err(format!("capture project {} not found", input.id));
    }
    get_capture_project_conn(conn, input.id)
}

fn delete_capture_project_conn(conn: &Connection, id: i64) -> Result<Option<String>, String> {
    let existing = get_capture_project_conn(conn, id)?;
    conn.execute("DELETE FROM capture_projects WHERE id = ?1", params![id])
        .map_err(|err| format!("failed to delete capture project {id}: {err}"))?;
    Ok(existing.photo_path)
}

fn configure_connection(conn: &Connection) -> Result<(), String> {
    conn.execute_batch(
        "PRAGMA journal_mode = WAL;
         PRAGMA foreign_keys = ON;",
    )
    .map_err(|err| format!("failed to configure SQLite pragmas: {err}"))
}

pub fn run_migrations(conn: &mut Connection) -> Result<i64, String> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS schema_migrations (
             version INTEGER PRIMARY KEY,
             name TEXT NOT NULL,
             applied_at TEXT NOT NULL DEFAULT (datetime('now'))
         );",
    )
    .map_err(|err| format!("failed to create schema_migrations table: {err}"))?;

    let mut current_version: i64 = conn
        .query_row(
            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations",
            [],
            |row| row.get(0),
        )
        .map_err(|err| format!("failed to read current schema version: {err}"))?;

    for migration in MIGRATIONS {
        if migration.version <= current_version {
            continue;
        }

        let tx = conn
            .transaction()
            .map_err(|err| format!("failed to begin migration transaction: {err}"))?;

        tx.execute_batch(migration.sql).map_err(|err| {
            format!(
                "failed to execute migration {} ({}): {err}",
                migration.version, migration.name
            )
        })?;

        tx.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?1, ?2)",
            params![migration.version, migration.name],
        )
        .map_err(|err| {
            format!(
                "failed to record migration {} ({}): {err}",
                migration.version, migration.name
            )
        })?;

        tx.commit().map_err(|err| {
            format!(
                "failed to commit migration {} ({}): {err}",
                migration.version, migration.name
            )
        })?;

        current_version = migration.version;
    }

    Ok(current_version)
}

fn query_status(conn: &Connection, db_path: &Path) -> Result<DatabaseStatus, String> {
    let sqlite_version: String = conn
        .query_row("SELECT sqlite_version()", [], |row| row.get(0))
        .map_err(|err| format!("failed to query sqlite_version: {err}"))?;

    let schema_version: i64 = conn
        .query_row(
            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations",
            [],
            |row| row.get(0),
        )
        .map_err(|err| format!("failed to query schema_version: {err}"))?;

    let applied_migrations: i64 = conn
        .query_row("SELECT COUNT(*) FROM schema_migrations", [], |row| {
            row.get(0)
        })
        .map_err(|err| format!("failed to count applied migrations: {err}"))?;

    Ok(DatabaseStatus {
        db_path: db_path.display().to_string(),
        sqlite_version,
        schema_version,
        applied_migrations,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn migrations_apply_cleanly_and_idempotently() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        let v1 = run_migrations(&mut conn).expect("first migration run should succeed");
        assert_eq!(v1, 4);

        let v2 = run_migrations(&mut conn).expect("second migration run should be idempotent");
        assert_eq!(v2, 4);

        let status = query_status(&conn, Path::new(":memory:")).expect("status query should work");
        assert_eq!(status.schema_version, 4);
        assert_eq!(status.applied_migrations, 4);
        assert!(!status.sqlite_version.is_empty());
    }

    #[test]
    fn capture_project_crud_persists_all_parameters() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        run_migrations(&mut conn).expect("migrations should succeed");

        let created = create_capture_project_conn(&conn, "青铜鼎正射取型")
            .expect("create project should succeed");
        assert_eq!(created.name, "青铜鼎正射取型");
        assert_eq!(created.threshold_value, 128);
        assert_eq!(created.foreground_mode, "auto");
        assert!((created.offset_mm - 0.0).abs() < 1e-9);
        assert!((created.tolerance_mm - 0.5).abs() < 1e-9);
        assert!(created.show_base_contour);
        assert!(created.show_offset_contour);
        assert!(created.show_bbox);
        assert!(created.edit_nodes_mode);

        let with_photo = update_capture_project_photo_conn(
            &conn,
            created.id,
            "/tmp/sample.png",
            "sample.png",
            1600,
            1200,
            142,
        )
        .expect("update photo should succeed");
        assert_eq!(with_photo.photo_filename.as_deref(), Some("sample.png"));
        assert_eq!(with_photo.photo_width_px, Some(1600));
        assert_eq!(with_photo.threshold_value, 142);

        let saved = save_capture_project_conn(
            &conn,
            &SaveCaptureProjectInput {
                id: created.id,
                name: "青铜鼎正射取型-v2".to_string(),
                calibration_p1_x_px: Some(100.0),
                calibration_p1_y_px: Some(200.0),
                calibration_p2_x_px: Some(600.0),
                calibration_p2_y_px: Some(200.0),
                calibration_length_mm: Some(100.0),
                px_per_mm: Some(5.0),
                threshold_value: 155,
                foreground_mode: "dark".to_string(),
                offset_mm: 5.0,
                tolerance_mm: 0.3,
                contour_result_json: Some("{\"unit\":\"mm\"}".to_string()),
                manual_control_points_json: Some("[[10.0,10.0],[120.0,10.0],[110.0,70.0]]".to_string()),
                show_base_contour: false,
                show_offset_contour: true,
                show_bbox: false,
                edit_nodes_mode: false,
            },
        )
        .expect("save project should succeed");

        assert_eq!(saved.name, "青铜鼎正射取型-v2");
        assert_eq!(saved.px_per_mm, Some(5.0));
        assert_eq!(saved.calibration_length_mm, Some(100.0));
        assert_eq!(saved.threshold_value, 155);
        assert_eq!(saved.foreground_mode, "dark");
        assert!((saved.offset_mm - 5.0).abs() < 1e-9);
        assert!((saved.tolerance_mm - 0.3).abs() < 1e-9);
        assert_eq!(saved.contour_result_json.as_deref(), Some("{\"unit\":\"mm\"}"));
        assert_eq!(
            saved.manual_control_points_json.as_deref(),
            Some("[[10.0,10.0],[120.0,10.0],[110.0,70.0]]")
        );
        assert!(!saved.show_base_contour);
        assert!(saved.show_offset_contour);
        assert!(!saved.show_bbox);
        assert!(!saved.edit_nodes_mode);

        let all = list_capture_projects_conn(&conn).expect("list projects should succeed");
        assert_eq!(all.len(), 1);
        assert_eq!(all[0].id, created.id);

        let removed_path = delete_capture_project_conn(&conn, created.id)
            .expect("delete project should succeed");
        assert_eq!(removed_path.as_deref(), Some("/tmp/sample.png"));
        assert!(list_capture_projects_conn(&conn).unwrap().is_empty());
    }
}
