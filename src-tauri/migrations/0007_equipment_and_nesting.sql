-- PackStudio SQLite migration 0007: Equipment profiles library & nesting/workshop persistence
-- All physical dimensions (bed size, max cutting thickness, kerf compensation) use millimetres (mm).

CREATE TABLE IF NOT EXISTS equipment_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    equipment_type TEXT NOT NULL DEFAULT 'oscillating_knife',
    model TEXT NOT NULL DEFAULT '',
    bed_length_mm REAL NOT NULL DEFAULT 2500.0,
    bed_width_mm REAL NOT NULL DEFAULT 1600.0,
    max_thickness_mm REAL NOT NULL DEFAULT 50.0,
    kerf_mm REAL NOT NULL DEFAULT 0.0,
    output_format TEXT NOT NULL DEFAULT 'dxf',
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Seed built-in placeholder profile 1: 振动刀-默认 (DXF output)
INSERT INTO equipment_profiles (
    name,
    equipment_type,
    model,
    bed_length_mm,
    bed_width_mm,
    max_thickness_mm,
    kerf_mm,
    output_format,
    status
)
SELECT
    '振动刀-默认',
    'oscillating_knife',
    '待定（内置占位档案）',
    2500.0,
    1600.0,
    50.0,
    0.2,
    'dxf',
    'draft'
WHERE NOT EXISTS (
    SELECT 1 FROM equipment_profiles WHERE name = '振动刀-默认'
);

-- Seed built-in placeholder profile 2: 外协-默认 (outsource zip package export)
INSERT INTO equipment_profiles (
    name,
    equipment_type,
    model,
    bed_length_mm,
    bed_width_mm,
    max_thickness_mm,
    kerf_mm,
    output_format,
    status
)
SELECT
    '外协-默认',
    'outsource',
    '待定（内置占位档案）',
    2000.0,
    1200.0,
    100.0,
    0.0,
    'outsource_zip',
    'draft'
WHERE NOT EXISTS (
    SELECT 1 FROM equipment_profiles WHERE name = '外协-默认'
);

-- Persist selected equipment profile, sheet nesting parameters (mm), and computed nesting layout per project.
ALTER TABLE capture_projects ADD COLUMN nesting_design_json TEXT;
