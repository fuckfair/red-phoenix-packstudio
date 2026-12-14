-- PackStudio SQLite migration 0012: Outer crate profiles & 3D crate loading plans
-- All physical dimensions strictly use millimetres (mm); weights use kilograms (kg) with explicit g->kg conversion (1 kg = 1000 g).

-- 1. Outer crate specifications archive (wooden_crate / flight_case)
CREATE TABLE IF NOT EXISTS outer_crates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    crate_type TEXT NOT NULL DEFAULT 'wooden_crate',
    inner_length_mm REAL NOT NULL,
    inner_width_mm REAL NOT NULL,
    inner_height_mm REAL NOT NULL,
    max_payload_kg REAL NOT NULL,
    tare_weight_kg REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'active',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_outer_crates_type_status ON outer_crates(crate_type, status);

-- Seed practical museum-transport outer crate defaults (editable/deletable by user)
INSERT INTO outer_crates (
    name,
    crate_type,
    inner_length_mm,
    inner_width_mm,
    inner_height_mm,
    max_payload_kg,
    tare_weight_kg,
    status,
    notes
)
SELECT
    '标准木箱-大型',
    'wooden_crate',
    1200.0,
    800.0,
    800.0,
    300.0,
    45.0,
    'active',
    '适用于多件中大型囊匣集中运输（内置参考规格，可按实测内净尺寸修改）'
WHERE NOT EXISTS (
    SELECT 1 FROM outer_crates WHERE name = '标准木箱-大型'
);

INSERT INTO outer_crates (
    name,
    crate_type,
    inner_length_mm,
    inner_width_mm,
    inner_height_mm,
    max_payload_kg,
    tare_weight_kg,
    status,
    notes
)
SELECT
    '标准木箱-中型',
    'wooden_crate',
    1000.0,
    700.0,
    650.0,
    200.0,
    32.0,
    'active',
    '适用于常规多件囊匣/内箱陆路巡展运输'
WHERE NOT EXISTS (
    SELECT 1 FROM outer_crates WHERE name = '标准木箱-中型'
);

INSERT INTO outer_crates (
    name,
    crate_type,
    inner_length_mm,
    inner_width_mm,
    inner_height_mm,
    max_payload_kg,
    tare_weight_kg,
    status,
    notes
)
SELECT
    '航空减震箱-标准',
    'flight_case',
    1100.0,
    750.0,
    700.0,
    150.0,
    28.0,
    'active',
    '铝框蜂窝板航空减震箱，适用于高易碎等级珍贵文物空运/跨省专车'
WHERE NOT EXISTS (
    SELECT 1 FROM outer_crates WHERE name = '航空减震箱-标准'
);

-- 2. Saved outer crate loading plans (for recall and PDF work order re-export)
CREATE TABLE IF NOT EXISTS loading_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_code TEXT NOT NULL UNIQUE,
    plan_name TEXT NOT NULL DEFAULT '',
    shipment_no TEXT NOT NULL DEFAULT '',
    gap_mm REAL NOT NULL DEFAULT 20.0,
    total_item_count INTEGER NOT NULL DEFAULT 0,
    placed_item_count INTEGER NOT NULL DEFAULT 0,
    unplaced_item_count INTEGER NOT NULL DEFAULT 0,
    crate_used_count INTEGER NOT NULL DEFAULT 0,
    total_weight_kg REAL NOT NULL DEFAULT 0.0,
    overall_utilization_pct REAL NOT NULL DEFAULT 0.0,
    all_placed INTEGER NOT NULL DEFAULT 0,
    selected_crates_json TEXT NOT NULL,
    items_json TEXT NOT NULL,
    result_json TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_loading_plans_created ON loading_plans(id DESC);

-- 3. Per-unit snapshot records belonging to each saved loading plan
CREATE TABLE IF NOT EXISTS loading_plan_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES loading_plans(id) ON DELETE CASCADE,
    item_uid TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'task',
    task_id INTEGER REFERENCES packaging_tasks(id) ON DELETE SET NULL,
    task_code TEXT NOT NULL DEFAULT '',
    label_name TEXT NOT NULL,
    length_mm REAL NOT NULL,
    width_mm REAL NOT NULL,
    height_mm REAL NOT NULL,
    weight_kg REAL NOT NULL,
    weight_source_g REAL,
    orientation_rule TEXT NOT NULL DEFAULT 'this_way_up',
    stackable INTEGER NOT NULL DEFAULT 1,
    fragility_level TEXT NOT NULL DEFAULT 'normal',
    placed INTEGER NOT NULL DEFAULT 0,
    assigned_crate_code TEXT NOT NULL DEFAULT '',
    layer_index INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_loading_plan_items_plan ON loading_plan_items(plan_id);
CREATE INDEX IF NOT EXISTS idx_loading_plan_items_task ON loading_plan_items(task_id);
