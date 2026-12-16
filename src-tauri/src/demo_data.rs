//! One-click full-lifecycle synthetic demo dataset for v1 acceptance.
//!
//! Built directly on top of the long-lived standard default catalog archives
//! (`standard_data`), so clearing demo data removes only `ps-demo:v1` records and
//! `ps-demo-*.png` synthetic diagrams while preserving all standard defaults and
//! ordinary workshop data. All dimensions strictly use millimetres (mm).

use crate::batches_db::{delete_nesting_batch_conn, save_nesting_batch_conn, SaveNestingBatchInput};
use crate::db::{delete_equipment_conn, delete_material_conn};
use crate::loading_db::{
    create_outer_crate_conn, delete_loading_plan_conn, delete_outer_crate_conn,
    list_outer_crates_conn, save_loading_plan_conn, OuterCrateInput, OuterCrateProfile,
    SaveLoadingPlanInput,
};
use crate::rules_db::{register_remnant_conn, RegisterRemnantInput};
use crate::standard_data::{
    ensure_standard_defaults_conn, STD_CRATE_FLIGHT, STD_CRATE_LARGE, STD_CRATE_MEDIUM,
    STD_EQ_KNIFE, STD_EQ_OUTSOURCE, STD_MAT_EPE_ACTIVE, STD_MAT_EPE_DRAFT, STD_MAT_EVA_ACTIVE,
};
use crate::tasks_db::{
    create_task_conn, create_trial_fitting_conn, delete_task_conn, finalize_task_conn,
    insert_audit_log_conn, mark_task_packed_conn, save_task_box_design_conn, FinalizeTaskInput,
    SaveTaskBoxDesignPayload, TaskInput, TrialFittingInput,
};
use rusqlite::{params, Connection, OptionalExtension};
use serde::Serialize;
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};

const DEMO_TOKEN: &str = "ps-demo:v1";
const DEMO_ACTOR: &str = "演示账号";
const LEGACY_MAT_ACTIVE_NAME: &str = "【演示】EPE珍珠棉-在用";
const LEGACY_MAT_DRAFT_NAME: &str = "【演示】EPE珍珠棉-未定版";
const LEGACY_EQ_KNIFE_NAME: &str = "【演示】振动刀";
const LEGACY_EQ_OUTSOURCE_NAME: &str = "【演示】外协";
const LEGACY_CRATE_NAME: &str = "【演示】验收木箱";

const BATCH_CUR_NAME: &str = "【演示】当月巡展拼板批次";
const BATCH_PREV_NAME: &str = "【演示】上月大件鼎类拼板批次";
const BATCH_NOTE_TOKEN: &str = "ps-demo:v1:batch";

const PLAN_MULTI_NAME: &str = "【演示】巡展多件多层装载单";
const PLAN_DING_NAME: &str = "【演示】大件青铜鼎航空箱专运装载单";
const PLAN_NOTE_TOKEN: &str = "ps-demo:v1:loading";

const REMNANT_NOTE_TOKEN: &str = "ps-demo:v1:remnant";
const CRATE_NOTE_TOKEN: &str = "ps-demo:v1:crate";

const IMG_W: u32 = 480;
const IMG_H: u32 = 360;
const PX_PER_MM: f64 = 2.0;
const OFFSET_MM: f64 = 5.0;

const TASK_CODES: [&str; 5] = [
    "DEMO-PS-V1-FLAT",
    "DEMO-PS-V1-VASE",
    "DEMO-PS-V1-BOWL",
    "DEMO-PS-V1-ORNAMENT",
    "DEMO-PS-V1-DING",
];

/// Vase bottom-wide -> top-narrow layer envelope scale ratios matching `build_vase_elevation_pts()`
/// (L1 [0..30mm]=1.00, L2 [30..60mm]=0.93, L3 [60..90mm]=0.83, L4 [90..120mm]=0.64)
const VASE_LAYER_SCALES: [f64; 4] = [1.00, 0.93, 0.83, 0.64];

#[derive(Debug, Clone, Serialize)]
pub struct DemoImportReport {
    pub already_complete: bool,
    pub created_tasks: i64,
    pub created_materials: i64,
    pub created_equipment: i64,
    pub created_batches: i64,
    pub created_loading_plans: i64,
    pub created_remnants: i64,
    pub created_crates: i64,
    pub demo_task_count: i64,
    pub demo_batch_count: i64,
    pub demo_loading_plan_count: i64,
    pub demo_remnant_count: i64,
    pub message: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct DemoClearReport {
    pub deleted_tasks: i64,
    pub deleted_materials: i64,
    pub deleted_equipment: i64,
    pub deleted_batches: i64,
    pub deleted_loading_plans: i64,
    pub deleted_remnants: i64,
    pub deleted_crates: i64,
    pub deleted_photos: i64,
    pub message: String,
}

#[derive(Clone, Copy)]
enum MatKey {
    ActiveEpe,
    DraftEpe,
    ActiveEva,
}

#[derive(Clone, Copy)]
enum EqKey {
    Knife,
    Outsource,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ShapeKind {
    FlatPanel,
    VaseTop,
    LowBowl,
    Irregular,
    LargeDing,
}

struct TaskSpec {
    code: &'static str,
    name: &'static str,
    artifact_type: &'static str,
    status: &'static str,
    shape: ShapeKind,
    height_mm: f64,
    weight_g: f64,
    thickness_mm: f64,
    layer_count: i64,
    offset_mm: f64,
    material: MatKey,
    equipment: EqKey,
    fragile: bool,
    stackable: bool,
    orientation: &'static str,
    box_type: &'static str,
    photo_file: &'static str,
    front_photo_file: &'static str,
    side_photo_file: &'static str,
    packaging_level: &'static str,
    split_sheet_demo: bool,
}

struct PreparedShape {
    base: Vec<[f64; 2]>,
    offset: Vec<[f64; 2]>,
    bbox_w: f64,
    bbox_h: f64,
    px_per_mm: f64,
}

struct SeededTask {
    id: i64,
    code: String,
    name: String,
    status: String,
    material_id: i64,
    material_name: String,
    material_grade: String,
    material_status: String,
    unit_price: f64,
    thickness_mm: f64,
    layer_count: i64,
    offset: Vec<[f64; 2]>,
    bbox_area: f64,
    contour_area: f64,
    outer_l: f64,
    outer_w: f64,
    outer_h: f64,
    weight_kg: f64,
    weight_g: f64,
    orientation: String,
    fragile: bool,
    stackable: bool,
    fragility: &'static str,
}

struct CatalogRow {
    id: i64,
    name: String,
}

struct ExistingTask {
    id: i64,
    artifact_name: String,
    notes: String,
    photo_path: Option<String>,
    front_photo_path: Option<String>,
    side_photo_path: Option<String>,
}

fn task_specs() -> [TaskSpec; 5] {
    [
        TaskSpec {
            code: "DEMO-PS-V1-FLAT",
            name: "【演示】平面书画样张",
            artifact_type: "平面书画",
            status: "draft",
            shape: ShapeKind::FlatPanel,
            height_mm: 8.0,
            weight_g: 420.0,
            thickness_mm: 10.0,
            layer_count: 1,
            offset_mm: 3.0,
            material: MatKey::DraftEpe,
            equipment: EqKey::Outsource,
            fragile: false,
            stackable: true,
            orientation: "keep_flat",
            box_type: "clamshell_case",
            photo_file: "ps-demo-flat.png",
            front_photo_file: "ps-demo-flat-front.png",
            side_photo_file: "ps-demo-flat-side.png",
            packaging_level: "grade_2",
            split_sheet_demo: false,
        },
        TaskSpec {
            code: "DEMO-PS-V1-VASE",
            name: "【演示】三视图瓶体样件",
            artifact_type: "瓶体",
            status: "designing",
            shape: ShapeKind::VaseTop,
            height_mm: 120.0,
            weight_g: 2100.0,
            thickness_mm: 30.0,
            layer_count: 4,
            offset_mm: 4.0,
            material: MatKey::ActiveEpe,
            equipment: EqKey::Knife,
            fragile: true,
            stackable: false,
            orientation: "no_invert",
            box_type: "clamshell_case",
            photo_file: "ps-demo-vase-top.png",
            front_photo_file: "ps-demo-vase-front.png",
            side_photo_file: "ps-demo-vase-side.png",
            packaging_level: "grade_1",
            split_sheet_demo: false,
        },
        TaskSpec {
            code: "DEMO-PS-V1-BOWL",
            name: "【演示】低矮瓷器样件",
            artifact_type: "低矮瓷器",
            status: "trial_pending",
            shape: ShapeKind::LowBowl,
            height_mm: 40.0,
            weight_g: 1650.0,
            thickness_mm: 20.0,
            layer_count: 2,
            offset_mm: 3.0,
            material: MatKey::ActiveEpe,
            equipment: EqKey::Knife,
            fragile: true,
            stackable: true,
            orientation: "this_way_up",
            box_type: "clamshell_case",
            photo_file: "ps-demo-bowl.png",
            front_photo_file: "ps-demo-bowl-front.png",
            side_photo_file: "ps-demo-bowl-side.png",
            packaging_level: "grade_1",
            split_sheet_demo: false,
        },
        TaskSpec {
            code: "DEMO-PS-V1-ORNAMENT",
            name: "【演示】异形摆件样件",
            artifact_type: "异形摆件",
            status: "finalized",
            shape: ShapeKind::Irregular,
            height_mm: 90.0,
            weight_g: 2800.0,
            thickness_mm: 30.0,
            layer_count: 3,
            offset_mm: 4.0,
            material: MatKey::ActiveEpe,
            equipment: EqKey::Knife,
            fragile: true,
            stackable: true,
            orientation: "no_invert",
            box_type: "wooden_crate",
            photo_file: "ps-demo-ornament.png",
            front_photo_file: "ps-demo-ornament-front.png",
            side_photo_file: "ps-demo-ornament-side.png",
            packaging_level: "grade_1",
            split_sheet_demo: false,
        },
        TaskSpec {
            code: "DEMO-PS-V1-DING",
            name: "【演示】大件青铜鼎样件",
            artifact_type: "青铜大件",
            status: "packed",
            shape: ShapeKind::LargeDing,
            height_mm: 200.0,
            weight_g: 18500.0,
            thickness_mm: 50.0,
            layer_count: 4,
            offset_mm: 5.0,
            material: MatKey::ActiveEva,
            equipment: EqKey::Knife,
            fragile: true,
            stackable: false,
            orientation: "no_invert",
            box_type: "wooden_crate",
            photo_file: "ps-demo-ding.png",
            front_photo_file: "ps-demo-ding-front.png",
            side_photo_file: "ps-demo-ding-side.png",
            packaging_level: "grade_1",
            split_sheet_demo: true,
        },
    ]
}

pub fn import_demo_dataset(
    conn: &mut Connection,
    photos_dir: &Path,
) -> Result<DemoImportReport, String> {
    fs::create_dir_all(photos_dir)
        .map_err(|err| format!("无法创建照片目录 {}: {err}", photos_dir.display()))?;

    // Ensure long-lived standard defaults exist first (materials, equipment, crates, presets)
    let (std_mat_created, std_eq_created, std_crate_created, _) =
        ensure_standard_defaults_conn(conn)?;

    let mut created_tasks = 0i64;
    let mut created_batches = 0i64;
    let mut created_plans = 0i64;
    let mut created_remnants = 0i64;
    let mut created_crates = std_crate_created;
    let mut skipped_notes: Vec<String> = Vec::new();

    let active_epe = lookup_material_by_name(conn, STD_MAT_EPE_ACTIVE)?;
    let draft_epe = lookup_material_by_name(conn, STD_MAT_EPE_DRAFT)?;
    let active_eva = lookup_material_by_name(conn, STD_MAT_EVA_ACTIVE)?;
    let knife = lookup_equipment_by_name(conn, STD_EQ_KNIFE)?;
    let outsource = lookup_equipment_by_name(conn, STD_EQ_OUTSOURCE)?;

    let mut seeded: Vec<SeededTask> = Vec::new();
    for spec in task_specs() {
        let shape = prepare_shape(spec.shape, spec.offset_mm);
        let mat = match spec.material {
            MatKey::ActiveEpe => &active_epe,
            MatKey::DraftEpe => &draft_epe,
            MatKey::ActiveEva => &active_eva,
        };
        let eq = match spec.equipment {
            EqKey::Knife => &knife,
            EqKey::Outsource => &outsource,
        };
        let existing = find_task_by_code(conn, spec.code)?;
        let task_id = if let Some(row) = existing {
            if !is_demo_task(&row.notes, &row.artifact_name) {
                skipped_notes.push(format!(
                    "编号 {} 已被非演示任务占用，未重复创建",
                    spec.code
                ));
                continue;
            }
            repair_demo_photo(photos_dir, &row.photo_path, spec.photo_file, spec.shape, spec.offset_mm)?;
            repair_demo_side_photo(
                photos_dir,
                &row.front_photo_path,
                spec.front_photo_file,
                spec.shape,
                "FRONT",
            )?;
            repair_demo_side_photo(
                photos_dir,
                &row.side_photo_path,
                spec.side_photo_file,
                spec.shape,
                "SIDE",
            )?;
            repair_demo_box_design(conn, row.id, &spec, &shape)?;
            row.id
        } else {
            let id = insert_demo_task(conn, photos_dir, &spec, &shape, mat, eq)?;
            created_tasks += 1;
            id
        };

        let status = current_status(conn, task_id)?;
        if spec.status == "finalized" && status != "finalized" && status != "packed" {
            finalize_task_conn(
                conn,
                &FinalizeTaskInput {
                    task_id,
                    actor: DEMO_ACTOR.to_string(),
                    force_unfinalized: false,
                    override_reason: String::new(),
                    acknowledge_yellow: false,
                },
            )?;
        } else if spec.status == "packed" && status != "packed" {
            if status != "finalized" {
                finalize_task_conn(
                    conn,
                    &FinalizeTaskInput {
                        task_id,
                        actor: DEMO_ACTOR.to_string(),
                        force_unfinalized: false,
                        override_reason: String::new(),
                        acknowledge_yellow: false,
                    },
                )?;
            }
            mark_task_packed_conn(conn, task_id, DEMO_ACTOR)?;
        }

        seeded.push(load_seeded(conn, task_id, &spec, &shape)?);
    }

    // Batch 1 (current month): FLAT + VASE + BOWL + ORNAMENT
    let cur_tasks: Vec<&SeededTask> = seeded
        .iter()
        .filter(|t| t.code != "DEMO-PS-V1-DING")
        .collect();
    let cur_batch_code = if let Some(existing_code) = find_marked_batch_code(conn, BATCH_CUR_NAME)? {
        existing_code
    } else if !cur_tasks.is_empty() {
        let result_json = build_batch_result(&cur_tasks, knife.id, &knife.name)?;
        let saved = save_nesting_batch_conn(
            conn,
            &SaveNestingBatchInput {
                batch_name: BATCH_CUR_NAME.to_string(),
                equipment_id: Some(knife.id),
                equipment_name: knife.name.clone(),
                notes: format!(
                    "【演示】当月多任务合成拼板批次，不是真实生产下料单。{BATCH_NOTE_TOKEN}:current"
                ),
                created_by: DEMO_ACTOR.to_string(),
                result_json,
                created_at_override: None,
            },
        )?;
        created_batches += 1;
        saved.batch.batch_code
    } else {
        "PB-DEMO-CUR".to_string()
    };

    // Batch 2 (previous month): DING -> populates previous-month cost report!
    let prev_tasks: Vec<&SeededTask> = seeded
        .iter()
        .filter(|t| t.code == "DEMO-PS-V1-DING")
        .collect();
    if find_marked_batch_code(conn, BATCH_PREV_NAME)?.is_none() && !prev_tasks.is_empty() {
        let prev_dt = previous_month_datetime(conn)?;
        let result_json = build_batch_result(&prev_tasks, knife.id, &knife.name)?;
        save_nesting_batch_conn(
            conn,
            &SaveNestingBatchInput {
                batch_name: BATCH_PREV_NAME.to_string(),
                equipment_id: Some(knife.id),
                equipment_name: knife.name.clone(),
                notes: format!(
                    "【演示】上月大件青铜鼎分块合成拼板批次（用于月度成本报表历史对比）。{BATCH_NOTE_TOKEN}:prev"
                ),
                created_by: DEMO_ACTOR.to_string(),
                result_json,
                created_at_override: Some(prev_dt),
            },
        )?;
        created_batches += 1;
    }

    // 2 Demo Remnant Stock entries (available)
    let remnant_specs = [
        (active_epe.id, active_epe.name.as_str(), 30.0, 800.0, 360.0, 1i64),
        (active_epe.id, active_epe.name.as_str(), 20.0, 650.0, 280.0, 2i64),
    ];
    for (mat_id, mat_name, thick, len, wid, sheet_idx) in remnant_specs {
        let exists: Option<i64> = conn
            .query_row(
                "SELECT id FROM remnant_stock
                 WHERE material_name = ?1
                   AND ABS(thickness_mm - ?2) < 0.05
                   AND ABS(length_mm - ?3) < 0.05
                   AND ABS(width_mm - ?4) < 0.05
                   AND INSTR(notes, ?5) > 0
                 LIMIT 1",
                params![mat_name, thick, len, wid, REMNANT_NOTE_TOKEN],
                |r| r.get(0),
            )
            .optional()
            .map_err(|err| format!("查询演示余料失败：{err}"))?;
        if exists.is_none() {
            register_remnant_conn(
                conn,
                &RegisterRemnantInput {
                    material_id: Some(mat_id),
                    material_name: mat_name.to_string(),
                    thickness_mm: thick,
                    length_mm: len,
                    width_mm: wid,
                    source_batch_code: cur_batch_code.clone(),
                    source_task_id: None,
                    source_sheet_index: Some(sheet_idx),
                    notes: format!("【演示】拼板检出整块余料（清除演示时一并移除）。{REMNANT_NOTE_TOKEN}"),
                },
            )?;
            created_remnants += 1;
        }
    }

    // Loading Plan 1: Multi-item, 2-layer plan in 标准木箱-大型 (contains no_invert + non-stackable)
    let (large_crate, c1) = resolve_named_crate(conn, STD_CRATE_LARGE, "wooden_crate")?;
    created_crates += c1;
    if find_marked_id(
        conn,
        "SELECT id FROM loading_plans WHERE plan_name = ?1 AND INSTR(notes, ?2) > 0 LIMIT 1",
        PLAN_MULTI_NAME,
        PLAN_NOTE_TOKEN,
    )?
    .is_none()
        && cur_tasks.len() >= 3
    {
        let (crates_json, items_json, result_json) =
            build_multilayer_loading_payload(&cur_tasks, &large_crate, "【演示】多件多层巡展装载");
        save_loading_plan_conn(
            conn,
            &SaveLoadingPlanInput {
                plan_name: PLAN_MULTI_NAME.to_string(),
                shipment_no: "DEMO-PS-V1-MULTI".to_string(),
                gap_mm: 20.0,
                selected_crates_json: crates_json,
                items_json,
                result_json,
                notes: format!(
                    "【演示】多件多层合成外箱装载单（含严禁倒置与不可堆叠件），不是真实运输单。{PLAN_NOTE_TOKEN}:multi"
                ),
                created_by: DEMO_ACTOR.to_string(),
            },
        )?;
        created_plans += 1;
    }

    // Loading Plan 2: Large Ding + companion items in 航空减震箱-标准 (2 layers, non-stackable + no_invert)
    let (flight_crate, c2) = resolve_named_crate(conn, STD_CRATE_FLIGHT, "flight_case")?;
    created_crates += c2;
    let ding_plan_tasks: Vec<&SeededTask> = seeded
        .iter()
        .filter(|t| {
            t.code == "DEMO-PS-V1-DING"
                || t.code == "DEMO-PS-V1-BOWL"
                || t.code == "DEMO-PS-V1-FLAT"
        })
        .collect();
    if find_marked_id(
        conn,
        "SELECT id FROM loading_plans WHERE plan_name = ?1 AND INSTR(notes, ?2) > 0 LIMIT 1",
        PLAN_DING_NAME,
        PLAN_NOTE_TOKEN,
    )?
    .is_none()
        && !ding_plan_tasks.is_empty()
    {
        let (crates_json, items_json, result_json) = build_multilayer_loading_payload(
            &ding_plan_tasks,
            &flight_crate,
            "【演示】大件青铜鼎航空箱专运",
        );
        save_loading_plan_conn(
            conn,
            &SaveLoadingPlanInput {
                plan_name: PLAN_DING_NAME.to_string(),
                shipment_no: "DEMO-PS-V1-DING".to_string(),
                gap_mm: 20.0,
                selected_crates_json: crates_json,
                items_json,
                result_json,
                notes: format!(
                    "【演示】大件青铜鼎与配套件航空箱多层装载单（含严禁倒置与不可堆叠大件）。{PLAN_NOTE_TOKEN}:ding"
                ),
                created_by: DEMO_ACTOR.to_string(),
            },
        )?;
        created_plans += 1;
    }

    let demo_task_count = count_demo_tasks(conn)?;
    let demo_batch_count = count_demo_batches(conn)?;
    let demo_loading_plan_count = count_demo_plans(conn)?;
    let demo_remnant_count = count_demo_remnants(conn)?;
    let already_complete = created_tasks == 0
        && created_batches == 0
        && created_plans == 0
        && created_remnants == 0
        && std_mat_created == 0
        && std_eq_created == 0
        && created_crates == 0;

    let mut message = if already_complete {
        format!(
            "完整流程演示数据已齐，未重复创建。当前演示任务 {demo_task_count}、拼板批次 {demo_batch_count}、余料 {demo_remnant_count}、外箱装载单 {demo_loading_plan_count}。"
        )
    } else {
        format!(
            "已导入完整流程演示数据：任务 {created_tasks}（共 {demo_task_count} 个，覆盖草稿/设计中/待试装/已定稿/已装箱）、拼板批次 {created_batches}（当月+上月）、余料 {created_remnants} 块、外箱装载单 {created_plans} 个。标准内置档案长期保留，合成图不是真实文物。"
        )
    };
    if !skipped_notes.is_empty() {
        message.push(' ');
        message.push_str(&skipped_notes.join("；"));
        message.push('。');
    }

    Ok(DemoImportReport {
        already_complete,
        created_tasks,
        created_materials: std_mat_created,
        created_equipment: std_eq_created,
        created_batches,
        created_loading_plans: created_plans,
        created_remnants,
        created_crates,
        demo_task_count,
        demo_batch_count,
        demo_loading_plan_count,
        demo_remnant_count,
        message,
    })
}

pub fn clear_demo_dataset(
    conn: &mut Connection,
    photos_dir: &Path,
) -> Result<DemoClearReport, String> {
    let mut removed_paths: Vec<PathBuf> = Vec::new();

    let batch_ids = ids_by_token(
        conn,
        "SELECT id FROM nesting_batches WHERE INSTR(notes, ?1) > 0",
        BATCH_NOTE_TOKEN,
    )?;
    for id in &batch_ids {
        delete_nesting_batch_conn(conn, *id)?;
    }

    let plan_ids = ids_by_token(
        conn,
        "SELECT id FROM loading_plans WHERE INSTR(notes, ?1) > 0",
        PLAN_NOTE_TOKEN,
    )?;
    for id in &plan_ids {
        delete_loading_plan_conn(conn, *id)?;
    }

    let deleted_remnants = conn
        .execute(
            "DELETE FROM remnant_stock WHERE INSTR(notes, ?1) > 0",
            params![REMNANT_NOTE_TOKEN],
        )
        .map_err(|err| format!("清除演示余料失败：{err}"))? as i64;

    let task_ids = demo_task_ids(conn)?;
    let mut deleted_tasks = 0i64;
    for id in task_ids {
        let files = delete_task_conn(conn, id)?;
        deleted_tasks += 1;
        for path in [
            files.photo_path,
            files.rectified_photo_path,
            files.front_photo_path,
            files.side_photo_path,
            files.orientation_photo_path,
        ]
        .into_iter()
        .flatten()
        .chain(files.trial_photo_paths)
        {
            if let Some(buf) = safe_demo_photo(photos_dir, &path) {
                if fs::remove_file(&buf).is_ok() {
                    removed_paths.push(buf);
                }
            }
        }
    }

    // Clean up any legacy demo-marked catalog items from older versions, NEVER touching standard defaults
    let mat_ids = named_marked_ids(
        conn,
        "SELECT id FROM materials WHERE name = ?1 AND test_report_no = ?2",
        &[LEGACY_MAT_ACTIVE_NAME, LEGACY_MAT_DRAFT_NAME],
        DEMO_TOKEN,
    )?;
    for id in &mat_ids {
        delete_material_conn(conn, *id)?;
    }

    let eq_ids = named_marked_ids(
        conn,
        "SELECT id FROM equipment_profiles WHERE name = ?1 AND INSTR(model, ?2) > 0",
        &[LEGACY_EQ_KNIFE_NAME, LEGACY_EQ_OUTSOURCE_NAME],
        DEMO_TOKEN,
    )?;
    for id in &eq_ids {
        delete_equipment_conn(conn, *id)?;
    }

    let crate_ids = marked_ids(
        conn,
        "SELECT id FROM outer_crates WHERE name = ?1 AND INSTR(notes, ?2) > 0",
        LEGACY_CRATE_NAME,
        CRATE_NOTE_TOKEN,
    )?;
    for id in &crate_ids {
        delete_outer_crate_conn(conn, *id)?;
    }

    if photos_dir.is_dir() {
        if let Ok(entries) = fs::read_dir(photos_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name();
                let name = name.to_string_lossy();
                if name.starts_with("ps-demo-") && name.ends_with(".png") {
                    let path = entry.path();
                    if !removed_paths.iter().any(|p| p == &path) && fs::remove_file(&path).is_ok() {
                        removed_paths.push(path);
                    }
                }
            }
        }
    }
    let deleted_photos = removed_paths.len() as i64;

