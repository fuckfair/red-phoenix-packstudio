import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import type { LayerPlanResult, TaskDetail } from "./tauri";

export const SCAN_DIM_DEVIATION_WARN_MM = 5.0;
export const DEFAULT_SCANNER_MODEL = "POP 4";
export const DEMO_BOTTLE_PRESET_DIMS_MM = {
  length_x_mm: 120.0,
  width_y_mm: 120.0,
  height_z_mm: 240.0,
} as const;

export interface ScanModelBboxMm {
  min_x_mm: number;
  min_y_mm: number;
  min_z_mm: number;
  max_x_mm: number;
  max_y_mm: number;
  max_z_mm: number;
  length_x_mm: number;
  width_y_mm: number;
  height_z_mm: number;
}

export interface ScanUnitOption {
  scale_factor: number;
  label: string;
  unit_from: string;
  recommended: boolean;
  preview_bbox_mm: {
    length_x_mm: number;
    width_y_mm: number;
    height_z_mm: number;
  };
}

export interface ScanUnitCheck {
  status: "ok" | "warning";
  severity: "ok" | "warning";
  suspected_unit: string;
  suggested_scale_factor: number;
  reason_code: string;
  title: string;
  message: string;
  options: ScanUnitOption[];
}

export interface ScanPreviewMesh {
  vertices_f32_b64: string;
  indices_u32_b64: string;
  preview_vertex_count: number;
  preview_triangle_count: number;
  is_decimated: boolean;
  decimation_method?: "none" | "voxel_clustering" | "stride_fallback";
  decimation_warning?: string | null;
  center_offset_mm: [number, number, number];
}

export interface ScanModelPoseSuggestion {
  unit: "mm";
  file_path: string;
  filename: string;
  scale_factor: number;
  angles_deg: [number, number, number];
  rotation_matrix: number[][];
  before_bbox_mm: ScanModelBboxMm;
  after_bbox_mm: ScanModelBboxMm;
  bbox_change: {
    volume_before_mm3: number;
    volume_after_mm3: number;
    volume_reduction_percent: number;
  };
  confidence: "high" | "medium" | "low";
  confidence_label: string;
  is_squat_wide: boolean;
  requires_manual_confirmation: boolean;
  notes: string[];
  method: string;
  base_plane: {
    detected: boolean;
    area_mm2: number;
    area_ratio: number;
    rms_mm: number | null;
    normal: number[] | null;
  };
  principal_extents_mm: {
    major: number;
    middle: number;
    minor: number;
  };
  preview_mesh: ScanPreviewMesh | null;
  persisted: boolean;
}

export interface ScanModelInspectPayload {
  unit: "mm";
  file_path: string;
  filename: string;
  file_format: "stl" | "obj" | "ply";
  format_variant: string;
  file_size_bytes: number;
  vertex_count: number;
  face_count: number;
  scale_factor: number;
  raw_bbox_mm: ScanModelBboxMm;
  raw_scaled_bbox_mm?: ScanModelBboxMm;
  bbox_mm: ScanModelBboxMm;
  pose_rotation_deg?: [number, number, number];
  pose_applied?: boolean;
  unit_check: ScanUnitCheck;
  preview_mesh: ScanPreviewMesh | null;
}

export interface TaskScanModel {
  id: number;
  task_id: number;
  version_no: number;
  is_active: boolean;
  source_filename: string;
  source_path: string;
  stored_path: string;
  file_format: "stl" | "obj" | "ply";
  file_size_bytes: number;
  scanner_model: string;
  vertex_count: number;
  face_count: number;
  unit_scale_factor: number;
  unit_note: string;
  raw_length_x_mm: number;
  raw_width_y_mm: number;
  raw_height_z_mm: number;
  length_x_mm: number;
  width_y_mm: number;
  height_z_mm: number;
  bbox_min_x_mm: number;
  bbox_min_y_mm: number;
  bbox_min_z_mm: number;
  bbox_max_x_mm: number;
  bbox_max_y_mm: number;
  bbox_max_z_mm: number;
  is_demo: boolean;
  imported_at: string;
  updated_at: string;
  pose_rotation_x_deg: number;
  pose_rotation_y_deg: number;
  pose_rotation_z_deg: number;
  pose_source: "none" | "auto" | "manual";
  upright_length_mm: number | null;
  upright_width_mm: number | null;
  upright_height_mm: number | null;
  pose_confirmed_at: string | null;
  is_repaired?: boolean;
  parent_model_id?: number | null;
  repair_summary_json?: string | null;
  repaired_at?: string | null;
}

