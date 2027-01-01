import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";

export interface SidecarVersionInfo {
  service: string;
  version: string;
  protocol_version: number;
  python_version: string;
  pid: number;
  unit: string;
}

export interface DatabaseStatus {
  db_path: string;
  sqlite_version: string;
  schema_version: number;
  applied_migrations: number;
}

export type ForegroundMode = "auto" | "dark" | "light";
export type CalibrationMode = "auto" | "marker_pads" | "manual";
export type BoardPreset = "A4" | "A3" | "custom";
export type MaterialType = "surface" | "cushion" | "barrier" | "case";
export type MaterialStatus = "active" | "draft" | "retired";
export type LayerExportMode = "multi_layer" | "per_file";
export type EquipmentType = "oscillating_knife" | "cnc_mill" | "laser" | "outsource" | "scanner";
export type EquipmentOutputFormat = "dxf" | "outsource_zip" | "none";
export type EquipmentStatus = "active" | "draft" | "retired";

export interface EquipmentProfile {
  id: number;
  name: string;
  equipment_type: EquipmentType;
  model: string;
  bed_length_mm: number;
  bed_width_mm: number;
  max_thickness_mm: number;
  kerf_mm: number;
  output_format: EquipmentOutputFormat;
  status: EquipmentStatus;
  created_at: string;
  updated_at: string;
}

export interface EquipmentInput {
  name: string;
  equipment_type: EquipmentType;
  model: string;
  bed_length_mm: number;
  bed_width_mm: number;
  max_thickness_mm: number;
  kerf_mm: number;
  output_format: EquipmentOutputFormat;
  status: EquipmentStatus;
}

export interface ProcessWarning {
  code: string;
  level: "danger" | "warning" | "info";
  title: string;
  message: string;
}

export interface NestedPartMm {
  layer_index: number;
  layer_code: string;
  sheet_index: number;
  x_mm: number;
  y_mm: number;
  placed_width_mm: number;
  placed_height_mm: number;
  rotation_deg: number;
  thickness_mm: number;
  offset_mm: number;
  scale_ratio: number;
  z_start_mm: number;
  z_end_mm: number;
  area_mm2: number;
  perimeter_mm: number;
  bbox_mm: BoundingBoxMm;
  placed_polyline_mm: [number, number][];
}

export interface NestedSheetCollisionReport {
  passed: boolean;
  overlap_pair_count: number;
  out_of_bounds_count: number;
  min_clearance_mm: number | null;
}

export interface NestedSheetMm {
  sheet_index: number;
  sheet_code: string;
  sheet_length_mm: number;
  sheet_width_mm: number;
  sheet_area_mm2: number;
  part_count: number;
  used_contour_area_mm2: number;
  used_bbox_area_mm2: number;
  utilization_pct: number;
  bbox_utilization_pct: number;
  collision_check: NestedSheetCollisionReport;
  parts: NestedPartMm[];
}

export interface UnplacedLayerReport {
  layer_index: number;
  layer_code: string;
  width_mm: number;
  height_mm: number;
  usable_length_mm: number;
  usable_width_mm: number;
  reason: string;
}

export interface NestingResult {
  unit: "mm";
  sheet_length_mm: number;
  sheet_width_mm: number;
  margin_mm: number;
  part_gap_mm: number;
  kerf_mm: number;
  effective_gap_mm: number;
  allow_rotation: boolean;
  total_layers: number;
  placed_count: number;
  unplaced_count: number;
  sheet_count: number;
  split_required: boolean;
  has_unplaced: boolean;
  total_sheet_area_mm2: number;
  total_contour_area_mm2: number;
  total_bbox_area_mm2: number;
  overall_utilization_pct: number;
  overall_bbox_utilization_pct: number;
  collision_check: NestedSheetCollisionReport;
  messages: string[];
  unplaced_layers: UnplacedLayerReport[];
  sheets: NestedSheetMm[];
  forced_rotation_deg?: number | null;
  used_remnant_ids?: number[];
  mutates_drawing?: boolean;
}

export interface StoredNestingDesign {
  equipment_id: number | null;
  sheet_length_mm: number;
  sheet_width_mm: number;
  margin_mm: number;
  part_gap_mm: number;
  allow_rotation: boolean;
  forced_rotation_deg?: number | null;
  result: NestingResult | null;
  active_sheet_index?: number;
}

export interface NestedDxfExportResult {
  unit: "mm";
  dxf_version: string;
  sheet_count: number;
  primary_path: string;
  output_files: string[];
  total_raw_vertex_count: number;
  total_decimated_vertex_count: number;
  total_support_block_count?: number;
  total_no_pressure_zone_count?: number;
  max_chord_error_mm: number;
  material_unfinalized: boolean;
}

export interface JobSheetPdfResult {
  file_path: string;
  unit: "mm";
  page_count: number;
  page_width_mm: number;
  page_height_mm: number;
  file_size_bytes: number;
  task_code: string;
  project_name: string;
  qr_content: string;
  qr_module_count: number;
  has_sample_photo: boolean;
  has_orientation_record?: boolean;
  has_orientation_photo?: boolean;
  support_block_count?: number;
  no_pressure_zone_count?: number;
  no_pressure_effective_layer_count?: number;
  no_pressure_effective_layer_codes?: string[];
  no_pressure_zones_summary?: string[];
  equipment_name: string;
  material_name: string;
  material_unfinalized: boolean;
  layer_count: number;
  sheet_count: number;
  has_box_design?: boolean;
  warnings: ProcessWarning[];
  generated_at: string;
}

export type BoxTypeCode = "clamshell_case" | "wooden_crate" | "skid_wooden_crate" | "over_limit";
export type LabelOrientation = "this_way_up" | "keep_flat" | "no_invert";
export type LabelLayoutMode = "a4_grid" | "thermal_single";
export type LabelA4Preset = "a4_2x4" | "a4_2x3" | "a4_2x5";

export interface BoxFormulaItem {
  key: string;
  label: string;
  expression: string;
  result_mm: number;
}

export interface BoxCalculationResult {
  unit: "mm";
  standard: string;
  liner_source: string;
  inputs: {
    liner_length_mm: number;
    liner_width_mm: number;
    liner_height_mm: number;
    side_buffer_mm: number;
    vertical_buffer_mm: number;
    uniform_buffer: boolean;
    wall_thickness_mm: number;
    lid_height_ratio: number;
    lid_height_pct: number;
  };
  inner_mm: {
    length_mm: number;
    width_mm: number;
    height_mm: number;
  };
  outer_mm: {
    length_mm: number;
    width_mm: number;
    height_mm: number;
  };
  lid_split_mm: {
    lid_height_ratio: number;
    lid_height_pct: number;
    lid_outer_height_mm: number;
    base_outer_height_mm: number;
    lid_inner_height_mm: number;
    base_inner_height_mm: number;
  };
  weight_g: number | null;
  weight_kg: number | null;
  tier_code: string;
  tier_range_label: string;
  recommended_box_type: BoxTypeCode;
  recommended_box_label: string;
  selected_box_type: BoxTypeCode;
  selected_box_label: string;
  over_limit: boolean;
  warnings: ProcessWarning[];
  formulas: BoxFormulaItem[];
}

export interface SaveTaskBoxDesignInput {
  task_id: number;
  liner_length_mm: number;
  liner_width_mm: number;
  liner_height_mm: number;
  side_buffer_mm: number;
  vertical_buffer_mm: number | null;
  wall_thickness_mm: number;
  lid_height_ratio: number;
  selected_box_type: BoxTypeCode | null;
  liner_source: string;
  label_orientation: LabelOrientation;
  label_fragile: boolean;
  actor: string;
}

export interface LabelsPdfResult {
  file_path: string;
  unit: "mm";
  layout_mode: LabelLayoutMode;
  a4_preset: LabelA4Preset | null;
  page_width_mm: number;
  page_height_mm: number;
  label_width_mm: number;
  label_height_mm: number;
  page_count: number;
  task_count: number;
  copies_per_task: number;
  label_count: number;
  file_size_bytes: number;
  max_overflow_mm: number;
  overflow_detected: boolean;
  qr_payloads: string[];
  embedded_fonts: string[];
  generated_at: string;
}

export interface OutsourcePackageResult {
  file_path: string;
  unit: "mm";
  file_size_bytes: number;
  task_code: string;
  project_name: string;
  exported_at: string;
  material_name: string;
  material_unfinalized: boolean;
  equipment_name: string;
  dxf_files: string[];
  pdf_file: string;
  pdf_page_count: number;
  bom_files: string[];
  archive_entries: string[];
  warnings: ProcessWarning[];
}

export interface MaterialProfile {
  id: number;
  name: string;
  material_type: MaterialType;
  grade: string;
  supplier: string;
  density_kg_m3: number | null;
  thickness_specs_mm: number[];
  ph_value: number | null;
  test_report_no: string;
  test_report_valid_until: string;
  status: MaterialStatus;
  unit_price_cny_m2: number | null;
  created_at: string;
  updated_at: string;
}

export interface MaterialInput {
  name: string;
  material_type: MaterialType;
  grade: string;
  supplier: string;
  density_kg_m3: number | null;
  thickness_specs_mm: number[];
  ph_value: number | null;
  test_report_no: string;
  test_report_valid_until: string;
  status: MaterialStatus;
  unit_price_cny_m2: number | null;
}

export type LayerScaleSource = "auto_profile" | "manual" | "default" | "scan_slice";
export type SupportBlockShape = "rect" | "circle" | "polygon";
export type NoPressureZoneShape = "rect" | "polygon";
export type NoPressureZoneLayerScope = "all" | "specific";

export interface NoPressureZoneMm {
  id: string;
  name: string;
  notes?: string;
  shape: NoPressureZoneShape;
  clearance_mm: number;
  layer_scope: NoPressureZoneLayerScope;
  layer_indices: number[];
  min_x_mm?: number;
  min_y_mm?: number;
  max_x_mm?: number;
  max_y_mm?: number;
  width_mm?: number;
  height_mm?: number;
  center_x_mm?: number;
  center_y_mm?: number;
  points_mm: [number, number][];
  effective_layer_indices?: number[];
  effective_layer_codes?: string[];
}

export interface NoPressureZoneAppliedRecord {
  zone_id: string;
  zone_name: string;
  shape: NoPressureZoneShape;
  clearance_mm: number;
  notes?: string;
  status: "applied" | "already_clear" | "missed_disjoint" | "failed_coverage" | string;
  covered: boolean;
  area_delta_mm2: number;
  points_mm: [number, number][];
  expanded_points_mm?: [number, number][];
}

export interface NoPressureZoneAvoidanceSummary {
  zone_count: number;
  effective_layer_indices: number[];
  effective_layer_codes: string[];
  avoided_layer_indices: number[];
  avoided_layer_codes: string[];
  missed_entries: Array<{
    layer_index: number;
    layer_code: string;
    zone_id: string;
    zone_name: string;
    status: string;
  }>;
  all_effective_avoided: boolean;
}
export type ThreeViewKind = "top" | "front" | "side";
export type CaptureViewTab = "top" | "front" | "side" | "preview3d" | "scan";
export type SideViewKind = "front" | "side";
export type SideCalibrationReference = "vertical_board" | "steel_ruler";

export interface SupportBlockMm {
  id: string;
  label: string;
  shape: SupportBlockShape;
  assembly_order: number;
  center_x_mm: number;
  center_y_mm: number;
  width_mm: number;
  height_mm: number;
  radius_mm?: number | null;
  points_mm?: [number, number][] | null;
  notes?: string;
}

export interface ProfileWidthSample {
  height_ratio: number;
  z_mm: number;
  width_mm: number;
  scale_ratio: number;
  x_left_mm: number;
  x_right_mm: number;
  y_img_mm: number;
}

export interface ProfileLayerScale {
  layer_index: number;
  layer_code: string;
  z_start_mm: number;
  z_end_mm: number;
  height_ratio_start: number;
  height_ratio_end: number;
  front_width_mm: number | null;
  side_width_mm: number | null;
  scale_x_ratio: number;
  scale_y_ratio: number;
  scale_ratio: number;
  scale_source: LayerScaleSource;
}

export interface HeightProfileResult {
  success: boolean;
  fallback_to_manual: boolean;
  failure_reason: string | null;
  unit: "mm";
  mode: "dual_view" | "front_only" | "side_only" | null;
  artifact_height_mm: number;
  sheet_thickness_mm: number;
  layer_count: number;
  front_height_mm: number | null;
  front_max_width_mm: number | null;
  side_height_mm: number | null;
  side_max_width_mm: number | null;
  measured_height_mm: number | null;
  warnings: string[];
  front_profile_samples: ProfileWidthSample[];
  side_profile_samples: ProfileWidthSample[];
  layer_scales: ProfileLayerScale[];
}

