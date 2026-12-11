-- PackStudio SQLite migration 0006: Material profiles library and layered liner design persistence
-- All physical dimensions and sheet thickness specifications use millimetres (mm).

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    material_type TEXT NOT NULL DEFAULT 'cushion',
    grade TEXT NOT NULL DEFAULT '',
    supplier TEXT NOT NULL DEFAULT '',
    density_kg_m3 REAL,
    thickness_specs_mm_json TEXT NOT NULL DEFAULT '[10,20,30,50]',
    ph_value REAL,
    test_report_no TEXT NOT NULL DEFAULT '',
    test_report_valid_until TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Seed built-in placeholder material profile: EPE-DEFAULT (unfinalized / 未定版), sheet thicknesses 10/20/30/50 mm.
INSERT INTO materials (
    name,
    material_type,
    grade,
    supplier,
    density_kg_m3,
    thickness_specs_mm_json,
    ph_value,
    test_report_no,
    test_report_valid_until,
    status
)
SELECT
    'EPE-DEFAULT',
    'cushion',
    'EPE-DEFAULT',
    '待定（内置占位档案）',
    25.0,
    '[10,20,30,50]',
    7.0,
    '',
    '',
    'draft'
WHERE NOT EXISTS (
    SELECT 1 FROM materials WHERE name = 'EPE-DEFAULT'
);

-- Persist layered liner design plan (artifact height mm, selected material, sheet thickness mm, per-layer scale/offset) per project.
ALTER TABLE capture_projects ADD COLUMN layer_design_json TEXT;
