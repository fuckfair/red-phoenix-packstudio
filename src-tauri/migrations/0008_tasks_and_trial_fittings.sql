-- PackStudio SQLite migration 0008: Packaging tasks, trial fitting records, version control, and audit logs
-- All physical dimensions (artifact length/width/height, trial gap adjustments) use millimetres (mm).

CREATE TABLE IF NOT EXISTS packaging_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_uid TEXT NOT NULL UNIQUE,
    task_group_uid TEXT NOT NULL,
    version_no INTEGER NOT NULL DEFAULT 1,
    parent_task_id INTEGER REFERENCES packaging_tasks(id) ON DELETE SET NULL,
    artifact_name TEXT NOT NULL,
    task_code TEXT NOT NULL,
    artifact_type TEXT NOT NULL DEFAULT '',
    length_mm REAL,
    width_mm REAL,
    height_mm REAL,
    weight_g REAL,
    packaging_level TEXT NOT NULL DEFAULT 'grade_2',
    status TEXT NOT NULL DEFAULT 'draft',
    assignee TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    capture_project_id INTEGER NOT NULL UNIQUE REFERENCES capture_projects(id) ON DELETE CASCADE,
    material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
    equipment_id INTEGER REFERENCES equipment_profiles(id) ON DELETE SET NULL,
    is_locked INTEGER NOT NULL DEFAULT 0,
    finalized_at TEXT,
    finalized_by TEXT NOT NULL DEFAULT '',
    finalized_material_name TEXT NOT NULL DEFAULT '',
    finalized_material_status TEXT NOT NULL DEFAULT '',
    finalize_forced INTEGER NOT NULL DEFAULT 0,
    finalize_override_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_packaging_tasks_group ON packaging_tasks(task_group_uid, version_no);
CREATE INDEX IF NOT EXISTS idx_packaging_tasks_status ON packaging_tasks(status);

CREATE TABLE IF NOT EXISTS trial_fitting_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES packaging_tasks(id) ON DELETE CASCADE,
    recorded_at TEXT NOT NULL DEFAULT (datetime('now')),
    fit_rating TEXT NOT NULL DEFAULT 'good',
    gap_adjustment_mm REAL NOT NULL DEFAULT 0.0,
    notes TEXT NOT NULL DEFAULT '',
    operator TEXT NOT NULL DEFAULT '',
    photo_path TEXT,
    photo_filename TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_trial_fittings_task ON trial_fitting_records(task_id, id DESC);

CREATE TABLE IF NOT EXISTS task_audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES packaging_tasks(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    material_name TEXT NOT NULL DEFAULT '',
    material_status TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    details_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_task_audit_logs_task ON task_audit_logs(task_id, id DESC);
