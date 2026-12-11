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
    Migration {
        version: 5,
        name: "0005_aruco_calibration",
        sql: include_str!("../migrations/0005_aruco_calibration.sql"),
    },
    Migration {
        version: 6,
        name: "0006_materials_and_layers",
        sql: include_str!("../migrations/0006_materials_and_layers.sql"),
    },
    Migration {
        version: 7,
        name: "0007_equipment_and_nesting",
        sql: include_str!("../migrations/0007_equipment_and_nesting.sql"),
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
    pub calibration_mode: String,
    pub board_preset: String,
    pub marker_center_dx_mm: f64,
    pub marker_center_dy_mm: f64,
    pub rectified_photo_path: Option<String>,
    pub rectified_width_px: Option<i64>,
    pub rectified_height_px: Option<i64>,
    pub calibration_params_json: Option<String>,
    pub layer_design_json: Option<String>,
    pub nesting_design_json: Option<String>,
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
    pub calibration_mode: String,
    pub board_preset: String,
    pub marker_center_dx_mm: f64,
    pub marker_center_dy_mm: f64,
    pub calibration_params_json: Option<String>,
    pub layer_design_json: Option<String>,
    #[serde(default)]
    pub nesting_design_json: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MaterialProfile {
    pub id: i64,
    pub name: String,
    pub material_type: String,
    pub grade: String,
    pub supplier: String,
    pub density_kg_m3: Option<f64>,
    pub thickness_specs_mm: Vec<f64>,
    pub ph_value: Option<f64>,
    pub test_report_no: String,
    pub test_report_valid_until: String,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct MaterialInput {
    pub name: String,
    pub material_type: String,
    pub grade: String,
    pub supplier: String,
    pub density_kg_m3: Option<f64>,
    pub thickness_specs_mm: Vec<f64>,
    pub ph_value: Option<f64>,
    pub test_report_no: String,
    pub test_report_valid_until: String,
    pub status: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct EquipmentProfile {
    pub id: i64,
    pub name: String,
    pub equipment_type: String,
    pub model: String,
    pub bed_length_mm: f64,
    pub bed_width_mm: f64,
    pub max_thickness_mm: f64,
    pub kerf_mm: f64,
    pub output_format: String,
    pub status: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct EquipmentInput {
    pub name: String,
    pub equipment_type: String,
    pub model: String,
    pub bed_length_mm: f64,
    pub bed_width_mm: f64,
    pub max_thickness_mm: f64,
    pub kerf_mm: f64,
    pub output_format: String,
    pub status: String,
}

const CAPTURE_PROJECT_COLUMNS: &str = "id, name, photo_path, photo_filename, photo_width_px, photo_height_px, \
    calibration_p1_x_px, calibration_p1_y_px, calibration_p2_x_px, calibration_p2_y_px, \
    calibration_length_mm, px_per_mm, threshold_value, foreground_mode, \
    offset_mm, tolerance_mm, contour_result_json, manual_control_points_json, \
    show_base_contour, show_offset_contour, show_bbox, edit_nodes_mode, \
    calibration_mode, board_preset, marker_center_dx_mm, marker_center_dy_mm, \
    rectified_photo_path, rectified_width_px, rectified_height_px, calibration_params_json, \
    layer_design_json, nesting_design_json, created_at, updated_at";

const MATERIAL_COLUMNS: &str = "id, name, material_type, grade, supplier, density_kg_m3, \
    thickness_specs_mm_json, ph_value, test_report_no, test_report_valid_until, \
    status, created_at, updated_at";

const EQUIPMENT_COLUMNS: &str = "id, name, equipment_type, model, bed_length_mm, bed_width_mm, \
    max_thickness_mm, kerf_mm, output_format, status, created_at, updated_at";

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
        calibration_mode: row.get(22)?,
        board_preset: row.get(23)?,
        marker_center_dx_mm: row.get(24)?,
        marker_center_dy_mm: row.get(25)?,
        rectified_photo_path: row.get(26)?,
        rectified_width_px: row.get(27)?,
        rectified_height_px: row.get(28)?,
        calibration_params_json: row.get(29)?,
        layer_design_json: row.get(30)?,
        nesting_design_json: row.get(31)?,
        created_at: row.get(32)?,
        updated_at: row.get(33)?,
    })
}

fn parse_thickness_specs_json(raw: &str) -> Vec<f64> {
    let parsed: Vec<f64> = serde_json::from_str(raw).unwrap_or_default();
    let mut cleaned: Vec<f64> = parsed
        .into_iter()
        .filter(|v| v.is_finite() && *v > 0.0)
        .map(|v| (v * 1000.0).round() / 1000.0)
        .collect();
    cleaned.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    cleaned.dedup_by(|a, b| (*a - *b).abs() < 1e-6);
    cleaned
}

fn row_to_material(row: &Row<'_>) -> rusqlite::Result<MaterialProfile> {
    let specs_raw: String = row.get(6)?;
    Ok(MaterialProfile {
        id: row.get(0)?,
        name: row.get(1)?,
        material_type: row.get(2)?,
        grade: row.get(3)?,
        supplier: row.get(4)?,
        density_kg_m3: row.get(5)?,
        thickness_specs_mm: parse_thickness_specs_json(&specs_raw),
        ph_value: row.get(7)?,
        test_report_no: row.get(8)?,
        test_report_valid_until: row.get(9)?,
        status: row.get(10)?,
        created_at: row.get(11)?,
        updated_at: row.get(12)?,
    })
}

fn row_to_equipment(row: &Row<'_>) -> rusqlite::Result<EquipmentProfile> {
    Ok(EquipmentProfile {
        id: row.get(0)?,
        name: row.get(1)?,
        equipment_type: row.get(2)?,
        model: row.get(3)?,
        bed_length_mm: row.get(4)?,
        bed_width_mm: row.get(5)?,
        max_thickness_mm: row.get(6)?,
        kerf_mm: row.get(7)?,
        output_format: row.get(8)?,
        status: row.get(9)?,
        created_at: row.get(10)?,
        updated_at: row.get(11)?,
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

    #[allow(clippy::too_many_arguments)]
    pub fn update_capture_project_auto_calibration(
        &self,
        id: i64,
        board_preset: &str,
        marker_center_dx_mm: f64,
        marker_center_dy_mm: f64,
        rectified_photo_path: Option<&str>,
        rectified_width_px: Option<i64>,
        rectified_height_px: Option<i64>,
        px_per_mm: Option<f64>,
        suggested_threshold: Option<i64>,
        calibration_params_json: Option<&str>,
        success: bool,
    ) -> Result<CaptureProject, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        update_capture_project_auto_calibration_conn(
            &conn,
            id,
            board_preset,
            marker_center_dx_mm,
            marker_center_dy_mm,
            rectified_photo_path,
            rectified_width_px,
            rectified_height_px,
            px_per_mm,
            suggested_threshold,
            calibration_params_json,
            success,
        )
    }

    pub fn delete_capture_project(
        &self,
        id: i64,
    ) -> Result<(Option<String>, Option<String>), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        delete_capture_project_conn(&conn, id)
    }

    pub fn list_materials(&self) -> Result<Vec<MaterialProfile>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        list_materials_conn(&conn)
    }

    pub fn create_material(&self, input: &MaterialInput) -> Result<MaterialProfile, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        create_material_conn(&conn, input)
    }

    pub fn update_material(
        &self,
        id: i64,
        input: &MaterialInput,
    ) -> Result<MaterialProfile, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        update_material_conn(&conn, id, input)
    }

    pub fn delete_material(&self, id: i64) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        delete_material_conn(&conn, id)
    }

    pub fn list_equipment(&self) -> Result<Vec<EquipmentProfile>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        list_equipment_conn(&conn)
    }

    pub fn create_equipment(&self, input: &EquipmentInput) -> Result<EquipmentProfile, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        create_equipment_conn(&conn, input)
    }

    pub fn update_equipment(
        &self,
        id: i64,
        input: &EquipmentInput,
    ) -> Result<EquipmentProfile, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        update_equipment_conn(&conn, id, input)
    }

    pub fn delete_equipment(&self, id: i64) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        delete_equipment_conn(&conn, id)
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
                 rectified_photo_path = NULL,
                 rectified_width_px = NULL,
                 rectified_height_px = NULL,
                 calibration_params_json = NULL,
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
    let calibration_mode = match input.calibration_mode.as_str() {
        "auto" | "manual" => input.calibration_mode.as_str(),
        _ => "auto",
    };
    let board_preset = match input.board_preset.as_str() {
        "A4" | "A3" | "custom" => input.board_preset.as_str(),
        _ => "A4",
    };
    let marker_center_dx_mm =
        if input.marker_center_dx_mm.is_finite() && input.marker_center_dx_mm > 0.0 {
            input.marker_center_dx_mm
        } else {
            240.0
        };
    let marker_center_dy_mm =
        if input.marker_center_dy_mm.is_finite() && input.marker_center_dy_mm > 0.0 {
            input.marker_center_dy_mm
        } else {
            150.0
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
                 calibration_mode = ?18,
                 board_preset = ?19,
                 marker_center_dx_mm = ?20,
                 marker_center_dy_mm = ?21,
                 calibration_params_json = ?22,
                 layer_design_json = ?23,
                 nesting_design_json = ?24,
                 updated_at = datetime('now')
             WHERE id = ?25",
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
                calibration_mode,
                board_preset,
                marker_center_dx_mm,
                marker_center_dy_mm,
                input.calibration_params_json,
                input.layer_design_json,
                input.nesting_design_json,
                input.id
            ],
        )
        .map_err(|err| format!("failed to save capture project: {err}"))?;

    if updated == 0 {
        return Err(format!("capture project {} not found", input.id));
    }
    get_capture_project_conn(conn, input.id)
}

