use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};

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
    Migration {
        version: 8,
        name: "0008_tasks_and_trial_fittings",
        sql: include_str!("../migrations/0008_tasks_and_trial_fittings.sql"),
    },
    Migration {
        version: 9,
        name: "0009_app_settings",
        sql: include_str!("../migrations/0009_app_settings.sql"),
    },
    Migration {
        version: 10,
        name: "0010_box_calculation",
        sql: include_str!("../migrations/0010_box_calculation.sql"),
    },
    Migration {
        version: 11,
        name: "0011_nesting_batches_and_cost",
        sql: include_str!("../migrations/0011_nesting_batches_and_cost.sql"),
    },
    Migration {
        version: 12,
        name: "0012_outer_crates_and_loading",
        sql: include_str!("../migrations/0012_outer_crates_and_loading.sql"),
    },
    Migration {
        version: 13,
        name: "0013_three_view_and_orientation",
        sql: include_str!("../migrations/0013_three_view_and_orientation.sql"),
    },
    Migration {
        version: 14,
        name: "0014_field_calibration",
        sql: include_str!("../migrations/0014_field_calibration.sql"),
    },
    Migration {
        version: 15,
        name: "0015_remnants_and_rules",
        sql: include_str!("../migrations/0015_remnants_and_rules.sql"),
    },
    Migration {
        version: 16,
        name: "0016_scan_models",
        sql: include_str!("../migrations/0016_scan_models.sql"),
    },
    Migration {
        version: 17,
        name: "0017_scan_equipment",
        sql: include_str!("../migrations/0017_scan_equipment.sql"),
    },
    Migration {
        version: 18,
        name: "0018_scan_model_pose",
        sql: include_str!("../migrations/0018_scan_model_pose.sql"),
    },
    Migration {
        version: 19,
        name: "0019_capture_mode",
        sql: include_str!("../migrations/0019_capture_mode.sql"),
    },
    Migration {
        version: 20,
        name: "0020_scan_model_repair",
        sql: include_str!("../migrations/0020_scan_model_repair.sql"),
    },
];

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct DbEntityCounts {
    pub tasks: i64,
    pub projects: i64,
    pub materials: i64,
    pub equipment: i64,
    pub trial_fittings: i64,
}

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
    pub front_photo_path: Option<String>,
    pub front_photo_filename: Option<String>,
    pub front_photo_width_px: Option<i64>,
    pub front_photo_height_px: Option<i64>,
    pub side_photo_path: Option<String>,
    pub side_photo_filename: Option<String>,
    pub side_photo_width_px: Option<i64>,
    pub side_photo_height_px: Option<i64>,
    pub three_view_json: Option<String>,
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
    #[serde(default)]
    pub three_view_json: Option<String>,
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
    #[serde(default)]
    pub unit_price_cny_m2: Option<f64>,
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
    #[serde(default)]
    pub unit_price_cny_m2: Option<f64>,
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

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CalibrationPreset {
    pub id: i64,
    pub name: String,
    pub mat_spec: String,
    pub marker_size_mm: f64,
    pub marker_center_dx_mm: f64,
    pub marker_center_dy_mm: f64,
    pub notes: String,
    pub is_builtin: bool,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CalibrationPresetInput {
    pub name: String,
    #[serde(default)]
    pub mat_spec: String,
    pub marker_size_mm: f64,
    pub marker_center_dx_mm: f64,
    pub marker_center_dy_mm: f64,
    #[serde(default)]
    pub notes: String,
}

const CAPTURE_PROJECT_COLUMNS: &str = "id, name, photo_path, photo_filename, photo_width_px, photo_height_px, \
    calibration_p1_x_px, calibration_p1_y_px, calibration_p2_x_px, calibration_p2_y_px, \
    calibration_length_mm, px_per_mm, threshold_value, foreground_mode, \
    offset_mm, tolerance_mm, contour_result_json, manual_control_points_json, \
    show_base_contour, show_offset_contour, show_bbox, edit_nodes_mode, \
    calibration_mode, board_preset, marker_center_dx_mm, marker_center_dy_mm, \
    rectified_photo_path, rectified_width_px, rectified_height_px, calibration_params_json, \
    layer_design_json, nesting_design_json, \
    front_photo_path, front_photo_filename, front_photo_width_px, front_photo_height_px, \
    side_photo_path, side_photo_filename, side_photo_width_px, side_photo_height_px, \
    three_view_json, created_at, updated_at";

const MATERIAL_COLUMNS: &str = "id, name, material_type, grade, supplier, density_kg_m3, \
    thickness_specs_mm_json, ph_value, test_report_no, test_report_valid_until, \
    status, unit_price_cny_m2, created_at, updated_at";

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
        front_photo_path: row.get(32)?,
        front_photo_filename: row.get(33)?,
        front_photo_width_px: row.get(34)?,
        front_photo_height_px: row.get(35)?,
        side_photo_path: row.get(36)?,
        side_photo_filename: row.get(37)?,
        side_photo_width_px: row.get(38)?,
        side_photo_height_px: row.get(39)?,
        three_view_json: row.get(40)?,
        created_at: row.get(41)?,
        updated_at: row.get(42)?,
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
        unit_price_cny_m2: row.get(11)?,
        created_at: row.get(12)?,
        updated_at: row.get(13)?,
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

#[derive(Clone)]
pub struct DatabaseState {
    db_path: PathBuf,
    conn: Arc<Mutex<Connection>>,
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
        crate::standard_data::ensure_standard_defaults_conn(&conn)?;

        Ok(Self {
            db_path,
            conn: Arc::new(Mutex::new(conn)),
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

    /// Persist a scan-slice generated layer design JSON (and optionally sync the project gap),
    /// keeping the bound packaging task material/equipment binding in sync with the design.
    pub fn save_scan_layer_design(
        &self,
        project_id: i64,
        layer_design_json: &str,
        offset_mm: Option<f64>,
    ) -> Result<CaptureProject, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::ensure_capture_project_unlocked(&conn, project_id)?;
        if let Some(offset) = offset_mm {
            if !offset.is_finite() || offset < 0.0 {
                return Err("外扩间隙必须为非负毫米数值。".to_string());
            }
            conn.execute(
                "UPDATE capture_projects
                 SET layer_design_json = ?1,
                     offset_mm = ?2,
                     updated_at = datetime('now')
                 WHERE id = ?3",
                params![layer_design_json, offset, project_id],
            )
            .map_err(|err| format!("failed to save scan layer design: {err}"))?;
        } else {
            conn.execute(
                "UPDATE capture_projects
                 SET layer_design_json = ?1,
                     updated_at = datetime('now')
                 WHERE id = ?2",
                params![layer_design_json, project_id],
            )
            .map_err(|err| format!("failed to save scan layer design: {err}"))?;
        }
        crate::tasks_db::sync_task_from_capture_project_conn(
            &conn,
            project_id,
            Some(layer_design_json),
            None,
            false,
        )?;
        get_capture_project_conn(&conn, project_id)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn update_capture_project_auto_calibration(
        &self,
        id: i64,
        calibration_mode: &str,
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
            calibration_mode,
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

    pub fn list_calibration_presets(&self) -> Result<Vec<CalibrationPreset>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        list_calibration_presets_conn(&conn)
    }

    pub fn create_calibration_preset(
        &self,
        input: &CalibrationPresetInput,
    ) -> Result<CalibrationPreset, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        create_calibration_preset_conn(&conn, input)
    }

    pub fn update_calibration_preset(
        &self,
        id: i64,
        input: &CalibrationPresetInput,
    ) -> Result<CalibrationPreset, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        update_calibration_preset_conn(&conn, id, input)
    }

    pub fn delete_calibration_preset(&self, id: i64) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        delete_calibration_preset_conn(&conn, id)
    }

    pub fn record_project_calibration_audit(
        &self,
        project_id: i64,
        action: &str,
        actor: &str,
        reason: &str,
        details_json: Option<&str>,
    ) -> Result<bool, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        record_project_calibration_audit_conn(&conn, project_id, action, actor, reason, details_json)
    }

    pub fn update_capture_project_view_photo(
        &self,
        id: i64,
        view_kind: &str,
        photo_path: &str,
        photo_filename: &str,
        photo_width_px: i64,
        photo_height_px: i64,
    ) -> Result<CaptureProject, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        update_capture_project_view_photo_conn(
            &conn,
            id,
            view_kind,
            photo_path,
            photo_filename,
            photo_width_px,
            photo_height_px,
        )
    }

    pub fn clear_capture_project_view_photo(
        &self,
        id: i64,
        view_kind: &str,
    ) -> Result<(CaptureProject, Option<String>), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        clear_capture_project_view_photo_conn(&conn, id, view_kind)
    }

    pub fn delete_capture_project(&self, id: i64) -> Result<Vec<String>, String> {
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

    pub fn list_tasks(&self) -> Result<Vec<crate::tasks_db::PackagingTask>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::list_tasks_conn(&conn)
    }

    pub fn get_task_detail(&self, id: i64) -> Result<crate::tasks_db::TaskDetail, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::get_task_detail_conn(&conn, id)
    }

    pub fn get_task_by_capture_project(
        &self,
        project_id: i64,
    ) -> Result<Option<crate::tasks_db::PackagingTask>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::get_task_by_capture_project_conn(&conn, project_id)
    }

    pub fn create_task(
        &self,
        input: &crate::tasks_db::TaskInput,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::create_task_conn(&mut conn, input)
    }

    pub fn update_task(
        &self,
        id: i64,
        input: &crate::tasks_db::TaskInput,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::update_task_conn(&mut conn, id, input)
    }

    pub fn set_task_capture_mode(
        &self,
        task_id: i64,
        mode: &str,
    ) -> Result<crate::tasks_db::PackagingTask, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::set_task_capture_mode_conn(&conn, task_id, mode)
    }

    pub fn save_task_box_design(
        &self,
        task_id: i64,
        input: &crate::tasks_db::SaveTaskBoxDesignPayload,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::save_task_box_design_conn(&mut conn, task_id, input)
    }

    pub fn delete_task(&self, id: i64) -> Result<crate::tasks_db::DeletedTaskFiles, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::delete_task_conn(&mut conn, id)
    }

    pub fn finalize_task(
        &self,
        input: &crate::tasks_db::FinalizeTaskInput,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::finalize_task_conn(&mut conn, input)
    }

    pub fn mark_task_packed(
        &self,
        task_id: i64,
        actor: &str,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::mark_task_packed_conn(&mut conn, task_id, actor)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn create_task_version(
        &self,
        source_task_id: i64,
        actor: &str,
        version_note: &str,
        copied_photo_path: Option<&str>,
        copied_rectified_path: Option<&str>,
        copied_front_path: Option<&str>,
        copied_side_path: Option<&str>,
        copied_orientation_path: Option<&str>,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::create_task_version_conn(
            &mut conn,
            source_task_id,
            actor,
            version_note,
            copied_photo_path,
            copied_rectified_path,
            copied_front_path,
            copied_side_path,
            copied_orientation_path,
        )
    }

    pub fn update_task_orientation_photo(
        &self,
        task_id: i64,
        photo_path: &str,
        photo_filename: &str,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::update_task_orientation_photo_conn(
            &conn,
            task_id,
            photo_path,
            photo_filename,
        )
    }

    pub fn clear_task_orientation_photo(
        &self,
        task_id: i64,
    ) -> Result<(crate::tasks_db::TaskDetail, Option<String>), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::clear_task_orientation_photo_conn(&conn, task_id)
    }

    pub fn create_trial_fitting(
        &self,
        input: &crate::tasks_db::TrialFittingInput,
    ) -> Result<crate::tasks_db::TrialFittingRecord, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::create_trial_fitting_conn(&mut conn, input)
    }

    pub fn get_trial_fitting(
        &self,
        trial_id: i64,
    ) -> Result<crate::tasks_db::TrialFittingRecord, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::get_trial_fitting_conn(&conn, trial_id)
    }

    pub fn update_trial_fitting_photo(
        &self,
        trial_id: i64,
        photo_path: &str,
        photo_filename: &str,
    ) -> Result<crate::tasks_db::TrialFittingRecord, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::update_trial_fitting_photo_conn(&conn, trial_id, photo_path, photo_filename)
    }

    pub fn delete_trial_fitting(&self, trial_id: i64) -> Result<Option<String>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::delete_trial_fitting_conn(&conn, trial_id)
    }

    pub fn apply_trial_gap_adjustment(
        &self,
        task_id: i64,
        trial_id: i64,
    ) -> Result<crate::tasks_db::TaskDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::apply_trial_gap_adjustment_conn(&mut conn, task_id, trial_id)
    }

    #[allow(clippy::too_many_arguments)]
    pub fn record_task_audit_log(
        &self,
        task_id: i64,
        action: &str,
        actor: &str,
        material_name: &str,
        material_status: &str,
        reason: &str,
        details_json: Option<&str>,
    ) -> Result<crate::tasks_db::TaskAuditLog, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::insert_audit_log_conn(
            &conn,
            task_id,
            action,
            actor,
            material_name,
            material_status,
            reason,
            details_json,
        )
    }

    pub fn import_task_package(
        &self,
        pkg: &crate::tasks_db::ImportedTaskPackage,
    ) -> Result<crate::tasks_db::ImportTaskPackageOutcome, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::tasks_db::import_task_package_conn(&mut conn, pkg)
    }

    pub fn save_nesting_batch(
        &self,
        input: &crate::batches_db::SaveNestingBatchInput,
    ) -> Result<crate::batches_db::NestingBatchDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::batches_db::save_nesting_batch_conn(&mut conn, input)
    }

    pub fn list_nesting_batches(
        &self,
    ) -> Result<Vec<crate::batches_db::NestingBatchSummary>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::batches_db::list_nesting_batches_conn(&conn)
    }

    pub fn get_nesting_batch_detail(
        &self,
        batch_id: i64,
    ) -> Result<crate::batches_db::NestingBatchDetail, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::batches_db::get_nesting_batch_detail_conn(&conn, batch_id)
    }

    pub fn delete_nesting_batch(&self, batch_id: i64) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::batches_db::delete_nesting_batch_conn(&conn, batch_id)
    }

    pub fn list_cost_report_months(
        &self,
    ) -> Result<Vec<crate::batches_db::CostReportMonthOption>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::batches_db::list_cost_report_months_conn(&conn)
    }

    pub fn get_monthly_cost_report(
        &self,
        month: &str,
    ) -> Result<crate::batches_db::MonthlyCostReport, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::batches_db::get_monthly_cost_report_conn(&conn, month)
    }

    pub fn list_outer_crates(&self) -> Result<Vec<crate::loading_db::OuterCrateProfile>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::list_outer_crates_conn(&conn)
    }

    pub fn create_outer_crate(
        &self,
        input: &crate::loading_db::OuterCrateInput,
    ) -> Result<crate::loading_db::OuterCrateProfile, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::create_outer_crate_conn(&conn, input)
    }

    pub fn update_outer_crate(
        &self,
        id: i64,
        input: &crate::loading_db::OuterCrateInput,
    ) -> Result<crate::loading_db::OuterCrateProfile, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::update_outer_crate_conn(&conn, id, input)
    }

    pub fn delete_outer_crate(&self, id: i64) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::delete_outer_crate_conn(&conn, id)
    }

    pub fn save_loading_plan(
        &self,
        input: &crate::loading_db::SaveLoadingPlanInput,
    ) -> Result<crate::loading_db::LoadingPlanDetail, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::save_loading_plan_conn(&mut conn, input)
    }

    pub fn list_loading_plans(
        &self,
    ) -> Result<Vec<crate::loading_db::LoadingPlanSummary>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::list_loading_plans_conn(&conn)
    }

    pub fn get_loading_plan_detail(
        &self,
        plan_id: i64,
    ) -> Result<crate::loading_db::LoadingPlanDetail, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::get_loading_plan_detail_conn(&conn, plan_id)
    }

    pub fn delete_loading_plan(&self, plan_id: i64) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::loading_db::delete_loading_plan_conn(&conn, plan_id)
    }

    pub fn with_conn_mut<T, F>(&self, f: F) -> Result<T, String>
    where
        F: FnOnce(&mut Connection) -> Result<T, String>,
    {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        f(&mut conn)
    }

    pub fn preview_clean_old_data(
        &self,
        photos_dir: &Path,
        trial_photos_dir: &Path,
    ) -> Result<crate::standard_data::CleanupPreview, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::standard_data::preview_clean_old_data_conn(&conn, photos_dir, trial_photos_dir)
    }

    pub fn import_demo_dataset(
        &self,
        photos_dir: &Path,
    ) -> Result<crate::demo_data::DemoImportReport, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::demo_data::import_demo_dataset(&mut conn, photos_dir)
    }

    pub fn clear_demo_dataset(
        &self,
        photos_dir: &Path,
    ) -> Result<crate::demo_data::DemoClearReport, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::demo_data::clear_demo_dataset(&mut conn, photos_dir)
    }

    pub fn db_path(&self) -> &Path {
        &self.db_path
    }

    pub(crate) fn with_conn<T, F>(&self, f: F) -> Result<T, String>
    where
        F: FnOnce(&mut Connection) -> Result<T, String>,
    {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        f(&mut conn)
    }

    pub fn get_setting(&self, key: &str) -> Result<Option<String>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        get_setting_conn(&conn, key)
    }

    pub fn set_setting(&self, key: &str, value: &str) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        set_setting_conn(&conn, key, value)
    }

    pub fn load_rules_thresholds(&self) -> Result<crate::rules_db::RulesThresholds, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::rules_db::load_thresholds_conn(&conn)
    }

    pub fn save_rules_thresholds(
        &self,
        raw: &crate::rules_db::RulesThresholds,
    ) -> Result<crate::rules_db::RulesThresholds, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::rules_db::save_thresholds_conn(&conn, raw)
    }

    pub fn list_remnants(
        &self,
        status: Option<&str>,
    ) -> Result<Vec<crate::rules_db::RemnantStock>, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::rules_db::list_remnants_conn(&conn, status)
    }

    pub fn register_remnant(
        &self,
        input: &crate::rules_db::RegisterRemnantInput,
    ) -> Result<crate::rules_db::RemnantStock, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::rules_db::register_remnant_conn(&conn, input)
    }

    pub fn consume_remnants(
        &self,
        remnant_ids: &[i64],
        consumed_by_task_id: Option<i64>,
        consumed_by_batch_code: &str,
    ) -> Result<Vec<crate::rules_db::RemnantStock>, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::rules_db::consume_remnants_conn(
            &mut conn,
            remnant_ids,
            consumed_by_task_id,
            consumed_by_batch_code,
        )
    }

    pub fn apply_thickness_assignments(
        &self,
        assignments: &[crate::rules_db::ThicknessAssignment],
    ) -> Result<usize, String> {
        let mut conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::rules_db::apply_thickness_assignments_conn(&mut conn, assignments)
    }

    pub fn insert_rules_audit(
        &self,
        task_id: i64,
        action: &str,
        actor: &str,
        reason: &str,
        summary: &str,
    ) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        crate::rules_db::insert_rules_audit_conn(&conn, task_id, action, actor, reason, summary)
    }

    pub fn delete_setting(&self, key: &str) -> Result<(), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        conn.execute("DELETE FROM app_settings WHERE key = ?1", params![key])
            .map_err(|err| format!("failed to delete setting {key}: {err}"))?;
        Ok(())
    }

    pub fn entity_counts(&self) -> Result<DbEntityCounts, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        query_entity_counts_conn(&conn)
    }

    /// Returns `(tag_yyyymmdd_hhmmss, iso_local_datetime, local_date_yyyy_mm_dd)`.
    pub fn local_timestamp_parts(&self) -> Result<(String, String, String), String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        conn.query_row(
            "SELECT strftime('%Y%m%d_%H%M%S', 'now', 'localtime'),
                    datetime('now', 'localtime'),
                    strftime('%Y-%m-%d', 'now', 'localtime')",
            [],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        )
        .map_err(|err| format!("failed to query local timestamp: {err}"))
    }

    /// Creates a transactionally consistent, self-contained SQLite snapshot via `VACUUM INTO`,
    /// safe to run while WAL mode is active.
    pub fn vacuum_into_snapshot(&self, dest_path: &Path) -> Result<(), String> {
        if dest_path.exists() {
            fs::remove_file(dest_path)
                .map_err(|err| format!("failed to remove existing snapshot target: {err}"))?;
        }
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        let dest_str = dest_path.to_string_lossy().to_string();
        conn.execute("VACUUM INTO ?1", params![dest_str])
            .map_err(|err| format!("生成 SQLite 一致性快照失败：{err}"))?;
        Ok(())
    }

    /// Replaces the live SQLite database file with a verified backup snapshot, releasing the
    /// active connection first (required on Windows to release file locks), running migrations,
    /// rebasing managed photo paths to the local machine's directories, and preserving specified
    /// machine-local settings (such as NAS backup directory config).
    pub fn replace_database_with_restored(
        &self,
        restored_db_src: &Path,
        photos_dir: &Path,
        trial_photos_dir: &Path,
        preserved_settings: &[(String, String)],
    ) -> Result<(DbEntityCounts, usize), String> {
        let mut guard = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;

        // Flush WAL before swapping out the active handle
        let _ = guard.execute_batch("PRAGMA wal_checkpoint(TRUNCATE);");

        // Swap in a temporary in-memory handle so the OS file handle on `self.db_path` is closed
        // (essential on Windows before overwriting the .db file).
        let mem_conn = Connection::open_in_memory()
            .map_err(|err| format!("failed to create temporary in-memory handle: {err}"))?;
        let old_conn = std::mem::replace(&mut *guard, mem_conn);
        drop(old_conn);

        let wal_path = PathBuf::from(format!("{}-wal", self.db_path.display()));
        let shm_path = PathBuf::from(format!("{}-shm", self.db_path.display()));

        let replace_result: Result<(Connection, DbEntityCounts, usize), String> = (|| {
            let _ = fs::remove_file(&wal_path);
            let _ = fs::remove_file(&shm_path);

            fs::copy(restored_db_src, &self.db_path).map_err(|err| {
                format!(
                    "写入恢复数据库文件失败 ({}): {err}",
                    self.db_path.display()
                )
            })?;

            let mut new_conn = Connection::open(&self.db_path)
                .map_err(|err| format!("重新打开恢复后的数据库失败：{err}"))?;
            configure_connection(&new_conn)?;
            run_migrations(&mut new_conn)?;

            let rebased = rebase_managed_photo_paths_conn(&mut new_conn, photos_dir, trial_photos_dir)?;

            for (k, v) in preserved_settings {
                set_setting_conn(&new_conn, k, v)?;
            }

            let counts = query_entity_counts_conn(&new_conn)?;
            Ok((new_conn, counts, rebased))
        })();

        match replace_result {
            Ok((new_conn, counts, rebased)) => {
                *guard = new_conn;
                Ok((counts, rebased))
            }
            Err(err) => {
                // Best-effort re-open existing database so live app remains usable
                if let Ok(mut fallback_conn) = Connection::open(&self.db_path) {
                    let _ = configure_connection(&fallback_conn);
                    let _ = run_migrations(&mut fallback_conn);
                    *guard = fallback_conn;
                }
                Err(err)
            }
        }
    }
}

