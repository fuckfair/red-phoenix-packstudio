use crate::db::{
    create_equipment_conn, create_material_conn, get_capture_project_conn, get_equipment_conn,
    get_material_conn, list_equipment_conn, list_materials_conn, CaptureProject, EquipmentInput,
    EquipmentProfile, MaterialInput, MaterialProfile,
};
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct PackagingTask {
    pub id: i64,
    pub task_uid: String,
    pub task_group_uid: String,
    pub version_no: i64,
    pub parent_task_id: Option<i64>,
    pub artifact_name: String,
    pub task_code: String,
    pub artifact_type: String,
    pub length_mm: Option<f64>,
    pub width_mm: Option<f64>,
    pub height_mm: Option<f64>,
    pub weight_g: Option<f64>,
    pub packaging_level: String,
    pub status: String,
    pub assignee: String,
    pub notes: String,
    pub capture_project_id: i64,
    pub material_id: Option<i64>,
    pub equipment_id: Option<i64>,
    pub is_locked: bool,
    pub finalized_at: Option<String>,
    pub finalized_by: String,
    pub finalized_material_name: String,
    pub finalized_material_status: String,
    pub finalize_forced: bool,
    pub finalize_override_reason: String,
    pub box_design_json: Option<String>,
    pub unit_outer_length_mm: Option<f64>,
    pub unit_outer_width_mm: Option<f64>,
    pub unit_outer_height_mm: Option<f64>,
    pub unit_inner_length_mm: Option<f64>,
    pub unit_inner_width_mm: Option<f64>,
    pub unit_inner_height_mm: Option<f64>,
    pub box_type: String,
    pub label_orientation: String,
    pub label_fragile: bool,
    pub material_area_mm2: Option<f64>,
    pub material_cost_cny: Option<f64>,
    pub material_unit_price_cny_m2: Option<f64>,
    pub cost_material_name: String,
    pub cost_sheet_thickness_mm: Option<f64>,
    pub cost_source_batch_id: Option<i64>,
    pub cost_source_batch_code: String,
    pub cost_updated_at: Option<String>,
    pub orientation_notes: String,
    pub orientation_decided_by: String,
    pub orientation_photo_path: Option<String>,
    pub orientation_photo_filename: Option<String>,
    pub created_at: String,
    pub updated_at: String,
    // Enriched summary fields joined from capture_projects / materials / equipment / trial_fitting_records
    pub has_photo: bool,
    pub has_contour: bool,
    pub has_layer_plan: bool,
    pub has_nesting: bool,
    pub has_box_design: bool,
    pub trial_count: i64,
    pub material_name: Option<String>,
    pub material_status: Option<String>,
    pub equipment_name: Option<String>,
    /// Explicit capture-page mode. NULL means infer from photos / scan models.
    #[serde(default)]
    pub capture_mode: Option<String>,
    #[serde(default)]
    pub has_scan_model: bool,
}

