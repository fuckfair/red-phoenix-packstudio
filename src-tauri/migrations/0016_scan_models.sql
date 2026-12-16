-- PackStudio SQLite migration 0016: 3D scan model storage & version tracking per packaging task (all dimensions strictly in mm).

CREATE TABLE IF NOT EXISTS task_scan_models (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES packaging_tasks(id) ON DELETE CASCADE,
    version_no INTEGER NOT NULL DEFAULT 1,
    is_active INTEGER NOT NULL DEFAULT 1,
    source_filename TEXT NOT NULL,
    source_path TEXT NOT NULL DEFAULT '',
    stored_path TEXT NOT NULL,
    file_format TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    scanner_model TEXT NOT NULL DEFAULT 'POP 4',
    vertex_count INTEGER NOT NULL DEFAULT 0,
    face_count INTEGER NOT NULL DEFAULT 0,
    unit_scale_factor REAL NOT NULL DEFAULT 1.0,
    unit_note TEXT NOT NULL DEFAULT 'mm (原值)',
    raw_length_x_mm REAL NOT NULL DEFAULT 0.0,
    raw_width_y_mm REAL NOT NULL DEFAULT 0.0,
    raw_height_z_mm REAL NOT NULL DEFAULT 0.0,
    length_x_mm REAL NOT NULL DEFAULT 0.0,
    width_y_mm REAL NOT NULL DEFAULT 0.0,
    height_z_mm REAL NOT NULL DEFAULT 0.0,
    bbox_min_x_mm REAL NOT NULL DEFAULT 0.0,
    bbox_min_y_mm REAL NOT NULL DEFAULT 0.0,
    bbox_min_z_mm REAL NOT NULL DEFAULT 0.0,
    bbox_max_x_mm REAL NOT NULL DEFAULT 0.0,
    bbox_max_y_mm REAL NOT NULL DEFAULT 0.0,
    bbox_max_z_mm REAL NOT NULL DEFAULT 0.0,
    is_demo INTEGER NOT NULL DEFAULT 0,
    imported_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_task_scan_models_task_id
    ON task_scan_models(task_id, is_active, version_no);

CREATE INDEX IF NOT EXISTS idx_task_scan_models_source_filename
    ON task_scan_models(source_filename);