    let total = deleted_tasks
        + mat_ids.len() as i64
        + eq_ids.len() as i64
        + batch_ids.len() as i64
        + plan_ids.len() as i64
        + deleted_remnants
        + crate_ids.len() as i64
        + deleted_photos;

    let message = if total == 0 {
        "没有可清除的演示数据。".to_string()
    } else {
        format!(
            "已清除演示数据：任务 {deleted_tasks}、拼板批次 {}、余料 {deleted_remnants} 块、外箱装载单 {}、合成照片 {deleted_photos}。标准内置档案、真实任务和其他照片均已保留。",
            batch_ids.len(),
            plan_ids.len()
        )
    };

    Ok(DemoClearReport {
        deleted_tasks,
        deleted_materials: mat_ids.len() as i64,
        deleted_equipment: eq_ids.len() as i64,
        deleted_batches: batch_ids.len() as i64,
        deleted_loading_plans: plan_ids.len() as i64,
        deleted_remnants,
        deleted_crates: crate_ids.len() as i64,
        deleted_photos,
        message,
    })
}

fn task_note(spec: &TaskSpec) -> String {
    let extra = match spec.shape {
        ShapeKind::FlatPanel => " 含俯/正/侧三视图与 10 mm 单层薄垫试装记录。",
        ShapeKind::VaseTop => " 含俯/正/侧三视图合成照片、上小下大剖面缩放与肩部试装记录。",
        ShapeKind::LowBowl => " 含「失败→修正」记录：首次试装间隙 5.0 mm 偏松，修正为 3.0 mm 后复测通过。",
        ShapeKind::Irregular => " 含「失败→修正」记录：轮廓自动识别漏边（宽 142.0 mm），人工补点修正至 160.0 mm 并附支撑块。",
        ShapeKind::LargeDing => " 含「失败→修正」记录：自动 ArUco 标定缺角（3/4 标记）改手动钢尺标定，大件分块排版并定稿装箱。",
    };
    format!(
        "【演示】合成样品（{}），不是真实文物。照片、轮廓与尺寸均为示意图。{extra}{DEMO_TOKEN}",
        spec.artifact_type
    )
}

fn is_demo_task(notes: &str, name: &str) -> bool {
    notes.contains(DEMO_TOKEN) || name.starts_with("【演示】")
}

fn lookup_material_by_name(conn: &Connection, name: &str) -> Result<CatalogRow, String> {
    let id: i64 = conn
        .query_row(
            "SELECT id FROM materials WHERE name = ?1 LIMIT 1",
            params![name],
            |r| r.get(0),
        )
        .map_err(|err| format!("未找到标准材料档案「{name}」：{err}"))?;
    Ok(CatalogRow {
        id,
        name: name.to_string(),
    })
}

fn lookup_equipment_by_name(conn: &Connection, name: &str) -> Result<CatalogRow, String> {
    let id: i64 = conn
        .query_row(
            "SELECT id FROM equipment_profiles WHERE name = ?1 LIMIT 1",
            params![name],
            |r| r.get(0),
        )
        .map_err(|err| format!("未找到标准设备档案「{name}」：{err}"))?;
    Ok(CatalogRow {
        id,
        name: name.to_string(),
    })
}

fn previous_month_datetime(conn: &Connection) -> Result<String, String> {
    conn.query_row(
        "SELECT strftime('%Y-%m-15 10:30:00', 'now', 'localtime', 'start of month', '-1 month')",
        [],
        |r| r.get(0),
    )
    .map_err(|err| format!("计算上月时间失败：{err}"))
}

fn insert_demo_task(
    conn: &mut Connection,
    photos_dir: &Path,
    spec: &TaskSpec,
    shape: &PreparedShape,
    mat: &CatalogRow,
    eq: &CatalogRow,
) -> Result<i64, String> {
    let create_status = match spec.status {
        "finalized" | "packed" => "designing",
        other => other,
    };
    let detail = create_task_conn(
        conn,
        &TaskInput {
            artifact_name: spec.name.to_string(),
            task_code: spec.code.to_string(),
            artifact_type: spec.artifact_type.to_string(),
            length_mm: Some(round1(shape.bbox_w)),
            width_mm: Some(round1(shape.bbox_h)),
            height_mm: Some(spec.height_mm),
            weight_g: Some(spec.weight_g),
            packaging_level: spec.packaging_level.to_string(),
            status: create_status.to_string(),
            assignee: DEMO_ACTOR.to_string(),
            notes: task_note(spec),
            orientation_notes: format!(
                "【演示】{}（合成示意，不是文物本体记录）。",
                orientation_label(spec.orientation)
            ),
            orientation_decided_by: DEMO_ACTOR.to_string(),
            material_id: Some(mat.id),
            equipment_id: Some(eq.id),
        },
    )?;

    let photo_path = photos_dir.join(spec.photo_file);
    write_synthetic_png(&photo_path, spec.shape, spec.offset_mm, spec.artifact_type)?;

    let fp = photos_dir.join(spec.front_photo_file);
    let sp = photos_dir.join(spec.side_photo_file);
    write_synthetic_elevation_png(&fp, spec.shape, "FRONT")?;
    write_synthetic_elevation_png(&sp, spec.shape, "SIDE")?;
    let front_path_str = fp.to_string_lossy().to_string();
    let side_path_str = sp.to_string_lossy().to_string();
    let three_view_json = build_three_view_json(spec, shape);

    let contour_json = contour_json(spec, shape);
    let manual_pts_json = if spec.shape == ShapeKind::Irregular {
        Some(json!(shape.base).to_string())
    } else {
        None
    };
    let layer_json = layer_design_json(spec, shape, mat.id);
    let nesting_json = single_task_nesting_json(spec, shape, eq.id);
    let calib_json = if spec.shape == ShapeKind::LargeDing {
        json!({
            "success": true,
            "failure_reason": null,
            "calibration_mode": "manual",
            "calibration_mode_label": "手动两点（自动 ArUco 缺角回退修正）",
            "board_preset": "custom",
            "auto_px_per_mm": shape.px_per_mm,
            "previous_auto_attempt": {
                "success": false,
                "detected_marker_ids": [0, 1, 3],
                "missing_marker_ids": [2],
                "failure_reason": "青铜鼎三足遮挡 2 号 ArUco 标记，仅检出 3/4 个标记"
            },
            "quality": null,
            "demo": true,
            "demo_notice": "合成标定示意（含自动标定失败改手动修正记录），不是真实文物照片。"
        })
        .to_string()
    } else {
        json!({
            "success": true,
            "failure_reason": null,
            "calibration_mode": "manual",
            "calibration_mode_label": "手动两点（演示合成尺）",
            "board_preset": "custom",
            "auto_px_per_mm": shape.px_per_mm,
            "quality": null,
            "demo": true,
            "demo_notice": "合成标定示意，不是实拍 ArUco 板，也不是真实文物照片。"
        })
        .to_string()
    };

    let p1x = 20.0 * shape.px_per_mm;
    let p2x = 120.0 * shape.px_per_mm;
    let py = (IMG_H as f64 - 24.0).max(40.0);
    let threshold_val = if spec.shape == ShapeKind::Irregular { 142 } else { 128 };

    conn.execute(
        "UPDATE capture_projects SET
            photo_path = ?1,
            photo_filename = ?2,
            photo_width_px = ?3,
            photo_height_px = ?4,
            calibration_p1_x_px = ?5,
            calibration_p1_y_px = ?6,
            calibration_p2_x_px = ?7,
            calibration_p2_y_px = ?8,
            calibration_length_mm = 100,
            px_per_mm = ?9,
            threshold_value = ?10,
            foreground_mode = 'auto',
            offset_mm = ?11,
            tolerance_mm = 0.5,
            contour_result_json = ?12,
            manual_control_points_json = ?13,
            calibration_mode = 'manual',
            board_preset = 'custom',
            marker_center_dx_mm = 100,
            marker_center_dy_mm = 0,
            calibration_params_json = ?14,
            layer_design_json = ?15,
            nesting_design_json = ?16,
            front_photo_path = ?17,
            front_photo_filename = ?18,
            front_photo_width_px = ?19,
            front_photo_height_px = ?20,
            side_photo_path = ?21,
            side_photo_filename = ?22,
            side_photo_width_px = ?23,
            side_photo_height_px = ?24,
            three_view_json = ?25,
            show_base_contour = 1,
            show_offset_contour = 1,
            show_bbox = 1,
            updated_at = datetime('now')
         WHERE id = ?26",
        params![
            photo_path.to_string_lossy().to_string(),
            spec.photo_file,
            IMG_W,
            IMG_H,
            p1x,
            py,
            p2x,
            py,
            shape.px_per_mm,
            threshold_val,
            spec.offset_mm,
            contour_json,
            manual_pts_json,
            calib_json,
            layer_json,
            nesting_json,
            front_path_str,
            spec.front_photo_file,
            IMG_W,
            IMG_H,
            side_path_str,
            spec.side_photo_file,
            IMG_W,
            IMG_H,
            three_view_json,
            detail.project.id,
        ],
    )
    .map_err(|err| format!("写入演示取型数据失败：{err}"))?;

    // Seed calibration audit log for all 5 cases
    insert_audit_log_conn(
        conn,
        detail.task.id,
        "calibration_recorded",
        DEMO_ACTOR,
        &mat.name,
        "",
        &format!(
            "完成三视图标定：比例 {:.2} px/mm（基准尺 100.0 mm，俯/正/侧三视图已标定）",
            shape.px_per_mm
        ),
        Some(
            &json!({
                "calibration_mode": "manual",
                "px_per_mm": shape.px_per_mm,
                "reference_length_mm": 100.0,
                "views_calibrated": ["top", "front", "side"]
            })
            .to_string(),
        ),
    )?;

    let (outer_l, outer_w, outer_h, inner_l, inner_w, inner_h) = box_dims(shape, spec.height_mm);
    let box_json = build_demo_box_design_json(spec, shape);
    save_task_box_design_conn(
        conn,
        detail.task.id,
        &SaveTaskBoxDesignPayload {
            box_design_json: box_json,
            unit_outer_length_mm: outer_l,
            unit_outer_width_mm: outer_w,
            unit_outer_height_mm: outer_h,
            unit_inner_length_mm: inner_l,
            unit_inner_width_mm: inner_w,
            unit_inner_height_mm: inner_h,
            box_type: spec.box_type.to_string(),
            label_orientation: spec.orientation.to_string(),
            label_fragile: spec.fragile,
            actor: DEMO_ACTOR.to_string(),
        },
    )?;

    // Seed trial fitting records (all 5 cases) and explicit failure -> fix audit records (3 cases)
    match spec.shape {
        ShapeKind::FlatPanel => {
            create_trial_fitting_conn(
                conn,
                &TrialFittingInput {
                    task_id: detail.task.id,
                    fit_rating: "good".to_string(),
                    gap_adjustment_mm: 0.0,
                    notes: format!(
                        "【演示】平面书画 10 mm 薄垫试装贴合平整，画框边缘间隙 3.0 mm 无压痕。{DEMO_TOKEN}"
                    ),
                    operator: DEMO_ACTOR.to_string(),
                },
            )?;
        }
        ShapeKind::VaseTop => {
            create_trial_fitting_conn(
                conn,
                &TrialFittingInput {
                    task_id: detail.task.id,
                    fit_rating: "slightly_tight".to_string(),
                    gap_adjustment_mm: 1.0,
                    notes: format!(
                        "【演示】三视图瓶体 L3 肩部试装略紧，建议肩部局部外扩 +1.0 mm 复测。{DEMO_TOKEN}"
                    ),
                    operator: DEMO_ACTOR.to_string(),
                },
            )?;
        }
        ShapeKind::LowBowl => {
            // Failure -> Fix #1: Gap 5.0 mm too loose -> adjusted -2.0 mm -> 3.0 mm -> re-tested good
            let first_trial = create_trial_fitting_conn(
                conn,
                &TrialFittingInput {
                    task_id: detail.task.id,
                    fit_rating: "too_loose".to_string(),
                    gap_adjustment_mm: -2.0,
                    notes: format!(
                        "【演示·失败记录】首次试装按 5.0 mm 间隙切样偏松，器身轻晃，建议间隙由 5.0 mm 收紧至 3.0 mm（修正 -2.0 mm）。{DEMO_TOKEN}"
                    ),
                    operator: DEMO_ACTOR.to_string(),
                },
            )?;
            insert_audit_log_conn(
                conn,
                detail.task.id,
                "trial_gap_applied",
                DEMO_ACTOR,
                &mat.name,
                "active",
                "失败修正：首件试装间隙 5.0 mm 过松晃动 → 调整 -2.0 mm 改为 3.0 mm 并重切复测",
                Some(
                    &json!({
                        "failure_fix": true,
                        "failure_stage": "试装间隙过松",
                        "trial_id": first_trial.id,
                        "before_label": "修正前间隙",
                        "before_value": "5.0 mm（试装过松晃动）",
                        "after_label": "修正后间隙",
                        "after_value": "3.0 mm（复测贴合良好）",
                        "delta_label": "修正差值",
                        "delta_value": "-2.0 mm",
                        "previous_offset_mm": 5.0,
                        "gap_adjustment_mm": -2.0,
                        "new_offset_mm": 3.0,
                        "fix_summary": "根据首件试装反馈将全局外扩间隙从 5.0 mm 收紧至 3.0 mm"
                    })
                    .to_string(),
                ),
            )?;
            create_trial_fitting_conn(
                conn,
                &TrialFittingInput {
                    task_id: detail.task.id,
                    fit_rating: "good".to_string(),
                    gap_adjustment_mm: 0.0,
                    notes: format!(
                        "【演示·修正后复测】间隙由 5.0 mm 改为 3.0 mm 重切后复测贴合稳固，口沿无晃动。{DEMO_TOKEN}"
                    ),
                    operator: DEMO_ACTOR.to_string(),
                },
            )?;
        }
        ShapeKind::Irregular => {
            // Failure -> Fix #2: Auto contour missed right ear -> manual node fix (+18.0 mm width) -> trial passed
            insert_audit_log_conn(
                conn,
                detail.task.id,
                "contour_manual_fixed",
                DEMO_ACTOR,
                &mat.name,
                "active",
                "失败修正：自动轮廓识别因反光漏掉右侧凸耳（宽 142.0 mm / 5 顶点）→ 人工拖点补全至 160.0 mm / 6 顶点（+18.0 mm）",
                Some(
                    &json!({
                        "failure_fix": true,
                        "failure_stage": "自动轮廓识别漏边",
                        "before_label": "自动识别（漏右侧凸耳）",
                        "before_value": "宽 142.0 mm · 面积 11280 mm² · 5 顶点（阈值 128）",
                        "after_label": "人工拖点修正后",
                        "after_value": "宽 160.0 mm · 面积 12684 mm² · 6 顶点（阈值 142）",
                        "delta_label": "轮廓补全变化",
                        "delta_value": "宽度 +18.0 mm · 面积 +1404 mm² · +1 顶点",
                        "before_bbox_width_mm": 142.0,
                        "after_bbox_width_mm": 160.0,
                        "before_area_mm2": 11280.0,
                        "after_area_mm2": 12684.0,
                        "before_vertex_count": 5,
                        "after_vertex_count": 6,
                        "before_threshold": 128,
                        "after_threshold": 142,
                        "fix_summary": "人工补点拉回右侧反光漏边，同步外扩 4.0 mm 并在 L2 层补充凸耳支撑块"
                    })
                    .to_string(),
                ),
            )?;
            create_trial_fitting_conn(
                conn,
                &TrialFittingInput {
                    task_id: detail.task.id,
                    fit_rating: "good".to_string(),
                    gap_adjustment_mm: 0.0,
                    notes: format!(
                        "【演示·修正后试装】人工补全右侧漏边轮廓并加装 L2 支撑块后切样试装，异形部位贴合完整无挤压。{DEMO_TOKEN}"
                    ),
                    operator: DEMO_ACTOR.to_string(),
                },
            )?;
        }
        ShapeKind::LargeDing => {
            // Failure -> Fix #3: Auto ArUco calibration occluded (3/4) -> manual 2-point steel ruler (0.80 px/mm)
            insert_audit_log_conn(
                conn,
                detail.task.id,
                "calibration_fallback_fixed",
                DEMO_ACTOR,
                &mat.name,
                "active",
                "失败修正：自动 ArUco 标定因三足遮挡 2 号标记失败（检出 3/4）→ 切换钢尺手动两点标定成功（0.80 px/mm）",
                Some(
                    &json!({
                        "failure_fix": true,
                        "failure_stage": "自动标定缺角失败",
                        "before_label": "首次自动 ArUco 标定",
                        "before_value": "检出 3/4 标记（缺 ID=2）· 标定失败",
                        "after_label": "改手动两点钢尺标定",
                        "after_value": "100.0 mm = 80.0 px · 0.80 px/mm",
                        "delta_label": "修正结果",
                        "delta_value": "460.0 × 360.0 mm 外廓恢复精度",
                        "before_detected_markers": 3,
                        "required_markers": 4,
                        "after_px_per_mm": 0.8,
                        "fix_summary": "改用钢尺两点标定后正常完成轮廓提取、50 mm EVA 分层与超台面分板"
                    })
                    .to_string(),
                ),
            )?;
            create_trial_fitting_conn(
                conn,
                &TrialFittingInput {
                    task_id: detail.task.id,
                    fit_rating: "good".to_string(),
                    gap_adjustment_mm: 0.0,
                    notes: format!(
                        "【演示】大件青铜鼎 50 mm 高密 EVA 分块内衬试装承重稳固，鼎耳与三足受力均匀。{DEMO_TOKEN}"
                    ),
                    operator: DEMO_ACTOR.to_string(),
                },
            )?;
        }
    }

    Ok(detail.task.id)
}

fn build_elevation_pts(shape: ShapeKind) -> Vec<[f64; 2]> {
    match shape {
        ShapeKind::FlatPanel => vec![
            [20.0, 147.0],
            [220.0, 147.0],
            [220.0, 155.0],
            [20.0, 155.0],
        ],
        ShapeKind::VaseTop => build_vase_elevation_pts(),
        ShapeKind::LowBowl => vec![
            [50.0, 115.0],
            [190.0, 115.0],
            [176.0, 138.0],
            [158.0, 155.0],
            [82.0, 155.0],
            [64.0, 138.0],
        ],
        ShapeKind::Irregular => vec![
            [64.0, 65.0],
            [132.0, 65.0],
            [178.0, 88.0],
            [188.0, 115.0],
            [168.0, 155.0],
            [42.0, 155.0],
            [42.0, 102.0],
        ],
        ShapeKind::LargeDing => vec![
            [105.0, 150.0],
            [155.0, 150.0],
            [165.0, 195.0],
            [435.0, 195.0],
            [445.0, 150.0],
            [495.0, 150.0],
            [510.0, 270.0],
            [470.0, 350.0],
            [130.0, 350.0],
            [90.0, 270.0],
        ],
    }
}

fn build_vase_elevation_pts() -> Vec<[f64; 2]> {
    // Tapered bottle silhouette in mm (image coords: y=0 at top, y=155 at bottom; height=120mm)
    vec![
        [85.5, 35.0],
        [154.5, 35.0],
        [162.0, 55.0],
        [176.0, 78.0],
        [188.0, 112.0],
        [195.0, 155.0],
        [45.0, 155.0],
        [52.0, 112.0],
        [64.0, 78.0],
        [78.0, 55.0],
    ]
}

fn build_three_view_json(spec: &TaskSpec, shape: &PreparedShape) -> String {
    let elev_pts = build_elevation_pts(spec.shape);
    let elev_offset = offset_outward(&elev_pts, 2.0);
    let elev_bbox = bbox_of(&elev_pts);
    let max_w = elev_bbox.width().max(1.0);
    let px_per_mm = shape.px_per_mm;
    let make_side_state = || {
        let image_w_mm = round1(IMG_W as f64 / px_per_mm);
        let image_h_mm = round1(IMG_H as f64 / px_per_mm);
        let ruler_len_px = 100.0 * px_per_mm;
        json!({
            "p1_px": [40.0, 310.0],
            "p2_px": [40.0, (310.0 - ruler_len_px).max(40.0)],
            "calibration_length_mm": 100.0,
            "px_per_mm": px_per_mm,
            "calibration_reference": "vertical_board",
            "threshold_value": 128,
            "foreground_mode": "auto",
            "tolerance_mm": 0.5,
            "contour_result": {
                "unit": "mm",
                "image_width_px": IMG_W,
                "image_height_px": IMG_H,
                "image_width_mm": image_w_mm,
                "image_height_mm": image_h_mm,
                "px_per_mm": px_per_mm,
                "base_px_per_mm": px_per_mm,
                "height_compensation": null,
                "threshold": 128,
                "foreground_mode": "auto",
                "resolved_foreground_mode": "dark",
                "candidate_contour_count": 1,
                "offset_mm": 0.0,
                "tolerance_mm": 0.5,
                "is_manual_edited": false,
                "base_contour": fitted_contour(&elev_pts),
                "offset_contour": fitted_contour(&elev_offset)
            },
            "manual_control_points_mm": null,
            "edit_nodes_mode": false
        })
    };

    let mut samples = Vec::new();
    let mut layer_scales = Vec::new();
    let cx = (elev_bbox.min_x + elev_bbox.max_x) * 0.5;
    for idx in 0..spec.layer_count as usize {
        let (scale, _) = layer_scale_for(spec, idx);
        let z0 = idx as f64 * spec.thickness_mm;
        let z1 = (idx + 1) as f64 * spec.thickness_mm;
        let z_mid = (z0 + z1) * 0.5;
        let w_mm = round1(max_w * scale);
        let half = w_mm * 0.5;
        let ratio = round2((z_mid / spec.height_mm.max(1.0)).min(1.0));
        samples.push(json!({
            "height_ratio": ratio,
            "z_mm": round1(z_mid),
            "width_mm": w_mm,
            "scale_ratio": scale,
            "x_left_mm": round1(cx - half),
            "x_right_mm": round1(cx + half),
            "y_img_mm": round1(elev_bbox.max_y - z_mid.min(elev_bbox.height()))
        }));
        layer_scales.push(json!({
            "layer_index": idx + 1,
            "layer_code": format!("L{}", idx + 1),
            "z_start_mm": round1(z0),
            "z_end_mm": round1(z1),
            "height_ratio_start": round2((z0 / spec.height_mm.max(1.0)).min(1.0)),
            "height_ratio_end": round2((z1 / spec.height_mm.max(1.0)).min(1.0)),
            "front_width_mm": w_mm,
            "side_width_mm": w_mm,
            "scale_x_ratio": scale,
            "scale_y_ratio": scale,
            "scale_ratio": scale,
            "scale_source": if spec.shape == ShapeKind::VaseTop || spec.shape == ShapeKind::LowBowl {
                "auto_profile"
            } else {
                "default"
            }
        }));
    }

    json!({
        "front": make_side_state(),
        "side": make_side_state(),
        "profile_result": {
            "success": true,
            "fallback_to_manual": false,
            "failure_reason": null,
            "unit": "mm",
            "mode": "dual_view",
            "artifact_height_mm": spec.height_mm,
            "sheet_thickness_mm": spec.thickness_mm,
            "layer_count": spec.layer_count,
            "front_height_mm": spec.height_mm,
            "front_max_width_mm": round1(max_w),
            "side_height_mm": spec.height_mm,
            "side_max_width_mm": round1(max_w),
            "measured_height_mm": spec.height_mm,
            "warnings": [],
            "front_profile_samples": samples,
            "side_profile_samples": samples,
            "layer_scales": layer_scales
        },
        "profile_error": null,
        "use_profile_for_layers": spec.shape == ShapeKind::VaseTop || spec.shape == ShapeKind::LowBowl
    })
    .to_string()
}

fn box_type_meta(code: &str) -> (&'static str, &'static str, &'static str) {
    match code {
        "wooden_crate" => ("木箱", "tier_2_wooden_crate", "30–200 kg"),
        "skid_wooden_crate" => ("滑木箱", "tier_3_skid_crate", "200–500 kg"),
        "over_limit" => ("超档（需专项重型结构箱）", "over_limit", "> 500 kg"),
        _ => ("囊匣", "tier_1_clamshell", "≤ 30 kg"),
    }
}

fn build_demo_box_design_json(spec: &TaskSpec, shape: &PreparedShape) -> String {
    let (outer_l, outer_w, outer_h, inner_l, inner_w, inner_h) = box_dims(shape, spec.height_mm);
    let l0 = round1(shape.bbox_w);
    let w0 = round1(shape.bbox_h);
    let h0 = round1(spec.height_mm);
    let bs = 20.0;
    let bv = 15.0;
    let wt = 5.0;
    let ratio = 0.25;
    let ratio_pct = 25.0;
    let lid_outer_h = round2(outer_h * ratio);
    let base_outer_h = round2(outer_h - lid_outer_h);
    let lid_inner_h = round2(inner_h * ratio);
    let base_inner_h = round2(inner_h - lid_inner_h);
    let weight_kg = round2(spec.weight_g / 1000.0);
    let (sel_label, _, _) = box_type_meta(spec.box_type);
    let rec_code = if weight_kg <= 30.0 {
        "clamshell_case"
    } else if weight_kg <= 200.0 {
        "wooden_crate"
    } else if weight_kg <= 500.0 {
        "skid_wooden_crate"
    } else {
        "over_limit"
    };
    let (rec_label, tier_code, tier_range_label) = box_type_meta(rec_code);

    json!({
        "unit": "mm",
        "standard": "GB/T 23862",
        "liner_source": "task_dims",
        "inputs": {
            "liner_length_mm": l0,
            "liner_width_mm": w0,
            "liner_height_mm": h0,
            "side_buffer_mm": bs,
            "vertical_buffer_mm": bv,
            "uniform_buffer": false,
            "wall_thickness_mm": wt,
            "lid_height_ratio": ratio,
            "lid_height_pct": ratio_pct
        },
        "inner_mm": {
            "length_mm": inner_l,
            "width_mm": inner_w,
            "height_mm": inner_h
        },
        "outer_mm": {
            "length_mm": outer_l,
            "width_mm": outer_w,
            "height_mm": outer_h
        },
        "lid_split_mm": {
            "lid_height_ratio": ratio,
            "lid_height_pct": ratio_pct,
            "lid_outer_height_mm": lid_outer_h,
            "base_outer_height_mm": base_outer_h,
            "lid_inner_height_mm": lid_inner_h,
            "base_inner_height_mm": base_inner_h
        },
        "weight_g": spec.weight_g,
        "weight_kg": weight_kg,
        "tier_code": tier_code,
        "tier_range_label": tier_range_label,
        "recommended_box_type": rec_code,
        "recommended_box_label": rec_label,
        "selected_box_type": spec.box_type,
        "selected_box_label": sel_label,
        "over_limit": weight_kg > 500.0,
        "warnings": [],
        "formulas": [
            {
                "key": "inner_length_mm",
                "label": "箱体内长",
                "expression": format!("内衬长 {l0:.2} + 2 × 四周余量 {bs:.2} = {inner_l:.2} mm"),
                "result_mm": inner_l
            },
            {
                "key": "inner_width_mm",
                "label": "箱体内宽",
                "expression": format!("内衬宽 {w0:.2} + 2 × 四周余量 {bs:.2} = {inner_w:.2} mm"),
                "result_mm": inner_w
            },
            {
                "key": "inner_height_mm",
                "label": "箱体内高",
                "expression": format!("内衬高 {h0:.2} + 2 × 上下余量 {bv:.2} = {inner_h:.2} mm"),
                "result_mm": inner_h
            },
            {
                "key": "outer_length_mm",
                "label": "箱体外长",
                "expression": format!("内长 {inner_l:.2} + 2 × 壁厚 {wt:.2} = {outer_l:.2} mm"),
                "result_mm": outer_l
            },
            {
                "key": "outer_width_mm",
                "label": "箱体外宽",
                "expression": format!("内宽 {inner_w:.2} + 2 × 壁厚 {wt:.2} = {outer_w:.2} mm"),
                "result_mm": outer_w
            },
            {
                "key": "outer_height_mm",
                "label": "箱体外高",
                "expression": format!("内高 {inner_h:.2} + 2 × 壁厚 {wt:.2} = {outer_h:.2} mm"),
                "result_mm": outer_h
            },
            {
                "key": "lid_outer_height_mm",
                "label": "箱盖外高",
                "expression": format!("箱体外高 {outer_h:.2} × 盖高占比 {ratio_pct:.1}% = {lid_outer_h:.2} mm"),
                "result_mm": lid_outer_h
            },
            {
                "key": "base_outer_height_mm",
                "label": "箱身外高",
                "expression": format!("箱体外高 {outer_h:.2} − 箱盖外高 {lid_outer_h:.2} = {base_outer_h:.2} mm"),
                "result_mm": base_outer_h
            }
        ],
        "demo_notice": "演示合成箱体尺寸，不是实测囊匣。"
    })
    .to_string()
}

fn repair_demo_box_design(
    conn: &Connection,
    task_id: i64,
    spec: &TaskSpec,
    shape: &PreparedShape,
) -> Result<(), String> {
    let existing_json: Option<String> = conn
        .query_row(
            "SELECT box_design_json FROM packaging_tasks WHERE id = ?1",
            params![task_id],
            |r| r.get(0),
        )
        .optional()
        .map_err(|err| format!("查询演示箱体设计失败：{err}"))?
        .flatten();
    let needs_repair = match existing_json.as_deref() {
        Some(raw) => serde_json::from_str::<Value>(raw)
            .map(|val| {
                val.get("outer_mm").and_then(|o| o.get("length_mm")).is_none()
                    || val.get("inner_mm").and_then(|i| i.get("length_mm")).is_none()
                    || val
                        .get("lid_split_mm")
                        .and_then(|l| l.get("lid_outer_height_mm"))
                        .is_none()
            })
            .unwrap_or(true),
        None => true,
    };
    if needs_repair {
        let repaired = build_demo_box_design_json(spec, shape);
        conn.execute(
            "UPDATE packaging_tasks SET box_design_json = ?1 WHERE id = ?2",
            params![repaired, task_id],
        )
        .map_err(|err| format!("修复演示箱体设计失败：{err}"))?;
    }
    Ok(())
}

fn repair_demo_photo(
    photos_dir: &Path,
    photo_path: &Option<String>,
    filename: &str,
    shape: ShapeKind,
    offset_mm: f64,
) -> Result<(), String> {
    let target = match photo_path {
        Some(path) if safe_demo_photo(photos_dir, path).is_some() => PathBuf::from(path),
        _ => photos_dir.join(filename),
    };
    if target.is_file() {
        return Ok(());
    }
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent)
            .map_err(|err| format!("无法创建演示照片目录：{err}"))?;
    }
    write_synthetic_png(&target, shape, offset_mm, "")
}

