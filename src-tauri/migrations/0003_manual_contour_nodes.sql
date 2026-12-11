-- PackStudio SQLite migration 0003: Persist manually adjusted contour control nodes (in mm)

ALTER TABLE capture_projects ADD COLUMN manual_control_points_json TEXT;
