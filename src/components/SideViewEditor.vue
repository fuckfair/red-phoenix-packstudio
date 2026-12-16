<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import ActionButton from "./ActionButton.vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import { runAsyncTask } from "../lib/asyncTask";
import {
  calibrateCaptureScale,
  clearCaptureViewPhoto,
  extractViewContour,
  importCaptureViewPhoto,
  readCaptureViewPhotoObjectUrl,
  refitCaptureManualContour,
  type BezierSegmentMm,
  type CaptureProject,
  type ContourExtractionResult,
  type ForegroundMode,
  type HeightProfileResult,
  type ProfileWidthSample,
  type SideCalibrationReference,
  type SideViewKind,
  type SideViewStateStored,
} from "../lib/tauri";

const PREVIEW_MAX_DIM_PX = 1200;
const DOUBLE_CLICK_MS = 380;
const MAX_NODE_HISTORY = 30;

const props = defineProps<{
  projectId: number | null;
  viewKind: SideViewKind;
  photoFilename: string | null;
  photoWidthPx: number;
  photoHeightPx: number;
  state: SideViewStateStored;
  profileResult: HeightProfileResult | null;
  isTaskLocked: boolean;
}>();

const emit = defineEmits<{
  (e: "update:state", next: SideViewStateStored): void;
  (e: "photo-updated", project: CaptureProject): void;
  (e: "contour-changed"): void;
  (e: "back-to-top"): void;
}>();

const viewTitle = computed(() => (props.viewKind === "front" ? "正面视图（长向 X 剖面）" : "侧面视图（宽向 Y 剖面）"));
const viewShort = computed(() => (props.viewKind === "front" ? "正面" : "侧面"));
const axisDesc = computed(() =>
  props.viewKind === "front"
    ? "水平方向对应俯视图长向（X），提取每层长向缩放比"
    : "水平方向对应俯视图宽向（Y），提取每层宽向缩放比"
);

const photoUrl = ref<string | null>(null);
const photoLoading = ref(false);
const fileInputRef = ref<HTMLInputElement | null>(null);
const dragOverCanvas = ref(false);

const calibratingMode = ref(false);
const calibratingBusy = ref(false);
const extracting = ref(false);
const errorMessage = ref<string | null>(null);
const showProfileSlices = ref(true);

// Node dragging & undo/redo state (matching top-view node editing UX)
const draggingNodePointsMm = ref<[number, number][] | null>(null);
const activeDragNodeIndex = ref<number | null>(null);
const nodeUndoStack = ref<([number, number][] | null)[]>([]);
const nodeRedoStack = ref<([number, number][] | null)[]>([]);
let lastNodeClick: { index: number; time: number } | null = null;
let computeSeq = 0;
let sliderTimer: ReturnType<typeof setTimeout> | null = null;

// Viewport pan & zoom
const viewportRef = ref<HTMLDivElement | null>(null);
const zoomScale = ref(1);
const panX = ref(0);
const panY = ref(0);
const cursorImgPx = ref<[number, number] | null>(null);

type DragState =
  | { kind: "none" }
  | {
      kind: "pan-or-click";
      pointerId: number;
      startClientX: number;
      startClientY: number;
      startPanX: number;
      startPanY: number;
      moved: boolean;
    }
  | { kind: "cal-handle"; pointerId: number; handle: "p1" | "p2" }
  | {
      kind: "contour-node";
      pointerId: number;
      nodeIndex: number;
      moved: boolean;
      startClientX: number;
      startClientY: number;
      startNodes: [number, number][];
    };

const dragState = ref<DragState>({ kind: "none" });

const hasPhoto = computed(() => Boolean(props.photoFilename && props.photoWidthPx > 0 && props.photoHeightPx > 0));
const isCalibrated = computed(() => props.state.px_per_mm !== null && props.state.px_per_mm > 0);
const isManualEdited = computed(
  () => Boolean(props.state.manual_control_points_mm && props.state.manual_control_points_mm.length >= 3)
);

const pixelDist = computed<number | null>(() => {
  const { p1_px, p2_px } = props.state;
  if (!p1_px || !p2_px) return null;
  return Math.hypot(p2_px[0] - p1_px[0], p2_px[1] - p1_px[1]);
});

const zoomPercent = computed(() => Math.round(zoomScale.value * 100));

const cursorMm = computed<[number, number] | null>(() => {
  if (!cursorImgPx.value || !props.state.px_per_mm) return null;
  return [cursorImgPx.value[0] / props.state.px_per_mm, cursorImgPx.value[1] / props.state.px_per_mm];
});

const editableNodesMm = computed<[number, number][]>(() => {
  if (draggingNodePointsMm.value) return draggingNodePointsMm.value;
  if (props.state.manual_control_points_mm && props.state.manual_control_points_mm.length >= 3) {
    return props.state.manual_control_points_mm;
  }
  return props.state.contour_result?.base_contour.control_points_mm ?? [];
});

const showDraggableNodes = computed(
  () =>
    !props.isTaskLocked &&
    props.state.edit_nodes_mode &&
    !calibratingMode.value &&
    Boolean(props.state.contour_result) &&
    isCalibrated.value &&
    editableNodesMm.value.length >= 3
);

function cloneNodes(nodes: [number, number][]): [number, number][] {
  return nodes.map(([x, y]) => [x, y]);
}

function patchState(partial: Partial<SideViewStateStored>): void {
  emit("update:state", {
    ...props.state,
    ...partial,
  });
}

function bezierSegmentsToSvgPath(segments: BezierSegmentMm[], pxPerMm: number): string {
  if (segments.length === 0) return "";
  const parts: string[] = [];
  const first = segments[0][0];
  parts.push(`M ${(first[0] * pxPerMm).toFixed(2)} ${(first[1] * pxPerMm).toFixed(2)}`);
  for (const [, c1, c2, p3] of segments) {
    parts.push(
      `C ${(c1[0] * pxPerMm).toFixed(2)} ${(c1[1] * pxPerMm).toFixed(2)}, ${(c2[0] * pxPerMm).toFixed(2)} ${(c2[1] * pxPerMm).toFixed(2)}, ${(p3[0] * pxPerMm).toFixed(2)} ${(p3[1] * pxPerMm).toFixed(2)}`
    );
  }
  parts.push("Z");
  return parts.join(" ");
}

