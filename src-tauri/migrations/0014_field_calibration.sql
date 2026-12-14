-- PackStudio SQLite migration 0014: Field calibration background mat presets (all dimensions in mm).
-- Stores reusable background mat center-to-center distance presets for standalone 4-marker-pad mode.

CREATE TABLE IF NOT EXISTS calibration_presets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    mat_spec TEXT NOT NULL DEFAULT '',
    marker_size_mm REAL NOT NULL DEFAULT 40.0,
    marker_center_dx_mm REAL NOT NULL,
    marker_center_dy_mm REAL NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    is_builtin INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_calibration_presets_name ON calibration_presets(name);

INSERT INTO calibration_presets (
    name, mat_spec, marker_size_mm, marker_center_dx_mm, marker_center_dy_mm, notes, is_builtin
) VALUES
    (
        '小型器物垫 · 400×300 档',
        '500×400 mm 哑光灰背景垫',
        40.0,
        400.0,
        300.0,
        '适用小型器物（建议外廓 ≤ 300×200 mm），配套 40 mm 小号标记板',
        1
    ),
    (
        '中型器物垫 · 600×400 档',
        '750×550 mm 哑光灰背景垫',
        40.0,
        600.0,
        400.0,
        '适用中型器物（建议外廓 ≤ 480×300 mm），配套 40 mm 小号标记板',
        1
    ),
    (
        '中大型器物垫 · 800×600 档',
        '1000×800 mm 哑光黑/灰背景垫',
        80.0,
        800.0,
        600.0,
        '适用中大型器物（建议外廓 ≤ 640×460 mm），配套 80 mm 大号标记板',
        1
    ),
    (
        '大型器物垫 · 1200×800 档',
        '1500×1000 mm 现场展开背景垫',
        80.0,
        1200.0,
        800.0,
        '适用大型器物（建议外廓 ≤ 1000×640 mm），配套 80 mm 大号标记板',
        1
    );