pub(crate) fn get_setting_conn(conn: &Connection, key: &str) -> Result<Option<String>, String> {
    conn.query_row(
        "SELECT value FROM app_settings WHERE key = ?1",
        params![key],
        |row| row.get(0),
    )
    .optional()
    .map_err(|err| format!("failed to read setting {key}: {err}"))
}

pub(crate) fn set_setting_conn(conn: &Connection, key: &str, value: &str) -> Result<(), String> {
    conn.execute(
        "INSERT INTO app_settings (key, value, updated_at)
         VALUES (?1, ?2, datetime('now'))
         ON CONFLICT(key) DO UPDATE SET
             value = excluded.value,
             updated_at = datetime('now')",
        params![key, value],
    )
    .map_err(|err| format!("failed to save setting {key}: {err}"))?;
    Ok(())
}

pub(crate) fn query_entity_counts_conn(conn: &Connection) -> Result<DbEntityCounts, String> {
    let count_table = |table: &str| -> Result<i64, String> {
        let exists: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name = ?1",
                params![table],
                |row| row.get(0),
            )
            .map_err(|err| format!("failed to inspect table {table}: {err}"))?;
        if exists == 0 {
            return Ok(0);
        }
        let sql = format!("SELECT COUNT(*) FROM {table}");
        conn.query_row(&sql, [], |row| row.get(0))
            .map_err(|err| format!("failed to count rows in {table}: {err}"))
    };

    Ok(DbEntityCounts {
        tasks: count_table("packaging_tasks")?,
        projects: count_table("capture_projects")?,
        materials: count_table("materials")?,
        equipment: count_table("equipment_profiles")?,
        trial_fittings: count_table("trial_fitting_records")?,
    })
}