export interface ScanRepairOptions {
  remove_duplicates_and_degenerates: boolean;
  remove_floating_fragments: boolean;
  fix_normals: boolean;
  fill_holes: boolean;
  fill_open_mouth: boolean;
  max_hole_edges: number;
}

export interface ScanMeshMetrics {
  vertex_count: number;
  welded_vertex_count?: number;
  face_count: number;
  bbox_mm: ScanModelBboxMm;
  is_watertight: boolean;
  boundary_edges: number;
  non_manifold_edges: number;
  is_edge_manifold?: boolean;
  connected_components: number;
  duplicate_faces: number;
  degenerate_faces: number;
  inconsistent_half_edges?: number;
  winding_consistent: boolean;
  outward_normals_ok: boolean;
  signed_volume_mm3: number;
  surface_area_mm2: number;
}

export interface ScanRepairComponentItem {
  index: number;
  role: "main" | "preserved_part" | "removed_fragment";
  action: "kept" | "removed";
  reason_code: string;
  reason: string;
  distance_to_main_mm: number;
  face_ratio: number;
  surface_area_ratio: number;
  vertex_count: number;
  face_count: number;
  bbox_mm: ScanModelBboxMm;
  bbox_max_dim_mm: number;
  bbox_volume_mm3: number;
  surface_area_mm2: number;
  volume_mm3: number;
}

export interface ScanRepairHoleItem {
  index?: number;
  component_index: number;
  is_simple: boolean;
  edge_count: number;
  diameter_mm: number;
  perimeter_mm?: number;
  centroid_mm?: [number, number, number];
  location: "bottom" | "side" | "top" | "unposed";
  location_label: string;
  is_open_mouth: boolean;
  pose_aware_mode?: "confirmed_pose" | "unposed_conservative";
  status?: "filled" | "skipped";
  reason_code?: string;
  reason?: string;
  added_face_count?: number;
  filled_area_mm2?: number;
}

export interface ScanMeshHealthReport {
  unit: "mm";
  file_path: string;
  filename: string;
  metrics: ScanMeshMetrics;
  needs_repair: boolean;
  status_label: string;
  summary_items: string[];
  issues: {
    total_hole_count: number;
    fillable_hole_count: number;
    open_mouth_count: number;
    non_simple_boundary_count: number;
    over_threshold_hole_count: number;
    floating_fragment_count: number;
    preserved_part_count: number;
    duplicate_faces: number;
    degenerate_faces: number;
    winding_issue: boolean;
  };
  components: ScanRepairComponentItem[];
  holes: ScanRepairHoleItem[];
}

export interface ScanRepairDelta {
  vertex_delta: number;
  face_delta: number;
  bbox_delta_mm: {
    length_x_mm: number;
    width_y_mm: number;
    height_z_mm: number;
  };
  removed_duplicate_faces: number;
  removed_degenerate_faces: number;
  removed_fragment_count: number;
  removed_fragment_faces: number;
  preserved_part_count: number;
  filled_hole_count: number;
  skipped_hole_count: number;
  open_mouth_skipped_count: number;
  rollback_hole_count?: number;
  added_hole_faces: number;
  filled_hole_area_mm2: number;
  normals_fixed: boolean;
}

export interface ScanRepairHighlightOverlays {
  filled_holes_mesh: ScanPreviewMesh | null;
  removed_fragments_mesh: ScanPreviewMesh | null;
  before_removed_fragments_mesh: ScanPreviewMesh | null;
}

export interface ScanRepairPreviewPayload {
  unit: "mm";
  persisted: boolean;
  file_path: string;
  filename: string;
  scale_factor: number;
  has_confirmed_pose?: boolean;
  pose_aware_mode?: "confirmed_pose" | "unposed_conservative";
  options: ScanRepairOptions;
  before: ScanMeshMetrics;
  after: ScanMeshMetrics;
  delta: ScanRepairDelta;
  components: ScanRepairComponentItem[];
  holes: ScanRepairHoleItem[];
  warnings: string[];
  preview_mesh: ScanPreviewMesh | null;
  before_preview_mesh: ScanPreviewMesh | null;
  highlight_overlays: ScanRepairHighlightOverlays;
}