fn repair_demo_side_photo(
    photos_dir: &Path,
    photo_path: &Option<String>,
    filename: &str,
    shape: ShapeKind,
    view_tag: &str,
) -> Result<(), String> {
    let target = match photo_path {
        Some(path) if safe_demo_photo(photos_dir, path).is_some() => PathBuf::from(path),
        _ => photos_dir.join(filename),
    };
    if target.is_file() {
        return Ok(());
    }
    if let Some(parent) = target.parent() {
        fs::create_dir_all(parent)
            .map_err(|err| format!("无法创建演示照片目录：{err}"))?;
    }
    write_synthetic_elevation_png(&target, shape, view_tag)
}

fn load_seeded(
    conn: &Connection,
    task_id: i64,
    spec: &TaskSpec,
    shape: &PreparedShape,
) -> Result<SeededTask, String> {
    let (status, mat_id, mat_name, mat_grade, mat_status, price): (
        String,
        i64,
        String,
        String,
        String,
        Option<f64>,
    ) = conn
        .query_row(
            "SELECT t.status, m.id, m.name, m.grade, m.status, m.unit_price_cny_m2
             FROM packaging_tasks t
             JOIN materials m ON m.id = t.material_id
             WHERE t.id = ?1",
            params![task_id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?, r.get(5)?)),
        )
        .map_err(|err| format!("读取演示任务 {task_id} 失败：{err}"))?;
    let (outer_l, outer_w, outer_h, _, _, _) = box_dims(shape, spec.height_mm);
    let contour_area = polygon_area(&shape.base);
    let bbox_area = shape.bbox_w * shape.bbox_h;
    Ok(SeededTask {
        id: task_id,
        code: spec.code.to_string(),
        name: spec.name.to_string(),
        status,
        material_id: mat_id,
        material_name: mat_name,
        material_grade: mat_grade,
        material_status: mat_status,
        unit_price: price.unwrap_or(0.0),
        thickness_mm: spec.thickness_mm,
        layer_count: spec.layer_count,
        offset: shape.offset.clone(),
        bbox_area,
        contour_area,
        outer_l,
        outer_w,
        outer_h,
        weight_kg: round2(spec.weight_g / 1000.0),
        weight_g: spec.weight_g,
        orientation: spec.orientation.to_string(),
        fragile: spec.fragile,
        stackable: spec.stackable,
        fragility: if spec.fragile { "high" } else { "normal" },
    })
}

