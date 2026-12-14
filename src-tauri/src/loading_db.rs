use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::Value;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct OuterCrateProfile {
    pub id: i64,
    pub name: String,
    pub crate_type: String, // "wooden_crate" | "flight_case"
    pub inner_length_mm: f64,
    pub inner_width_mm: f64,
    pub inner_height_mm: f64,
    pub max_payload_kg: f64,
    pub tare_weight_kg: f64,
    pub status: String, // "active" | "draft" | "retired"
    pub notes: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct OuterCrateInput {
    pub name: String,
    pub crate_type: String,
    pub inner_length_mm: f64,
    pub inner_width_mm: f64,
    pub inner_height_mm: f64,
    pub max_payload_kg: f64,
    #[serde(default)]
    pub tare_weight_kg: f64,
    #[serde(default = "default_crate_status")]
    pub status: String,
    #[serde(default)]
    pub notes: String,
}

fn default_crate_status() -> String {
    "active".to_string()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LoadingPlanSummary {
    pub id: i64,
    pub plan_code: String,
    pub plan_name: String,
    pub shipment_no: String,
    pub gap_mm: f64,
    pub total_item_count: i64,
    pub placed_item_count: i64,
    pub unplaced_item_count: i64,
    pub crate_used_count: i64,
    pub total_weight_kg: f64,
    pub overall_utilization_pct: f64,
    pub all_placed: bool,
    pub notes: String,
    pub created_by: String,
    pub created_at: String,
    pub updated_at: String,
    pub item_codes: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LoadingPlanItemRecord {
    pub id: i64,
    pub plan_id: i64,
    pub item_uid: String,
    pub source_type: String,
    pub task_id: Option<i64>,
    pub task_code: String,
    pub label_name: String,
    pub length_mm: f64,
    pub width_mm: f64,
    pub height_mm: f64,
    pub weight_kg: f64,
    pub weight_source_g: Option<f64>,
    pub orientation_rule: String,
    pub stackable: bool,
    pub fragility_level: String,
    pub placed: bool,
    pub assigned_crate_code: String,
    pub layer_index: Option<i64>,
    pub created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LoadingPlanDetail {
    pub plan: LoadingPlanSummary,
    pub items: Vec<LoadingPlanItemRecord>,
    pub selected_crates_json: String,
    pub items_json: String,
    pub result_json: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SaveLoadingPlanInput {
    #[serde(default)]
    pub plan_name: String,
    #[serde(default)]
    pub shipment_no: String,
    pub gap_mm: f64,
    pub selected_crates_json: String,
    pub items_json: String,
    pub result_json: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub created_by: String,
}

const OUTER_CRATE_COLUMNS: &str = "id, name, crate_type, inner_length_mm, inner_width_mm, \
    inner_height_mm, max_payload_kg, tare_weight_kg, status, notes, created_at, updated_at";

fn validate_crate_type(raw: &str) -> Result<String, String> {
    match raw.trim() {
        "wooden_crate" => Ok("wooden_crate".to_string()),
        "flight_case" => Ok("flight_case".to_string()),
        other => Err(format!(
            "无效的外箱类型：{other}（仅支持 wooden_crate 木箱 或 flight_case 航空箱）"
        )),
    }
}

fn validate_crate_status(raw: &str) -> Result<String, String> {
    match raw.trim() {
        "" | "active" => Ok("active".to_string()),
        "draft" => Ok("draft".to_string()),
        "retired" => Ok("retired".to_string()),
        other => Err(format!("无效的外箱状态：{other}")),
    }
}

fn validate_positive(val: f64, label: &str, unit: &str) -> Result<f64, String> {
    if !val.is_finite() || val <= 0.0 {
        return Err(format!("{label}必须为大于 0 的有效数值（单位：{unit}）"));
    }
    Ok((val * 100.0).round() / 100.0)
}

fn validate_non_negative(val: f64, label: &str, unit: &str) -> Result<f64, String> {
    if !val.is_finite() || val < 0.0 {
        return Err(format!("{label}不能为负数（单位：{unit}）"));
    }
    Ok((val * 100.0).round() / 100.0)
}

fn validate_crate_input(input: &OuterCrateInput) -> Result<OuterCrateInput, String> {
    let name = input.name.trim().to_string();
    if name.is_empty() {
        return Err("外箱名称不能为空".to_string());
    }
    let crate_type = validate_crate_type(&input.crate_type)?;
    let status = validate_crate_status(&input.status)?;
    let inner_length_mm = validate_positive(input.inner_length_mm, "外箱内长", "mm")?;
    let inner_width_mm = validate_positive(input.inner_width_mm, "外箱内宽", "mm")?;
    let inner_height_mm = validate_positive(input.inner_height_mm, "外箱内高", "mm")?;
    let max_payload_kg = validate_positive(input.max_payload_kg, "承重上限", "kg")?;
    let tare_weight_kg = validate_non_negative(input.tare_weight_kg, "外箱自重", "kg")?;

    Ok(OuterCrateInput {
        name,
        crate_type,
        inner_length_mm,
        inner_width_mm,
        inner_height_mm,
        max_payload_kg,
        tare_weight_kg,
        status,
        notes: input.notes.trim().to_string(),
    })
}

fn row_to_outer_crate(row: &Row<'_>) -> rusqlite::Result<OuterCrateProfile> {
    Ok(OuterCrateProfile {
        id: row.get(0)?,
        name: row.get(1)?,
        crate_type: row.get(2)?,
        inner_length_mm: row.get(3)?,
        inner_width_mm: row.get(4)?,
        inner_height_mm: row.get(5)?,
        max_payload_kg: row.get(6)?,
        tare_weight_kg: row.get(7)?,
        status: row.get(8)?,
        notes: row.get(9)?,
        created_at: row.get(10)?,
        updated_at: row.get(11)?,
    })
}

pub fn list_outer_crates_conn(conn: &Connection) -> Result<Vec<OuterCrateProfile>, String> {
    let sql = format!(
        "SELECT {OUTER_CRATE_COLUMNS} FROM outer_crates \
         ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'draft' THEN 1 ELSE 2 END, id ASC"
    );
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare outer crates query: {err}"))?;
    let rows = stmt
        .query_map([], row_to_outer_crate)
        .map_err(|err| format!("failed to query outer crates: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read outer crate row: {err}"))?);
    }
    Ok(out)
}

pub fn get_outer_crate_conn(conn: &Connection, id: i64) -> Result<OuterCrateProfile, String> {
    let sql = format!("SELECT {OUTER_CRATE_COLUMNS} FROM outer_crates WHERE id = ?1");
    conn.query_row(&sql, params![id], row_to_outer_crate)
        .optional()
        .map_err(|err| format!("failed to query outer crate {id}: {err}"))?
        .ok_or_else(|| format!("未找到编号为 {id} 的外箱规格档案"))
}

pub fn create_outer_crate_conn(
    conn: &Connection,
    input: &OuterCrateInput,
) -> Result<OuterCrateProfile, String> {
    let clean = validate_crate_input(input)?;
    conn.execute(
        "INSERT INTO outer_crates (
            name, crate_type, inner_length_mm, inner_width_mm, inner_height_mm,
            max_payload_kg, tare_weight_kg, status, notes, created_at, updated_at
        ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, datetime('now', 'localtime'), datetime('now', 'localtime'))",
        params![
            clean.name,
            clean.crate_type,
            clean.inner_length_mm,
            clean.inner_width_mm,
            clean.inner_height_mm,
            clean.max_payload_kg,
            clean.tare_weight_kg,
            clean.status,
            clean.notes,
        ],
    )
    .map_err(|err| format!("创建外箱规格档案失败：{err}"))?;
    let id = conn.last_insert_rowid();
    get_outer_crate_conn(conn, id)
}

pub fn update_outer_crate_conn(
    conn: &Connection,
    id: i64,
    input: &OuterCrateInput,
) -> Result<OuterCrateProfile, String> {
    let clean = validate_crate_input(input)?;
    let changed = conn
        .execute(
            "UPDATE outer_crates SET
                name = ?1,
                crate_type = ?2,
                inner_length_mm = ?3,
                inner_width_mm = ?4,
                inner_height_mm = ?5,
                max_payload_kg = ?6,
                tare_weight_kg = ?7,
                status = ?8,
                notes = ?9,
                updated_at = datetime('now', 'localtime')
             WHERE id = ?10",
            params![
                clean.name,
                clean.crate_type,
                clean.inner_length_mm,
                clean.inner_width_mm,
                clean.inner_height_mm,
                clean.max_payload_kg,
                clean.tare_weight_kg,
                clean.status,
                clean.notes,
                id,
            ],
        )
        .map_err(|err| format!("更新外箱规格档案失败：{err}"))?;
    if changed == 0 {
        return Err(format!("未找到编号为 {id} 的外箱规格档案"));
    }
    get_outer_crate_conn(conn, id)
}

pub fn delete_outer_crate_conn(conn: &Connection, id: i64) -> Result<(), String> {
    let changed = conn
        .execute("DELETE FROM outer_crates WHERE id = ?1", params![id])
        .map_err(|err| format!("删除外箱规格档案失败：{err}"))?;
    if changed == 0 {
        return Err(format!("未找到编号为 {id} 的外箱规格档案"));
    }
    Ok(())
}

fn generate_plan_code(conn: &Connection) -> Result<(String, String), String> {
    let (now_dt, date_tag): (String, String) = conn
        .query_row(
            "SELECT datetime('now', 'localtime'), strftime('%Y%m%d', 'now', 'localtime')",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .map_err(|err| format!("failed to query local datetime: {err}"))?;

    let prefix = format!("LP-{date_tag}-");
    let like_pat = format!("{prefix}%");
    let existing_count: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM loading_plans WHERE plan_code LIKE ?1",
            params![like_pat],
            |r| r.get(0),
        )
        .map_err(|err| format!("failed to count loading plans: {err}"))?;

    let mut seq = existing_count + 1;
    loop {
        let candidate = format!("{prefix}{seq:03}");
        let exists: bool = conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM loading_plans WHERE plan_code = ?1)",
                params![candidate],
                |r| r.get(0),
            )
            .map_err(|err| format!("failed to check plan code collision: {err}"))?;
        if !exists {
            return Ok((candidate, now_dt));
        }
        seq += 1;
    }
}