#[allow(clippy::too_many_arguments)]
fn update_capture_project_auto_calibration_conn(
    conn: &Connection,
    id: i64,
    board_preset: &str,
    marker_center_dx_mm: f64,
    marker_center_dy_mm: f64,
    rectified_photo_path: Option<&str>,
    rectified_width_px: Option<i64>,
    rectified_height_px: Option<i64>,
    px_per_mm: Option<f64>,
    suggested_threshold: Option<i64>,
    calibration_params_json: Option<&str>,
    success: bool,
) -> Result<CaptureProject, String> {
    let preset = match board_preset {
        "A4" | "A3" | "custom" => board_preset,
        _ => "A4",
    };
    let dx_mm = if marker_center_dx_mm.is_finite() && marker_center_dx_mm > 0.0 {
        marker_center_dx_mm
    } else {
        240.0
    };
    let dy_mm = if marker_center_dy_mm.is_finite() && marker_center_dy_mm > 0.0 {
        marker_center_dy_mm
    } else {
        150.0
    };

    let updated = if success {
        let clamped_threshold = suggested_threshold.map(|t| t.clamp(0, 255));
        conn.execute(
            "UPDATE capture_projects
             SET calibration_mode = 'auto',
                 board_preset = ?1,
                 marker_center_dx_mm = ?2,
                 marker_center_dy_mm = ?3,
                 rectified_photo_path = ?4,
                 rectified_width_px = ?5,
                 rectified_height_px = ?6,
                 px_per_mm = ?7,
                 threshold_value = COALESCE(?8, threshold_value),
                 calibration_params_json = ?9,
                 contour_result_json = NULL,
                 manual_control_points_json = NULL,
                 updated_at = datetime('now')
             WHERE id = ?10",
            params![
                preset,
                dx_mm,
                dy_mm,
                rectified_photo_path,
                rectified_width_px,
                rectified_height_px,
                px_per_mm,
                clamped_threshold,
                calibration_params_json,
                id
            ],
        )
        .map_err(|err| format!("failed to update auto calibration: {err}"))?
    } else {
        conn.execute(
            "UPDATE capture_projects
             SET calibration_mode = 'auto',
                 board_preset = ?1,
                 marker_center_dx_mm = ?2,
                 marker_center_dy_mm = ?3,
                 rectified_photo_path = NULL,
                 rectified_width_px = NULL,
                 rectified_height_px = NULL,
                 px_per_mm = NULL,
                 calibration_params_json = ?4,
                 contour_result_json = NULL,
                 manual_control_points_json = NULL,
                 updated_at = datetime('now')
             WHERE id = ?5",
            params![preset, dx_mm, dy_mm, calibration_params_json, id],
        )
        .map_err(|err| format!("failed to record auto calibration failure: {err}"))?
    };

    if updated == 0 {
        return Err(format!("capture project {id} not found"));
    }
    get_capture_project_conn(conn, id)
}