export interface SideViewStateStored {
  p1_px: [number, number] | null;
  p2_px: [number, number] | null;
  calibration_length_mm: number;
  px_per_mm: number | null;
  calibration_reference: SideCalibrationReference;
  threshold_value: number;
  foreground_mode: ForegroundMode;
  tolerance_mm: number;
  contour_result: ContourExtractionResult | null;
  manual_control_points_mm: [number, number][] | null;
  edit_nodes_mode: boolean;
}

export interface StoredThreeViewData {
  front: SideViewStateStored;
  side: SideViewStateStored;
  profile_result: HeightProfileResult | null;
  profile_error: string | null;
  use_profile_for_layers: boolean;
}

export interface VisualHullProgressEvent {
  percent: number;
  stage: string;
}

export interface VisualHullMeshPayload {
  vertex_count: number;
  triangle_count: number;
  vertices_f32_b64: string;
  indices_u32_b64: string;
}

export interface VisualHullModelBboxMm {
  min_x_mm: number;
  max_x_mm: number;
  min_y_mm: number;
  max_y_mm: number;
  min_z_mm: number;
  max_z_mm: number;
  length_x_mm: number;
  width_y_mm: number;
  height_z_mm: number;
}

export interface VisualHullMeasuredViewsMm {
  top_width_x_mm: number;
  top_depth_y_mm: number;
  front_width_x_mm: number;
  front_height_z_mm: number;
  side_width_y_mm: number;
  side_height_z_mm: number;
  reference_x_mm: number;
  reference_y_mm: number;
  reference_z_mm: number;
}

export interface VisualHullBboxDeviationMm {
  dx_mm: number;
  dy_mm: number;
  dz_mm: number;
  abs_dx_mm: number;
  abs_dy_mm: number;
  abs_dz_mm: number;
  max_abs_deviation_mm: number;
  threshold_mm: number;
  within_threshold: boolean;
  top_vs_front_x_diff_mm: number;
  top_vs_side_y_diff_mm: number;
  front_vs_side_z_diff_mm: number;
}

export interface VisualHullLayerValidationItem {
  layer_index: number;
  layer_code: string;
  z_start_mm: number;
  z_end_mm: number;
  offset_mm: number;
  has_hull_section: boolean;
  hull_width_mm: number;
  hull_depth_mm: number;
  expected_design_width_mm: number;
  expected_design_depth_mm: number;
  design_width_mm: number;
  design_depth_mm: number;
  width_diff_mm: number | null;
  depth_diff_mm: number | null;
  max_deviation_mm: number | null;
  mean_deviation_mm: number | null;
  exceeds_threshold: boolean;
  warning_message: string | null;
  hull_section_centered_mm: [number, number][];
  hull_section_offset_centered_mm: [number, number][];
  design_centered_mm: [number, number][];
}

export interface VisualHull3DResult {
  unit: "mm";
  is_approximate: boolean;
  measurement_grade: boolean;
  cutting_reference_allowed: boolean;
  disclaimer: string;
  requested_voxel_size_mm: number;
  voxel_size_mm: number;
  grid_dims: [number, number, number];
  occupied_voxel_count: number;
  approx_volume_mm3: number;
  approx_volume_cm3: number;
  origin_top_mm: {
    cx_mm: number;
    cy_mm: number;
  };
  mesh: VisualHullMeshPayload;
  model_bbox_mm: VisualHullModelBboxMm;
  measured_views_mm: VisualHullMeasuredViewsMm;
  bbox_deviation_mm: VisualHullBboxDeviationMm;
  layer_validation: {
    threshold_mm: number;
    layer_count: number;
    warning_count: number;
    layers: VisualHullLayerValidationItem[];
  };
  warnings: string[];
}

export interface VisualHullStlExportResult {
  output_path: string;
  filename: string;
  triangle_count: number;
  vertex_count: number;
  file_size_bytes: number;
  unit: "mm";
  is_approximate: boolean;
  measurement_grade: boolean;
  disclaimer: string;
  bbox_mm: {
    length_x_mm: number;
    width_y_mm: number;
    height_z_mm: number;
  };
}

export interface LayerOverrideInput {
  layer_index: number;
  scale_ratio: number;
  scale_x_ratio?: number;
  scale_y_ratio?: number;
  scale_source?: LayerScaleSource;
  offset_mm: number;
  support_blocks?: SupportBlockMm[];
}

export interface LayerSliceMm {
  layer_index: number;
  layer_code: string;
  z_start_mm: number;
  z_end_mm: number;
  thickness_mm: number;
  scale_ratio: number;
  scale_x_ratio?: number;
  scale_y_ratio?: number;
  scale_source?: LayerScaleSource;
  offset_mm: number;
  bbox_mm: BoundingBoxMm;
  area_mm2: number;
  perimeter_mm: number;
  raw_vertex_count: number;
  polyline_mm: [number, number][];
  bezier_segments_mm: BezierSegmentMm[];
  support_blocks?: SupportBlockMm[];
  no_pressure_zones_applied?: NoPressureZoneAppliedRecord[];
  has_no_pressure_avoidance?: boolean;
  /** Raw scan-model cross-section outline (before outward gap offset), mm. */
  section_polyline_mm?: [number, number][] | null;
  section_bbox_mm?: BoundingBoxMm | null;
  section_bezier_segments_mm?: BezierSegmentMm[] | null;
  slice_sample_count?: number;
  is_empty_fallback?: boolean;
  fallback_from_layer_index?: number | null;
  fallback_from_layer_code?: string | null;
  is_multi_component?: boolean;
  component_count?: number;
  major_component_count?: number;
  dropped_minor_component_count?: number;
  merge_strategy?: "convex_hull" | "none" | string;
  warning?: string | null;
}

export interface LayerPlanResult {
  unit: "mm";
  artifact_height_mm: number;
  sheet_thickness_mm: number;
  layer_count: number;
  total_liner_height_mm: number;
  height_excess_mm: number;
  default_offset_mm: number;
  tolerance_mm: number;
  profile_applied?: boolean;
  profile_mode?: "dual_view" | "front_only" | "side_only" | null;
  profile_fallback_reason?: string | null;
  no_pressure_zones?: NoPressureZoneMm[];
  no_pressure_zone_avoidance?: NoPressureZoneAvoidanceSummary | null;
  layers: LayerSliceMm[];
  /** Present when layers were sliced from a posed 3D scan mesh. */
  slice_source?: "scan_slice" | null;
  model_filename?: string | null;
  model_bbox_mm?: {
    min_x_mm: number;
    min_y_mm: number;
    min_z_mm: number;
    max_x_mm: number;
    max_y_mm: number;
    max_z_mm: number;
    length_x_mm: number;
    width_y_mm: number;
    height_z_mm: number;
  } | null;
  pose_rotation_deg?: number[] | null;
  pose_applied?: boolean;
  cavity_policy?: string | null;
  empty_fallback_layers?: number[];
  empty_fallback_warning?: boolean;
  multi_component_layers?: number[];
  multi_component_warning?: boolean;
  minor_component_layers?: number[];
  dropped_minor_component_total?: number;
  policy_notes?: string[];
  diagnostic_notes?: string[];
  warnings?: string[];
}

export interface StoredLayerDesign {
  artifact_height_mm: number;
  material_id: number | null;
  sheet_thickness_mm: number;
  export_mode: LayerExportMode;
  plan: LayerPlanResult | null;
  selected_layer_index?: number | null;
  show_layer_preview?: boolean;
  no_pressure_zones?: NoPressureZoneMm[];
}

export interface LayeredDxfLayerSummary {
  layer_index: number;
  layer_code: string;
  cut_layer: string;
  mark_layer: string;
  dim_layer: string;
  support_layer?: string | null;
  support_block_count?: number;
  no_pressure_zone_layer?: string | null;
  no_pressure_zone_count?: number;
  file_path: string;
  z_start_mm: number;
  z_end_mm: number;
  thickness_mm: number;
  scale_ratio: number;
  offset_mm: number;
  bbox_mm: BoundingBoxMm;
  area_mm2: number;
  perimeter_mm: number;
  raw_vertex_count: number;
  decimated_vertex_count: number;
  max_chord_error_mm: number;
  bbox_error_mm: number;
  is_closed: boolean;
}

export interface LayeredDxfExportResult {
  export_mode: LayerExportMode;
  unit: "mm";
  dxf_version: string;
  primary_path: string;
  output_files: string[];
  dxf_layers?: string[];
  project_name: string;
  task_code: string;
  exported_at: string;
  artifact_height_mm: number;
  sheet_thickness_mm: number;
  layer_count: number;
  material_name: string;
  material_status: string;
  material_unfinalized: boolean;
  chord_tolerance_mm: number;
  total_raw_vertex_count: number;
  total_decimated_vertex_count: number;
  total_support_block_count?: number;
  total_no_pressure_zone_count?: number;
  max_chord_error_mm: number;
  max_bbox_error_mm: number;
  layers: LayeredDxfLayerSummary[];
}

export interface DetectedArucoMarker {
  id: number;
  corner_label: string;
  center_px: [number, number];
  corners_px: [number, number][];
}

export interface PhotoQualityIssue {
  code: "blur" | "glare" | "missing_markers";
  label: string;
  message: string;
}

export interface MarkerGuidance {
  marker_id: number;
  corner_label: string;
  corner_code: string;
  message: string;
}

export interface PhotoQualityReport {
  passed: boolean;
  blur: {
    passed: boolean;
    laplacian_var: number;
    threshold: number;
    eval_max_dim_px?: number;
  };
  glare: {
    passed: boolean;
    overexposed_ratio: number;
    threshold: number;
    luma_threshold: number;
  };
  markers: {
    passed: boolean;
    detected_count: number;
    required_count: number;
    detected_ids: number[];
    missing_ids: number[];
    guidance?: MarkerGuidance[];
  };
  retake_tips?: string[];
  issues: PhotoQualityIssue[];
}

export interface MarkerScaleCheck {
  expected_marker_size_mm: number;
  observed_marker_size_mm: number;
  deviation_pct: number;
  warning: boolean;
  message: string | null;
}

export interface StoredCalibrationParams {
  success?: boolean;
  failure_reason?: string | null;
  calibration_mode?: CalibrationMode | null;
  calibration_mode_label?: string | null;
  aruco_dict?: string | null;
  board_preset?: BoardPreset | null;
  marker_size_mm?: number | null;
  preset_id?: number | null;
  preset_name?: string | null;
  mat_spec?: string | null;
  marker_center_dx_mm?: number | null;
  marker_center_dy_mm?: number | null;
  detected_marker_ids?: number[];
  missing_marker_ids?: number[];
  detected_markers?: DetectedArucoMarker[];
  quality?: PhotoQualityReport | null;
  shooting_guidance?: {
    has_issues?: boolean;
    missing_markers?: MarkerGuidance[];
    retake_tips?: string[];
  } | null;
  scale_check?: MarkerScaleCheck | null;
  homography_matrix?: number[][] | null;
  reprojection_error_px?: number | null;
  auto_px_per_mm?: number | null;
  height_comp_enabled?: boolean;
  shooting_distance_mm?: number | null;
}

export interface CalibrationPreset {
  id: number;
  name: string;
  mat_spec: string;
  marker_size_mm: number;
  marker_center_dx_mm: number;
  marker_center_dy_mm: number;
  notes: string;
  is_builtin: boolean;
  created_at: string;
  updated_at: string;
}

export interface CalibrationPresetInput {
  name: string;
  mat_spec: string;
  marker_size_mm: number;
  marker_center_dx_mm: number;
  marker_center_dy_mm: number;
  notes: string;
}

export interface HeightCompensationReport {
  enabled: boolean;
  unit: "mm";
  artifact_height_mm: number;
  shooting_distance_mm: number;
  compensation_factor: number;
  perspective_magnification: number;
  size_reduction_pct: number;
  distance_height_ratio: number | null;
  min_recommended_ratio: number;
  recommended_min_distance_mm: number;
  ratio_warning: boolean;
  warning_message: string | null;
  base_px_per_mm: number | null;
  effective_px_per_mm: number | null;
  raw_bbox_mm: { width_mm: number; height_mm: number } | null;
  compensated_bbox_mm: { width_mm: number; height_mm: number } | null;
  delta_width_mm: number | null;
  delta_height_mm: number | null;
  formula_expression: string;
  formula_explanation: string;
}

export interface AutoCalibrationResult {
  success: boolean;
  failure_reason: string | null;
  unit: "mm";
  aruco_dict: string;
  board_preset: BoardPreset;
  marker_center_dx_mm: number;
  marker_center_dy_mm: number;
  detected_marker_ids: number[];
  missing_marker_ids: number[];
  detected_markers: DetectedArucoMarker[];
  quality: PhotoQualityReport;
  rectified_image_path: string | null;
  rectified_width_px: number | null;
  rectified_height_px: number | null;
  px_per_mm: number | null;
  mm_per_px: number | null;
  homography_matrix: number[][] | null;
  reprojection_error_px: number | null;
  inspect: ImageInspectResult | null;
}

export interface AutoCalibrateResponse {
  project: CaptureProject;
  calibration: AutoCalibrationResult;
}