const baseSvgPath = computed(() => {
  const res = props.state.contour_result;
  if (!res) return "";
  return bezierSegmentsToSvgPath(res.base_contour.bezier_segments_mm, res.px_per_mm);
});

const draggingPolygonSvgPoints = computed(() => {
  const pts = draggingNodePointsMm.value;
  const scale = props.state.px_per_mm;
  if (!pts || !scale || pts.length < 3) return "";
  return pts.map(([x, y]) => `${(x * scale).toFixed(2)},${(y * scale).toFixed(2)}`).join(" ");
});

const profileSamples = computed<ProfileWidthSample[]>(() => {
  if (!props.profileResult || !props.profileResult.success) return [];
  return props.viewKind === "front"
    ? props.profileResult.front_profile_samples
    : props.profileResult.side_profile_samples;
});

function imageToViewport(imgX: number, imgY: number): { left: number; top: number } {
  return {
    left: panX.value + imgX * zoomScale.value,
    top: panY.value + imgY * zoomScale.value,
  };
}

const p1Screen = computed(() => (props.state.p1_px ? imageToViewport(props.state.p1_px[0], props.state.p1_px[1]) : null));
const p2Screen = computed(() => (props.state.p2_px ? imageToViewport(props.state.p2_px[0], props.state.p2_px[1]) : null));
const calLabelScreen = computed(() => {
  if (!props.state.p1_px || !props.state.p2_px) return null;
  return imageToViewport(
    0.5 * (props.state.p1_px[0] + props.state.p2_px[0]),
    0.5 * (props.state.p1_px[1] + props.state.p2_px[1])
  );
});

const contourNodesScreen = computed(() => {
  if (!showDraggableNodes.value || !props.state.px_per_mm) return [];
  const scale = props.state.px_per_mm;
  return editableNodesMm.value.map(([xMm, yMm], index) => {
    const pos = imageToViewport(xMm * scale, yMm * scale);
    return { index, left: pos.left, top: pos.top, xMm, yMm };
  });
});

const bboxScreen = computed(() => {
  const res = props.state.contour_result;
  if (!res || draggingNodePointsMm.value) return null;
  const b = res.base_contour.bbox_mm;
  const s = res.px_per_mm;
  return {
    topCenter: imageToViewport(((b.min_x_mm + b.max_x_mm) / 2) * s, b.min_y_mm * s),
    leftCenter: imageToViewport(b.min_x_mm * s, ((b.min_y_mm + b.max_y_mm) / 2) * s),
    widthMm: b.width_mm,
    heightMm: b.height_mm,
  };
});

function revokePhotoUrl(): void {
  if (photoUrl.value) {
    URL.revokeObjectURL(photoUrl.value);
    photoUrl.value = null;
  }
}

function fitToViewport(): void {
  const el = viewportRef.value;
  if (!el || !hasPhoto.value) return;
  const pad = 28;
  const availW = Math.max(80, el.clientWidth - pad * 2);
  const availH = Math.max(80, el.clientHeight - pad * 2);
  const fit = Math.min(availW / props.photoWidthPx, availH / props.photoHeightPx, 2.5);
  zoomScale.value = Math.max(0.08, fit);
  panX.value = (el.clientWidth - props.photoWidthPx * zoomScale.value) / 2;
  panY.value = (el.clientHeight - props.photoHeightPx * zoomScale.value) / 2;
}

async function loadPhotoBytes(): Promise<void> {
  revokePhotoUrl();
  if (!props.projectId || !hasPhoto.value) return;
  photoLoading.value = true;
  try {
    photoUrl.value = await readCaptureViewPhotoObjectUrl(
      props.projectId,
      props.viewKind,
      props.photoFilename
    );
    await nextTick();
    fitToViewport();
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    photoLoading.value = false;
  }
}

watch(
  () => [props.projectId, props.viewKind, props.photoFilename, props.photoWidthPx, props.photoHeightPx],
  () => {
    nodeUndoStack.value = [];
    nodeRedoStack.value = [];
    draggingNodePointsMm.value = null;
    activeDragNodeIndex.value = null;
    errorMessage.value = null;
    calibratingMode.value = hasPhoto.value && !isCalibrated.value;
    void loadPhotoBytes();
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  revokePhotoUrl();
  if (sliderTimer !== null) clearTimeout(sliderTimer);
});

function zoomByFactor(factor: number, centerClient?: { x: number; y: number }): void {
  const el = viewportRef.value;
  if (!el || !hasPhoto.value) return;
  const rect = el.getBoundingClientRect();
  const cx = centerClient ? centerClient.x - rect.left : el.clientWidth / 2;
  const cy = centerClient ? centerClient.y - rect.top : el.clientHeight / 2;
  const prev = zoomScale.value;
  const next = Math.max(0.08, Math.min(12, prev * factor));
  const imgX = (cx - panX.value) / prev;
  const imgY = (cy - panY.value) / prev;
  zoomScale.value = next;
  panX.value = cx - imgX * next;
  panY.value = cy - imgY * next;
}

function handleWheel(event: WheelEvent): void {
  if (!hasPhoto.value) return;
  event.preventDefault();
  zoomByFactor(event.deltaY < 0 ? 1.15 : 1 / 1.15, { x: event.clientX, y: event.clientY });
}

function clientToImagePx(clientX: number, clientY: number): [number, number] | null {
  const el = viewportRef.value;
  if (!el || !hasPhoto.value) return null;
  const rect = el.getBoundingClientRect();
  return [
    (clientX - rect.left - panX.value) / zoomScale.value,
    (clientY - rect.top - panY.value) / zoomScale.value,
  ];
}

function clampToImage(pt: [number, number]): [number, number] {
  return [
    Math.max(0, Math.min(props.photoWidthPx, pt[0])),
    Math.max(0, Math.min(props.photoHeightPx, pt[1])),
  ];
}

function triggerFilePicker(): void {
  if (props.isTaskLocked) {
    errorMessage.value = "当前任务已定稿锁定，不能更换视图照片；请先新建版本。";
    return;
  }
  fileInputRef.value?.click();
}

