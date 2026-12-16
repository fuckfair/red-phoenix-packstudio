//! Standard built-in default catalog data and backup-first cleanup / factory reset.
//!
//! Standard default archives do NOT carry the "演示" marker, remain editable by users,
//! survive `clear_demo_dataset`, and can be reset to factory defaults after creating
//! a full restorable backup. All dimensions strictly use millimetres (mm).

use crate::backup::{self, BackupPaths};
use crate::db::{
    create_equipment_conn, create_material_conn, DatabaseState, EquipmentInput, MaterialInput,
};
use crate::demo_data::{import_demo_dataset, DemoImportReport};
use crate::loading_db::{create_outer_crate_conn, OuterCrateInput};
use crate::rules_db::{default_thresholds, save_thresholds_conn};
use rusqlite::{params, Connection, OptionalExtension};
use serde::Serialize;
use std::fs;
use std::path::Path;

pub const STD_MAT_EPE_ACTIVE: &str = "无酸 EPE 珍珠棉";
pub const STD_MAT_EPE_DRAFT: &str = "EPE-DEFAULT";
pub const STD_MAT_EVA_ACTIVE: &str = "无酸 EVA 泡棉";
pub const STD_MAT_ACID_RETIRED: &str = "酸性普通瓦楞纸板（禁用示例）";

pub const STD_EQ_KNIFE: &str = "振动刀-默认";
pub const STD_EQ_CNC: &str = "数控铣-默认";
pub const STD_EQ_LASER: &str = "激光切割机-默认";
pub const STD_EQ_OUTSOURCE: &str = "外协-默认";

pub const STD_SCANNER_POP4: &str = "POP 4";
pub const STD_SCANNER_POP3_PLUS: &str = "POP 3 Plus";
pub const STD_SCANNER_OTTER: &str = "创想 Otter";
pub const STD_SCANNER_RAPTOR: &str = "创想 Raptor";
pub const STD_SCANNER_EINSCAN: &str = "先临 EinScan";


pub const STD_CRATE_SMALL: &str = "标准木箱-小型";
pub const STD_CRATE_MEDIUM: &str = "标准木箱-中型";
pub const STD_CRATE_LARGE: &str = "标准木箱-大型";
pub const STD_CRATE_FLIGHT: &str = "航空减震箱-标准";

#[cfg(test)]
pub const STANDARD_MATERIAL_NAMES: [&str; 4] = [
    STD_MAT_EPE_ACTIVE,
    STD_MAT_EPE_DRAFT,
    STD_MAT_EVA_ACTIVE,
    STD_MAT_ACID_RETIRED,
];

#[cfg(test)]
pub const STANDARD_EQUIPMENT_NAMES: [&str; 4] = [
    STD_EQ_KNIFE,
    STD_EQ_CNC,
    STD_EQ_LASER,
    STD_EQ_OUTSOURCE,
];

#[cfg(test)]
pub const STANDARD_CRATE_NAMES: [&str; 4] = [
    STD_CRATE_SMALL,
    STD_CRATE_MEDIUM,
    STD_CRATE_LARGE,
    STD_CRATE_FLIGHT,
];

#[derive(Debug, Clone, Serialize)]
pub struct CleanupPreview {
    pub total_tasks: i64,
    pub demo_tasks: i64,
    pub non_demo_tasks: i64,
    pub orphan_capture_projects: i64,
    pub nesting_batches: i64,
    pub loading_plans: i64,
    pub remnant_stock: i64,
    pub custom_materials: i64,
    pub custom_equipment: i64,
    pub custom_crates: i64,
    pub custom_calibration_presets: i64,
    pub photo_files: i64,
    pub total_records_to_clear: i64,
}

#[derive(Debug, Clone, Serialize)]
pub struct BackupAndCleanReport {
    pub backup_path: String,
    pub backup_size_bytes: u64,
    pub deleted_tasks: i64,
    pub deleted_capture_projects: i64,
    pub deleted_batches: i64,
    pub deleted_loading_plans: i64,
    pub deleted_remnants: i64,
    pub deleted_custom_materials: i64,
    pub deleted_custom_equipment: i64,
    pub deleted_custom_crates: i64,
    pub deleted_custom_presets: i64,
    pub deleted_photos: i64,
    pub restored_standard_materials: i64,
    pub restored_standard_equipment: i64,
    pub restored_standard_crates: i64,
    pub restored_standard_presets: i64,
    pub demo_import: Option<DemoImportReport>,
    pub message: String,
}