#[derive(Debug, Clone)]
pub struct SaveTaskBoxDesignPayload {
    pub box_design_json: String,
    pub unit_outer_length_mm: f64,
    pub unit_outer_width_mm: f64,
    pub unit_outer_height_mm: f64,
    pub unit_inner_length_mm: f64,
    pub unit_inner_width_mm: f64,
    pub unit_inner_height_mm: f64,
    pub box_type: String,
    pub label_orientation: String,
    pub label_fragile: bool,
    pub actor: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct TaskInput {
    pub artifact_name: String,
    pub task_code: String,
    #[serde(default)]
    pub artifact_type: String,
    pub length_mm: Option<f64>,
    pub width_mm: Option<f64>,
    pub height_mm: Option<f64>,
    pub weight_g: Option<f64>,
    #[serde(default = "default_packaging_level")]
    pub packaging_level: String,
    #[serde(default = "default_task_status")]
    pub status: String,
    #[serde(default)]
    pub assignee: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub orientation_notes: String,
    #[serde(default)]
    pub orientation_decided_by: String,
    pub material_id: Option<i64>,
    pub equipment_id: Option<i64>,
}

fn default_packaging_level() -> String {
    "grade_2".to_string()
}

fn default_task_status() -> String {
    "draft".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TrialFittingRecord {
    pub id: i64,
    pub task_id: i64,
    pub recorded_at: String,
    pub fit_rating: String,
    pub gap_adjustment_mm: f64,
    pub notes: String,
    pub operator: String,
    pub photo_path: Option<String>,
    pub photo_filename: Option<String>,
    pub created_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct TrialFittingInput {
    pub task_id: i64,
    pub fit_rating: String,
    pub gap_adjustment_mm: f64,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub operator: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TaskAuditLog {
    pub id: i64,
    pub task_id: i64,
    pub action: String,
    pub actor: String,
    pub material_name: String,
    pub material_status: String,
    pub reason: String,
    pub details_json: Option<String>,
    pub created_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct FinalizeTaskInput {
    pub task_id: i64,
    #[serde(default)]
    pub actor: String,
    #[serde(default)]
    pub force_unfinalized: bool,
    #[serde(default)]
    pub override_reason: String,
    /// Yellow checklist items may proceed only after the operator confirms and leaves a trace.
    #[serde(default)]
    pub acknowledge_yellow: bool,
}

#[derive(Debug, Clone, Serialize)]
pub struct TaskDetail {
    pub task: PackagingTask,
    pub project: CaptureProject,
    pub material: Option<MaterialProfile>,
    pub equipment: Option<EquipmentProfile>,
    pub trial_fittings: Vec<TrialFittingRecord>,
    pub audit_logs: Vec<TaskAuditLog>,
    pub versions: Vec<PackagingTask>,
}

#[derive(Debug, Clone)]
pub struct DeletedTaskFiles {
    pub photo_path: Option<String>,
    pub rectified_photo_path: Option<String>,
    pub front_photo_path: Option<String>,
    pub side_photo_path: Option<String>,
    pub orientation_photo_path: Option<String>,
    pub trial_photo_paths: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct ImportedTrialRecord {
    pub recorded_at: String,
    pub fit_rating: String,
    pub gap_adjustment_mm: f64,
    pub notes: String,
    pub operator: String,
    pub photo_path: Option<String>,
    pub photo_filename: Option<String>,
}

#[derive(Debug, Clone)]
pub struct ImportedAuditLogRecord {
    pub action: String,
    pub actor: String,
    pub material_name: String,
    pub material_status: String,
    pub reason: String,
    pub details_json: Option<String>,
    pub created_at: String,
}

#[derive(Debug, Clone)]
pub struct ImportedTaskPackage {
    pub task_uid: String,
    pub task_group_uid: String,
    pub version_no: i64,
    pub artifact_name: String,
    pub task_code: String,
    pub artifact_type: String,
    pub length_mm: Option<f64>,
    pub width_mm: Option<f64>,
    pub height_mm: Option<f64>,
    pub weight_g: Option<f64>,
    pub packaging_level: String,
    pub status: String,
    pub assignee: String,
    pub notes: String,
    pub is_locked: bool,
    pub finalized_at: Option<String>,
    pub finalized_by: String,
    pub finalized_material_name: String,
    pub finalized_material_status: String,
    pub finalize_forced: bool,
    pub finalize_override_reason: String,
    pub box_design_json: Option<String>,
    pub unit_outer_length_mm: Option<f64>,
    pub unit_outer_width_mm: Option<f64>,
    pub unit_outer_height_mm: Option<f64>,
    pub unit_inner_length_mm: Option<f64>,
    pub unit_inner_width_mm: Option<f64>,
    pub unit_inner_height_mm: Option<f64>,
    pub box_type: String,
    pub label_orientation: String,
    pub label_fragile: bool,
    pub material_area_mm2: Option<f64>,
    pub material_cost_cny: Option<f64>,
    pub material_unit_price_cny_m2: Option<f64>,
    pub cost_material_name: String,
    pub cost_sheet_thickness_mm: Option<f64>,
    pub cost_source_batch_code: String,
    pub cost_updated_at: Option<String>,
    pub orientation_notes: String,
    pub orientation_decided_by: String,
    pub orientation_photo_path: Option<String>,
    pub orientation_photo_filename: Option<String>,
    pub project_name: String,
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
    pub material_snapshot: Option<MaterialInput>,
    pub equipment_snapshot: Option<EquipmentInput>,
    pub trial_fittings: Vec<ImportedTrialRecord>,
    pub audit_logs: Vec<ImportedAuditLogRecord>,
    pub source_filename: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct ImportTaskPackageOutcome {
    pub detail: TaskDetail,
    pub material_created: bool,
    pub equipment_created: bool,
    pub uid_reassigned: bool,
}

const TASK_SELECT_SQL: &str = "
    SELECT
        t.id,
        t.task_uid,
        t.task_group_uid,
        t.version_no,
        t.parent_task_id,
        t.artifact_name,
        t.task_code,
        t.artifact_type,
        t.length_mm,
        t.width_mm,
        t.height_mm,
        t.weight_g,
        t.packaging_level,
        t.status,
        t.assignee,
        t.notes,
        t.capture_project_id,
        t.material_id,
        t.equipment_id,
        t.is_locked,
        t.finalized_at,
        t.finalized_by,
        t.finalized_material_name,
        t.finalized_material_status,
        t.finalize_forced,
        t.finalize_override_reason,
        t.box_design_json,
        t.unit_outer_length_mm,
        t.unit_outer_width_mm,
        t.unit_outer_height_mm,
        t.unit_inner_length_mm,
        t.unit_inner_width_mm,
        t.unit_inner_height_mm,
        t.box_type,
        t.label_orientation,
        t.label_fragile,
        t.material_area_mm2,
        t.material_cost_cny,
        t.material_unit_price_cny_m2,
        t.cost_material_name,
        t.cost_sheet_thickness_mm,
        t.cost_source_batch_id,
        t.cost_source_batch_code,
        t.cost_updated_at,
        t.orientation_notes,
        t.orientation_decided_by,
        t.orientation_photo_path,
        t.orientation_photo_filename,
        t.created_at,
        t.updated_at,
        CASE WHEN cp.photo_path IS NOT NULL AND cp.photo_path != '' THEN 1 ELSE 0 END AS has_photo,
        CASE WHEN cp.contour_result_json IS NOT NULL AND cp.contour_result_json != '' THEN 1 ELSE 0 END AS has_contour,
        CASE WHEN cp.layer_design_json IS NOT NULL AND cp.layer_design_json LIKE '%\"layers\":%' THEN 1 ELSE 0 END AS has_layer_plan,
        CASE WHEN cp.nesting_design_json IS NOT NULL AND cp.nesting_design_json LIKE '%\"sheets\":%' THEN 1 ELSE 0 END AS has_nesting,
        CASE WHEN t.unit_outer_length_mm IS NOT NULL AND t.unit_outer_width_mm IS NOT NULL AND t.unit_outer_height_mm IS NOT NULL THEN 1 ELSE 0 END AS has_box_design,
        (SELECT COUNT(*) FROM trial_fitting_records tr WHERE tr.task_id = t.id) AS trial_count,
        m.name AS material_name,
        m.status AS material_status,
        eq.name AS equipment_name,
        t.capture_mode AS capture_mode,
        CASE WHEN EXISTS (
            SELECT 1 FROM task_scan_models sm WHERE sm.task_id = t.id
        ) THEN 1 ELSE 0 END AS has_scan_model
    FROM packaging_tasks t
    LEFT JOIN capture_projects cp ON cp.id = t.capture_project_id
    LEFT JOIN materials m ON m.id = t.material_id
    LEFT JOIN equipment_profiles eq ON eq.id = t.equipment_id
";

fn row_to_task(row: &Row<'_>) -> rusqlite::Result<PackagingTask> {
    Ok(PackagingTask {
        id: row.get(0)?,
        task_uid: row.get(1)?,
        task_group_uid: row.get(2)?,
        version_no: row.get(3)?,
        parent_task_id: row.get(4)?,
        artifact_name: row.get(5)?,
        task_code: row.get(6)?,
        artifact_type: row.get(7)?,
        length_mm: row.get(8)?,
        width_mm: row.get(9)?,
        height_mm: row.get(10)?,
        weight_g: row.get(11)?,
        packaging_level: row.get(12)?,
        status: row.get(13)?,
        assignee: row.get(14)?,
        notes: row.get(15)?,
        capture_project_id: row.get(16)?,
        material_id: row.get(17)?,
        equipment_id: row.get(18)?,
        is_locked: row.get::<_, i64>(19)? != 0,
        finalized_at: row.get(20)?,
        finalized_by: row.get(21)?,
        finalized_material_name: row.get(22)?,
        finalized_material_status: row.get(23)?,
        finalize_forced: row.get::<_, i64>(24)? != 0,
        finalize_override_reason: row.get(25)?,
        box_design_json: row.get(26)?,
        unit_outer_length_mm: row.get(27)?,
        unit_outer_width_mm: row.get(28)?,
        unit_outer_height_mm: row.get(29)?,
        unit_inner_length_mm: row.get(30)?,
        unit_inner_width_mm: row.get(31)?,
        unit_inner_height_mm: row.get(32)?,
        box_type: row.get(33)?,
        label_orientation: row.get(34)?,
        label_fragile: row.get::<_, i64>(35)? != 0,
        material_area_mm2: row.get(36)?,
        material_cost_cny: row.get(37)?,
        material_unit_price_cny_m2: row.get(38)?,
        cost_material_name: row.get(39)?,
        cost_sheet_thickness_mm: row.get(40)?,
        cost_source_batch_id: row.get(41)?,
        cost_source_batch_code: row.get(42)?,
        cost_updated_at: row.get(43)?,
        orientation_notes: row.get(44)?,
        orientation_decided_by: row.get(45)?,
        orientation_photo_path: row.get(46)?,
        orientation_photo_filename: row.get(47)?,
        created_at: row.get(48)?,
        updated_at: row.get(49)?,
        has_photo: row.get::<_, i64>(50)? != 0,
        has_contour: row.get::<_, i64>(51)? != 0,
        has_layer_plan: row.get::<_, i64>(52)? != 0,
        has_nesting: row.get::<_, i64>(53)? != 0,
        has_box_design: row.get::<_, i64>(54)? != 0,
        trial_count: row.get(55)?,
        material_name: row.get(56)?,
        material_status: row.get(57)?,
        equipment_name: row.get(58)?,
        capture_mode: row.get(59)?,
        has_scan_model: row.get::<_, i64>(60)? != 0,
    })
}

pub(crate) fn set_task_capture_mode_conn(
    conn: &Connection,
    task_id: i64,
    mode: &str,
) -> Result<PackagingTask, String> {
    let normalized = match mode.trim() {
        "photo" | "scan" => mode.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的取型方式：{other}（仅支持 photo / scan）"
            ))
        }
    };
    let updated = conn
        .execute(
            "UPDATE packaging_tasks SET capture_mode = ?1 WHERE id = ?2",
            params![normalized, task_id],
        )
        .map_err(|err| format!("failed to save capture mode for task {task_id}: {err}"))?;
    if updated == 0 {
        return Err(format!("任务不存在 (id={task_id})"));
    }
    get_task_conn(conn, task_id)
}

fn row_to_trial_fitting(row: &Row<'_>) -> rusqlite::Result<TrialFittingRecord> {
    Ok(TrialFittingRecord {
        id: row.get(0)?,
        task_id: row.get(1)?,
        recorded_at: row.get(2)?,
        fit_rating: row.get(3)?,
        gap_adjustment_mm: row.get(4)?,
        notes: row.get(5)?,
        operator: row.get(6)?,
        photo_path: row.get(7)?,
        photo_filename: row.get(8)?,
        created_at: row.get(9)?,
    })
}

fn row_to_audit_log(row: &Row<'_>) -> rusqlite::Result<TaskAuditLog> {
    Ok(TaskAuditLog {
        id: row.get(0)?,
        task_id: row.get(1)?,
        action: row.get(2)?,
        actor: row.get(3)?,
        material_name: row.get(4)?,
        material_status: row.get(5)?,
        reason: row.get(6)?,
        details_json: row.get(7)?,
        created_at: row.get(8)?,
    })
}

fn generate_uid(conn: &Connection) -> Result<String, String> {
    let raw: String = conn
        .query_row("SELECT lower(hex(randomblob(16)))", [], |r| r.get(0))
        .map_err(|err| format!("failed to generate task uid: {err}"))?;
    if raw.len() == 32 {
        Ok(format!(
            "{}-{}-{}-{}-{}",
            &raw[0..8],
            &raw[8..12],
            &raw[12..16],
            &raw[16..20],
            &raw[20..32]
        ))
    } else {
        Ok(raw)
    }
}

struct ValidatedTaskInput {
    artifact_name: String,
    task_code: String,
    artifact_type: String,
    length_mm: Option<f64>,
    width_mm: Option<f64>,
    height_mm: Option<f64>,
    weight_g: Option<f64>,
    packaging_level: String,
    status: String,
    assignee: String,
    notes: String,
    orientation_notes: String,
    orientation_decided_by: String,
    material_id: Option<i64>,
    equipment_id: Option<i64>,
}

fn validate_optional_positive(value: Option<f64>, field_label: &str) -> Result<Option<f64>, String> {
    match value {
        Some(v) => {
            if !v.is_finite() || v <= 0.0 {
                return Err(format!("{field_label}必须为大于 0 的数值"));
            }
            Ok(Some((v * 1000.0).round() / 1000.0))
        }
        None => Ok(None),
    }
}

fn validate_task_input(input: &TaskInput) -> Result<ValidatedTaskInput, String> {
    let artifact_name = input.artifact_name.trim();
    if artifact_name.is_empty() {
        return Err("文物名称不能为空".to_string());
    }
    let task_code = input.task_code.trim();
    if task_code.is_empty() {
        return Err("文物/任务编号不能为空".to_string());
    }

    let packaging_level = match input.packaging_level.trim() {
        "grade_1" | "grade_2" | "grade_3" | "custom" => input.packaging_level.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的包装等级：{other}（仅支持 grade_1/grade_2/grade_3/custom）"
            ))
        }
    };

    let status = match input.status.trim() {
        "draft" | "designing" | "trial_pending" | "finalized" | "packed" => {
            input.status.trim().to_string()
        }
        other => {
            return Err(format!(
                "不支持的任务状态：{other}（仅支持 draft/designing/trial_pending/finalized/packed）"
            ))
        }
    };

    Ok(ValidatedTaskInput {
        artifact_name: artifact_name.to_string(),
        task_code: task_code.to_string(),
        artifact_type: input.artifact_type.trim().to_string(),
        length_mm: validate_optional_positive(input.length_mm, "长度 (mm)")?,
        width_mm: validate_optional_positive(input.width_mm, "宽度 (mm)")?,
        height_mm: validate_optional_positive(input.height_mm, "高度 (mm)")?,
        weight_g: validate_optional_positive(input.weight_g, "重量 (g)")?,
        packaging_level,
        status,
        assignee: input.assignee.trim().to_string(),
        notes: input.notes.trim().to_string(),
        orientation_notes: input.orientation_notes.trim().to_string(),
        orientation_decided_by: input.orientation_decided_by.trim().to_string(),
        material_id: input.material_id,
        equipment_id: input.equipment_id,
    })
}

fn resolve_default_material_id(conn: &Connection, requested: Option<i64>) -> Result<Option<i64>, String> {
    if let Some(mid) = requested {
        let exists: bool = conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM materials WHERE id = ?1)",
                params![mid],
                |r| r.get(0),
            )
            .map_err(|err| format!("failed to verify material id {mid}: {err}"))?;
        if !exists {
            return Err(format!("所选材料档案不存在 (id={mid})"));
        }
        return Ok(Some(mid));
    }
    let default_id: Option<i64> = conn
        .query_row(
            "SELECT id FROM materials
             ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END,
                      CASE WHEN name = 'EPE-DEFAULT' THEN 0 ELSE 1 END,
                      id ASC
             LIMIT 1",
            [],
            |r| r.get(0),
        )
        .optional()
        .map_err(|err| format!("failed to pick default material: {err}"))?;
    Ok(default_id)
}

