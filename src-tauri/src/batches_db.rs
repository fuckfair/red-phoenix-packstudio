use crate::tasks_db::insert_audit_log_conn;
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::collections::BTreeMap;

const MM2_PER_M2: f64 = 1_000_000.0;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NestingBatchSummary {
    pub id: i64,
    pub batch_code: String,
    pub batch_name: String,
    pub batch_month: String,
    pub equipment_id: Option<i64>,
    pub equipment_name: String,
    pub sheet_length_mm: f64,
    pub sheet_width_mm: f64,
    pub margin_mm: f64,
    pub part_gap_mm: f64,
    pub kerf_mm: f64,
    pub allow_rotation: bool,
    pub task_count: i64,
    pub group_count: i64,
    pub total_sheet_count: i64,
    pub single_task_total_sheets: i64,
    pub sheets_saved: i64,
    pub overall_utilization_pct: f64,
    pub overall_bbox_utilization_pct: f64,
    pub single_task_utilization_pct: f64,
    pub single_task_bbox_utilization_pct: f64,
    pub total_allocated_area_mm2: f64,
    pub total_allocated_area_m2: f64,
    pub total_material_cost_cny: f64,
    pub has_unfinalized_tasks: bool,
    pub notes: String,
    pub created_by: String,
    pub created_at: String,
    pub task_codes: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NestingBatchTaskRecord {
    pub id: i64,
    pub batch_id: i64,
    pub task_id: Option<i64>,
    pub task_code: String,
    pub artifact_name: String,
    pub version_no: i64,
    pub task_status: String,
    pub is_unfinalized: bool,
    pub material_id: Option<i64>,
    pub material_name: String,
    pub material_status: String,
    pub sheet_thickness_mm: f64,
    pub layer_count: i64,
    pub bbox_area_mm2: f64,
    pub contour_area_mm2: f64,
    pub allocated_area_mm2: f64,
    pub allocated_area_m2: f64,
    pub unit_price_cny_m2: Option<f64>,
    pub material_cost_cny: Option<f64>,
    pub single_task_sheet_count: i64,
    pub single_task_utilization_pct: f64,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NestingBatchDetail {
    pub batch: NestingBatchSummary,
    pub tasks: Vec<NestingBatchTaskRecord>,
    pub warnings_json: Option<String>,
    pub result_json: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SaveNestingBatchInput {
    #[serde(default)]
    pub batch_name: String,
    pub equipment_id: Option<i64>,
    #[serde(default)]
    pub equipment_name: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub created_by: String,
    pub result_json: String,
    /// Optional explicit timestamp (YYYY-MM-DD HH:MM:SS) for tests or archival imports.
    #[serde(default)]
    pub created_at_override: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CostReportMonthOption {
    pub month: String,
    pub is_current: bool,
    pub task_count: i64,
    pub batch_count: i64,
    pub total_area_m2: f64,
    pub total_cost_cny: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MonthlyTaskCostItem {
    pub task_id: i64,
    pub task_code: String,
    pub artifact_name: String,
    pub version_no: i64,
    pub status: String,
    pub material_id: Option<i64>,
    pub material_name: String,
    pub material_grade: String,
    pub material_status: String,
    pub sheet_thickness_mm: Option<f64>,
    pub material_area_mm2: f64,
    pub material_area_m2: f64,
    pub unit_price_cny_m2: Option<f64>,
    pub material_cost_cny: Option<f64>,
    pub batch_id: Option<i64>,
    pub batch_code: String,
    pub cost_updated_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MonthlyMaterialCostRow {
    pub material_key: String,
    pub material_id: Option<i64>,
    pub material_name: String,
    pub material_grade: String,
    pub material_status: String,
    pub unit_price_cny_m2: Option<f64>,
    pub task_count: i64,
    pub total_area_mm2: f64,
    pub total_area_m2: f64,
    pub total_cost_cny: f64,
    pub unpriced_task_count: i64,
    pub cost_share_pct: f64,
    pub tasks: Vec<MonthlyTaskCostItem>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MonthlyCostReport {
    pub month: String,
    pub is_current_month: bool,
    pub generated_at: String,
    pub cost_scope_note: String,
    pub total_task_count: i64,
    pub total_batch_count: i64,
    pub total_material_groups: i64,
    pub total_area_mm2: f64,
    pub total_area_m2: f64,
    pub total_cost_cny: f64,
    pub unpriced_task_count: i64,
    pub materials: Vec<MonthlyMaterialCostRow>,
    pub tasks: Vec<MonthlyTaskCostItem>,
}

fn round_decimals(val: f64, decimals: i32) -> f64 {
    let factor = 10_f64.powi(decimals);
    (val * factor).round() / factor
}

fn validate_month_str(month: &str) -> Result<String, String> {
    let m = month.trim();
    if m.len() != 7 || &m[4..5] != "-" {
        return Err(format!("无效的月份格式：{m}（应为 YYYY-MM）"));
    }
    let year: i32 = m[0..4]
        .parse()
        .map_err(|_| format!("无效的年份：{m}"))?;
    let mon: u32 = m[5..7]
        .parse()
        .map_err(|_| format!("无效的月份：{m}"))?;
    if !(2000..=2199).contains(&year) || !(1..=12).contains(&mon) {
        return Err(format!("月份超出有效范围：{m}"));
    }
    Ok(m.to_string())
}

fn current_local_month_and_datetime(conn: &Connection) -> Result<(String, String, String), String> {
    conn.query_row(
        "SELECT strftime('%Y-%m', 'now', 'localtime'),
                datetime('now', 'localtime'),
                strftime('%Y%m%d', 'now', 'localtime')",
        [],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )
    .map_err(|err| format!("failed to query local datetime: {err}"))
}

fn generate_batch_code(conn: &Connection, date_tag: &str) -> Result<String, String> {
    let prefix = format!("PB-{date_tag}-");
    let like_pat = format!("{prefix}%");
    let existing_count: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM nesting_batches WHERE batch_code LIKE ?1",
            params![like_pat],
            |r| r.get(0),
        )
        .map_err(|err| format!("failed to count batches for prefix {prefix}: {err}"))?;

    let mut seq = existing_count + 1;
    loop {
        let candidate = format!("{prefix}{seq:03}");
        let exists: bool = conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM nesting_batches WHERE batch_code = ?1)",
                params![candidate],
                |r| r.get(0),
            )
            .map_err(|err| format!("failed to check batch code collision: {err}"))?;
        if !exists {
            return Ok(candidate);
        }
        seq += 1;
    }
}

fn fetch_batch_task_codes(conn: &Connection, batch_id: i64) -> Result<Vec<String>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT task_code FROM nesting_batch_tasks WHERE batch_id = ?1 ORDER BY id ASC",
        )
        .map_err(|err| format!("failed to prepare batch task codes query: {err}"))?;
    let rows = stmt
        .query_map(params![batch_id], |r| r.get::<_, String>(0))
        .map_err(|err| format!("failed to query batch task codes: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read batch task code: {err}"))?);
    }
    Ok(out)
}