struct StandardMaterialSpec {
    name: &'static str,
    material_type: &'static str,
    grade: &'static str,
    supplier: &'static str,
    density_kg_m3: f64,
    thickness_specs_mm: &'static [f64],
    ph_value: f64,
    test_report_no: &'static str,
    test_report_valid_until: &'static str,
    status: &'static str,
    unit_price_cny_m2: Option<f64>,
}

struct StandardEquipmentSpec {
    name: &'static str,
    equipment_type: &'static str,
    model: &'static str,
    bed_length_mm: f64,
    bed_width_mm: f64,
    max_thickness_mm: f64,
    kerf_mm: f64,
    output_format: &'static str,
    status: &'static str,
}

struct StandardCrateSpec {
    name: &'static str,
    crate_type: &'static str,
    inner_length_mm: f64,
    inner_width_mm: f64,
    inner_height_mm: f64,
    max_payload_kg: f64,
    tare_weight_kg: f64,
    notes: &'static str,
}

struct StandardPresetSpec {
    name: &'static str,
    mat_spec: &'static str,
    marker_size_mm: f64,
    dx_mm: f64,
    dy_mm: f64,
    notes: &'static str,
}

fn standard_material_specs() -> [StandardMaterialSpec; 4] {
    [
        StandardMaterialSpec {
            name: STD_MAT_EPE_ACTIVE,
            material_type: "cushion",
            grade: "EPE-AF-22",
            supplier: "标准内置档案（可按实际供应商修改）",
            density_kg_m3: 22.0,
            thickness_specs_mm: &[10.0, 20.0, 30.0, 50.0],
            ph_value: 7.0,
            test_report_no: "ODDY-STD-EPE",
            test_report_valid_until: "2028-12-31",
            status: "active",
            unit_price_cny_m2: Some(86.0),
        },
        StandardMaterialSpec {
            name: STD_MAT_EPE_DRAFT,
            material_type: "cushion",
            grade: "EPE-DEFAULT",
            supplier: "待定（内置占位档案）",
            density_kg_m3: 25.0,
            thickness_specs_mm: &[10.0, 20.0, 30.0, 50.0],
            ph_value: 7.0,
            test_report_no: "",
            test_report_valid_until: "",
            status: "draft",
            unit_price_cny_m2: None,
        },
        StandardMaterialSpec {
            name: STD_MAT_EVA_ACTIVE,
            material_type: "cushion",
            grade: "EVA-AF-38",
            supplier: "标准内置档案（可按实际供应商修改）",
            density_kg_m3: 38.0,
            thickness_specs_mm: &[10.0, 20.0, 30.0, 50.0],
            ph_value: 7.0,
            test_report_no: "ODDY-STD-EVA",
            test_report_valid_until: "2028-12-31",
            status: "active",
            unit_price_cny_m2: Some(120.0),
        },
        StandardMaterialSpec {
            name: STD_MAT_ACID_RETIRED,
            material_type: "case",
            grade: "ACID-BOARD-REF",
            supplier: "禁用示例（pH 偏酸，禁止直接接触文物）",
            density_kg_m3: 650.0,
            thickness_specs_mm: &[5.0, 10.0],
            ph_value: 5.2,
            test_report_no: "UNSAFE-ACIDIC",
            test_report_valid_until: "",
            status: "retired",
            unit_price_cny_m2: Some(18.0),
        },
    ]
}

fn standard_equipment_specs() -> [StandardEquipmentSpec; 4] {
    [
        StandardEquipmentSpec {
            name: STD_EQ_KNIFE,
            equipment_type: "oscillating_knife",
            model: "待定（常见规格占位，请按实机修改）",
            bed_length_mm: 2500.0,
            bed_width_mm: 1600.0,
            max_thickness_mm: 50.0,
            kerf_mm: 0.2,
            output_format: "dxf",
            status: "draft",
        },
        StandardEquipmentSpec {
            name: STD_EQ_CNC,
            equipment_type: "cnc_mill",
            model: "待定（常见规格占位，仅建档案不生成刀路）",
            bed_length_mm: 1300.0,
            bed_width_mm: 2500.0,
            max_thickness_mm: 120.0,
            kerf_mm: 3.0,
            output_format: "none",
            status: "draft",
        },
        StandardEquipmentSpec {
            name: STD_EQ_LASER,
            equipment_type: "laser",
            model: "待定（常见规格占位，切 EPE 须核对热切安全）",
            bed_length_mm: 1300.0,
            bed_width_mm: 900.0,
            max_thickness_mm: 30.0,
            kerf_mm: 0.3,
            output_format: "dxf",
            status: "draft",
        },
        StandardEquipmentSpec {
            name: STD_EQ_OUTSOURCE,
            equipment_type: "outsource",
            model: "待定（常见规格占位，导出外协包 ZIP）",
            bed_length_mm: 2000.0,
            bed_width_mm: 1200.0,
            max_thickness_mm: 100.0,
            kerf_mm: 0.0,
            output_format: "outsource_zip",
            status: "draft",
        },
    ]
}

