-- PackStudio SQLite migration 0011: Material unit price, multi-task nesting production batches,
-- and per-task consumable area / material cost allocation (all geometry dimensions strictly in mm).

-- 1. Material profile unit price (CNY per square meter, 元/㎡; material cost only, no labor).
ALTER TABLE materials ADD COLUMN unit_price_cny_m2 REAL;

-- 2. Saved multi-task nesting production batches (for recall and DXF re-export).
CREATE TABLE IF NOT EXISTS nesting_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_code TEXT NOT NULL UNIQUE,
    batch_name TEXT NOT NULL DEFAULT '',
    batch_month TEXT NOT NULL,
    equipment_id INTEGER REFERENCES equipment_profiles(id) ON DELETE SET NULL,
    equipment_name TEXT NOT NULL DEFAULT '',
    sheet_length_mm REAL NOT NULL,
    sheet_width_mm REAL NOT NULL,
    margin_mm REAL NOT NULL,
    part_gap_mm REAL NOT NULL,
    kerf_mm REAL NOT NULL DEFAULT 0.0,
    allow_rotation INTEGER NOT NULL DEFAULT 1,
    task_count INTEGER NOT NULL DEFAULT 0,
    group_count INTEGER NOT NULL DEFAULT 0,
    total_sheet_count INTEGER NOT NULL DEFAULT 0,
    single_task_total_sheets INTEGER NOT NULL DEFAULT 0,
    sheets_saved INTEGER NOT NULL DEFAULT 0,
    overall_utilization_pct REAL NOT NULL DEFAULT 0.0,
    overall_bbox_utilization_pct REAL NOT NULL DEFAULT 0.0,
    single_task_utilization_pct REAL NOT NULL DEFAULT 0.0,
    single_task_bbox_utilization_pct REAL NOT NULL DEFAULT 0.0,
    total_allocated_area_mm2 REAL NOT NULL DEFAULT 0.0,
    total_material_cost_cny REAL NOT NULL DEFAULT 0.0,
    has_unfinalized_tasks INTEGER NOT NULL DEFAULT 0,
    warnings_json TEXT,
    result_json TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_nesting_batches_month ON nesting_batches(batch_month, id DESC);

-- 3. Participating task records per production batch (snapshot of allocated area and material cost).
CREATE TABLE IF NOT EXISTS nesting_batch_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES nesting_batches(id) ON DELETE CASCADE,
    task_id INTEGER REFERENCES packaging_tasks(id) ON DELETE SET NULL,
    task_code TEXT NOT NULL,
    artifact_name TEXT NOT NULL,
    version_no INTEGER NOT NULL DEFAULT 1,
    task_status TEXT NOT NULL DEFAULT '',
    is_unfinalized INTEGER NOT NULL DEFAULT 0,
    material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
    material_name TEXT NOT NULL DEFAULT '',
    material_status TEXT NOT NULL DEFAULT '',
    sheet_thickness_mm REAL NOT NULL DEFAULT 0.0,
    layer_count INTEGER NOT NULL DEFAULT 0,
    bbox_area_mm2 REAL NOT NULL DEFAULT 0.0,
    contour_area_mm2 REAL NOT NULL DEFAULT 0.0,
    allocated_area_mm2 REAL NOT NULL DEFAULT 0.0,
    unit_price_cny_m2 REAL,
    material_cost_cny REAL,
    single_task_sheet_count INTEGER NOT NULL DEFAULT 0,
    single_task_utilization_pct REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_nesting_batch_tasks_batch ON nesting_batch_tasks(batch_id);
CREATE INDEX IF NOT EXISTS idx_nesting_batch_tasks_task ON nesting_batch_tasks(task_id);

-- 4. Persist allocated consumable area (mm²) and material cost (CNY, material-only) onto packaging_tasks.
ALTER TABLE packaging_tasks ADD COLUMN material_area_mm2 REAL;
ALTER TABLE packaging_tasks ADD COLUMN material_cost_cny REAL;
ALTER TABLE packaging_tasks ADD COLUMN material_unit_price_cny_m2 REAL;
ALTER TABLE packaging_tasks ADD COLUMN cost_material_name TEXT NOT NULL DEFAULT '';
ALTER TABLE packaging_tasks ADD COLUMN cost_sheet_thickness_mm REAL;
ALTER TABLE packaging_tasks ADD COLUMN cost_source_batch_id INTEGER REFERENCES nesting_batches(id) ON DELETE SET NULL;
ALTER TABLE packaging_tasks ADD COLUMN cost_source_batch_code TEXT NOT NULL DEFAULT '';
ALTER TABLE packaging_tasks ADD COLUMN cost_updated_at TEXT;

CREATE INDEX IF NOT EXISTS idx_packaging_tasks_cost_updated ON packaging_tasks(cost_updated_at);