fn row_to_batch_summary(
    row: &Row<'_>,
    task_codes: Vec<String>,
) -> rusqlite::Result<NestingBatchSummary> {
    let total_area_mm2: f64 = row.get(21)?;
    Ok(NestingBatchSummary {
        id: row.get(0)?,
        batch_code: row.get(1)?,
        batch_name: row.get(2)?,
        batch_month: row.get(3)?,
        equipment_id: row.get(4)?,
        equipment_name: row.get(5)?,
        sheet_length_mm: row.get(6)?,
        sheet_width_mm: row.get(7)?,
        margin_mm: row.get(8)?,
        part_gap_mm: row.get(9)?,
        kerf_mm: row.get(10)?,
        allow_rotation: row.get::<_, i64>(11)? != 0,
        task_count: row.get(12)?,
        group_count: row.get(13)?,
        total_sheet_count: row.get(14)?,
        single_task_total_sheets: row.get(15)?,
        sheets_saved: row.get(16)?,
        overall_utilization_pct: row.get(17)?,
        overall_bbox_utilization_pct: row.get(18)?,
        single_task_utilization_pct: row.get(19)?,
        single_task_bbox_utilization_pct: row.get(20)?,
        total_allocated_area_mm2: total_area_mm2,
        total_allocated_area_m2: round_decimals(total_area_mm2 / MM2_PER_M2, 6),
        total_material_cost_cny: row.get(22)?,
        has_unfinalized_tasks: row.get::<_, i64>(23)? != 0,
        notes: row.get(24)?,
        created_by: row.get(25)?,
        created_at: row.get(26)?,
        task_codes,
    })
}

fn row_to_batch_task(row: &Row<'_>) -> rusqlite::Result<NestingBatchTaskRecord> {
    let area_mm2: f64 = row.get(14)?;
    Ok(NestingBatchTaskRecord {
        id: row.get(0)?,
        batch_id: row.get(1)?,
        task_id: row.get(2)?,
        task_code: row.get(3)?,
        artifact_name: row.get(4)?,
        version_no: row.get(5)?,
        task_status: row.get(6)?,
        is_unfinalized: row.get::<_, i64>(7)? != 0,
        material_id: row.get(8)?,
        material_name: row.get(9)?,
        material_status: row.get(10)?,
        sheet_thickness_mm: row.get(11)?,
        layer_count: row.get(12)?,
        bbox_area_mm2: row.get(13)?,
        contour_area_mm2: row.get(15)?,
        allocated_area_mm2: area_mm2,
        allocated_area_m2: round_decimals(area_mm2 / MM2_PER_M2, 6),
        unit_price_cny_m2: row.get(16)?,
        material_cost_cny: row.get(17)?,
        single_task_sheet_count: row.get(18)?,
        single_task_utilization_pct: row.get(19)?,
        created_at: row.get(20)?,
    })
}