fn extract_cross_platform_filename(raw_path: &str) -> Option<&str> {
    raw_path
        .rsplit(['/', '\\'])
        .find(|segment| !segment.is_empty())
}

fn rebase_managed_photo_paths_conn(
    conn: &mut Connection,
    photos_dir: &Path,
    trial_photos_dir: &Path,
) -> Result<usize, String> {
    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to start photo path rebase transaction: {err}"))?;
    let mut updated_count = 0usize;

    // 1. Capture projects original, rectified, front & side photos
    {
        let mut stmt = tx
            .prepare("SELECT id, photo_path, rectified_photo_path, front_photo_path, side_photo_path FROM capture_projects")
            .map_err(|err| format!("failed to query capture project photo paths: {err}"))?;
        let rows: Vec<(i64, Option<String>, Option<String>, Option<String>, Option<String>)> = stmt
            .query_map([], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)))
            .map_err(|err| format!("failed to iterate capture project photo paths: {err}"))?
            .collect::<Result<Vec<_>, _>>()
            .map_err(|err| format!("failed to read capture project photo path row: {err}"))?;

        let rebase_one = |opt: &Option<String>| -> Option<String> {
            opt.as_deref().and_then(|p| {
                let fname = extract_cross_platform_filename(p)?;
                let candidate = photos_dir.join(fname);
                if candidate.is_file() {
                    Some(candidate.display().to_string())
                } else {
                    None
                }
            })
        };

        for (id, orig, rect, front, side) in rows {
            for (col, old_val) in [
                ("photo_path", &orig),
                ("rectified_photo_path", &rect),
                ("front_photo_path", &front),
                ("side_photo_path", &side),
            ] {
                if let Some(next_p) = rebase_one(old_val) {
                    if old_val.as_deref() != Some(next_p.as_str()) {
                        let sql = format!("UPDATE capture_projects SET {col} = ?1 WHERE id = ?2");
                        tx.execute(&sql, params![next_p, id])
                            .map_err(|err| format!("failed to rebase {col} for project {id}: {err}"))?;
                        updated_count += 1;
                    }
                }
            }
        }
    }

    // 1b. Task orientation photos (stored in photos_dir)
    {
        let mut stmt = tx
            .prepare("SELECT id, orientation_photo_path FROM packaging_tasks WHERE orientation_photo_path IS NOT NULL")
            .map_err(|err| format!("failed to query task orientation photo paths: {err}"))?;
        let rows: Vec<(i64, String)> = stmt
            .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))
            .map_err(|err| format!("failed to iterate task orientation photo paths: {err}"))?
            .collect::<Result<Vec<_>, _>>()
            .map_err(|err| format!("failed to read task orientation photo path row: {err}"))?;

        for (id, orig) in rows {
            if let Some(fname) = extract_cross_platform_filename(&orig) {
                let candidate = photos_dir.join(fname);
                if candidate.is_file() {
                    let next_p = candidate.display().to_string();
                    if orig != next_p {
                        tx.execute(
                            "UPDATE packaging_tasks SET orientation_photo_path = ?1 WHERE id = ?2",
                            params![next_p, id],
                        )
                        .map_err(|err| format!("failed to rebase orientation_photo_path for task {id}: {err}"))?;
                        updated_count += 1;
                    }
                }
            }
        }
    }

    // 2. Trial fitting photos
    {
        let mut stmt = tx
            .prepare("SELECT id, photo_path FROM trial_fitting_records WHERE photo_path IS NOT NULL")
            .map_err(|err| format!("failed to query trial fitting photo paths: {err}"))?;
        let rows: Vec<(i64, String)> = stmt
            .query_map([], |row| Ok((row.get(0)?, row.get(1)?)))
            .map_err(|err| format!("failed to iterate trial fitting photo paths: {err}"))?
            .collect::<Result<Vec<_>, _>>()
            .map_err(|err| format!("failed to read trial fitting photo path row: {err}"))?;

        for (id, orig) in rows {
            if let Some(fname) = extract_cross_platform_filename(&orig) {
                let candidate = trial_photos_dir.join(fname);
                if candidate.is_file() {
                    let next_p = candidate.display().to_string();
                    if orig != next_p {
                        tx.execute(
                            "UPDATE trial_fitting_records SET photo_path = ?1 WHERE id = ?2",
                            params![next_p, id],
                        )
                        .map_err(|err| {
                            format!("failed to rebase trial photo_path for record {id}: {err}")
                        })?;
                        updated_count += 1;
                    }
                }
            }
        }
    }

    tx.commit()
        .map_err(|err| format!("failed to commit photo path rebase transaction: {err}"))?;
    Ok(updated_count)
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