fn current_status(conn: &Connection, task_id: i64) -> Result<String, String> {
    conn.query_row(
        "SELECT status FROM packaging_tasks WHERE id = ?1",
        params![task_id],
        |r| r.get(0),
    )
    .map_err(|err| format!("读取任务状态失败：{err}"))
}

fn box_dims(shape: &PreparedShape, height_mm: f64) -> (f64, f64, f64, f64, f64, f64) {
    let inner_l = round1(shape.bbox_w + 40.0);
    let inner_w = round1(shape.bbox_h + 40.0);
    let inner_h = round1(height_mm + 30.0);
    let outer_l = round1(inner_l + 10.0);
    let outer_w = round1(inner_w + 10.0);
    let outer_h = round1(inner_h + 10.0);
    (outer_l, outer_w, outer_h, inner_l, inner_w, inner_h)
}

fn resolve_named_crate(
    conn: &Connection,
    preferred_name: &str,
    fallback_type: &str,
) -> Result<(OuterCrateProfile, i64), String> {
    let crates = list_outer_crates_conn(conn)?;
    if let Some(found) = crates.iter().find(|c| c.name == preferred_name) {
        return Ok((found.clone(), 0));
    }
    if let Some(found) = crates.iter().find(|c| c.name == STD_CRATE_MEDIUM) {
        return Ok((found.clone(), 0));
    }
    if let Some(found) = crates
        .iter()
        .find(|c| c.crate_type == fallback_type && c.status == "active")
    {
        return Ok((found.clone(), 0));
    }
    let created = create_outer_crate_conn(
        conn,
        &OuterCrateInput {
            name: LEGACY_CRATE_NAME.to_string(),
            crate_type: fallback_type.to_string(),
            inner_length_mm: 1200.0,
            inner_width_mm: 800.0,
            inner_height_mm: 800.0,
            max_payload_kg: 300.0,
            tare_weight_kg: 45.0,
            status: "active".to_string(),
            notes: format!("【演示】合成外箱规格，不是馆藏运输箱。{CRATE_NOTE_TOKEN}"),
        },
    )?;
    Ok((created, 1))
}

fn find_task_by_code(conn: &Connection, code: &str) -> Result<Option<ExistingTask>, String> {
    conn.query_row(
        "SELECT t.id, t.artifact_name, t.notes, cp.photo_path, cp.front_photo_path, cp.side_photo_path
         FROM packaging_tasks t
         JOIN capture_projects cp ON cp.id = t.capture_project_id
         WHERE t.task_code = ?1
         ORDER BY t.id ASC
         LIMIT 1",
        params![code],
        |r| {
            Ok(ExistingTask {
                id: r.get(0)?,
                artifact_name: r.get(1)?,
                notes: r.get(2)?,
                photo_path: r.get(3)?,
                front_photo_path: r.get(4)?,
                side_photo_path: r.get(5)?,
            })
        },
    )
    .optional()
    .map_err(|err| format!("查询任务编号 {code} 失败：{err}"))
}

fn find_marked_batch_code(conn: &Connection, name: &str) -> Result<Option<String>, String> {
    conn.query_row(
        "SELECT batch_code FROM nesting_batches WHERE batch_name = ?1 AND INSTR(notes, ?2) > 0 LIMIT 1",
        params![name, BATCH_NOTE_TOKEN],
        |r| r.get(0),
    )
    .optional()
    .map_err(|err| format!("查询演示拼板批次失败：{err}"))
}

fn find_marked_id(
    conn: &Connection,
    sql: &str,
    name: &str,
    token: &str,
) -> Result<Option<i64>, String> {
    conn.query_row(sql, params![name, token], |r| r.get(0))
        .optional()
        .map_err(|err| format!("查询演示记录失败：{err}"))
}

fn ids_by_token(conn: &Connection, sql: &str, token: &str) -> Result<Vec<i64>, String> {
    let mut stmt = conn
        .prepare(sql)
        .map_err(|err| format!("准备演示记录查询失败：{err}"))?;
    let rows = stmt
        .query_map(params![token], |r| r.get(0))
        .map_err(|err| format!("查询演示记录失败：{err}"))?;
    rows.collect::<Result<Vec<_>, _>>()
        .map_err(|err| format!("读取演示记录失败：{err}"))
}

fn marked_ids(
    conn: &Connection,
    sql: &str,
    name: &str,
    token: &str,
) -> Result<Vec<i64>, String> {
    let mut stmt = conn
        .prepare(sql)
        .map_err(|err| format!("准备演示记录查询失败：{err}"))?;
    let rows = stmt
        .query_map(params![name, token], |r| r.get(0))
        .map_err(|err| format!("查询演示记录失败：{err}"))?;
    rows.collect::<Result<Vec<_>, _>>()
        .map_err(|err| format!("读取演示记录失败：{err}"))
}

fn named_marked_ids(
    conn: &Connection,
    sql: &str,
    names: &[&str],
    token: &str,
) -> Result<Vec<i64>, String> {
    let mut ids = Vec::new();
    for name in names {
        if let Some(id) = conn
            .query_row(sql, params![name, token], |r| r.get(0))
            .optional()
            .map_err(|err| format!("查询演示档案失败：{err}"))?
        {
            ids.push(id);
        }
    }
    Ok(ids)
}

fn demo_task_ids(conn: &Connection) -> Result<Vec<i64>, String> {
    let mut ids = Vec::new();
    for code in TASK_CODES {
        if let Some(row) = find_task_by_code(conn, code)? {
            if is_demo_task(&row.notes, &row.artifact_name) {
                ids.push(row.id);
            }
        }
    }
    Ok(ids)
}

fn count_demo_tasks(conn: &Connection) -> Result<i64, String> {
    Ok(demo_task_ids(conn)?.len() as i64)
}

fn count_demo_batches(conn: &Connection) -> Result<i64, String> {
    conn.query_row(
        "SELECT COUNT(*) FROM nesting_batches WHERE INSTR(notes, ?1) > 0",
        params![BATCH_NOTE_TOKEN],
        |r| r.get(0),
    )
    .map_err(|err| format!("统计演示批次失败：{err}"))
}

fn count_demo_plans(conn: &Connection) -> Result<i64, String> {
    conn.query_row(
        "SELECT COUNT(*) FROM loading_plans WHERE INSTR(notes, ?1) > 0",
        params![PLAN_NOTE_TOKEN],
        |r| r.get(0),
    )
    .map_err(|err| format!("统计演示装载单失败：{err}"))
}

fn count_demo_remnants(conn: &Connection) -> Result<i64, String> {
    conn.query_row(
        "SELECT COUNT(*) FROM remnant_stock WHERE INSTR(notes, ?1) > 0",
        params![REMNANT_NOTE_TOKEN],
        |r| r.get(0),
    )
    .map_err(|err| format!("统计演示余料失败：{err}"))
}

fn safe_demo_photo(photos_dir: &Path, photo_path: &str) -> Option<PathBuf> {
    let candidate = PathBuf::from(photo_path);
    let name = candidate.file_name()?.to_string_lossy();
    if !name.starts_with("ps-demo-") || !name.ends_with(".png") {
        return None;
    }
    if candidate.starts_with(photos_dir) {
        Some(candidate)
    } else {
        None
    }
}

fn prepare_shape(kind: ShapeKind, offset_mm: f64) -> PreparedShape {
    let (base, px_per_mm) = match kind {
        ShapeKind::FlatPanel => (
            vec![[20.0, 32.0], [220.0, 32.0], [220.0, 142.0], [20.0, 142.0]],
            PX_PER_MM,
        ),
        ShapeKind::VaseTop => (ellipse_points(120.0, 95.0, 75.0, 75.0, 20), PX_PER_MM),
        ShapeKind::LowBowl => (ellipse_points(120.0, 90.0, 70.0, 48.0, 16), PX_PER_MM),
        ShapeKind::Irregular => (
            vec![
                [28.0, 48.0],
                [150.0, 36.0],
                [188.0, 78.0],
                [176.0, 132.0],
                [96.0, 150.0],
                [28.0, 112.0],
            ],
            PX_PER_MM,
        ),
        // Large Bronze Ding: 460 x 360 mm in mm space, imaged at 0.8 px/mm inside 480x360 photo
        ShapeKind::LargeDing => (
            vec![
                [70.0, 60.0],
                [530.0, 60.0],
                [530.0, 420.0],
                [70.0, 420.0],
            ],
            0.8,
        ),
    };
    let offset = match kind {
        ShapeKind::FlatPanel | ShapeKind::LargeDing => {
            let bb = bbox_of(&base);
            vec![
                [bb.min_x - offset_mm, bb.min_y - offset_mm],
                [bb.max_x + offset_mm, bb.min_y - offset_mm],
                [bb.max_x + offset_mm, bb.max_y + offset_mm],
                [bb.min_x - offset_mm, bb.max_y + offset_mm],
            ]
        }
        _ => offset_outward(&base, offset_mm),
    };
    let bbox = bbox_of(&base);
    PreparedShape {
        base,
        offset,
        bbox_w: bbox.width(),
        bbox_h: bbox.height(),
        px_per_mm,
    }
}

fn scale_poly_around_centroid(pts: &[[f64; 2]], scale: f64) -> Vec<[f64; 2]> {
    if pts.is_empty() || (scale - 1.0).abs() < 1e-6 {
        return pts.to_vec();
    }
    let n = pts.len() as f64;
    let cx = pts.iter().map(|p| p[0]).sum::<f64>() / n;
    let cy = pts.iter().map(|p| p[1]).sum::<f64>() / n;
    pts.iter()
        .map(|p| [round1(cx + (p[0] - cx) * scale), round1(cy + (p[1] - cy) * scale)])
        .collect()
}

fn contour_json(spec: &TaskSpec, shape: &PreparedShape) -> String {
    let image_w_mm = round1(IMG_W as f64 / shape.px_per_mm);
    let image_h_mm = round1(IMG_H as f64 / shape.px_per_mm);
    let is_manual = spec.shape == ShapeKind::Irregular;
    let threshold = if is_manual { 142 } else { 128 };
    json!({
        "unit": "mm",
        "image_width_px": IMG_W,
        "image_height_px": IMG_H,
        "image_width_mm": image_w_mm,
        "image_height_mm": image_h_mm,
        "px_per_mm": shape.px_per_mm,
        "base_px_per_mm": shape.px_per_mm,
        "height_compensation": null,
        "threshold": threshold,
        "foreground_mode": "auto",
        "resolved_foreground_mode": "dark",
        "candidate_contour_count": 1,
        "offset_mm": spec.offset_mm,
        "tolerance_mm": 0.5,
        "is_manual_edited": is_manual,
        "demo_notice": "合成轮廓，不是真实文物外形。",
        "base_contour": fitted_contour(&shape.base),
        "offset_contour": fitted_contour(&shape.offset)
    })
    .to_string()
}