const BATCH_SUMMARY_COLUMNS: &str = "id, batch_code, batch_name, batch_month, equipment_id, \
    equipment_name, sheet_length_mm, sheet_width_mm, margin_mm, part_gap_mm, kerf_mm, \
    allow_rotation, task_count, group_count, total_sheet_count, single_task_total_sheets, \
    sheets_saved, overall_utilization_pct, overall_bbox_utilization_pct, \
    single_task_utilization_pct, single_task_bbox_utilization_pct, total_allocated_area_mm2, \
    total_material_cost_cny, has_unfinalized_tasks, notes, created_by, created_at";

pub(crate) fn list_nesting_batches_conn(
    conn: &Connection,
) -> Result<Vec<NestingBatchSummary>, String> {
    let sql = format!("SELECT {BATCH_SUMMARY_COLUMNS} FROM nesting_batches ORDER BY id DESC");
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare nesting batches query: {err}"))?;
    let rows = stmt
        .query_map([], |row| {
            let id: i64 = row.get(0)?;
            Ok((id, row_to_batch_summary(row, Vec::new())?))
        })
        .map_err(|err| format!("failed to query nesting batches: {err}"))?;

    let mut out = Vec::new();
    for item in rows {
        let (id, mut summary) =
            item.map_err(|err| format!("failed to read nesting batch row: {err}"))?;
        summary.task_codes = fetch_batch_task_codes(conn, id)?;
        out.push(summary);
    }
    Ok(out)
}

pub(crate) fn get_nesting_batch_detail_conn(
    conn: &Connection,
    batch_id: i64,
) -> Result<NestingBatchDetail, String> {
    let sql = format!(
        "SELECT {BATCH_SUMMARY_COLUMNS}, warnings_json, result_json FROM nesting_batches WHERE id = ?1"
    );
    let found: Option<(NestingBatchSummary, Option<String>, String)> = conn
        .query_row(&sql, params![batch_id], |row| {
            let summary = row_to_batch_summary(row, Vec::new())?;
            let warnings_json: Option<String> = row.get(27)?;
            let result_json: String = row.get(28)?;
            Ok((summary, warnings_json, result_json))
        })
        .optional()
        .map_err(|err| format!("failed to query nesting batch {batch_id}: {err}"))?;

    let (mut batch, warnings_json, result_json) =
        found.ok_or_else(|| format!("生产批次记录不存在 (id={batch_id})"))?;

    let mut stmt = conn
        .prepare(
            "SELECT id, batch_id, task_id, task_code, artifact_name, version_no,
                    task_status, is_unfinalized, material_id, material_name, material_status,
                    sheet_thickness_mm, layer_count, bbox_area_mm2, allocated_area_mm2,
                    contour_area_mm2, unit_price_cny_m2, material_cost_cny,
                    single_task_sheet_count, single_task_utilization_pct, created_at
             FROM nesting_batch_tasks
             WHERE batch_id = ?1
             ORDER BY id ASC",
        )
        .map_err(|err| format!("failed to prepare batch tasks query: {err}"))?;
    let rows = stmt
        .query_map(params![batch_id], row_to_batch_task)
        .map_err(|err| format!("failed to query batch tasks: {err}"))?;
    let mut tasks = Vec::new();
    for item in rows {
        tasks.push(item.map_err(|err| format!("failed to read batch task row: {err}"))?);
    }
    batch.task_codes = tasks.iter().map(|t| t.task_code.clone()).collect();

    Ok(NestingBatchDetail {
        batch,
        tasks,
        warnings_json,
        result_json,
    })
}

pub(crate) fn delete_nesting_batch_conn(conn: &Connection, batch_id: i64) -> Result<(), String> {
    let deleted = conn
        .execute("DELETE FROM nesting_batches WHERE id = ?1", params![batch_id])
        .map_err(|err| format!("failed to delete nesting batch {batch_id}: {err}"))?;
    if deleted == 0 {
        return Err(format!("生产批次记录不存在 (id={batch_id})"));
    }
    Ok(())
}