async function handleSelectedFile(file: File): Promise<void> {
  if (!props.projectId || photoLoading.value) return;
  if (props.isTaskLocked) {
    errorMessage.value = "当前任务已定稿锁定，不能导入或更换照片。";
    return;
  }
  const lower = file.name.toLowerCase();
  if (!lower.endsWith(".jpg") && !lower.endsWith(".jpeg") && !lower.endsWith(".png")) {
    errorMessage.value = "仅支持导入 JPG / PNG 格式照片。";
    return;
  }
  photoLoading.value = true;
  errorMessage.value = null;
  try {
    await runAsyncTask(
      {
        key: `capture:import-${props.viewKind}`,
        label: `正在导入${viewShort.value}视图照片…`,
        errorTitle: `${viewShort.value}照片导入失败`,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const { project, inspect } = await importCaptureViewPhoto(
          props.projectId!,
          props.viewKind,
          file
        );
        patchState({
          p1_px: null,
          p2_px: null,
          px_per_mm: null,
          threshold_value: inspect.suggested_threshold ?? 128,
          foreground_mode: "auto",
          contour_result: null,
          manual_control_points_mm: null,
        });
        nodeUndoStack.value = [];
        nodeRedoStack.value = [];
        calibratingMode.value = true;
        emit("photo-updated", project);
        emit("contour-changed");
      }
    );
  } finally {
    photoLoading.value = false;
  }
}

function onFileInputChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (file) void handleSelectedFile(file);
}

function onCanvasDrop(event: DragEvent): void {
  event.preventDefault();
  dragOverCanvas.value = false;
  const file = event.dataTransfer?.files?.[0];
  if (file) void handleSelectedFile(file);
}

async function handleClearPhoto(): Promise<void> {
  if (!props.projectId || props.isTaskLocked) return;
  errorMessage.value = null;
  try {
    const project = await clearCaptureViewPhoto(props.projectId, props.viewKind);
    patchState({
      p1_px: null,
      p2_px: null,
      px_per_mm: null,
      contour_result: null,
      manual_control_points_mm: null,
    });
    emit("photo-updated", project);
    emit("contour-changed");
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  }
}

async function runCalibrateAndExtract(
  p1Override?: [number, number] | null,
  p2Override?: [number, number] | null,
  lenOverride?: number
): Promise<void> {
  const p1 = p1Override !== undefined ? p1Override : props.state.p1_px;
  const p2 = p2Override !== undefined ? p2Override : props.state.p2_px;
  const lenMm = lenOverride !== undefined ? lenOverride : Number(props.state.calibration_length_mm);
  if (!props.projectId || !p1 || !p2 || !Number.isFinite(lenMm) || lenMm <= 0) return;

  calibratingBusy.value = true;
  errorMessage.value = null;
  try {
    const cal = await calibrateCaptureScale(p1, p2, lenMm);
    const nextState: SideViewStateStored = {
      ...props.state,
      p1_px: p1,
      p2_px: p2,
      calibration_length_mm: lenMm,
      px_per_mm: cal.px_per_mm,
      manual_control_points_mm: null,
    };
    emit("update:state", nextState);
    calibratingMode.value = false;
    await runExtractContour(false, nextState);
  } catch (err) {
    errorMessage.value = err instanceof Error ? err.message : String(err);
  } finally {
    calibratingBusy.value = false;
  }
}

async function runExtractContour(
  preview = false,
  stateOverride?: SideViewStateStored
): Promise<void> {
  const st = stateOverride ?? props.state;
  if (!props.projectId || !hasPhoto.value || !st.px_per_mm || st.px_per_mm <= 0) return;
  const mySeq = ++computeSeq;
  extracting.value = true;
  errorMessage.value = null;
  try {
    const res = await extractViewContour({
      projectId: props.projectId,
      viewKind: props.viewKind,
      pxPerMm: st.px_per_mm,
      threshold: Math.max(0, Math.min(255, Math.round(Number(st.threshold_value) || 128))),
      foregroundMode: st.foreground_mode,
      toleranceMm: Math.max(0.05, Number(st.tolerance_mm) || 0.5),
      previewMaxDim: preview ? PREVIEW_MAX_DIM_PX : null,
    });
    if (mySeq !== computeSeq) return;
    emit("update:state", {
      ...st,
      contour_result: res,
      manual_control_points_mm: null,
    });
    emit("contour-changed");
  } catch (err) {
    if (mySeq === computeSeq) {
      errorMessage.value = err instanceof Error ? err.message : String(err);
    }
  } finally {
    if (mySeq === computeSeq) extracting.value = false;
  }
}

async function runManualRefit(nodes: [number, number][]): Promise<void> {
  const st = props.state;
  if (!st.px_per_mm || nodes.length < 3) return;
  const mySeq = ++computeSeq;
  extracting.value = true;
  errorMessage.value = null;
  try {
    const resolvedMode =
      st.contour_result?.resolved_foreground_mode ??
      (st.foreground_mode === "light" ? "light" : "dark");
    const res: ContourExtractionResult = await refitCaptureManualContour({
      controlPointsMm: nodes,
      pxPerMm: st.px_per_mm,
      imageWidthPx: props.photoWidthPx,
      imageHeightPx: props.photoHeightPx,
      threshold: Math.max(0, Math.min(255, Math.round(Number(st.threshold_value) || 128))),
      foregroundMode: st.foreground_mode,
      resolvedForegroundMode: resolvedMode,
      offsetMm: 0.0,
      toleranceMm: Math.max(0.05, Number(st.tolerance_mm) || 0.5),
    });
    if (mySeq !== computeSeq) return;
    emit("update:state", {
      ...st,
      contour_result: res,
      manual_control_points_mm: res.base_contour.control_points_mm,
    });
    emit("contour-changed");
  } catch (err) {
    if (mySeq === computeSeq) {
      errorMessage.value = err instanceof Error ? err.message : String(err);
    }
  } finally {
    if (mySeq === computeSeq) extracting.value = false;
  }
}

function pushUndo(): void {
  nodeUndoStack.value = [
    ...nodeUndoStack.value.slice(-(MAX_NODE_HISTORY - 1)),
    props.state.manual_control_points_mm ? cloneNodes(props.state.manual_control_points_mm) : null,
  ];
  nodeRedoStack.value = [];
}

async function undoNodeEdit(): Promise<void> {
  if (nodeUndoStack.value.length === 0) return;
  const prev = nodeUndoStack.value[nodeUndoStack.value.length - 1];
  nodeUndoStack.value = nodeUndoStack.value.slice(0, -1);
  nodeRedoStack.value = [
    ...nodeRedoStack.value,
    props.state.manual_control_points_mm ? cloneNodes(props.state.manual_control_points_mm) : null,
  ];
  if (prev && prev.length >= 3) {
    await runManualRefit(cloneNodes(prev));
  } else {
    patchState({ manual_control_points_mm: null });
    await runExtractContour(false);
  }
}