fn standard_scanner_specs() -> [StandardEquipmentSpec; 5] {
    [
        StandardEquipmentSpec {
            name: STD_SCANNER_POP4,
            equipment_type: "scanner",
            model: "POP 4",
            bed_length_mm: 0.0,
            bed_width_mm: 0.0,
            max_thickness_mm: 0.0,
            kerf_mm: 0.0,
            output_format: "none",
            status: "active",
        },
        StandardEquipmentSpec {
            name: STD_SCANNER_POP3_PLUS,
            equipment_type: "scanner",
            model: "POP 3 Plus",
            bed_length_mm: 0.0,
            bed_width_mm: 0.0,
            max_thickness_mm: 0.0,
            kerf_mm: 0.0,
            output_format: "none",
            status: "active",
        },
        StandardEquipmentSpec {
            name: STD_SCANNER_OTTER,
            equipment_type: "scanner",
            model: "Otter",
            bed_length_mm: 0.0,
            bed_width_mm: 0.0,
            max_thickness_mm: 0.0,
            kerf_mm: 0.0,
            output_format: "none",
            status: "active",
        },
        StandardEquipmentSpec {
            name: STD_SCANNER_RAPTOR,
            equipment_type: "scanner",
            model: "Raptor",
            bed_length_mm: 0.0,
            bed_width_mm: 0.0,
            max_thickness_mm: 0.0,
            kerf_mm: 0.0,
            output_format: "none",
            status: "active",
        },
        StandardEquipmentSpec {
            name: STD_SCANNER_EINSCAN,
            equipment_type: "scanner",
            model: "EinScan",
            bed_length_mm: 0.0,
            bed_width_mm: 0.0,
            max_thickness_mm: 0.0,
            kerf_mm: 0.0,
            output_format: "none",
            status: "active",
        },
    ]
}

fn standard_crate_specs() -> [StandardCrateSpec; 4] {
    [
        StandardCrateSpec {
            name: STD_CRATE_SMALL,
            crate_type: "wooden_crate",
            inner_length_mm: 700.0,
            inner_width_mm: 500.0,
            inner_height_mm: 500.0,
            max_payload_kg: 100.0,
            tare_weight_kg: 20.0,
            notes: "适用于中小型珍贵器物单箱或少量囊匣集中周转（内置参考规格，可按实测修改）",
        },
        StandardCrateSpec {
            name: STD_CRATE_MEDIUM,
            crate_type: "wooden_crate",
            inner_length_mm: 1000.0,
            inner_width_mm: 700.0,
            inner_height_mm: 650.0,
            max_payload_kg: 200.0,
            tare_weight_kg: 32.0,
            notes: "适用于常规多件囊匣/内箱陆路巡展运输（内置参考规格，可按实测修改）",
        },
        StandardCrateSpec {
            name: STD_CRATE_LARGE,
            crate_type: "wooden_crate",
            inner_length_mm: 1200.0,
            inner_width_mm: 800.0,
            inner_height_mm: 800.0,
            max_payload_kg: 300.0,
            tare_weight_kg: 45.0,
            notes: "适用于多件中大型囊匣集中运输（内置参考规格，可按实测内净尺寸修改）",
        },
        StandardCrateSpec {
            name: STD_CRATE_FLIGHT,
            crate_type: "flight_case",
            inner_length_mm: 1100.0,
            inner_width_mm: 750.0,
            inner_height_mm: 700.0,
            max_payload_kg: 150.0,
            tare_weight_kg: 28.0,
            notes: "铝框蜂窝板航空减震箱，适用于高易碎等级珍贵文物空运/跨省专车",
        },
    ]
}