fn resolve_default_equipment_id(
    conn: &Connection,
    requested: Option<i64>,
) -> Result<Option<i64>, String> {
    if let Some(eid) = requested {
        let exists: bool = conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM equipment_profiles WHERE id = ?1)",
                params![eid],
                |r| r.get(0),
            )
            .map_err(|err| format!("failed to verify equipment id {eid}: {err}"))?;
        if !exists {
            return Err(format!("所选设备档案不存在 (id={eid})"));
        }
        return Ok(Some(eid));
    }
    let default_id: Option<i64> = conn
        .query_row(
            "SELECT id FROM equipment_profiles
             WHERE equipment_type != 'scanner'
             ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END,
                      CASE WHEN name = '振动刀-默认' THEN 0 ELSE 1 END,
                      id ASC
             LIMIT 1",
            [],
            |r| r.get(0),
        )
        .optional()
        .map_err(|err| format!("failed to pick default equipment: {err}"))?;
    Ok(default_id)
}

fn build_synced_layer_design_json(
    existing_json: Option<&str>,
    material_id: Option<i64>,
    height_mm: Option<f64>,
    default_sheet_thickness_mm: f64,
) -> Option<String> {
    let mut obj = existing_json
        .and_then(|s| serde_json::from_str::<Value>(s).ok())
        .and_then(|v| v.as_object().cloned())
        .unwrap_or_else(|| {
            let mut map = serde_json::Map::new();
            map.insert(
                "artifact_height_mm".to_string(),
                json!(height_mm.unwrap_or(90.0)),
            );
            map.insert(
                "sheet_thickness_mm".to_string(),
                json!(default_sheet_thickness_mm),
            );
            map.insert("export_mode".to_string(), json!("multi_layer"));
            map.insert("plan".to_string(), Value::Null);
            map
        });

    obj.insert(
        "material_id".to_string(),
        match material_id {
            Some(id) => json!(id),
            None => Value::Null,
        },
    );
    // If no layer plan exists yet and task specifies artifact height_mm, keep it aligned.
    if obj.get("plan").map(|v| v.is_null()).unwrap_or(true) {
        if let Some(h) = height_mm {
            obj.insert("artifact_height_mm".to_string(), json!(h));
        }
    }
    serde_json::to_string(&Value::Object(obj)).ok()
}

fn build_synced_nesting_design_json(
    existing_json: Option<&str>,
    equipment_id: Option<i64>,
) -> Option<String> {
    let mut obj = existing_json
        .and_then(|s| serde_json::from_str::<Value>(s).ok())
        .and_then(|v| v.as_object().cloned())
        .unwrap_or_else(|| {
            let mut map = serde_json::Map::new();
            map.insert("sheet_length_mm".to_string(), json!(1200.0));
            map.insert("sheet_width_mm".to_string(), json!(1000.0));
            map.insert("margin_mm".to_string(), json!(10.0));
            map.insert("part_gap_mm".to_string(), json!(10.0));
            map.insert("allow_rotation".to_string(), json!(true));
            map.insert("result".to_string(), Value::Null);
            map
        });

    obj.insert(
        "equipment_id".to_string(),
        match equipment_id {
            Some(id) => json!(id),
            None => Value::Null,
        },
    );
    serde_json::to_string(&Value::Object(obj)).ok()
}

pub(crate) fn ensure_capture_project_unlocked(
    conn: &Connection,
    project_id: i64,
) -> Result<(), String> {
    let locked: Option<(i64, String, i64)> = conn
        .query_row(
            "SELECT is_locked, task_code, version_no FROM packaging_tasks WHERE capture_project_id = ?1",
            params![project_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()
        .map_err(|err| format!("failed to check task lock for project {project_id}: {err}"))?;

    if let Some((is_locked, task_code, version_no)) = locked {
        if is_locked != 0 {
            return Err(format!(
                "任务 {task_code} (v{version_no}) 已定稿并锁定设计，不能直接修改；如需修改请先新建版本。"
            ));
        }
    }
    Ok(())
}

pub(crate) fn sync_task_from_capture_project_conn(
    conn: &Connection,
    project_id: i64,
    layer_design_json: Option<&str>,
    nesting_design_json: Option<&str>,
    promote_draft_to_designing: bool,
) -> Result<(), String> {
    let task_row: Option<(i64, String, Option<i64>, Option<i64>)> = conn
        .query_row(
            "SELECT id, status, material_id, equipment_id FROM packaging_tasks WHERE capture_project_id = ?1",
            params![project_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .optional()
        .map_err(|err| format!("failed to query bound task for project {project_id}: {err}"))?;

    let Some((task_id, current_status, current_mat_id, current_eq_id)) = task_row else {
        return Ok(());
    };

    let parsed_mat_id = layer_design_json
        .and_then(|s| serde_json::from_str::<Value>(s).ok())
        .and_then(|v| v.get("material_id").and_then(|id| id.as_i64()));
    let next_mat_id = match parsed_mat_id {
        Some(mid) => {
            let exists: bool = conn
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM materials WHERE id = ?1)",
                    params![mid],
                    |r| r.get(0),
                )
                .unwrap_or(false);
            if exists { Some(mid) } else { current_mat_id }
        }
        None => current_mat_id,
    };

    let parsed_eq_id = nesting_design_json
        .and_then(|s| serde_json::from_str::<Value>(s).ok())
        .and_then(|v| v.get("equipment_id").and_then(|id| id.as_i64()));
    let next_eq_id = match parsed_eq_id {
        Some(eid) => {
            let exists: bool = conn
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM equipment_profiles WHERE id = ?1)",
                    params![eid],
                    |r| r.get(0),
                )
                .unwrap_or(false);
            if exists { Some(eid) } else { current_eq_id }
        }
        None => current_eq_id,
    };

    let next_status = if promote_draft_to_designing && current_status == "draft" {
        "designing"
    } else {
        current_status.as_str()
    };

    conn.execute(
        "UPDATE packaging_tasks
         SET material_id = ?1,
             equipment_id = ?2,
             status = ?3,
             updated_at = datetime('now')
         WHERE id = ?4",
        params![next_mat_id, next_eq_id, next_status, task_id],
    )
    .map_err(|err| format!("failed to sync task {task_id} from capture project: {err}"))?;

    Ok(())
}

pub(crate) fn insert_audit_log_conn(
    conn: &Connection,
    task_id: i64,
    action: &str,
    actor: &str,
    material_name: &str,
    material_status: &str,
    reason: &str,
    details_json: Option<&str>,
) -> Result<TaskAuditLog, String> {
    conn.execute(
        "INSERT INTO task_audit_logs (
             task_id, action, actor, material_name, material_status, reason, details_json
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
        params![
            task_id,
            action,
            actor.trim(),
            material_name.trim(),
            material_status.trim(),
            reason.trim(),
            details_json,
        ],
    )
    .map_err(|err| format!("failed to insert task audit log: {err}"))?;
    let id = conn.last_insert_rowid();
    conn.query_row(
        "SELECT id, task_id, action, actor, material_name, material_status, reason, details_json, created_at
         FROM task_audit_logs WHERE id = ?1",
        params![id],
        row_to_audit_log,
    )
    .map_err(|err| format!("failed to query inserted audit log {id}: {err}"))
}

pub(crate) fn list_tasks_conn(conn: &Connection) -> Result<Vec<PackagingTask>, String> {
    let sql = format!("{TASK_SELECT_SQL} ORDER BY t.updated_at DESC, t.id DESC");
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare tasks query: {err}"))?;
    let rows = stmt
        .query_map([], row_to_task)
        .map_err(|err| format!("failed to query tasks: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read task row: {err}"))?);
    }
    Ok(out)
}

pub(crate) fn get_task_conn(conn: &Connection, id: i64) -> Result<PackagingTask, String> {
    let sql = format!("{TASK_SELECT_SQL} WHERE t.id = ?1");
    conn.query_row(&sql, params![id], row_to_task)
        .optional()
        .map_err(|err| format!("failed to query task {id}: {err}"))?
        .ok_or_else(|| format!("任务不存在 (id={id})"))
}

pub(crate) fn get_task_by_capture_project_conn(
    conn: &Connection,
    project_id: i64,
) -> Result<Option<PackagingTask>, String> {
    let sql = format!("{TASK_SELECT_SQL} WHERE t.capture_project_id = ?1");
    conn.query_row(&sql, params![project_id], row_to_task)
        .optional()
        .map_err(|err| format!("failed to query task for project {project_id}: {err}"))
}