export interface DownstreamInvalidationStatus {
  had_pose: boolean;
  had_layer_plan: boolean;
  requires_redo: boolean;
  message: string;
}

export interface PreviewRepairScanModelResponse {
  source_model_id: number;
  preview: ScanRepairPreviewPayload;
  downstream_warning: DownstreamInvalidationStatus;
}

export interface ApplyRepairScanModelResponse extends ScanModelWithPreviewResponse {
  repair_report: ScanRepairPreviewPayload;
  downstream_invalidated: DownstreamInvalidationStatus;
}

export interface RevertRepairScanModelResponse extends ScanModelWithPreviewResponse {
  reverted_from_model_id: number;
  downstream_invalidated: DownstreamInvalidationStatus;
}

export interface MatchingScanModelSummary {
  id: number;
  task_id: number;
  task_code: string;
  artifact_name: string;
  version_no: number;
  source_filename: string;
  imported_at: string;
}

export interface ScanModelInspectResponse {
  inspect: ScanModelInspectPayload;
  matching_models: MatchingScanModelSummary[];
  has_same_name_in_task: boolean;
}

export interface ScanModelWithPreviewResponse {
  model: TaskScanModel;
  inspect: ScanModelInspectPayload;
}

export interface SaveScanModelPoseInput {
  model_id: number;
  rotation_x_deg: number;
  rotation_y_deg: number;
  rotation_z_deg: number;
  source: "auto" | "manual";
  backfill_task_dims?: boolean;
}

export interface TaskDimsBackfillSummary {
  length_mm: number | null;
  width_mm: number | null;
  height_mm: number | null;
  model_mm?: {
    length_x_mm: number;
    width_y_mm: number;
    height_z_mm: number;
  };
}

export interface SaveScanModelPoseResponse extends ScanModelWithPreviewResponse {
  dims_backfilled: boolean;
  task_dims_mm: TaskDimsBackfillSummary | null;
}

export interface ResetScanModelPoseResponse extends ScanModelWithPreviewResponse {
  dims_restored: boolean;
  task_dims_mm: {
    length_mm: number | null;
    width_mm: number | null;
    height_mm: number | null;
  } | null;
}

export interface ApplyThreePointPoseInput {
  model_id: number;
  points_mm: [number, number, number][];
  backfill_task_dims?: boolean;
  /** false previews the upright pose and does not save it. */
  commit?: boolean;
}

export interface ApplyThreePointPoseResponse extends ScanModelWithPreviewResponse {
  angles_deg: [number, number, number];
  plane_normal_current: [number, number, number];
  triangle_area_mm2: number;
  dims_backfilled: boolean;
  task_dims_mm: TaskDimsBackfillSummary | null;
  after_bbox_mm?: ScanModelBboxMm | null;
}

export interface GenerateScanModelLayerPlanInput {
  task_id: number;
  model_id?: number | null;
  material_id?: number | null;
  sheet_thickness_mm: number;
  default_offset_mm: number;
  tolerance_mm?: number;
}

export interface GenerateScanModelLayerPlanResponse {
  plan: LayerPlanResult;
  material_id: number | null;
  project: unknown;
}

export async function generateScanModelLayerPlan(
  input: GenerateScanModelLayerPlanInput
): Promise<GenerateScanModelLayerPlanResponse> {
  return invoke<GenerateScanModelLayerPlanResponse>("generate_scan_model_layer_plan", { input });
}

export interface CreateTaskAndImportScanResponse {
  detail: TaskDetail;
  model: TaskScanModel;
  inspect: ScanModelInspectPayload;
}

export interface ScanWatchConfig {
  enabled: boolean;
  watch_dir: string;
  dir_exists: boolean;
  is_running: boolean;
  supported_extensions: string[];
  last_event_at: string | null;
  last_detected_filename: string | null;
  last_error: string | null;
}

export interface ScanWatchDetectedEvent {
  file_path: string;
  filename: string;
  file_format: "stl" | "obj" | "ply";
  file_size_bytes: number;
  modified_epoch_ms: number;
  event_kind: "created" | "updated";
  matching_models: MatchingScanModelSummary[];
}

export interface DimensionDiffRow {
  key: "length" | "width" | "height";
  label: string;
  axis: "X" | "Y" | "Z";
  model_mm: number;
  task_mm: number | null;
  diff_mm: number | null;
  abs_diff_mm: number | null;
  exceeds_threshold: boolean;
}