pub(crate) fn get_capture_project_conn(conn: &Connection, id: i64) -> Result<CaptureProject, String> {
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
    crate::tasks_db::ensure_capture_project_unlocked(conn, id)?;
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
    let _ = crate::tasks_db::sync_task_from_capture_project_conn(conn, id, None, None, true);
    get_capture_project_conn(conn, id)
}

fn update_capture_project_view_photo_conn(
    conn: &Connection,
    id: i64,
    view_kind: &str,
    photo_path: &str,
    photo_filename: &str,
    photo_width_px: i64,
    photo_height_px: i64,
) -> Result<CaptureProject, String> {
    crate::tasks_db::ensure_capture_project_unlocked(conn, id)?;
    let sql = match view_kind {
        "front" => {
            "UPDATE capture_projects
             SET front_photo_path = ?1,
                 front_photo_filename = ?2,
                 front_photo_width_px = ?3,
                 front_photo_height_px = ?4,
                 updated_at = datetime('now')
             WHERE id = ?5"
        }
        "side" => {
            "UPDATE capture_projects
             SET side_photo_path = ?1,
                 side_photo_filename = ?2,
                 side_photo_width_px = ?3,
                 side_photo_height_px = ?4,
                 updated_at = datetime('now')
             WHERE id = ?5"
        }
        other => return Err(format!("不支持的视图类型：{other}（仅支持 front/side）")),
    };
    let updated = conn
        .execute(
            sql,
            params![photo_path, photo_filename, photo_width_px, photo_height_px, id],
        )
        .map_err(|err| format!("failed to update capture project {view_kind} photo: {err}"))?;
    if updated == 0 {
        return Err(format!("capture project {id} not found"));
    }
    let _ = crate::tasks_db::sync_task_from_capture_project_conn(conn, id, None, None, true);
    get_capture_project_conn(conn, id)
}

fn clear_capture_project_view_photo_conn(
    conn: &Connection,
    id: i64,
    view_kind: &str,
) -> Result<(CaptureProject, Option<String>), String> {
    crate::tasks_db::ensure_capture_project_unlocked(conn, id)?;
    let existing = get_capture_project_conn(conn, id)?;
    let (sql, old_path) = match view_kind {
        "front" => (
            "UPDATE capture_projects
             SET front_photo_path = NULL,
                 front_photo_filename = NULL,
                 front_photo_width_px = NULL,
                 front_photo_height_px = NULL,
                 updated_at = datetime('now')
             WHERE id = ?1",
            existing.front_photo_path,
        ),
        "side" => (
            "UPDATE capture_projects
             SET side_photo_path = NULL,
                 side_photo_filename = NULL,
                 side_photo_width_px = NULL,
                 side_photo_height_px = NULL,
                 updated_at = datetime('now')
             WHERE id = ?1",
            existing.side_photo_path,
        ),
        other => return Err(format!("不支持的视图类型：{other}（仅支持 front/side）")),
    };
    conn.execute(sql, params![id])
        .map_err(|err| format!("failed to clear capture project {view_kind} photo: {err}"))?;
    let updated = get_capture_project_conn(conn, id)?;
    Ok((updated, old_path))
}

fn save_capture_project_conn(
    conn: &Connection,
    input: &SaveCaptureProjectInput,
) -> Result<CaptureProject, String> {
    crate::tasks_db::ensure_capture_project_unlocked(conn, input.id)?;
    let previous = get_capture_project_conn(conn, input.id)?;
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
        "auto" | "marker_pads" | "manual" => input.calibration_mode.as_str(),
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
                 three_view_json = ?25,
                 updated_at = datetime('now')
             WHERE id = ?26",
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
                input.three_view_json,
                input.id
            ],
        )
        .map_err(|err| format!("failed to save capture project: {err}"))?;

    if updated == 0 {
        return Err(format!("capture project {} not found", input.id));
    }
    let px_changed = match (previous.px_per_mm, input.px_per_mm) {
        (Some(a), Some(b)) => !a.is_finite() || !b.is_finite() || (a - b).abs() > 1e-4,
        (None, Some(b)) => b.is_finite() && b > 0.0,
        (Some(a), None) => a.is_finite() && a > 0.0,
        (None, None) => false,
    };
    if previous.calibration_mode != calibration_mode || px_changed {
        let label = match calibration_mode {
            "marker_pads" => "独立标记板",
            "manual" => "手动两点",
            _ => "整板标定",
        };
        let px_text = match input.px_per_mm {
            Some(v) if v.is_finite() && v > 0.0 => format!("{v:.4} px/mm"),
            _ => "未标定".to_string(),
        };
        let reason = format!(
            "标定留痕（{label}）：比例 {px_text}，中心距 {marker_center_dx_mm:.1}×{marker_center_dy_mm:.1} mm"
        );
        let details_json = json!({
            "calibration_mode": calibration_mode,
            "calibration_mode_label": label,
            "board_preset": board_preset,
            "marker_center_dx_mm": marker_center_dx_mm,
            "marker_center_dy_mm": marker_center_dy_mm,
            "px_per_mm": input.px_per_mm,
            "previous_calibration_mode": previous.calibration_mode,
            "previous_px_per_mm": previous.px_per_mm,
        })
        .to_string();
        record_project_calibration_audit_conn(
            conn,
            input.id,
            "calibration_recorded",
            "",
            &reason,
            Some(&details_json),
        )?;
    }
    let _ = crate::tasks_db::sync_task_from_capture_project_conn(
        conn,
        input.id,
        input.layer_design_json.as_deref(),
        input.nesting_design_json.as_deref(),
        false,
    );
    get_capture_project_conn(conn, input.id)
}

#[allow(clippy::too_many_arguments)]
fn update_capture_project_auto_calibration_conn(
    conn: &Connection,
    id: i64,
    calibration_mode: &str,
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
    crate::tasks_db::ensure_capture_project_unlocked(conn, id)?;
    let norm_mode = match calibration_mode {
        "marker_pads" => "marker_pads",
        _ => "auto",
    };
    let preset = match board_preset {
        "A4" | "A3" | "custom" => board_preset,
        _ => "custom",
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
             SET calibration_mode = ?1,
                 board_preset = ?2,
                 marker_center_dx_mm = ?3,
                 marker_center_dy_mm = ?4,
                 rectified_photo_path = ?5,
                 rectified_width_px = ?6,
                 rectified_height_px = ?7,
                 px_per_mm = ?8,
                 threshold_value = COALESCE(?9, threshold_value),
                 calibration_params_json = ?10,
                 contour_result_json = NULL,
                 manual_control_points_json = NULL,
                 updated_at = datetime('now')
             WHERE id = ?11",
            params![
                norm_mode,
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
             SET calibration_mode = ?1,
                 board_preset = ?2,
                 marker_center_dx_mm = ?3,
                 marker_center_dy_mm = ?4,
                 rectified_photo_path = NULL,
                 rectified_width_px = NULL,
                 rectified_height_px = NULL,
                 px_per_mm = NULL,
                 calibration_params_json = ?5,
                 contour_result_json = NULL,
                 manual_control_points_json = NULL,
                 updated_at = datetime('now')
             WHERE id = ?6",
            params![norm_mode, preset, dx_mm, dy_mm, calibration_params_json, id],
        )
        .map_err(|err| format!("failed to record auto calibration failure: {err}"))?
    };

    if updated == 0 {
        return Err(format!("capture project {id} not found"));
    }
    get_capture_project_conn(conn, id)
}

fn row_to_calibration_preset(row: &Row<'_>) -> rusqlite::Result<CalibrationPreset> {
    Ok(CalibrationPreset {
        id: row.get(0)?,
        name: row.get(1)?,
        mat_spec: row.get(2)?,
        marker_size_mm: row.get(3)?,
        marker_center_dx_mm: row.get(4)?,
        marker_center_dy_mm: row.get(5)?,
        notes: row.get(6)?,
        is_builtin: row.get::<_, i64>(7)? != 0,
        created_at: row.get(8)?,
        updated_at: row.get(9)?,
    })
}