fn fitted_contour(pts: &[[f64; 2]]) -> Value {
    let bbox = bbox_of(pts);
    let area = polygon_area(pts);
    let peri = polygon_perimeter(pts);
    json!({
        "raw_point_count": pts.len(),
        "simplified_point_count": pts.len(),
        "max_error_mm": 0.0,
        "area_mm2": round1(area),
        "perimeter_mm": round1(peri),
        "bbox_mm": bbox.json(),
        "obb_mm": {
            "length_mm": round1(bbox.width()),
            "width_mm": round1(bbox.height()),
            "angle_deg": 0.0,
            "corners_mm": pts
        },
        "polyline_mm": pts,
        "control_points_mm": pts,
        "bezier_segments_mm": bezier_of(pts)
    })
}

fn layer_scale_for(spec: &TaskSpec, layer_idx: usize) -> (f64, &'static str) {
    match spec.shape {
        ShapeKind::VaseTop => {
            let s = VASE_LAYER_SCALES.get(layer_idx).copied().unwrap_or(0.64);
            (s, "auto_profile")
        }
        ShapeKind::LowBowl => {
            let s = if layer_idx == 0 { 0.82 } else { 1.0 };
            (s, "auto_profile")
        }
        _ => (1.0, "default"),
    }
}

fn layer_design_json(spec: &TaskSpec, shape: &PreparedShape, material_id: i64) -> String {
    let mut layers = Vec::new();
    for i in 0..spec.layer_count {
        let (scale, source) = layer_scale_for(spec, i as usize);
        let scaled = if (scale - 1.0).abs() < 1e-6 {
            shape.offset.clone()
        } else {
            let scaled_base = scale_poly_around_centroid(&shape.base, scale);
            offset_outward(&scaled_base, spec.offset_mm)
        };
        let z0 = spec.thickness_mm * i as f64;
        let z1 = spec.thickness_mm * (i + 1) as f64;
        let bbox = bbox_of(&scaled);
        let support_blocks = if spec.shape == ShapeKind::Irregular && i == 1 {
            json!([{
                "id": "sb-orn-1",
                "label": "右侧凸耳承托块",
                "shape": "rect",
                "assembly_order": 1,
                "center_x_mm": 172.0,
                "center_y_mm": 96.0,
                "width_mm": 28.0,
                "height_mm": 36.0,
                "notes": "人工补全漏边后配套添加的悬空部位承托块"
            }])
        } else {
            json!([])
        };
        layers.push(json!({
            "layer_index": i + 1,
            "layer_code": format!("L{}", i + 1),
            "z_start_mm": round1(z0),
            "z_end_mm": round1(z1),
            "thickness_mm": spec.thickness_mm,
            "scale_ratio": scale,
            "scale_x_ratio": scale,
            "scale_y_ratio": scale,
            "scale_source": source,
            "offset_mm": spec.offset_mm,
            "bbox_mm": bbox.json(),
            "area_mm2": round1(polygon_area(&scaled)),
            "perimeter_mm": round1(polygon_perimeter(&scaled)),
            "raw_vertex_count": scaled.len(),
            "polyline_mm": scaled,
            "bezier_segments_mm": bezier_of(&scaled),
            "support_blocks": support_blocks
        }));
    }
    json!({
        "artifact_height_mm": spec.height_mm,
        "material_id": material_id,
        "sheet_thickness_mm": spec.thickness_mm,
        "export_mode": "multi_layer",
        "selected_layer_index": 1,
        "show_layer_preview": true,
        "plan": {
            "unit": "mm",
            "artifact_height_mm": spec.height_mm,
            "sheet_thickness_mm": spec.thickness_mm,
            "layer_count": spec.layer_count,
            "total_liner_height_mm": round1(spec.thickness_mm * spec.layer_count as f64),
            "height_excess_mm": round1(spec.thickness_mm * spec.layer_count as f64 - spec.height_mm),
            "default_offset_mm": spec.offset_mm,
            "tolerance_mm": 0.5,
            "layers": layers
        }
    })
    .to_string()
}

fn single_task_nesting_json(spec: &TaskSpec, shape: &PreparedShape, equipment_id: i64) -> String {
    let margin = 10.0;
    let gap = 10.0;
    let (sheet_l, sheet_w) = if spec.split_sheet_demo {
        (1100.0, 600.0)
    } else {
        (1000.0, 600.0)
    };
    let sheet_area = sheet_l * sheet_w;
    let mut sheets: Vec<Value> = Vec::new();
    let mut current_parts: Vec<Value> = Vec::new();
    let mut x = margin;
    let mut y = margin;
    let mut row_h = 0.0;
    let mut sheet_idx = 1i64;
    let mut total_used = 0.0;
    let mut total_bbox_used = 0.0;

    let flush_sheet = |sheets: &mut Vec<Value>, parts: &mut Vec<Value>, s_idx: i64| {
        if parts.is_empty() {
            return;
        }
        let s_used: f64 = parts
            .iter()
            .map(|p| p["area_mm2"].as_f64().unwrap_or(0.0))
            .sum();
        let s_bbox: f64 = parts
            .iter()
            .map(|p| {
                p["placed_width_mm"].as_f64().unwrap_or(0.0)
                    * p["placed_height_mm"].as_f64().unwrap_or(0.0)
            })
            .sum();
        sheets.push(json!({
            "sheet_index": s_idx,
            "sheet_code": format!("S{s_idx}"),
            "sheet_length_mm": sheet_l,
            "sheet_width_mm": sheet_w,
            "sheet_area_mm2": sheet_area,
            "part_count": parts.len(),
            "used_contour_area_mm2": round1(s_used),
            "used_bbox_area_mm2": round1(s_bbox),
            "utilization_pct": round2(s_used / sheet_area * 100.0),
            "bbox_utilization_pct": round2(s_bbox / sheet_area * 100.0),
            "collision_check": collision_ok(gap),
            "parts": parts.clone()
        }));
        parts.clear();
    };

    for i in 0..spec.layer_count {
        let (scale, _) = layer_scale_for(spec, i as usize);
        let scaled = scale_poly_around_centroid(&shape.offset, scale);
        let part_bbox = bbox_of(&scaled);
        if x + part_bbox.width() + margin > sheet_l {
            x = margin;
            y += row_h + gap;
            row_h = 0.0;
        }
        if y + part_bbox.height() + margin > sheet_w {
            flush_sheet(&mut sheets, &mut current_parts, sheet_idx);
            sheet_idx += 1;
            x = margin;
            y = margin;
            row_h = 0.0;
        }
        let placed = translate_poly(&scaled, x - part_bbox.min_x, y - part_bbox.min_y);
        let pb = bbox_of(&placed);
        let area = polygon_area(&scaled);
        total_used += area;
        total_bbox_used += pb.width() * pb.height();
        current_parts.push(json!({
            "layer_index": i + 1,
            "layer_code": format!("L{}", i + 1),
            "sheet_index": sheet_idx,
            "x_mm": round1(x),
            "y_mm": round1(y),
            "placed_width_mm": round1(pb.width()),
            "placed_height_mm": round1(pb.height()),
            "rotation_deg": 0,
            "thickness_mm": spec.thickness_mm,
            "offset_mm": spec.offset_mm,
            "scale_ratio": scale,
            "z_start_mm": round1(spec.thickness_mm * i as f64),
            "z_end_mm": round1(spec.thickness_mm * (i + 1) as f64),
            "area_mm2": round1(area),
            "perimeter_mm": round1(polygon_perimeter(&scaled)),
            "bbox_mm": pb.json(),
            "placed_polyline_mm": placed
        }));
        x += pb.width() + gap;
        row_h = row_h.max(pb.height());
    }
    flush_sheet(&mut sheets, &mut current_parts, sheet_idx);

    let sheet_count = sheets.len().max(1) as i64;
    let total_sheet_area = sheet_area * sheet_count as f64;
    let split_required = sheet_count > 1;
    let msg = if split_required {
        format!(
            "【演示】大件青铜鼎超出单板幅面，已自动分板为 {sheet_count} 张（S1–S{sheet_count}）并校验零重叠。"
        )
    } else {
        "【演示】合成单任务排版，不是生产下料结果。".to_string()
    };

    let result = json!({
        "unit": "mm",
        "sheet_length_mm": sheet_l,
        "sheet_width_mm": sheet_w,
        "margin_mm": margin,
        "part_gap_mm": gap,
        "kerf_mm": 0.2,
        "effective_gap_mm": gap,
        "allow_rotation": true,
        "total_layers": spec.layer_count,
        "placed_count": spec.layer_count,
        "unplaced_count": 0,
        "sheet_count": sheet_count,
        "split_required": split_required,
        "has_unplaced": false,
        "total_sheet_area_mm2": total_sheet_area,
        "total_contour_area_mm2": round1(total_used),
        "total_bbox_area_mm2": round1(total_bbox_used),
        "overall_utilization_pct": round2(total_used / total_sheet_area * 100.0),
        "overall_bbox_utilization_pct": round2(total_bbox_used / total_sheet_area * 100.0),
        "collision_check": collision_ok(gap),
        "messages": [msg],
        "unplaced_layers": [],
        "sheets": sheets
    });
    json!({
        "equipment_id": equipment_id,
        "sheet_length_mm": sheet_l,
        "sheet_width_mm": sheet_w,
        "margin_mm": margin,
        "part_gap_mm": gap,
        "allow_rotation": true,
        "forced_rotation_deg": null,
        "active_sheet_index": 1,
        "result": result
    })
    .to_string()
}

struct BatchGroup {
    key: String,
    label: String,
    material_id: i64,
    material_name: String,
    material_grade: String,
    material_status: String,
    price: f64,
    thickness: f64,
    tasks: Vec<usize>,
}

fn build_batch_result(
    tasks: &[&SeededTask],
    _equipment_id: i64,
    _equipment_name: &str,
) -> Result<String, String> {
    let mut groups: Vec<BatchGroup> = Vec::new();
    for (idx, task) in tasks.iter().enumerate() {
        let key = format!("{}|{:.1}", task.material_id, task.thickness_mm);
        if let Some(group) = groups.iter_mut().find(|g| g.key == key) {
            group.tasks.push(idx);
        } else {
            groups.push(BatchGroup {
                key,
                label: format!("{} · {:.0} mm", task.material_name, task.thickness_mm),
                material_id: task.material_id,
                material_name: task.material_name.clone(),
                material_grade: task.material_grade.clone(),
                material_status: task.material_status.clone(),
                price: task.unit_price,
                thickness: task.thickness_mm,
                tasks: vec![idx],
            });
        }
    }

    let margin = 10.0;
    let gap = 10.0;
    let mut group_json = Vec::new();
    let mut allocations = Vec::new();
    let mut total_sheets = 0i64;
    let mut total_contour = 0.0;
    let mut total_bbox = 0.0;
    let mut total_alloc = 0.0;
    let mut total_cost = 0.0;
    let mut single_sheets = 0i64;
    let mut unfinalized_notices = Vec::new();

    for (gi, group) in groups.iter().enumerate() {
        let mut x = margin;
        let mut y = margin;
        let mut row_h = 0.0;
        let mut parts = Vec::new();
        let mut sheet_l: f64 = 400.0;
        let mut sheet_w: f64 = 200.0;
        let mut group_contour = 0.0;
        let mut group_bbox = 0.0;
        let mut ownership = Vec::new();

        for task_idx in &group.tasks {
            let task = tasks[*task_idx];
            let local_bbox = bbox_of(&task.offset);
            let mut task_bbox_sum = 0.0;
            let mut task_contour_sum = 0.0;
            let mut layer_codes = Vec::new();
            for layer_i in 0..task.layer_count {
                if x + local_bbox.width() + margin > 1200.0 {
                    x = margin;
                    y += row_h + gap;
                    row_h = 0.0;
                }
                let placed = translate_poly(
                    &task.offset,
                    x - local_bbox.min_x,
                    y - local_bbox.min_y,
                );
                let pb = bbox_of(&placed);
                let area = polygon_area(&task.offset);
                let bbox_area = local_bbox.width() * local_bbox.height();
                parts.push(json!({
                    "part_code": format!("{}-L{}", task.code, layer_i + 1),
                    "task_id": task.id,
                    "task_code": task.code,
                    "artifact_name": task.name,
                    "version_no": 1,
                    "task_status": task.status,
                    "is_unfinalized": task.status != "finalized" && task.status != "packed",
                    "layer_index": layer_i + 1,
                    "layer_code": format!("L{}", layer_i + 1),
                    "sheet_index": 1,
                    "x_mm": round1(x),
                    "y_mm": round1(y),
                    "placed_width_mm": round1(pb.width()),
                    "placed_height_mm": round1(pb.height()),
                    "rotation_deg": 0,
                    "thickness_mm": task.thickness_mm,
                    "offset_mm": OFFSET_MM,
                    "scale_ratio": 1.0,
                    "z_start_mm": round1(task.thickness_mm * layer_i as f64),
                    "z_end_mm": round1(task.thickness_mm * (layer_i + 1) as f64),
                    "area_mm2": round1(area),
                    "perimeter_mm": round1(polygon_perimeter(&task.offset)),
                    "bbox_area_mm2": round1(bbox_area),
                    "bbox_share_ratio": 0.0,
                    "bbox_share_pct": 0.0,
                    "allocated_area_mm2": 0.0,
                    "allocated_area_m2": 0.0,
                    "allocated_cost_cny": 0.0,
                    "bbox_mm": pb.json(),
                    "placed_polyline_mm": placed
                }));
                x += local_bbox.width() + gap;
                row_h = row_h.max(local_bbox.height());
                sheet_l = sheet_l.max(x + margin - gap);
                sheet_w = sheet_w.max(y + row_h + margin);
                task_bbox_sum += bbox_area;
                task_contour_sum += area;
                layer_codes.push(format!("L{}", layer_i + 1));
            }
            group_contour += task_contour_sum;
            group_bbox += task_bbox_sum;
            ownership.push(json!({
                "task_id": task.id,
                "task_code": task.code,
                "artifact_name": task.name,
                "version_no": 1,
                "task_status": task.status,
                "is_unfinalized": task.status != "finalized" && task.status != "packed",
                "layer_codes": layer_codes,
                "allocated_area_mm2": round1(task_bbox_sum),
                "allocated_area_m2": round2(task_bbox_sum / 1_000_000.0)
            }));
        }

        sheet_l = round1(sheet_l.max(400.0));
        sheet_w = round1(sheet_w.max(200.0));
        let sheet_area = sheet_l * sheet_w;
        let share_den = group_bbox.max(1.0);
        let part_count = parts.len();
        for part in parts.iter_mut() {
            let bbox_area = part
                .get("bbox_area_mm2")
                .and_then(|v| v.as_f64())
                .unwrap_or(0.0);
            let share = bbox_area / share_den;
            let alloc = sheet_area * share;
            let cost = alloc / 1_000_000.0 * group.price;
            if let Some(obj) = part.as_object_mut() {
                obj.insert("bbox_share_ratio".to_string(), json!(round2(share)));
                obj.insert("bbox_share_pct".to_string(), json!(round2(share * 100.0)));
                obj.insert("allocated_area_mm2".to_string(), json!(round1(alloc)));
                obj.insert(
                    "allocated_area_m2".to_string(),
                    json!(round2(alloc / 1_000_000.0)),
                );
                obj.insert("allocated_cost_cny".to_string(), json!(round2(cost)));
            }
        }
        let util = group_contour / sheet_area * 100.0;
        let bbox_util = group_bbox / sheet_area * 100.0;
        let single = group.tasks.len() as i64;
        total_sheets += 1;
        single_sheets += single;
        total_contour += group_contour;
        total_bbox += group_bbox;
        let group_cost = sheet_area / 1_000_000.0 * group.price;
        total_alloc += sheet_area;
        total_cost += group_cost;

        group_json.push(json!({
            "group_index": gi,
            "group_key": group.key,
            "group_label": group.label,
            "material_id": group.material_id,
            "material_name": group.material_name,
            "material_grade": group.material_grade,
            "material_status": group.material_status,
            "material_unfinalized": group.material_status != "active",
            "unit_price_cny_m2": group.price,
            "sheet_thickness_mm": group.thickness,
            "task_ids": group.tasks.iter().map(|i| tasks[*i].id).collect::<Vec<_>>(),
            "task_count": group.tasks.len(),
            "total_parts": part_count,
            "placed_count": part_count,
            "unplaced_count": 0,
            "unplaced_parts": [],
            "sheet_count": 1,
            "total_sheet_area_mm2": sheet_area,
            "total_sheet_area_m2": round2(sheet_area / 1_000_000.0),
            "total_contour_area_mm2": round1(group_contour),
            "total_bbox_area_mm2": round1(group_bbox),
            "total_material_cost_cny": round2(group_cost),
            "overall_utilization_pct": round2(util),
            "overall_bbox_utilization_pct": round2(bbox_util),
            "single_task_sheet_count": single,
            "sheets_saved": (single - 1).max(0),
            "single_task_utilization_pct": round2(util / single as f64),
            "single_task_bbox_utilization_pct": round2(bbox_util / single as f64),
            "utilization_gain_pct": round2(util - util / single as f64),
            "bbox_utilization_gain_pct": round2(bbox_util - bbox_util / single as f64),
            "collision_check": collision_ok(gap),
            "sheets": [{
                "sheet_index": 1,
                "sheet_code": format!("G{}-S1", gi + 1),
                "sheet_length_mm": sheet_l,
                "sheet_width_mm": sheet_w,
                "sheet_area_mm2": sheet_area,
                "sheet_area_m2": round2(sheet_area / 1_000_000.0),
                "sheet_cost_cny": round2(group_cost),
                "part_count": part_count,
                "task_count": group.tasks.len(),
                "tasks_on_sheet": ownership,
                "used_contour_area_mm2": round1(group_contour),
                "used_bbox_area_mm2": round1(group_bbox),
                "utilization_pct": round2(util),
                "bbox_utilization_pct": round2(bbox_util),
                "collision_check": collision_ok(gap),
                "parts": parts
            }]
        }));
    }

    for &task in tasks {
        let share_sheets = groups
            .iter()
            .find(|g| g.tasks.iter().any(|i| tasks[*i].id == task.id))
            .map(|g| {
                let sheet_bbox: f64 = g
                    .tasks
                    .iter()
                    .map(|i| tasks[*i].bbox_area * tasks[*i].layer_count as f64)
                    .sum();
                let sheet_area_guess = group_json.iter().find_map(|gj| {
                    if gj.get("group_key").and_then(|v| v.as_str()) == Some(g.key.as_str()) {
                        gj.get("total_sheet_area_mm2").and_then(|v| v.as_f64())
                    } else {
                        None
                    }
                });
                (sheet_bbox, sheet_area_guess.unwrap_or(sheet_bbox))
            });
        let (sheet_bbox, sheet_area) = share_sheets.unwrap_or((task.bbox_area, task.bbox_area));
        let task_bbox = task.bbox_area * task.layer_count as f64;
        let alloc = if sheet_bbox > 0.0 {
            sheet_area * (task_bbox / sheet_bbox)
        } else {
            0.0
        };
        let cost = alloc / 1_000_000.0 * task.unit_price;
        let unfinalized = task.status != "finalized" && task.status != "packed";
        if unfinalized {
            unfinalized_notices.push(json!({
                "task_id": task.id,
                "task_code": task.code,
                "artifact_name": task.name,
                "version_no": 1,
                "status": task.status,
                "status_label": status_label(&task.status)
            }));
        }
        allocations.push(json!({
            "task_id": task.id,
            "task_code": task.code,
            "artifact_name": task.name,
            "version_no": 1,
            "task_status": task.status,
            "task_status_label": status_label(&task.status),
            "is_unfinalized": unfinalized,
            "material_id": task.material_id,
            "material_name": task.material_name,
            "material_grade": task.material_grade,
            "material_status": task.material_status,
            "sheet_thickness_mm": task.thickness_mm,
            "layer_count": task.layer_count,
            "total_layer_count": task.layer_count,
            "bbox_area_mm2": round1(task_bbox),
            "contour_area_mm2": round1(task.contour_area * task.layer_count as f64),
            "allocated_area_mm2": round1(alloc),
            "allocated_area_m2": round2(alloc / 1_000_000.0),
            "unit_price_cny_m2": task.unit_price,
            "material_cost_cny": round2(cost),
            "single_task_sheet_count": 1,
            "single_task_sheet_area_mm2": round1(alloc),
            "single_task_sheet_area_m2": round2(alloc / 1_000_000.0),
            "single_task_utilization_pct": round2(task.contour_area * task.layer_count as f64 / alloc.max(1.0) * 100.0),
            "single_task_bbox_utilization_pct": round2(task_bbox / alloc.max(1.0) * 100.0),
            "single_task_material_cost_cny": round2(cost)
        }));
    }

    let batch_sheet_area = total_alloc.max(1.0);
    let batch_util = total_contour / batch_sheet_area * 100.0;
    let batch_bbox_util = total_bbox / batch_sheet_area * 100.0;
    let single_util = batch_util * total_sheets as f64 / single_sheets.max(1) as f64;
    let saved = (single_sheets - total_sheets).max(0);
    let saved_area = saved as f64 * (batch_sheet_area / total_sheets.max(1) as f64);

    Ok(json!({
        "unit": "mm",
        "cost_scope": "material_only",
        "cost_scope_note": "【演示】仅材料费，不含人工。合成排版，不是生产下料。",
        "sheet_length_mm": 1200.0,
        "sheet_width_mm": 800.0,
        "margin_mm": margin,
        "part_gap_mm": gap,
        "kerf_mm": 0.2,
        "effective_gap_mm": gap,
        "allow_rotation": true,
        "task_count": tasks.len(),
        "group_count": groups.len(),
        "total_sheet_count": total_sheets,
        "total_placed_count": tasks.iter().map(|t| t.layer_count).sum::<i64>(),
        "total_unplaced_count": 0,
        "has_unplaced": false,
        "total_allocated_area_mm2": round1(total_alloc),
        "total_allocated_area_m2": round2(total_alloc / 1_000_000.0),
        "total_contour_area_mm2": round1(total_contour),
        "total_bbox_area_mm2": round1(total_bbox),
        "total_material_cost_cny": round2(total_cost),
        "overall_utilization_pct": round2(batch_util),
        "overall_bbox_utilization_pct": round2(batch_bbox_util),
        "comparison": {
            "batch_total_sheets": total_sheets,
            "single_task_total_sheets": single_sheets,
            "sheets_saved": saved,
            "batch_overall_utilization_pct": round2(batch_util),
            "single_task_overall_utilization_pct": round2(single_util),
            "utilization_gain_pct": round2(batch_util - single_util),
            "batch_overall_bbox_utilization_pct": round2(batch_bbox_util),
            "single_task_overall_bbox_utilization_pct": round2(batch_bbox_util * total_sheets as f64 / single_sheets.max(1) as f64),
            "bbox_utilization_gain_pct": round2(batch_bbox_util * saved as f64 / single_sheets.max(1) as f64),
            "single_task_total_area_mm2": round1(batch_sheet_area + saved_area),
            "single_task_total_area_m2": round2((batch_sheet_area + saved_area) / 1_000_000.0),
            "sheet_area_saved_mm2": round1(saved_area),
            "sheet_area_saved_m2": round2(saved_area / 1_000_000.0),
            "single_task_total_material_cost_cny": round2(total_cost * single_sheets as f64 / total_sheets.max(1) as f64),
            "material_cost_saved_cny": round2(total_cost * saved as f64 / total_sheets.max(1) as f64)
        },
        "collision_check": collision_ok(gap),
        "has_unfinalized_tasks": !unfinalized_notices.is_empty(),
        "unfinalized_tasks": unfinalized_notices,
        "has_unpriced_materials": false,
        "warnings": [{
            "code": "demo_synthetic",
            "level": "info",
            "title": "演示拼板",
            "message": "本批次由合成轮廓直接排入，不是现场重新计算的生产下料结果。"
        }],
        "messages": ["【演示】合成拼板批次。"],
        "unplaced_parts": [],
        "groups": group_json,
        "task_allocations": allocations
    })
    .to_string())
}