export interface DimensionComparisonResult {
  rows: DimensionDiffRow[];
  has_task_dims: boolean;
  has_deviation_warning: boolean;
  max_abs_diff_mm: number | null;
  axis_order_mismatch_hint: boolean;
}

export function computeDimensionComparison(
  modelDims: { length_x_mm: number; width_y_mm: number; height_z_mm: number },
  taskDims: { length_mm: number | null; width_mm: number | null; height_mm: number | null },
  thresholdMm: number = SCAN_DIM_DEVIATION_WARN_MM
): DimensionComparisonResult {
  const specs: Array<{
    key: "length" | "width" | "height";
    label: string;
    axis: "X" | "Y" | "Z";
    modelVal: number;
    taskVal: number | null;
  }> = [
    { key: "length", label: "长 (X)", axis: "X", modelVal: modelDims.length_x_mm, taskVal: taskDims.length_mm },
    { key: "width", label: "宽 (Y)", axis: "Y", modelVal: modelDims.width_y_mm, taskVal: taskDims.width_mm },
    { key: "height", label: "高 (Z)", axis: "Z", modelVal: modelDims.height_z_mm, taskVal: taskDims.height_mm },
  ];

  let maxAbs: number | null = null;
  let hasTaskDims = false;

  const rows: DimensionDiffRow[] = specs.map((s) => {
    const validTask =
      s.taskVal !== null && s.taskVal !== undefined && Number.isFinite(s.taskVal) && s.taskVal > 0
        ? s.taskVal
        : null;
    if (validTask !== null) {
      hasTaskDims = true;
    }
    const diff = validTask !== null ? Number((s.modelVal - validTask).toFixed(2)) : null;
    const absDiff = diff !== null ? Math.abs(diff) : null;
    if (absDiff !== null) {
      maxAbs = maxAbs === null ? absDiff : Math.max(maxAbs, absDiff);
    }
    return {
      key: s.key,
      label: s.label,
      axis: s.axis,
      model_mm: Number(s.modelVal.toFixed(2)),
      task_mm: validTask !== null ? Number(validTask.toFixed(2)) : null,
      diff_mm: diff,
      abs_diff_mm: absDiff,
      exceeds_threshold: absDiff !== null && absDiff > thresholdMm,
    };
  });

  const hasDeviationWarning = rows.some((r) => r.exceeds_threshold);

  let axisOrderMismatchHint = false;
  if (
    hasDeviationWarning &&
    taskDims.length_mm !== null &&
    taskDims.width_mm !== null &&
    taskDims.height_mm !== null &&
    taskDims.length_mm > 0 &&
    taskDims.width_mm > 0 &&
    taskDims.height_mm > 0
  ) {
    const mSorted = [modelDims.length_x_mm, modelDims.width_y_mm, modelDims.height_z_mm].sort((a, b) => a - b);
    const tSorted = [taskDims.length_mm, taskDims.width_mm, taskDims.height_mm].sort((a, b) => a - b);
    const sortedMaxDiff = Math.max(
      Math.abs(mSorted[0] - tSorted[0]),
      Math.abs(mSorted[1] - tSorted[1]),
      Math.abs(mSorted[2] - tSorted[2])
    );
    if (sortedMaxDiff <= thresholdMm) {
      axisOrderMismatchHint = true;
    }
  }

  return {
    rows,
    has_task_dims: hasTaskDims,
    has_deviation_warning: hasDeviationWarning,
    max_abs_diff_mm: maxAbs,
    axis_order_mismatch_hint: axisOrderMismatchHint,
  };
}

export function formatScanBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export async function pickScanModelFile(): Promise<string | null> {
  return invoke<string | null>("pick_scan_model_file");
}

export async function pickScanWatchDirectory(): Promise<string | null> {
  return invoke<string | null>("pick_scan_watch_directory");
}

export async function inspectScanModelFile(params: {
  filePath: string;
  scaleFactor?: number;
  taskId?: number | null;
  includePreview?: boolean;
}): Promise<ScanModelInspectResponse> {
  return invoke<ScanModelInspectResponse>("inspect_scan_model_file", {
    filePath: params.filePath,
    scaleFactor: params.scaleFactor ?? 1.0,
    taskId: params.taskId ?? null,
    includePreview: params.includePreview ?? true,
  });
}

