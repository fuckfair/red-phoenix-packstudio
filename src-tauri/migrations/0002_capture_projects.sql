-- PackStudio SQLite migration 0002: Orthophoto contour capture projects
-- All physical dimensions use millimetres (mm); pixel-to-mm conversion uses px_per_mm.

CREATE TABLE IF NOT EXISTS capture_projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    photo_path TEXT,
    photo_filename TEXT,
    photo_width_px INTEGER,
    photo_height_px INTEGER,
    calibration_p1_x_px REAL,
    calibration_p1_y_px REAL,
    calibration_p2_x_px REAL,
    calibration_p2_y_px REAL,
    calibration_length_mm REAL,
    px_per_mm REAL,
    threshold_value INTEGER NOT NULL DEFAULT 128,
    foreground_mode TEXT NOT NULL DEFAULT 'auto',
    offset_mm REAL NOT NULL DEFAULT 0.0,
    tolerance_mm REAL NOT NULL DEFAULT 0.5,
    contour_result_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