fn fetch_plan_item_codes(conn: &Connection, plan_id: i64) -> Result<Vec<String>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT CASE WHEN task_code != '' THEN task_code ELSE label_name END \
             FROM loading_plan_items WHERE plan_id = ?1 ORDER BY id ASC",
        )
        .map_err(|err| format!("failed to prepare plan item codes query: {err}"))?;
    let rows = stmt
        .query_map(params![plan_id], |r| r.get::<_, String>(0))
        .map_err(|err| format!("failed to query plan item codes: {err}"))?;
    let mut out = Vec::new();
    for item in rows {
        out.push(item.map_err(|err| format!("failed to read plan item code: {err}"))?);
    }
    Ok(out)
}

fn row_to_plan_summary(
    row: &Row<'_>,
    item_codes: Vec<String>,
) -> rusqlite::Result<LoadingPlanSummary> {
    Ok(LoadingPlanSummary {
        id: row.get(0)?,
        plan_code: row.get(1)?,
        plan_name: row.get(2)?,
        shipment_no: row.get(3)?,
        gap_mm: row.get(4)?,
        total_item_count: row.get(5)?,
        placed_item_count: row.get(6)?,
        unplaced_item_count: row.get(7)?,
        crate_used_count: row.get(8)?,
        total_weight_kg: row.get(9)?,
        overall_utilization_pct: row.get(10)?,
        all_placed: row.get::<_, i64>(11)? != 0,
        notes: row.get(12)?,
        created_by: row.get(13)?,
        created_at: row.get(14)?,
        updated_at: row.get(15)?,
        item_codes,
    })
}

