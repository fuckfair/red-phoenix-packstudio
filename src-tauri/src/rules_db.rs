//! Material-saving rules persistence: configurable thresholds, remnant inventory,
//! and the finalize/export gate. Geometry checks stay in the Python sidecar.
//! This module never rewrites contours.

use crate::db::{get_setting_conn, set_setting_conn};
use crate::tasks_db::{
    ensure_capture_project_unlocked, get_task_detail_conn, insert_audit_log_conn,
    sync_task_from_capture_project_conn, TaskDetail,
};
use rusqlite::{params, Connection, OptionalExtension, Row};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

pub const RULES_THRESHOLDS_KEY: &str = "rules.thresholds";

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct RulesThresholds {
    pub gap_min_mm: f64,
    pub gap_max_mm: f64,
    pub remnant_min_mm: f64,
    pub height_mismatch_tolerance_mm: f64,
    #[serde(default)]
    pub common_edge_gap_mm: Option<f64>,
    pub sheet_specs_mm: Vec<[f64; 2]>,
}

impl Default for RulesThresholds {
    fn default() -> Self {
        Self {
            gap_min_mm: 2.0,
            gap_max_mm: 15.0,
            remnant_min_mm: 200.0,
            height_mismatch_tolerance_mm: 0.5,
            common_edge_gap_mm: None,
            sheet_specs_mm: vec![[2000.0, 1200.0], [1200.0, 1000.0], [600.0, 400.0]],
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RemnantStock {
    pub id: i64,
    pub material_id: Option<i64>,
    pub material_name: String,
    pub thickness_mm: f64,
    pub length_mm: f64,
    pub width_mm: f64,
    pub source_batch_code: String,
    pub source_task_id: Option<i64>,
    pub source_sheet_index: Option<i64>,
    pub status: String,
    pub consumed_by_task_id: Option<i64>,
    pub consumed_by_batch_code: String,
    pub consumed_at: Option<String>,
    pub notes: String,
    pub created_at: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct RegisterRemnantInput {
    pub material_id: Option<i64>,
    pub material_name: String,
    pub thickness_mm: f64,
    pub length_mm: f64,
    pub width_mm: f64,
    #[serde(default)]
    pub source_batch_code: String,
    pub source_task_id: Option<i64>,
    pub source_sheet_index: Option<i64>,
    #[serde(default)]
    pub notes: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ThicknessAssignment {
    pub task_id: i64,
    pub sheet_thickness_mm: f64,
}

#[derive(Debug, Clone, Serialize)]
pub struct RulesGateDecision {
    pub red_count: i64,
    pub yellow_count: i64,
    pub force_unfinalized: bool,
    pub summary: String,
}

pub fn default_thresholds() -> RulesThresholds {
    RulesThresholds::default()
}

pub fn validate_thresholds(raw: &RulesThresholds) -> Result<RulesThresholds, String> {
    let gap_min = raw.gap_min_mm;
    let gap_max = raw.gap_max_mm;
    let remnant_min = raw.remnant_min_mm;
    let height_tol = raw.height_mismatch_tolerance_mm;
    if ![gap_min, gap_max, remnant_min, height_tol]
        .iter()
        .all(|v| v.is_finite())
    {
        return Err("规则阈值必须为有限毫米数值。".to_string());
    }
    if gap_min < 0.0 || gap_max <= gap_min {
        return Err("间隙阈值须满足 0 ≤ 过小阈值 < 过大阈值（mm）。".to_string());
    }
    if remnant_min <= 0.0 {
        return Err("余料最小边长必须大于 0 mm。".to_string());
    }
    if height_tol < 0.0 {
        return Err("分层总高允差必须为非负毫米数值。".to_string());
    }
    if let Some(common) = raw.common_edge_gap_mm {
        if !common.is_finite() || common < 0.0 {
            return Err("共边间距阈值必须为非负毫米数值，或留空以使用刀宽补偿。".to_string());
        }
    }
    if raw.sheet_specs_mm.is_empty() {
        return Err("至少配置一种板材规格（mm）。".to_string());
    }
    let mut sheet_specs = Vec::new();
    for pair in &raw.sheet_specs_mm {
        let length_mm = pair[0];
        let width_mm = pair[1];
        if !length_mm.is_finite() || !width_mm.is_finite() || length_mm <= 0.0 || width_mm <= 0.0 {
            return Err("板材规格的长和宽必须大于 0 mm。".to_string());
        }
        let key = ((length_mm * 1000.0).round() / 1000.0, (width_mm * 1000.0).round() / 1000.0);
        if sheet_specs.iter().any(|item: &[f64; 2]| {
            (item[0] - key.0).abs() < 1e-6 && (item[1] - key.1).abs() < 1e-6
        }) {
            continue;
        }
        sheet_specs.push([key.0, key.1]);
    }
    if sheet_specs.is_empty() {
        return Err("至少配置一种板材规格（mm）。".to_string());
    }
    Ok(RulesThresholds {
        gap_min_mm: (gap_min * 10000.0).round() / 10000.0,
        gap_max_mm: (gap_max * 10000.0).round() / 10000.0,
        remnant_min_mm: (remnant_min * 10000.0).round() / 10000.0,
        height_mismatch_tolerance_mm: (height_tol * 10000.0).round() / 10000.0,
        common_edge_gap_mm: raw
            .common_edge_gap_mm
            .map(|v| (v * 10000.0).round() / 10000.0),
        sheet_specs_mm: sheet_specs,
    })
}

pub fn load_thresholds_conn(conn: &Connection) -> Result<RulesThresholds, String> {
    let raw = get_setting_conn(conn, RULES_THRESHOLDS_KEY)?;
    let Some(text) = raw else {
        return Ok(default_thresholds());
    };
    let parsed: RulesThresholds = serde_json::from_str(&text)
        .map_err(|err| format!("规则阈值无法读取：{err}"))?;
    validate_thresholds(&parsed)
}

pub fn save_thresholds_conn(conn: &Connection, raw: &RulesThresholds) -> Result<RulesThresholds, String> {
    let clean = validate_thresholds(raw)?;
    let text = serde_json::to_string(&clean).map_err(|err| format!("规则阈值无法保存：{err}"))?;
    set_setting_conn(conn, RULES_THRESHOLDS_KEY, &text)?;
    Ok(clean)
}

fn row_to_remnant(row: &Row<'_>) -> rusqlite::Result<RemnantStock> {
    Ok(RemnantStock {
        id: row.get(0)?,
        material_id: row.get(1)?,
        material_name: row.get(2)?,
        thickness_mm: row.get(3)?,
        length_mm: row.get(4)?,
        width_mm: row.get(5)?,
        source_batch_code: row.get(6)?,
        source_task_id: row.get(7)?,
        source_sheet_index: row.get(8)?,
        status: row.get(9)?,
        consumed_by_task_id: row.get(10)?,
        consumed_by_batch_code: row.get(11)?,
        consumed_at: row.get(12)?,
        notes: row.get(13)?,
        created_at: row.get(14)?,
    })
}

const REMNANT_SELECT: &str = "SELECT id, material_id, material_name, thickness_mm, length_mm, width_mm,
    source_batch_code, source_task_id, source_sheet_index, status,
    consumed_by_task_id, consumed_by_batch_code, consumed_at, notes, created_at
    FROM remnant_stock";

pub fn list_remnants_conn(conn: &Connection, status: Option<&str>) -> Result<Vec<RemnantStock>, String> {
    let (sql, use_status) = match status.map(str::trim).filter(|s| !s.is_empty()) {
        Some(_) => (
            format!("{REMNANT_SELECT} WHERE status = ?1 ORDER BY CASE status WHEN 'available' THEN 0 ELSE 1 END, id DESC"),
            true,
        ),
        None => (
            format!("{REMNANT_SELECT} ORDER BY CASE status WHEN 'available' THEN 0 ELSE 1 END, id DESC"),
            false,
        ),
    };
    let mut stmt = conn
        .prepare(&sql)
        .map_err(|err| format!("failed to prepare remnant query: {err}"))?;
    let rows = if use_status {
        stmt.query_map(params![status.unwrap_or("").trim()], row_to_remnant)
    } else {
        stmt.query_map([], row_to_remnant)
    }
    .map_err(|err| format!("failed to query remnant stock: {err}"))?;
    rows.collect::<Result<Vec<_>, _>>()
        .map_err(|err| format!("failed to read remnant stock: {err}"))
}

fn find_available_duplicate(
    conn: &Connection,
    input: &RegisterRemnantInput,
) -> Result<Option<RemnantStock>, String> {
    let sql = format!(
        "{REMNANT_SELECT}
         WHERE status = 'available'
           AND ABS(thickness_mm - ?1) < 0.05
           AND ABS(length_mm - ?2) < 0.05
           AND ABS(width_mm - ?3) < 0.05
           AND source_batch_code = ?4
           AND ((source_task_id IS NULL AND ?5 IS NULL) OR source_task_id = ?5)
           AND ((source_sheet_index IS NULL AND ?6 IS NULL) OR source_sheet_index = ?6)
           AND ((material_id IS NULL AND ?7 IS NULL) OR material_id = ?7)
         LIMIT 1"
    );
    conn.query_row(
        &sql,
        params![
            input.thickness_mm,
            input.length_mm,
            input.width_mm,
            input.source_batch_code.trim(),
            input.source_task_id,
            input.source_sheet_index,
            input.material_id,
        ],
        row_to_remnant,
    )
    .optional()
    .map_err(|err| format!("failed to look up remnant stock: {err}"))
}

pub fn register_remnant_conn(
    conn: &Connection,
    input: &RegisterRemnantInput,
) -> Result<RemnantStock, String> {
    if !input.thickness_mm.is_finite() || input.thickness_mm <= 0.0 {
        return Err("余料板厚必须大于 0 mm。".to_string());
    }
    if !input.length_mm.is_finite() || !input.width_mm.is_finite() || input.length_mm <= 0.0 || input.width_mm <= 0.0
    {
        return Err("余料长和宽必须大于 0 mm。".to_string());
    }
    if let Some(existing) = find_available_duplicate(conn, input)? {
        return Ok(existing);
    }
    conn.execute(
        "INSERT INTO remnant_stock (
            material_id, material_name, thickness_mm, length_mm, width_mm,
            source_batch_code, source_task_id, source_sheet_index, status, notes
         ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, 'available', ?9)",
        params![
            input.material_id,
            input.material_name.trim(),
            input.thickness_mm,
            input.length_mm,
            input.width_mm,
            input.source_batch_code.trim(),
            input.source_task_id,
            input.source_sheet_index,
            input.notes.trim(),
        ],
    )
    .map_err(|err| format!("failed to register remnant: {err}"))?;
    let id = conn.last_insert_rowid();
    conn.query_row(
        &format!("{REMNANT_SELECT} WHERE id = ?1"),
        params![id],
        row_to_remnant,
    )
    .map_err(|err| format!("failed to read registered remnant {id}: {err}"))
}

pub fn consume_remnants_conn(
    conn: &mut Connection,
    remnant_ids: &[i64],
    consumed_by_task_id: Option<i64>,
    consumed_by_batch_code: &str,
) -> Result<Vec<RemnantStock>, String> {
    if remnant_ids.is_empty() {
        return Err("没有要销账的余料。".to_string());
    }
    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to start remnant consume: {err}"))?;
    let mut updated = Vec::with_capacity(remnant_ids.len());
    for id in remnant_ids {
        let current = tx
            .query_row(
                &format!("{REMNANT_SELECT} WHERE id = ?1"),
                params![id],
                row_to_remnant,
            )
            .map_err(|_| format!("余料 #{id} 不存在。"))?;
        if current.status != "available" {
            return Err(format!("余料 #{id} 当前为「{}」，不能重复销账。", current.status));
        }
        tx.execute(
            "UPDATE remnant_stock
             SET status = 'consumed',
                 consumed_by_task_id = ?2,
                 consumed_by_batch_code = ?3,
                 consumed_at = datetime('now', 'localtime')
             WHERE id = ?1 AND status = 'available'",
            params![id, consumed_by_task_id, consumed_by_batch_code.trim()],
        )
        .map_err(|err| format!("failed to consume remnant {id}: {err}"))?;
        let row = tx
            .query_row(
                &format!("{REMNANT_SELECT} WHERE id = ?1"),
                params![id],
                row_to_remnant,
            )
            .map_err(|err| format!("failed to read consumed remnant {id}: {err}"))?;
        updated.push(row);
    }
    tx.commit()
        .map_err(|err| format!("failed to commit remnant consume: {err}"))?;
    Ok(updated)
}

pub fn gate_rationality_report(
    report: &Value,
    acknowledge_yellow: bool,
    override_reason: &str,
) -> Result<RulesGateDecision, String> {
    let red_count = report
        .get("red_count")
        .and_then(|v| v.as_i64())
        .ok_or_else(|| "合理性检查没有返回红色项数量，已中止。".to_string())?;
    let yellow_count = report
        .get("yellow_count")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    let blocks = report
        .get("blocks_finalize")
        .and_then(|v| v.as_bool())
        .unwrap_or(red_count > 0);
    let summary = report
        .get("summary")
        .and_then(|v| v.as_str())
        .unwrap_or("合理性检查未通过。")
        .to_string();
    if blocks || red_count > 0 {
        let detail = report
            .get("items")
            .and_then(|v| v.as_array())
            .map(|items| {
                items
                    .iter()
                    .filter(|item| item.get("severity").and_then(|s| s.as_str()) == Some("red"))
                    .filter_map(|item| item.get("message").and_then(|m| m.as_str()))
                    .collect::<Vec<_>>()
                    .join(" ")
            })
            .unwrap_or_default();
        let message = if detail.is_empty() {
            format!("红色项阻断定稿与导出。{summary}")
        } else {
            format!("红色项阻断定稿与导出。{detail}")
        };
        return Err(message);
    }
    if yellow_count > 0 && (!acknowledge_yellow || override_reason.trim().chars().count() < 2) {
        return Err(
            "存在黄色项。确认放行并填写至少 2 个字的理由后才能继续，理由会写入留痕。".to_string(),
        );
    }
    let force_unfinalized = report
        .get("items")
        .and_then(|v| v.as_array())
        .map(|items| {
            items.iter().any(|item| {
                item.get("code").and_then(|c| c.as_str()) == Some("material_not_finalized")
            })
        })
        .unwrap_or(false);
    Ok(RulesGateDecision {
        red_count,
        yellow_count,
        force_unfinalized,
        summary,
    })
}

fn push_gap(gaps: &mut Vec<Value>, label: &str, gap_mm: f64) {
    if !gap_mm.is_finite() {
        return;
    }
    gaps.push(json!({ "label": label, "gap_mm": gap_mm }));
}

const LEGACY_SLICE_POLICY_NOTES: &[&str] = &[
    "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。",
    "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面采用二维凸包外包合并。",
    "模型尚未保存摆正姿态，已按当前导入方向沿 Z 轴切片；建议先完成摆正。",
    "模型未应用非零摆正旋转，已按当前导入方向沿 Z 轴切片；建议先核对摆正姿态。",
];

fn is_legacy_slice_policy_note(text: &str) -> bool {
    let trimmed = text.trim();
    LEGACY_SLICE_POLICY_NOTES.contains(&trimmed)
}

fn is_legacy_empty_fallback_text(text: &str) -> bool {
    !is_legacy_slice_policy_note(text) && (text.contains("无有效截面") || text.contains("沿用相邻层"))
}

fn is_legacy_multi_component_text(text: &str) -> bool {
    !is_legacy_slice_policy_note(text) && (text.contains("不连通") || text.contains("凸包外包"))
}

/// Extract scan-slicing anomaly summary from `layer_design_json.plan` for rationality checks.
/// Supports both structured fields (pack-34+) and historical records while filtering out
/// legacy unconditional policy sentences so old normal tasks never trigger false yellow cards.
pub fn extract_slicing_warnings_payload(plan: Option<&Value>) -> Value {
    use std::collections::{BTreeMap, BTreeSet};

    let mut empty_layers: BTreeSet<i64> = BTreeSet::new();
    let mut empty_sources: BTreeMap<String, String> = BTreeMap::new();
    let mut multi_layers: BTreeSet<i64> = BTreeSet::new();
    let mut minor_layers: BTreeSet<i64> = BTreeSet::new();
    let mut layer_minor_total: i64 = 0;
    let mut has_unindexed_empty = false;
    let mut has_unindexed_multi = false;

    let Some(plan_val) = plan else {
        return json!({
            "empty_fallback_layers": [],
            "empty_fallback_sources": {},
            "empty_fallback_warning": false,
            "multi_component_layers": [],
            "multi_component_warning": false,
            "minor_component_layers": [],
            "dropped_minor_component_total": 0,
        });
    };

    if let Some(arr) = plan_val.get("empty_fallback_layers").and_then(|v| v.as_array()) {
        for item in arr {
            if let Some(idx) = item.as_i64().filter(|&n| n > 0) {
                empty_layers.insert(idx);
            }
        }
    }
    if let Some(arr) = plan_val.get("multi_component_layers").and_then(|v| v.as_array()) {
        for item in arr {
            if let Some(idx) = item.as_i64().filter(|&n| n > 0) {
                multi_layers.insert(idx);
            }
        }
    }
    if let Some(arr) = plan_val.get("minor_component_layers").and_then(|v| v.as_array()) {
        for item in arr {
            if let Some(idx) = item.as_i64().filter(|&n| n > 0) {
                minor_layers.insert(idx);
            }
        }
    }

    if let Some(layers) = plan_val.get("layers").and_then(|v| v.as_array()) {
        for (pos, layer) in layers.iter().enumerate() {
            let idx = layer
                .get("layer_index")
                .and_then(|v| v.as_i64())
                .unwrap_or((pos + 1) as i64);
            let code = layer
                .get("layer_code")
                .and_then(|v| v.as_str())
                .map(str::to_string)
                .unwrap_or_else(|| format!("L{idx}"));
            let raw_warn = layer.get("warning").and_then(|v| v.as_str()).unwrap_or("");

            let is_empty = match layer.get("is_empty_fallback").and_then(|v| v.as_bool()) {
                Some(flag) => flag,
                None => is_legacy_empty_fallback_text(raw_warn),
            };
            if is_empty {
                empty_layers.insert(idx);
                if let Some(src_code) = layer
                    .get("fallback_from_layer_code")
                    .and_then(|v| v.as_str())
                    .filter(|s| !s.trim().is_empty())
                {
                    empty_sources.insert(code.clone(), src_code.trim().to_string());
                } else if let Some(src_idx) = layer
                    .get("fallback_from_layer_index")
                    .and_then(|v| v.as_i64())
                {
                    empty_sources.insert(code.clone(), format!("L{src_idx}"));
                }
            }

            let is_multi = match layer.get("is_multi_component").and_then(|v| v.as_bool()) {
                Some(flag) => flag,
                None => is_legacy_multi_component_text(raw_warn),
            };
            if is_multi {
                multi_layers.insert(idx);
            }

            if let Some(minor_cnt) = layer
                .get("dropped_minor_component_count")
                .and_then(|v| v.as_i64())
                .filter(|&n| n > 0)
            {
                minor_layers.insert(idx);
                layer_minor_total += minor_cnt;
            }
        }
    }

    if let Some(warns) = plan_val.get("warnings").and_then(|v| v.as_array()) {
        for w in warns {
            if let Some(text) = w.as_str() {
                if is_legacy_slice_policy_note(text) {
                    continue;
                }
                if is_legacy_empty_fallback_text(text) && empty_layers.is_empty() {
                    has_unindexed_empty = true;
                }
                if is_legacy_multi_component_text(text) && multi_layers.is_empty() {
                    has_unindexed_multi = true;
                }
            }
        }
    }

    let top_minor_total = plan_val
        .get("dropped_minor_component_total")
        .and_then(|v| v.as_i64())
        .unwrap_or(0)
        .max(0);
    let dropped_minor_total = top_minor_total.max(layer_minor_total);

    let has_empty = !empty_layers.is_empty()
        || plan_val
            .get("empty_fallback_warning")
            .and_then(|v| v.as_bool())
            .unwrap_or(false)
        || has_unindexed_empty;
    let has_multi = !multi_layers.is_empty()
        || plan_val
            .get("multi_component_warning")
            .and_then(|v| v.as_bool())
            .unwrap_or(false)
        || has_unindexed_multi;

    json!({
        "empty_fallback_layers": empty_layers.into_iter().collect::<Vec<_>>(),
        "empty_fallback_sources": empty_sources,
        "empty_fallback_warning": has_empty,
        "multi_component_layers": multi_layers.into_iter().collect::<Vec<_>>(),
        "multi_component_warning": has_multi,
        "minor_component_layers": minor_layers.into_iter().collect::<Vec<_>>(),
        "dropped_minor_component_total": dropped_minor_total,
    })
}

pub fn build_rationality_payload(detail: &TaskDetail) -> Value {
    let project = &detail.project;
    let layer_design = detail
        .project
        .layer_design_json
        .as_deref()
        .and_then(|s| serde_json::from_str::<Value>(s).ok());
    let plan = layer_design
        .as_ref()
        .and_then(|v| v.get("plan"))
        .filter(|v| !v.is_null());
    let nesting = detail
        .project
        .nesting_design_json
        .as_deref()
        .and_then(|s| serde_json::from_str::<Value>(s).ok());

    let mut gaps = Vec::new();
    push_gap(&mut gaps, "外扩间隙", project.offset_mm);
    if let Some(layers) = plan.and_then(|p| p.get("layers")).and_then(|v| v.as_array()) {
        for layer in layers {
            if let Some(offset) = layer.get("offset_mm").and_then(|v| v.as_f64()) {
                let code = layer
                    .get("layer_code")
                    .and_then(|v| v.as_str())
                    .unwrap_or("层");
                if (offset - project.offset_mm).abs() > 1e-6 {
                    push_gap(&mut gaps, &format!("{code} 外扩间隙"), offset);
                }
            }
        }
    }
    if let Some(part_gap) = nesting
        .as_ref()
        .and_then(|v| v.get("part_gap_mm"))
        .and_then(|v| v.as_f64())
    {
        push_gap(&mut gaps, "件间间距", part_gap);
    }

    let artifact_height = plan
        .and_then(|p| p.get("artifact_height_mm"))
        .and_then(|v| v.as_f64())
        .or_else(|| {
            layer_design
                .as_ref()
                .and_then(|v| v.get("artifact_height_mm"))
                .and_then(|v| v.as_f64())
        })
        .or(detail.task.height_mm);
    let total_liner = plan
        .and_then(|p| p.get("total_liner_height_mm"))
        .and_then(|v| v.as_f64());

    let mut contours = Vec::new();
    let mut no_pressure_layers = Vec::new();
    if let Some(layers) = plan.and_then(|p| p.get("layers")).and_then(|v| v.as_array()) {
        for (pos, layer) in layers.iter().enumerate() {
            let poly = layer.get("polyline_mm").cloned().unwrap_or(Value::Null);
            let idx = layer
                .get("layer_index")
                .and_then(|v| v.as_i64())
                .unwrap_or((pos + 1) as i64);
            let code = layer
                .get("layer_code")
                .and_then(|v| v.as_str())
                .map(str::to_string)
                .unwrap_or_else(|| format!("L{idx}"));
            no_pressure_layers.push(json!({
                "layer_index": idx,
                "layer_code": code,
                "polyline_mm": poly,
                "no_pressure_zones_applied": layer
                    .get("no_pressure_zones_applied")
                    .cloned()
                    .unwrap_or_else(|| json!([])),
            }));
            if poly.as_array().map(|a| a.len()).unwrap_or(0) < 3 {
                continue;
            }
            contours.push(json!({
                "label": code,
                "polyline_mm": poly,
                "support_blocks": layer.get("support_blocks").cloned().unwrap_or(json!([])),
            }));
        }
    }

    let is_scan_slice_plan = plan
        .and_then(|p| p.get("slice_source"))
        .and_then(|v| v.as_str())
        == Some("scan_slice");
    let no_pressure_zones = if is_scan_slice_plan {
        json!([])
    } else {
        layer_design
            .as_ref()
            .and_then(|v| v.get("no_pressure_zones"))
            .filter(|v| v.is_array())
            .cloned()
            .or_else(|| {
                plan.and_then(|p| p.get("no_pressure_zones"))
                    .filter(|v| v.is_array())
                    .cloned()
            })
            .unwrap_or_else(|| json!([]))
    };

    let (material_name, material_status) = match &detail.material {
        Some(material) => (material.name.clone(), material.status.clone()),
        None => ("未绑定材料".to_string(), "unassigned".to_string()),
    };
    let kerf = detail
        .equipment
        .as_ref()
        .map(|eq| eq.kerf_mm)
        .or_else(|| {
            nesting
                .as_ref()
                .and_then(|v| v.get("result"))
                .and_then(|v| v.get("kerf_mm"))
                .and_then(|v| v.as_f64())
        })
        .unwrap_or(0.0);

    let slicing_warnings = extract_slicing_warnings_payload(plan);

    json!({
        "gaps": gaps,
        "offset_mm": project.offset_mm,
        "tolerance_mm": project.tolerance_mm,
        "artifact_height_mm": artifact_height,
        "total_liner_height_mm": total_liner,
        "material_name": material_name,
        "material_status": material_status,
        "kerf_mm": kerf,
        "contours": contours,
        "no_pressure_zones": no_pressure_zones,
        "no_pressure_layers": no_pressure_layers,
        "slicing_warnings": slicing_warnings,
    })
}

fn layer_count_for(height_mm: f64, thickness_mm: f64) -> Result<i64, String> {
    if !height_mm.is_finite() || height_mm <= 0.0 {
        return Err("器物高度必须为大于 0 的毫米数值。".to_string());
    }
    if !thickness_mm.is_finite() || thickness_mm <= 0.0 {
        return Err("材料板厚必须为大于 0 的毫米数值。".to_string());
    }
    Ok(((height_mm / thickness_mm) - 1e-9).ceil().max(1.0) as i64)
}

pub fn apply_thickness_assignments_conn(
    conn: &mut Connection,
    assignments: &[ThicknessAssignment],
) -> Result<usize, String> {
    if assignments.is_empty() {
        return Err("没有要采纳的板厚。".to_string());
    }
    let tx = conn
        .transaction()
        .map_err(|err| format!("failed to start thickness update: {err}"))?;
    let mut changed = 0usize;
    for item in assignments {
        let detail = get_task_detail_conn(&tx, item.task_id)?;
        if detail.task.is_locked {
            return Err(format!(
                "任务 {} (v{}) 已定稿锁定，不能改板厚。",
                detail.task.task_code, detail.task.version_no
            ));
        }
        ensure_capture_project_unlocked(&tx, detail.task.capture_project_id)?;
        let mut design: Value = detail
            .project
            .layer_design_json
            .as_deref()
            .and_then(|s| serde_json::from_str(s).ok())
            .ok_or_else(|| {
                format!(
                    "任务 {} 还没有分层方案，不能按板厚重排。",
                    detail.task.task_code
                )
            })?;
        let plan = design
            .get("plan")
            .cloned()
            .filter(|v| !v.is_null())
            .ok_or_else(|| format!("任务 {} 还没有分层方案。", detail.task.task_code))?;
        let layers = plan
            .get("layers")
            .and_then(|v| v.as_array())
            .filter(|rows| !rows.is_empty())
            .ok_or_else(|| format!("任务 {} 的分层轮廓为空。", detail.task.task_code))?;
        let first = layers[0].clone();
        let poly_len = first
            .get("polyline_mm")
            .and_then(|v| v.as_array())
            .map(|rows| rows.len())
            .unwrap_or(0);
        if poly_len < 3 {
            return Err(format!("任务 {} 的切割轮廓无效。", detail.task.task_code));
        }
        let height = plan
            .get("artifact_height_mm")
            .and_then(|v| v.as_f64())
            .or_else(|| design.get("artifact_height_mm").and_then(|v| v.as_f64()))
            .or(detail.task.height_mm)
            .ok_or_else(|| format!("任务 {} 缺少器物高度。", detail.task.task_code))?;
        let count = layer_count_for(height, item.sheet_thickness_mm)?;
        let current = plan
            .get("sheet_thickness_mm")
            .and_then(|v| v.as_f64())
            .or_else(|| design.get("sheet_thickness_mm").and_then(|v| v.as_f64()))
            .unwrap_or(0.0);
        if (current - item.sheet_thickness_mm).abs() < 0.05
            && layers.len() as i64 == count
        {
            continue;
        }
        let mut repeated = Vec::with_capacity(count as usize);
        for index in 1..=count {
            let mut layer = first.clone();
            if let Some(obj) = layer.as_object_mut() {
                let z0 = (index - 1) as f64 * item.sheet_thickness_mm;
                obj.insert("layer_index".to_string(), json!(index));
                obj.insert("layer_code".to_string(), json!(format!("L{index}")));
                obj.insert("thickness_mm".to_string(), json!(item.sheet_thickness_mm));
                obj.insert("z_start_mm".to_string(), json!(z0));
                obj.insert(
                    "z_end_mm".to_string(),
                    json!(index as f64 * item.sheet_thickness_mm),
                );
            }
            repeated.push(layer);
        }
        let total = count as f64 * item.sheet_thickness_mm;
        let design_obj = design
            .as_object_mut()
            .ok_or_else(|| "分层方案不是对象。".to_string())?;
        design_obj.insert("sheet_thickness_mm".to_string(), json!(item.sheet_thickness_mm));
        let mut plan_obj = plan;
        if let Some(plan_map) = plan_obj.as_object_mut() {
            plan_map.insert("sheet_thickness_mm".to_string(), json!(item.sheet_thickness_mm));
            plan_map.insert("layer_count".to_string(), json!(count));
            plan_map.insert("total_liner_height_mm".to_string(), json!(total));
            plan_map.insert("height_excess_mm".to_string(), json!(total - height));
            plan_map.insert("layers".to_string(), Value::Array(repeated));
        }
        design_obj.insert("plan".to_string(), plan_obj);
        let text = serde_json::to_string(&design).map_err(|err| format!("分层方案无法保存：{err}"))?;
        tx.execute(
            "UPDATE capture_projects
             SET layer_design_json = ?1, updated_at = datetime('now', 'localtime')
             WHERE id = ?2",
            params![text, detail.task.capture_project_id],
        )
        .map_err(|err| format!("failed to save layer design: {err}"))?;
        sync_task_from_capture_project_conn(
            &tx,
            detail.task.capture_project_id,
            Some(&text),
            None,
            true,
        )?;
        changed += 1;
    }
    tx.commit()
        .map_err(|err| format!("failed to commit thickness update: {err}"))?;
    Ok(changed)
}

pub fn insert_rules_audit_conn(
    conn: &Connection,
    task_id: i64,
    action: &str,
    actor: &str,
    reason: &str,
    summary: &str,
) -> Result<(), String> {
    let detail = get_task_detail_conn(conn, task_id)?;
    let (name, status) = match &detail.material {
        Some(material) => (material.name.clone(), material.status.clone()),
        None => (
            detail.task.material_name.clone().unwrap_or_default(),
            detail.task.material_status.clone().unwrap_or_else(|| "unassigned".to_string()),
        ),
    };
    let details = serde_json::to_string(&json!({
        "summary": summary,
        "reason": reason.trim(),
    }))
    .ok();
    insert_audit_log_conn(
        conn,
        task_id,
        action,
        actor,
        &name,
        &status,
        reason.trim(),
        details.as_deref(),
    )?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn red_report_blocks_even_when_acknowledged() {
        let report = json!({
            "blocks_finalize": true,
            "red_count": 1,
            "yellow_count": 1,
            "summary": "存在红色项",
            "items": [
                {"code": "gap_too_small", "severity": "red", "message": "外扩间隙为 1.00 mm，小于阈值 2.00 mm。"},
                {"code": "material_not_finalized", "severity": "yellow", "message": "材料未定版"}
            ]
        });
        let err = gate_rationality_report(&report, true, "馆长特批").unwrap_err();
        assert!(err.contains("红色"));
        assert!(err.contains("1.00"));
    }

    #[test]
    fn yellow_requires_acknowledgement_and_a_reason() {
        let report = json!({
            "blocks_finalize": false,
            "red_count": 0,
            "yellow_count": 1,
            "summary": "存在黄色项",
            "items": [{"code": "gap_too_large", "severity": "yellow", "message": "间隙过大"}]
        });
        assert!(gate_rationality_report(&report, false, "确认放行").is_err());
        assert!(gate_rationality_report(&report, true, "好").is_err());
        let decision = gate_rationality_report(&report, true, "确认放行").unwrap();
        assert_eq!(decision.yellow_count, 1);
        assert!(!decision.force_unfinalized);
    }

    #[test]
    fn material_yellow_sets_the_existing_force_flag() {
        let report = json!({
            "blocks_finalize": false,
            "red_count": 0,
            "yellow_count": 1,
            "summary": "材料未定版",
            "items": [{"code": "material_not_finalized", "severity": "yellow"}]
        });
        let decision = gate_rationality_report(&report, true, "应急放行").unwrap();
        assert!(decision.force_unfinalized);
    }

    #[test]
    fn remnant_register_is_idempotent_and_then_consumed() {
        let mut conn = Connection::open_in_memory().expect("memory db");
        conn.execute_batch("PRAGMA foreign_keys = OFF;")
            .unwrap();
        conn.execute_batch(include_str!("../migrations/0015_remnants_and_rules.sql"))
            .unwrap();
        let input = RegisterRemnantInput {
            material_id: Some(3),
            material_name: "EPE-DEFAULT".to_string(),
            thickness_mm: 30.0,
            length_mm: 1000.0,
            width_mm: 600.0,
            source_batch_code: "B-1".to_string(),
            source_task_id: Some(9),
            source_sheet_index: Some(1),
            notes: String::new(),
        };
        let first = register_remnant_conn(&conn, &input).unwrap();
        let second = register_remnant_conn(&conn, &input).unwrap();
        assert_eq!(first.id, second.id);
        assert_eq!(first.status, "available");
        let consumed = consume_remnants_conn(&mut conn, &[first.id], Some(11), "B-2").unwrap();
        assert_eq!(consumed[0].status, "consumed");
        assert_eq!(consumed[0].consumed_by_task_id, Some(11));
        assert!(consume_remnants_conn(&mut conn, &[first.id], None, "").is_err());
        let available = list_remnants_conn(&conn, Some("available")).unwrap();
        assert!(available.is_empty());
    }

    #[test]
    fn extract_slicing_warnings_handles_structured_and_legacy_plans() {
        let structured = json!({
            "empty_fallback_layers": [2],
            "empty_fallback_warning": true,
            "multi_component_layers": [3],
            "multi_component_warning": true,
            "minor_component_layers": [1, 3],
            "dropped_minor_component_total": 3,
            "layers": [
                {"layer_index": 1, "layer_code": "L1", "is_empty_fallback": false, "is_multi_component": false, "dropped_minor_component_count": 2},
                {"layer_index": 2, "layer_code": "L2", "is_empty_fallback": true, "fallback_from_layer_index": 1, "fallback_from_layer_code": "L1", "is_multi_component": false},
                {"layer_index": 3, "layer_code": "L3", "is_empty_fallback": false, "is_multi_component": true, "dropped_minor_component_count": 1}
            ]
        });
        let extracted = extract_slicing_warnings_payload(Some(&structured));
        assert_eq!(extracted["empty_fallback_warning"], json!(true));
        assert_eq!(extracted["empty_fallback_layers"], json!([2]));
        assert_eq!(extracted["empty_fallback_sources"]["L2"], json!("L1"));
        assert_eq!(extracted["multi_component_warning"], json!(true));
        assert_eq!(extracted["multi_component_layers"], json!([3]));
        assert_eq!(extracted["dropped_minor_component_total"], json!(3));

        // Legacy plan containing ONLY the old unconditional L307 policy sentence must NOT trigger warnings.
        let legacy_clean = json!({
            "multi_component_layers": [],
            "multi_component_warning": false,
            "warnings": [
                "模型尚未保存摆正姿态，已按当前导入方向沿 Z 轴切片；建议先完成摆正。",
                "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。"
            ],
            "layers": [
                {"layer_index": 1, "layer_code": "L1", "is_multi_component": false, "warning": null}
            ]
        });
        let extracted_clean = extract_slicing_warnings_payload(Some(&legacy_clean));
        assert_eq!(extracted_clean["empty_fallback_warning"], json!(false));
        assert_eq!(extracted_clean["multi_component_warning"], json!(false));
        assert_eq!(extracted_clean["empty_fallback_layers"], json!([]));
        assert_eq!(extracted_clean["multi_component_layers"], json!([]));

        // Legacy plan with old text-only empty-fallback warning on L2 is detected without new booleans.
        let legacy_empty = json!({
            "warnings": [
                "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。",
                "L2 在 Z 30.0–60.0 mm 区间内无有效截面，已沿用相邻层外轮廓。"
            ],
            "layers": [
                {"layer_index": 1, "layer_code": "L1", "warning": null},
                {"layer_index": 2, "layer_code": "L2", "warning": "L2 在 Z 30.0–60.0 mm 区间内无有效截面，已沿用相邻层外轮廓。"}
            ]
        });
        let extracted_legacy = extract_slicing_warnings_payload(Some(&legacy_empty));
        assert_eq!(extracted_legacy["empty_fallback_warning"], json!(true));
        assert_eq!(extracted_legacy["empty_fallback_layers"], json!([2]));
        assert_eq!(extracted_legacy["multi_component_warning"], json!(false));

        // None / photo plan without scan fields returns clean empty summary.
        let none_res = extract_slicing_warnings_payload(None);
        assert_eq!(none_res["empty_fallback_warning"], json!(false));
        assert_eq!(none_res["multi_component_warning"], json!(false));
        assert_eq!(none_res["dropped_minor_component_total"], json!(0));
    }
}