/// Build a 2-layer valid outer-crate loading payload (heavy-on-bottom, non-stackable respected,
/// no overlap, protruding tall items recorded cleanly in L2).
fn build_multilayer_loading_payload(
    tasks: &[&SeededTask],
    crate_profile: &OuterCrateProfile,
    strategy_note: &str,
) -> (String, String, String) {
    let gap = 20.0;
    // Sort heavier / non-stackable items to Layer 1; place lightest item (FLAT) on Layer 2 above a stackable base unit
    let mut ordered: Vec<&SeededTask> = tasks.to_vec();
    ordered.sort_by(|a, b| {
        b.weight_kg
            .partial_cmp(&a.weight_kg)
            .unwrap_or(std::cmp::Ordering::Equal)
    });

    let mut l1_tasks: Vec<&SeededTask> = Vec::new();
    let mut l2_tasks: Vec<&SeededTask> = Vec::new();
    if ordered.len() >= 2 && ordered.iter().any(|t| t.stackable) {
        let top_candidate = ordered.pop().unwrap();
        l1_tasks.extend(ordered);
        l2_tasks.push(top_candidate);
    } else {
        l1_tasks.extend(ordered);
    }

    let mut placements = Vec::new();
    let mut items = Vec::new();
    let mut weight = 0.0;
    let mut volume = 0.0;
    let mut moment_x = 0.0;
    let mut moment_y = 0.0;
    let mut moment_z = 0.0;

    let mut l1_uids = Vec::new();
    let mut l1_weight = 0.0;
    let mut l1_mx = 0.0;
    let mut l1_my = 0.0;
    let mut l1_max_h = 0.0_f64;

    // Track first stackable L1 item position so L2 sits cleanly on top of it
    let mut stack_anchor: Option<(f64, f64, f64)> = None;
    let mut l1_positions: Vec<(String, String, f64, f64, f64, f64, f64)> = Vec::new();

    let mut x = gap;
    let y = gap;
    let mut seq = 1usize;

    for task in &l1_tasks {
        let uid = format!("DEMO-U{seq:02}");
        let cx = x + task.outer_l / 2.0;
        let cy = y + task.outer_w / 2.0;
        let cz = task.outer_h / 2.0;
        weight += task.weight_kg;
        volume += task.outer_l * task.outer_w * task.outer_h;
        moment_x += task.weight_kg * cx;
        moment_y += task.weight_kg * cy;
        moment_z += task.weight_kg * cz;
        l1_weight += task.weight_kg;
        l1_mx += task.weight_kg * cx;
        l1_my += task.weight_kg * cy;
        l1_max_h = l1_max_h.max(task.outer_h);
        l1_uids.push(uid.clone());

        if task.stackable && stack_anchor.is_none() {
            stack_anchor = Some((x, y, task.outer_h + gap));
        }
        l1_positions.push((
            uid.clone(),
            task.code.clone(),
            x,
            y,
            task.outer_l,
            task.outer_w,
            task.outer_h,
        ));

        items.push(json!({
            "item_uid": uid,
            "source_type": "task",
            "task_id": task.id,
            "task_code": task.code,
            "label_name": task.name,
            "length_mm": task.outer_l,
            "width_mm": task.outer_w,
            "height_mm": task.outer_h,
            "weight_kg": task.weight_kg,
            "weight_source_g": task.weight_g,
            "orientation_rule": task.orientation,
            "stackable": task.stackable,
            "fragility_level": task.fragility
        }));
        placements.push(json!({
            "seq_no": seq,
            "crate_code": "C1",
            "layer_index": 1,
            "layer_code": "L1",
            "item_uid": uid,
            "source_type": "task",
            "task_id": task.id,
            "task_code": task.code,
            "label_name": task.name,
            "orig_length_mm": task.outer_l,
            "orig_width_mm": task.outer_w,
            "orig_height_mm": task.outer_h,
            "x_mm": round1(x),
            "y_mm": round1(y),
            "z_mm": 0.0,
            "placed_length_mm": task.outer_l,
            "placed_width_mm": task.outer_w,
            "placed_height_mm": task.outer_h,
            "orientation_code": task.orientation,
            "orientation_label": orientation_label(&task.orientation),
            "yaw_deg": 0,
            "is_upright": true,
            "is_inverted": false,
            "orientation_rule": task.orientation,
            "orientation_rule_label": orientation_label(&task.orientation),
            "stackable": task.stackable,
            "fragility_level": task.fragility,
            "fragility_label": if task.fragile { "易碎" } else { "常规" },
            "weight_kg": task.weight_kg,
            "weight_source_g": task.weight_g,
            "volume_l": round2(task.outer_l * task.outer_w * task.outer_h / 1_000_000.0)
        }));
        x += task.outer_l + gap;
        seq += 1;
    }

    let mut layers = vec![json!({
        "layer_index": 1,
        "layer_code": "L1",
        "z_start_mm": 0.0,
        "z_end_mm": round1(l1_max_h),
        "layer_height_mm": round1(l1_max_h),
        "item_count": l1_tasks.len(),
        "layer_weight_kg": round2(l1_weight),
        "layer_cog_x_mm": round1(if l1_weight > 0.0 { l1_mx / l1_weight } else { 0.0 }),
        "layer_cog_y_mm": round1(if l1_weight > 0.0 { l1_my / l1_weight } else { 0.0 }),
        "item_uids": l1_uids,
        "protruding_items": []
    })];

    if !l2_tasks.is_empty() {
        let (lx, ly, lz) = stack_anchor.unwrap_or((gap, gap, l1_max_h + gap));
        let mut l2_uids = Vec::new();
        let mut l2_weight = 0.0;
        let mut l2_mx = 0.0;
        let mut l2_my = 0.0;
        let mut l2_max_h = 0.0_f64;

        for task in &l2_tasks {
            let uid = format!("DEMO-U{seq:02}");
            let cx = lx + task.outer_l / 2.0;
            let cy = ly + task.outer_w / 2.0;
            let cz = lz + task.outer_h / 2.0;
            weight += task.weight_kg;
            volume += task.outer_l * task.outer_w * task.outer_h;
            moment_x += task.weight_kg * cx;
            moment_y += task.weight_kg * cy;
            moment_z += task.weight_kg * cz;
            l2_weight += task.weight_kg;
            l2_mx += task.weight_kg * cx;
            l2_my += task.weight_kg * cy;
            l2_max_h = l2_max_h.max(task.outer_h);
            l2_uids.push(uid.clone());

            items.push(json!({
                "item_uid": uid,
                "source_type": "task",
                "task_id": task.id,
                "task_code": task.code,
                "label_name": task.name,
                "length_mm": task.outer_l,
                "width_mm": task.outer_w,
                "height_mm": task.outer_h,
                "weight_kg": task.weight_kg,
                "weight_source_g": task.weight_g,
                "orientation_rule": task.orientation,
                "stackable": task.stackable,
                "fragility_level": task.fragility
            }));
            placements.push(json!({
                "seq_no": seq,
                "crate_code": "C1",
                "layer_index": 2,
                "layer_code": "L2",
                "item_uid": uid,
                "source_type": "task",
                "task_id": task.id,
                "task_code": task.code,
                "label_name": task.name,
                "orig_length_mm": task.outer_l,
                "orig_width_mm": task.outer_w,
                "orig_height_mm": task.outer_h,
                "x_mm": round1(lx),
                "y_mm": round1(ly),
                "z_mm": round1(lz),
                "placed_length_mm": task.outer_l,
                "placed_width_mm": task.outer_w,
                "placed_height_mm": task.outer_h,
                "orientation_code": task.orientation,
                "orientation_label": orientation_label(&task.orientation),
                "yaw_deg": 0,
                "is_upright": true,
                "is_inverted": false,
                "orientation_rule": task.orientation,
                "orientation_rule_label": orientation_label(&task.orientation),
                "stackable": task.stackable,
                "fragility_level": task.fragility,
                "fragility_label": if task.fragile { "易碎" } else { "常规" },
                "weight_kg": task.weight_kg,
                "weight_source_g": task.weight_g,
                "volume_l": round2(task.outer_l * task.outer_w * task.outer_h / 1_000_000.0)
            }));
            seq += 1;
        }

        let protruding: Vec<Value> = l1_positions
            .iter()
            .filter(|(_, _, _, _, _, _, h)| *h > lz)
            .map(|(uid, code, px, py, dx, dy, h)| {
                json!({
                    "item_uid": uid,
                    "task_code": code,
                    "x_mm": round1(*px),
                    "y_mm": round1(*py),
                    "dx_mm": round1(*dx),
                    "dy_mm": round1(*dy),
                    "z_end_mm": round1(*h)
                })
            })
            .collect();

        layers.push(json!({
            "layer_index": 2,
            "layer_code": "L2",
            "z_start_mm": round1(lz),
            "z_end_mm": round1(lz + l2_max_h),
            "layer_height_mm": round1(l2_max_h),
            "item_count": l2_tasks.len(),
            "layer_weight_kg": round2(l2_weight),
            "layer_cog_x_mm": round1(if l2_weight > 0.0 { l2_mx / l2_weight } else { 0.0 }),
            "layer_cog_y_mm": round1(if l2_weight > 0.0 { l2_my / l2_weight } else { 0.0 }),
            "item_uids": l2_uids,
            "protruding_items": protruding
        }));
    }

    let cog_x = if weight > 0.0 { moment_x / weight } else { 0.0 };
    let cog_y = if weight > 0.0 { moment_y / weight } else { 0.0 };
    let cog_z = if weight > 0.0 { moment_z / weight } else { 0.0 };
    let center_x = crate_profile.inner_length_mm / 2.0;
    let center_y = crate_profile.inner_width_mm / 2.0;
    let off_x_pct = (cog_x - center_x) / crate_profile.inner_length_mm * 100.0;
    let off_y_pct = (cog_y - center_y) / crate_profile.inner_width_mm * 100.0;
    let crate_vol = crate_profile.inner_length_mm
        * crate_profile.inner_width_mm
        * crate_profile.inner_height_mm;
    let util = volume / crate_vol * 100.0;
    let void_mm3 = (crate_vol - volume).max(0.0);
    let payload_pct = weight / crate_profile.max_payload_kg * 100.0;

    let crates_json = json!([{
        "crate_id": crate_profile.id,
        "name": crate_profile.name,
        "crate_type": crate_profile.crate_type,
        "inner_length_mm": crate_profile.inner_length_mm,
        "inner_width_mm": crate_profile.inner_width_mm,
        "inner_height_mm": crate_profile.inner_height_mm,
        "max_payload_kg": crate_profile.max_payload_kg,
        "tare_weight_kg": crate_profile.tare_weight_kg,
        "quantity": 1
    }])
    .to_string();

    let filler = json!({
        "volume_conversion_note": "1 L = 1,000,000 mm³。演示估算，不是实测填充量。",
        "crate_inner_volume_mm3": crate_vol,
        "crate_inner_volume_l": round2(crate_vol / 1_000_000.0),
        "items_volume_mm3": volume,
        "items_volume_l": round2(volume / 1_000_000.0),
        "total_void_volume_mm3": void_mm3,
        "total_void_volume_l": round2(void_mm3 / 1_000_000.0),
        "total_void_volume_m3": round2(void_mm3 / 1_000_000_000.0),
        "materials": [{
            "category": "void_fill",
            "name": "【演示】层间隔板与四周缓冲填充（合成估算）",
            "volume_l": round2(void_mm3 / 1_000_000.0),
            "volume_m3": round2(void_mm3 / 1_000_000_000.0),
            "area_m2": null,
            "note": "演示剩余间隙与层间垫板估算，不是实际用料。"
        }]
    });

    let layer_count = layers.len();
    let total_items = items.len();
    let result_json = json!({
        "unit": "mm",
        "weight_unit": "kg",
        "weight_conversion_note": "1 kg = 1000 g。演示重量来自合成样品，不是称重。",
        "safety_disclaimer": format!("{strategy_note}：合成装载结果，不是真实运输方案，不能作为出库依据。"),
        "gap_mm": gap,
        "strategy": "demo_synthetic",
        "summary": {
            "total_item_count": total_items,
            "placed_item_count": total_items,
            "unplaced_item_count": 0,
            "all_placed": true,
            "available_crate_count": 1,
            "used_crate_count": 1,
            "total_input_weight_kg": round2(weight),
            "total_placed_weight_kg": round2(weight),
            "overall_utilization_pct": round2(util),
            "max_cog_xy_offset_pct": round2(off_x_pct.abs().max(off_y_pct.abs()))
        },
        "verification": {
            "passed": true,
            "no_silent_drop_ok": true,
            "all_crates_valid": true,
            "total_overlap_pairs": 0,
            "total_orientation_violations": 0,
            "total_stacking_violations": 0,
            "total_heavy_bottom_violations": 0,
            "all_weights_within_limit": weight <= crate_profile.max_payload_kg
        },
        "recommendations": [],
        "filler_summary": filler.clone(),
        "unplaced_items": [],
        "crates": [{
            "crate_index": 0,
            "crate_code": "C1",
            "crate_id": crate_profile.id,
            "name": crate_profile.name,
            "crate_type": crate_profile.crate_type,
            "crate_type_label": if crate_profile.crate_type == "flight_case" { "航空箱" } else { "木箱" },
            "inner_length_mm": crate_profile.inner_length_mm,
            "inner_width_mm": crate_profile.inner_width_mm,
            "inner_height_mm": crate_profile.inner_height_mm,
            "max_payload_kg": crate_profile.max_payload_kg,
            "tare_weight_kg": crate_profile.tare_weight_kg,
            "item_count": total_items,
            "layer_count": layer_count,
            "total_weight_kg": round2(weight),
            "gross_weight_kg": round2(weight + crate_profile.tare_weight_kg),
            "payload_utilization_pct": round2(payload_pct),
            "volume_utilization_pct": round2(util),
            "center_of_gravity": {
                "cog_x_mm": round1(cog_x),
                "cog_y_mm": round1(cog_y),
                "cog_z_mm": round1(cog_z),
                "crate_center_x_mm": round1(center_x),
                "crate_center_y_mm": round1(center_y),
                "crate_center_z_mm": round1(crate_profile.inner_height_mm / 2.0),
                "offset_x_mm": round1(cog_x - center_x),
                "offset_y_mm": round1(cog_y - center_y),
                "offset_x_pct": round2(off_x_pct),
                "offset_y_pct": round2(off_y_pct),
                "xy_radial_offset_mm": round1(((cog_x - center_x).powi(2) + (cog_y - center_y).powi(2)).sqrt()),
                "xy_offset_pct": round2(off_x_pct.abs().max(off_y_pct.abs())),
                "z_height_ratio_pct": round2(cog_z / crate_profile.inner_height_mm * 100.0),
                "balance_rating": "acceptable",
                "balance_label": "演示可接受"
            },
            "verification": {
                "passed": true,
                "bounds_ok": true,
                "no_overlap_ok": true,
                "gap_ok": true,
                "orientation_ok": true,
                "stacking_ok": true,
                "heavy_bottom_ok": true,
                "weight_ok": true,
                "out_of_bounds_count": 0,
                "overlap_pair_count": 0,
                "gap_violation_count": 0,
                "orientation_violation_count": 0,
                "non_stackable_violation_count": 0,
                "heavy_on_light_violation_count": 0,
                "unsupported_count": 0,
                "min_clearance_mm": gap
            },
            "filler_materials": filler,
            "layers": layers,
            "placements": placements
        }]
    })
    .to_string();
    (crates_json, json!(items).to_string(), result_json)
}