export interface CalibrationBoardPdfResult {
  file_path: string;
  unit: "mm";
  file_size_bytes: number;
  paper_size: "A4" | "A3";
  page_width_mm: number;
  page_height_mm: number;
  marker_size_mm: number;
  marker_center_dx_mm: number;
  marker_center_dy_mm: number;
  verification_ruler_mm: number;
  crosshair_arm_mm: number;
  aruco_dict: string;
  marker_ids: number[];
}

export interface CaptureProject {
  id: number;
  name: string;
  photo_path: string | null;
  photo_filename: string | null;
  photo_width_px: number | null;
  photo_height_px: number | null;
  calibration_p1_x_px: number | null;
  calibration_p1_y_px: number | null;
  calibration_p2_x_px: number | null;
  calibration_p2_y_px: number | null;
  calibration_length_mm: number | null;
  px_per_mm: number | null;
  threshold_value: number;
  foreground_mode: ForegroundMode;
  offset_mm: number;
  tolerance_mm: number;
  contour_result_json: string | null;
  manual_control_points_json: string | null;
  show_base_contour: boolean;
  show_offset_contour: boolean;
  show_bbox: boolean;
  edit_nodes_mode: boolean;
  calibration_mode: CalibrationMode;
  board_preset: BoardPreset;
  marker_center_dx_mm: number;
  marker_center_dy_mm: number;
  rectified_photo_path: string | null;
  rectified_width_px: number | null;
  rectified_height_px: number | null;
  calibration_params_json: string | null;
  layer_design_json: string | null;
  nesting_design_json: string | null;
  front_photo_path: string | null;
  front_photo_filename: string | null;
  front_photo_width_px: number | null;
  front_photo_height_px: number | null;
  side_photo_path: string | null;
  side_photo_filename: string | null;
  side_photo_width_px: number | null;
  side_photo_height_px: number | null;
  three_view_json: string | null;
  created_at: string;
  updated_at: string;
}

export interface SaveCaptureProjectInput {
  id: number;
  name: string;
  calibration_p1_x_px: number | null;
  calibration_p1_y_px: number | null;
  calibration_p2_x_px: number | null;
  calibration_p2_y_px: number | null;
  calibration_length_mm: number | null;
  px_per_mm: number | null;
  threshold_value: number;
  foreground_mode: ForegroundMode;
  offset_mm: number;
  tolerance_mm: number;
  contour_result_json: string | null;
  manual_control_points_json: string | null;
  show_base_contour: boolean;
  show_offset_contour: boolean;
  show_bbox: boolean;
  edit_nodes_mode: boolean;
  calibration_mode: CalibrationMode;
  board_preset: BoardPreset;
  marker_center_dx_mm: number;
  marker_center_dy_mm: number;
  calibration_params_json: string | null;
  layer_design_json: string | null;
  nesting_design_json: string | null;
  three_view_json?: string | null;
}

export interface ImageInspectResult {
  width_px: number;
  height_px: number;
  suggested_threshold: number;
  suggested_foreground_mode: "dark" | "light";
}

export interface ImportPhotoResponse {
  project: CaptureProject;
  inspect: ImageInspectResult;
}

export interface ScaleCalibrationResult {
  pixel_distance_px: number;
  actual_length_mm: number;
  px_per_mm: number;
  mm_per_px: number;
}

export interface BoundingBoxMm {
  min_x_mm: number;
  min_y_mm: number;
  max_x_mm: number;
  max_y_mm: number;
  width_mm: number;
  height_mm: number;
}

export interface OrientedBoundingBoxMm {
  length_mm: number;
  width_mm: number;
  angle_deg: number;
  corners_mm: [number, number][];
}

export type BezierSegmentMm = [
  [number, number],
  [number, number],
  [number, number],
  [number, number],
];

export interface FittedContourMm {
  raw_point_count: number;
  simplified_point_count: number;
  max_error_mm: number;
  area_mm2: number;
  perimeter_mm: number;
  bbox_mm: BoundingBoxMm;
  obb_mm: OrientedBoundingBoxMm;
  polyline_mm: [number, number][];
  control_points_mm: [number, number][];
  bezier_segments_mm: BezierSegmentMm[];
}

export interface ContourExtractionResult {
  unit: "mm";
  image_width_px: number;
  image_height_px: number;
  compute_width_px?: number;
  compute_height_px?: number;
  is_preview?: boolean;
  is_manual_edited?: boolean;
  image_width_mm: number;
  image_height_mm: number;
  base_px_per_mm?: number;
  px_per_mm: number;
  height_compensation?: HeightCompensationReport | null;
  threshold: number;
  foreground_mode: ForegroundMode;
  resolved_foreground_mode: "dark" | "light";
  candidate_contour_count: number;
  offset_mm: number;
  tolerance_mm: number;
  base_contour: FittedContourMm;
  offset_contour: FittedContourMm | null;
}

export interface DxfExportResult {
  file_path: string;
  unit: "mm";
  dxf_version: string;
  layers: string[];
  project_name: string;
  task_code: string;
  exported_at: string;
  offset_mm: number;
  tolerance_mm: number;
  chord_tolerance_mm: number;
  raw_vertex_count: number;
  decimated_vertex_count: number;
  vertex_count: number;
  max_chord_error_mm: number;
  bbox_error_mm: number;
  material_name: string | null;
  material_status: string | null;
  material_unfinalized: boolean;
  layer_code: string | null;
  is_closed: boolean;
  bbox_mm: BoundingBoxMm;
  center_mm: [number, number];
  area_mm2: number;
  perimeter_mm: number;
}

export async function fetchSidecarVersion(): Promise<SidecarVersionInfo> {
  return invoke<SidecarVersionInfo>("get_sidecar_version");
}

export async function fetchDatabaseStatus(): Promise<DatabaseStatus> {
  return invoke<DatabaseStatus>("get_db_status");
}

export async function listCaptureProjects(): Promise<CaptureProject[]> {
  return invoke<CaptureProject[]>("list_capture_projects");
}

export async function createCaptureProject(name: string): Promise<CaptureProject> {
  return invoke<CaptureProject>("create_capture_project", { name });
}

export async function saveCaptureProject(
  input: SaveCaptureProjectInput
): Promise<CaptureProject> {
  return invoke<CaptureProject>("save_capture_project", { input });
}

export async function deleteCaptureProject(projectId: number): Promise<void> {
  return invoke<void>("delete_capture_project", { projectId });
}

export async function importCapturePhoto(
  projectId: number,
  file: File
): Promise<ImportPhotoResponse> {
  const bytes = await file.arrayBuffer();
  return invoke<ImportPhotoResponse>("import_capture_photo", bytes, {
    headers: {
      "x-project-id": String(projectId),
      "x-photo-filename": encodeURIComponent(file.name),
    },
  });
}

export async function importCaptureViewPhoto(
  projectId: number,
  viewKind: SideViewKind,
  file: File
): Promise<ImportPhotoResponse> {
  const bytes = await file.arrayBuffer();
  return invoke<ImportPhotoResponse>("import_capture_view_photo", bytes, {
    headers: {
      "x-project-id": String(projectId),
      "x-view-kind": viewKind,
      "x-photo-filename": encodeURIComponent(file.name),
    },
  });
}

export async function readCaptureViewPhotoObjectUrl(
  projectId: number,
  viewKind: SideViewKind,
  filename?: string | null
): Promise<string> {
  const buffer = await invoke<ArrayBuffer>("read_capture_view_photo_bytes", {
    projectId,
    viewKind,
  });
  const lower = (filename ?? "").toLowerCase();
  const mime =
    lower.endsWith(".jpg") || lower.endsWith(".jpeg") ? "image/jpeg" : "image/png";
  const blob = new Blob([buffer], { type: mime });
  return URL.createObjectURL(blob);
}

export async function clearCaptureViewPhoto(
  projectId: number,
  viewKind: SideViewKind
): Promise<CaptureProject> {
  return invoke<CaptureProject>("clear_capture_view_photo", {
    projectId,
    viewKind,
  });
}

export async function extractViewContour(params: {
  projectId: number;
  viewKind: SideViewKind;
  pxPerMm: number;
  threshold: number;
  foregroundMode: ForegroundMode;
  toleranceMm: number;
  previewMaxDim?: number | null;
}): Promise<ContourExtractionResult> {
  return invoke<ContourExtractionResult>("extract_view_contour", {
    projectId: params.projectId,
    viewKind: params.viewKind,
    pxPerMm: params.pxPerMm,
    threshold: params.threshold,
    foregroundMode: params.foregroundMode,
    toleranceMm: params.toleranceMm,
    previewMaxDim: params.previewMaxDim ?? null,
  });
}

export async function extractHeightProfile(params: {
  artifactHeightMm: number;
  sheetThicknessMm: number;
  frontPolylineMm?: [number, number][] | null;
  sidePolylineMm?: [number, number][] | null;
  topBboxMm?: BoundingBoxMm | null;
}): Promise<HeightProfileResult> {
  return invoke<HeightProfileResult>("extract_height_profile", {
    artifactHeightMm: params.artifactHeightMm,
    sheetThicknessMm: params.sheetThicknessMm,
    frontPolylineMm: params.frontPolylineMm ?? null,
    sidePolylineMm: params.sidePolylineMm ?? null,
    topBboxMm: params.topBboxMm ?? null,
  });
}

export async function listenVisualHullProgress(
  handler: (progress: VisualHullProgressEvent) => void
): Promise<UnlistenFn> {
  if (
    typeof window === "undefined" ||
    !(window as unknown as { __TAURI_EVENT_PLUGIN_INTERNALS__?: unknown })
      .__TAURI_EVENT_PLUGIN_INTERNALS__
  ) {
    return () => {};
  }
  try {
    const rawUnlisten = await listen<VisualHullProgressEvent>("visual-hull-progress", (event) => {
      if (event.payload && typeof event.payload.percent === "number") {
        handler(event.payload);
      }
    });
    return () => {
      try {
        rawUnlisten();
      } catch {
        // ignore cleanup errors outside Tauri runtime
      }
    };
  } catch {
    return () => {};
  }
}

export async function generateVisualHull3D(params: {
  topPolylineMm: [number, number][] | null;
  frontPolylineMm: [number, number][] | null;
  sidePolylineMm: [number, number][] | null;
  voxelSizeMm: number;
  topPxPerMm: number | null;
  frontPxPerMm: number | null;
  sidePxPerMm: number | null;
  topCalibrated: boolean;
  frontCalibrated: boolean;
  sideCalibrated: boolean;
  layerPlan: LayerPlanResult | null;
}): Promise<VisualHull3DResult> {
  return invoke<VisualHull3DResult>("generate_visual_hull_3d", {
    payload: {
      top_polyline_mm: params.topPolylineMm,
      front_polyline_mm: params.frontPolylineMm,
      side_polyline_mm: params.sidePolylineMm,
      voxel_size_mm: params.voxelSizeMm,
      top_px_per_mm: params.topPxPerMm,
      front_px_per_mm: params.frontPxPerMm,
      side_px_per_mm: params.sidePxPerMm,
      top_calibrated: params.topCalibrated,
      front_calibrated: params.frontCalibrated,
      side_calibrated: params.sideCalibrated,
      layer_plan: params.layerPlan,
    },
  });
}

export async function pickStlSavePath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_stl_save_path", { defaultFilename });
}

export async function exportVisualHullStl(params: {
  outputPath: string;
  verticesF32B64: string;
  indicesU32B64: string;
  projectName?: string;
  taskCode?: string;
}): Promise<VisualHullStlExportResult> {
  return invoke<VisualHullStlExportResult>("export_visual_hull_stl", {
    payload: {
      output_path: params.outputPath,
      vertices_f32_b64: params.verticesF32B64,
      indices_u32_b64: params.indicesU32B64,
      project_name: params.projectName ?? "",
      task_code: params.taskCode ?? "",
    },
  });
}

export async function readCapturePhotoObjectUrl(
  projectId: number,
  filename?: string | null,
  useRectified?: boolean
): Promise<string> {
  const buffer = await invoke<ArrayBuffer>("read_capture_photo_bytes", {
    projectId,
    useRectified: useRectified ?? null,
  });
  const lower = (filename ?? "").toLowerCase();
  const mime =
    !useRectified && (lower.endsWith(".jpg") || lower.endsWith(".jpeg"))
      ? "image/jpeg"
      : "image/png";
  const blob = new Blob([buffer], { type: mime });
  return URL.createObjectURL(blob);
}

export async function inspectCapturePhoto(
  projectId: number,
  useRectified?: boolean
): Promise<ImageInspectResult> {
  return invoke<ImageInspectResult>("inspect_capture_photo", {
    projectId,
    useRectified: useRectified ?? null,
  });
}

export async function calibrateCaptureScale(
  point1Px: [number, number],
  point2Px: [number, number],
  actualLengthMm: number
): Promise<ScaleCalibrationResult> {
  return invoke<ScaleCalibrationResult>("calibrate_capture_scale", {
    point1Px,
    point2Px,
    actualLengthMm,
  });
}