pub(crate) fn save_nesting_batch_conn(
    conn: &mut Connection,
    input: &SaveNestingBatchInput,
) -> Result<NestingBatchDetail, String> {
    let parsed: Value = serde_json::from_str(&input.result_json)
        .map_err(|err| format!("拼板结果 JSON 解析失败：{err}"))?;

    let task_allocations = parsed
        .get("task_allocations")
        .and_then(|v| v.as_array())
        .ok_or_else(|| "拼板结果缺少 task_allocations 分摊明细，无法保存生产批次。".to_string())?;
    if task_allocations.is_empty() {
        return Err("参与拼板的任务列表为空，无法保存生产批次。".to_string());
    }

    let groups = parsed
        .get("groups")
        .and_then(|v| v.as_array())
        .ok_or_else(|| "拼板结果缺少 groups 分组数据。".to_string())?;
    let total_sheet_count = parsed
        .get("total_sheet_count")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    if total_sheet_count <= 0 {
        return Err("当前拼板结果未生成任何有效排版板材，请调整板材尺寸后重试。".to_string());
    }

    let (default_month, default_dt, default_date_tag) = current_local_month_and_datetime(conn)?;
    let (batch_month, created_at_str, date_tag) = match input
        .created_at_override
        .as_deref()
        .map(str::trim)
        .filter(|s| s.len() >= 10)
    {
        Some(ts) => {
            let m = validate_month_str(&ts[0..7])?;
            let tag = format!("{}{}{}", &ts[0..4], &ts[5..7], &ts[8..10]);
            (m, ts.to_string(), tag)
        }
        None => (default_month, default_dt, default_date_tag),
    };

    let sheet_length_mm = parsed
        .get("sheet_length_mm")
        .and_then(|v| v.as_f64())
        .ok_or_else(|| "拼板结果缺少 sheet_length_mm".to_string())?;
    let sheet_width_mm = parsed
        .get("sheet_width_mm")
        .and_then(|v| v.as_f64())
        .ok_or_else(|| "拼板结果缺少 sheet_width_mm".to_string())?;
    let margin_mm = parsed
        .get("margin_mm")
        .and_then(|v| v.as_f64())
        .unwrap_or(10.0);
    let part_gap_mm = parsed
        .get("part_gap_mm")
        .and_then(|v| v.as_f64())
        .unwrap_or(10.0);
    let kerf_mm = parsed
        .get("kerf_mm")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let allow_rotation = parsed
        .get("allow_rotation")
        .and_then(|v| v.as_bool())
        .unwrap_or(true);

    let comparison = parsed.get("comparison");
    let single_task_total_sheets = comparison
        .and_then(|c| c.get("single_task_total_sheets"))
        .and_then(|v| v.as_i64())
        .unwrap_or(total_sheet_count);
    let sheets_saved = comparison
        .and_then(|c| c.get("sheets_saved"))
        .and_then(|v| v.as_i64())
        .unwrap_or(single_task_total_sheets - total_sheet_count);
    let overall_utilization_pct = parsed
        .get("overall_utilization_pct")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let overall_bbox_utilization_pct = parsed
        .get("overall_bbox_utilization_pct")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let single_task_utilization_pct = comparison
        .and_then(|c| c.get("single_task_overall_utilization_pct"))
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let single_task_bbox_utilization_pct = comparison
        .and_then(|c| c.get("single_task_overall_bbox_utilization_pct"))
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let total_allocated_area_mm2 = parsed
        .get("total_allocated_area_mm2")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let total_material_cost_cny = parsed
        .get("total_material_cost_cny")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let has_unfinalized_tasks = parsed
        .get("has_unfinalized_tasks")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let warnings_json = parsed
        .get("warnings")
        .map(|w| serde_json::to_string(w).unwrap_or_else(|_| "[]".to_string()));

    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to begin save nesting batch transaction: {err}"))?;

    let batch_code = generate_batch_code(&tx, &date_tag)?;
    let batch_name = if input.batch_name.trim().is_empty() {
        format!("拼板生产批次 {}", batch_code)
    } else {
        input.batch_name.trim().to_string()
    };

    tx.execute(
        "INSERT INTO nesting_batches (
             batch_code, batch_name, batch_month, equipment_id, equipment_name,
             sheet_length_mm, sheet_width_mm, margin_mm, part_gap_mm, kerf_mm, allow_rotation,
             task_count, group_count, total_sheet_count, single_task_total_sheets, sheets_saved,
             overall_utilization_pct, overall_bbox_utilization_pct,
             single_task_utilization_pct, single_task_bbox_utilization_pct,
             total_allocated_area_mm2, total_material_cost_cny,
             has_unfinalized_tasks, warnings_json, result_json, notes, created_by, created_at
         ) VALUES (
             ?1, ?2, ?3, ?4, ?5,
             ?6, ?7, ?8, ?9, ?10, ?11,
             ?12, ?13, ?14, ?15, ?16,
             ?17, ?18,
             ?19, ?20,
             ?21, ?22,
             ?23, ?24, ?25, ?26, ?27, ?28
         )",
        params![
            batch_code,
            batch_name,
            batch_month,
            input.equipment_id,
            input.equipment_name.trim(),
            sheet_length_mm,
            sheet_width_mm,
            margin_mm,
            part_gap_mm,
            kerf_mm,
            if allow_rotation { 1i64 } else { 0i64 },
            task_allocations.len() as i64,
            groups.len() as i64,
            total_sheet_count,
            single_task_total_sheets,
            sheets_saved,
            overall_utilization_pct,
            overall_bbox_utilization_pct,
            single_task_utilization_pct,
            single_task_bbox_utilization_pct,
            total_allocated_area_mm2,
            total_material_cost_cny,
            if has_unfinalized_tasks { 1i64 } else { 0i64 },
            warnings_json,
            input.result_json,
            input.notes.trim(),
            input.created_by.trim(),
            created_at_str,
        ],
    )
    .map_err(|err| format!("failed to insert nesting batch: {err}"))?;
    let batch_id = tx.last_insert_rowid();

    for alloc in task_allocations {
        let task_id = alloc.get("task_id").and_then(|v| v.as_i64());
        let task_code = alloc
            .get("task_code")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let artifact_name = alloc
            .get("artifact_name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let version_no = alloc.get("version_no").and_then(|v| v.as_i64()).unwrap_or(1);
        let task_status = alloc
            .get("task_status")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let is_unfinalized = alloc
            .get("is_unfinalized")
            .and_then(|v| v.as_bool())
            .unwrap_or(false);
        let material_id = alloc.get("material_id").and_then(|v| v.as_i64());
        let material_name = alloc
            .get("material_name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let material_status = alloc
            .get("material_status")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let sheet_thickness_mm = alloc
            .get("sheet_thickness_mm")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);
        let layer_count = alloc.get("layer_count").and_then(|v| v.as_i64()).unwrap_or(0);
        let bbox_area_mm2 = alloc
            .get("bbox_area_mm2")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);
        let contour_area_mm2 = alloc
            .get("contour_area_mm2")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);
        let allocated_area_mm2 = alloc
            .get("allocated_area_mm2")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);
        let unit_price_cny_m2 = alloc.get("unit_price_cny_m2").and_then(|v| v.as_f64());
        let material_cost_cny = alloc.get("material_cost_cny").and_then(|v| v.as_f64());
        let single_sheet_cnt = alloc
            .get("single_task_sheet_count")
            .and_then(|v| v.as_i64())
            .unwrap_or(0);
        let single_util_pct = alloc
            .get("single_task_utilization_pct")
            .and_then(|v| v.as_f64())
            .unwrap_or(0.0);

        tx.execute(
            "INSERT INTO nesting_batch_tasks (
                 batch_id, task_id, task_code, artifact_name, version_no,
                 task_status, is_unfinalized, material_id, material_name, material_status,
                 sheet_thickness_mm, layer_count, bbox_area_mm2, contour_area_mm2,
                 allocated_area_mm2, unit_price_cny_m2, material_cost_cny,
                 single_task_sheet_count, single_task_utilization_pct, created_at
             ) VALUES (
                 ?1, ?2, ?3, ?4, ?5,
                 ?6, ?7, ?8, ?9, ?10,
                 ?11, ?12, ?13, ?14,
                 ?15, ?16, ?17,
                 ?18, ?19, ?20
             )",
            params![
                batch_id,
                task_id,
                task_code,
                artifact_name,
                version_no,
                task_status,
                if is_unfinalized { 1i64 } else { 0i64 },
                material_id,
                material_name,
                material_status,
                sheet_thickness_mm,
                layer_count,
                bbox_area_mm2,
                contour_area_mm2,
                allocated_area_mm2,
                unit_price_cny_m2,
                material_cost_cny,
                single_sheet_cnt,
                single_util_pct,
                created_at_str,
            ],
        )
        .map_err(|err| format!("failed to insert nesting_batch_tasks row: {err}"))?;

        // Write allocated consumable area & material cost directly to packaging_tasks
        // (allowed even for finalized/locked tasks because production batch allocation does not alter design geometry).
        if let Some(tid) = task_id {
            let exists: bool = tx
                .query_row(
                    "SELECT EXISTS(SELECT 1 FROM packaging_tasks WHERE id = ?1)",
                    params![tid],
                    |r| r.get(0),
                )
                .unwrap_or(false);
            if exists {
                tx.execute(
                    "UPDATE packaging_tasks
                     SET material_area_mm2 = ?1,
                         material_cost_cny = ?2,
                         material_unit_price_cny_m2 = ?3,
                         cost_material_name = ?4,
                         cost_sheet_thickness_mm = ?5,
                         cost_source_batch_id = ?6,
                         cost_source_batch_code = ?7,
                         cost_updated_at = ?8
                     WHERE id = ?9",
                    params![
                        allocated_area_mm2,
                        material_cost_cny,
                        unit_price_cny_m2,
                        material_name,
                        if sheet_thickness_mm > 0.0 {
                            Some(sheet_thickness_mm)
                        } else {
                            None
                        },
                        batch_id,
                        batch_code,
                        created_at_str,
                        tid,
                    ],
                )
                .map_err(|err| format!("failed to write cost allocation to task {tid}: {err}"))?;

                let area_m2 = allocated_area_mm2 / MM2_PER_M2;
                let cost_desc = match (unit_price_cny_m2, material_cost_cny) {
                    (Some(p), Some(c)) => format!(
                        "生产批次 {batch_code} 分摊耗材 {area_m2:.4} ㎡ × ¥{p:.2}/㎡ = ¥{c:.2}（仅材料费）"
                    ),
                    _ => format!(
                        "生产批次 {batch_code} 分摊耗材 {area_m2:.4} ㎡（材料单价未设置）"
                    ),
                };
                insert_audit_log_conn(
                    &tx,
                    tid,
                    "batch_nesting_allocated",
                    input.created_by.trim(),
                    &material_name,
                    &material_status,
                    &cost_desc,
                    Some(
                        &json!({
                            "batch_id": batch_id,
                            "batch_code": batch_code,
                            "allocated_area_mm2": allocated_area_mm2,
                            "allocated_area_m2": round_decimals(area_m2, 6),
                            "unit_price_cny_m2": unit_price_cny_m2,
                            "material_cost_cny": material_cost_cny,
                        })
                        .to_string(),
                    ),
                )?;
            }
        }
    }

    tx.commit()
        .map_err(|err| format!("failed to commit save nesting batch transaction: {err}"))?;

    get_nesting_batch_detail_conn(conn, batch_id)
}