fn delete_capture_project_conn(
    conn: &Connection,
    id: i64,
) -> Result<(Option<String>, Option<String>), String> {
    let existing = get_capture_project_conn(conn, id)?;
    conn.execute("DELETE FROM capture_projects WHERE id = ?1", params![id])
        .map_err(|err| format!("failed to delete capture project {id}: {err}"))?;
    Ok((existing.photo_path, existing.rectified_photo_path))
}

struct ValidatedMaterialInput {
    name: String,
    material_type: String,
    grade: String,
    supplier: String,
    density_kg_m3: Option<f64>,
    thickness_specs_mm_json: String,
    ph_value: Option<f64>,
    test_report_no: String,
    test_report_valid_until: String,
    status: String,
}

fn validate_material_input(input: &MaterialInput) -> Result<ValidatedMaterialInput, String> {
    let name = input.name.trim();
    if name.is_empty() {
        return Err("材料名称不能为空".to_string());
    }

    let material_type = match input.material_type.trim() {
        "surface" | "cushion" | "barrier" | "case" => input.material_type.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的材料类型：{other}（仅支持 surface/cushion/barrier/case）"
            ))
        }
    };

    let status = match input.status.trim() {
        "active" | "draft" | "retired" => input.status.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的材料状态：{other}（仅支持 active/draft/retired）"
            ))
        }
    };

    let density_kg_m3 = match input.density_kg_m3 {
        Some(v) => {
            if !v.is_finite() || v <= 0.0 {
                return Err("密度必须为大于 0 的数值（kg/m³）".to_string());
            }
            Some((v * 1000.0).round() / 1000.0)
        }
        None => None,
    };

    let ph_value = match input.ph_value {
        Some(v) => {
            if !v.is_finite() || !(0.0..=14.0).contains(&v) {
                return Err("pH 值必须在 0 到 14 之间".to_string());
            }
            Some((v * 100.0).round() / 100.0)
        }
        None => None,
    };

    let mut specs: Vec<f64> = Vec::new();
    for raw in &input.thickness_specs_mm {
        if !raw.is_finite() || *raw <= 0.0 {
            return Err("板厚规格必须全部为大于 0 的毫米（mm）数值".to_string());
        }
        specs.push((*raw * 1000.0).round() / 1000.0);
    }
    specs.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    specs.dedup_by(|a, b| (*a - *b).abs() < 1e-6);
    if specs.is_empty() {
        return Err("至少需要填写一个板厚规格（mm）".to_string());
    }

    let thickness_specs_mm_json = serde_json::to_string(&specs)
        .map_err(|err| format!("failed to serialize thickness specs: {err}"))?;

    Ok(ValidatedMaterialInput {
        name: name.to_string(),
        material_type,
        grade: input.grade.trim().to_string(),
        supplier: input.supplier.trim().to_string(),
        density_kg_m3,
        thickness_specs_mm_json,
        ph_value,
        test_report_no: input.test_report_no.trim().to_string(),
        test_report_valid_until: input.test_report_valid_until.trim().to_string(),
        status,
    })
}

