-- PackStudio SQLite migration 0018: non-destructive scan model pose storage.
-- Original scan files are never rewritten; pose is persisted as an XYZ rotation.
-- All upright dimensions are millimetres (mm), Z axis is height.

ALTER TABLE task_scan_models ADD COLUMN pose_rotation_x_deg REAL NOT NULL DEFAULT 0.0;
ALTER TABLE task_scan_models ADD COLUMN pose_rotation_y_deg REAL NOT NULL DEFAULT 0.0;
ALTER TABLE task_scan_models ADD COLUMN pose_rotation_z_deg REAL NOT NULL DEFAULT 0.0;
-- Pose source: 'none' (raw import orientation), 'auto' (confirmed auto suggestion), 'manual'
ALTER TABLE task_scan_models ADD COLUMN pose_source TEXT NOT NULL DEFAULT 'none';
ALTER TABLE task_scan_models ADD COLUMN upright_length_mm REAL;
ALTER TABLE task_scan_models ADD COLUMN upright_width_mm REAL;
ALTER TABLE task_scan_models ADD COLUMN upright_height_mm REAL;
ALTER TABLE task_scan_models ADD COLUMN pose_confirmed_at TEXT;