export async function importTaskScanModel(input: {
  task_id: number;
  file_path: string;
  scale_factor?: number;
  unit_note?: string;
  scanner_model?: string;
  conflict_mode?: "new_version" | "overwrite";
  is_demo?: boolean;
}): Promise<ScanModelWithPreviewResponse> {
  return invoke<ScanModelWithPreviewResponse>("import_task_scan_model", { input });
}

export async function importDemoBottleScanModel(
  taskId: number,
  conflictMode: "new_version" | "overwrite" = "new_version"
): Promise<ScanModelWithPreviewResponse> {
  return invoke<ScanModelWithPreviewResponse>("import_demo_bottle_scan_model", {
    taskId,
    conflictMode,
  });
}

export async function listTaskScanModels(taskId: number): Promise<TaskScanModel[]> {
  const res = await invoke<TaskScanModel[] | null>("list_task_scan_models", { taskId });
  return Array.isArray(res) ? res : [];
}

export async function loadScanModelPreview(modelId: number): Promise<ScanModelWithPreviewResponse> {
  return invoke<ScanModelWithPreviewResponse>("load_scan_model_preview", { modelId });
}

export async function setActiveTaskScanModel(
  taskId: number,
  modelId: number
): Promise<TaskScanModel> {
  return invoke<TaskScanModel>("set_active_task_scan_model", { taskId, modelId });
}

export async function deleteTaskScanModel(modelId: number): Promise<void> {
  await invoke<void>("delete_task_scan_model", { modelId });
}

export async function createTaskAndImportScanModel(input: {
  file_path: string;
  artifact_name: string;
  task_code: string;
  artifact_type?: string;
  scale_factor?: number;
  unit_note?: string;
  scanner_model?: string;
  notes?: string;
}): Promise<CreateTaskAndImportScanResponse> {
  return invoke<CreateTaskAndImportScanResponse>("create_task_and_import_scan_model", { input });
}

export async function getScanWatchConfig(): Promise<ScanWatchConfig | null> {
  const res = await invoke<ScanWatchConfig | null>("get_scan_watch_config");
  return res && typeof res === "object" ? res : null;
}

export async function saveScanWatchConfig(input: {
  enabled: boolean;
  watch_dir: string;
}): Promise<ScanWatchConfig> {
  return invoke<ScanWatchConfig>("save_scan_watch_config", { input });
}

/**
 * Subscribe to `scan-watch-file-detected` from the Rust folder watcher.
 * Also supports a DOM CustomEvent fallback (`packstudio:scan-watch-detected`) for automated E2E tests.
 */
export async function listenScanWatchDetected(
  handler: (event: ScanWatchDetectedEvent) => void
): Promise<() => void> {
  const cleanups: Array<() => void> = [];

  if (typeof window !== "undefined") {
    const domListener = (ev: Event) => {
      const detail = (ev as CustomEvent<ScanWatchDetectedEvent>).detail;
      if (detail && typeof detail.file_path === "string" && typeof detail.filename === "string") {
        handler(detail);
      }
    };
    window.addEventListener("packstudio:scan-watch-detected", domListener);
    cleanups.push(() => window.removeEventListener("packstudio:scan-watch-detected", domListener));
  }

  if (
    typeof window !== "undefined" &&
    (window as unknown as { __TAURI_EVENT_PLUGIN_INTERNALS__?: unknown })
      .__TAURI_EVENT_PLUGIN_INTERNALS__
  ) {
    try {
      const rawUnlisten = await listen<ScanWatchDetectedEvent>(
        "scan-watch-file-detected",
        (event) => {
          if (event.payload && typeof event.payload.file_path === "string") {
            handler(event.payload);
          }
        }
      );
      cleanups.push(() => {
        try {
          rawUnlisten();
        } catch {
          // ignore cleanup errors outside Tauri runtime
        }
      });
    } catch {
      // Non-fatal outside Tauri runtime
    }
  }

  return () => {
    for (const fn of cleanups) {
      fn();
    }
  };
}