fn row_to_plan_item(row: &Row<'_>) -> rusqlite::Result<LoadingPlanItemRecord> {
    Ok(LoadingPlanItemRecord {
        id: row.get(0)?,
        plan_id: row.get(1)?,
        item_uid: row.get(2)?,
        source_type: row.get(3)?,
        task_id: row.get(4)?,
        task_code: row.get(5)?,
        label_name: row.get(6)?,
        length_mm: row.get(7)?,
        width_mm: row.get(8)?,
        height_mm: row.get(9)?,
        weight_kg: row.get(10)?,
        weight_source_g: row.get(11)?,
        orientation_rule: row.get(12)?,
        stackable: row.get::<_, i64>(13)? != 0,
        fragility_level: row.get(14)?,
        placed: row.get::<_, i64>(15)? != 0,
        assigned_crate_code: row.get(16)?,
        layer_index: row.get(17)?,
        created_at: row.get(18)?,
    })
}

pub fn save_loading_plan_conn(
    conn: &mut Connection,
    input: &SaveLoadingPlanInput,
) -> Result<LoadingPlanDetail, String> {
    let result_val: Value = serde_json::from_str(&input.result_json)
        .map_err(|err| format!("装载方案结果 JSON 无效：{err}"))?;
    let items_val: Value = serde_json::from_str(&input.items_json)
        .map_err(|err| format!("待装单元清单 JSON 无效：{err}"))?;
    let _crates_val: Value = serde_json::from_str(&input.selected_crates_json)
        .map_err(|err| format!("外箱规格选择 JSON 无效：{err}"))?;

    let summary = result_val
        .get("summary")
        .and_then(|v| v.as_object())
        .ok_or_else(|| "装载方案结果缺少 summary 字段".to_string())?;

    let total_item_count = summary
        .get("total_item_count")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let placed_item_count = summary
        .get("placed_item_count")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let unplaced_item_count = summary
        .get("unplaced_item_count")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let crate_used_count = summary
        .get("used_crate_count")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let total_weight_kg = summary
        .get("total_placed_weight_kg")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let overall_utilization_pct = summary
        .get("overall_utilization_pct")
        .and_then(|v| v.as_f64())
        .unwrap_or(0.0);
    let all_placed = summary
        .get("all_placed")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);

    let (plan_code, now_dt) = generate_plan_code(conn)?;
    let plan_name = if input.plan_name.trim().is_empty() {
        format!("外箱装载单 {plan_code}")
    } else {
        input.plan_name.trim().to_string()
    };
    let shipment_no = input.shipment_no.trim().to_string();
    let notes = input.notes.trim().to_string();
    let created_by = input.created_by.trim().to_string();
    let gap_mm = validate_non_negative(input.gap_mm, "件间缓冲间隙", "mm")?;

    // Map item_uid -> (placed, crate_code, layer_index) from result_val.crates[*].placements
    let mut placement_lookup: std::collections::HashMap<String, (String, Option<i64>)> =
        std::collections::HashMap::new();
    if let Some(crates_arr) = result_val.get("crates").and_then(|v| v.as_array()) {
        for crate_obj in crates_arr {
            let crate_code = crate_obj
                .get("crate_code")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string();
            if let Some(placements) = crate_obj.get("placements").and_then(|v| v.as_array()) {
                for p in placements {
                    if let Some(uid) = p.get("item_uid").and_then(|v| v.as_str()) {
                        let layer_idx = p.get("layer_index").and_then(|v| v.as_i64());
                        placement_lookup.insert(uid.to_string(), (crate_code.clone(), layer_idx));
                    }
                }
            }
        }
    }

    let tx = conn
        .transaction()
        .map_err(|err| format!("无法开启装载单保存事务：{err}"))?;

    tx.execute(
        "INSERT INTO loading_plans (
            plan_code, plan_name, shipment_no, gap_mm,
            total_item_count, placed_item_count, unplaced_item_count,
            crate_used_count, total_weight_kg, overall_utilization_pct,
            all_placed, selected_crates_json, items_json, result_json,
            notes, created_by, created_at, updated_at
        ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?17)",
        params![
            plan_code,
            plan_name,
            shipment_no,
            gap_mm,
            total_item_count,
            placed_item_count,
            unplaced_item_count,
            crate_used_count,
            total_weight_kg,
            overall_utilization_pct,
            if all_placed { 1 } else { 0 },
            input.selected_crates_json,
            input.items_json,
            input.result_json,
            notes,
            created_by,
            now_dt,
        ],
    )
    .map_err(|err| format!("保存装载单失败：{err}"))?;

    let plan_id = tx.last_insert_rowid();

    if let Some(items_arr) = items_val.as_array() {
        for (idx, item) in items_arr.iter().enumerate() {
            let Some(obj) = item.as_object() else {
                continue;
            };
            let item_uid = obj
                .get("item_uid")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string())
                .unwrap_or_else(|| format!("U{:02}", idx + 1));
            let source_type = obj
                .get("source_type")
                .and_then(|v| v.as_str())
                .unwrap_or("manual");
            let raw_task_id = obj.get("task_id").and_then(|v| v.as_i64());
            // Verify task still exists to avoid FK error if deleted concurrently
            let task_id = match raw_task_id {
                Some(tid) => {
                    let exists: bool = tx
                        .query_row(
                            "SELECT EXISTS(SELECT 1 FROM packaging_tasks WHERE id = ?1)",
                            params![tid],
                            |r| r.get(0),
                        )
                        .unwrap_or(false);
                    if exists {
                        Some(tid)
                    } else {
                        None
                    }
                }
                None => None,
            };
            let task_code = obj
                .get("task_code")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let label_name = obj
                .get("label_name")
                .and_then(|v| v.as_str())
                .unwrap_or("未命名箱件");
            let length_mm = obj.get("length_mm").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let width_mm = obj.get("width_mm").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let height_mm = obj.get("height_mm").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let weight_kg = obj.get("weight_kg").and_then(|v| v.as_f64()).unwrap_or(0.0);
            let weight_source_g = obj.get("weight_source_g").and_then(|v| v.as_f64());
            let orientation_rule = obj
                .get("orientation_rule")
                .and_then(|v| v.as_str())
                .unwrap_or("this_way_up");
            let stackable = obj
                .get("stackable")
                .and_then(|v| v.as_bool())
                .unwrap_or(true);
            let fragility_level = obj
                .get("fragility_level")
                .and_then(|v| v.as_str())
                .unwrap_or("normal");

            let (placed, assigned_crate_code, layer_index) = match placement_lookup.get(&item_uid) {
                Some((cc, li)) => (1, cc.as_str(), *li),
                None => (0, "", None),
            };

            tx.execute(
                "INSERT INTO loading_plan_items (
                    plan_id, item_uid, source_type, task_id, task_code, label_name,
                    length_mm, width_mm, height_mm, weight_kg, weight_source_g,
                    orientation_rule, stackable, fragility_level,
                    placed, assigned_crate_code, layer_index, created_at
                ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18)",
                params![
                    plan_id,
                    item_uid,
                    source_type,
                    task_id,
                    task_code,
                    label_name,
                    length_mm,
                    width_mm,
                    height_mm,
                    weight_kg,
                    weight_source_g,
                    orientation_rule,
                    if stackable { 1 } else { 0 },
                    fragility_level,
                    placed,
                    assigned_crate_code,
                    layer_index,
                    now_dt,
                ],
            )
            .map_err(|err| format!("保存装载单元明细失败：{err}"))?;
        }
    }

    tx.commit()
        .map_err(|err| format!("提交装载单保存事务失败：{err}"))?;

    get_loading_plan_detail_conn(conn, plan_id)
}

