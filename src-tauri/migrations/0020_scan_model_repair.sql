-- PackStudio SQLite migration 0020: non-destructive scan model mesh repair metadata.
-- Original scan files are never rewritten; repaired meshes are stored as new version
-- records linked to their parent original model with a JSON repair summary.

ALTER TABLE task_scan_models ADD COLUMN is_repaired INTEGER NOT NULL DEFAULT 0;
ALTER TABLE task_scan_models ADD COLUMN parent_model_id INTEGER REFERENCES task_scan_models(id) ON DELETE SET NULL;
ALTER TABLE task_scan_models ADD COLUMN repair_summary_json TEXT;
ALTER TABLE task_scan_models ADD COLUMN repaired_at TEXT;