export async function pickCalibrationBoardPdfPath(
  defaultFilename: string
): Promise<string | null> {
  return invoke<string | null>("pick_calibration_board_pdf_path", { defaultFilename });
}

export async function generateCalibrationBoardPdf(
  outputPath: string,
  paperSize: "A4" | "A3"
): Promise<CalibrationBoardPdfResult> {
  return invoke<CalibrationBoardPdfResult>("generate_calibration_board_pdf", {
    outputPath,
    paperSize,
  });
}

export interface MarkerPadsPdfResult {
  file_path: string;
  unit: "mm";
  file_size_bytes: number;
  embedded_fonts: string[];
  marker_size_mm: number;
  spec_label: string;
  page_count: number;
  page_width_mm: number;
  page_height_mm: number;
  verification_ruler_mm: number;
  aruco_dict: string;
  marker_ids: number[];
}

export async function generateMarkerPadsPdf(
  outputPath: string,
  markerSizeMm: number
): Promise<MarkerPadsPdfResult> {
  return invoke<MarkerPadsPdfResult>("generate_marker_pads_pdf", {
    outputPath,
    markerSizeMm,
  });
}

export async function listCalibrationPresets(): Promise<CalibrationPreset[]> {
  return invoke<CalibrationPreset[]>("list_calibration_presets");
}

export async function createCalibrationPreset(
  input: CalibrationPresetInput
): Promise<CalibrationPreset> {
  return invoke<CalibrationPreset>("create_calibration_preset", { input });
}

export async function updateCalibrationPreset(
  id: number,
  input: CalibrationPresetInput
): Promise<CalibrationPreset> {
  return invoke<CalibrationPreset>("update_calibration_preset", { id, input });
}

export async function deleteCalibrationPreset(id: number): Promise<void> {
  return invoke<void>("delete_calibration_preset", { id });
}

export async function autoCalibrateCapturePhoto(params: {
  projectId: number;
  boardPreset: BoardPreset;
  markerCenterDxMm: number;
  markerCenterDyMm: number;
  calibrationMode?: CalibrationMode;
  markerSizeMm?: number | null;
  presetName?: string | null;
  matSpec?: string | null;
}): Promise<AutoCalibrateResponse> {
  return invoke<AutoCalibrateResponse>("auto_calibrate_capture_photo", {
    projectId: params.projectId,
    boardPreset: params.boardPreset,
    markerCenterDxMm: params.markerCenterDxMm,
    markerCenterDyMm: params.markerCenterDyMm,
    calibrationMode: params.calibrationMode ?? "auto",
    markerSizeMm: params.markerSizeMm ?? null,
    presetName: params.presetName ?? null,
    matSpec: params.matSpec ?? null,
  });
}

export async function extractCaptureContour(params: {
  projectId: number;
  pxPerMm: number;
  threshold: number;
  foregroundMode: ForegroundMode;
  offsetMm: number;
  toleranceMm: number;
  previewMaxDim?: number | null;
  useRectified?: boolean | null;
  heightCompensationEnabled?: boolean;
  artifactHeightMm?: number | null;
  shootingDistanceMm?: number | null;
}): Promise<ContourExtractionResult> {
  return invoke<ContourExtractionResult>("extract_capture_contour", {
    projectId: params.projectId,
    pxPerMm: params.pxPerMm,
    threshold: params.threshold,
    foregroundMode: params.foregroundMode,
    offsetMm: params.offsetMm,
    toleranceMm: params.toleranceMm,
    previewMaxDim: params.previewMaxDim ?? null,
    useRectified: params.useRectified ?? null,
    heightCompensationEnabled: params.heightCompensationEnabled ?? false,
    artifactHeightMm: params.artifactHeightMm ?? null,
    shootingDistanceMm: params.shootingDistanceMm ?? null,
  });
}

export async function refitCaptureManualContour(params: {
  controlPointsMm: [number, number][];
  pxPerMm: number;
  imageWidthPx: number;
  imageHeightPx: number;
  threshold: number;
  foregroundMode: ForegroundMode;
  resolvedForegroundMode: "dark" | "light";
  offsetMm: number;
  toleranceMm: number;
  heightCompensationEnabled?: boolean;
  artifactHeightMm?: number | null;
  shootingDistanceMm?: number | null;
}): Promise<ContourExtractionResult> {
  return invoke<ContourExtractionResult>("refit_capture_manual_contour", {
    ...params,
    heightCompensationEnabled: params.heightCompensationEnabled ?? false,
    artifactHeightMm: params.artifactHeightMm ?? null,
    shootingDistanceMm: params.shootingDistanceMm ?? null,
  });
}

export async function pickDxfSavePath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_dxf_save_path", { defaultFilename });
}

export async function pickDxfExportDirectory(): Promise<string | null> {
  return invoke<string | null>("pick_dxf_export_directory");
}

export async function exportCaptureDxf(params: {
  outputPath: string;
  polylineMm: [number, number][];
  projectName: string;
  taskCode: string;
  offsetMm: number;
  toleranceMm: number;
  chordToleranceMm?: number | null;
  materialName?: string | null;
  materialStatus?: string | null;
}): Promise<DxfExportResult> {
  return invoke<DxfExportResult>("export_capture_dxf", {
    outputPath: params.outputPath,
    polylineMm: params.polylineMm,
    projectName: params.projectName,
    taskCode: params.taskCode,
    offsetMm: params.offsetMm,
    toleranceMm: params.toleranceMm,
    chordToleranceMm: params.chordToleranceMm ?? null,
    materialName: params.materialName ?? null,
    materialStatus: params.materialStatus ?? null,
  });
}

export async function listMaterials(): Promise<MaterialProfile[]> {
  return invoke<MaterialProfile[]>("list_materials");
}

export async function createMaterial(input: MaterialInput): Promise<MaterialProfile> {
  return invoke<MaterialProfile>("create_material", { input });
}

export async function updateMaterial(
  id: number,
  input: MaterialInput
): Promise<MaterialProfile> {
  return invoke<MaterialProfile>("update_material", { id, input });
}

export async function deleteMaterial(id: number): Promise<void> {
  return invoke<void>("delete_material", { id });
}

export async function listEquipment(): Promise<EquipmentProfile[]> {
  return invoke<EquipmentProfile[]>("list_equipment");
}

export async function createEquipment(input: EquipmentInput): Promise<EquipmentProfile> {
  return invoke<EquipmentProfile>("create_equipment", { input });
}

export async function updateEquipment(
  id: number,
  input: EquipmentInput
): Promise<EquipmentProfile> {
  return invoke<EquipmentProfile>("update_equipment", { id, input });
}

export async function deleteEquipment(id: number): Promise<void> {
  return invoke<void>("delete_equipment", { id });
}

export async function nestLayers(params: {
  layers: LayerSliceMm[];
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  kerfMm: number;
  allowRotation: boolean;
  forcedRotationDeg?: number | null;
}): Promise<NestingResult> {
  return invoke<NestingResult>("nest_layers", {
    layers: params.layers,
    sheetLengthMm: params.sheetLengthMm,
    sheetWidthMm: params.sheetWidthMm,
    marginMm: params.marginMm,
    partGapMm: params.partGapMm,
    kerfMm: params.kerfMm,
    allowRotation: params.allowRotation,
    forcedRotationDeg: params.forcedRotationDeg ?? null,
  });
}

export async function exportNestedDxf(params: {
  outputPath: string;
  nestingResult: NestingResult;
  projectName: string;
  taskCode: string;
  materialName: string;
  materialStatus: string;
  equipmentName: string;
  chordToleranceMm?: number | null;
  bedLengthMm?: number | null;
  bedWidthMm?: number | null;
  commonEdgeGapMm?: number | null;
}): Promise<NestedDxfExportResult> {
  return invoke<NestedDxfExportResult>("export_nested_dxf", {
    outputPath: params.outputPath,
    nestingResult: params.nestingResult,
    projectName: params.projectName,
    taskCode: params.taskCode,
    materialName: params.materialName,
    materialStatus: params.materialStatus,
    equipmentName: params.equipmentName,
    chordToleranceMm: params.chordToleranceMm ?? null,
    bedLengthMm: params.bedLengthMm ?? null,
    bedWidthMm: params.bedWidthMm ?? null,
    commonEdgeGapMm: params.commonEdgeGapMm ?? null,
  });
}

export async function pickJobSheetPdfPath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_job_sheet_pdf_path", { defaultFilename });
}

export async function pickOutsourceZipPath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_outsource_zip_path", { defaultFilename });
}

export async function generateJobSheetPdf(params: {
  outputPath: string;
  projectId: number | null;
  taskCode: string;
  projectName: string;
  contourSummary: ContourExtractionResult | null;
  material: MaterialProfile | null;
  equipment: EquipmentProfile | null;
  layerPlan: LayerPlanResult | null;
  nestingResult: NestingResult | null;
  boxDesign?: BoxCalculationResult | null;
  noPressureZones?: NoPressureZoneMm[] | null;
  offsetMm: number;
  toleranceMm: number;
  chordToleranceMm?: number | null;
  calibrationMode: CalibrationMode;
  pxPerMm: number | null;
}): Promise<JobSheetPdfResult> {
  return invoke<JobSheetPdfResult>("generate_job_sheet_pdf", {
    outputPath: params.outputPath,
    projectId: params.projectId,
    taskCode: params.taskCode,
    projectName: params.projectName,
    contourSummary: params.contourSummary,
    material: params.material,
    equipment: params.equipment,
    layerPlan: params.layerPlan,
    nestingResult: params.nestingResult,
    boxDesign: params.boxDesign ?? null,
    noPressureZones: params.noPressureZones ?? null,
    offsetMm: params.offsetMm,
    toleranceMm: params.toleranceMm,
    chordToleranceMm: params.chordToleranceMm ?? null,
    calibrationMode: params.calibrationMode,
    pxPerMm: params.pxPerMm,
  });
}

export async function exportOutsourcePackage(params: {
  outputPath: string;
  projectId: number | null;
  taskCode: string;
  projectName: string;
  contourSummary: ContourExtractionResult | null;
  material: MaterialProfile | null;
  equipment: EquipmentProfile | null;
  layerPlan: LayerPlanResult | null;
  nestingResult: NestingResult | null;
  boxDesign?: BoxCalculationResult | null;
  noPressureZones?: NoPressureZoneMm[] | null;
  offsetMm: number;
  toleranceMm: number;
  chordToleranceMm?: number | null;
  calibrationMode: CalibrationMode;
  pxPerMm: number | null;
}): Promise<OutsourcePackageResult> {
  return invoke<OutsourcePackageResult>("export_outsource_package", {
    outputPath: params.outputPath,
    projectId: params.projectId,
    taskCode: params.taskCode,
    projectName: params.projectName,
    contourSummary: params.contourSummary,
    material: params.material,
    equipment: params.equipment,
    layerPlan: params.layerPlan,
    nestingResult: params.nestingResult,
    boxDesign: params.boxDesign ?? null,
    noPressureZones: params.noPressureZones ?? null,
    offsetMm: params.offsetMm,
    toleranceMm: params.toleranceMm,
    chordToleranceMm: params.chordToleranceMm ?? null,
    calibrationMode: params.calibrationMode,
    pxPerMm: params.pxPerMm,
  });
}

export async function generateLayerPlan(params: {
  basePolylineMm: [number, number][];
  artifactHeightMm: number;
  sheetThicknessMm: number;
  defaultOffsetMm: number;
  toleranceMm: number;
  layerOverrides?: LayerOverrideInput[] | null;
  profileLayerScales?: ProfileLayerScale[] | null;
  profileMode?: "dual_view" | "front_only" | "side_only" | null;
  profileFallbackReason?: string | null;
  noPressureZones?: NoPressureZoneMm[] | null;
}): Promise<LayerPlanResult> {
  return invoke<LayerPlanResult>("generate_layer_plan", {
    basePolylineMm: params.basePolylineMm,
    artifactHeightMm: params.artifactHeightMm,
    sheetThicknessMm: params.sheetThicknessMm,
    defaultOffsetMm: params.defaultOffsetMm,
    toleranceMm: params.toleranceMm,
    layerOverrides: params.layerOverrides ?? null,
    profileLayerScales: params.profileLayerScales ?? null,
    profileMode: params.profileMode ?? null,
    profileFallbackReason: params.profileFallbackReason ?? null,
    noPressureZones: params.noPressureZones ?? null,
  });
}

