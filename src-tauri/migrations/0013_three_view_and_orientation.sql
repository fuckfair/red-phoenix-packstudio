-- PackStudio SQLite migration 0013: Three-view orthophoto capture (front/side photos + profile JSON)
-- and task placement orientation record (notes, conservator decided_by, orientation photo).
-- All physical dimensions strictly use millimetres (mm).

ALTER TABLE capture_projects ADD COLUMN front_photo_path TEXT;
ALTER TABLE capture_projects ADD COLUMN front_photo_filename TEXT;
ALTER TABLE capture_projects ADD COLUMN front_photo_width_px INTEGER;
ALTER TABLE capture_projects ADD COLUMN front_photo_height_px INTEGER;
ALTER TABLE capture_projects ADD COLUMN side_photo_path TEXT;
ALTER TABLE capture_projects ADD COLUMN side_photo_filename TEXT;
ALTER TABLE capture_projects ADD COLUMN side_photo_width_px INTEGER;
ALTER TABLE capture_projects ADD COLUMN side_photo_height_px INTEGER;
ALTER TABLE capture_projects ADD COLUMN three_view_json TEXT;

ALTER TABLE packaging_tasks ADD COLUMN orientation_notes TEXT NOT NULL DEFAULT '';
ALTER TABLE packaging_tasks ADD COLUMN orientation_decided_by TEXT NOT NULL DEFAULT '';
ALTER TABLE packaging_tasks ADD COLUMN orientation_photo_path TEXT;
ALTER TABLE packaging_tasks ADD COLUMN orientation_photo_filename TEXT;