export function effectiveModelDims(model: {
  pose_source?: string;
  upright_length_mm?: number | null;
  upright_width_mm?: number | null;
  upright_height_mm?: number | null;
  length_x_mm: number;
  width_y_mm: number;
  height_z_mm: number;
}): { length_x_mm: number; width_y_mm: number; height_z_mm: number } {
  if (
    model.pose_source &&
    model.pose_source !== "none" &&
    typeof model.upright_length_mm === "number" &&
    typeof model.upright_width_mm === "number" &&
    typeof model.upright_height_mm === "number"
  ) {
    return {
      length_x_mm: model.upright_length_mm,
      width_y_mm: model.upright_width_mm,
      height_z_mm: model.upright_height_mm,
    };
  }
  return {
    length_x_mm: model.length_x_mm,
    width_y_mm: model.width_y_mm,
    height_z_mm: model.height_z_mm,
  };
}

export function effectiveModelBbox(model: {
  pose_source?: string;
  upright_length_mm?: number | null;
  upright_width_mm?: number | null;
  upright_height_mm?: number | null;
  length_x_mm: number;
  width_y_mm: number;
  height_z_mm: number;
  bbox_min_x_mm: number;
  bbox_min_y_mm: number;
  bbox_min_z_mm: number;
  bbox_max_x_mm: number;
  bbox_max_y_mm: number;
  bbox_max_z_mm: number;
}): ScanModelBboxMm {
  const d = effectiveModelDims(model);
  if (d.length_x_mm === model.length_x_mm && d.width_y_mm === model.width_y_mm && d.height_z_mm === model.height_z_mm) {
    return {
      min_x_mm: model.bbox_min_x_mm,
      min_y_mm: model.bbox_min_y_mm,
      min_z_mm: model.bbox_min_z_mm,
      max_x_mm: model.bbox_max_x_mm,
      max_y_mm: model.bbox_max_y_mm,
      max_z_mm: model.bbox_max_z_mm,
      ...d,
    };
  }
  return {
    min_x_mm: -d.length_x_mm / 2,
    min_y_mm: -d.width_y_mm / 2,
    min_z_mm: 0,
    max_x_mm: d.length_x_mm / 2,
    max_y_mm: d.width_y_mm / 2,
    max_z_mm: d.height_z_mm,
    ...d,
  };
}

export async function suggestScanModelPose(modelId: number): Promise<ScanModelPoseSuggestion> {
  return invoke<ScanModelPoseSuggestion>("suggest_scan_model_pose", { modelId });
}

export async function saveScanModelPose(
  input: SaveScanModelPoseInput
): Promise<SaveScanModelPoseResponse> {
  return invoke<SaveScanModelPoseResponse>("save_scan_model_pose", { input });
}

export async function applyScanModelThreePointPose(
  input: ApplyThreePointPoseInput
): Promise<ApplyThreePointPoseResponse> {
  return invoke<ApplyThreePointPoseResponse>("apply_scan_model_three_point_pose", { input });
}

export async function resetScanModelPose(
  modelId: number,
  actor?: string
): Promise<ResetScanModelPoseResponse> {
  return invoke<ResetScanModelPoseResponse>("reset_scan_model_pose", {
    modelId,
    actor: actor ?? null,
  });
}

export async function inspectScanModelHealth(modelId: number): Promise<ScanMeshHealthReport | null> {
  const res = await invoke<ScanMeshHealthReport | null>("inspect_scan_model_health", { modelId });
  return res && typeof res === "object" ? res : null;
}

export async function previewRepairScanModel(input: {
  model_id: number;
  options?: Partial<ScanRepairOptions>;
}): Promise<PreviewRepairScanModelResponse> {
  return invoke<PreviewRepairScanModelResponse>("preview_repair_scan_model", { input });
}

export async function applyRepairScanModel(input: {
  model_id: number;
  options?: Partial<ScanRepairOptions>;
}): Promise<ApplyRepairScanModelResponse> {
  return invoke<ApplyRepairScanModelResponse>("apply_repair_scan_model", { input });
}

export async function revertScanModelRepair(
  modelId: number
): Promise<RevertRepairScanModelResponse> {
  return invoke<RevertRepairScanModelResponse>("revert_scan_model_repair", { modelId });
}

// ---------------------------------------------------------------------------
// Pose rotation helpers (must stay identical to sidecar R = Rz @ Ry @ Rx)
// ---------------------------------------------------------------------------

export type Matrix3 = [number, number, number, number, number, number, number, number, number];