pub(crate) fn list_task_versions_conn(
    conn: &Connection,
    task_group_uid: &str,
) -> Result<Vec<PackagingTask>, String> {
    let sql = format!(
        "{TASK_SELECT_SQL} WHERE t.task_group_uid = ?1 ORDER BY t.version_no DESC, t.id DESC"
    );
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare task versions query: {err}"))?;
    let rows = stmt
        .query_map(params![task_group_uid], row_to_task)
        .map_err(|err| format!("failed to query task versions: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read task version row: {err}"))?);
    }
    Ok(out)
}

pub(crate) fn list_trial_fittings_conn(
    conn: &Connection,
    task_id: i64,
) -> Result<Vec<TrialFittingRecord>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT id, task_id, recorded_at, fit_rating, gap_adjustment_mm, notes, operator,
                    photo_path, photo_filename, created_at
             FROM trial_fitting_records
             WHERE task_id = ?1
             ORDER BY id DESC",
        )
        .map_err(|err| format!("failed to prepare trial fittings query: {err}"))?;
    let rows = stmt
        .query_map(params![task_id], row_to_trial_fitting)
        .map_err(|err| format!("failed to query trial fittings: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read trial fitting row: {err}"))?);
    }
    Ok(out)
}

pub(crate) fn get_trial_fitting_conn(
    conn: &Connection,
    trial_id: i64,
) -> Result<TrialFittingRecord, String> {
    conn.query_row(
        "SELECT id, task_id, recorded_at, fit_rating, gap_adjustment_mm, notes, operator,
                photo_path, photo_filename, created_at
         FROM trial_fitting_records
         WHERE id = ?1",
        params![trial_id],
        row_to_trial_fitting,
    )
    .optional()
    .map_err(|err| format!("failed to query trial fitting {trial_id}: {err}"))?
    .ok_or_else(|| format!("试装记录不存在 (id={trial_id})"))
}

pub(crate) fn list_audit_logs_conn(
    conn: &Connection,
    task_id: i64,
) -> Result<Vec<TaskAuditLog>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT id, task_id, action, actor, material_name, material_status, reason,
                    details_json, created_at
             FROM task_audit_logs
             WHERE task_id = ?1
             ORDER BY id DESC",
        )
        .map_err(|err| format!("failed to prepare audit logs query: {err}"))?;
    let rows = stmt
        .query_map(params![task_id], row_to_audit_log)
        .map_err(|err| format!("failed to query audit logs: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read audit log row: {err}"))?);
    }
    Ok(out)
}

pub(crate) fn get_task_detail_conn(conn: &Connection, id: i64) -> Result<TaskDetail, String> {
    let task = get_task_conn(conn, id)?;
    let project = get_capture_project_conn(conn, task.capture_project_id)?;
    let material = match task.material_id {
        Some(mid) => get_material_conn(conn, mid).ok(),
        None => None,
    };
    let equipment = match task.equipment_id {
        Some(eid) => get_equipment_conn(conn, eid).ok(),
        None => None,
    };
    let trial_fittings = list_trial_fittings_conn(conn, task.id)?;
    let audit_logs = list_audit_logs_conn(conn, task.id)?;
    let versions = list_task_versions_conn(conn, &task.task_group_uid)?;

    Ok(TaskDetail {
        task,
        project,
        material,
        equipment,
        trial_fittings,
        audit_logs,
        versions,
    })
}

pub(crate) fn create_task_conn(
    conn: &mut Connection,
    input: &TaskInput,
) -> Result<TaskDetail, String> {
    let v = validate_task_input(input)?;
    if v.status == "finalized" || v.status == "packed" {
        return Err("新建任务不能直接设为已定稿或已装箱，请先完成设计并执行定稿流程。".to_string());
    }

    let mat_id = resolve_default_material_id(conn, v.material_id)?;
    let eq_id = resolve_default_equipment_id(conn, v.equipment_id)?;
    let default_thickness = mat_id
        .and_then(|id| get_material_conn(conn, id).ok())
        .and_then(|m| {
            if m.thickness_specs_mm.iter().any(|t| (*t - 30.0).abs() < 1e-6) {
                Some(30.0)
            } else {
                m.thickness_specs_mm.first().copied()
            }
        })
        .unwrap_or(30.0);

    let layer_design_json = build_synced_layer_design_json(None, mat_id, v.height_mm, default_thickness);
    let nesting_design_json = build_synced_nesting_design_json(None, eq_id);
    let project_name = format!("{} {}", v.task_code, v.artifact_name);

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin create task transaction: {err}"))?;

    tx.execute(
        "INSERT INTO capture_projects (name, layer_design_json, nesting_design_json)
         VALUES (?1, ?2, ?3)",
        params![project_name, layer_design_json, nesting_design_json],
    )
    .map_err(|err| format!("failed to create bound capture project: {err}"))?;
    let capture_project_id = tx.last_insert_rowid();

    let task_uid = generate_uid(&tx)?;
    let task_group_uid = generate_uid(&tx)?;

    tx.execute(
        "INSERT INTO packaging_tasks (
             task_uid, task_group_uid, version_no, parent_task_id,
             artifact_name, task_code, artifact_type,
             length_mm, width_mm, height_mm, weight_g,
             packaging_level, status, assignee, notes,
             orientation_notes, orientation_decided_by,
             capture_project_id, material_id, equipment_id, is_locked
         ) VALUES (?1, ?2, 1, NULL, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, 0)",
        params![
            task_uid,
            task_group_uid,
            v.artifact_name,
            v.task_code,
            v.artifact_type,
            v.length_mm,
            v.width_mm,
            v.height_mm,
            v.weight_g,
            v.packaging_level,
            v.status,
            v.assignee,
            v.notes,
            v.orientation_notes,
            v.orientation_decided_by,
            capture_project_id,
            mat_id,
            eq_id,
        ],
    )
    .map_err(|err| format!("failed to insert packaging task: {err}"))?;
    let task_id = tx.last_insert_rowid();

    insert_audit_log_conn(
        &tx,
        task_id,
        "created",
        &v.assignee,
        "",
        "",
        "创建包装设计任务",
        Some(&json!({ "version_no": 1, "task_code": v.task_code }).to_string()),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit create task transaction: {err}"))?;

    get_task_detail_conn(conn, task_id)
}

pub(crate) fn update_task_conn(
    conn: &mut Connection,
    id: i64,
    input: &TaskInput,
) -> Result<TaskDetail, String> {
    let existing = get_task_conn(conn, id)?;
    if existing.is_locked {
        return Err(format!(
            "任务 {} (v{}) 已定稿锁定，不能直接修改；如需修改请先新建版本。",
            existing.task_code, existing.version_no
        ));
    }

    let v = validate_task_input(input)?;
    if v.status == "finalized" {
        return Err("请使用「定稿并锁定设计」流程执行定稿，以便完成材料状态校验与留痕。".to_string());
    }
    if v.status == "packed" {
        return Err("任务尚未定稿，不能直接设为已装箱。".to_string());
    }

    let mat_id = resolve_default_material_id(conn, v.material_id)?;
    let eq_id = resolve_default_equipment_id(conn, v.equipment_id)?;
    let existing_project = get_capture_project_conn(conn, existing.capture_project_id)?;

    let default_thickness = mat_id
        .and_then(|mid| get_material_conn(conn, mid).ok())
        .and_then(|m| m.thickness_specs_mm.first().copied())
        .unwrap_or(30.0);
    let next_layer_json = build_synced_layer_design_json(
        existing_project.layer_design_json.as_deref(),
        mat_id,
        v.height_mm,
        default_thickness,
    );
    let next_nesting_json = build_synced_nesting_design_json(
        existing_project.nesting_design_json.as_deref(),
        eq_id,
    );
    let project_name = format!("{} {}", v.task_code, v.artifact_name);

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin update task transaction: {err}"))?;

    tx.execute(
        "UPDATE packaging_tasks
         SET artifact_name = ?1,
             task_code = ?2,
             artifact_type = ?3,
             length_mm = ?4,
             width_mm = ?5,
             height_mm = ?6,
             weight_g = ?7,
             packaging_level = ?8,
             status = ?9,
             assignee = ?10,
             notes = ?11,
             orientation_notes = ?12,
             orientation_decided_by = ?13,
             material_id = ?14,
             equipment_id = ?15,
             updated_at = datetime('now')
         WHERE id = ?16",
        params![
            v.artifact_name,
            v.task_code,
            v.artifact_type,
            v.length_mm,
            v.width_mm,
            v.height_mm,
            v.weight_g,
            v.packaging_level,
            v.status,
            v.assignee,
            v.notes,
            v.orientation_notes,
            v.orientation_decided_by,
            mat_id,
            eq_id,
            id,
        ],
    )
    .map_err(|err| format!("failed to update task {id}: {err}"))?;

    tx.execute(
        "UPDATE capture_projects
         SET name = ?1,
             layer_design_json = ?2,
             nesting_design_json = ?3,
             updated_at = datetime('now')
         WHERE id = ?4",
        params![
            project_name,
            next_layer_json,
            next_nesting_json,
            existing.capture_project_id,
        ],
    )
    .map_err(|err| format!("failed to sync capture project on task update: {err}"))?;

    if existing.status != v.status {
        insert_audit_log_conn(
            &tx,
            id,
            "status_changed",
            &v.assignee,
            "",
            "",
            &format!("状态变更：{} → {}", existing.status, v.status),
            Some(&json!({ "from": existing.status, "to": v.status }).to_string()),
        )?;
    }

    tx.commit()
        .map_err(|err| format!("failed to commit update task transaction: {err}"))?;

    get_task_detail_conn(conn, id)
}