fn validate_calibration_preset_input(
    input: &CalibrationPresetInput,
) -> Result<(String, String, f64, f64, f64, String), String> {
    let name = input.name.trim().to_string();
    if name.is_empty() {
        return Err("预设名称不能为空。".to_string());
    }
    let mat_spec = input.mat_spec.trim().to_string();
    let marker_size_mm = if (input.marker_size_mm - 80.0).abs() < 1e-6 {
        80.0
    } else if (input.marker_size_mm - 40.0).abs() < 1e-6 {
        40.0
    } else {
        return Err("独立标记板边长仅支持 40 mm 或 80 mm。".to_string());
    };
    if !input.marker_center_dx_mm.is_finite() || input.marker_center_dx_mm <= 0.0 {
        return Err("水平中心距必须为大于 0 的数值（mm）。".to_string());
    }
    if !input.marker_center_dy_mm.is_finite() || input.marker_center_dy_mm <= 0.0 {
        return Err("垂直中心距必须为大于 0 的数值（mm）。".to_string());
    }
    let notes = input.notes.trim().to_string();
    Ok((
        name,
        mat_spec,
        marker_size_mm,
        input.marker_center_dx_mm,
        input.marker_center_dy_mm,
        notes,
    ))
}

pub(crate) fn list_calibration_presets_conn(
    conn: &Connection,
) -> Result<Vec<CalibrationPreset>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT id, name, mat_spec, marker_size_mm, marker_center_dx_mm, marker_center_dy_mm,
                    notes, is_builtin, created_at, updated_at
             FROM calibration_presets
             ORDER BY is_builtin DESC, marker_center_dx_mm ASC, marker_center_dy_mm ASC, id ASC",
        )
        .map_err(|err| format!("failed to prepare calibration_presets query: {err}"))?;
    let rows = stmt
        .query_map([], row_to_calibration_preset)
        .map_err(|err| format!("failed to query calibration_presets: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read calibration_preset row: {err}"))?);
    }
    Ok(out)
}

pub(crate) fn get_calibration_preset_conn(
    conn: &Connection,
    id: i64,
) -> Result<CalibrationPreset, String> {
    conn.query_row(
        "SELECT id, name, mat_spec, marker_size_mm, marker_center_dx_mm, marker_center_dy_mm,
                notes, is_builtin, created_at, updated_at
         FROM calibration_presets
         WHERE id = ?1",
        params![id],
        row_to_calibration_preset,
    )
    .optional()
    .map_err(|err| format!("failed to query calibration preset {id}: {err}"))?
    .ok_or_else(|| format!("标定预设不存在 (id={id})"))
}

pub(crate) fn create_calibration_preset_conn(
    conn: &Connection,
    input: &CalibrationPresetInput,
) -> Result<CalibrationPreset, String> {
    let (name, mat_spec, marker_size_mm, dx_mm, dy_mm, notes) =
        validate_calibration_preset_input(input)?;
    conn.execute(
        "INSERT INTO calibration_presets (
             name, mat_spec, marker_size_mm, marker_center_dx_mm, marker_center_dy_mm, notes, is_builtin
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, 0)",
        params![name, mat_spec, marker_size_mm, dx_mm, dy_mm, notes],
    )
    .map_err(|err| format!("failed to insert calibration preset: {err}"))?;
    let id = conn.last_insert_rowid();
    get_calibration_preset_conn(conn, id)
}

pub(crate) fn update_calibration_preset_conn(
    conn: &Connection,
    id: i64,
    input: &CalibrationPresetInput,
) -> Result<CalibrationPreset, String> {
    let (name, mat_spec, marker_size_mm, dx_mm, dy_mm, notes) =
        validate_calibration_preset_input(input)?;
    let updated = conn
        .execute(
            "UPDATE calibration_presets
             SET name = ?1,
                 mat_spec = ?2,
                 marker_size_mm = ?3,
                 marker_center_dx_mm = ?4,
                 marker_center_dy_mm = ?5,
                 notes = ?6,
                 updated_at = datetime('now')
             WHERE id = ?7",
            params![name, mat_spec, marker_size_mm, dx_mm, dy_mm, notes, id],
        )
        .map_err(|err| format!("failed to update calibration preset {id}: {err}"))?;
    if updated == 0 {
        return Err(format!("标定预设不存在 (id={id})"));
    }
    get_calibration_preset_conn(conn, id)
}

pub(crate) fn delete_calibration_preset_conn(conn: &Connection, id: i64) -> Result<(), String> {
    let deleted = conn
        .execute("DELETE FROM calibration_presets WHERE id = ?1", params![id])
        .map_err(|err| format!("failed to delete calibration preset {id}: {err}"))?;
    if deleted == 0 {
        return Err(format!("标定预设不存在 (id={id})"));
    }
    Ok(())
}

pub(crate) fn record_project_calibration_audit_conn(
    conn: &Connection,
    project_id: i64,
    action: &str,
    actor: &str,
    reason: &str,
    details_json: Option<&str>,
) -> Result<bool, String> {
    let Some(task) = crate::tasks_db::get_task_by_capture_project_conn(conn, project_id)? else {
        return Ok(false);
    };
    let effective_actor = if actor.trim().is_empty() {
        task.assignee.as_str()
    } else {
        actor.trim()
    };
    crate::tasks_db::insert_audit_log_conn(
        conn,
        task.id,
        action,
        effective_actor,
        "",
        "",
        reason,
        details_json,
    )?;
    Ok(true)
}

fn delete_capture_project_conn(conn: &Connection, id: i64) -> Result<Vec<String>, String> {
    let existing = get_capture_project_conn(conn, id)?;
    conn.execute("DELETE FROM capture_projects WHERE id = ?1", params![id])
        .map_err(|err| format!("failed to delete capture project {id}: {err}"))?;
    let mut paths = Vec::new();
    for p in [
        existing.photo_path,
        existing.rectified_photo_path,
        existing.front_photo_path,
        existing.side_photo_path,
    ]
    .into_iter()
    .flatten()
    {
        paths.push(p);
    }
    Ok(paths)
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
    unit_price_cny_m2: Option<f64>,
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

    let unit_price_cny_m2 = match input.unit_price_cny_m2 {
        Some(v) => {
            if !v.is_finite() || v < 0.0 {
                return Err("材料单价必须为大于等于 0 的数值（元/㎡）".to_string());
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
        unit_price_cny_m2,
    })
}

pub(crate) fn list_materials_conn(conn: &Connection) -> Result<Vec<MaterialProfile>, String> {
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

pub(crate) fn get_material_conn(conn: &Connection, id: i64) -> Result<MaterialProfile, String> {
    let sql = format!("SELECT {MATERIAL_COLUMNS} FROM materials WHERE id = ?1");
    conn.query_row(&sql, params![id], row_to_material)
        .optional()
        .map_err(|err| format!("failed to query material {id}: {err}"))?
        .ok_or_else(|| format!("material {id} not found"))
}

pub(crate) fn create_material_conn(
    conn: &Connection,
    input: &MaterialInput,
) -> Result<MaterialProfile, String> {
    let v = validate_material_input(input)?;
    conn.execute(
        "INSERT INTO materials (
             name, material_type, grade, supplier, density_kg_m3,
             thickness_specs_mm_json, ph_value, test_report_no,
             test_report_valid_until, status, unit_price_cny_m2
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11)",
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
            v.unit_price_cny_m2,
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
                 unit_price_cny_m2 = ?11,
                 updated_at = datetime('now')
             WHERE id = ?12",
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
                v.unit_price_cny_m2,
                id,
            ],
        )
        .map_err(|err| format!("failed to update material {id}: {err}"))?;

    if updated == 0 {
        return Err(format!("material {id} not found"));
    }
    get_material_conn(conn, id)
}