export function rotationMatrixFromXyzDeg(angles: [number, number, number]): Matrix3 {
  const [rxDeg, ryDeg, rzDeg] = angles;
  const rx = (rxDeg * Math.PI) / 180;
  const ry = (ryDeg * Math.PI) / 180;
  const rz = (rzDeg * Math.PI) / 180;
  const cx = Math.cos(rx);
  const sx = Math.sin(rx);
  const cy = Math.cos(ry);
  const sy = Math.sin(ry);
  const cz = Math.cos(rz);
  const sz = Math.sin(rz);
  // Rz @ Ry @ Rx, row-major
  return [
    cz * cy,
    cz * sy * sx - sz * cx,
    cz * sy * cx + sz * sx,
    sz * cy,
    sz * sy * sx + cz * cx,
    sz * sy * cx - cz * sx,
    -sy,
    cy * sx,
    cy * cx,
  ];
}

export function transposeMatrix3(m: Matrix3): Matrix3 {
  return [m[0], m[3], m[6], m[1], m[4], m[7], m[2], m[5], m[8]];
}

export function multiplyMatrix3(a: Matrix3, b: Matrix3): Matrix3 {
  const out = new Array<number>(9).fill(0);
  for (let r = 0; r < 3; r++) {
    for (let c = 0; c < 3; c++) {
      out[r * 3 + c] =
        a[r * 3] * b[c] + a[r * 3 + 1] * b[3 + c] + a[r * 3 + 2] * b[6 + c];
    }
  }
  return out as Matrix3;
}

/**
 * Preview meshes returned from backend already include the saved pose rotation.
 * Delta rotation transforms saved pose -> draft pose: R_draft @ R_saved^T.
 */
export function computePoseDeltaMatrix(
  draftAngles: [number, number, number],
  savedAngles: [number, number, number]
): Matrix3 {
  const rDraft = rotationMatrixFromXyzDeg(draftAngles);
  const rSaved = rotationMatrixFromXyzDeg(savedAngles);
  return multiplyMatrix3(rDraft, transposeMatrix3(rSaved));
}

const decodedPreviewVertices = new WeakMap<ScanPreviewMesh, Float32Array>();

function decodePreviewVerts(mesh: ScanPreviewMesh): Float32Array {
  const cached = decodedPreviewVertices.get(mesh);
  if (cached) return cached;
  const binary = window.atob(mesh.vertices_f32_b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  const verts = new Float32Array(bytes.buffer);
  decodedPreviewVertices.set(mesh, verts);
  return verts;
}

export function computeRotatedPreviewBbox(
  mesh: ScanPreviewMesh | null | undefined,
  deltaMatrix: Matrix3
): ScanModelBboxMm | null {
  if (!mesh) return null;
  const verts = decodePreviewVerts(mesh);
  const count = Math.floor(verts.length / 3);
  if (count <= 0) return null;
  const m = deltaMatrix;
  let minX = Infinity;
  let minY = Infinity;
  let minZ = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  let maxZ = -Infinity;
  for (let i = 0; i < count; i++) {
    const x = verts[i * 3];
    const y = verts[i * 3 + 1];
    const z = verts[i * 3 + 2];
    const rx = m[0] * x + m[1] * y + m[2] * z;
    const ry = m[3] * x + m[4] * y + m[5] * z;
    const rz = m[6] * x + m[7] * y + m[8] * z;
    if (rx < minX) minX = rx;
    if (rx > maxX) maxX = rx;
    if (ry < minY) minY = ry;
    if (ry > maxY) maxY = ry;
    if (rz < minZ) minZ = rz;
    if (rz > maxZ) maxZ = rz;
  }
  const lx = maxX - minX;
  const wy = maxY - minY;
  const hz = maxZ - minZ;
  // Recenter XY and put base at Z=0 for display consistency.
  const ox = -(minX + maxX) * 0.5;
  const oy = -(minY + maxY) * 0.5;
  const oz = -minZ;
  return {
    min_x_mm: Number((minX + ox).toFixed(3)),
    min_y_mm: Number((minY + oy).toFixed(3)),
    min_z_mm: Number((minZ + oz).toFixed(3)),
    max_x_mm: Number((maxX + ox).toFixed(3)),
    max_y_mm: Number((maxY + oy).toFixed(3)),
    max_z_mm: Number((maxZ + oz).toFixed(3)),
    length_x_mm: Number(lx.toFixed(3)),
    width_y_mm: Number(wy.toFixed(3)),
    height_z_mm: Number(hz.toFixed(3)),
  };
}