fn standard_preset_specs() -> [StandardPresetSpec; 4] {
    [
        StandardPresetSpec {
            name: "小型器物垫 · 400×300 档",
            mat_spec: "500×400 mm 哑光灰背景垫",
            marker_size_mm: 40.0,
            dx_mm: 400.0,
            dy_mm: 300.0,
            notes: "适用小型器物（建议外廓 ≤ 300×200 mm），配套 40 mm 小号标记板",
        },
        StandardPresetSpec {
            name: "中型器物垫 · 600×400 档",
            mat_spec: "750×550 mm 哑光灰背景垫",
            marker_size_mm: 40.0,
            dx_mm: 600.0,
            dy_mm: 400.0,
            notes: "适用中型器物（建议外廓 ≤ 480×300 mm），配套 40 mm 小号标记板",
        },
        StandardPresetSpec {
            name: "中大型器物垫 · 800×600 档",
            mat_spec: "1000×800 mm 哑光黑/灰背景垫",
            marker_size_mm: 80.0,
            dx_mm: 800.0,
            dy_mm: 600.0,
            notes: "适用中大型器物（建议外廓 ≤ 640×460 mm），配套 80 mm 大号标记板",
        },
        StandardPresetSpec {
            name: "大型器物垫 · 1200×800 档",
            mat_spec: "1500×1000 mm 现场展开背景垫",
            marker_size_mm: 80.0,
            dx_mm: 1200.0,
            dy_mm: 800.0,
            notes: "适用大型器物（建议外廓 ≤ 1000×640 mm），配套 80 mm 大号标记板",
        },
    ]
}

/// Idempotently seed any missing standard default records without overwriting user edits.
pub fn ensure_standard_defaults_conn(conn: &Connection) -> Result<(i64, i64, i64, i64), String> {
    let mut mat_created = 0i64;
    for spec in standard_material_specs() {
        let exists: Option<i64> = conn
            .query_row(
                "SELECT id FROM materials WHERE name = ?1 LIMIT 1",
                params![spec.name],
                |r| r.get(0),
            )
            .optional()
            .map_err(|err| format!("查询标准材料失败：{err}"))?;
        if exists.is_none() {
            create_material_conn(
                conn,
                &MaterialInput {
                    name: spec.name.to_string(),
                    material_type: spec.material_type.to_string(),
                    grade: spec.grade.to_string(),
                    supplier: spec.supplier.to_string(),
                    density_kg_m3: Some(spec.density_kg_m3),
                    thickness_specs_mm: spec.thickness_specs_mm.to_vec(),
                    ph_value: Some(spec.ph_value),
                    test_report_no: spec.test_report_no.to_string(),
                    test_report_valid_until: spec.test_report_valid_until.to_string(),
                    status: spec.status.to_string(),
                    unit_price_cny_m2: spec.unit_price_cny_m2,
                },
            )?;
            mat_created += 1;
        }
    }

    let mut eq_created = 0i64;
    for spec in standard_equipment_specs().into_iter().chain(standard_scanner_specs()) {
        let exists: Option<i64> = conn
            .query_row(
                "SELECT id FROM equipment_profiles WHERE name = ?1 LIMIT 1",
                params![spec.name],
                |r| r.get(0),
            )
            .optional()
            .map_err(|err| format!("查询标准设备失败：{err}"))?;
        if exists.is_none() {
            create_equipment_conn(
                conn,
                &EquipmentInput {
                    name: spec.name.to_string(),
                    equipment_type: spec.equipment_type.to_string(),
                    model: spec.model.to_string(),
                    bed_length_mm: spec.bed_length_mm,
                    bed_width_mm: spec.bed_width_mm,
                    max_thickness_mm: spec.max_thickness_mm,
                    kerf_mm: spec.kerf_mm,
                    output_format: spec.output_format.to_string(),
                    status: spec.status.to_string(),
                },
            )?;
            eq_created += 1;
        }
    }

    let mut crate_created = 0i64;
    for spec in standard_crate_specs() {
        let exists: Option<i64> = conn
            .query_row(
                "SELECT id FROM outer_crates WHERE name = ?1 LIMIT 1",
                params![spec.name],
                |r| r.get(0),
            )
            .optional()
            .map_err(|err| format!("查询标准外箱失败：{err}"))?;
        if exists.is_none() {
            create_outer_crate_conn(
                conn,
                &OuterCrateInput {
                    name: spec.name.to_string(),
                    crate_type: spec.crate_type.to_string(),
                    inner_length_mm: spec.inner_length_mm,
                    inner_width_mm: spec.inner_width_mm,
                    inner_height_mm: spec.inner_height_mm,
                    max_payload_kg: spec.max_payload_kg,
                    tare_weight_kg: spec.tare_weight_kg,
                    status: "active".to_string(),
                    notes: spec.notes.to_string(),
                },
            )?;
            crate_created += 1;
        }
    }

    let mut preset_created = 0i64;
    for spec in standard_preset_specs() {
        let exists: Option<i64> = conn
            .query_row(
                "SELECT id FROM calibration_presets WHERE name = ?1 LIMIT 1",
                params![spec.name],
                |r| r.get(0),
            )
            .optional()
            .map_err(|err| format!("查询标准标定预设失败：{err}"))?;
        if exists.is_none() {
            conn.execute(
                "INSERT INTO calibration_presets (
                    name, mat_spec, marker_size_mm, marker_center_dx_mm, marker_center_dy_mm, notes, is_builtin
                 ) VALUES (?1, ?2, ?3, ?4, ?5, ?6, 1)",
                params![
                    spec.name,
                    spec.mat_spec,
                    spec.marker_size_mm,
                    spec.dx_mm,
                    spec.dy_mm,
                    spec.notes
                ],
            )
            .map_err(|err| format!("补全标准标定预设失败：{err}"))?;
            preset_created += 1;
        }
    }

    Ok((mat_created, eq_created, crate_created, preset_created))
}