pub(crate) fn delete_material_conn(conn: &Connection, id: i64) -> Result<(), String> {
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
        "oscillating_knife" | "cnc_mill" | "laser" | "outsource" | "scanner" => {
            input.equipment_type.trim().to_string()
        }
        other => {
            return Err(format!(
                "不支持的设备类型：{other}（仅支持 oscillating_knife/cnc_mill/laser/outsource/scanner）"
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

    // Scanner profiles only store the scanner model/brand; cutting-only fields are unused and may be 0.
    if equipment_type == "scanner" {
        if !input.bed_length_mm.is_finite()
            || input.bed_length_mm < 0.0
            || !input.bed_width_mm.is_finite()
            || input.bed_width_mm < 0.0
            || !input.max_thickness_mm.is_finite()
            || input.max_thickness_mm < 0.0
            || !input.kerf_mm.is_finite()
            || input.kerf_mm < 0.0
        {
            return Err("扫描仪档案的辅助尺寸字段必须为大于等于 0 的毫米（mm）数值".to_string());
        }
    } else {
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
    }

    let mut output_format = match input.output_format.trim() {
        "dxf" | "outsource_zip" | "none" => input.output_format.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的输出格式：{other}（仅支持 dxf/outsource_zip/none）"
            ))
        }
    };

    if equipment_type == "scanner" {
        output_format = "none".to_string();
    }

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

pub(crate) fn list_equipment_conn(conn: &Connection) -> Result<Vec<EquipmentProfile>, String> {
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

pub(crate) fn get_equipment_conn(conn: &Connection, id: i64) -> Result<EquipmentProfile, String> {
    let sql = format!("SELECT {EQUIPMENT_COLUMNS} FROM equipment_profiles WHERE id = ?1");
    conn.query_row(&sql, params![id], row_to_equipment)
        .optional()
        .map_err(|err| format!("failed to query equipment {id}: {err}"))?
        .ok_or_else(|| format!("equipment {id} not found"))
}

pub(crate) fn create_equipment_conn(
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

pub(crate) fn delete_equipment_conn(conn: &Connection, id: i64) -> Result<(), String> {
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
         PRAGMA synchronous = FULL;
         PRAGMA busy_timeout = 5000;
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
        assert_eq!(v1, 20);

        let v2 = run_migrations(&mut conn).expect("second migration run should be idempotent");
        assert_eq!(v2, 20);

        let status = query_status(&conn, Path::new(":memory:")).expect("status query should work");
        assert_eq!(status.schema_version, 20);
        assert_eq!(status.applied_migrations, 20);
        let capture_mode_cols: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM pragma_table_info('packaging_tasks') WHERE name = 'capture_mode'",
                [],
                |row| row.get(0),
            )
            .expect("capture_mode column should exist");
        assert_eq!(capture_mode_cols, 1);
        assert!(!status.sqlite_version.is_empty());

        let cal_presets = list_calibration_presets_conn(&conn)
            .expect("list seeded calibration presets should succeed");
        assert!(cal_presets.len() >= 4);
        assert!(cal_presets.iter().any(|p| (p.marker_center_dx_mm - 600.0).abs() < 1e-6));

        let crates = crate::loading_db::list_outer_crates_conn(&conn)
            .expect("list seeded outer crates should succeed");
        assert!(crates.iter().any(|c| c.name == "标准木箱-大型"));
        assert!(crates.iter().any(|c| c.crate_type == "flight_case"));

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
    fn calibration_presets_crud_and_manual_mode_is_audited() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        run_migrations(&mut conn).expect("migrations should succeed");

        let seeded = list_calibration_presets_conn(&conn).expect("seeded presets");
        assert!(seeded.len() >= 4);
        assert!(seeded.iter().all(|p| p.is_builtin));

        let created = create_calibration_preset_conn(
            &conn,
            &CalibrationPresetInput {
                name: "现场灰垫 · 自定义".to_string(),
                mat_spec: "900×700 mm 哑光灰垫".to_string(),
                marker_size_mm: 40.0,
                marker_center_dx_mm: 520.0,
                marker_center_dy_mm: 360.0,
                notes: "试制垫".to_string(),
            },
        )
        .expect("create preset");
        assert!(!created.is_builtin);
        assert!((created.marker_center_dx_mm - 520.0).abs() < 1e-6);

        let updated = update_calibration_preset_conn(
            &conn,
            created.id,
            &CalibrationPresetInput {
                name: "现场灰垫 · 修订".to_string(),
                mat_spec: "900×700 mm 哑光灰垫".to_string(),
                marker_size_mm: 80.0,
                marker_center_dx_mm: 700.0,
                marker_center_dy_mm: 480.0,
                notes: String::new(),
            },
        )
        .expect("update preset");
        assert!((updated.marker_size_mm - 80.0).abs() < 1e-6);
        assert_eq!(updated.name, "现场灰垫 · 修订");

        let rejected = create_calibration_preset_conn(
            &conn,
            &CalibrationPresetInput {
                name: "非法边长".to_string(),
                mat_spec: String::new(),
                marker_size_mm: 50.0,
                marker_center_dx_mm: 400.0,
                marker_center_dy_mm: 300.0,
                notes: String::new(),
            },
        );
        assert!(rejected.is_err());

        delete_calibration_preset_conn(&conn, created.id).expect("delete preset");
        assert!(get_calibration_preset_conn(&conn, created.id).is_err());

        let detail = crate::tasks_db::create_task_conn(
            &mut conn,
            &crate::tasks_db::TaskInput {
                artifact_name: "已知尺寸铜镜".to_string(),
                task_code: "PS-CAL-1".to_string(),
                artifact_type: String::new(),
                length_mm: Some(120.0),
                width_mm: Some(80.0),
                height_mm: Some(300.0),
                weight_g: None,
                packaging_level: "grade_2".to_string(),
                status: "draft".to_string(),
                assignee: "标定员".to_string(),
                notes: String::new(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: None,
                equipment_id: None,
            },
        )
        .expect("create task");
        let project_id = detail.project.id;

        let pads = update_capture_project_auto_calibration_conn(
            &conn,
            project_id,
            "marker_pads",
            "custom",
            400.0,
            300.0,
            Some("/tmp/pads_rect.png"),
            Some(800),
            Some(600),
            Some(6.0),
            Some(140),
            Some("{\"success\":true,\"calibration_mode\":\"marker_pads\"}"),
            true,
        )
        .expect("marker pad calibration should persist");
        assert_eq!(pads.calibration_mode, "marker_pads");
        assert!((pads.marker_center_dx_mm - 400.0).abs() < 1e-6);

        let manual = save_capture_project_conn(
            &conn,
            &SaveCaptureProjectInput {
                id: project_id,
                name: detail.project.name.clone(),
                calibration_p1_x_px: Some(10.0),
                calibration_p1_y_px: Some(10.0),
                calibration_p2_x_px: Some(610.0),
                calibration_p2_y_px: Some(10.0),
                calibration_length_mm: Some(100.0),
                px_per_mm: Some(6.0),
                threshold_value: 140,
                foreground_mode: "auto".to_string(),
                offset_mm: 0.0,
                tolerance_mm: 0.5,
                contour_result_json: None,
                manual_control_points_json: None,
                show_base_contour: true,
                show_offset_contour: true,
                show_bbox: true,
                edit_nodes_mode: true,
                calibration_mode: "manual".to_string(),
                board_preset: "custom".to_string(),
                marker_center_dx_mm: 400.0,
                marker_center_dy_mm: 300.0,
                calibration_params_json: None,
                layer_design_json: None,
                nesting_design_json: None,
                three_view_json: None,
            },
        )
        .expect("manual calibration save");
        assert_eq!(manual.calibration_mode, "manual");

        let audited = crate::tasks_db::get_task_detail_conn(&conn, detail.task.id)
            .expect("reload task");
        let cal_logs: Vec<_> = audited
            .audit_logs
            .iter()
            .filter(|log| log.action == "calibration_recorded")
            .collect();
        assert_eq!(cal_logs.len(), 1);
        assert!(cal_logs[0].reason.contains("手动两点"));
        assert_eq!(cal_logs[0].actor, "标定员");

        let _ = save_capture_project_conn(
            &conn,
            &SaveCaptureProjectInput {
                id: project_id,
                name: manual.name.clone(),
                calibration_p1_x_px: Some(10.0),
                calibration_p1_y_px: Some(10.0),
                calibration_p2_x_px: Some(610.0),
                calibration_p2_y_px: Some(10.0),
                calibration_length_mm: Some(100.0),
                px_per_mm: Some(6.0),
                threshold_value: 140,
                foreground_mode: "auto".to_string(),
                offset_mm: 0.0,
                tolerance_mm: 0.5,
                contour_result_json: None,
                manual_control_points_json: None,
                show_base_contour: true,
                show_offset_contour: true,
                show_bbox: true,
                edit_nodes_mode: true,
                calibration_mode: "manual".to_string(),
                board_preset: "custom".to_string(),
                marker_center_dx_mm: 400.0,
                marker_center_dy_mm: 300.0,
                calibration_params_json: None,
                layer_design_json: None,
                nesting_design_json: None,
                three_view_json: None,
            },
        )
        .expect("idempotent save");
        let audited_again = crate::tasks_db::get_task_detail_conn(&conn, detail.task.id)
            .expect("reload task again");
        let cal_logs_again = audited_again
            .audit_logs
            .iter()
            .filter(|log| log.action == "calibration_recorded")
            .count();
        assert_eq!(cal_logs_again, 1);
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
            "auto",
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
                three_view_json: None,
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

        let removed_paths = delete_capture_project_conn(&conn, created.id)
            .expect("delete project should succeed");
        assert!(removed_paths.contains(&"/tmp/sample.png".to_string()));
        assert!(removed_paths.contains(&"/tmp/sample_rectified.png".to_string()));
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

        let ver = run_migrations(&mut conn).expect("upgrade to latest schema should succeed");
        assert_eq!(ver, 20);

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
                unit_price_cny_m2: Some(68.5),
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
        assert_eq!(created.unit_price_cny_m2, Some(68.5));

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
                unit_price_cny_m2: Some(120.0),
            },
        )
        .expect("update material should succeed");

        assert_eq!(updated.material_type, "barrier");
        assert_eq!(updated.status, "retired");
        assert_eq!(updated.thickness_specs_mm, vec![1.0, 2.0]);
        assert_eq!(updated.unit_price_cny_m2, Some(120.0));

        // Invalid pH / empty specs / negative unit price must be rejected.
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
                unit_price_cny_m2: None,
            }
        )
        .is_err());
        assert!(create_material_conn(
            &conn,
            &MaterialInput {
                name: "负单价材料".to_string(),
                material_type: "cushion".to_string(),
                grade: "".to_string(),
                supplier: "".to_string(),
                density_kg_m3: Some(25.0),
                thickness_specs_mm: vec![20.0],
                ph_value: Some(7.0),
                test_report_no: "".to_string(),
                test_report_valid_until: "".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(-10.0),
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
        // 2 seed placeholder cutting profiles + 5 built-in 3D scanner profiles from migration 0017.
        assert_eq!(remaining.len(), 7);
        assert!(remaining.iter().any(|e| e.name == "振动刀-默认"));
        assert!(remaining.iter().any(|e| e.name == "外协-默认"));
        let scanner = remaining
            .iter()
            .find(|e| e.equipment_type == "scanner" && e.name == "POP 4")
            .expect("built-in POP 4 scanner profile should be seeded");
        assert_eq!(scanner.output_format, "none");
    }

    #[test]
    fn task_crud_trial_fittings_material_gate_lock_and_versioning() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        configure_connection(&conn).expect("pragmas should succeed");
        run_migrations(&mut conn).expect("migrations should succeed");

        let materials = list_materials_conn(&conn).expect("list materials");
        let draft_mat = materials
            .iter()
            .find(|m| m.name == "EPE-DEFAULT")
            .expect("built-in draft material");
        assert_eq!(draft_mat.status, "draft");

        let active_mat = create_material_conn(
            &conn,
            &MaterialInput {
                name: "无酸缓冲EVA-定版".to_string(),
                material_type: "cushion".to_string(),
                grade: "EVA-35".to_string(),
                supplier: "文保材料甲".to_string(),
                density_kg_m3: Some(35.0),
                thickness_specs_mm: vec![10.0, 20.0, 30.0],
                ph_value: Some(7.0),
                test_report_no: "ODD-2026-01".to_string(),
                test_report_valid_until: "2029-12-31".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(50.0),
            },
        )
        .expect("create active material");

        let equipment = list_equipment_conn(&conn).expect("list equipment");
        let eq_id = equipment[0].id;

        // 1. Create task bound to unfinalized material
        let created = crate::tasks_db::create_task_conn(
            &mut conn,
            &crate::tasks_db::TaskInput {
                artifact_name: "西周青铜鼎".to_string(),
                task_code: "RP-2026-001".to_string(),
                artifact_type: "青铜器".to_string(),
                length_mm: Some(210.5),
                width_mm: Some(165.0),
                height_mm: Some(90.0),
                weight_g: Some(3200.0),
                packaging_level: "grade_1".to_string(),
                status: "draft".to_string(),
                assignee: "张工".to_string(),
                notes: "双耳脆弱".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: Some(draft_mat.id),
                equipment_id: Some(eq_id),
            },
        )
        .expect("create task should succeed");

        assert_eq!(created.task.version_no, 1);
        assert!(!created.task.is_locked);
        assert_eq!(created.task.material_id, Some(draft_mat.id));
        assert_eq!(created.task.equipment_id, Some(eq_id));
        assert!(created.project.layer_design_json.is_some());
        assert!(created.project.nesting_design_json.is_some());

        // 2. Record trial fitting and apply gap adjustment (+1.5 mm)
        let trial = crate::tasks_db::create_trial_fitting_conn(
            &mut conn,
            &crate::tasks_db::TrialFittingInput {
                task_id: created.task.id,
                fit_rating: "slightly_tight".to_string(),
                gap_adjustment_mm: 1.5,
                notes: "耳部偏紧，增加 1.5mm 外扩".to_string(),
                operator: "李工".to_string(),
            },
        )
        .expect("create trial fitting");
        assert!((trial.gap_adjustment_mm - 1.5).abs() < 1e-6);

        let after_gap =
            crate::tasks_db::apply_trial_gap_adjustment_conn(&mut conn, created.task.id, trial.id)
                .expect("apply gap adjustment");
        assert!((after_gap.project.offset_mm - 1.5).abs() < 1e-6);

        // 3. Finalize with unfinalized material MUST fail without force_unfinalized
        assert!(crate::tasks_db::finalize_task_conn(
            &mut conn,
            &crate::tasks_db::FinalizeTaskInput {
                task_id: created.task.id,
                actor: "张工".to_string(),
                force_unfinalized: false,
                override_reason: "".to_string(),
                acknowledge_yellow: false,
            },
        )
        .is_err());

        // Forced pass with empty reason MUST also fail
        assert!(crate::tasks_db::finalize_task_conn(
            &mut conn,
            &crate::tasks_db::FinalizeTaskInput {
                task_id: created.task.id,
                actor: "张工".to_string(),
                force_unfinalized: true,
                override_reason: " ".to_string(),
                acknowledge_yellow: false,
            },
        )
        .is_err());

        // Forced pass WITH explicit reason succeeds and records audit trail
        let finalized_v1 = crate::tasks_db::finalize_task_conn(
            &mut conn,
            &crate::tasks_db::FinalizeTaskInput {
                task_id: created.task.id,
                actor: "张工".to_string(),
                force_unfinalized: true,
                override_reason: "馆长特批外展应急使用临时垫材".to_string(),
                acknowledge_yellow: false,
            },
        )
        .expect("forced finalize with reason should succeed");

        assert_eq!(finalized_v1.task.status, "finalized");
        assert!(finalized_v1.task.is_locked);
        assert!(finalized_v1.task.finalize_forced);
        assert_eq!(
            finalized_v1.task.finalize_override_reason,
            "馆长特批外展应急使用临时垫材"
        );
        assert!(finalized_v1
            .audit_logs
            .iter()
            .any(|l| l.action == "finalized_forced_unfinalized_material"
                && l.reason.contains("馆长特批")));

        // 4. Locked task MUST reject design mutations & task edits
        assert!(save_capture_project_conn(
            &conn,
            &SaveCaptureProjectInput {
                id: finalized_v1.project.id,
                name: "篡改测试".to_string(),
                calibration_p1_x_px: None,
                calibration_p1_y_px: None,
                calibration_p2_x_px: None,
                calibration_p2_y_px: None,
                calibration_length_mm: None,
                px_per_mm: Some(2.0),
                threshold_value: 128,
                foreground_mode: "auto".to_string(),
                offset_mm: 5.0,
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
                layer_design_json: None,
                nesting_design_json: None,
                three_view_json: None,
            },
        )
        .is_err());

        // Transition finalized -> packed works and remains locked
        let packed_v1 = crate::tasks_db::mark_task_packed_conn(&mut conn, finalized_v1.task.id, "张工")
            .expect("mark packed should succeed");
        assert_eq!(packed_v1.task.status, "packed");
        assert!(packed_v1.task.is_locked);

        // 5. Create new version v2 (unlocked), switch to active material, finalize cleanly
        let v2 = crate::tasks_db::create_task_version_conn(
            &mut conn,
            packed_v1.task.id,
            "张工",
            "更换已定版材料并重新定稿",
            None,
            None,
            None,
            None,
            None,
        )
        .expect("create v2 should succeed");
        assert_eq!(v2.task.version_no, 2);
        assert_eq!(v2.task.status, "designing");
        assert!(!v2.task.is_locked);
        assert_eq!(v2.versions.len(), 2);
        assert!((v2.project.offset_mm - 1.5).abs() < 1e-6);

        let v2_updated = crate::tasks_db::update_task_conn(
            &mut conn,
            v2.task.id,
            &crate::tasks_db::TaskInput {
                artifact_name: "西周青铜鼎".to_string(),
                task_code: "RP-2026-001".to_string(),
                artifact_type: "青铜器".to_string(),
                length_mm: Some(210.5),
                width_mm: Some(165.0),
                height_mm: Some(90.0),
                weight_g: Some(3200.0),
                packaging_level: "grade_1".to_string(),
                status: "trial_pending".to_string(),
                assignee: "张工".to_string(),
                notes: "更换定版材料".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: Some(active_mat.id),
                equipment_id: Some(eq_id),
            },
        )
        .expect("update v2 should succeed");

        let v2_finalized = crate::tasks_db::finalize_task_conn(
            &mut conn,
            &crate::tasks_db::FinalizeTaskInput {
                task_id: v2_updated.task.id,
                actor: "张工".to_string(),
                force_unfinalized: false,
                override_reason: "".to_string(),
                acknowledge_yellow: false,
            },
        )
        .expect("finalize v2 with active material should succeed without force");
        assert_eq!(v2_finalized.task.status, "finalized");
        assert!(v2_finalized.task.is_locked);
        assert!(!v2_finalized.task.finalize_forced);
        assert_eq!(v2_finalized.task.finalized_material_name, "无酸缓冲EVA-定版");
    }

    #[test]
    fn box_design_persists_locks_on_finalize_and_inherits_on_new_version() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        run_migrations(&mut conn).expect("migrations should succeed");

        let active_mat = create_material_conn(
            &conn,
            &MaterialInput {
                name: "无酸EPE-定版".to_string(),
                material_type: "cushion".to_string(),
                grade: "EPE-30".to_string(),
                supplier: "馆方库".to_string(),
                density_kg_m3: Some(30.0),
                thickness_specs_mm: vec![20.0, 30.0],
                ph_value: Some(7.0),
                test_report_no: "RP-LAB-100".to_string(),
                test_report_valid_until: "2028-12-31".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(42.0),
            },
        )
        .expect("create active material");

        let created = crate::tasks_db::create_task_conn(
            &mut conn,
            &crate::tasks_db::TaskInput {
                artifact_name: "明代青花梅瓶".to_string(),
                task_code: "RP-BOX-001".to_string(),
                artifact_type: "陶瓷器".to_string(),
                length_mm: Some(260.0),
                width_mm: Some(260.0),
                height_mm: Some(380.0),
                weight_g: Some(8500.0),
                packaging_level: "grade_1".to_string(),
                status: "designing".to_string(),
                assignee: "李工".to_string(),
                notes: "".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: Some(active_mat.id),
                equipment_id: None,
            },
        )
        .expect("create task");
        assert!(!created.task.has_box_design);

        // Save box design (liner 300x200x120 + buffer 20 + wall 10 => inner 340x240x160, outer 360x260x180)
        let saved = crate::tasks_db::save_task_box_design_conn(
            &mut conn,
            created.task.id,
            &crate::tasks_db::SaveTaskBoxDesignPayload {
                box_design_json: r#"{"unit":"mm","outer_mm":{"length_mm":360,"width_mm":260,"height_mm":180}}"#
                    .to_string(),
                unit_outer_length_mm: 360.0,
                unit_outer_width_mm: 260.0,
                unit_outer_height_mm: 180.0,
                unit_inner_length_mm: 340.0,
                unit_inner_width_mm: 240.0,
                unit_inner_height_mm: 160.0,
                box_type: "clamshell_case".to_string(),
                label_orientation: "keep_flat".to_string(),
                label_fragile: true,
                actor: "李工".to_string(),
            },
        )
        .expect("save box design should succeed");

        assert!(saved.task.has_box_design);
        assert_eq!(saved.task.unit_outer_length_mm, Some(360.0));
        assert_eq!(saved.task.unit_outer_width_mm, Some(260.0));
        assert_eq!(saved.task.unit_outer_height_mm, Some(180.0));
        assert_eq!(saved.task.unit_inner_length_mm, Some(340.0));
        assert_eq!(saved.task.box_type, "clamshell_case");
        assert_eq!(saved.task.label_orientation, "keep_flat");
        assert!(saved.task.label_fragile);
        assert!(saved
            .audit_logs
            .iter()
            .any(|l| l.action == "box_design_saved"));

        // Finalize & lock v1
        let locked = crate::tasks_db::finalize_task_conn(
            &mut conn,
            &crate::tasks_db::FinalizeTaskInput {
                task_id: saved.task.id,
                actor: "李工".to_string(),
                force_unfinalized: false,
                override_reason: "".to_string(),
                acknowledge_yellow: false,
            },
        )
        .expect("finalize v1");
        assert!(locked.task.is_locked);

        // Attempting to change box calculation on locked task MUST fail
        let lock_err = crate::tasks_db::save_task_box_design_conn(
            &mut conn,
            locked.task.id,
            &crate::tasks_db::SaveTaskBoxDesignPayload {
                box_design_json: "{}".to_string(),
                unit_outer_length_mm: 390.0,
                unit_outer_width_mm: 290.0,
                unit_outer_height_mm: 200.0,
                unit_inner_length_mm: 370.0,
                unit_inner_width_mm: 270.0,
                unit_inner_height_mm: 180.0,
                box_type: "clamshell_case".to_string(),
                label_orientation: "this_way_up".to_string(),
                label_fragile: true,
                actor: "李工".to_string(),
            },
        )
        .expect_err("locked task must reject box design edits");
        assert!(lock_err.contains("已定稿锁定"));

        // Create v2: inherits box design & label settings, unlocked for further edits
        let v2 = crate::tasks_db::create_task_version_conn(
            &mut conn,
            locked.task.id,
            "李工",
            "调整缓冲余量",
            None,
            None,
            None,
            None,
            None,
        )
        .expect("create v2");
        assert!(!v2.task.is_locked);
        assert_eq!(v2.task.version_no, 2);
        assert_eq!(v2.task.unit_outer_length_mm, Some(360.0));
        assert_eq!(v2.task.box_type, "clamshell_case");
        assert_eq!(v2.task.label_orientation, "keep_flat");

        let v2_saved = crate::tasks_db::save_task_box_design_conn(
            &mut conn,
            v2.task.id,
            &crate::tasks_db::SaveTaskBoxDesignPayload {
                box_design_json: r#"{"unit":"mm","outer_mm":{"length_mm":390,"width_mm":290,"height_mm":210}}"#
                    .to_string(),
                unit_outer_length_mm: 390.0,
                unit_outer_width_mm: 290.0,
                unit_outer_height_mm: 210.0,
                unit_inner_length_mm: 370.0,
                unit_inner_width_mm: 270.0,
                unit_inner_height_mm: 190.0,
                box_type: "wooden_crate".to_string(),
                label_orientation: "this_way_up".to_string(),
                label_fragile: false,
                actor: "李工".to_string(),
            },
        )
        .expect("v2 box design update should succeed");
        assert_eq!(v2_saved.task.unit_outer_length_mm, Some(390.0));
        assert_eq!(v2_saved.task.box_type, "wooden_crate");
        assert!(!v2_saved.task.label_fragile);
    }

    #[test]
    fn three_view_photos_and_orientation_record_persist_and_clone() {
        let mut conn = Connection::open_in_memory().expect("open in-memory db");
        run_migrations(&mut conn).expect("migrations");

        let mats = list_materials_conn(&conn).expect("list mats");
        let mat_id = mats[0].id;
        // Mark material active so finalization succeeds cleanly
        conn.execute(
            "UPDATE materials SET status = 'active' WHERE id = ?1",
            params![mat_id],
        )
        .expect("activate mat");

        let created = crate::tasks_db::create_task_conn(
            &mut conn,
            &crate::tasks_db::TaskInput {
                artifact_name: "青花梅瓶".to_string(),
                task_code: "PS-3V-01".to_string(),
                artifact_type: "陶瓷器".to_string(),
                length_mm: Some(100.0),
                width_mm: Some(80.0),
                height_mm: Some(120.0),
                weight_g: Some(850.0),
                packaging_level: "grade_1".to_string(),
                status: "designing".to_string(),
                assignee: "王修复师".to_string(),
                notes: "器颈较细，需分层随型与支撑块".to_string(),
                orientation_notes: "正立摆放，器口朝上，彩绘面朝前".to_string(),
                orientation_decided_by: "王修复师（文保科技部）".to_string(),
                material_id: Some(mat_id),
                equipment_id: None,
            },
        )
        .expect("create task with orientation");

        assert_eq!(
            created.task.orientation_notes,
            "正立摆放，器口朝上，彩绘面朝前"
        );
        assert_eq!(
            created.task.orientation_decided_by,
            "王修复师（文保科技部）"
        );

        let with_orient_photo = crate::tasks_db::update_task_orientation_photo_conn(
            &conn,
            created.task.id,
            "/tmp/orientation_v1.png",
            "orientation_v1.png",
        )
        .expect("upload orientation photo");
        assert_eq!(
            with_orient_photo.task.orientation_photo_filename.as_deref(),
            Some("orientation_v1.png")
        );

        // Attach front & side view photos + three_view_json to bound capture_project
        let pid = created.project.id;
        update_capture_project_view_photo_conn(
            &conn,
            pid,
            "front",
            "/tmp/front_v1.png",
            "front_v1.png",
            800,
            600,
        )
        .expect("front view photo");
        let after_side = update_capture_project_view_photo_conn(
            &conn,
            pid,
            "side",
            "/tmp/side_v1.png",
            "side_v1.png",
            800,
            600,
        )
        .expect("side view photo");
        assert_eq!(
            after_side.front_photo_filename.as_deref(),
            Some("front_v1.png")
        );
        assert_eq!(
            after_side.side_photo_filename.as_deref(),
            Some("side_v1.png")
        );

        conn.execute(
            "UPDATE capture_projects SET three_view_json = ?1 WHERE id = ?2",
            params![r#"{"front":{"pxPerMm":4.0},"side":{"pxPerMm":4.0}}"#, pid],
        )
        .expect("set three_view_json");

        // Finalize v1 -> orientation photo edits must be blocked while locked
        let locked = crate::tasks_db::finalize_task_conn(
            &mut conn,
            &crate::tasks_db::FinalizeTaskInput {
                task_id: created.task.id,
                actor: "王修复师".to_string(),
                force_unfinalized: false,
                override_reason: "".to_string(),
                acknowledge_yellow: false,
            },
        )
        .expect("finalize v1");
        assert!(locked.task.is_locked);
        assert!(crate::tasks_db::clear_task_orientation_photo_conn(&conn, locked.task.id).is_err());

        // Clone v2 -> inherits three-view photos, three_view_json, and orientation record
        let v2 = crate::tasks_db::create_task_version_conn(
            &mut conn,
            locked.task.id,
            "王修复师",
            "微调支撑块位置",
            None,
            None,
            Some("/tmp/front_v2.png"),
            Some("/tmp/side_v2.png"),
            Some("/tmp/orientation_v2.png"),
        )
        .expect("create v2");
        assert_eq!(v2.task.version_no, 2);
        assert_eq!(v2.task.orientation_notes, "正立摆放，器口朝上，彩绘面朝前");
        assert_eq!(v2.task.orientation_decided_by, "王修复师（文保科技部）");
        assert_eq!(
            v2.task.orientation_photo_path.as_deref(),
            Some("/tmp/orientation_v2.png")
        );
        assert_eq!(
            v2.project.front_photo_path.as_deref(),
            Some("/tmp/front_v2.png")
        );
        assert_eq!(
            v2.project.side_photo_path.as_deref(),
            Some("/tmp/side_v2.png")
        );
        assert!(v2
            .project
            .three_view_json
            .as_deref()
            .unwrap_or("")
            .contains("pxPerMm"));
    }
}