export async function exportLayeredDxf(params: {
  outputPath: string;
  exportMode: LayerExportMode;
  layers: LayerSliceMm[];
  projectName: string;
  taskCode: string;
  artifactHeightMm: number;
  sheetThicknessMm: number;
  toleranceMm: number;
  chordToleranceMm?: number | null;
  materialName: string;
  materialStatus: string;
  filenamePrefix?: string | null;
}): Promise<LayeredDxfExportResult> {
  return invoke<LayeredDxfExportResult>("export_layered_dxf", {
    outputPath: params.outputPath,
    exportMode: params.exportMode,
    layers: params.layers,
    projectName: params.projectName,
    taskCode: params.taskCode,
    artifactHeightMm: params.artifactHeightMm,
    sheetThicknessMm: params.sheetThicknessMm,
    toleranceMm: params.toleranceMm,
    chordToleranceMm: params.chordToleranceMm ?? null,
    materialName: params.materialName,
    materialStatus: params.materialStatus,
    filenamePrefix: params.filenamePrefix ?? null,
  });
}

// ============================================================================
// Task Management, Trial Fitting Records, Versioning, Audit Trail & .rppack
// ============================================================================

export type TaskStatus = "draft" | "designing" | "trial_pending" | "finalized" | "packed";
export type PackagingLevel = "grade_1" | "grade_2" | "grade_3" | "custom";
export type TrialFitRating =
  | "too_tight"
  | "slightly_tight"
  | "good"
  | "slightly_loose"
  | "too_loose";

export interface PackagingTask {
  id: number;
  task_uid: string;
  task_group_uid: string;
  version_no: number;
  parent_task_id: number | null;
  artifact_name: string;
  task_code: string;
  artifact_type: string;
  length_mm: number | null;
  width_mm: number | null;
  height_mm: number | null;
  weight_g: number | null;
  packaging_level: PackagingLevel;
  status: TaskStatus;
  assignee: string;
  notes: string;
  capture_project_id: number;
  material_id: number | null;
  equipment_id: number | null;
  is_locked: boolean;
  finalized_at: string | null;
  finalized_by: string;
  finalized_material_name: string;
  finalized_material_status: string;
  finalize_forced: boolean;
  finalize_override_reason: string;
  box_design_json: string | null;
  unit_outer_length_mm: number | null;
  unit_outer_width_mm: number | null;
  unit_outer_height_mm: number | null;
  unit_inner_length_mm: number | null;
  unit_inner_width_mm: number | null;
  unit_inner_height_mm: number | null;
  box_type: string;
  label_orientation: LabelOrientation;
  label_fragile: boolean;
  material_area_mm2: number | null;
  material_cost_cny: number | null;
  material_unit_price_cny_m2: number | null;
  cost_material_name: string;
  cost_sheet_thickness_mm: number | null;
  cost_source_batch_id: number | null;
  cost_source_batch_code: string;
  cost_updated_at: string | null;
  orientation_notes: string;
  orientation_decided_by: string;
  orientation_photo_path: string | null;
  orientation_photo_filename: string | null;
  created_at: string;
  updated_at: string;
  has_photo: boolean;
  has_contour: boolean;
  has_layer_plan: boolean;
  has_nesting: boolean;
  has_box_design: boolean;
  trial_count: number;
  material_name: string | null;
  material_status: MaterialStatus | null;
  equipment_name: string | null;
  /** Saved capture-page mode. Null means infer from photos and scan models. */
  capture_mode?: "photo" | "scan" | null;
  has_scan_model?: boolean;
}

export interface TaskInput {
  artifact_name: string;
  task_code: string;
  artifact_type: string;
  length_mm: number | null;
  width_mm: number | null;
  height_mm: number | null;
  weight_g: number | null;
  packaging_level: PackagingLevel;
  status: TaskStatus;
  assignee: string;
  notes: string;
  orientation_notes?: string;
  orientation_decided_by?: string;
  material_id: number | null;
  equipment_id: number | null;
}

export interface TrialFittingRecord {
  id: number;
  task_id: number;
  recorded_at: string;
  fit_rating: TrialFitRating;
  gap_adjustment_mm: number;
  notes: string;
  operator: string;
  photo_path: string | null;
  photo_filename: string | null;
  created_at: string;
}

export interface TrialFittingInput {
  task_id: number;
  fit_rating: TrialFitRating;
  gap_adjustment_mm: number;
  notes: string;
  operator: string;
}

export interface TaskAuditLog {
  id: number;
  task_id: number;
  action: string;
  actor: string;
  material_name: string;
  material_status: string;
  reason: string;
  details_json: string | null;
  created_at: string;
}

export interface FinalizeTaskInput {
  task_id: number;
  actor: string;
  force_unfinalized: boolean;
  override_reason: string;
  acknowledge_yellow?: boolean;
}

export interface TaskDetail {
  task: PackagingTask;
  project: CaptureProject;
  material: MaterialProfile | null;
  equipment: EquipmentProfile | null;
  trial_fittings: TrialFittingRecord[];
  audit_logs: TaskAuditLog[];
  versions: PackagingTask[];
}

export interface RppackExportResult {
  file_path: string;
  unit: "mm";
  file_size_bytes: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  exported_at: string;
  has_original_photo: boolean;
  has_rectified_photo: boolean;
  drawing_count: number;
  drawings: string[];
  has_job_sheet: boolean;
  job_sheet_pdf: string | null;
  trial_count: number;
  audit_log_count: number;
  archive_entries: string[];
}

export interface RppackImportResult {
  detail: TaskDetail;
  source_filename: string;
  material_created: boolean;
  equipment_created: boolean;
  uid_reassigned: boolean;
  drawing_count: number;
  has_job_sheet: boolean;
}

export async function listTasks(): Promise<PackagingTask[]> {
  return invoke<PackagingTask[]>("list_tasks");
}

export async function getTaskDetail(taskId: number): Promise<TaskDetail> {
  return invoke<TaskDetail>("get_task_detail", { taskId });
}

export async function getTaskByCaptureProject(
  projectId: number
): Promise<PackagingTask | null> {
  return invoke<PackagingTask | null>("get_task_by_capture_project", { projectId });
}

export async function createTask(input: TaskInput): Promise<TaskDetail> {
  return invoke<TaskDetail>("create_task", { input });
}

export async function updateTask(id: number, input: TaskInput): Promise<TaskDetail> {
  return invoke<TaskDetail>("update_task", { id, input });
}

export async function setTaskCaptureMode(
  taskId: number,
  mode: "photo" | "scan"
): Promise<PackagingTask | null> {
  const updated = await invoke<PackagingTask | null>("set_task_capture_mode", { taskId, mode });
  return updated && typeof updated === "object" ? updated : null;
}

export async function deleteTask(taskId: number): Promise<void> {
  return invoke<void>("delete_task", { taskId });
}

export async function finalizeTask(input: FinalizeTaskInput): Promise<TaskDetail> {
  return invoke<TaskDetail>("finalize_task", { input });
}

export interface RulesThresholds {
  gap_min_mm: number;
  gap_max_mm: number;
  remnant_min_mm: number;
  height_mismatch_tolerance_mm: number;
  common_edge_gap_mm: number | null;
  sheet_specs_mm: [number, number][];
}

export interface MaterialScheme {
  scheme_id: string;
  stack_label: string;
  sheet_thickness_mm: number | null;
  layer_count: number;
  rotation_mode: "fixed" | "auto";
  rotation_deg: number | null;
  rotation_label: string;
  sheet_length_mm: number;
  sheet_width_mm: number;
  sheet_label: string;
  sheet_count: number;
  feasible: boolean;
  unplaced_count: number;
  contour_area_mm2: number;
  consumable_area_mm2: number;
  consumable_area_m2: number;
  utilization_pct: number;
  material_cost_cny: number | null;
  is_current: boolean;
  is_recommended: boolean;
  formula: string;
  task_thicknesses?: Array<{
    task_id: number;
    task_code: string;
    sheet_thickness_mm: number;
    layer_count: number;
    stack_label: string;
  }>;
}

export interface SchemeComparison {
  mutates_drawing: boolean;
  thickness_stacks: string[];
  schemes: MaterialScheme[];
  recommended_scheme_id: string;
  recommendation_reason: string;
}

export interface RationalityItem {
  code: string;
  severity: "red" | "yellow";
  title: string;
  message: string;
  measured_mm: number | null;
  threshold_mm: number | null;
  task_id?: number;
}

export interface RationalityReport {
  items: RationalityItem[];
  red_count: number;
  yellow_count: number;
  blocks_finalize: boolean;
  requires_acknowledgement: boolean;
  summary: string;
  mutates_drawing: boolean;
}

export interface RemnantStock {
  id: number;
  material_id: number | null;
  material_name: string;
  thickness_mm: number;
  length_mm: number;
  width_mm: number;
  source_batch_code: string;
  source_task_id: number | null;
  source_sheet_index: number | null;
  status: string;
  consumed_by_task_id: number | null;
  consumed_by_batch_code: string;
  consumed_at: string | null;
  notes: string;
  created_at: string;
}

export interface DetectedRemnant {
  material_id: number | null;
  material_name: string;
  thickness_mm: number | null;
  length_mm: number;
  width_mm: number;
  source_batch_code: string;
  source_task_id: number | null;
  source_sheet_index?: number | null;
  origin_x_mm?: number;
  origin_y_mm?: number;
}

export async function getRulesThresholds(): Promise<RulesThresholds> {
  return invoke<RulesThresholds>("get_rules_thresholds");
}

export async function saveRulesThresholds(input: RulesThresholds): Promise<RulesThresholds> {
  return invoke<RulesThresholds>("save_rules_thresholds", { input });
}

export async function compareMaterialSchemes(params: {
  cutPolylineMm: [number, number][];
  artifactHeightMm: number;
  thicknessSpecsMm: number[];
  currentThicknessMm: number;
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  kerfMm: number;
  unitPriceCnyM2: number | null;
  maxThicknessMm: number | null;
  currentRotationMode: "auto" | "fixed";
  currentRotationDeg: number | null;
}): Promise<SchemeComparison> {
  return invoke<SchemeComparison>("compare_material_schemes", {
    params: {
      cut_polyline_mm: params.cutPolylineMm,
      artifact_height_mm: params.artifactHeightMm,
      thickness_specs_mm: params.thicknessSpecsMm,
      current_thickness_mm: params.currentThicknessMm,
      sheet_length_mm: params.sheetLengthMm,
      sheet_width_mm: params.sheetWidthMm,
      margin_mm: params.marginMm,
      part_gap_mm: params.partGapMm,
      kerf_mm: params.kerfMm,
      unit_price_cny_m2: params.unitPriceCnyM2,
      max_thickness_mm: params.maxThicknessMm,
      current_rotation_mode: params.currentRotationMode,
      current_rotation_deg: params.currentRotationDeg,
    },
  });
}

export async function compareBatchSchemes(params: {
  taskIds: number[];
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  allowRotation: boolean;
  equipmentId: number | null;
}): Promise<SchemeComparison> {
  return invoke<SchemeComparison>("compare_batch_schemes", {
    taskIds: params.taskIds,
    sheetLengthMm: params.sheetLengthMm,
    sheetWidthMm: params.sheetWidthMm,
    marginMm: params.marginMm,
    partGapMm: params.partGapMm,
    allowRotation: params.allowRotation,
    equipmentId: params.equipmentId,
  });
}

export async function listRemnantStock(status?: string | null): Promise<RemnantStock[]> {
  return invoke<RemnantStock[]>("list_remnant_stock", { status: status ?? null });
}

export async function registerRemnant(input: {
  material_id: number | null;
  material_name: string;
  thickness_mm: number;
  length_mm: number;
  width_mm: number;
  source_batch_code: string;
  source_task_id: number | null;
  source_sheet_index: number | null;
  notes: string;
}): Promise<RemnantStock> {
  return invoke<RemnantStock>("register_remnant", { input });
}

export async function consumeRemnants(params: {
  remnantIds: number[];
  consumedByTaskId: number | null;
  consumedByBatchCode: string;
}): Promise<RemnantStock[]> {
  return invoke<RemnantStock[]>("consume_remnants", {
    remnantIds: params.remnantIds,
    consumedByTaskId: params.consumedByTaskId,
    consumedByBatchCode: params.consumedByBatchCode,
  });
}

export async function detectRemnantRectangles(params: {
  nestingResult: unknown;
  materialId: number | null;
  materialName: string;
  thicknessMm: number | null;
  sourceBatchCode: string;
  sourceTaskId: number | null;
}): Promise<{ remnants: DetectedRemnant[]; count: number }> {
  return invoke("detect_remnant_rectangles", {
    nestingResult: params.nestingResult,
    materialId: params.materialId,
    materialName: params.materialName,
    thicknessMm: params.thicknessMm,
    sourceBatchCode: params.sourceBatchCode,
    sourceTaskId: params.sourceTaskId,
  });
}

export async function planNestingWithRemnants(params: {
  layers: LayerSliceMm[];
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  kerfMm: number;
  allowRotation: boolean;
  forcedRotationDeg: number | null;
  requiredThicknessMm: number | null;
  materialId: number | null;
}): Promise<NestingResult> {
  return invoke<NestingResult>("plan_nesting_with_remnants", {
    layers: params.layers,
    sheetLengthMm: params.sheetLengthMm,
    sheetWidthMm: params.sheetWidthMm,
    marginMm: params.marginMm,
    partGapMm: params.partGapMm,
    kerfMm: params.kerfMm,
    allowRotation: params.allowRotation,
    forcedRotationDeg: params.forcedRotationDeg,
    requiredThicknessMm: params.requiredThicknessMm,
    materialId: params.materialId,
  });
}