pub(crate) fn list_cost_report_months_conn(
    conn: &Connection,
) -> Result<Vec<CostReportMonthOption>, String> {
    let (current_month, _, _) = current_local_month_and_datetime(conn)?;

    let mut month_map: BTreeMap<String, (i64, i64, f64, f64)> = BTreeMap::new();
    month_map.insert(current_month.clone(), (0, 0, 0.0, 0.0));

    // Aggregate per-month task counts, area, and cost from packaging_tasks
    let mut task_stmt = conn
        .prepare(
            "SELECT substr(cost_updated_at, 1, 7) AS ym,
                    COUNT(*) AS task_cnt,
                    COALESCE(SUM(material_area_mm2), 0.0) AS sum_area_mm2,
                    COALESCE(SUM(COALESCE(material_cost_cny, 0.0)), 0.0) AS sum_cost
             FROM packaging_tasks
             WHERE material_area_mm2 IS NOT NULL
               AND cost_updated_at IS NOT NULL
               AND length(cost_updated_at) >= 7
             GROUP BY ym",
        )
        .map_err(|err| format!("failed to query cost months from tasks: {err}"))?;
    let task_rows = task_stmt
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, i64>(1)?,
                r.get::<_, f64>(2)?,
                r.get::<_, f64>(3)?,
            ))
        })
        .map_err(|err| format!("failed to read task cost months: {err}"))?;
    for row in task_rows {
        let (ym, cnt, area_mm2, cost) =
            row.map_err(|err| format!("failed to parse task cost month row: {err}"))?;
        if validate_month_str(&ym).is_ok() {
            let entry = month_map.entry(ym).or_insert((0, 0, 0.0, 0.0));
            entry.0 += cnt;
            entry.2 += area_mm2;
            entry.3 += cost;
        }
    }

    // Aggregate per-month batch counts from nesting_batches
    let mut batch_stmt = conn
        .prepare(
            "SELECT batch_month, COUNT(*) FROM nesting_batches GROUP BY batch_month",
        )
        .map_err(|err| format!("failed to query batch months: {err}"))?;
    let batch_rows = batch_stmt
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?)))
        .map_err(|err| format!("failed to read batch months: {err}"))?;
    for row in batch_rows {
        let (ym, cnt) = row.map_err(|err| format!("failed to parse batch month row: {err}"))?;
        if validate_month_str(&ym).is_ok() {
            let entry = month_map.entry(ym).or_insert((0, 0, 0.0, 0.0));
            entry.1 += cnt;
        }
    }

    // Sort descending (newest month first)
    let mut out: Vec<CostReportMonthOption> = month_map
        .into_iter()
        .rev()
        .map(|(ym, (task_cnt, batch_cnt, area_mm2, cost))| CostReportMonthOption {
            is_current: ym == current_month,
            month: ym,
            task_count: task_cnt,
            batch_count: batch_cnt,
            total_area_m2: round_decimals(area_mm2 / MM2_PER_M2, 6),
            total_cost_cny: round_decimals(cost, 2),
        })
        .collect();

    if out.is_empty() {
        out.push(CostReportMonthOption {
            month: current_month,
            is_current: true,
            task_count: 0,
            batch_count: 0,
            total_area_m2: 0.0,
            total_cost_cny: 0.0,
        });
    }
    Ok(out)
}

