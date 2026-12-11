-- PackStudio SQLite migration 0005: Persist ArUco auto-calibration mode, board marker center spacing (mm),
-- perspective-rectified orthophoto metadata, and calibration/quality parameters per project.

ALTER TABLE capture_projects ADD COLUMN calibration_mode TEXT NOT NULL DEFAULT 'auto';
ALTER TABLE capture_projects ADD COLUMN board_preset TEXT NOT NULL DEFAULT 'A4';
ALTER TABLE capture_projects ADD COLUMN marker_center_dx_mm REAL NOT NULL DEFAULT 240.0;
ALTER TABLE capture_projects ADD COLUMN marker_center_dy_mm REAL NOT NULL DEFAULT 150.0;
ALTER TABLE capture_projects ADD COLUMN rectified_photo_path TEXT;
ALTER TABLE capture_projects ADD COLUMN rectified_width_px INTEGER;
ALTER TABLE capture_projects ADD COLUMN rectified_height_px INTEGER;
ALTER TABLE capture_projects ADD COLUMN calibration_params_json TEXT;

-- Existing projects that already have manual calibration keep manual mode after migration.
UPDATE capture_projects
SET calibration_mode = 'manual'
WHERE px_per_mm IS NOT NULL AND rectified_photo_path IS NULL;