export async function applySchemeThicknesses(
  assignments: Array<{ task_id: number; sheet_thickness_mm: number }>
): Promise<number> {
  return invoke<number>("apply_scheme_thicknesses", { assignments });
}

export async function checkDesignRationality(payload: unknown): Promise<RationalityReport> {
  return invoke<RationalityReport>("check_design_rationality", { payload });
}

export async function checkTaskRationality(taskId: number): Promise<RationalityReport> {
  return invoke<RationalityReport>("check_task_rationality", { taskId });
}

export async function checkTasksRationality(taskIds: number[]): Promise<RationalityReport> {
  return invoke<RationalityReport>("check_tasks_rationality", { taskIds });
}

export async function acknowledgeRulesExport(params: {
  taskIds: number[];
  actor: string;
  reason: string;
}): Promise<void> {
  await invoke("acknowledge_rules_export", {
    taskIds: params.taskIds,
    actor: params.actor,
    reason: params.reason,
  });
}

export async function markTaskPacked(taskId: number, actor: string): Promise<TaskDetail> {
  return invoke<TaskDetail>("mark_task_packed", { taskId, actor });
}

export async function createTaskVersion(
  sourceTaskId: number,
  actor: string,
  versionNote: string
): Promise<TaskDetail> {
  return invoke<TaskDetail>("create_task_version", {
    sourceTaskId,
    actor,
    versionNote,
  });
}

export async function uploadTaskOrientationPhoto(
  taskId: number,
  file: File
): Promise<TaskDetail> {
  const bytes = await file.arrayBuffer();
  return invoke<TaskDetail>("upload_task_orientation_photo", bytes, {
    headers: {
      "x-task-id": String(taskId),
      "x-photo-filename": encodeURIComponent(file.name),
    },
  });
}

export async function readTaskOrientationPhotoObjectUrl(
  taskId: number,
  filename?: string | null
): Promise<string> {
  const buffer = await invoke<ArrayBuffer>("read_task_orientation_photo_bytes", {
    taskId,
  });
  const lower = (filename ?? "").toLowerCase();
  const mime =
    lower.endsWith(".jpg") || lower.endsWith(".jpeg") ? "image/jpeg" : "image/png";
  const blob = new Blob([buffer], { type: mime });
  return URL.createObjectURL(blob);
}

export async function clearTaskOrientationPhoto(taskId: number): Promise<TaskDetail> {
  return invoke<TaskDetail>("clear_task_orientation_photo", { taskId });
}

export async function createTrialFitting(
  input: TrialFittingInput
): Promise<TrialFittingRecord> {
  return invoke<TrialFittingRecord>("create_trial_fitting", { input });
}

export async function uploadTrialFittingPhoto(
  trialId: number,
  file: File
): Promise<TrialFittingRecord> {
  const bytes = await file.arrayBuffer();
  return invoke<TrialFittingRecord>("upload_trial_fitting_photo", bytes, {
    headers: {
      "x-trial-id": String(trialId),
      "x-photo-filename": encodeURIComponent(file.name),
    },
  });
}

export async function readTrialFittingPhotoObjectUrl(
  trialId: number,
  filename?: string | null
): Promise<string> {
  const buffer = await invoke<ArrayBuffer>("read_trial_fitting_photo_bytes", {
    trialId,
  });
  const lower = (filename ?? "").toLowerCase();
  const mime =
    lower.endsWith(".jpg") || lower.endsWith(".jpeg") ? "image/jpeg" : "image/png";
  const blob = new Blob([buffer], { type: mime });
  return URL.createObjectURL(blob);
}

export async function deleteTrialFitting(trialId: number): Promise<void> {
  return invoke<void>("delete_trial_fitting", { trialId });
}

export async function applyTrialGapAdjustment(
  taskId: number,
  trialId: number
): Promise<TaskDetail> {
  return invoke<TaskDetail>("apply_trial_gap_adjustment", { taskId, trialId });
}

export async function pickRppackSavePath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_rppack_save_path", { defaultFilename });
}

export async function pickRppackOpenPath(): Promise<string | null> {
  return invoke<string | null>("pick_rppack_open_path");
}

export async function exportTaskRppack(
  taskId: number,
  outputPath: string
): Promise<RppackExportResult> {
  return invoke<RppackExportResult>("export_task_rppack", { taskId, outputPath });
}

export async function importTaskRppack(rppackPath: string): Promise<RppackImportResult> {
  return invoke<RppackImportResult>("import_task_rppack", { rppackPath });
}

export async function calculateBoxDimensions(params: {
  linerLengthMm: number;
  linerWidthMm: number;
  linerHeightMm: number;
  sideBufferMm: number;
  verticalBufferMm?: number | null;
  wallThicknessMm: number;
  lidHeightRatio: number;
  weightG?: number | null;
  selectedBoxType?: BoxTypeCode | null;
  linerSource?: string;
}): Promise<BoxCalculationResult> {
  return invoke<BoxCalculationResult>("calculate_box_dimensions", {
    linerLengthMm: params.linerLengthMm,
    linerWidthMm: params.linerWidthMm,
    linerHeightMm: params.linerHeightMm,
    sideBufferMm: params.sideBufferMm,
    verticalBufferMm: params.verticalBufferMm ?? null,
    wallThicknessMm: params.wallThicknessMm,
    lidHeightRatio: params.lidHeightRatio,
    weightG: params.weightG ?? null,
    selectedBoxType: params.selectedBoxType ?? null,
    linerSource: params.linerSource ?? "manual",
  });
}

export async function saveTaskBoxDesign(input: SaveTaskBoxDesignInput): Promise<TaskDetail> {
  return invoke<TaskDetail>("save_task_box_design", { input });
}

export async function pickLabelPdfPath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_label_pdf_path", { defaultFilename });
}

export async function generateTaskLabelsPdf(params: {
  outputPath: string;
  taskIds: number[];
  layoutMode: LabelLayoutMode;
  a4Preset: LabelA4Preset;
  thermalWidthMm: number;
  thermalHeightMm: number;
  copiesPerTask: number;
  showCutGuides: boolean;
}): Promise<LabelsPdfResult> {
  return invoke<LabelsPdfResult>("generate_task_labels_pdf", {
    outputPath: params.outputPath,
    taskIds: params.taskIds,
    layoutMode: params.layoutMode,
    a4Preset: params.a4Preset,
    thermalWidthMm: params.thermalWidthMm,
    thermalHeightMm: params.thermalHeightMm,
    copiesPerTask: params.copiesPerTask,
    showCutGuides: params.showCutGuides,
  });
}

export async function exportTaskJobSheetPdf(
  taskId: number,
  outputPath: string
): Promise<JobSheetPdfResult> {
  return invoke<JobSheetPdfResult>("export_task_job_sheet_pdf", { taskId, outputPath });
}

export interface AppRuntimeInfo {
  product_name: string;
  version: string;
  identifier: string;
  publisher: string;
  target_os: string;
  target_arch: string;
  sidecar_mode: "bundled_runtime" | "dev_venv" | string;
  sidecar_path: string;
  db_path: string;
  photos_dir: string;
  trial_photos_dir: string;
  updater_status: string;
  unit: string;
}

export interface WorkspaceSessionState {
  active_tab:
    | "wizard"
    | "tasks"
    | "capture"
    | "batch_nesting"
    | "crate_loading"
    | "reports"
    | "materials"
    | "equipment"
    | "guide"
    | "settings";
  selected_task_id: number | null;
  active_capture_project_id: number | null;
  task_draft_json: string | null;
  wizard_draft_json?: string | null;
}

export interface BackupDataCounts {
  tasks: number;
  projects: number;
  materials: number;
  equipment: number;
  trial_fittings: number;
  capture_photos: number;
  trial_photos: number;
}

export interface BackupConfig {
  backup_dir: string;
  effective_backup_dir: string;
  default_backup_dir: string;
  pre_restore_dir: string;
  auto_backup_enabled: boolean;
  retain_count: number;
  last_auto_backup_at: string | null;
  last_auto_backup_date: string | null;
  last_backup_at: string | null;
  last_backup_path: string | null;
  last_backup_error: string | null;
}

export interface UpdateBackupConfigInput {
  backup_dir: string;
  auto_backup_enabled: boolean;
  retain_count: number;
}

export interface BackupEntrySummary {
  backup_path: string;
  folder_name: string;
  kind: "manual" | "auto" | "pre_restore" | string;
  created_at: string;
  app_version: string;
  counts: BackupDataCounts;
  total_size_bytes: number;
  is_safety_copy: boolean;
}

export interface CreateBackupResult {
  entry: BackupEntrySummary;
  pruned_auto_backups: string[];
}

export interface RestorePreview {
  backup_path: string;
  folder_name: string;
  kind: string;
  created_at: string;
  app_version: string;
  backup_counts: BackupDataCounts;
  current_counts: BackupDataCounts;
  total_size_bytes: number;
  verified: boolean;
  verification_message: string;
}

export interface RestoreResult {
  restored_from: string;
  safety_backup_path: string;
  restored_counts: BackupDataCounts;
  rebased_photo_count: number;
}

export async function fetchAppInfo(): Promise<AppRuntimeInfo> {
  return invoke<AppRuntimeInfo>("get_app_info");
}

export async function fetchWorkspaceSession(): Promise<WorkspaceSessionState> {
  return invoke<WorkspaceSessionState>("get_workspace_session");
}

export async function saveWorkspaceSession(state: WorkspaceSessionState): Promise<void> {
  return invoke<void>("save_workspace_session", { state });
}

export async function saveTaskDraft(draftJson: string | null): Promise<void> {
  return invoke<void>("save_task_draft", { draftJson });
}

export async function saveWizardDraft(draftJson: string | null): Promise<void> {
  return invoke<void>("save_wizard_draft", { draftJson });
}

export async function fetchBackupConfig(): Promise<BackupConfig> {
  return invoke<BackupConfig>("get_backup_config");
}

export async function saveBackupConfig(input: UpdateBackupConfigInput): Promise<BackupConfig> {
  return invoke<BackupConfig>("save_backup_config", { input });
}

export async function pickBackupDirectory(title?: string): Promise<string | null> {
  return invoke<string | null>("pick_backup_directory", { title: title ?? null });
}

export async function createBackupNow(params?: {
  targetDir?: string | null;
  kind?: "manual" | "auto";
}): Promise<CreateBackupResult> {
  return invoke<CreateBackupResult>("create_backup_now", {
    targetDir: params?.targetDir ?? null,
    kind: params?.kind ?? "manual",
  });
}

export async function listBackups(): Promise<BackupEntrySummary[]> {
  return invoke<BackupEntrySummary[]>("list_backups");
}

export async function inspectBackupDir(backupPath: string): Promise<RestorePreview> {
  return invoke<RestorePreview>("inspect_backup_dir", { backupPath });
}

export async function restoreFromBackup(
  backupPath: string,
  confirmed: boolean
): Promise<RestoreResult> {
  return invoke<RestoreResult>("restore_from_backup", { backupPath, confirmed });
}

export interface DemoImportReport {
  already_complete: boolean;
  created_tasks: number;
  created_materials: number;
  created_equipment: number;
  created_batches: number;
  created_loading_plans: number;
  created_remnants: number;
  created_crates: number;
  demo_task_count: number;
  demo_batch_count: number;
  demo_loading_plan_count: number;
  demo_remnant_count: number;
  message: string;
}

export interface DemoClearReport {
  deleted_tasks: number;
  deleted_materials: number;
  deleted_equipment: number;
  deleted_batches: number;
  deleted_loading_plans: number;
  deleted_remnants: number;
  deleted_crates: number;
  deleted_photos: number;
  message: string;
}

export interface CleanupPreview {
  total_tasks: number;
  demo_tasks: number;
  non_demo_tasks: number;
  orphan_capture_projects: number;
  nesting_batches: number;
  loading_plans: number;
  remnant_stock: number;
  custom_materials: number;
  custom_equipment: number;
  custom_crates: number;
  custom_calibration_presets: number;
  photo_files: number;
  total_records_to_clear: number;
}

export interface BackupAndCleanReport {
  backup_path: string;
  backup_size_bytes: number;
  deleted_tasks: number;
  deleted_capture_projects: number;
  deleted_batches: number;
  deleted_loading_plans: number;
  deleted_remnants: number;
  deleted_custom_materials: number;
  deleted_custom_equipment: number;
  deleted_custom_crates: number;
  deleted_custom_presets: number;
  deleted_photos: number;
  restored_standard_materials: number;
  restored_standard_equipment: number;
  restored_standard_crates: number;
  restored_standard_presets: number;
  demo_import: DemoImportReport | null;
  message: string;
}

