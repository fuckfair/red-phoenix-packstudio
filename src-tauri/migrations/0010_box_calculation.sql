-- PackStudio SQLite migration 0010: Box/clamshell dimension calculation results and unit label settings
-- All physical dimensions (inner/outer box length, width, height) strictly use millimetres (mm).

ALTER TABLE packaging_tasks ADD COLUMN box_design_json TEXT;
ALTER TABLE packaging_tasks ADD COLUMN unit_outer_length_mm REAL;
ALTER TABLE packaging_tasks ADD COLUMN unit_outer_width_mm REAL;
ALTER TABLE packaging_tasks ADD COLUMN unit_outer_height_mm REAL;
ALTER TABLE packaging_tasks ADD COLUMN unit_inner_length_mm REAL;
ALTER TABLE packaging_tasks ADD COLUMN unit_inner_width_mm REAL;
ALTER TABLE packaging_tasks ADD COLUMN unit_inner_height_mm REAL;
ALTER TABLE packaging_tasks ADD COLUMN box_type TEXT NOT NULL DEFAULT '';
ALTER TABLE packaging_tasks ADD COLUMN label_orientation TEXT NOT NULL DEFAULT 'this_way_up';
ALTER TABLE packaging_tasks ADD COLUMN label_fragile INTEGER NOT NULL DEFAULT 1;
