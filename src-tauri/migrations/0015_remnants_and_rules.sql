-- PackStudio SQLite migration 0015: remnant sheet inventory (mm).
-- Rules thresholds live in app_settings (key rules.thresholds), not in this table.
-- Remnant stock is shop inventory and is not written into .rppack archives.

CREATE TABLE IF NOT EXISTS remnant_stock (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    material_id INTEGER REFERENCES materials(id) ON DELETE SET NULL,
    material_name TEXT NOT NULL DEFAULT '',
    thickness_mm REAL NOT NULL,
    length_mm REAL NOT NULL,
    width_mm REAL NOT NULL,
    source_batch_code TEXT NOT NULL DEFAULT '',
    source_task_id INTEGER REFERENCES packaging_tasks(id) ON DELETE SET NULL,
    source_sheet_index INTEGER,
    status TEXT NOT NULL DEFAULT 'available',
    consumed_by_task_id INTEGER REFERENCES packaging_tasks(id) ON DELETE SET NULL,
    consumed_by_batch_code TEXT NOT NULL DEFAULT '',
    consumed_at TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX IF NOT EXISTS idx_remnant_stock_available
    ON remnant_stock(status, material_id, thickness_mm);
