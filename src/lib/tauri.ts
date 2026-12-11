import { invoke } from "@tauri-apps/api/core";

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
export type CalibrationMode = "auto" | "manual";
export type BoardPreset = "A4" | "A3" | "custom";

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
  };
  issues: PhotoQualityIssue[];
}

export interface StoredCalibrationParams {
  success: boolean;
  failure_reason: string | null;
  aruco_dict: string | null;
  board_preset: BoardPreset | null;
  marker_center_dx_mm: number | null;
  marker_center_dy_mm: number | null;
  detected_marker_ids: number[];
  missing_marker_ids: number[];
  detected_markers: DetectedArucoMarker[];
  quality: PhotoQualityReport | null;
  homography_matrix: number[][] | null;
  reprojection_error_px: number | null;
  auto_px_per_mm: number | null;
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
  px_per_mm: number;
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
  vertex_count: number;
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

export async function autoCalibrateCapturePhoto(params: {
  projectId: number;
  boardPreset: BoardPreset;
  markerCenterDxMm: number;
  markerCenterDyMm: number;
}): Promise<AutoCalibrateResponse> {
  return invoke<AutoCalibrateResponse>("auto_calibrate_capture_photo", params);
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
}): Promise<ContourExtractionResult> {
  return invoke<ContourExtractionResult>("refit_capture_manual_contour", params);
}

export async function pickDxfSavePath(defaultFilename: string): Promise<string | null> {
  return invoke<string | null>("pick_dxf_save_path", { defaultFilename });
}

export async function exportCaptureDxf(params: {
  outputPath: string;
  polylineMm: [number, number][];
  projectName: string;
  taskCode: string;
  offsetMm: number;
  toleranceMm: number;
}): Promise<DxfExportResult> {
  return invoke<DxfExportResult>("export_capture_dxf", params);
}