fn list_materials_conn(conn: &Connection) -> Result<Vec<MaterialProfile>, String> {
    let sql = format!(
        "SELECT {MATERIAL_COLUMNS} FROM materials
         ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END,
                  updated_at DESC, id ASC"
    );
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare material list query: {err}"))?;
    let rows = stmt
        .query_map([], row_to_material)
        .map_err(|err| format!("failed to query materials: {err}"))?;

    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read material row: {err}"))?);
    }
    Ok(out)
}

fn get_material_conn(conn: &Connection, id: i64) -> Result<MaterialProfile, String> {
    let sql = format!("SELECT {MATERIAL_COLUMNS} FROM materials WHERE id = ?1");
    conn.query_row(&sql, params![id], row_to_material)
        .optional()
        .map_err(|err| format!("failed to query material {id}: {err}"))?
        .ok_or_else(|| format!("material {id} not found"))
}

fn create_material_conn(
    conn: &Connection,
    input: &MaterialInput,
) -> Result<MaterialProfile, String> {
    let v = validate_material_input(input)?;
    conn.execute(
        "INSERT INTO materials (
             name, material_type, grade, supplier, density_kg_m3,
             thickness_specs_mm_json, ph_value, test_report_no,
             test_report_valid_until, status
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10)",
        params![
            v.name,
            v.material_type,
            v.grade,
            v.supplier,
            v.density_kg_m3,
            v.thickness_specs_mm_json,
            v.ph_value,
            v.test_report_no,
            v.test_report_valid_until,
            v.status,
        ],
    )
    .map_err(|err| format!("failed to create material: {err}"))?;
    let id = conn.last_insert_rowid();
    get_material_conn(conn, id)
}

fn update_material_conn(
    conn: &Connection,
    id: i64,
    input: &MaterialInput,
) -> Result<MaterialProfile, String> {
    let v = validate_material_input(input)?;
    let updated = conn
        .execute(
            "UPDATE materials
             SET name = ?1,
                 material_type = ?2,
                 grade = ?3,
                 supplier = ?4,
                 density_kg_m3 = ?5,
                 thickness_specs_mm_json = ?6,
                 ph_value = ?7,
                 test_report_no = ?8,
                 test_report_valid_until = ?9,
                 status = ?10,
                 updated_at = datetime('now')
             WHERE id = ?11",
            params![
                v.name,
                v.material_type,
                v.grade,
                v.supplier,
                v.density_kg_m3,
                v.thickness_specs_mm_json,
                v.ph_value,
                v.test_report_no,
                v.test_report_valid_until,
                v.status,
                id,
            ],
        )
        .map_err(|err| format!("failed to update material {id}: {err}"))?;

    if updated == 0 {
        return Err(format!("material {id} not found"));
    }
    get_material_conn(conn, id)
}

