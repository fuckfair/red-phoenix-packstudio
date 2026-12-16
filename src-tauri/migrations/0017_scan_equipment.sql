-- PackStudio SQLite migration 0017: Built-in 3D scanner equipment profiles
-- Scanner profiles live in equipment_profiles with equipment_type = 'scanner'.
-- They are used to bind scanner models in the wizard / task scan panel / watch-folder import dialog.
-- Scanners do not participate in sheet nesting or toolpath generation, so cutting-only fields stay 0.

INSERT INTO equipment_profiles (
    name,
    equipment_type,
    model,
    bed_length_mm,
    bed_width_mm,
    max_thickness_mm,
    kerf_mm,
    output_format,
    status
)
SELECT 'POP 4', 'scanner', 'POP 4', 0.0, 0.0, 0.0, 0.0, 'none', 'active'
WHERE NOT EXISTS (
    SELECT 1 FROM equipment_profiles WHERE name = 'POP 4' AND equipment_type = 'scanner'
);

INSERT INTO equipment_profiles (
    name,
    equipment_type,
    model,
    bed_length_mm,
    bed_width_mm,
    max_thickness_mm,
    kerf_mm,
    output_format,
    status
)
SELECT 'POP 3 Plus', 'scanner', 'POP 3 Plus', 0.0, 0.0, 0.0, 0.0, 'none', 'active'
WHERE NOT EXISTS (
    SELECT 1 FROM equipment_profiles WHERE name = 'POP 3 Plus' AND equipment_type = 'scanner'
);

INSERT INTO equipment_profiles (
    name,
    equipment_type,
    model,
    bed_length_mm,
    bed_width_mm,
    max_thickness_mm,
    kerf_mm,
    output_format,
    status
)
SELECT '创想 Otter', 'scanner', 'Otter', 0.0, 0.0, 0.0, 0.0, 'none', 'active'
WHERE NOT EXISTS (
    SELECT 1 FROM equipment_profiles WHERE name = '创想 Otter' AND equipment_type = 'scanner'
);

INSERT INTO equipment_profiles (
    name,
    equipment_type,
    model,
    bed_length_mm,
    bed_width_mm,
    max_thickness_mm,
    kerf_mm,
    output_format,
    status
)
SELECT '创想 Raptor', 'scanner', 'Raptor', 0.0, 0.0, 0.0, 0.0, 'none', 'active'
WHERE NOT EXISTS (
    SELECT 1 FROM equipment_profiles WHERE name = '创想 Raptor' AND equipment_type = 'scanner'
);

INSERT INTO equipment_profiles (
    name,
    equipment_type,
    model,
    bed_length_mm,
    bed_width_mm,
    max_thickness_mm,
    kerf_mm,
    output_format,
    status
)
SELECT '先临 EinScan', 'scanner', 'EinScan', 0.0, 0.0, 0.0, 0.0, 'none', 'active'
WHERE NOT EXISTS (
    SELECT 1 FROM equipment_profiles WHERE name = '先临 EinScan' AND equipment_type = 'scanner'
);