pub fn list_loading_plans_conn(conn: &Connection) -> Result<Vec<LoadingPlanSummary>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT id, plan_code, plan_name, shipment_no, gap_mm,
                    total_item_count, placed_item_count, unplaced_item_count,
                    crate_used_count, total_weight_kg, overall_utilization_pct,
                    all_placed, notes, created_by, created_at, updated_at
             FROM loading_plans
             ORDER BY id DESC",
        )
        .map_err(|err| format!("failed to prepare loading plans query: {err}"))?;

    let raw_rows: Vec<(i64, LoadingPlanSummary)> = stmt
        .query_map([], |row| {
            let id: i64 = row.get(0)?;
            Ok((id, row_to_plan_summary(row, Vec::new())?))
        })
        .map_err(|err| format!("failed to query loading plans: {err}"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(|err| format!("failed to read loading plans: {err}"))?;

    let mut out = Vec::with_capacity(raw_rows.len());
    for (id, mut summary) in raw_rows {
        summary.item_codes = fetch_plan_item_codes(conn, id)?;
        out.push(summary);
    }
    Ok(out)
}

pub fn get_loading_plan_detail_conn(
    conn: &Connection,
    plan_id: i64,
) -> Result<LoadingPlanDetail, String> {
    let item_codes = fetch_plan_item_codes(conn, plan_id)?;
    let (plan, selected_crates_json, items_json, result_json) = conn
        .query_row(
            "SELECT id, plan_code, plan_name, shipment_no, gap_mm,
                    total_item_count, placed_item_count, unplaced_item_count,
                    crate_used_count, total_weight_kg, overall_utilization_pct,
                    all_placed, notes, created_by, created_at, updated_at,
                    selected_crates_json, items_json, result_json
             FROM loading_plans
             WHERE id = ?1",
            params![plan_id],
            |row| {
                let summary = row_to_plan_summary(row, item_codes.clone())?;
                let selected_crates_json: String = row.get(16)?;
                let items_json: String = row.get(17)?;
                let result_json: String = row.get(18)?;
                Ok((summary, selected_crates_json, items_json, result_json))
            },
        )
        .optional()
        .map_err(|err| format!("failed to query loading plan {plan_id}: {err}"))?
        .ok_or_else(|| format!("未找到编号为 {plan_id} 的已保存装载单"))?;

    let mut item_stmt = conn
        .prepare(
            "SELECT id, plan_id, item_uid, source_type, task_id, task_code, label_name,
                    length_mm, width_mm, height_mm, weight_kg, weight_source_g,
                    orientation_rule, stackable, fragility_level,
                    placed, assigned_crate_code, layer_index, created_at
             FROM loading_plan_items
             WHERE plan_id = ?1
             ORDER BY id ASC",
        )
        .map_err(|err| format!("failed to prepare loading plan items query: {err}"))?;

    let items = item_stmt
        .query_map(params![plan_id], row_to_plan_item)
        .map_err(|err| format!("failed to query loading plan items: {err}"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(|err| format!("failed to read loading plan items: {err}"))?;

    Ok(LoadingPlanDetail {
        plan,
        items,
        selected_crates_json,
        items_json,
        result_json,
    })
}

pub fn delete_loading_plan_conn(conn: &Connection, plan_id: i64) -> Result<(), String> {
    let changed = conn
        .execute("DELETE FROM loading_plans WHERE id = ?1", params![plan_id])
        .map_err(|err| format!("删除装载单失败：{err}"))?;
    if changed == 0 {
        return Err(format!("未找到编号为 {plan_id} 的装载单"));
    }
    Ok(())
}