fn count_files_in_dir(dir: &Path) -> i64 {
    if !dir.is_dir() {
        return 0;
    }
    fs::read_dir(dir)
        .map(|rd| rd.flatten().filter(|e| e.path().is_file()).count() as i64)
        .unwrap_or(0)
}

fn clear_files_in_dir(dir: &Path) -> i64 {
    if !dir.is_dir() {
        return 0;
    }
    let mut removed = 0i64;
    if let Ok(entries) = fs::read_dir(dir) {
        for entry in entries.flatten() {
            let p = entry.path();
            if p.is_file() && fs::remove_file(&p).is_ok() {
                removed += 1;
            }
        }
    }
    removed
}

pub fn preview_clean_old_data_conn(
    conn: &Connection,
    photos_dir: &Path,
    trial_photos_dir: &Path,
) -> Result<CleanupPreview, String> {
    let total_tasks: i64 = conn
        .query_row("SELECT COUNT(*) FROM packaging_tasks", [], |r| r.get(0))
        .map_err(|err| format!("统计任务数失败：{err}"))?;
    let demo_tasks: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM packaging_tasks WHERE INSTR(notes, 'ps-demo:v1') > 0 OR artifact_name LIKE '【演示】%'",
            [],
            |r| r.get(0),
        )
        .map_err(|err| format!("统计演示任务数失败：{err}"))?;
    let non_demo_tasks = (total_tasks - demo_tasks).max(0);
    let orphan_capture_projects: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM capture_projects WHERE id NOT IN (SELECT capture_project_id FROM packaging_tasks)",
            [],
            |r| r.get(0),
        )
        .map_err(|err| format!("统计独立取型项目失败：{err}"))?;
    let nesting_batches: i64 = conn
        .query_row("SELECT COUNT(*) FROM nesting_batches", [], |r| r.get(0))
        .map_err(|err| format!("统计拼板批次失败：{err}"))?;
    let loading_plans: i64 = conn
        .query_row("SELECT COUNT(*) FROM loading_plans", [], |r| r.get(0))
        .map_err(|err| format!("统计外箱装载单失败：{err}"))?;
    let remnant_stock: i64 = conn
        .query_row("SELECT COUNT(*) FROM remnant_stock", [], |r| r.get(0))
        .map_err(|err| format!("统计余料库存失败：{err}"))?;

    let custom_materials: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM materials WHERE name NOT IN (?1, ?2, ?3, ?4)",
            params![
                STD_MAT_EPE_ACTIVE,
                STD_MAT_EPE_DRAFT,
                STD_MAT_EVA_ACTIVE,
                STD_MAT_ACID_RETIRED
            ],
            |r| r.get(0),
        )
        .map_err(|err| format!("统计自定义材料失败：{err}"))?;
    let custom_equipment: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM equipment_profiles
             WHERE name NOT IN (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9)",
            params![
                STD_EQ_KNIFE,
                STD_EQ_CNC,
                STD_EQ_LASER,
                STD_EQ_OUTSOURCE,
                STD_SCANNER_POP4,
                STD_SCANNER_POP3_PLUS,
                STD_SCANNER_OTTER,
                STD_SCANNER_RAPTOR,
                STD_SCANNER_EINSCAN
            ],
            |r| r.get(0),
        )
        .map_err(|err| format!("统计自定义设备失败：{err}"))?;
    let custom_crates: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM outer_crates WHERE name NOT IN (?1, ?2, ?3, ?4)",
            params![
                STD_CRATE_SMALL,
                STD_CRATE_MEDIUM,
                STD_CRATE_LARGE,
                STD_CRATE_FLIGHT
            ],
            |r| r.get(0),
        )
        .map_err(|err| format!("统计自定义外箱失败：{err}"))?;
    let custom_calibration_presets: i64 = conn
        .query_row(
            "SELECT COUNT(*) FROM calibration_presets WHERE is_builtin = 0",
            [],
            |r| r.get(0),
        )
        .map_err(|err| format!("统计自定义标定预设失败：{err}"))?;

    let photo_files = count_files_in_dir(photos_dir) + count_files_in_dir(trial_photos_dir);
    let total_records_to_clear = total_tasks
        + orphan_capture_projects
        + nesting_batches
        + loading_plans
        + remnant_stock
        + custom_materials
        + custom_equipment
        + custom_crates
        + custom_calibration_presets;

    Ok(CleanupPreview {
        total_tasks,
        demo_tasks,
        non_demo_tasks,
        orphan_capture_projects,
        nesting_batches,
        loading_plans,
        remnant_stock,
        custom_materials,
        custom_equipment,
        custom_crates,
        custom_calibration_presets,
        photo_files,
        total_records_to_clear,
    })
}