export async function previewCleanOldData(): Promise<CleanupPreview> {
  return invoke<CleanupPreview>("preview_clean_old_data");
}

export async function backupAndResetToStandard(): Promise<BackupAndCleanReport> {
  return invoke<BackupAndCleanReport>("backup_and_reset_to_standard");
}

export async function backupCleanAndImportDemo(): Promise<BackupAndCleanReport> {
  return invoke<BackupAndCleanReport>("backup_clean_and_import_demo");
}

export async function importDemoDataset(): Promise<DemoImportReport> {
  return invoke<DemoImportReport>("import_demo_dataset");
}

export async function clearDemoDataset(): Promise<DemoClearReport> {
  return invoke<DemoClearReport>("clear_demo_dataset");
}

// ---------------------------------------------------------------------------
// Multi-Task Nesting, Production Batches & Monthly Cost Reports (mm / 元)
// ---------------------------------------------------------------------------

export interface MultiNestedPartMm {
  part_code: string;
  task_id: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  task_status: TaskStatus | string;
  is_unfinalized: boolean;
  layer_index: number;
  layer_code: string;
  sheet_index: number;
  x_mm: number;
  y_mm: number;
  placed_width_mm: number;
  placed_height_mm: number;
  rotation_deg: number;
  thickness_mm: number;
  offset_mm: number;
  scale_ratio: number;
  z_start_mm: number;
  z_end_mm: number;
  area_mm2: number;
  perimeter_mm: number;
  bbox_area_mm2: number;
  bbox_share_ratio: number;
  bbox_share_pct: number;
  allocated_area_mm2: number;
  allocated_area_m2: number;
  allocated_cost_cny: number | null;
  bbox_mm: BoundingBoxMm;
  placed_polyline_mm: [number, number][];
}

export interface SheetTaskOwnershipSummary {
  task_id: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  task_status: string;
  is_unfinalized: boolean;
  layer_codes: string[];
  allocated_area_mm2: number;
  allocated_area_m2: number;
}

export interface MultiNestedSheetMm {
  sheet_index: number;
  sheet_code: string;
  sheet_length_mm: number;
  sheet_width_mm: number;
  sheet_area_mm2: number;
  sheet_area_m2: number;
  sheet_cost_cny: number | null;
  part_count: number;
  task_count: number;
  tasks_on_sheet: SheetTaskOwnershipSummary[];
  used_contour_area_mm2: number;
  used_bbox_area_mm2: number;
  utilization_pct: number;
  bbox_utilization_pct: number;
  collision_check: NestedSheetCollisionReport;
  parts: MultiNestedPartMm[];
}

export interface MultiNestingUnplacedPart {
  part_code: string;
  task_id: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  layer_index: number;
  layer_code: string;
  width_mm: number;
  height_mm: number;
  usable_length_mm: number;
  usable_width_mm: number;
  reason: string;
}

export interface MultiNestingGroupResult {
  group_index: number;
  group_key: string;
  group_label: string;
  material_id: number | null;
  material_name: string;
  material_grade: string;
  material_status: MaterialStatus | string;
  material_unfinalized: boolean;
  unit_price_cny_m2: number | null;
  sheet_thickness_mm: number;
  task_ids: number[];
  task_count: number;
  total_parts: number;
  placed_count: number;
  unplaced_count: number;
  unplaced_parts: MultiNestingUnplacedPart[];
  sheet_count: number;
  total_sheet_area_mm2: number;
  total_sheet_area_m2: number;
  total_contour_area_mm2: number;
  total_bbox_area_mm2: number;
  total_material_cost_cny: number | null;
  overall_utilization_pct: number;
  overall_bbox_utilization_pct: number;
  single_task_sheet_count: number;
  sheets_saved: number;
  single_task_utilization_pct: number;
  single_task_bbox_utilization_pct: number;
  utilization_gain_pct: number;
  bbox_utilization_gain_pct: number;
  collision_check: NestedSheetCollisionReport;
  sheets: MultiNestedSheetMm[];
}

export interface MultiNestingTaskAllocation {
  task_id: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  task_status: TaskStatus | string;
  task_status_label: string;
  is_unfinalized: boolean;
  material_id: number | null;
  material_name: string;
  material_grade: string;
  material_status: string;
  sheet_thickness_mm: number;
  layer_count: number;
  total_layer_count: number;
  bbox_area_mm2: number;
  contour_area_mm2: number;
  allocated_area_mm2: number;
  allocated_area_m2: number;
  unit_price_cny_m2: number | null;
  material_cost_cny: number | null;
  single_task_sheet_count: number;
  single_task_sheet_area_mm2: number;
  single_task_sheet_area_m2: number;
  single_task_utilization_pct: number;
  single_task_bbox_utilization_pct: number;
  single_task_material_cost_cny: number | null;
}

export interface MultiNestingComparison {
  batch_total_sheets: number;
  single_task_total_sheets: number;
  sheets_saved: number;
  batch_overall_utilization_pct: number;
  single_task_overall_utilization_pct: number;
  utilization_gain_pct: number;
  batch_overall_bbox_utilization_pct: number;
  single_task_overall_bbox_utilization_pct: number;
  bbox_utilization_gain_pct: number;
  single_task_total_area_mm2: number;
  single_task_total_area_m2: number;
  sheet_area_saved_mm2: number;
  sheet_area_saved_m2: number;
  single_task_total_material_cost_cny: number;
  material_cost_saved_cny: number;
}

export interface UnfinalizedTaskNotice {
  task_id: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  status: string;
  status_label: string;
}

export interface MultiTaskNestingResult {
  unit: "mm";
  cost_scope: "material_only";
  cost_scope_note: string;
  sheet_length_mm: number;
  sheet_width_mm: number;
  margin_mm: number;
  part_gap_mm: number;
  kerf_mm: number;
  effective_gap_mm: number;
  allow_rotation: boolean;
  task_count: number;
  group_count: number;
  total_sheet_count: number;
  total_placed_count: number;
  total_unplaced_count: number;
  has_unplaced: boolean;
  total_allocated_area_mm2: number;
  total_allocated_area_m2: number;
  total_contour_area_mm2: number;
  total_bbox_area_mm2: number;
  total_material_cost_cny: number;
  overall_utilization_pct: number;
  overall_bbox_utilization_pct: number;
  comparison: MultiNestingComparison;
  collision_check: NestedSheetCollisionReport;
  has_unfinalized_tasks: boolean;
  unfinalized_tasks: UnfinalizedTaskNotice[];
  has_unpriced_materials: boolean;
  warnings: ProcessWarning[];
  messages: string[];
  unplaced_parts: MultiNestingUnplacedPart[];
  groups: MultiNestingGroupResult[];
  task_allocations: MultiNestingTaskAllocation[];
}

export interface MultiNestedDxfSheetFile {
  file_path: string;
  file_name: string;
  group_label: string;
  material_name: string;
  sheet_thickness_mm: number;
  sheet_index: number;
  part_count: number;
  ownership_summary: string;
}

export interface MultiNestedDxfExportResult {
  unit: "mm";
  dxf_version: string;
  batch_code: string;
  sheet_count: number;
  primary_path: string;
  output_files: string[];
  sheet_files: MultiNestedDxfSheetFile[];
  total_raw_vertex_count: number;
  total_decimated_vertex_count: number;
  total_support_block_count?: number;
  total_no_pressure_zone_count?: number;
  max_chord_error_mm: number;
  has_unfinalized_tasks: boolean;
}

export interface NestingBatchSummary {
  id: number;
  batch_code: string;
  batch_name: string;
  batch_month: string;
  equipment_id: number | null;
  equipment_name: string;
  sheet_length_mm: number;
  sheet_width_mm: number;
  margin_mm: number;
  part_gap_mm: number;
  kerf_mm: number;
  allow_rotation: boolean;
  task_count: number;
  group_count: number;
  total_sheet_count: number;
  single_task_total_sheets: number;
  sheets_saved: number;
  overall_utilization_pct: number;
  overall_bbox_utilization_pct: number;
  single_task_utilization_pct: number;
  single_task_bbox_utilization_pct: number;
  total_allocated_area_mm2: number;
  total_allocated_area_m2: number;
  total_material_cost_cny: number;
  has_unfinalized_tasks: boolean;
  notes: string;
  created_by: string;
  created_at: string;
  task_codes: string[];
}

export interface NestingBatchTaskRecord {
  id: number;
  batch_id: number;
  task_id: number | null;
  task_code: string;
  artifact_name: string;
  version_no: number;
  task_status: string;
  is_unfinalized: boolean;
  material_id: number | null;
  material_name: string;
  material_status: string;
  sheet_thickness_mm: number;
  layer_count: number;
  bbox_area_mm2: number;
  contour_area_mm2: number;
  allocated_area_mm2: number;
  allocated_area_m2: number;
  unit_price_cny_m2: number | null;
  material_cost_cny: number | null;
  single_task_sheet_count: number;
  single_task_utilization_pct: number;
  created_at: string;
}

export interface NestingBatchDetail {
  batch: NestingBatchSummary;
  tasks: NestingBatchTaskRecord[];
  warnings_json: string | null;
  result_json: string;
}

export interface SaveNestingBatchInput {
  batch_name: string;
  equipment_id: number | null;
  equipment_name: string;
  notes: string;
  created_by: string;
  result_json: string;
}

export interface CostReportMonthOption {
  month: string;
  is_current: boolean;
  task_count: number;
  batch_count: number;
  total_area_m2: number;
  total_cost_cny: number;
}

export interface MonthlyTaskCostItem {
  task_id: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  status: TaskStatus | string;
  material_id: number | null;
  material_name: string;
  material_grade: string;
  material_status: string;
  sheet_thickness_mm: number | null;
  material_area_mm2: number;
  material_area_m2: number;
  unit_price_cny_m2: number | null;
  material_cost_cny: number | null;
  batch_id: number | null;
  batch_code: string;
  cost_updated_at: string;
}

export interface MonthlyMaterialCostRow {
  material_key: string;
  material_id: number | null;
  material_name: string;
  material_grade: string;
  material_status: string;
  unit_price_cny_m2: number | null;
  task_count: number;
  total_area_mm2: number;
  total_area_m2: number;
  total_cost_cny: number;
  unpriced_task_count: number;
  cost_share_pct: number;
  tasks: MonthlyTaskCostItem[];
}

export interface MonthlyCostReport {
  month: string;
  is_current_month: boolean;
  generated_at: string;
  cost_scope_note: string;
  total_task_count: number;
  total_batch_count: number;
  total_material_groups: number;
  total_area_mm2: number;
  total_area_m2: number;
  total_cost_cny: number;
  unpriced_task_count: number;
  materials: MonthlyMaterialCostRow[];
  tasks: MonthlyTaskCostItem[];
}

export interface CostReportCsvExportResult {
  file_path: string;
  month: string;
  task_count: number;
  material_group_count: number;
  total_area_m2: number;
  total_cost_cny: number;
  file_size_bytes: number;
}

export async function runMultiTaskNesting(params: {
  taskIds: number[];
  equipmentId: number | null;
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  allowRotation: boolean;
  forcedRotationDeg?: number | null;
}): Promise<MultiTaskNestingResult> {
  return invoke<MultiTaskNestingResult>("run_multi_task_nesting", {
    taskIds: params.taskIds,
    equipmentId: params.equipmentId,
    sheetLengthMm: params.sheetLengthMm,
    sheetWidthMm: params.sheetWidthMm,
    marginMm: params.marginMm,
    partGapMm: params.partGapMm,
    allowRotation: params.allowRotation,
    forcedRotationDeg: params.forcedRotationDeg ?? null,
  });
}

export async function saveNestingBatch(
  input: SaveNestingBatchInput
): Promise<NestingBatchDetail> {
  return invoke<NestingBatchDetail>("save_nesting_batch", { input });
}

export async function listNestingBatches(): Promise<NestingBatchSummary[]> {
  return invoke<NestingBatchSummary[]>("list_nesting_batches");
}

export async function getNestingBatchDetail(batchId: number): Promise<NestingBatchDetail> {
  return invoke<NestingBatchDetail>("get_nesting_batch_detail", { batchId });
}

export async function deleteNestingBatch(batchId: number): Promise<void> {
  return invoke<void>("delete_nesting_batch", { batchId });
}

export async function pickMultiDxfExportDirectory(): Promise<string | null> {
  return invoke<string | null>("pick_multi_dxf_export_directory");
}

export async function exportMultiTaskNestedDxf(params: {
  outputDir: string;
  multiNestingResult: MultiTaskNestingResult;
  batchCode: string;
  equipmentName: string;
  chordToleranceMm?: number;
}): Promise<MultiNestedDxfExportResult> {
  return invoke<MultiNestedDxfExportResult>("export_multi_task_nested_dxf", {
    outputDir: params.outputDir,
    multiNestingResult: params.multiNestingResult,
    batchCode: params.batchCode,
    equipmentName: params.equipmentName,
    chordToleranceMm: params.chordToleranceMm ?? 0.1,
  });
}