pub(crate) fn save_task_box_design_conn(
    conn: &mut Connection,
    task_id: i64,
    input: &SaveTaskBoxDesignPayload,
) -> Result<TaskDetail, String> {
    let existing = get_task_conn(conn, task_id)?;
    if existing.is_locked {
        return Err(format!(
            "任务 {} (v{}) 已定稿锁定，不能修改箱体/囊匣计算参数；如需调整请先新建版本。",
            existing.task_code, existing.version_no
        ));
    }

    let orientation = match input.label_orientation.trim() {
        "this_way_up" | "keep_flat" | "no_invert" => input.label_orientation.trim().to_string(),
        other => {
            return Err(format!(
                "不支持的朝向标记：{other}（仅支持 this_way_up/keep_flat/no_invert）"
            ))
        }
    };
    let box_type = match input.box_type.trim() {
        "clamshell_case" | "wooden_crate" | "skid_wooden_crate" | "over_limit" => {
            input.box_type.trim().to_string()
        }
        other => {
            return Err(format!(
                "不支持的箱型代码：{other}（仅支持 clamshell_case/wooden_crate/skid_wooden_crate/over_limit）"
            ))
        }
    };

    for (val, label) in [
        (input.unit_outer_length_mm, "包装单元外长 (mm)"),
        (input.unit_outer_width_mm, "包装单元外宽 (mm)"),
        (input.unit_outer_height_mm, "包装单元外高 (mm)"),
        (input.unit_inner_length_mm, "箱体内长 (mm)"),
        (input.unit_inner_width_mm, "箱体内宽 (mm)"),
        (input.unit_inner_height_mm, "箱体内高 (mm)"),
    ] {
        if !val.is_finite() || val <= 0.0 {
            return Err(format!("{label}必须为大于 0 的数值"));
        }
    }

    let effective_actor = if input.actor.trim().is_empty() {
        existing.assignee.clone()
    } else {
        input.actor.trim().to_string()
    };

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin save box design transaction: {err}"))?;

    tx.execute(
        "UPDATE packaging_tasks
         SET box_design_json = ?1,
             unit_outer_length_mm = ?2,
             unit_outer_width_mm = ?3,
             unit_outer_height_mm = ?4,
             unit_inner_length_mm = ?5,
             unit_inner_width_mm = ?6,
             unit_inner_height_mm = ?7,
             box_type = ?8,
             label_orientation = ?9,
             label_fragile = ?10,
             updated_at = datetime('now')
         WHERE id = ?11",
        params![
            input.box_design_json,
            (input.unit_outer_length_mm * 100.0).round() / 100.0,
            (input.unit_outer_width_mm * 100.0).round() / 100.0,
            (input.unit_outer_height_mm * 100.0).round() / 100.0,
            (input.unit_inner_length_mm * 100.0).round() / 100.0,
            (input.unit_inner_width_mm * 100.0).round() / 100.0,
            (input.unit_inner_height_mm * 100.0).round() / 100.0,
            box_type,
            orientation,
            if input.label_fragile { 1i64 } else { 0i64 },
            task_id,
        ],
    )
    .map_err(|err| format!("failed to save box design for task {task_id}: {err}"))?;

    insert_audit_log_conn(
        &tx,
        task_id,
        "box_design_saved",
        &effective_actor,
        "",
        "",
        &format!(
            "保存箱体/囊匣计算：外尺寸 {:.1}×{:.1}×{:.1} mm（内尺寸 {:.1}×{:.1}×{:.1} mm）",
            input.unit_outer_length_mm,
            input.unit_outer_width_mm,
            input.unit_outer_height_mm,
            input.unit_inner_length_mm,
            input.unit_inner_width_mm,
            input.unit_inner_height_mm,
        ),
        Some(
            &json!({
                "box_type": box_type,
                "unit_outer_length_mm": (input.unit_outer_length_mm * 100.0).round() / 100.0,
                "unit_outer_width_mm": (input.unit_outer_width_mm * 100.0).round() / 100.0,
                "unit_outer_height_mm": (input.unit_outer_height_mm * 100.0).round() / 100.0,
                "label_orientation": orientation,
                "label_fragile": input.label_fragile,
            })
            .to_string(),
        ),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit save box design transaction: {err}"))?;

    get_task_detail_conn(conn, task_id)
}

pub(crate) fn delete_task_conn(
    conn: &mut Connection,
    id: i64,
) -> Result<DeletedTaskFiles, String> {
    let task = get_task_conn(conn, id)?;
    let project = get_capture_project_conn(conn, task.capture_project_id)?;
    let trials = list_trial_fittings_conn(conn, id)?;
    let trial_photo_paths: Vec<String> = trials.into_iter().filter_map(|t| t.photo_path).collect();

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin delete task transaction: {err}"))?;
    // Deleting capture_projects cascades packaging_tasks -> trial_fitting_records & task_audit_logs.
    tx.execute(
        "DELETE FROM capture_projects WHERE id = ?1",
        params![task.capture_project_id],
    )
    .map_err(|err| format!("failed to delete task {id} capture project: {err}"))?;
    tx.commit()
        .map_err(|err| format!("failed to commit delete task transaction: {err}"))?;

    Ok(DeletedTaskFiles {
        photo_path: project.photo_path,
        rectified_photo_path: project.rectified_photo_path,
        front_photo_path: project.front_photo_path,
        side_photo_path: project.side_photo_path,
        orientation_photo_path: task.orientation_photo_path,
        trial_photo_paths,
    })
}

pub(crate) fn finalize_task_conn(
    conn: &mut Connection,
    input: &FinalizeTaskInput,
) -> Result<TaskDetail, String> {
    let task = get_task_conn(conn, input.task_id)?;
    if task.is_locked {
        return Err(format!(
            "任务 {} (v{}) 已定稿锁定，无需重复定稿。",
            task.task_code, task.version_no
        ));
    }

    let bound_material = match task.material_id {
        Some(mid) => get_material_conn(conn, mid).ok(),
        None => None,
    };

    let (mat_name, mat_status, is_material_active) = match &bound_material {
        Some(m) => (m.name.clone(), m.status.clone(), m.status == "active"),
        None => ("未绑定材料".to_string(), "unassigned".to_string(), false),
    };

    let reason_trimmed = input.override_reason.trim();
    if !is_material_active {
        if !input.force_unfinalized {
            let status_label = match mat_status.as_str() {
                "draft" => "未定版",
                "retired" => "已停用",
                _ => "未绑定",
            };
            return Err(format!(
                "材料状态校验未通过：当前材料「{mat_name}」状态为「{status_label}」，不允许直接定稿。请更换为「在用（已定版）」材料，或选择强制通过并填写理由。"
            ));
        }
        if reason_trimmed.chars().count() < 2 {
            return Err("未定版材料强制通过定稿时，必须填写明确的强制通过理由（至少 2 个字）并留痕。".to_string());
        }
    }

    let actor = if input.actor.trim().is_empty() {
        task.assignee.clone()
    } else {
        input.actor.trim().to_string()
    };
    let forced_flag = !is_material_active && input.force_unfinalized;

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin finalize task transaction: {err}"))?;

    tx.execute(
        "UPDATE packaging_tasks
         SET status = 'finalized',
             is_locked = 1,
             finalized_at = datetime('now'),
             finalized_by = ?1,
             finalized_material_name = ?2,
             finalized_material_status = ?3,
             finalize_forced = ?4,
             finalize_override_reason = ?5,
             updated_at = datetime('now')
         WHERE id = ?6",
        params![
            actor,
            mat_name,
            mat_status,
            if forced_flag { 1i64 } else { 0i64 },
            if forced_flag { reason_trimmed } else { "" },
            task.id,
        ],
    )
    .map_err(|err| format!("failed to finalize task {}: {err}", task.id))?;

    let action = if forced_flag {
        "finalized_forced_unfinalized_material"
    } else {
        "finalized"
    };
    let log_reason = if forced_flag {
        reason_trimmed.to_string()
    } else {
        format!("材料「{mat_name}」已定版校验通过，设计定稿锁定")
    };
    insert_audit_log_conn(
        &tx,
        task.id,
        action,
        &actor,
        &mat_name,
        &mat_status,
        &log_reason,
        Some(
            &json!({
                "version_no": task.version_no,
                "forced": forced_flag,
                "material_id": task.material_id,
                "material_name": mat_name,
                "material_status": mat_status,
            })
            .to_string(),
        ),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit finalize task transaction: {err}"))?;

    get_task_detail_conn(conn, task.id)
}

pub(crate) fn mark_task_packed_conn(
    conn: &mut Connection,
    task_id: i64,
    actor: &str,
) -> Result<TaskDetail, String> {
    let task = get_task_conn(conn, task_id)?;
    if task.status != "finalized" {
        return Err("仅「已定稿」状态的任务可标记为「已装箱」。".to_string());
    }
    let effective_actor = if actor.trim().is_empty() {
        task.assignee.clone()
    } else {
        actor.trim().to_string()
    };

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin mark packed transaction: {err}"))?;

    tx.execute(
        "UPDATE packaging_tasks
         SET status = 'packed',
             is_locked = 1,
             updated_at = datetime('now')
         WHERE id = ?1",
        params![task_id],
    )
    .map_err(|err| format!("failed to mark task {task_id} packed: {err}"))?;

    insert_audit_log_conn(
        &tx,
        task_id,
        "status_changed",
        &effective_actor,
        &task.finalized_material_name,
        &task.finalized_material_status,
        "任务已装箱完成（保持设计锁定）",
        Some(&json!({ "from": "finalized", "to": "packed" }).to_string()),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit mark packed transaction: {err}"))?;

    get_task_detail_conn(conn, task_id)
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn create_task_version_conn(
    conn: &mut Connection,
    source_task_id: i64,
    actor: &str,
    version_note: &str,
    copied_photo_path: Option<&str>,
    copied_rectified_path: Option<&str>,
    copied_front_path: Option<&str>,
    copied_side_path: Option<&str>,
    copied_orientation_path: Option<&str>,
) -> Result<TaskDetail, String> {
    let source_task = get_task_conn(conn, source_task_id)?;
    let source_proj = get_capture_project_conn(conn, source_task.capture_project_id)?;

    let max_version: i64 = conn
        .query_row(
            "SELECT COALESCE(MAX(version_no), 1) FROM packaging_tasks WHERE task_group_uid = ?1",
            params![source_task.task_group_uid],
            |r| r.get(0),
        )
        .map_err(|err| format!("failed to query max version: {err}"))?;
    let next_version = max_version + 1;

    let effective_actor = if actor.trim().is_empty() {
        source_task.assignee.clone()
    } else {
        actor.trim().to_string()
    };

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin create version transaction: {err}"))?;

    let cloned_project_name = format!(
        "{} {} v{}",
        source_task.task_code, source_task.artifact_name, next_version
    );

    tx.execute(
        "INSERT INTO capture_projects (
             name, photo_path, photo_filename, photo_width_px, photo_height_px,
             calibration_p1_x_px, calibration_p1_y_px, calibration_p2_x_px, calibration_p2_y_px,
             calibration_length_mm, px_per_mm, threshold_value, foreground_mode,
             offset_mm, tolerance_mm, contour_result_json, manual_control_points_json,
             show_base_contour, show_offset_contour, show_bbox, edit_nodes_mode,
             calibration_mode, board_preset, marker_center_dx_mm, marker_center_dy_mm,
             rectified_photo_path, rectified_width_px, rectified_height_px,
             calibration_params_json, layer_design_json, nesting_design_json,
             front_photo_path, front_photo_filename, front_photo_width_px, front_photo_height_px,
             side_photo_path, side_photo_filename, side_photo_width_px, side_photo_height_px,
             three_view_json
         ) VALUES (
             ?1, ?2, ?3, ?4, ?5,
             ?6, ?7, ?8, ?9,
             ?10, ?11, ?12, ?13,
             ?14, ?15, ?16, ?17,
             ?18, ?19, ?20, ?21,
             ?22, ?23, ?24, ?25,
             ?26, ?27, ?28,
             ?29, ?30, ?31,
             ?32, ?33, ?34, ?35,
             ?36, ?37, ?38, ?39,
             ?40
         )",
        params![
            cloned_project_name,
            copied_photo_path,
            source_proj.photo_filename,
            source_proj.photo_width_px,
            source_proj.photo_height_px,
            source_proj.calibration_p1_x_px,
            source_proj.calibration_p1_y_px,
            source_proj.calibration_p2_x_px,
            source_proj.calibration_p2_y_px,
            source_proj.calibration_length_mm,
            source_proj.px_per_mm,
            source_proj.threshold_value,
            source_proj.foreground_mode,
            source_proj.offset_mm,
            source_proj.tolerance_mm,
            source_proj.contour_result_json,
            source_proj.manual_control_points_json,
            if source_proj.show_base_contour { 1i64 } else { 0i64 },
            if source_proj.show_offset_contour { 1i64 } else { 0i64 },
            if source_proj.show_bbox { 1i64 } else { 0i64 },
            if source_proj.edit_nodes_mode { 1i64 } else { 0i64 },
            source_proj.calibration_mode,
            source_proj.board_preset,
            source_proj.marker_center_dx_mm,
            source_proj.marker_center_dy_mm,
            copied_rectified_path,
            source_proj.rectified_width_px,
            source_proj.rectified_height_px,
            source_proj.calibration_params_json,
            source_proj.layer_design_json,
            source_proj.nesting_design_json,
            copied_front_path,
            source_proj.front_photo_filename,
            source_proj.front_photo_width_px,
            source_proj.front_photo_height_px,
            copied_side_path,
            source_proj.side_photo_filename,
            source_proj.side_photo_width_px,
            source_proj.side_photo_height_px,
            source_proj.three_view_json,
        ],
    )
    .map_err(|err| format!("failed to clone capture project for new version: {err}"))?;
    let new_project_id = tx.last_insert_rowid();

    let new_uid = generate_uid(&tx)?;

    tx.execute(
        "INSERT INTO packaging_tasks (
             task_uid, task_group_uid, version_no, parent_task_id,
             artifact_name, task_code, artifact_type,
             length_mm, width_mm, height_mm, weight_g,
             packaging_level, status, assignee, notes,
             orientation_notes, orientation_decided_by,
             orientation_photo_path, orientation_photo_filename,
             capture_project_id, material_id, equipment_id, is_locked,
             box_design_json, unit_outer_length_mm, unit_outer_width_mm, unit_outer_height_mm,
             unit_inner_length_mm, unit_inner_width_mm, unit_inner_height_mm,
             box_type, label_orientation, label_fragile, capture_mode
         ) VALUES (
             ?1, ?2, ?3, ?4,
             ?5, ?6, ?7,
             ?8, ?9, ?10, ?11,
             ?12, 'designing', ?13, ?14,
             ?15, ?16,
             ?17, ?18,
             ?19, ?20, ?21, 0,
             ?22, ?23, ?24, ?25,
             ?26, ?27, ?28,
             ?29, ?30, ?31, ?32
         )",
        params![
            new_uid,
            source_task.task_group_uid,
            next_version,
            source_task.id,
            source_task.artifact_name,
            source_task.task_code,
            source_task.artifact_type,
            source_task.length_mm,
            source_task.width_mm,
            source_task.height_mm,
            source_task.weight_g,
            source_task.packaging_level,
            source_task.assignee,
            source_task.notes,
            source_task.orientation_notes,
            source_task.orientation_decided_by,
            copied_orientation_path,
            source_task.orientation_photo_filename,
            new_project_id,
            source_task.material_id,
            source_task.equipment_id,
            source_task.box_design_json,
            source_task.unit_outer_length_mm,
            source_task.unit_outer_width_mm,
            source_task.unit_outer_height_mm,
            source_task.unit_inner_length_mm,
            source_task.unit_inner_width_mm,
            source_task.unit_inner_height_mm,
            source_task.box_type,
            source_task.label_orientation,
            if source_task.label_fragile { 1i64 } else { 0i64 },
            source_task.capture_mode,
        ],
    )
    .map_err(|err| format!("failed to insert new task version: {err}"))?;
    let new_task_id = tx.last_insert_rowid();

    let reason = if version_note.trim().is_empty() {
        format!("基于 v{} 新建可编辑版本 v{}", source_task.version_no, next_version)
    } else {
        version_note.trim().to_string()
    };
    insert_audit_log_conn(
        &tx,
        new_task_id,
        "version_created",
        &effective_actor,
        "",
        "",
        &reason,
        Some(
            &json!({
                "parent_task_id": source_task.id,
                "from_version": source_task.version_no,
                "to_version": next_version,
            })
            .to_string(),
        ),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit create task version transaction: {err}"))?;

    get_task_detail_conn(conn, new_task_id)
}

pub(crate) fn update_task_orientation_photo_conn(
    conn: &Connection,
    task_id: i64,
    photo_path: &str,
    photo_filename: &str,
) -> Result<TaskDetail, String> {
    let task = get_task_conn(conn, task_id)?;
    if task.is_locked {
        return Err("任务已定稿锁定，无法修改摆放朝向照片；如需修改请先新建版本。".to_string());
    }
    conn.execute(
        "UPDATE packaging_tasks
         SET orientation_photo_path = ?1,
             orientation_photo_filename = ?2,
             updated_at = datetime('now')
         WHERE id = ?3",
        params![photo_path, photo_filename, task_id],
    )
    .map_err(|err| format!("failed to update task orientation photo: {err}"))?;
    get_task_detail_conn(conn, task_id)
}

pub(crate) fn clear_task_orientation_photo_conn(
    conn: &Connection,
    task_id: i64,
) -> Result<(TaskDetail, Option<String>), String> {
    let task = get_task_conn(conn, task_id)?;
    if task.is_locked {
        return Err("任务已定稿锁定，无法删除摆放朝向照片；如需修改请先新建版本。".to_string());
    }
    let old_path = task.orientation_photo_path.clone();
    conn.execute(
        "UPDATE packaging_tasks
         SET orientation_photo_path = NULL,
             orientation_photo_filename = NULL,
             updated_at = datetime('now')
         WHERE id = ?1",
        params![task_id],
    )
    .map_err(|err| format!("failed to clear task orientation photo: {err}"))?;
    let detail = get_task_detail_conn(conn, task_id)?;
    Ok((detail, old_path))
}

pub(crate) fn create_trial_fitting_conn(
    conn: &mut Connection,
    input: &TrialFittingInput,
) -> Result<TrialFittingRecord, String> {
    let task = get_task_conn(conn, input.task_id)?;
    if task.is_locked {
        return Err("任务已定稿锁定，如需继续试装与调整请先新建版本。".to_string());
    }

    let fit_rating = match input.fit_rating.trim() {
        "too_tight" | "slightly_tight" | "good" | "slightly_loose" | "too_loose" => {
            input.fit_rating.trim().to_string()
        }
        other => {
            return Err(format!(
                "不支持的贴合评价：{other}（仅支持 too_tight/slightly_tight/good/slightly_loose/too_loose）"
            ))
        }
    };

    if !input.gap_adjustment_mm.is_finite()
        || input.gap_adjustment_mm < -50.0
        || input.gap_adjustment_mm > 50.0
    {
        return Err("间隙修正值必须在 -50.0 到 +50.0 mm 之间".to_string());
    }
    let gap_mm = (input.gap_adjustment_mm * 100.0).round() / 100.0;
    let operator = if input.operator.trim().is_empty() {
        task.assignee.clone()
    } else {
        input.operator.trim().to_string()
    };
    let notes = input.notes.trim().to_string();

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin create trial fitting transaction: {err}"))?;

    tx.execute(
        "INSERT INTO trial_fitting_records (
             task_id, fit_rating, gap_adjustment_mm, notes, operator
         ) VALUES (?1, ?2, ?3, ?4, ?5)",
        params![input.task_id, fit_rating, gap_mm, notes, operator],
    )
    .map_err(|err| format!("failed to insert trial fitting record: {err}"))?;
    let trial_id = tx.last_insert_rowid();

    tx.execute(
        "UPDATE packaging_tasks SET updated_at = datetime('now') WHERE id = ?1",
        params![input.task_id],
    )
    .map_err(|err| format!("failed to bump task timestamp: {err}"))?;

    insert_audit_log_conn(
        &tx,
        input.task_id,
        "trial_recorded",
        &operator,
        "",
        "",
        &format!("试装评价：{fit_rating}，间隙修正 {gap_mm:+.2} mm"),
        Some(
            &json!({
                "trial_id": trial_id,
                "fit_rating": fit_rating,
                "gap_adjustment_mm": gap_mm,
            })
            .to_string(),
        ),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit trial fitting transaction: {err}"))?;

    get_trial_fitting_conn(conn, trial_id)
}

pub(crate) fn update_trial_fitting_photo_conn(
    conn: &Connection,
    trial_id: i64,
    photo_path: &str,
    photo_filename: &str,
) -> Result<TrialFittingRecord, String> {
    let existing = get_trial_fitting_conn(conn, trial_id)?;
    let task = get_task_conn(conn, existing.task_id)?;
    if task.is_locked {
        return Err("任务已定稿锁定，无法修改试装照片。".to_string());
    }

    conn.execute(
        "UPDATE trial_fitting_records
         SET photo_path = ?1, photo_filename = ?2
         WHERE id = ?3",
        params![photo_path, photo_filename, trial_id],
    )
    .map_err(|err| format!("failed to update trial fitting photo: {err}"))?;

    conn.execute(
        "UPDATE packaging_tasks SET updated_at = datetime('now') WHERE id = ?1",
        params![existing.task_id],
    )
    .map_err(|err| format!("failed to bump task timestamp: {err}"))?;

    get_trial_fitting_conn(conn, trial_id)
}

pub(crate) fn delete_trial_fitting_conn(
    conn: &Connection,
    trial_id: i64,
) -> Result<Option<String>, String> {
    let existing = get_trial_fitting_conn(conn, trial_id)?;
    let task = get_task_conn(conn, existing.task_id)?;
    if task.is_locked {
        return Err("任务已定稿锁定，不能删除已归档的试装记录。".to_string());
    }

    conn.execute(
        "DELETE FROM trial_fitting_records WHERE id = ?1",
        params![trial_id],
    )
    .map_err(|err| format!("failed to delete trial fitting {trial_id}: {err}"))?;

    conn.execute(
        "UPDATE packaging_tasks SET updated_at = datetime('now') WHERE id = ?1",
        params![existing.task_id],
    )
    .map_err(|err| format!("failed to bump task timestamp: {err}"))?;

    Ok(existing.photo_path)
}

pub(crate) fn apply_trial_gap_adjustment_conn(
    conn: &mut Connection,
    task_id: i64,
    trial_id: i64,
) -> Result<TaskDetail, String> {
    let task = get_task_conn(conn, task_id)?;
    if task.is_locked {
        return Err("任务已定稿锁定，请先新建版本后再应用间隙修正。".to_string());
    }
    let trial = get_trial_fitting_conn(conn, trial_id)?;
    if trial.task_id != task_id {
        return Err("该试装记录不属于当前任务。".to_string());
    }
    let project = get_capture_project_conn(conn, task.capture_project_id)?;
    let prev_offset = project.offset_mm;
    let next_offset = ((prev_offset + trial.gap_adjustment_mm).max(0.0) * 100.0).round() / 100.0;

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin apply gap adjustment transaction: {err}"))?;

    // Clear cached contour_result_json so CaptureWorkspace recomputes accurately with new offset_mm on open.
    tx.execute(
        "UPDATE capture_projects
         SET offset_mm = ?1,
             contour_result_json = NULL,
             updated_at = datetime('now')
         WHERE id = ?2",
        params![next_offset, task.capture_project_id],
    )
    .map_err(|err| format!("failed to update capture project offset: {err}"))?;

    tx.execute(
        "UPDATE packaging_tasks SET updated_at = datetime('now') WHERE id = ?1",
        params![task_id],
    )
    .map_err(|err| format!("failed to update task timestamp: {err}"))?;

    insert_audit_log_conn(
        &tx,
        task_id,
        "trial_gap_applied",
        &trial.operator,
        "",
        "",
        &format!(
            "应用试装间隙修正 {:+.2} mm：全局外扩 {:.2} mm → {:.2} mm",
            trial.gap_adjustment_mm, prev_offset, next_offset
        ),
        Some(
            &json!({
                "trial_id": trial.id,
                "previous_offset_mm": prev_offset,
                "gap_adjustment_mm": trial.gap_adjustment_mm,
                "new_offset_mm": next_offset,
            })
            .to_string(),
        ),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit apply gap adjustment transaction: {err}"))?;

    get_task_detail_conn(conn, task_id)
}

fn find_or_create_material_from_snapshot(
    conn: &Connection,
    snapshot: &MaterialInput,
) -> Result<(i64, bool), String> {
    let existing = list_materials_conn(conn)?;
    if let Some(found) = existing.iter().find(|m| {
        m.name == snapshot.name.trim()
            && m.grade == snapshot.grade.trim()
            && m.status == snapshot.status.trim()
    }) {
        return Ok((found.id, false));
    }
    if let Some(found) = existing.iter().find(|m| m.name == snapshot.name.trim()) {
        return Ok((found.id, false));
    }
    let created = create_material_conn(conn, snapshot)?;
    Ok((created.id, true))
}

fn find_or_create_equipment_from_snapshot(
    conn: &Connection,
    snapshot: &EquipmentInput,
) -> Result<(i64, bool), String> {
    let existing = list_equipment_conn(conn)?;
    if let Some(found) = existing.iter().find(|e| {
        e.name == snapshot.name.trim()
            && e.equipment_type == snapshot.equipment_type.trim()
            && e.output_format == snapshot.output_format.trim()
    }) {
        return Ok((found.id, false));
    }
    if let Some(found) = existing.iter().find(|e| e.name == snapshot.name.trim()) {
        return Ok((found.id, false));
    }
    let created = create_equipment_conn(conn, snapshot)?;
    Ok((created.id, true))
}

fn rewrite_json_id_field(raw_json: Option<&str>, key: &str, new_id: Option<i64>) -> Option<String> {
    let raw = raw_json?;
    let mut parsed: Value = match serde_json::from_str(raw) {
        Ok(v) => v,
        Err(_) => return Some(raw.to_string()),
    };
    if let Some(obj) = parsed.as_object_mut() {
        obj.insert(
            key.to_string(),
            match new_id {
                Some(id) => json!(id),
                None => Value::Null,
            },
        );
    }
    serde_json::to_string(&parsed).ok()
}

pub(crate) fn import_task_package_conn(
    conn: &mut Connection,
    pkg: &ImportedTaskPackage,
) -> Result<ImportTaskPackageOutcome, String> {
    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin import rppack transaction: {err}"))?;

    let (resolved_material_id, material_created) = match &pkg.material_snapshot {
        Some(snap) => {
            let (id, created) = find_or_create_material_from_snapshot(&tx, snap)?;
            (Some(id), created)
        }
        None => (None, false),
    };

    let (resolved_equipment_id, equipment_created) = match &pkg.equipment_snapshot {
        Some(snap) => {
            let (id, created) = find_or_create_equipment_from_snapshot(&tx, snap)?;
            (Some(id), created)
        }
        None => (None, false),
    };

    let rewritten_layer_json =
        rewrite_json_id_field(pkg.layer_design_json.as_deref(), "material_id", resolved_material_id);
    let rewritten_nesting_json = rewrite_json_id_field(
        pkg.nesting_design_json.as_deref(),
        "equipment_id",
        resolved_equipment_id,
    );

    tx.execute(
        "INSERT INTO capture_projects (
             name, photo_path, photo_filename, photo_width_px, photo_height_px,
             calibration_p1_x_px, calibration_p1_y_px, calibration_p2_x_px, calibration_p2_y_px,
             calibration_length_mm, px_per_mm, threshold_value, foreground_mode,
             offset_mm, tolerance_mm, contour_result_json, manual_control_points_json,
             show_base_contour, show_offset_contour, show_bbox, edit_nodes_mode,
             calibration_mode, board_preset, marker_center_dx_mm, marker_center_dy_mm,
             rectified_photo_path, rectified_width_px, rectified_height_px,
             calibration_params_json, layer_design_json, nesting_design_json,
             front_photo_path, front_photo_filename, front_photo_width_px, front_photo_height_px,
             side_photo_path, side_photo_filename, side_photo_width_px, side_photo_height_px,
             three_view_json
         ) VALUES (
             ?1, ?2, ?3, ?4, ?5,
             ?6, ?7, ?8, ?9,
             ?10, ?11, ?12, ?13,
             ?14, ?15, ?16, ?17,
             ?18, ?19, ?20, ?21,
             ?22, ?23, ?24, ?25,
             ?26, ?27, ?28,
             ?29, ?30, ?31,
             ?32, ?33, ?34, ?35,
             ?36, ?37, ?38, ?39,
             ?40
         )",
        params![
            pkg.project_name,
            pkg.photo_path,
            pkg.photo_filename,
            pkg.photo_width_px,
            pkg.photo_height_px,
            pkg.calibration_p1_x_px,
            pkg.calibration_p1_y_px,
            pkg.calibration_p2_x_px,
            pkg.calibration_p2_y_px,
            pkg.calibration_length_mm,
            pkg.px_per_mm,
            pkg.threshold_value.clamp(0, 255),
            pkg.foreground_mode,
            pkg.offset_mm.max(0.0),
            if pkg.tolerance_mm > 0.0 { pkg.tolerance_mm } else { 0.5 },
            pkg.contour_result_json,
            pkg.manual_control_points_json,
            if pkg.show_base_contour { 1i64 } else { 0i64 },
            if pkg.show_offset_contour { 1i64 } else { 0i64 },
            if pkg.show_bbox { 1i64 } else { 0i64 },
            if pkg.edit_nodes_mode { 1i64 } else { 0i64 },
            pkg.calibration_mode,
            pkg.board_preset,
            if pkg.marker_center_dx_mm > 0.0 { pkg.marker_center_dx_mm } else { 240.0 },
            if pkg.marker_center_dy_mm > 0.0 { pkg.marker_center_dy_mm } else { 150.0 },
            pkg.rectified_photo_path,
            pkg.rectified_width_px,
            pkg.rectified_height_px,
            pkg.calibration_params_json,
            rewritten_layer_json,
            rewritten_nesting_json,
            pkg.front_photo_path,
            pkg.front_photo_filename,
            pkg.front_photo_width_px,
            pkg.front_photo_height_px,
            pkg.side_photo_path,
            pkg.side_photo_filename,
            pkg.side_photo_width_px,
            pkg.side_photo_height_px,
            pkg.three_view_json,
        ],
    )
    .map_err(|err| format!("failed to insert imported capture project: {err}"))?;
    let new_project_id = tx.last_insert_rowid();

    let uid_exists: bool = if pkg.task_uid.trim().is_empty() {
        true
    } else {
        tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM packaging_tasks WHERE task_uid = ?1)",
            params![pkg.task_uid.trim()],
            |r| r.get(0),
        )
        .unwrap_or(false)
    };

    let (final_uid, uid_reassigned) = if uid_exists {
        (generate_uid(&tx)?, true)
    } else {
        (pkg.task_uid.trim().to_string(), false)
    };

    let final_group_uid = if pkg.task_group_uid.trim().is_empty() {
        generate_uid(&tx)?
    } else {
        pkg.task_group_uid.trim().to_string()
    };

    let safe_status = match pkg.status.as_str() {
        "draft" | "designing" | "trial_pending" | "finalized" | "packed" => pkg.status.as_str(),
        _ => "designing",
    };
    let safe_level = match pkg.packaging_level.as_str() {
        "grade_1" | "grade_2" | "grade_3" | "custom" => pkg.packaging_level.as_str(),
        _ => "grade_2",
    };
    let effective_locked = pkg.is_locked || safe_status == "finalized" || safe_status == "packed";

    let safe_orientation = match pkg.label_orientation.as_str() {
        "this_way_up" | "keep_flat" | "no_invert" => pkg.label_orientation.as_str(),
        _ => "this_way_up",
    };

    tx.execute(
        "INSERT INTO packaging_tasks (
             task_uid, task_group_uid, version_no, parent_task_id,
             artifact_name, task_code, artifact_type,
             length_mm, width_mm, height_mm, weight_g,
             packaging_level, status, assignee, notes,
             orientation_notes, orientation_decided_by,
             orientation_photo_path, orientation_photo_filename,
             capture_project_id, material_id, equipment_id,
             is_locked, finalized_at, finalized_by,
             finalized_material_name, finalized_material_status,
             finalize_forced, finalize_override_reason,
             box_design_json, unit_outer_length_mm, unit_outer_width_mm, unit_outer_height_mm,
             unit_inner_length_mm, unit_inner_width_mm, unit_inner_height_mm,
             box_type, label_orientation, label_fragile,
             material_area_mm2, material_cost_cny, material_unit_price_cny_m2,
             cost_material_name, cost_sheet_thickness_mm, cost_source_batch_code, cost_updated_at
         ) VALUES (
             ?1, ?2, ?3, NULL,
             ?4, ?5, ?6,
             ?7, ?8, ?9, ?10,
             ?11, ?12, ?13, ?14,
             ?15, ?16,
             ?17, ?18,
             ?19, ?20, ?21,
             ?22, ?23, ?24,
             ?25, ?26,
             ?27, ?28,
             ?29, ?30, ?31, ?32,
             ?33, ?34, ?35,
             ?36, ?37, ?38,
             ?39, ?40, ?41,
             ?42, ?43, ?44, ?45
         )",
        params![
            final_uid,
            final_group_uid,
            pkg.version_no.max(1),
            pkg.artifact_name,
            pkg.task_code,
            pkg.artifact_type,
            pkg.length_mm,
            pkg.width_mm,
            pkg.height_mm,
            pkg.weight_g,
            safe_level,
            safe_status,
            pkg.assignee,
            pkg.notes,
            pkg.orientation_notes,
            pkg.orientation_decided_by,
            pkg.orientation_photo_path,
            pkg.orientation_photo_filename,
            new_project_id,
            resolved_material_id,
            resolved_equipment_id,
            if effective_locked { 1i64 } else { 0i64 },
            pkg.finalized_at,
            pkg.finalized_by,
            pkg.finalized_material_name,
            pkg.finalized_material_status,
            if pkg.finalize_forced { 1i64 } else { 0i64 },
            pkg.finalize_override_reason,
            pkg.box_design_json,
            pkg.unit_outer_length_mm,
            pkg.unit_outer_width_mm,
            pkg.unit_outer_height_mm,
            pkg.unit_inner_length_mm,
            pkg.unit_inner_width_mm,
            pkg.unit_inner_height_mm,
            pkg.box_type,
            safe_orientation,
            if pkg.label_fragile { 1i64 } else { 0i64 },
            pkg.material_area_mm2,
            pkg.material_cost_cny,
            pkg.material_unit_price_cny_m2,
            pkg.cost_material_name,
            pkg.cost_sheet_thickness_mm,
            pkg.cost_source_batch_code,
            pkg.cost_updated_at,
        ],
    )
    .map_err(|err| format!("failed to insert imported packaging task: {err}"))?;
    let new_task_id = tx.last_insert_rowid();

    for trial in &pkg.trial_fittings {
        let safe_rating = match trial.fit_rating.as_str() {
            "too_tight" | "slightly_tight" | "good" | "slightly_loose" | "too_loose" => {
                trial.fit_rating.as_str()
            }
            _ => "good",
        };
        tx.execute(
            "INSERT INTO trial_fitting_records (
                 task_id, recorded_at, fit_rating, gap_adjustment_mm, notes, operator,
                 photo_path, photo_filename
             ) VALUES (?1, COALESCE(NULLIF(?2, ''), datetime('now')), ?3, ?4, ?5, ?6, ?7, ?8)",
            params![
                new_task_id,
                trial.recorded_at.trim(),
                safe_rating,
                trial.gap_adjustment_mm,
                trial.notes,
                trial.operator,
                trial.photo_path,
                trial.photo_filename,
            ],
        )
        .map_err(|err| format!("failed to insert imported trial fitting: {err}"))?;
    }

    // Restore historical audit logs in chronological order (oldest first so newest gets highest id).
    for log in pkg.audit_logs.iter().rev() {
        tx.execute(
            "INSERT INTO task_audit_logs (
                 task_id, action, actor, material_name, material_status, reason, details_json, created_at
             ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, COALESCE(NULLIF(?8, ''), datetime('now')))",
            params![
                new_task_id,
                log.action,
                log.actor,
                log.material_name,
                log.material_status,
                log.reason,
                log.details_json,
                log.created_at,
            ],
        )
        .map_err(|err| format!("failed to insert imported audit log: {err}"))?;
    }

    insert_audit_log_conn(
        &tx,
        new_task_id,
        "rppack_imported",
        &pkg.assignee,
        &pkg.finalized_material_name,
        &pkg.finalized_material_status,
        &format!("从项目文件 {} 导入恢复", pkg.source_filename),
        Some(
            &json!({
                "source_filename": pkg.source_filename,
                "material_created": material_created,
                "equipment_created": equipment_created,
                "uid_reassigned": uid_reassigned,
            })
            .to_string(),
        ),
    )?;

    tx.commit()
        .map_err(|err| format!("failed to commit import rppack transaction: {err}"))?;

    let detail = get_task_detail_conn(conn, new_task_id)?;
    Ok(ImportTaskPackageOutcome {
        detail,
        material_created,
        equipment_created,
        uid_reassigned,
    })
}