fn collision_ok(clearance: f64) -> Value {
    json!({
        "passed": true,
        "overlap_pair_count": 0,
        "out_of_bounds_count": 0,
        "min_clearance_mm": clearance
    })
}

fn status_label(status: &str) -> &'static str {
    match status {
        "draft" => "草稿",
        "designing" => "设计中",
        "trial_pending" => "待试装",
        "finalized" => "已定稿",
        "packed" => "已装箱",
        _ => "未知",
    }
}

fn orientation_label(rule: &str) -> &'static str {
    match rule {
        "keep_flat" => "平放",
        "no_invert" => "严禁倒置",
        _ => "此面向上",
    }
}

struct Bbox {
    min_x: f64,
    min_y: f64,
    max_x: f64,
    max_y: f64,
}

impl Bbox {
    fn width(&self) -> f64 {
        self.max_x - self.min_x
    }
    fn height(&self) -> f64 {
        self.max_y - self.min_y
    }
    fn json(&self) -> Value {
        json!({
            "min_x_mm": round1(self.min_x),
            "min_y_mm": round1(self.min_y),
            "max_x_mm": round1(self.max_x),
            "max_y_mm": round1(self.max_y),
            "width_mm": round1(self.width()),
            "height_mm": round1(self.height())
        })
    }
}

fn bbox_of(pts: &[[f64; 2]]) -> Bbox {
    let mut min_x = f64::MAX;
    let mut min_y = f64::MAX;
    let mut max_x = f64::MIN;
    let mut max_y = f64::MIN;
    for p in pts {
        min_x = min_x.min(p[0]);
        min_y = min_y.min(p[1]);
        max_x = max_x.max(p[0]);
        max_y = max_y.max(p[1]);
    }
    Bbox {
        min_x,
        min_y,
        max_x,
        max_y,
    }
}

fn polygon_area(pts: &[[f64; 2]]) -> f64 {
    if pts.len() < 3 {
        return 0.0;
    }
    let mut sum = 0.0;
    for i in 0..pts.len() {
        let j = (i + 1) % pts.len();
        sum += pts[i][0] * pts[j][1] - pts[j][0] * pts[i][1];
    }
    sum.abs() * 0.5
}

fn polygon_perimeter(pts: &[[f64; 2]]) -> f64 {
    if pts.len() < 2 {
        return 0.0;
    }
    let mut sum = 0.0;
    for i in 0..pts.len() {
        let j = (i + 1) % pts.len();
        let dx = pts[j][0] - pts[i][0];
        let dy = pts[j][1] - pts[i][1];
        sum += (dx * dx + dy * dy).sqrt();
    }
    sum
}

fn bezier_of(pts: &[[f64; 2]]) -> Vec<[[f64; 2]; 4]> {
    let n = pts.len();
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        let a = pts[i];
        let b = pts[(i + 1) % n];
        let c1 = [a[0] + (b[0] - a[0]) / 3.0, a[1] + (b[1] - a[1]) / 3.0];
        let c2 = [
            a[0] + 2.0 * (b[0] - a[0]) / 3.0,
            a[1] + 2.0 * (b[1] - a[1]) / 3.0,
        ];
        out.push([a, c1, c2, b]);
    }
    out
}

fn ellipse_points(cx: f64, cy: f64, rx: f64, ry: f64, n: usize) -> Vec<[f64; 2]> {
    (0..n)
        .map(|i| {
            let a = std::f64::consts::TAU * i as f64 / n as f64;
            [cx + rx * a.cos(), cy + ry * a.sin()]
        })
        .collect()
}

fn offset_outward(pts: &[[f64; 2]], dist: f64) -> Vec<[f64; 2]> {
    let n = pts.len() as f64;
    let cx = pts.iter().map(|p| p[0]).sum::<f64>() / n;
    let cy = pts.iter().map(|p| p[1]).sum::<f64>() / n;
    pts.iter()
        .map(|p| {
            let dx = p[0] - cx;
            let dy = p[1] - cy;
            let len = (dx * dx + dy * dy).sqrt().max(1e-6);
            [p[0] + dx / len * dist, p[1] + dy / len * dist]
        })
        .collect()
}

fn translate_poly(pts: &[[f64; 2]], dx: f64, dy: f64) -> Vec<[f64; 2]> {
    pts.iter().map(|p| [p[0] + dx, p[1] + dy]).collect()
}

fn round1(v: f64) -> f64 {
    (v * 10.0).round() / 10.0
}

fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

fn write_synthetic_png(
    path: &Path,
    kind: ShapeKind,
    offset_mm: f64,
    _caption: &str,
) -> Result<(), String> {
    let w = IMG_W as usize;
    let h = IMG_H as usize;
    let mut px = vec![0u8; w * h * 3];
    fill_rect(&mut px, w, 0, 0, w as i32, h as i32, [236, 232, 220]);
    fill_rect(&mut px, w, 0, 0, w as i32, 36, [42, 48, 58]);
    draw_text(&mut px, w, 16, 8, "DEMO SYNTHETIC", [255, 244, 214], 2);
    draw_text(
        &mut px,
        w,
        16,
        22,
        "NOT A REAL RELIC",
        [255, 196, 160],
        1,
    );
    let shape = prepare_shape(kind, offset_mm);
    let color = match kind {
        ShapeKind::FlatPanel => [70, 112, 168],
        ShapeKind::VaseTop => [68, 128, 164],
        ShapeKind::LowBowl => [92, 156, 138],
        ShapeKind::Irregular => [176, 92, 64],
        ShapeKind::LargeDing => [118, 134, 96],
    };
    let pix: Vec<[i32; 2]> = shape
        .base
        .iter()
        .map(|p| {
            [
                (p[0] * shape.px_per_mm).round() as i32,
                (p[1] * shape.px_per_mm).round() as i32,
            ]
        })
        .collect();
    fill_polygon(&mut px, w, h as i32, &pix, color);
    stroke_polygon(&mut px, w, &pix, [28, 32, 38]);

    let y_bar = (IMG_H as i32 - 24).max(40);
    let x0 = (20.0 * shape.px_per_mm).round() as i32;
    let x1 = (120.0 * shape.px_per_mm).round() as i32;
    fill_rect(&mut px, w, x0, y_bar - 1, (x1 - x0).max(20), 3, [28, 32, 38]);
    fill_rect(&mut px, w, x0, y_bar - 8, 2, 16, [28, 32, 38]);
    fill_rect(&mut px, w, x1 - 2, y_bar - 8, 2, 16, [28, 32, 38]);
    draw_text(&mut px, w, x0, y_bar + 6, "100 MM", [28, 32, 38], 2);
    draw_corner_marks(&mut px, w);
    let png = encode_png(IMG_W, IMG_H, &px);
    fs::write(path, png).map_err(|err| format!("写入合成照片失败 {}: {err}", path.display()))
}

fn write_synthetic_elevation_png(
    path: &Path,
    kind: ShapeKind,
    view_tag: &str,
) -> Result<(), String> {
    let w = IMG_W as usize;
    let h = IMG_H as usize;
    let mut px = vec![0u8; w * h * 3];
    fill_rect(&mut px, w, 0, 0, w as i32, h as i32, [236, 232, 220]);
    fill_rect(&mut px, w, 0, 0, w as i32, 36, [42, 48, 58]);
    draw_text(&mut px, w, 16, 8, "DEMO SYNTHETIC", [255, 244, 214], 2);
    draw_text(&mut px, w, 16, 22, "NOT A REAL RELIC", [255, 196, 160], 1);
    draw_text(&mut px, w, 340, 12, view_tag, [186, 230, 253], 2);

    let px_per_mm = if kind == ShapeKind::LargeDing { 0.8 } else { PX_PER_MM };
    let color = match kind {
        ShapeKind::FlatPanel => [70, 112, 168],
        ShapeKind::VaseTop => [72, 130, 168],
        ShapeKind::LowBowl => [92, 156, 138],
        ShapeKind::Irregular => [176, 92, 64],
        ShapeKind::LargeDing => [118, 134, 96],
    };
    let pts = build_elevation_pts(kind);
    let pix: Vec<[i32; 2]> = pts
        .iter()
        .map(|p| [(p[0] * px_per_mm).round() as i32, (p[1] * px_per_mm).round() as i32])
        .collect();
    fill_polygon(&mut px, w, h as i32, &pix, color);
    stroke_polygon(&mut px, w, &pix, [28, 32, 38]);

    // Vertical 100 mm calibration ruler on left
    let x_bar = 40;
    let y1 = 310;
    let y0 = (310.0 - 100.0 * px_per_mm).round().max(48.0) as i32;
    fill_rect(&mut px, w, x_bar - 1, y0, 3, (y1 - y0).max(20), [28, 32, 38]);
    fill_rect(&mut px, w, x_bar - 8, y0, 16, 2, [28, 32, 38]);
    fill_rect(&mut px, w, x_bar - 8, y1 - 2, 16, 2, [28, 32, 38]);
    draw_text(&mut px, w, 12, 320, "100 MM", [28, 32, 38], 2);
    draw_corner_marks(&mut px, w);
    let png = encode_png(IMG_W, IMG_H, &px);
    fs::write(path, png).map_err(|err| format!("写入三视图合成照片失败 {}: {err}", path.display()))
}

fn fill_rect(buf: &mut [u8], w: usize, x: i32, y: i32, rw: i32, rh: i32, color: [u8; 3]) {
    for yy in y..(y + rh) {
        if yy < 0 || yy >= IMG_H as i32 {
            continue;
        }
        for xx in x..(x + rw) {
            if xx < 0 || xx >= w as i32 {
                continue;
            }
            put_px(buf, w, xx, yy, color);
        }
    }
}

fn put_px(buf: &mut [u8], w: usize, x: i32, y: i32, color: [u8; 3]) {
    if x < 0 || y < 0 || x >= w as i32 || y >= IMG_H as i32 {
        return;
    }
    let i = (y as usize * w + x as usize) * 3;
    buf[i] = color[0];
    buf[i + 1] = color[1];
    buf[i + 2] = color[2];
}

fn fill_polygon(buf: &mut [u8], w: usize, h: i32, pts: &[[i32; 2]], color: [u8; 3]) {
    if pts.len() < 3 {
        return;
    }
    let min_y = pts.iter().map(|p| p[1]).min().unwrap_or(0).max(0);
    let max_y = pts.iter().map(|p| p[1]).max().unwrap_or(0).min(h - 1);
    for y in min_y..=max_y {
        let mut xs = Vec::new();
        for i in 0..pts.len() {
            let (x0, y0) = (pts[i][0], pts[i][1]);
            let (x1, y1) = (pts[(i + 1) % pts.len()][0], pts[(i + 1) % pts.len()][1]);
            if (y0 <= y && y1 > y) || (y1 <= y && y0 > y) {
                let t = (y - y0) as f64 / (y1 - y0) as f64;
                xs.push(x0 as f64 + t * (x1 - x0) as f64);
            }
        }
        xs.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let mut i = 0;
        while i + 1 < xs.len() {
            let x_start = xs[i].ceil() as i32;
            let x_end = xs[i + 1].floor() as i32;
            for x in x_start..=x_end {
                put_px(buf, w, x, y, color);
            }
            i += 2;
        }
    }
}

fn stroke_polygon(buf: &mut [u8], w: usize, pts: &[[i32; 2]], color: [u8; 3]) {
    for i in 0..pts.len() {
        let a = pts[i];
        let b = pts[(i + 1) % pts.len()];
        draw_line(buf, w, a[0], a[1], b[0], b[1], color);
    }
}

fn draw_line(buf: &mut [u8], w: usize, mut x0: i32, mut y0: i32, x1: i32, y1: i32, color: [u8; 3]) {
    let dx = (x1 - x0).abs();
    let dy = (y1 - y0).abs();
    let sx = if x0 < x1 { 1 } else { -1 };
    let sy = if y0 < y1 { 1 } else { -1 };
    let mut err = dx - dy;
    loop {
        put_px(buf, w, x0, y0, color);
        if x0 == x1 && y0 == y1 {
            break;
        }
        let e2 = err * 2;
        if e2 > -dy {
            err -= dy;
            x0 += sx;
        }
        if e2 < dx {
            err += dx;
            y0 += sy;
        }
    }
}

fn draw_corner_marks(buf: &mut [u8], w: usize) {
    let ink = [28, 32, 38];
    for (x, y) in [
        (12, 48),
        (IMG_W as i32 - 28, 48),
        (12, IMG_H as i32 - 28),
        (IMG_W as i32 - 28, IMG_H as i32 - 28),
    ] {
        fill_rect(buf, w, x, y, 16, 3, ink);
        fill_rect(buf, w, x, y, 3, 16, ink);
    }
}