export async function exportSavedBatchDxf(
  batchId: number,
  outputDir: string,
  chordToleranceMm = 0.1
): Promise<MultiNestedDxfExportResult> {
  return invoke<MultiNestedDxfExportResult>("export_saved_batch_dxf", {
    batchId,
    outputDir,
    chordToleranceMm,
  });
}

export async function listCostReportMonths(): Promise<CostReportMonthOption[]> {
  return invoke<CostReportMonthOption[]>("list_cost_report_months");
}

export async function getMonthlyCostReport(month: string): Promise<MonthlyCostReport> {
  return invoke<MonthlyCostReport>("get_monthly_cost_report", { month });
}

export async function pickCostReportCsvPath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_cost_report_csv_path", { defaultFilename });
}

export async function exportMonthlyCostReportCsv(
  month: string,
  outputPath: string
): Promise<CostReportCsvExportResult> {
  return invoke<CostReportCsvExportResult>("export_monthly_cost_report_csv", {
    month,
    outputPath,
  });
}

// === Slice 10: Outer Crate Specifications & 3D Crate Loading ===

export type OuterCrateType = "wooden_crate" | "flight_case";
export type OuterCrateStatus = "active" | "draft" | "retired";
export type LoadingOrientationRule = "any" | "this_way_up" | "no_invert";
export type LoadingFragilityLevel = "low" | "normal" | "high";

export interface OuterCrateProfile {
  id: number;
  name: string;
  crate_type: OuterCrateType;
  inner_length_mm: number;
  inner_width_mm: number;
  inner_height_mm: number;
  max_payload_kg: number;
  tare_weight_kg: number;
  status: OuterCrateStatus;
  notes: string;
  created_at: string;
  updated_at: string;
}

export interface OuterCrateInput {
  name: string;
  crate_type: OuterCrateType;
  inner_length_mm: number;
  inner_width_mm: number;
  inner_height_mm: number;
  max_payload_kg: number;
  tare_weight_kg: number;
  status: OuterCrateStatus;
  notes: string;
}

export interface CrateSelectionInput {
  crate_id: number | null;
  name: string;
  crate_type: OuterCrateType;
  inner_length_mm: number;
  inner_width_mm: number;
  inner_height_mm: number;
  max_payload_kg: number;
  tare_weight_kg: number;
  quantity: number;
}

export interface LoadingUnitInput {
  item_uid: string;
  source_type: "task" | "manual";
  task_id: number | null;
  task_code: string;
  label_name: string;
  length_mm: number;
  width_mm: number;
  height_mm: number;
  weight_kg: number;
  weight_source_g: number | null;
  orientation_rule: LoadingOrientationRule;
  stackable: boolean;
  fragility_level: LoadingFragilityLevel;
}

export interface CrateCogMetrics {
  cog_x_mm: number;
  cog_y_mm: number;
  cog_z_mm: number;
  crate_center_x_mm: number;
  crate_center_y_mm: number;
  crate_center_z_mm: number;
  offset_x_mm: number;
  offset_y_mm: number;
  offset_x_pct: number;
  offset_y_pct: number;
  xy_radial_offset_mm: number;
  xy_offset_pct: number;
  z_height_ratio_pct: number;
  balance_rating: "balanced" | "acceptable" | "off_center" | string;
  balance_label: string;
}

export interface CrateVerificationReport {
  passed: boolean;
  bounds_ok: boolean;
  no_overlap_ok: boolean;
  gap_ok: boolean;
  orientation_ok: boolean;
  stacking_ok: boolean;
  heavy_bottom_ok: boolean;
  weight_ok: boolean;
  out_of_bounds_count: number;
  overlap_pair_count: number;
  gap_violation_count: number;
  orientation_violation_count: number;
  non_stackable_violation_count: number;
  heavy_on_light_violation_count: number;
  unsupported_count: number;
  min_clearance_mm: number | null;
}

export interface CrateFillerMaterialItem {
  category: string;
  name: string;
  thickness_mm?: number | null;
  sheet_count?: number;
  sheet_size_mm?: string;
  area_m2?: number | null;
  volume_mm3?: number;
  volume_l: number;
  volume_m3: number;
  note?: string;
}

export interface CrateFillerMaterials {
  volume_conversion_note: string;
  crate_inner_volume_mm3?: number;
  crate_inner_volume_l?: number;
  total_crate_inner_volume_l?: number;
  items_volume_mm3?: number;
  items_volume_l?: number;
  total_items_volume_l?: number;
  total_void_volume_mm3: number;
  total_void_volume_l: number;
  total_void_volume_m3: number;
  materials: CrateFillerMaterialItem[];
}

export interface ProtrudingItemFootprint {
  item_uid: string;
  task_code: string;
  label_name: string;
  origin_layer_index: number;
  x_mm: number;
  y_mm: number;
  dx_mm: number;
  dy_mm: number;
  z_end_mm: number;
}

export interface CrateLayerSummary {
  layer_index: number;
  layer_code: string;
  z_start_mm: number;
  z_end_mm: number;
  layer_height_mm: number;
  item_count: number;
  layer_weight_kg: number;
  layer_cog_x_mm: number;
  layer_cog_y_mm: number;
  item_uids: string[];
  protruding_items: ProtrudingItemFootprint[];
}

export interface PlacedCrateUnit {
  seq_no: number;
  crate_code: string;
  layer_index: number;
  layer_code: string;
  item_uid: string;
  source_type: "task" | "manual";
  task_id: number | null;
  task_code: string;
  label_name: string;
  orig_length_mm: number;
  orig_width_mm: number;
  orig_height_mm: number;
  x_mm: number;
  y_mm: number;
  z_mm: number;
  placed_length_mm: number;
  placed_width_mm: number;
  placed_height_mm: number;
  orientation_code: string;
  orientation_label: string;
  yaw_deg: number;
  is_upright: boolean;
  is_inverted: boolean;
  orientation_rule: LoadingOrientationRule;
  orientation_rule_label: string;
  stackable: boolean;
  fragility_level: LoadingFragilityLevel;
  fragility_label: string;
  weight_kg: number;
  weight_source_g: number | null;
  volume_l: number;
}

export interface SolvedCratePlan {
  crate_index: number;
  crate_code: string;
  crate_id: number | null;
  name: string;
  crate_type: OuterCrateType;
  crate_type_label: string;
  inner_length_mm: number;
  inner_width_mm: number;
  inner_height_mm: number;
  max_payload_kg: number;
  tare_weight_kg: number;
  item_count: number;
  layer_count: number;
  total_weight_kg: number;
  gross_weight_kg: number;
  payload_utilization_pct: number;
  volume_utilization_pct: number;
  center_of_gravity: CrateCogMetrics;
  verification: CrateVerificationReport;
  filler_materials: CrateFillerMaterials;
  layers: CrateLayerSummary[];
  placements: PlacedCrateUnit[];
}

export interface UnplacedLoadingUnit {
  item_uid: string;
  source_type: "task" | "manual";
  task_id: number | null;
  task_code: string;
  label_name: string;
  length_mm: number;
  width_mm: number;
  height_mm: number;
  weight_kg: number;
  weight_source_g: number | null;
  orientation_rule: LoadingOrientationRule;
  orientation_rule_label: string;
  stackable: boolean;
  fragility_level: LoadingFragilityLevel;
  fragility_label: string;
  reason_code: string;
  reason: string;
  suggestion: string;
}

export interface CrateLoadingResult {
  unit: "mm";
  weight_unit: "kg";
  weight_conversion_note: string;
  safety_disclaimer: string;
  gap_mm: number;
  strategy: string;
  summary: {
    total_item_count: number;
    placed_item_count: number;
    unplaced_item_count: number;
    all_placed: boolean;
    available_crate_count: number;
    used_crate_count: number;
    total_input_weight_kg: number;
    total_placed_weight_kg: number;
    overall_utilization_pct: number;
    max_cog_xy_offset_pct: number;
  };
  verification: {
    passed: boolean;
    no_silent_drop_ok: boolean;
    all_crates_valid: boolean;
    total_overlap_pairs: number;
    total_orientation_violations: number;
    total_stacking_violations: number;
    total_heavy_bottom_violations: number;
    all_weights_within_limit: boolean;
  };
  recommendations: string[];
  filler_summary: CrateFillerMaterials;
  crates: SolvedCratePlan[];
  unplaced_items: UnplacedLoadingUnit[];
}

export interface LoadingPlanSummary {
  id: number;
  plan_code: string;
  plan_name: string;
  shipment_no: string;
  gap_mm: number;
  total_item_count: number;
  placed_item_count: number;
  unplaced_item_count: number;
  crate_used_count: number;
  total_weight_kg: number;
  overall_utilization_pct: number;
  all_placed: boolean;
  notes: string;
  created_by: string;
  created_at: string;
  updated_at: string;
  item_codes: string[];
}

export interface LoadingPlanItemRecord {
  id: number;
  plan_id: number;
  item_uid: string;
  source_type: string;
  task_id: number | null;
  task_code: string;
  label_name: string;
  length_mm: number;
  width_mm: number;
  height_mm: number;
  weight_kg: number;
  weight_source_g: number | null;
  orientation_rule: LoadingOrientationRule;
  stackable: boolean;
  fragility_level: LoadingFragilityLevel;
  placed: boolean;
  assigned_crate_code: string;
  layer_index: number | null;
  created_at: string;
}

export interface LoadingPlanDetail {
  plan: LoadingPlanSummary;
  items: LoadingPlanItemRecord[];
  selected_crates_json: string;
  items_json: string;
  result_json: string;
}

export interface SaveLoadingPlanInput {
  plan_name: string;
  shipment_no: string;
  gap_mm: number;
  selected_crates_json: string;
  items_json: string;
  result_json: string;
  notes: string;
  created_by: string;
}

export interface LoadingWorkOrderPdfResult {
  file_path: string;
  unit: "mm";
  weight_unit: "kg";
  page_count: number;
  page_width_mm: number;
  page_height_mm: number;
  file_size_bytes: number;
  plan_code: string;
  plan_name: string;
  shipment_no: string;
  crate_count: number;
  layer_count: number;
  checklist_item_count: number;
  unplaced_item_count: number;
  verification_passed: boolean;
  max_overflow_mm: number;
  embedded_fonts: string[];
  generated_at: string;
}

export async function listOuterCrates(): Promise<OuterCrateProfile[]> {
  return invoke<OuterCrateProfile[]>("list_outer_crates");
}

export async function createOuterCrate(input: OuterCrateInput): Promise<OuterCrateProfile> {
  return invoke<OuterCrateProfile>("create_outer_crate", { input });
}

export async function updateOuterCrate(
  id: number,
  input: OuterCrateInput
): Promise<OuterCrateProfile> {
  return invoke<OuterCrateProfile>("update_outer_crate", { id, input });
}

export async function deleteOuterCrate(id: number): Promise<void> {
  return invoke<void>("delete_outer_crate", { id });
}

export async function solveCrateLoading(params: {
  crates: CrateSelectionInput[];
  items: LoadingUnitInput[];
  gapMm: number;
}): Promise<CrateLoadingResult> {
  return invoke<CrateLoadingResult>("solve_crate_loading", {
    crates: params.crates,
    items: params.items,
    gapMm: params.gapMm,
  });
}

export async function saveLoadingPlan(input: SaveLoadingPlanInput): Promise<LoadingPlanDetail> {
  return invoke<LoadingPlanDetail>("save_loading_plan", { input });
}

export async function listLoadingPlans(): Promise<LoadingPlanSummary[]> {
  return invoke<LoadingPlanSummary[]>("list_loading_plans");
}

export async function getLoadingPlanDetail(planId: number): Promise<LoadingPlanDetail> {
  return invoke<LoadingPlanDetail>("get_loading_plan_detail", { planId });
}

export async function deleteLoadingPlan(planId: number): Promise<void> {
  return invoke<void>("delete_loading_plan", { planId });
}

export async function pickLoadingPdfPath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_loading_pdf_path", { defaultFilename });
}

export async function exportLoadingWorkOrderPdf(params: {
  outputPath: string;
  planMeta: {
    plan_code: string;
    plan_name: string;
    shipment_no: string;
    created_by: string;
    notes: string;
  };
  loadingResult: CrateLoadingResult;
}): Promise<LoadingWorkOrderPdfResult> {
  return invoke<LoadingWorkOrderPdfResult>("export_loading_work_order_pdf", {
    outputPath: params.outputPath,
    planMeta: params.planMeta,
    loadingResult: params.loadingResult,
  });
}

export async function exportSavedLoadingPlanPdf(
  planId: number,
  outputPath: string
): Promise<LoadingWorkOrderPdfResult> {
  return invoke<LoadingWorkOrderPdfResult>("export_saved_loading_plan_pdf", {
    planId,
    outputPath,
  });
}