pub(crate) fn get_monthly_cost_report_conn(
    conn: &Connection,
    month: &str,
) -> Result<MonthlyCostReport, String> {
    let target_month = validate_month_str(month)?;
    let (current_month, now_str, _) = current_local_month_and_datetime(conn)?;

    let batch_count: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM nesting_batches WHERE batch_month = ?1",
            params![target_month],
            |r| r.get(0),
        )
        .map_err(|err| format!("failed to count batches for month {target_month}: {err}"))?;

    let mut stmt = conn
        .prepare(
            "SELECT
                 t.id,
                 t.task_code,
                 t.artifact_name,
                 t.version_no,
                 t.status,
                 t.material_id,
                 COALESCE(NULLIF(t.cost_material_name, ''), m.name, '未指定材料') AS resolved_mat_name,
                 COALESCE(m.grade, '') AS mat_grade,
                 COALESCE(m.status, '') AS mat_status,
                 t.cost_sheet_thickness_mm,
                 t.material_area_mm2,
                 t.material_unit_price_cny_m2,
                 t.material_cost_cny,
                 t.cost_source_batch_id,
                 t.cost_source_batch_code,
                 t.cost_updated_at
             FROM packaging_tasks t
             LEFT JOIN materials m ON m.id = t.material_id
             WHERE t.material_area_mm2 IS NOT NULL
               AND t.cost_updated_at IS NOT NULL
               AND substr(t.cost_updated_at, 1, 7) = ?1
             ORDER BY resolved_mat_name ASC, t.cost_updated_at DESC, t.task_code ASC, t.id ASC",
        )
        .map_err(|err| format!("failed to prepare monthly cost report query: {err}"))?;

    let rows = stmt
        .query_map(params![target_month], |r| {
            let area_mm2: f64 = r.get(10)?;
            Ok(MonthlyTaskCostItem {
                task_id: r.get(0)?,
                task_code: r.get(1)?,
                artifact_name: r.get(2)?,
                version_no: r.get(3)?,
                status: r.get(4)?,
                material_id: r.get(5)?,
                material_name: r.get(6)?,
                material_grade: r.get(7)?,
                material_status: r.get(8)?,
                sheet_thickness_mm: r.get(9)?,
                material_area_mm2: round_decimals(area_mm2, 3),
                material_area_m2: round_decimals(area_mm2 / MM2_PER_M2, 6),
                unit_price_cny_m2: r.get(11)?,
                material_cost_cny: r.get(12)?,
                batch_id: r.get(13)?,
                batch_code: r.get(14)?,
                cost_updated_at: r.get(15)?,
            })
        })
        .map_err(|err| format!("failed to query monthly cost report: {err}"))?;

    let mut tasks: Vec<MonthlyTaskCostItem> = Vec::new();
    for item in rows {
        tasks.push(item.map_err(|err| format!("failed to read monthly cost row: {err}"))?);
    }

    // Group by material (material_id if present else material_name)
    let mut grouped: BTreeMap<String, MonthlyMaterialCostRow> = BTreeMap::new();
    let mut total_area_mm2 = 0.0_f64;
    let mut total_cost_cny = 0.0_f64;
    let mut unpriced_task_count = 0_i64;

    for task in &tasks {
        total_area_mm2 += task.material_area_mm2;
        if let Some(c) = task.material_cost_cny {
            total_cost_cny += c;
        } else {
            unpriced_task_count += 1;
        }

        let key = match task.material_id {
            Some(mid) => format!("id:{mid}:{}", task.material_name),
            None => format!("name:{}", task.material_name),
        };
        let entry = grouped.entry(key.clone()).or_insert_with(|| MonthlyMaterialCostRow {
            material_key: key,
            material_id: task.material_id,
            material_name: task.material_name.clone(),
            material_grade: task.material_grade.clone(),
            material_status: task.material_status.clone(),
            unit_price_cny_m2: task.unit_price_cny_m2,
            task_count: 0,
            total_area_mm2: 0.0,
            total_area_m2: 0.0,
            total_cost_cny: 0.0,
            unpriced_task_count: 0,
            cost_share_pct: 0.0,
            tasks: Vec::new(),
        });
        entry.task_count += 1;
        entry.total_area_mm2 += task.material_area_mm2;
        if let Some(c) = task.material_cost_cny {
            entry.total_cost_cny += c;
        } else {
            entry.unpriced_task_count += 1;
        }
        if entry.unit_price_cny_m2.is_none() && task.unit_price_cny_m2.is_some() {
            entry.unit_price_cny_m2 = task.unit_price_cny_m2;
        }
        entry.tasks.push(task.clone());
    }

    total_area_mm2 = round_decimals(total_area_mm2, 3);
    let total_area_m2 = round_decimals(total_area_mm2 / MM2_PER_M2, 6);
    total_cost_cny = round_decimals(total_cost_cny, 2);

    let mut materials: Vec<MonthlyMaterialCostRow> = grouped
        .into_values()
        .map(|mut row| {
            row.total_area_mm2 = round_decimals(row.total_area_mm2, 3);
            row.total_area_m2 = round_decimals(row.total_area_mm2 / MM2_PER_M2, 6);
            row.total_cost_cny = round_decimals(row.total_cost_cny, 2);
            row.cost_share_pct = if total_cost_cny > 1e-9 {
                round_decimals((row.total_cost_cny / total_cost_cny) * 100.0, 2)
            } else {
                0.0
            };
            row
        })
        .collect();

    // Sort materials by descending cost, then descending area, then name
    materials.sort_by(|a, b| {
        b.total_cost_cny
            .partial_cmp(&a.total_cost_cny)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| {
                b.total_area_mm2
                    .partial_cmp(&a.total_area_mm2)
                    .unwrap_or(std::cmp::Ordering::Equal)
            })
            .then_with(|| a.material_name.cmp(&b.material_name))
    });

    Ok(MonthlyCostReport {
        is_current_month: target_month == current_month,
        month: target_month,
        generated_at: now_str,
        cost_scope_note: "仅统计材料成本，不含人工费用（面积按包围盒占比分摊整板耗材）".to_string(),
        total_task_count: tasks.len() as i64,
        total_batch_count: batch_count,
        total_material_groups: materials.len() as i64,
        total_area_mm2,
        total_area_m2,
        total_cost_cny,
        unpriced_task_count,
        materials,
        tasks,
    })
}