fn delete_material_conn(conn: &Connection, id: i64) -> Result<(), String> {
    let deleted = conn
        .execute("DELETE FROM materials WHERE id = ?1", params![id])
        .map_err(|err| format!("failed to delete material {id}: {err}"))?;
    if deleted == 0 {
        return Err(format!("material {id} not found"));
    }
    Ok(())
}

struct ValidatedEquipmentInput {
    name: String,
    equipment_type: String,
    model: String,
    bed_length_mm: f64,
    bed_width_mm: f64,
    max_thickness_mm: f64,
    kerf_mm: f64,
    output_format: String,
    status: String,
}

fn validate_equipment_input(input: &EquipmentInput) -> Result<ValidatedEquipmentInput, String> {
    let name = input.name.trim();
    if name.is_empty() {
        return Err("设备名称不能为空".to_string());
    }

    let equipment_type = match input.equipment_type.trim() {
        "oscillating_knife" | "cnc_mill" | "laser" | "outsource" => {
            input.equipment_type.trim().to_string()
        }
        other => {
            return Err(format!(
                "不支持的设备类型：{other}（仅支持 oscillating_knife/cnc_mill/laser/outsource）"
            ))
        }
    };

    let status = match input.status.trim() {
        "active" | "draft" | "retired" => input.status.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的设备状态：{other}（仅支持 active/draft/retired）"
            ))
        }
    };

    if !input.bed_length_mm.is_finite() || input.bed_length_mm <= 0.0 {
        return Err("台面长度必须为大于 0 的毫米（mm）数值".to_string());
    }
    if !input.bed_width_mm.is_finite() || input.bed_width_mm <= 0.0 {
        return Err("台面宽度必须为大于 0 的毫米（mm）数值".to_string());
    }
    if !input.max_thickness_mm.is_finite() || input.max_thickness_mm <= 0.0 {
        return Err("最大切厚必须为大于 0 的毫米（mm）数值".to_string());
    }
    if !input.kerf_mm.is_finite() || input.kerf_mm < 0.0 {
        return Err("刀宽补偿必须为大于等于 0 的毫米（mm）数值".to_string());
    }

    let output_format = match input.output_format.trim() {
        "dxf" | "outsource_zip" | "none" => input.output_format.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的输出格式：{other}（仅支持 dxf/outsource_zip/none）"
            ))
        }
    };

    if equipment_type == "cnc_mill" && output_format != "none" {
        return Err(
            "数控铣设备当前仅建档案、不生成刀路，输出格式请设为「仅建档案（不生成刀路）」(none)"
                .to_string(),
        );
    }

    Ok(ValidatedEquipmentInput {
        name: name.to_string(),
        equipment_type,
        model: input.model.trim().to_string(),
        bed_length_mm: (input.bed_length_mm * 1000.0).round() / 1000.0,
        bed_width_mm: (input.bed_width_mm * 1000.0).round() / 1000.0,
        max_thickness_mm: (input.max_thickness_mm * 1000.0).round() / 1000.0,
        kerf_mm: (input.kerf_mm * 1000.0).round() / 1000.0,
        output_format,
        status,
    })
}

fn list_equipment_conn(conn: &Connection) -> Result<Vec<EquipmentProfile>, String> {
    let sql = format!(
        "SELECT {EQUIPMENT_COLUMNS} FROM equipment_profiles
         ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END,
                  updated_at DESC, id ASC"
    );
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare equipment list query: {err}"))?;
    let rows = stmt
        .query_map([], row_to_equipment)
        .map_err(|err| format!("failed to query equipment profiles: {err}"))?;

    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read equipment row: {err}"))?);
    }
    Ok(out)
}

fn get_equipment_conn(conn: &Connection, id: i64) -> Result<EquipmentProfile, String> {
    let sql = format!("SELECT {EQUIPMENT_COLUMNS} FROM equipment_profiles WHERE id = ?1");
    conn.query_row(&sql, params![id], row_to_equipment)
        .optional()
        .map_err(|err| format!("failed to query equipment {id}: {err}"))?
        .ok_or_else(|| format!("equipment {id} not found"))
}

fn create_equipment_conn(
    conn: &Connection,
    input: &EquipmentInput,
) -> Result<EquipmentProfile, String> {
    let v = validate_equipment_input(input)?;
    conn.execute(
        "INSERT INTO equipment_profiles (
             name, equipment_type, model, bed_length_mm, bed_width_mm,
             max_thickness_mm, kerf_mm, output_format, status
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
        params![
            v.name,
            v.equipment_type,
            v.model,
            v.bed_length_mm,
            v.bed_width_mm,
            v.max_thickness_mm,
            v.kerf_mm,
            v.output_format,
            v.status,
        ],
    )
    .map_err(|err| format!("failed to create equipment profile: {err}"))?;
    let id = conn.last_insert_rowid();
    get_equipment_conn(conn, id)
}