/// Clear all old user/demo data and reset standard default archives & rules thresholds.
/// Callers MUST take a full backup before invoking this function.
pub fn reset_to_standard_defaults_conn(
    conn: &mut Connection,
    photos_dir: &Path,
    trial_photos_dir: &Path,
) -> Result<(CleanupPreview, i64, i64, i64, i64, i64), String> {
    let preview = preview_clean_old_data_conn(conn, photos_dir, trial_photos_dir)?;
    let deleted_capture_projects: i64 = conn
        .query_row("SELECT COUNT(*) FROM capture_projects", [], |r| r.get(0))
        .map_err(|err| format!("统计取型项目失败：{err}"))?;

    let tx = conn
        .transaction()
        .map_err(|err| format!("开启清旧重置事务失败：{err}"))?;

    tx.execute("DELETE FROM loading_plan_items", [])
        .map_err(|err| format!("清空装载单明细失败：{err}"))?;
    tx.execute("DELETE FROM loading_plans", [])
        .map_err(|err| format!("清空外箱装载单失败：{err}"))?;
    tx.execute("DELETE FROM nesting_batch_tasks", [])
        .map_err(|err| format!("清空拼板批次关联失败：{err}"))?;
    tx.execute("DELETE FROM nesting_batches", [])
        .map_err(|err| format!("清空拼板批次失败：{err}"))?;
    tx.execute("DELETE FROM remnant_stock", [])
        .map_err(|err| format!("清空余料库存失败：{err}"))?;
    tx.execute("DELETE FROM trial_fitting_records", [])
        .map_err(|err| format!("清空试装记录失败：{err}"))?;
    tx.execute("DELETE FROM task_audit_logs", [])
        .map_err(|err| format!("清空任务留痕失败：{err}"))?;
    tx.execute("DELETE FROM packaging_tasks", [])
        .map_err(|err| format!("清空旧任务失败：{err}"))?;
    tx.execute("DELETE FROM capture_projects", [])
        .map_err(|err| format!("清空取型项目失败：{err}"))?;

    // Reset catalog tables so factory defaults are clean and exact
    tx.execute("DELETE FROM materials", [])
        .map_err(|err| format!("重置材料库失败：{err}"))?;
    tx.execute("DELETE FROM equipment_profiles", [])
        .map_err(|err| format!("重置设备库失败：{err}"))?;
    tx.execute("DELETE FROM outer_crates", [])
        .map_err(|err| format!("重置外箱规格失败：{err}"))?;
    tx.execute("DELETE FROM calibration_presets", [])
        .map_err(|err| format!("重置标定预设失败：{err}"))?;

    let (m, e, c, p) = ensure_standard_defaults_conn(&tx)?;
    save_thresholds_conn(&tx, &default_thresholds())?;

    // Clear stale session task/project/wizard pointers
    let _ = tx.execute(
        "DELETE FROM app_settings WHERE key IN ('session.selected_task_id', 'session.active_capture_project_id', 'session.task_draft_json', 'session.wizard_draft_json')",
        [],
    );

    tx.commit()
        .map_err(|err| format!("提交清旧重置事务失败：{err}"))?;

    let deleted_photos = clear_files_in_dir(photos_dir) + clear_files_in_dir(trial_photos_dir);
    Ok((preview, deleted_capture_projects, m, e, c, p + deleted_photos * 0))
        .map(|(pr, cp, m, e, c, _)| (pr, cp, m, e, c, deleted_photos))
}