fn csv_escape(field: &str) -> String {
    if field.contains(',') || field.contains('"') || field.contains('\n') || field.contains('\r') {
        format!("\"{}\"", field.replace('"', "\"\""))
    } else {
        field.to_string()
    }
}

fn push_csv_row(out: &mut String, cols: &[String]) {
    for (idx, col) in cols.iter().enumerate() {
        if idx > 0 {
            out.push(',');
        }
        out.push_str(&csv_escape(col));
    }
    out.push_str("\r\n");
}

fn task_status_zh(status: &str) -> &'static str {
    match status {
        "draft" => "草稿",
        "designing" => "设计中",
        "trial_pending" => "待试装",
        "finalized" => "已定稿",
        "packed" => "已装箱",
        _ => "未知",
    }
}

pub(crate) fn build_monthly_cost_report_csv(report: &MonthlyCostReport) -> String {
    let mut out = String::from("\u{FEFF}");

    push_csv_row(
        &mut out,
        &[
            format!("PackStudio 月度耗材成本报表（{}）", report.month),
            "".to_string(),
        ],
    );
    push_csv_row(
        &mut out,
        &[
            "统计月份".to_string(),
            report.month.clone(),
            "导出时间".to_string(),
            report.generated_at.clone(),
            "核算口径".to_string(),
            report.cost_scope_note.clone(),
        ],
    );
    push_csv_row(&mut out, &[]);

    push_csv_row(&mut out, &["【一、按材料分组汇总】".to_string()]);
    push_csv_row(
        &mut out,
        &[
            "材料名称".to_string(),
            "牌号".to_string(),
            "单价(元/㎡)".to_string(),
            "任务数".to_string(),
            "耗材面积(㎡)".to_string(),
            "耗材面积(mm²)".to_string(),
            "材料成本(元)".to_string(),
            "成本占比(%)".to_string(),
        ],
    );

    for mat in &report.materials {
        let price_str = mat
            .unit_price_cny_m2
            .map(|p| format!("{p:.2}"))
            .unwrap_or_else(|| "未设单价".to_string());
        push_csv_row(
            &mut out,
            &[
                mat.material_name.clone(),
                mat.material_grade.clone(),
                price_str,
                mat.task_count.to_string(),
                format!("{:.6}", mat.total_area_m2),
                format!("{:.3}", mat.total_area_mm2),
                format!("{:.2}", mat.total_cost_cny),
                format!("{:.2}", mat.cost_share_pct),
            ],
        );
    }

    push_csv_row(
        &mut out,
        &[
            "月度合计".to_string(),
            "".to_string(),
            "".to_string(),
            report.total_task_count.to_string(),
            format!("{:.6}", report.total_area_m2),
            format!("{:.3}", report.total_area_mm2),
            format!("{:.2}", report.total_cost_cny),
            if report.total_cost_cny > 0.0 {
                "100.00".to_string()
            } else {
                "0.00".to_string()
            },
        ],
    );
    push_csv_row(&mut out, &[]);

    push_csv_row(&mut out, &["【二、任务耗材分摊明细】".to_string()]);
    push_csv_row(
        &mut out,
        &[
            "任务编号".to_string(),
            "版本".to_string(),
            "文物名称".to_string(),
            "状态".to_string(),
            "材料名称".to_string(),
            "板厚(mm)".to_string(),
            "分摊耗材面积(㎡)".to_string(),
            "分摊耗材面积(mm²)".to_string(),
            "材料单价(元/㎡)".to_string(),
            "材料成本(元)".to_string(),
            "来源生产批次".to_string(),
            "核算时间".to_string(),
        ],
    );

    for item in &report.tasks {
        push_csv_row(
            &mut out,
            &[
                item.task_code.clone(),
                format!("v{}", item.version_no),
                item.artifact_name.clone(),
                task_status_zh(&item.status).to_string(),
                item.material_name.clone(),
                item.sheet_thickness_mm
                    .map(|t| format!("{t:.1}"))
                    .unwrap_or_default(),
                format!("{:.6}", item.material_area_m2),
                format!("{:.3}", item.material_area_mm2),
                item.unit_price_cny_m2
                    .map(|p| format!("{p:.2}"))
                    .unwrap_or_else(|| "未设单价".to_string()),
                item.material_cost_cny
                    .map(|c| format!("{c:.2}"))
                    .unwrap_or_else(|| "0.00".to_string()),
                item.batch_code.clone(),
                item.cost_updated_at.clone(),
            ],
        );
    }

    out
}
