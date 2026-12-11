-- PackStudio SQLite migration 0004: Persist canvas layer visibility toggles per project

ALTER TABLE capture_projects ADD COLUMN show_base_contour INTEGER NOT NULL DEFAULT 1;
ALTER TABLE capture_projects ADD COLUMN show_offset_contour INTEGER NOT NULL DEFAULT 1;
ALTER TABLE capture_projects ADD COLUMN show_bbox INTEGER NOT NULL DEFAULT 1;
ALTER TABLE capture_projects ADD COLUMN edit_nodes_mode INTEGER NOT NULL DEFAULT 1;
