-- PackStudio SQLite migration 0019: remember which capture mode a task uses.
-- NULL means the task never chose; the app infers photo vs scan from existing data.
-- Values: 'photo' | 'scan'. Switching mode does not delete photos, scan models, or layer plans.

ALTER TABLE packaging_tasks ADD COLUMN capture_mode TEXT;