fn update_equipment_conn(
    conn: &Connection,
    id: i64,
    input: &EquipmentInput,
) -> Result<EquipmentProfile, String> {
    let v = validate_equipment_input(input)?;
    let updated = conn
        .execute(
            "UPDATE equipment_profiles
             SET name = ?1,
                 equipment_type = ?2,
                 model = ?3,
                 bed_length_mm = ?4,
                 bed_width_mm = ?5,
                 max_thickness_mm = ?6,
                 kerf_mm = ?7,
                 output_format = ?8,
                 status = ?9,
                 updated_at = datetime('now')
             WHERE id = ?10",
            params![
                v.name,
                v.equipment_type,
                v.model,
                v.bed_length_mm,
                v.bed_width_mm,
                v.max_thickness_mm,
                v.kerf_mm,
                v.output_format,
                v.status,
                id,
            ],
        )
        .map_err(|err| format!("failed to update equipment {id}: {err}"))?;

    if updated == 0 {
        return Err(format!("equipment {id} not found"));
    }
    get_equipment_conn(conn, id)
}

fn delete_equipment_conn(conn: &Connection, id: i64) -> Result<(), String> {
    let deleted = conn
        .execute("DELETE FROM equipment_profiles WHERE id = ?1", params![id])
        .map_err(|err| format!("failed to delete equipment {id}: {err}"))?;
    if deleted == 0 {
        return Err(format!("equipment {id} not found"));
    }
    Ok(())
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
        assert_eq!(v1, 7);

        let v2 = run_migrations(&mut conn).expect("second migration run should be idempotent");
        assert_eq!(v2, 7);

        let status = query_status(&conn, Path::new(":memory:")).expect("status query should work");
        assert_eq!(status.schema_version, 7);
        assert_eq!(status.applied_migrations, 7);
        assert!(!status.sqlite_version.is_empty());

        // Built-in placeholder EPE-DEFAULT must exist with draft status and 10/20/30/50mm specs.
        let materials = list_materials_conn(&conn).expect("list materials should succeed");
        let builtin = materials
            .iter()
            .find(|m| m.name == "EPE-DEFAULT")
            .expect("built-in EPE-DEFAULT material should be seeded");
        assert_eq!(builtin.material_type, "cushion");
        assert_eq!(builtin.status, "draft");
        assert_eq!(builtin.thickness_specs_mm, vec![10.0, 20.0, 30.0, 50.0]);

        // Built-in placeholder equipment profiles must be seeded: 振动刀-默认 (DXF) & 外协-默认 (outsource_zip).
        let equipment = list_equipment_conn(&conn).expect("list equipment should succeed");
        let knife = equipment
            .iter()
            .find(|e| e.name == "振动刀-默认")
            .expect("built-in 振动刀-默认 should be seeded");
        assert_eq!(knife.equipment_type, "oscillating_knife");
        assert_eq!(knife.output_format, "dxf");
        let outsource = equipment
            .iter()
            .find(|e| e.name == "外协-默认")
            .expect("built-in 外协-默认 should be seeded");
        assert_eq!(outsource.equipment_type, "outsource");
        assert_eq!(outsource.output_format, "outsource_zip");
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
        assert_eq!(created.calibration_mode, "auto");
        assert_eq!(created.board_preset, "A4");
        assert!((created.marker_center_dx_mm - 240.0).abs() < 1e-9);
        assert!((created.marker_center_dy_mm - 150.0).abs() < 1e-9);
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

        let auto_cal = update_capture_project_auto_calibration_conn(
            &conn,
            created.id,
            "A3",
            340.0,
            220.0,
            Some("/tmp/sample_rectified.png"),
            Some(1700),
            Some(1100),
            Some(5.0),
            Some(138),
            Some("{\"homography_matrix\":[[1,0,0],[0,1,0],[0,0,1]]}"),
            true,
        )
        .expect("auto calibration update should succeed");
        assert_eq!(auto_cal.calibration_mode, "auto");
        assert_eq!(auto_cal.board_preset, "A3");
        assert!((auto_cal.marker_center_dx_mm - 340.0).abs() < 1e-9);
        assert!((auto_cal.marker_center_dy_mm - 220.0).abs() < 1e-9);
        assert_eq!(
            auto_cal.rectified_photo_path.as_deref(),
            Some("/tmp/sample_rectified.png")
        );
        assert_eq!(auto_cal.rectified_width_px, Some(1700));
        assert_eq!(auto_cal.rectified_height_px, Some(1100));
        assert_eq!(auto_cal.px_per_mm, Some(5.0));
        assert_eq!(auto_cal.threshold_value, 138);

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
                calibration_mode: "manual".to_string(),
                board_preset: "custom".to_string(),
                marker_center_dx_mm: 210.5,
                marker_center_dy_mm: 132.5,
                calibration_params_json: Some("{\"quality\":{\"passed\":true}}".to_string()),
                layer_design_json: Some(
                    "{\"artifact_height_mm\":90,\"sheet_thickness_mm\":30,\"layer_count\":3}"
                        .to_string(),
                ),
                nesting_design_json: Some(
                    "{\"sheet_length_mm\":1200,\"sheet_width_mm\":1000}".to_string(),
                ),
            },
        )
        .expect("save project should succeed");

        assert_eq!(saved.name, "青铜鼎正射取型-v2");
        assert_eq!(
            saved.layer_design_json.as_deref(),
            Some("{\"artifact_height_mm\":90,\"sheet_thickness_mm\":30,\"layer_count\":3}")
        );
        assert_eq!(
            saved.nesting_design_json.as_deref(),
            Some("{\"sheet_length_mm\":1200,\"sheet_width_mm\":1000}")
        );
        assert_eq!(saved.calibration_mode, "manual");
        assert_eq!(saved.board_preset, "custom");
        assert!((saved.marker_center_dx_mm - 210.5).abs() < 1e-9);
        assert!((saved.marker_center_dy_mm - 132.5).abs() < 1e-9);
        assert_eq!(
            saved.calibration_params_json.as_deref(),
            Some("{\"quality\":{\"passed\":true}}")
        );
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

        let (removed_path, removed_rectified) = delete_capture_project_conn(&conn, created.id)
            .expect("delete project should succeed");
        assert_eq!(removed_path.as_deref(), Some("/tmp/sample.png"));
        assert_eq!(removed_rectified.as_deref(), Some("/tmp/sample_rectified.png"));
        assert!(list_capture_projects_conn(&conn).unwrap().is_empty());
    }

    #[test]
    fn migration_v4_to_v5_preserves_existing_manual_calibration_mode() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        conn.execute_batch(
            "CREATE TABLE IF NOT EXISTS schema_migrations (
                 version INTEGER PRIMARY KEY,
                 name TEXT NOT NULL,
                 applied_at TEXT NOT NULL DEFAULT (datetime('now'))
             );",
        )
        .unwrap();

        for migration in &MIGRATIONS[..4] {
            conn.execute_batch(migration.sql).unwrap();
            conn.execute(
                "INSERT INTO schema_migrations (version, name) VALUES (?1, ?2)",
                params![migration.version, migration.name],
            )
            .unwrap();
        }

        // Insert a pre-existing v4 manually calibrated project + an uncalibrated project.
        conn.execute(
            "INSERT INTO capture_projects (name, px_per_mm, calibration_length_mm) VALUES ('历史手动项目', 4.5, 100.0)",
            [],
        )
        .unwrap();
        conn.execute(
            "INSERT INTO capture_projects (name) VALUES ('未标定项目')",
            [],
        )
        .unwrap();

        let ver = run_migrations(&mut conn).expect("upgrade to v7 should succeed");
        assert_eq!(ver, 7);

        let projects = list_capture_projects_conn(&conn).expect("list should succeed");
        let manual_proj = projects
            .iter()
            .find(|p| p.name == "历史手动项目")
            .expect("manual project exists");
        let fresh_proj = projects
            .iter()
            .find(|p| p.name == "未标定项目")
            .expect("fresh project exists");

        assert_eq!(manual_proj.calibration_mode, "manual");
        assert_eq!(fresh_proj.calibration_mode, "auto");
        assert_eq!(fresh_proj.board_preset, "A4");
    }

    #[test]
    fn materials_crud_persists_all_fields_and_validates_inputs() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        run_migrations(&mut conn).expect("migrations should succeed");

        let created = create_material_conn(
            &conn,
            &MaterialInput {
                name: "无酸缓冲聚乙烯".to_string(),
                material_type: "cushion".to_string(),
                grade: "ETH-220".to_string(),
                supplier: "文保材料甲".to_string(),
                density_kg_m3: Some(35.5),
                thickness_specs_mm: vec![50.0, 20.0, 20.0, 30.0],
                ph_value: Some(7.1),
                test_report_no: "ODD-2026-008".to_string(),
                test_report_valid_until: "2028-12-31".to_string(),
                status: "active".to_string(),
            },
        )
        .expect("create material should succeed");

        assert_eq!(created.name, "无酸缓冲聚乙烯");
        assert_eq!(created.material_type, "cushion");
        assert_eq!(created.grade, "ETH-220");
        assert_eq!(created.supplier, "文保材料甲");
        assert_eq!(created.density_kg_m3, Some(35.5));
        assert_eq!(created.thickness_specs_mm, vec![20.0, 30.0, 50.0]);
        assert_eq!(created.ph_value, Some(7.1));
        assert_eq!(created.test_report_no, "ODD-2026-008");
        assert_eq!(created.test_report_valid_until, "2028-12-31");
        assert_eq!(created.status, "active");

        let updated = update_material_conn(
            &conn,
            created.id,
            &MaterialInput {
                name: "无酸阻隔膜".to_string(),
                material_type: "barrier".to_string(),
                grade: "EVOH-01".to_string(),
                supplier: "文保材料乙".to_string(),
                density_kg_m3: Some(1150.0),
                thickness_specs_mm: vec![1.0, 2.0],
                ph_value: Some(6.9),
                test_report_no: "PAT-2026-019".to_string(),
                test_report_valid_until: "2029-06-30".to_string(),
                status: "retired".to_string(),
            },
        )
        .expect("update material should succeed");

        assert_eq!(updated.material_type, "barrier");
        assert_eq!(updated.status, "retired");
        assert_eq!(updated.thickness_specs_mm, vec![1.0, 2.0]);

        // Invalid pH / empty specs must be rejected.
        assert!(create_material_conn(
            &conn,
            &MaterialInput {
                name: "无效材料".to_string(),
                material_type: "surface".to_string(),
                grade: "".to_string(),
                supplier: "".to_string(),
                density_kg_m3: None,
                thickness_specs_mm: vec![],
                ph_value: Some(7.0),
                test_report_no: "".to_string(),
                test_report_valid_until: "".to_string(),
                status: "draft".to_string(),
            }
        )
        .is_err());

        delete_material_conn(&conn, created.id).expect("delete material should succeed");
        let remaining = list_materials_conn(&conn).expect("list materials should succeed");
        assert_eq!(remaining.len(), 1);
        assert_eq!(remaining[0].name, "EPE-DEFAULT");
    }

    #[test]
    fn equipment_crud_persists_all_fields_and_enforces_cnc_constraint() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        run_migrations(&mut conn).expect("migrations should succeed");

        // CNC mill must reject toolpath/DXF output format (profile-only constraint).
        assert!(create_equipment_conn(
            &conn,
            &EquipmentInput {
                name: "三轴精雕机".to_string(),
                equipment_type: "cnc_mill".to_string(),
                model: "CNC-1325".to_string(),
                bed_length_mm: 2500.0,
                bed_width_mm: 1300.0,
                max_thickness_mm: 80.0,
                kerf_mm: 3.0,
                output_format: "dxf".to_string(),
                status: "active".to_string(),
            }
        )
        .is_err());

        let created = create_equipment_conn(
            &conn,
            &EquipmentInput {
                name: "三轴数控铣".to_string(),
                equipment_type: "cnc_mill".to_string(),
                model: "CNC-1325".to_string(),
                bed_length_mm: 2500.0,
                bed_width_mm: 1300.0,
                max_thickness_mm: 80.0,
                kerf_mm: 3.0,
                output_format: "none".to_string(),
                status: "active".to_string(),
            },
        )
        .expect("create CNC mill profile should succeed with output_format=none");
        assert_eq!(created.name, "三轴数控铣");
        assert_eq!(created.equipment_type, "cnc_mill");
        assert_eq!(created.output_format, "none");
        assert!((created.bed_length_mm - 2500.0).abs() < 1e-6);
        assert!((created.bed_width_mm - 1300.0).abs() < 1e-6);
        assert!((created.max_thickness_mm - 80.0).abs() < 1e-6);
        assert!((created.kerf_mm - 3.0).abs() < 1e-6);

        let updated = update_equipment_conn(
            &conn,
            created.id,
            &EquipmentInput {
                name: "二氧化碳激光机".to_string(),
                equipment_type: "laser".to_string(),
                model: "CO2-1390".to_string(),
                bed_length_mm: 1300.0,
                bed_width_mm: 900.0,
                max_thickness_mm: 20.0,
                kerf_mm: 0.15,
                output_format: "dxf".to_string(),
                status: "active".to_string(),
            },
        )
        .expect("update equipment should succeed");
        assert_eq!(updated.equipment_type, "laser");
        assert_eq!(updated.output_format, "dxf");
        assert!((updated.kerf_mm - 0.15).abs() < 1e-6);

        delete_equipment_conn(&conn, created.id).expect("delete equipment should succeed");
        let remaining = list_equipment_conn(&conn).expect("list equipment should succeed");
        assert_eq!(remaining.len(), 2);
        assert!(remaining.iter().any(|e| e.name == "振动刀-默认"));
        assert!(remaining.iter().any(|e| e.name == "外协-默认"));
    }
}