async function resetManualEdits(): Promise<void> {
  if (!isManualEdited.value) return;
  pushUndo();
  const next = { ...props.state, manual_control_points_mm: null };
  emit("update:state", next);
  await runExtractContour(false, next);
}

function onViewportPointerDown(event: PointerEvent): void {
  if (!hasPhoto.value || (event.button !== 0 && event.button !== 1)) return;
  const el = viewportRef.value;
  if (!el) return;
  el.setPointerCapture(event.pointerId);
  dragState.value = {
    kind: "pan-or-click",
    pointerId: event.pointerId,
    startClientX: event.clientX,
    startClientY: event.clientY,
    startPanX: panX.value,
    startPanY: panY.value,
    moved: false,
  };
}

function onHandlePointerDown(handle: "p1" | "p2", event: PointerEvent): void {
  if (!hasPhoto.value || event.button !== 0 || props.isTaskLocked) return;
  event.stopPropagation();
  viewportRef.value?.setPointerCapture(event.pointerId);
  dragState.value = { kind: "cal-handle", pointerId: event.pointerId, handle };
}

function onContourNodePointerDown(nodeIndex: number, event: PointerEvent): void {
  if (!showDraggableNodes.value || event.button !== 0) return;
  event.stopPropagation();
  const now = performance.now();
  const isDouble =
    event.detail >= 2 ||
    (lastNodeClick !== null && lastNodeClick.index === nodeIndex && now - lastNodeClick.time <= DOUBLE_CLICK_MS);
  if (isDouble) {
    lastNodeClick = null;
    dragState.value = { kind: "none" };
    event.preventDefault();
    const current = editableNodesMm.value;
    if (current.length > 3) {
      pushUndo();
      const updated = current.filter((_, i) => i !== nodeIndex).map(([x, y]): [number, number] => [x, y]);
      void runManualRefit(updated);
    }
    return;
  }
  lastNodeClick = { index: nodeIndex, time: now };
  dragState.value = {
    kind: "contour-node",
    pointerId: event.pointerId,
    nodeIndex,
    moved: false,
    startClientX: event.clientX,
    startClientY: event.clientY,
    startNodes: cloneNodes(editableNodesMm.value),
  };
}

function onViewportPointerMove(event: PointerEvent): void {
  if (!hasPhoto.value) return;
  const imgPt = clientToImagePx(event.clientX, event.clientY);
  if (imgPt && imgPt[0] >= 0 && imgPt[0] <= props.photoWidthPx && imgPt[1] >= 0 && imgPt[1] <= props.photoHeightPx) {
    cursorImgPx.value = imgPt;
  } else {
    cursorImgPx.value = null;
  }

  const drag = dragState.value;
  if (drag.kind === "pan-or-click") {
    const dx = event.clientX - drag.startClientX;
    const dy = event.clientY - drag.startClientY;
    if (!drag.moved && Math.hypot(dx, dy) >= 4) drag.moved = true;
    if (drag.moved) {
      panX.value = drag.startPanX + dx;
      panY.value = drag.startPanY + dy;
    }
  } else if (drag.kind === "cal-handle" && imgPt) {
    const clamped = clampToImage(imgPt);
    patchState(drag.handle === "p1" ? { p1_px: clamped } : { p2_px: clamped });
  } else if (drag.kind === "contour-node" && imgPt && props.state.px_per_mm) {
    const dx = event.clientX - drag.startClientX;
    const dy = event.clientY - drag.startClientY;
    if (!drag.moved && Math.hypot(dx, dy) >= 3) {
      drag.moved = true;
      lastNodeClick = null;
      try {
        viewportRef.value?.setPointerCapture(drag.pointerId);
      } catch {
        // ignore
      }
      draggingNodePointsMm.value = cloneNodes(drag.startNodes);
      activeDragNodeIndex.value = drag.nodeIndex;
    }
    if (drag.moved && draggingNodePointsMm.value) {
      const clamped = clampToImage(imgPt);
      const next = draggingNodePointsMm.value.slice();
      next[drag.nodeIndex] = [
        Number((clamped[0] / props.state.px_per_mm).toFixed(3)),
        Number((clamped[1] / props.state.px_per_mm).toFixed(3)),
      ];
      draggingNodePointsMm.value = next;
    }
  }
}

function onViewportPointerUp(event: PointerEvent): void {
  const drag = dragState.value;
  dragState.value = { kind: "none" };
  const el = viewportRef.value;
  if (el && el.hasPointerCapture(event.pointerId)) {
    el.releasePointerCapture(event.pointerId);
  }

  if (drag.kind === "cal-handle") {
    if (props.state.p1_px && props.state.p2_px && props.state.calibration_length_mm > 0) {
      void runCalibrateAndExtract();
    }
    return;
  }

  if (drag.kind === "contour-node") {
    const finalNodes = draggingNodePointsMm.value;
    draggingNodePointsMm.value = null;
    activeDragNodeIndex.value = null;
    if (drag.moved && finalNodes && finalNodes.length >= 3) {
      pushUndo();
      void runManualRefit(finalNodes);
    }
    return;
  }

  if (drag.kind === "pan-or-click" && !drag.moved && calibratingMode.value && !props.isTaskLocked) {
    const imgPt = clientToImagePx(event.clientX, event.clientY);
    if (!imgPt || imgPt[0] < 0 || imgPt[0] > props.photoWidthPx || imgPt[1] < 0 || imgPt[1] > props.photoHeightPx) {
      return;
    }
    if (!props.state.p1_px || (props.state.p1_px && props.state.p2_px)) {
      patchState({ p1_px: imgPt, p2_px: null });
    } else {
      patchState({ p2_px: imgPt });
      if (props.state.calibration_length_mm > 0) {
        void runCalibrateAndExtract(props.state.p1_px, imgPt, props.state.calibration_length_mm);
      }
    }
  }
}

function onThresholdInput(val: number): void {
  const next: SideViewStateStored = {
    ...props.state,
    threshold_value: val,
    manual_control_points_mm: null,
  };
  emit("update:state", next);
  if (sliderTimer !== null) clearTimeout(sliderTimer);
  sliderTimer = setTimeout(() => {
    sliderTimer = null;
    void runExtractContour(true, next);
  }, 150);
}