/// 1) Create full restorable backup (SQLite + photos + SHA-256), 2) clear old data & restore standard defaults,
/// 3) optionally import the full-lifecycle demo dataset on top of standard defaults.
pub fn backup_and_clean(
    database: &DatabaseState,
    backup_paths: &BackupPaths,
    app_version: &str,
    import_demo_after: bool,
) -> Result<BackupAndCleanReport, String> {
    let backup_res = backup::create_backup(database, backup_paths, None, "manual", app_version)?;

    let (preview, deleted_capture_projects, m, e, c, deleted_photos, demo_import) =
        database.with_conn_mut(|conn| {
            let (preview, deleted_cp, m, e, c, deleted_photos) = reset_to_standard_defaults_conn(
                conn,
                &backup_paths.photos_dir,
                &backup_paths.trial_photos_dir,
            )?;
            let demo_import = if import_demo_after {
                Some(import_demo_dataset(conn, &backup_paths.photos_dir)?)
            } else {
                None
            };
            Ok((
                preview,
                deleted_cp,
                m,
                e,
                c,
                deleted_photos,
                demo_import,
            ))
        })?;

    let restored_presets = standard_preset_specs().len() as i64;
    let message = if let Some(ref demo) = demo_import {
        format!(
            "已先完成完整备份（{}），清理旧数据（任务 {}、批次 {}、装载单 {}、余料 {}、自定义档案 {}、照片 {}），已恢复标准默认档案，并导入完整演示链（任务 {}、批次 {}、余料 {}、装载单 {}）。",
            backup_res.entry.backup_path,
            preview.total_tasks,
            preview.nesting_batches,
            preview.loading_plans,
            preview.remnant_stock,
            preview.custom_materials
                + preview.custom_equipment
                + preview.custom_crates
                + preview.custom_calibration_presets,
            deleted_photos,
            demo.demo_task_count,
            demo.demo_batch_count,
            demo.demo_remnant_count,
            demo.demo_loading_plan_count,
        )
    } else {
        format!(
            "已先完成完整备份（{}），清空旧数据（任务 {}、批次 {}、装载单 {}、余料 {}、照片 {}），并恢复出厂标准数据（材料 {}、设备 {}、外箱 {}、标定预设 {} 及默认规则阈值）。",
            backup_res.entry.backup_path,
            preview.total_tasks,
            preview.nesting_batches,
            preview.loading_plans,
            preview.remnant_stock,
            deleted_photos,
            m,
            e,
            c,
            restored_presets
        )
    };

    Ok(BackupAndCleanReport {
        backup_path: backup_res.entry.backup_path,
        backup_size_bytes: backup_res.entry.total_size_bytes,
        deleted_tasks: preview.total_tasks,
        deleted_capture_projects,
        deleted_batches: preview.nesting_batches,
        deleted_loading_plans: preview.loading_plans,
        deleted_remnants: preview.remnant_stock,
        deleted_custom_materials: preview.custom_materials,
        deleted_custom_equipment: preview.custom_equipment,
        deleted_custom_crates: preview.custom_crates,
        deleted_custom_presets: preview.custom_calibration_presets,
        deleted_photos,
        restored_standard_materials: m,
        restored_standard_equipment: e,
        restored_standard_crates: c,
        restored_standard_presets: restored_presets,
        demo_import,
        message,
    })
}