fn draw_text(buf: &mut [u8], w: usize, x: i32, y: i32, text: &str, color: [u8; 3], scale: i32) {
    let mut cursor = x;
    for ch in text.chars() {
        let glyph = glyph_rows(ch);
        for (row, bits) in glyph.iter().enumerate() {
            for col in 0..5 {
                if bits & (1 << (4 - col)) != 0 {
                    fill_rect(
                        buf,
                        w,
                        cursor + col * scale,
                        y + row as i32 * scale,
                        scale,
                        scale,
                        color,
                    );
                }
            }
        }
        cursor += 6 * scale;
    }
}

fn glyph_rows(ch: char) -> [u8; 7] {
    match ch {
        '0' => [0b01110, 0b10001, 0b10011, 0b10101, 0b11001, 0b10001, 0b01110],
        '1' => [0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110],
        'A' => [0b01110, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001],
        'C' => [0b01110, 0b10001, 0b10000, 0b10000, 0b10000, 0b10001, 0b01110],
        'D' => [0b11110, 0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b11110],
        'E' => [0b11111, 0b10000, 0b10000, 0b11110, 0b10000, 0b10000, 0b11111],
        'F' => [0b11111, 0b10000, 0b10000, 0b11110, 0b10000, 0b10000, 0b10000],
        'H' => [0b10001, 0b10001, 0b10001, 0b11111, 0b10001, 0b10001, 0b10001],
        'I' => [0b01110, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110],
        'L' => [0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b10000, 0b11111],
        'M' => [0b10001, 0b11011, 0b10101, 0b10101, 0b10001, 0b10001, 0b10001],
        'N' => [0b10001, 0b11001, 0b10101, 0b10011, 0b10001, 0b10001, 0b10001],
        'O' => [0b01110, 0b10001, 0b10001, 0b10001, 0b10001, 0b10001, 0b01110],
        'R' => [0b11110, 0b10001, 0b10001, 0b11110, 0b10100, 0b10010, 0b10001],
        'S' => [0b01111, 0b10000, 0b10000, 0b01110, 0b00001, 0b00001, 0b11110],
        'T' => [0b11111, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100],
        'Y' => [0b10001, 0b10001, 0b01010, 0b00100, 0b00100, 0b00100, 0b00100],
        _ => [0, 0, 0, 0, 0, 0, 0],
    }
}

fn encode_png(width: u32, height: u32, rgb: &[u8]) -> Vec<u8> {
    let mut raw = Vec::with_capacity((width as usize * 3 + 1) * height as usize);
    for y in 0..height as usize {
        raw.push(0);
        let start = y * width as usize * 3;
        raw.extend_from_slice(&rgb[start..start + width as usize * 3]);
    }
    let mut png = Vec::new();
    png.extend_from_slice(&[137, 80, 78, 71, 13, 10, 26, 10]);
    let mut ihdr = Vec::new();
    ihdr.extend_from_slice(&width.to_be_bytes());
    ihdr.extend_from_slice(&height.to_be_bytes());
    ihdr.extend_from_slice(&[8, 2, 0, 0, 0]);
    png.extend(png_chunk(b"IHDR", &ihdr));
    png.extend(png_chunk(b"IDAT", &zlib_store(&raw)));
    png.extend(png_chunk(b"IEND", &[]));
    png
}

fn png_chunk(kind: &[u8; 4], data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(12 + data.len());
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    out.extend_from_slice(kind);
    out.extend_from_slice(data);
    let mut crc_src = Vec::with_capacity(4 + data.len());
    crc_src.extend_from_slice(kind);
    crc_src.extend_from_slice(data);
    out.extend_from_slice(&crc32(&crc_src).to_be_bytes());
    out
}

fn zlib_store(data: &[u8]) -> Vec<u8> {
    let mut out = vec![0x78, 0x01];
    let mut offset = 0;
    while offset < data.len() {
        let end = (offset + 65535).min(data.len());
        let block = &data[offset..end];
        let final_block = end == data.len();
        out.push(if final_block { 1 } else { 0 });
        let len = block.len() as u16;
        out.extend_from_slice(&len.to_le_bytes());
        out.extend_from_slice(&(!len).to_le_bytes());
        out.extend_from_slice(block);
        offset = end;
    }
    out.extend_from_slice(&adler32(data).to_be_bytes());
    out
}

fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xFFFF_FFFFu32;
    for &b in data {
        crc ^= u32::from(b);
        for _ in 0..8 {
            let mask = (crc & 1).wrapping_neg();
            crc = (crc >> 1) ^ (0xEDB8_8320 & mask);
        }
    }
    !crc
}

fn adler32(data: &[u8]) -> u32 {
    let mut a = 1u32;
    let mut b = 0u32;
    for &byte in data {
        a = (a + u32::from(byte)) % 65521;
        b = (b + a) % 65521;
    }
    (b << 16) | a
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::backup::{self, BackupPaths};
    use crate::db::{DatabaseState, EquipmentInput, MaterialInput};
    use crate::standard_data::{
        backup_and_clean, STANDARD_CRATE_NAMES, STANDARD_EQUIPMENT_NAMES, STANDARD_MATERIAL_NAMES,
    };
    use crate::tasks_db::TaskInput;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn demo_import_is_idempotent_and_clear_spares_real_and_standard_data() {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let root = std::env::temp_dir().join(format!(
            "packstudio_demo_v2_{}_{}",
            std::process::id(),
            stamp
        ));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).expect("temp root");
        let photos = root.join("photos");
        let trial_photos = root.join("trial_photos");
        fs::create_dir_all(&photos).expect("photos");
        fs::create_dir_all(&trial_photos).expect("trial_photos");
        fs::write(photos.join("workshop-real.png"), b"real-photo").expect("real photo");

        let db = DatabaseState::open_and_migrate(root.join("packstudio.db")).expect("open db");

        // Verify complete standard defaults exist right after open_and_migrate
        let mats = db.list_materials().unwrap();
        for name in STANDARD_MATERIAL_NAMES {
            assert!(mats.iter().any(|m| m.name == name), "missing std material {name}");
            assert!(!name.contains("演示"), "standard material must not carry 演示");
        }
        let eqs = db.list_equipment().unwrap();
        for name in STANDARD_EQUIPMENT_NAMES {
            assert!(eqs.iter().any(|e| e.name == name), "missing std equipment {name}");
            assert_eq!(eqs.iter().find(|e| e.name == name).unwrap().status, "draft");
        }
        let crates = db.list_outer_crates().unwrap();
        for name in STANDARD_CRATE_NAMES {
            assert!(crates.iter().any(|c| c.name == name), "missing std crate {name}");
        }

        let real_mat = db
            .create_material(&MaterialInput {
                name: "馆藏绵纸-对照".to_string(),
                material_type: "surface".to_string(),
                grade: "PAPER-REAL".to_string(),
                supplier: "库房".to_string(),
                density_kg_m3: Some(700.0),
                thickness_specs_mm: vec![0.2],
                ph_value: Some(7.2),
                test_report_no: "REAL-REPORT".to_string(),
                test_report_valid_until: "2028-01-01".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(12.0),
            })
            .expect("real material");
        let real_eq = db
            .create_equipment(&EquipmentInput {
                name: "车间振动刀-对照".to_string(),
                equipment_type: "oscillating_knife".to_string(),
                model: "SHOP-A".to_string(),
                bed_length_mm: 2500.0,
                bed_width_mm: 1600.0,
                max_thickness_mm: 50.0,
                kerf_mm: 0.2,
                output_format: "dxf".to_string(),
                status: "active".to_string(),
            })
            .expect("real equipment");
        let real_task = db
            .create_task(&TaskInput {
                artifact_name: "馆藏对照样品".to_string(),
                task_code: "REAL-KEEP-001".to_string(),
                artifact_type: "对照".to_string(),
                length_mm: Some(100.0),
                width_mm: Some(80.0),
                height_mm: Some(20.0),
                weight_g: Some(500.0),
                packaging_level: "grade_2".to_string(),
                status: "draft".to_string(),
                assignee: "库房".to_string(),
                notes: "真实对照任务，清除演示数据时必须保留。".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: Some(real_mat.id),
                equipment_id: Some(real_eq.id),
            })
            .expect("real task");

        // Import full-lifecycle demo dataset
        let first = db.import_demo_dataset(&photos).expect("import demo");
        assert_eq!(first.created_tasks, 5);
        assert_eq!(first.created_batches, 2);
        assert_eq!(first.created_remnants, 2);
        assert_eq!(first.created_loading_plans, 2);
        assert_eq!(first.demo_task_count, 5);
        assert_eq!(first.demo_batch_count, 2);
        assert_eq!(first.demo_remnant_count, 2);
        assert_eq!(first.demo_loading_plan_count, 2);
        assert!(!first.already_complete);

        let tasks = db.list_tasks().unwrap();
        let demo: Vec<_> = tasks
            .iter()
            .filter(|t| t.task_code.starts_with("DEMO-PS-V1-"))
            .collect();
        assert_eq!(demo.len(), 5);

        // Verify all 5 lifecycle statuses exist
        for required_status in ["draft", "designing", "trial_pending", "finalized", "packed"] {
            assert!(
                demo.iter().any(|t| t.status == required_status),
                "missing demo task with status {required_status}"
            );
        }

        // Verify vase 3-view photos & bottom-wide -> top-narrow scaling
        let vase = demo.iter().find(|t| t.task_code.ends_with("VASE")).unwrap();
        let vase_detail = db.get_task_detail(vase.id).unwrap();
        assert!(vase_detail.project.front_photo_path.is_some());
        assert!(vase_detail.project.side_photo_path.is_some());
        let layer_val: Value =
            serde_json::from_str(vase_detail.project.layer_design_json.as_deref().unwrap())
                .unwrap();
        let layers = layer_val["plan"]["layers"].as_array().unwrap();
        assert_eq!(layers.len(), 4);
        let scales: Vec<f64> = layers
            .iter()
            .map(|l| l["scale_ratio"].as_f64().unwrap())
            .collect();
        assert!(scales[0] > scales[1] && scales[1] > scales[2] && scales[2] > scales[3]);

        // Verify large ding split-sheet nesting
        let ding = demo.iter().find(|t| t.task_code.ends_with("DING")).unwrap();
        let ding_detail = db.get_task_detail(ding.id).unwrap();
        let ding_nest: Value =
            serde_json::from_str(ding_detail.project.nesting_design_json.as_deref().unwrap())
                .unwrap();
        assert!(ding_nest["result"]["sheet_count"].as_i64().unwrap() >= 2);
        assert!(ding_nest["result"]["split_required"].as_bool().unwrap());

        // Verify ALL 5 demo cases have complete 3-view photos, calibration, contour, layers, nesting, box & trial records
        let mut failure_fix_count = 0usize;
        for task in &demo {
            let detail = db.get_task_detail(task.id).unwrap();
            assert!(
                detail.project.photo_path.is_some()
                    && detail.project.front_photo_path.is_some()
                    && detail.project.side_photo_path.is_some(),
                "expected 3-view photos on {}",
                task.task_code
            );
            assert!(
                detail.project.px_per_mm.unwrap_or(0.0) > 0.0,
                "expected calibration on {}",
                task.task_code
            );
            assert!(
                detail.project.contour_result_json.is_some(),
                "expected contour on {}",
                task.task_code
            );
            assert!(
                detail.project.layer_design_json.is_some(),
                "expected layers on {}",
                task.task_code
            );
            assert!(
                detail.project.nesting_design_json.is_some(),
                "expected nesting on {}",
                task.task_code
            );
            assert!(
                !detail.trial_fittings.is_empty(),
                "expected trial fitting records on {}",
                task.task_code
            );
            let box_val: Value =
                serde_json::from_str(detail.task.box_design_json.as_deref().unwrap()).unwrap();
            assert!(box_val["outer_mm"]["length_mm"].as_f64().unwrap() > 0.0);
            assert!(box_val["inner_mm"]["length_mm"].as_f64().unwrap() > 0.0);
            assert!(box_val["lid_split_mm"]["lid_outer_height_mm"].as_f64().unwrap() > 0.0);

            if detail.audit_logs.iter().any(|l| {
                l.details_json
                    .as_deref()
                    .and_then(|s| serde_json::from_str::<Value>(s).ok())
                    .and_then(|v| v.get("failure_fix").and_then(|f| f.as_bool()))
                    == Some(true)
            }) {
                failure_fix_count += 1;
            }
        }
        assert!(
            failure_fix_count >= 2,
            "expected at least 2 demo cases with structured failure->fix records, got {failure_fix_count}"
        );

        // Verify BOWL failure->fix record: 5.0 mm -> 3.0 mm
        let bowl = demo.iter().find(|t| t.task_code.ends_with("BOWL")).unwrap();
        let bowl_detail = db.get_task_detail(bowl.id).unwrap();
        assert_eq!(bowl_detail.trial_fittings.len(), 2);
        assert!((bowl_detail.project.offset_mm - 3.0).abs() < 1e-6);
        let gap_fix_log = bowl_detail
            .audit_logs
            .iter()
            .find(|l| l.action == "trial_gap_applied")
            .expect("expected trial_gap_applied log on BOWL");
        let gap_fix_json: Value =
            serde_json::from_str(gap_fix_log.details_json.as_deref().unwrap()).unwrap();
        assert_eq!(gap_fix_json["previous_offset_mm"].as_f64(), Some(5.0));
        assert_eq!(gap_fix_json["new_offset_mm"].as_f64(), Some(3.0));

        // Verify ORNAMENT failure->fix record: contour missed edge 142.0 mm -> 160.0 mm
        let orn = demo.iter().find(|t| t.task_code.ends_with("ORNAMENT")).unwrap();
        let orn_detail = db.get_task_detail(orn.id).unwrap();
        let contour_fix_log = orn_detail
            .audit_logs
            .iter()
            .find(|l| l.action == "contour_manual_fixed")
            .expect("expected contour_manual_fixed log on ORNAMENT");
        let contour_fix_json: Value =
            serde_json::from_str(contour_fix_log.details_json.as_deref().unwrap()).unwrap();
        assert_eq!(contour_fix_json["before_bbox_width_mm"].as_f64(), Some(142.0));
        assert_eq!(contour_fix_json["after_bbox_width_mm"].as_f64(), Some(160.0));

        // Verify cost report spans BOTH current month and previous month
        let months = db.list_cost_report_months().unwrap();
        assert!(months.len() >= 2, "expected current + previous month cost reports");
        assert!(months.iter().filter(|m| m.task_count > 0).count() >= 2);

        // Verify 2 multi-layer loading plans with no_invert and non-stackable items
        let plans = db.list_loading_plans().unwrap();
        assert_eq!(plans.len(), 2);
        let multi_detail = db
            .get_loading_plan_detail(
                plans
                    .iter()
                    .find(|p| p.plan_name == PLAN_MULTI_NAME)
                    .unwrap()
                    .id,
            )
            .unwrap();
        let multi_res: Value = serde_json::from_str(&multi_detail.result_json).unwrap();
        assert!(multi_res["crates"][0]["layers"].as_array().unwrap().len() >= 2);

        // Verify idempotent re-import
        let again = db.import_demo_dataset(&photos).expect("reimport");
        assert!(again.already_complete);
        assert_eq!(again.created_tasks, 0);
        assert_eq!(again.created_batches, 0);
        assert_eq!(again.created_remnants, 0);
        assert_eq!(again.created_loading_plans, 0);

        // Verify clear removes ONLY demo data, sparing standard defaults and real user data
        let cleared = db.clear_demo_dataset(&photos).expect("clear");
        assert_eq!(cleared.deleted_tasks, 5);
        assert_eq!(cleared.deleted_batches, 2);
        assert_eq!(cleared.deleted_remnants, 2);
        assert_eq!(cleared.deleted_loading_plans, 2);
        assert!(cleared.deleted_photos >= 15);
        assert_eq!(fs::read(photos.join("workshop-real.png")).unwrap(), b"real-photo");

        let kept = db.get_task_detail(real_task.task.id).unwrap();
        assert_eq!(kept.task.task_code, "REAL-KEEP-001");
        let mats_after = db.list_materials().unwrap();
        for name in STANDARD_MATERIAL_NAMES {
            assert!(mats_after.iter().any(|m| m.name == name));
        }

        // Verify backup-first clean + import demo clears old user tasks & backup is restorable!
        let backup_paths = BackupPaths {
            photos_dir: photos.clone(),
            trial_photos_dir: trial_photos.clone(),
            default_backup_dir: root.join("backups"),
            pre_restore_dir: root.join("pre_restore"),
        };
        let preview = db
            .preview_clean_old_data(&photos, &trial_photos)
            .expect("preview");
        assert_eq!(preview.non_demo_tasks, 1);

        let cleaned = backup_and_clean(&db, &backup_paths, "1.0.0", true).expect("backup & clean");
        assert!(Path::new(&cleaned.backup_path).is_dir());
        assert_eq!(cleaned.deleted_tasks, 1);
        assert!(cleaned.demo_import.as_ref().unwrap().demo_task_count == 5);
        // Old real task is gone after clean
        assert!(!db.list_tasks().unwrap().iter().any(|t| t.task_code == "REAL-KEEP-001"));

        // Restore from the pre-clean backup -> old real task comes right back!
        backup::restore_backup(
            &db,
            &backup_paths,
            Path::new(&cleaned.backup_path),
            true,
            "1.0.0",
        )
        .expect("restore backup");
        assert!(db.list_tasks().unwrap().iter().any(|t| t.task_code == "REAL-KEEP-001"));

        let _ = fs::remove_dir_all(&root);
    }
}