function onThresholdCommit(val: number): void {
  if (sliderTimer !== null) {
    clearTimeout(sliderTimer);
    sliderTimer = null;
  }
  const next: SideViewStateStored = {
    ...props.state,
    threshold_value: val,
    manual_control_points_mm: null,
  };
  emit("update:state", next);
  void runExtractContour(false, next);
}

function onForegroundChange(mode: ForegroundMode): void {
  const next: SideViewStateStored = {
    ...props.state,
    foreground_mode: mode,
    manual_control_points_mm: null,
  };
  emit("update:state", next);
  if (isCalibrated.value) void runExtractContour(false, next);
}

function onReferenceChange(refKind: SideCalibrationReference): void {
  const defaultLen = refKind === "vertical_board" ? 200 : 150;
  patchState({
    calibration_reference: refKind,
    calibration_length_mm: props.state.calibration_length_mm > 0 ? props.state.calibration_length_mm : defaultLen,
  });
}

function onCalLengthChange(val: number): void {
  const safe = Number(val);
  patchState({ calibration_length_mm: Number.isFinite(safe) && safe > 0 ? safe : 100 });
}
</script>

<template>
  <div class="side-view-workspace">
    <section class="sv-canvas-col">
      <!-- Shooting guidance + upper-bound reminder -->
      <div class="sv-guide-bar">
        <div class="sv-guide-main">
          <span class="sv-guide-badge">{{ viewTitle }}</span>
          <span class="sv-guide-text">
            <strong>拍摄指引：</strong>① 竖放标定板或钢尺须与器物中轴<strong>同平面</strong>；② 相机镜头与器物中心<strong>同高平拍</strong>（避免仰拍/俯拍畸变）。
          </span>
        </div>
        <div class="sv-toolbar-actions">
          <input
            ref="fileInputRef"
            type="file"
            accept="image/jpeg,image/png,.jpg,.jpeg,.png"
            class="hidden-input"
            @change="onFileInputChange"
          />
          <ActionButton
            type="button"
            class="btn btn-primary"
            :loading="photoLoading"
            :disabled="isTaskLocked"
            loading-text="导入中…"
            @click="triggerFilePicker"
          >
            {{ hasPhoto ? `更换${viewShort}照片` : `导入${viewShort}照片 (JPG/PNG)` }}
          </ActionButton>
          <button
            v-if="hasPhoto && !isTaskLocked"
            type="button"
            class="btn btn-subtle btn-danger-text"
            @click="handleClearPhoto"
          >
            移除照片
          </button>
          <div v-if="hasPhoto" class="sv-zoom-group">
            <button type="button" class="btn btn-icon" @click="zoomByFactor(1 / 1.25)">−</button>
            <span class="sv-zoom-pct">{{ zoomPercent }}%</span>
            <button type="button" class="btn btn-icon" @click="zoomByFactor(1.25)">+</button>
            <button type="button" class="btn btn-subtle" @click="fitToViewport">适应</button>
          </div>
        </div>
      </div>

      <!-- Canvas Viewport -->
      <div
        ref="viewportRef"
        class="sv-viewport"
        :class="{ 'is-calibrating': hasPhoto && calibratingMode, 'is-dragover': dragOverCanvas }"
        @wheel="handleWheel"
        @pointerdown="onViewportPointerDown"
        @pointermove="onViewportPointerMove"
        @pointerup="onViewportPointerUp"
        @pointerleave="cursorImgPx = null"
        @dragover.prevent="dragOverCanvas = true"
        @dragleave="dragOverCanvas = false"
        @drop="onCanvasDrop"
      >
        <div v-if="!hasPhoto" class="sv-empty">
          <div class="sv-empty-icon">⊞</div>
          <h3>导入{{ viewShort }}平拍照片以提取高度剖面</h3>
          <p class="sv-empty-desc">{{ axisDesc }}</p>
          <div class="sv-shooting-checklist">
            <div><strong>1. 标定物同平面：</strong>将竖放标定板或钢尺紧贴器物中轴所在垂直平面摆放，避免前后景深缩放误差。</div>
            <div><strong>2. 同高平拍：</strong>相机镜头中心与器物中段保持同一水平高度正对平拍，减少透视变形。</div>
            <div><strong>3. 清晰轮廓：</strong>背景尽量纯色无杂物，避免底边/器口被阴影或反光遮挡。</div>
          </div>
          <div class="sv-boundary-note">
            <strong>能力边界：</strong>三视图取型是照片取型路线的上限；复杂曲面、深空腔、镂空或一级贵重文物请改走三维扫描路线。
          </div>
          <button type="button" class="btn btn-primary" :disabled="isTaskLocked" @click="triggerFilePicker">
            选择{{ viewShort }}照片文件
          </button>
        </div>

        <template v-else>
          <div
            class="sv-stage"
            :style="{
              width: `${photoWidthPx}px`,
              height: `${photoHeightPx}px`,
              transform: `translate(${panX}px, ${panY}px) scale(${zoomScale})`,
            }"
          >
            <img
              :src="photoUrl ?? ''"
              :width="photoWidthPx"
              :height="photoHeightPx"
              :alt="`${viewShort}视图照片`"
              class="sv-stage-img"
              draggable="false"
            />
            <svg
              class="sv-stage-svg"
              :viewBox="`0 0 ${photoWidthPx} ${photoHeightPx}`"
              :width="photoWidthPx"
              :height="photoHeightPx"
            >
              <!-- Profile horizontal width slice visualization -->
              <g v-if="showProfileSlices && state.contour_result && profileSamples.length > 0 && !draggingNodePointsMm">
                <line
                  v-for="(sp, si) in profileSamples"
                  :key="`prof-slice-${si}`"
                  :x1="sp.x_left_mm * state.contour_result.px_per_mm"
                  :y1="sp.y_img_mm * state.contour_result.px_per_mm"
                  :x2="sp.x_right_mm * state.contour_result.px_per_mm"
                  :y2="sp.y_img_mm * state.contour_result.px_per_mm"
                  stroke="rgba(16, 185, 129, 0.55)"
                  stroke-width="1.3"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Base contour bounding box -->
              <rect
                v-if="state.contour_result && !draggingNodePointsMm"
                :x="state.contour_result.base_contour.bbox_mm.min_x_mm * state.contour_result.px_per_mm"
                :y="state.contour_result.base_contour.bbox_mm.min_y_mm * state.contour_result.px_per_mm"
                :width="state.contour_result.base_contour.bbox_mm.width_mm * state.contour_result.px_per_mm"
                :height="state.contour_result.base_contour.bbox_mm.height_mm * state.contour_result.px_per_mm"
                fill="none"
                stroke="#0284c7"
                stroke-width="1.2"
                stroke-dasharray="6 4"
                vector-effect="non-scaling-stroke"
              />

              <!-- Fitted silhouette contour -->
              <g v-if="state.contour_result && baseSvgPath">
                <path
                  :d="baseSvgPath"
                  fill="rgba(2, 132, 199, 0.10)"
                  stroke="rgba(255, 255, 255, 0.85)"
                  stroke-width="4.2"
                  :opacity="draggingNodePointsMm ? 0.35 : 1"
                  vector-effect="non-scaling-stroke"
                />
                <path
                  :d="baseSvgPath"
                  fill="none"
                  stroke="#0284c7"
                  stroke-width="2.2"
                  :opacity="draggingNodePointsMm ? 0.35 : 1"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Live rubber-band polygon during node drag -->
              <g v-if="draggingPolygonSvgPoints">
                <polygon
                  :points="draggingPolygonSvgPoints"
                  fill="rgba(2, 132, 199, 0.12)"
                  stroke="#0284c7"
                  stroke-width="2.2"
                  stroke-dasharray="5 3"
                  vector-effect="non-scaling-stroke"
                />
              </g>

              <!-- Independent 2-point calibration ruler line -->
              <g v-if="state.p1_px && state.p2_px">
                <line
                  :x1="state.p1_px[0]"
                  :y1="state.p1_px[1]"
                  :x2="state.p2_px[0]"
                  :y2="state.p2_px[1]"
                  stroke="rgba(255, 255, 255, 0.9)"
                  stroke-width="4.2"
                  vector-effect="non-scaling-stroke"
                />
                <line
                  :x1="state.p1_px[0]"
                  :y1="state.p1_px[1]"
                  :x2="state.p2_px[0]"
                  :y2="state.p2_px[1]"
                  stroke="#d97706"
                  stroke-width="2.2"
                  vector-effect="non-scaling-stroke"
                />
              </g>
            </svg>
          </div>

          <!-- Screen-space handles -->
          <div class="sv-screen-overlay">
            <button
              v-for="node in contourNodesScreen"
              :key="`sv-node-${node.index}`"
              type="button"
              class="sv-node-handle"
              :class="{ 'is-active': activeDragNodeIndex === node.index, 'is-manual': isManualEdited }"
              :style="{ left: `${node.left}px`, top: `${node.top}px` }"
              :title="`节点 #${node.index + 1} (${node.xMm.toFixed(1)}, ${node.yMm.toFixed(1)} mm) · 拖动修正，双击删除`"
              @pointerdown="onContourNodePointerDown(node.index, $event)"
            ></button>

            <button
              v-if="p1Screen"
              type="button"
              class="sv-cal-handle"
              :style="{ left: `${p1Screen.left}px`, top: `${p1Screen.top}px` }"
              title="拖动微调标定端点 P1"
              @pointerdown="onHandlePointerDown('p1', $event)"
            >
              <span>P1</span>
            </button>
            <button
              v-if="p2Screen"
              type="button"
              class="sv-cal-handle"
              :style="{ left: `${p2Screen.left}px`, top: `${p2Screen.top}px` }"
              title="拖动微调标定端点 P2"
              @pointerdown="onHandlePointerDown('p2', $event)"
            >
              <span>P2</span>
            </button>

            <div
              v-if="calLabelScreen && pixelDist !== null"
              class="sv-pill sv-pill-cal"
              :style="{ left: `${calLabelScreen.left}px`, top: `${calLabelScreen.top - 16}px` }"
            >
              {{ state.calibration_reference === "vertical_board" ? "竖放标定板" : "钢尺" }}：
              {{ state.calibration_length_mm }} mm（{{ pixelDist.toFixed(1) }} px）
            </div>

            <template v-if="bboxScreen">
              <div
                class="sv-pill sv-pill-dim"
                :style="{ left: `${bboxScreen.topCenter.left}px`, top: `${bboxScreen.topCenter.top - 14}px` }"
              >
                最大宽 {{ bboxScreen.widthMm.toFixed(2) }} mm
              </div>
              <div
                class="sv-pill sv-pill-dim"
                :style="{
                  left: `${bboxScreen.leftCenter.left - 8}px`,
                  top: `${bboxScreen.leftCenter.top}px`,
                  transform: 'translate(-100%, -50%)',
                }"
              >
                测得高 {{ bboxScreen.heightMm.toFixed(2) }} mm
              </div>
            </template>
          </div>

          <div v-if="calibratingMode" class="sv-hud-banner">
            <span class="sv-hud-dot"></span>
            <span v-if="!state.p1_px">两点标定：点击竖放标定板或钢尺第 1 个刻度端点</span>
            <span v-else-if="!state.p2_px">两点标定：点击第 2 个刻度端点完成本视图独立标定</span>
            <span v-else>已选定两端点，可拖动端点微调</span>
          </div>

          <div class="sv-hud-bottom" @pointerdown.stop @click.stop>
            <label class="sv-toggle">
              <input
                type="checkbox"
                :checked="state.edit_nodes_mode"
                @change="patchState({ edit_nodes_mode: ($event.target as HTMLInputElement).checked })"
              />
              <span>拖点修正轮廓</span>
            </label>
            <label class="sv-toggle">
              <input v-model="showProfileSlices" type="checkbox" />
              <span>剖面扫描线</span>
            </label>
            <span v-if="cursorMm" class="sv-coord">
              X {{ cursorMm[0].toFixed(1) }} · Y {{ cursorMm[1].toFixed(1) }} mm
            </span>
          </div>
        </template>
      </div>
    </section>

    <ResizableRightPane storage-key="side-view-inspector-width" :default-width="340" :min-width="290" :max-width="520">
      <!-- 1. Independent 2-point calibration -->
      <section class="sv-panel">
        <div class="sv-panel-head">
          <h3>1. {{ viewShort }}视图独立两点标定（mm）</h3>
          <span v-if="isCalibrated" class="sv-tag-ok">已标定</span>
          <span v-else class="sv-tag-muted">未标定</span>
        </div>

        <div class="sv-ref-row">
          <button
            type="button"
            class="sv-ref-btn"
            :class="{ active: state.calibration_reference === 'vertical_board' }"
            :disabled="isTaskLocked"
            @click="onReferenceChange('vertical_board')"
          >
            竖放标定板
          </button>
          <button
            type="button"
            class="sv-ref-btn"
            :class="{ active: state.calibration_reference === 'steel_ruler' }"
            :disabled="isTaskLocked"
            @click="onReferenceChange('steel_ruler')"
          >
            钢尺标定
          </button>
        </div>

        <p class="sv-hint">
          {{ viewShort }}视图与俯视图独立标定。请确保{{ state.calibration_reference === "vertical_board" ? "竖放标定板" : "钢尺" }}与器物中轴<strong>同平面</strong>，镜头与器物<strong>同高平拍</strong>。
        </p>

        <div class="sv-input-row">
          <label class="sv-label">实际标定长度</label>
          <div class="sv-unit-input">
            <input
              type="number"
              min="1"
              max="5000"
              step="1"
              :value="state.calibration_length_mm"
              :disabled="isTaskLocked"
              @input="onCalLengthChange(Number(($event.target as HTMLInputElement).value))"
              @blur="runCalibrateAndExtract()"
              @keydown.enter="runCalibrateAndExtract()"
            />
            <span>mm</span>
          </div>
        </div>

        <div class="sv-btn-row">
          <button
            type="button"
            class="btn btn-subtle"
            :class="{ 'btn-active': calibratingMode }"
            :disabled="!hasPhoto || isTaskLocked"
            @click="calibratingMode = !calibratingMode"
          >
            {{ calibratingMode ? "退出选点" : "在图上选 P1 / P2" }}
          </button>
          <ActionButton
            type="button"
            class="btn btn-primary"
            :loading="calibratingBusy"
            :disabled="!state.p1_px || !state.p2_px || isTaskLocked"
            loading-text="标定中…"
            @click="runCalibrateAndExtract()"
          >
            应用标定并提轮廓
          </ActionButton>
        </div>

        <div v-if="isCalibrated" class="sv-readout">
          <span>比例：<strong>{{ state.px_per_mm?.toFixed(4) }} px/mm</strong></span>
          <span v-if="pixelDist">像素距：{{ pixelDist.toFixed(1) }} px</span>
        </div>
      </section>

      <!-- 2. Silhouette Segmentation & Node Editing -->
      <section class="sv-panel">
        <div class="sv-panel-head">
          <h3>2. {{ viewShort }}轮廓分割与拖点修正</h3>
          <span v-if="extracting" class="sv-tag-muted">计算中…</span>
          <span v-else-if="isManualEdited" class="sv-tag-warn">手动修正</span>
          <span v-else-if="state.contour_result" class="sv-tag-ok">已提取</span>
        </div>

        <div class="sv-field">
          <div class="sv-field-row">
            <span>灰度阈值</span>
            <strong>{{ state.threshold_value }}</strong>
          </div>
          <input
            type="range"
            min="0"
            max="255"
            step="1"
            :value="state.threshold_value"
            :disabled="!isCalibrated || isTaskLocked"
            @input="onThresholdInput(Number(($event.target as HTMLInputElement).value))"
            @change="onThresholdCommit(Number(($event.target as HTMLInputElement).value))"
          />
        </div>

        <div class="sv-ref-row">
          <button
            v-for="mode in (['auto', 'dark', 'light'] as ForegroundMode[])"
            :key="mode"
            type="button"
            class="sv-ref-btn"
            :class="{ active: state.foreground_mode === mode }"
            :disabled="!isCalibrated || isTaskLocked"
            @click="onForegroundChange(mode)"
          >
            {{ mode === "auto" ? "自动" : mode === "dark" ? "暗主体" : "亮主体" }}
          </button>
        </div>

        <div class="sv-btn-row" style="margin-top: 8px">
          <button
            type="button"
            class="btn btn-subtle"
            :disabled="nodeUndoStack.length === 0 || isTaskLocked"
            @click="undoNodeEdit"
          >
            撤销拖点
          </button>
          <button
            type="button"
            class="btn btn-subtle"
            :disabled="!isManualEdited || isTaskLocked"
            @click="resetManualEdits"
          >
            恢复自动轮廓
          </button>
          <button
            type="button"
            class="btn btn-subtle"
            :disabled="!isCalibrated || isTaskLocked"
            @click="runExtractContour(false)"
          >
            重新分割
          </button>
        </div>

        <p class="sv-hint" style="margin-top: 6px">
          轮廓支持沿用俯视图交互：画布直接<strong>拖动蓝色节点</strong>修正器形边缘，<strong>双击节点</strong>删除多余点，松手自动重新拟合剖面。
        </p>

        <div v-if="state.contour_result" class="sv-metrics-grid">
          <div class="sv-metric">
            <span>{{ viewShort }}测得高度</span>
            <strong>{{ state.contour_result.base_contour.bbox_mm.height_mm.toFixed(2) }} mm</strong>
          </div>
          <div class="sv-metric">
            <span>{{ viewShort }}最大宽度</span>
            <strong>{{ state.contour_result.base_contour.bbox_mm.width_mm.toFixed(2) }} mm</strong>
          </div>
        </div>

        <div v-if="errorMessage" class="sv-error-box">{{ errorMessage }}</div>
      </section>

      <!-- 3. Next step CTA + boundary reminder -->
      <section class="sv-panel">
        <div class="sv-boundary-card">
          <strong>照片路线上限提示</strong>
          <p>三视图是照片取型路线的上限；遇到复杂曲面、深空腔、镂空或贵重文物，请走三维扫描建模路线。</p>
        </div>
        <button type="button" class="btn btn-primary sv-back-btn" @click="emit('back-to-top')">
          返回俯视图 · 应用剖面生成分层 →
        </button>
      </section>
    </ResizableRightPane>
  </div>
</template>

<style scoped>
.side-view-workspace {
  display: flex;
  flex: 1;
  min-height: 0;
  overflow: hidden;
  background: var(--bg-app);
}
.sv-canvas-col {
  flex: 1;
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
}
.sv-guide-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 8px 12px;
  background: var(--info-soft);
  border-bottom: 1px solid var(--info-border);
  font-size: var(--text-sm);
}
.sv-guide-main {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.sv-guide-badge {
  background: var(--accent);
  color: var(--text-on-accent);
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-xs);
  font-size: var(--text-xs);
}
.sv-guide-text {
  color: var(--info-strong);
}
.sv-toolbar-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}
.sv-zoom-group {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.sv-zoom-pct {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  min-width: 40px;
  text-align: center;
  font-variant-numeric: tabular-nums;
}
.hidden-input {
  display: none;
}
.sv-viewport {
  position: relative;
  flex: 1;
  overflow: hidden;
  background: var(--bg-subtle);
  user-select: none;
}
.sv-viewport.is-calibrating {
  cursor: crosshair;
}
.sv-viewport.is-dragover {
  outline: 3px dashed var(--accent);
  outline-offset: -6px;
}
.sv-empty {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 10px;
  padding: var(--space-6);
  text-align: center;
  color: var(--text-primary);
}
.sv-empty-icon {
  font-size: 36px;
  color: var(--accent);
}
.sv-empty-desc {
  margin: 0;
  color: var(--text-secondary);
  font-size: var(--text-sm);
}
.sv-shooting-checklist {
  max-width: 520px;
  text-align: left;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  font-size: var(--text-xs);
  line-height: 1.65;
  color: var(--text-primary);
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.sv-boundary-note {
  max-width: 520px;
  font-size: var(--text-xs);
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  padding: 8px 12px;
}
.sv-stage {
  position: absolute;
  top: 0;
  left: 0;
  transform-origin: 0 0;
}
.sv-stage-img,
.sv-stage-svg {
  position: absolute;
  top: 0;
  left: 0;
  display: block;
}
.sv-stage-svg {
  pointer-events: none;
}
.sv-screen-overlay {
  position: absolute;
  inset: 0;
  pointer-events: none;
}
.sv-node-handle {
  position: absolute;
  width: 11px;
  height: 11px;
  transform: translate(-50%, -50%);
  border-radius: 50%;
  background: var(--bg-surface);
  border: 2px solid var(--info);
  cursor: grab;
  pointer-events: auto;
  padding: 0;
}
.sv-node-handle.is-manual {
  border-color: var(--warn);
}
.sv-node-handle.is-active {
  background: var(--accent);
  border-color: var(--accent);
  transform: translate(-50%, -50%) scale(1.25);
}
.sv-cal-handle {
  position: absolute;
  width: 24px;
  height: 24px;
  transform: translate(-50%, -50%);
  border-radius: 50%;
  background: var(--warn);
  color: var(--text-on-accent);
  border: 2px solid var(--bg-surface);
  font-size: 10px;
  font-weight: 700;
  cursor: grab;
  pointer-events: auto;
  display: flex;
  align-items: center;
  justify-content: center;
  box-shadow: var(--shadow-sm);
}
.sv-pill {
  position: absolute;
  transform: translate(-50%, -50%);
  padding: 2px 7px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  font-weight: 600;
  white-space: nowrap;
  box-shadow: var(--shadow-xs);
}
.sv-pill-cal {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}
.sv-pill-dim {
  background: var(--info-soft);
  color: var(--info-strong);
  border: 1px solid var(--info-border);
}
.sv-hud-banner {
  position: absolute;
  top: 10px;
  left: 10px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: var(--overlay-surface);
  color: var(--text-on-dark);
  padding: 6px 12px;
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
}
.sv-hud-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent-bright);
}
.sv-hud-bottom {
  position: absolute;
  left: 10px;
  bottom: 10px;
  display: inline-flex;
  align-items: center;
  gap: 12px;
  background: var(--overlay-light);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 5px 10px;
  font-size: var(--text-xs);
}
.sv-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  cursor: pointer;
}
.sv-coord {
  color: var(--accent);
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.sv-panel {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 12px;
  margin-bottom: 10px;
  box-shadow: var(--shadow-xs);
}
.sv-panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}
.sv-panel-head h3 {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 700;
  color: var(--text-primary);
}
.sv-tag-ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
  font-size: var(--text-xs);
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  font-weight: 600;
}
.sv-tag-warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  font-weight: 600;
}
.sv-tag-muted {
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--text-xs);
  padding: 1px 7px;
  border-radius: var(--radius-pill);
}
.sv-ref-row {
  display: flex;
  gap: 6px;
  margin-bottom: 8px;
}
.sv-ref-btn {
  flex: 1;
  min-height: 32px;
  padding: 5px 8px;
  border: 1px solid var(--border);
  background: var(--bg-subtle);
  color: var(--text-primary);
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
  cursor: pointer;
}
.sv-ref-btn.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
  font-weight: 600;
}
.sv-hint {
  margin: 0 0 8px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  line-height: 1.5;
}
.sv-input-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}
.sv-label {
  font-size: var(--text-xs);
  color: var(--text-primary);
  font-weight: 500;
}
.sv-unit-input {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  overflow: hidden;
  background: var(--bg-input);
}
.sv-unit-input input {
  width: 82px;
  border: none;
  padding: 5px 6px;
  font-size: var(--text-xs);
  text-align: right;
  background: transparent;
  color: var(--text-primary);
  outline: none;
}
.sv-unit-input span {
  padding: 5px 7px;
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--text-xs);
}
.sv-btn-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.sv-readout {
  margin-top: 8px;
  padding: 6px 8px;
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
  color: var(--ok-strong);
  display: flex;
  justify-content: space-between;
}
.sv-field {
  margin-bottom: 8px;
}
.sv-field-row {
  display: flex;
  justify-content: space-between;
  font-size: var(--text-xs);
  margin-bottom: 4px;
}
.sv-field input[type="range"] {
  width: 100%;
  accent-color: var(--accent);
}
.sv-metrics-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 8px;
  margin-top: 8px;
}
.sv-metric {
  background: var(--bg-app);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  padding: 7px 9px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.sv-metric span {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}
.sv-metric strong {
  font-size: var(--text-md);
  font-variant-numeric: tabular-nums;
  color: var(--text-primary);
}
.sv-error-box {
  margin-top: 8px;
  padding: 8px 10px;
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
}
.sv-boundary-card {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
  font-size: var(--text-xs);
  color: var(--warn-strong);
  margin-bottom: 10px;
}
.sv-boundary-card p {
  margin: 4px 0 0;
  line-height: 1.5;
}
.sv-back-btn {
  width: 100%;
}
</style>
