<script lang="ts">
export interface OverallPreviewLayer {
  layerIndex: number;
  layerCode: string;
  zStartMm: number;
  zEndMm: number;
  thicknessMm: number;
  offsetMm: number;
  /** Layer EPE cavity cutting contour in centered XY (mm). */
  contourCenteredMm: [number, number][];
  /** Optional artifact cross-section contour in centered XY (mm). */
  sectionCenteredMm?: [number, number][];
  contourWidthMm: number;
  contourDepthMm: number;
  sectionWidthMm?: number;
  sectionDepthMm?: number;
  maxDeviationMm?: number | null;
  exceedsThreshold?: boolean;
  /** Generalized layer warning flag shared by Photo (deviation) and Scan (empty fallback / convex-hull merge). */
  hasWarning?: boolean;
  warningMessage?: string | null;
}

export interface OverallPreviewMeshData {
  verticesF32B64: string;
  indicesU32B64: string;
  originalTriangleCount: number;
  previewTriangleCount: number;
  isDecimated: boolean;
  decimationWarning?: string | null;
  metaNote?: string;
}

export interface OverallPreviewBboxMm {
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

export const OVERALL_LAYER_PALETTE = [
  "#2563eb", // L1 blue
  "#0d9488", // L2 teal
  "#d97706", // L3 amber
  "#7c3aed", // L4 violet
  "#db2777", // L5 rose
  "#059669", // L6 emerald
  "#ea580c", // L7 orange
  "#0284c7", // L8 sky
];
</script>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";

const CLIENT_LOD_MAX_TRIANGLES = 80_000;

const props = withDefaults(
  defineProps<{
    mode: "scan" | "photo";
    title?: string;
    subtitle?: string;
    noticeText?: string;
    noticeTestId?: string;
    cardTestId?: string;
    canvasTestId?: string;
    isolateTestIdPrefix?: string;
    mesh: OverallPreviewMeshData | null;
    bboxMm: OverallPreviewBboxMm | null;
    layers: OverallPreviewLayer[];
    hasData: boolean;
    loading?: boolean;
    loadingText?: string;
    emptyTitle?: string;
    emptyDescription?: string;
    emptyNote?: string;
    isolateLayerIndex?: number | null;
    selectedLayerIndex?: number | null;
  }>(),
  {
    title: "总体预览",
    subtitle: "",
    noticeText: "",
    noticeTestId: "",
    cardTestId: "overall-preview-card",
    canvasTestId: "overall-3d-canvas",
    isolateTestIdPrefix: "overall",
    loading: false,
    loadingText: "正在加载三维总体预览…",
    emptyTitle: "尚未生成分层预览",
    emptyDescription: "生成分层后，将在此叠加展示模型与各层 EPE 内衬。",
    emptyNote: "",
    isolateLayerIndex: null,
    selectedLayerIndex: null,
  }
);

const emit = defineEmits<{
  (e: "update:isolateLayerIndex", value: number | null): void;
  (e: "select-layer", layerIndex: number): void;
}>();

function layerColorHex(layerIndex: number): string {
  return OVERALL_LAYER_PALETTE[(Math.max(1, layerIndex) - 1) % OVERALL_LAYER_PALETTE.length];
}

function isLayerWarning(ly: OverallPreviewLayer): boolean {
  // Photo mode ONLY triggers amber alert when deviation exceeds threshold:
  // visual_hull.py:523-524 attaches an informational warning_message with
  // exceeds_threshold=false for layers above the approximate hull top, which
  // must NOT light up the warning dot, amber 3D tint, or warning HUD.
  if (props.mode === "photo") {
    return Boolean(ly.exceedsThreshold);
  }
  return Boolean(
    ly.hasWarning ||
      ly.exceedsThreshold ||
      (ly.warningMessage && ly.warningMessage.trim().length > 0)
  );
}

// Local UI state (never triggers heavy geometry rebuilds)
const hostEl = ref<HTMLDivElement | null>(null);
const webglError = ref<string | null>(null);
const activeCamPreset = ref<"iso" | "top" | "front" | "side">("iso");
const explodeGapMm = ref<number>(0);
const showLinerSlabs = ref<boolean>(true);
const showContours = ref<boolean>(true);
const showBbox = ref<boolean>(true);
const slabOpacityPct = ref<number>(28);
const hoveredLayerIndex = ref<number | null>(null);
const renderedTriangleCount = ref<number>(0);
const clientDecimated = ref<boolean>(false);

// Controlled or uncontrolled layer isolation
const internalIsolate = ref<number | null>(props.isolateLayerIndex ?? null);
watch(
  () => props.isolateLayerIndex,
  (val) => {
    internalIsolate.value = val ?? null;
  }
);

const effectiveIsolateLayer = computed<number | null>(() => internalIsolate.value);

function setIsolateLayer(layerIndex: number | null): void {
  internalIsolate.value = layerIndex;
  emit("update:isolateLayerIndex", layerIndex);
}

function toggleIsolateLayer(layerIndex: number): void {
  emit("select-layer", layerIndex);
  if (internalIsolate.value === layerIndex) {
    setIsolateLayer(null);
  } else {
    setIsolateLayer(layerIndex);
  }
}

const maxExplodeGapMm = computed<number>(() => {
  const maxThick = props.layers.reduce((m, l) => Math.max(m, l.thicknessMm || 30), 30);
  return Math.max(40, Math.min(80, Math.round(maxThick * 1.5)));
});

const defaultSubtitle = computed<string>(() => {
  if (props.subtitle) return props.subtitle;
  return props.mode === "scan"
    ? "摆正后真实扫描模型与各层 EPE 内衬叠合预览，支持爆炸拉开与按层隔离查看。"
    : "三视图近似外形与分层内衬叠合预览，支持爆炸拉开、按层隔离与偏差核对。";
});

const effectiveNoticeText = computed<string>(() => {
  if (props.noticeText) return props.noticeText;
  if (props.mode === "photo") {
    return "近似预览，非测量级，严禁作为切割依据 — 由三视图轮廓近似估算，凹陷与内部空腔无法还原，仅作形体与分层核对参考。";
  }
  return "真实扫描模型按摆正姿态居中叠加各层 EPE 内衬；合拢时可核对包覆与间隙，拖动拉开滑杆可逐层查看形状。";
});

const isDecimatedAny = computed<boolean>(
  () => Boolean(props.mesh?.isDecimated) || clientDecimated.value
);

const effectiveDecimationWarning = computed<string | null>(() => {
  if (props.mesh?.decimationWarning) return props.mesh.decimationWarning;
  if (clientDecimated.value) {
    return "当前模型面数较高，前端已自动启用均匀抽稀以保障流畅交互（画面可能略稀疏，原始模型与分层精度不受影响）。";
  }
  return null;
});

const meshStatsText = computed<string>(() => {
  const m = props.mesh;
  if (!m) return "";
  const orig = m.originalTriangleCount || m.previewTriangleCount;
  const shown = renderedTriangleCount.value || m.previewTriangleCount;
  const parts: string[] = [];
  if (isDecimatedAny.value && orig > shown && shown > 0) {
    parts.push(`原始 ${orig.toLocaleString()} 面 · 抽稀 ${shown.toLocaleString()} 面流畅预览`);
  } else if (shown > 0) {
    parts.push(`${shown.toLocaleString()} 三角面`);
  }
  if (m.metaNote) parts.push(m.metaNote);
  return parts.join(" · ");
});

/** Single active callout layer: ONLY shown when isolated OR hovered (zero default overlap). */
const activeCalloutLayer = computed<OverallPreviewLayer | null>(() => {
  const targetIdx = hoveredLayerIndex.value ?? effectiveIsolateLayer.value;
  if (targetIdx === null) return null;
  return props.layers.find((l) => l.layerIndex === targetIdx) ?? null;
});

const activeCalloutReason = computed<string>(() => {
  if (
    effectiveIsolateLayer.value !== null &&
    (hoveredLayerIndex.value === null || hoveredLayerIndex.value === effectiveIsolateLayer.value)
  ) {
    return "单层隔离";
  }
  if (hoveredLayerIndex.value !== null) return "悬停查看";
  return "";
});

// =========================================================================
// Three.js scene lifecycle (non-reactive handles; zero-rebuild interactions)
// =========================================================================
interface LayerSceneEntry {
  layerIndex: number;
  orderIndex: number;
  layer: OverallPreviewLayer;
  group: THREE.Group;
  slabMesh: THREE.Mesh | null;
  slabMat: THREE.MeshStandardMaterial | null;
  slabEdges: THREE.LineSegments | null;
  slabEdgesMat: THREE.LineBasicMaterial | null;
  contourLines: THREE.Line[];
  contourMats: THREE.LineBasicMaterial[];
  sectionLine: THREE.Line | null;
  sectionMat: THREE.LineDashedMaterial | null;
  baseColor: string;
}

let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let rootGroup: THREE.Group | null = null;
let gridObj: THREE.GridHelper | null = null;
let modelGroup: THREE.Group | null = null;
let layersRootGroup: THREE.Group | null = null;
let bboxGroup: THREE.Group | null = null;
let explodeGuidesGroup: THREE.Group | null = null;
let calloutSpriteGroup: THREE.Group | null = null;

let layerEntries: LayerSceneEntry[] = [];
let layerHitTargets: THREE.Mesh[] = [];
let outerHalfX = 80;
let outerHalfY = 80;
let lastMeshKey = "";
let hasFramedOnce = false;

let resizeObserver: ResizeObserver | null = null;
let rafId: number | null = null;
let needsRender = false;
let dampingFramesLeft = 0;
let pointerCleanup: (() => void) | null = null;
let lastHoverRaycastMs = 0;

function decodeFloat32Base64(b64: string): Float32Array {
  const binary = window.atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Float32Array(bytes.buffer);
}

function decodeUint32Base64(b64: string): Uint32Array {
  const binary = window.atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Uint32Array(bytes.buffer);
}

function detectWebGLAvailability(): { ok: boolean; reason: string } {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return { ok: false, reason: "当前运行环境不支持浏览器画布" };
  }
  try {
    const testCanvas = document.createElement("canvas");
    const gl =
      testCanvas.getContext("webgl2", { failIfMajorPerformanceCaveat: false }) ||
      testCanvas.getContext("webgl", { failIfMajorPerformanceCaveat: false }) ||
      testCanvas.getContext("experimental-webgl");
    if (!gl) {
      return {
        ok: false,
        reason: "当前图形环境暂不支持三维硬件加速（下方逐层轮廓与尺寸明细仍可正常核对）",
      };
    }
    return { ok: true, reason: "" };
  } catch (err) {
    return {
      ok: false,
      reason: err instanceof Error ? err.message : "检测三维渲染环境失败",
    };
  }
}

function disposeMaterial(material: THREE.Material): void {
  const rec = material as unknown as Record<string, unknown>;
  if (rec.map instanceof THREE.Texture) {
    rec.map.dispose();
  }
  material.dispose();
}

function disposeObject3D(root: THREE.Object3D): void {
  root.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (mesh.geometry) {
      mesh.geometry.dispose();
    }
    const mat = (mesh as { material?: THREE.Material | THREE.Material[] }).material;
    if (Array.isArray(mat)) {
      for (const m of mat) disposeMaterial(m);
    } else if (mat) {
      disposeMaterial(mat);
    }
  });
}

function clearGroup(group: THREE.Group | null): void {
  if (!group) return;
  while (group.children.length > 0) {
    const child = group.children[0];
    group.remove(child);
    disposeObject3D(child);
  }
}

function createTextSprite(
  text: string,
  opts: { bgColor: string; borderColor: string; textColor: string; scaleWorldWidth: number }
): THREE.Sprite {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const fontSize = 26;
  const padX = 16;
  const padY = 9;
  if (ctx) {
    ctx.font = `700 ${fontSize}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`;
    const w = Math.max(96, Math.ceil(ctx.measureText(text).width) + padX * 2);
    const h = fontSize + padY * 2;
    canvas.width = Math.min(768, w);
    canvas.height = h;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    ctx.beginPath();
    ctx.roundRect(0, 0, canvas.width, canvas.height, 9);
    ctx.fillStyle = opts.bgColor;
    ctx.fill();
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = opts.borderColor;
    ctx.stroke();

    ctx.fillStyle = opts.textColor;
    ctx.font = `700 ${fontSize}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(text, canvas.width / 2, canvas.height / 2 + 1);
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.needsUpdate = true;

  const mat = new THREE.SpriteMaterial({
    map: texture,
    transparent: true,
    depthTest: false,
    depthWrite: false,
  });
  const sprite = new THREE.Sprite(mat);
  const aspect = canvas.height > 0 ? canvas.width / canvas.height : 2.5;
  sprite.scale.set(opts.scaleWorldWidth, opts.scaleWorldWidth / aspect, 1);
  sprite.renderOrder = 30;
  return sprite;
}

function sanitizePolygon2D(pts: [number, number][]): [number, number][] {
  if (!pts || pts.length < 3) return [];
  const cleaned: [number, number][] = [];
  for (const p of pts) {
    if (!Number.isFinite(p[0]) || !Number.isFinite(p[1])) continue;
    const prev = cleaned[cleaned.length - 1];
    if (!prev || Math.hypot(p[0] - prev[0], p[1] - prev[1]) > 0.08) {
      cleaned.push([p[0], p[1]]);
    }
  }
  if (
    cleaned.length >= 3 &&
    Math.hypot(
      cleaned[0][0] - cleaned[cleaned.length - 1][0],
      cleaned[0][1] - cleaned[cleaned.length - 1][1]
    ) <= 0.08
  ) {
    cleaned.pop();
  }
  return cleaned.length >= 3 ? cleaned : [];
}

function signedArea2D(pts: [number, number][]): number {
  let area2 = 0;
  for (let i = 0; i < pts.length; i++) {
    const [x1, y1] = pts[i];
    const [x2, y2] = pts[(i + 1) % pts.length];
    area2 += x1 * y2 - x2 * y1;
  }
  return area2 * 0.5;
}

function buildPolygonLineLoop(
  ptsCenteredMm: [number, number][],
  zHeightMm: number,
  colorHex: string,
  dashed = false
): { line: THREE.Line; mat: THREE.LineBasicMaterial | THREE.LineDashedMaterial } | null {
  const cleaned = sanitizePolygon2D(ptsCenteredMm);
  if (cleaned.length < 3) return null;
  // PackStudio (X, Y, Z_up) -> Three.js (X, Z_up, Y)
  const pts3d: THREE.Vector3[] = cleaned.map(([x, y]) => new THREE.Vector3(x, zHeightMm, y));
  pts3d.push(pts3d[0].clone());
  const geo = new THREE.BufferGeometry().setFromPoints(pts3d);
  if (dashed) {
    const mat = new THREE.LineDashedMaterial({
      color: new THREE.Color(colorHex),
      dashSize: 4,
      gapSize: 2.5,
      transparent: true,
      opacity: 0.9,
    });
    const line = new THREE.Line(geo, mat);
    line.computeLineDistances();
    line.renderOrder = 16;
    return { line, mat };
  }
  const mat = new THREE.LineBasicMaterial({
    color: new THREE.Color(colorHex),
    transparent: true,
    opacity: 0.95,
  });
  const line = new THREE.Line(geo, mat);
  line.renderOrder = 15;
  return { line, mat };
}

function buildEpeSlabGeometry(
  contourCenteredMm: [number, number][],
  thicknessMm: number,
  halfX: number,
  halfY: number
): THREE.BufferGeometry {
  // Shape coords (sx = x, sy = -y); extruded along +Z then rotated Rx(-90deg)
  // maps (x, -y, h) -> Three.js (x, h, y) = PackStudio (X=x, Y=y, Z_up=h).
  const outer = new THREE.Shape();
  outer.moveTo(-halfX, -halfY);
  outer.lineTo(halfX, -halfY);
  outer.lineTo(halfX, halfY);
  outer.lineTo(-halfX, halfY);
  outer.closePath();

  const cleaned = sanitizePolygon2D(contourCenteredMm);
  if (cleaned.length >= 3) {
    // Map to shape space (x, -y) and ensure CW winding (negative area) for THREE.Shape hole
    const holePts: [number, number][] = cleaned.map(([x, y]) => [
      Math.max(-halfX + 2, Math.min(halfX - 2, x)),
      Math.max(-halfY + 2, Math.min(halfY - 2, -y)),
    ]);
    const area = signedArea2D(holePts);
    if (Math.abs(area) > 4.0) {
      if (area > 0) holePts.reverse();
      const hole = new THREE.Path();
      hole.moveTo(holePts[0][0], holePts[0][1]);
      for (let i = 1; i < holePts.length; i++) {
        hole.lineTo(holePts[i][0], holePts[i][1]);
      }
      hole.closePath();
      outer.holes.push(hole);
    }
  }

  const depth = Math.max(1.0, thicknessMm - 0.6);
  try {
    return new THREE.ExtrudeGeometry(outer, {
      depth,
      bevelEnabled: false,
      curveSegments: 1,
    });
  } catch {
    // Graceful fallback if polygon earcut fails on degenerate contour
    const fallback = new THREE.Shape();
    fallback.moveTo(-halfX, -halfY);
    fallback.lineTo(halfX, -halfY);
    fallback.lineTo(halfX, halfY);
    fallback.lineTo(-halfX, halfY);
    fallback.closePath();
    return new THREE.ExtrudeGeometry(fallback, { depth, bevelEnabled: false });
  }
}

function rebuildModelMesh(): void {
  if (!modelGroup) return;
  clearGroup(modelGroup);
  renderedTriangleCount.value = 0;
  clientDecimated.value = false;

  const meshData = props.mesh;
  if (!props.hasData || !meshData || !meshData.verticesF32B64 || !meshData.indicesU32B64) return;

  const rawVerts = decodeFloat32Base64(meshData.verticesF32B64);
  const rawIndices = decodeUint32Base64(meshData.indicesU32B64);
  const vCount = Math.floor(rawVerts.length / 3);
  const totalTris = Math.floor(rawIndices.length / 3);
  if (vCount === 0 || totalTris === 0) return;

  // Map PackStudio (X, Y, Z_up) -> Three.js (X, Z_up, Y)
  const threeVerts = new Float32Array(vCount * 3);
  for (let i = 0; i < vCount; i++) {
    const b = i * 3;
    threeVerts[b] = rawVerts[b];
    threeVerts[b + 1] = rawVerts[b + 2];
    threeVerts[b + 2] = rawVerts[b + 1];
  }

  // Defensive client-side LOD cap so even un-decimated buffers stay responsive
  let stride = 1;
  if (totalTris > CLIENT_LOD_MAX_TRIANGLES) {
    stride = Math.ceil(totalTris / CLIENT_LOD_MAX_TRIANGLES);
    clientDecimated.value = true;
  }
  const keptTris = Math.ceil(totalTris / stride);
  const threeIndices = new Uint32Array(keptTris * 3);
  let out = 0;
  for (let t = 0; t < totalTris; t += stride) {
    const src = t * 3;
    // Reverse winding (i0, i2, i1) after Y/Z swap to preserve outward normals
    threeIndices[out] = rawIndices[src];
    threeIndices[out + 1] = rawIndices[src + 2];
    threeIndices[out + 2] = rawIndices[src + 1];
    out += 3;
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(threeVerts, 3));
  geo.setIndex(new THREE.BufferAttribute(threeIndices.subarray(0, out), 1));
  geo.computeVertexNormals();

  const isScan = props.mode === "scan";
  const mat = new THREE.MeshStandardMaterial({
    color: isScan ? 0x5c7f91 : 0x527596,
    roughness: isScan ? 0.42 : 0.46,
    metalness: 0.08,
    transparent: !isScan,
    opacity: isScan ? 1.0 : 0.72,
    side: THREE.DoubleSide,
    depthWrite: true,
  });
  const mesh = new THREE.Mesh(geo, mat);
  mesh.renderOrder = 2;
  modelGroup.add(mesh);
  renderedTriangleCount.value = Math.floor(out / 3);
}

function rebuildFloorAndBbox(): void {
  if (!rootGroup || !bboxGroup) return;
  if (gridObj) {
    rootGroup.remove(gridObj);
    disposeObject3D(gridObj);
    gridObj = null;
  }
  clearGroup(bboxGroup);

  const bb = props.bboxMm;
  if (!props.hasData || !bb) return;

  const L = Math.max(20, bb.length_x_mm);
  const W = Math.max(20, bb.width_y_mm);
  const H = Math.max(20, bb.height_z_mm);
  const maxDim = Math.max(L, W, H, outerHalfX * 2, outerHalfY * 2);

  // Subtle floor grid aligned with Z=0 base
  const gridSpan = Math.max(80, Math.ceil((Math.max(L, W, outerHalfX * 2, outerHalfY * 2) * 1.55) / 20) * 20);
  const gridDivs = Math.max(8, Math.min(28, Math.round(gridSpan / 20)));
  gridObj = new THREE.GridHelper(gridSpan, gridDivs, 0xd4cbc0, 0xe8e1d7);
  gridObj.position.set(0, -0.3, 0);
  rootGroup.add(gridObj);

  // Model bounding box wireframe + non-overlapping mm dimension labels
  const boxGeo = new THREE.BoxGeometry(L, H, W);
  const edgeGeo = new THREE.EdgesGeometry(boxGeo);
  const edgeMat = new THREE.LineBasicMaterial({
    color: 0x475569,
    transparent: true,
    opacity: 0.62,
  });
  const wire = new THREE.LineSegments(edgeGeo, edgeMat);
  wire.position.set(0, H * 0.5, 0);
  bboxGroup.add(wire);
  boxGeo.dispose();

  const lblW = Math.max(40, maxDim * 0.28);
  const pad = Math.max(18, maxDim * 0.14);

  const xLbl = createTextSprite(`长 X ${L.toFixed(1)} mm`, {
    bgColor: "rgba(255, 253, 249, 0.94)",
    borderColor: "#475569",
    textColor: "#1c1917",
    scaleWorldWidth: lblW,
  });
  xLbl.position.set(0, 3, Math.max(W * 0.5, outerHalfY) + pad);
  bboxGroup.add(xLbl);

  const yLbl = createTextSprite(`宽 Y ${W.toFixed(1)} mm`, {
    bgColor: "rgba(255, 253, 249, 0.94)",
    borderColor: "#475569",
    textColor: "#1c1917",
    scaleWorldWidth: lblW,
  });
  yLbl.position.set(Math.max(L * 0.5, outerHalfX) + pad * 1.15, 3, 0);
  bboxGroup.add(yLbl);

  const zLbl = createTextSprite(`高 Z ${H.toFixed(1)} mm`, {
    bgColor: "rgba(255, 253, 249, 0.94)",
    borderColor: "#475569",
    textColor: "#1c1917",
    scaleWorldWidth: lblW,
  });
  zLbl.position.set(-Math.max(L * 0.5, outerHalfX) - pad * 1.15, H * 0.52, Math.max(W * 0.5, outerHalfY) * 0.45);
  bboxGroup.add(zLbl);

  bboxGroup.visible = showBbox.value;
}

function rebuildLayers(): void {
  if (!layersRootGroup) return;
  clearGroup(layersRootGroup);
  layerEntries = [];
  layerHitTargets = [];

  if (!props.hasData || props.layers.length === 0) {
    updateExplodeAndStyles();
    return;
  }

  // Compute uniform outer EPE board envelope across all layers & model bbox
  const bb = props.bboxMm;
  let maxX = Math.max(20, (bb?.length_x_mm ?? 100) * 0.5);
  let maxY = Math.max(20, (bb?.width_y_mm ?? 100) * 0.5);
  for (const ly of props.layers) {
    for (const [x, y] of ly.contourCenteredMm) {
      if (Math.abs(x) > maxX) maxX = Math.abs(x);
      if (Math.abs(y) > maxY) maxY = Math.abs(y);
    }
  }
  const wallMm = Math.max(16, Math.min(30, Math.round(Math.max(maxX, maxY) * 0.2)));
  outerHalfX = Math.ceil((maxX + wallMm) / 2) * 2;
  outerHalfY = Math.ceil((maxY + wallMm) / 2) * 2;

  props.layers.forEach((ly, orderIndex) => {
    const group = new THREE.Group();
    const baseColor = isLayerWarning(ly) ? "#d97706" : layerColorHex(ly.layerIndex);

    // 1. Translucent EPE Foam Board Slab with cavity cutout
    const slabGeo = buildEpeSlabGeometry(ly.contourCenteredMm, ly.thicknessMm, outerHalfX, outerHalfY);
    const slabMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(baseColor),
      transparent: true,
      opacity: slabOpacityPct.value / 100,
      roughness: 0.68,
      metalness: 0.02,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const slabMesh = new THREE.Mesh(slabGeo, slabMat);
    slabMesh.rotation.x = -Math.PI / 2;
    slabMesh.position.set(0, ly.zStartMm + 0.3, 0);
    slabMesh.renderOrder = 6;
    slabMesh.userData.layerIndex = ly.layerIndex;
    group.add(slabMesh);
    layerHitTargets.push(slabMesh);

    // Subtle edges around foam slab & cavity rim
    const edgeGeo = new THREE.EdgesGeometry(slabGeo, 28);
    const slabEdgesMat = new THREE.LineBasicMaterial({
      color: new THREE.Color(baseColor),
      transparent: true,
      opacity: 0.52,
    });
    const slabEdges = new THREE.LineSegments(edgeGeo, slabEdgesMat);
    slabEdges.rotation.x = -Math.PI / 2;
    slabEdges.position.set(0, ly.zStartMm + 0.3, 0);
    slabEdges.renderOrder = 7;
    group.add(slabEdges);

    // 2. Layer EPE cavity contour lines (top & bottom of slab for crisp silhouette)
    const contourLines: THREE.Line[] = [];
    const contourMats: THREE.LineBasicMaterial[] = [];
    const topLoop = buildPolygonLineLoop(ly.contourCenteredMm, ly.zEndMm - 0.25, baseColor, false);
    if (topLoop) {
      group.add(topLoop.line);
      contourLines.push(topLoop.line);
      contourMats.push(topLoop.mat as THREE.LineBasicMaterial);
    }
    const botLoop = buildPolygonLineLoop(ly.contourCenteredMm, ly.zStartMm + 0.25, baseColor, false);
    if (botLoop) {
      group.add(botLoop.line);
      contourLines.push(botLoop.line);
      contourMats.push(botLoop.mat as THREE.LineBasicMaterial);
    }

    // 3. Model cross-section dashed reference contour at layer mid-height
    let sectionLine: THREE.Line | null = null;
    let sectionMat: THREE.LineDashedMaterial | null = null;
    if (ly.sectionCenteredMm && ly.sectionCenteredMm.length >= 3) {
      const zMid = 0.5 * (ly.zStartMm + ly.zEndMm);
      const sec = buildPolygonLineLoop(ly.sectionCenteredMm, zMid, "#334155", true);
      if (sec) {
        group.add(sec.line);
        sectionLine = sec.line;
        sectionMat = sec.mat as THREE.LineDashedMaterial;
      }
    }

    layersRootGroup!.add(group);
    layerEntries.push({
      layerIndex: ly.layerIndex,
      orderIndex,
      layer: ly,
      group,
      slabMesh,
      slabMat,
      slabEdges,
      slabEdgesMat,
      contourLines,
      contourMats,
      sectionLine,
      sectionMat,
      baseColor,
    });
  });

  rebuildFloorAndBbox();
  updateExplodeAndStyles();
}

function updateActiveCalloutSprite(): void {
  if (!calloutSpriteGroup) return;
  clearGroup(calloutSpriteGroup);

  const ly = activeCalloutLayer.value;
  if (!ly || !props.hasData) return;

  const entry = layerEntries.find((e) => e.layerIndex === ly.layerIndex);
  if (!entry) return;

  const bb = props.bboxMm;
  const maxDim = Math.max(bb?.length_x_mm ?? 120, bb?.width_y_mm ?? 120, bb?.height_z_mm ?? 120);
  const yOffset = entry.orderIndex * explodeGapMm.value;
  const zMid = 0.5 * (ly.zStartMm + ly.zEndMm) + yOffset;

  const devText =
    props.mode === "photo" && ly.maxDeviationMm !== null && ly.maxDeviationMm !== undefined
      ? ` · 偏差 ${ly.maxDeviationMm.toFixed(1)}mm`
      : "";
  const isWarn = isLayerWarning(ly);
  const label = `${ly.layerCode}（${ly.zStartMm.toFixed(0)}–${ly.zEndMm.toFixed(0)} mm${devText}）`;
  const sprite = createTextSprite(label, {
    bgColor: isWarn ? "rgba(251, 241, 223, 0.96)" : "rgba(255, 253, 249, 0.96)",
    borderColor: entry.baseColor,
    textColor: isWarn ? "#7a490f" : "#1c1917",
    scaleWorldWidth: Math.max(46, maxDim * 0.34),
  });
  sprite.position.set(outerHalfX + Math.max(24, maxDim * 0.16), zMid, 0);
  calloutSpriteGroup.add(sprite);
}

let explodeGuideHalfX = 0;
let explodeGuideHalfY = 0;

function updateExplodeGuides(): void {
  if (!explodeGuidesGroup) return;
  const visible = explodeGapMm.value > 0 && layerEntries.length > 1 && showLinerSlabs.value;
  if (!visible) {
    explodeGuidesGroup.visible = false;
    return;
  }

  const last = layerEntries[layerEntries.length - 1];
  const topY = Math.max(1, last.layer.zEndMm + last.orderIndex * explodeGapMm.value);

  // Build 4 unit-height corner guide lines once per outer envelope; slider drags only scale.y (zero alloc)
  if (
    explodeGuidesGroup.children.length === 0 ||
    explodeGuideHalfX !== outerHalfX ||
    explodeGuideHalfY !== outerHalfY
  ) {
    clearGroup(explodeGuidesGroup);
    explodeGuideHalfX = outerHalfX;
    explodeGuideHalfY = outerHalfY;
    const corners: [number, number][] = [
      [-outerHalfX, -outerHalfY],
      [outerHalfX, -outerHalfY],
      [outerHalfX, outerHalfY],
      [-outerHalfX, outerHalfY],
    ];
    for (const [cx, cz] of corners) {
      const geo = new THREE.BufferGeometry().setFromPoints([
        new THREE.Vector3(cx, 0, cz),
        new THREE.Vector3(cx, 1, cz),
      ]);
      const mat = new THREE.LineBasicMaterial({
        color: 0x94a3b8,
        transparent: true,
        opacity: 0.45,
      });
      const line = new THREE.Line(geo, mat);
      explodeGuidesGroup.add(line);
    }
  }

  explodeGuidesGroup.scale.set(1, topY, 1);
  explodeGuidesGroup.visible = true;
}

/** O(N_layers) zero-allocation interactive update for explode slider, isolation, hover & toggles. */
function updateExplodeAndStyles(): void {
  const gap = Math.max(0, explodeGapMm.value);
  const iso = effectiveIsolateLayer.value;
  const hover = hoveredLayerIndex.value;
  const baseOpacity = Math.max(0.1, Math.min(0.75, slabOpacityPct.value / 100));

  for (const entry of layerEntries) {
    entry.group.position.y = entry.orderIndex * gap;

    const isIsolatedTarget = iso !== null && iso === entry.layerIndex;
    const isDimmed = iso !== null && iso !== entry.layerIndex;
    const isHovered = hover !== null && hover === entry.layerIndex;

    if (entry.slabMesh && entry.slabMat) {
      entry.slabMesh.visible = showLinerSlabs.value && !isDimmed;
      entry.slabMat.opacity = isIsolatedTarget
        ? Math.min(0.52, baseOpacity + 0.18)
        : isHovered
          ? Math.min(0.48, baseOpacity + 0.14)
          : baseOpacity;
    }
    if (entry.slabEdges && entry.slabEdgesMat) {
      entry.slabEdges.visible = showLinerSlabs.value && !isDimmed;
      entry.slabEdgesMat.opacity = isIsolatedTarget || isHovered ? 0.92 : 0.45;
    }
    for (let i = 0; i < entry.contourLines.length; i++) {
      entry.contourLines[i].visible = showContours.value && !isDimmed;
      entry.contourMats[i].opacity = isIsolatedTarget || isHovered ? 1.0 : 0.88;
    }
    if (entry.sectionLine && entry.sectionMat) {
      entry.sectionLine.visible = showContours.value && !isDimmed;
      entry.sectionMat.opacity = isIsolatedTarget || isHovered ? 0.95 : 0.72;
    }
  }

  if (bboxGroup) {
    bboxGroup.visible = showBbox.value;
  }

  updateExplodeGuides();
  updateActiveCalloutSprite();
  scheduleRender(0);
}

function scheduleRender(dampingFrames = 0): void {
  needsRender = true;
  if (dampingFrames > dampingFramesLeft) {
    dampingFramesLeft = dampingFrames;
  }
  if (rafId !== null || typeof window === "undefined") return;
  const tick = () => {
    rafId = null;
    if (!renderer || !scene || !camera) return;
    if (dampingFramesLeft > 0) {
      dampingFramesLeft -= 1;
      controls?.update();
      needsRender = true;
    }
    if (needsRender) {
      needsRender = false;
      renderer.render(scene, camera);
    }
    if (dampingFramesLeft > 0 || needsRender) {
      rafId = window.requestAnimationFrame(tick);
    }
  };
  rafId = window.requestAnimationFrame(tick);
}

function setCameraPreset(preset: "iso" | "top" | "front" | "side"): void {
  activeCamPreset.value = preset;
  if (!camera || !controls) return;
  const bb = props.bboxMm;
  const L = Math.max(60, bb?.length_x_mm ?? 140, outerHalfX * 2);
  const W = Math.max(60, bb?.width_y_mm ?? 140, outerHalfY * 2);
  const totalLayersH =
    layerEntries.length > 0
      ? layerEntries[layerEntries.length - 1].layer.zEndMm +
        layerEntries[layerEntries.length - 1].orderIndex * explodeGapMm.value
      : bb?.height_z_mm ?? 140;
  const H = Math.max(60, bb?.height_z_mm ?? 140, totalLayersH);
  const maxDim = Math.max(L, W, H);
  const target = new THREE.Vector3(0, H * 0.48, 0);

  const vFov = (camera.fov * Math.PI) / 180;
  const aspect = Math.max(0.5, camera.aspect || 1.6);
  const hFov = 2 * Math.atan(Math.tan(vFov / 2) * aspect);
  const minFov = Math.min(vFov, hFov);
  const radius = 0.5 * Math.hypot(L, W, H);
  const fitDist = (radius / Math.sin(minFov / 2)) * 1.18;

  camera.near = Math.max(0.2, maxDim * 0.002);
  camera.far = Math.max(15000, maxDim * 40);
  camera.updateProjectionMatrix();

  controls.minDistance = Math.max(20, radius * 0.45);
  controls.maxDistance = Math.max(5000, radius * 14);

  if (preset === "iso") {
    const dir = new THREE.Vector3(0.62, 0.46, 0.64).normalize();
    camera.position.copy(target).addScaledVector(dir, fitDist);
  } else if (preset === "top") {
    camera.position.set(0, H * 0.5 + fitDist, 0.8);
  } else if (preset === "front") {
    camera.position.set(0, H * 0.5, fitDist);
  } else if (preset === "side") {
    camera.position.set(fitDist, H * 0.5, 0);
  }

  controls.target.copy(target);
  controls.update();
  scheduleRender(0);
}

function updateRendererSize(): void {
  if (!hostEl.value || !renderer || !camera) return;
  const width = hostEl.value.clientWidth;
  const height = hostEl.value.clientHeight;
  if (width < 20 || height < 20) return;
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
  renderer.setSize(width, height, false);
  if (!hasFramedOnce && props.hasData) {
    hasFramedOnce = true;
    setCameraPreset(activeCamPreset.value);
  } else {
    scheduleRender(1);
  }
}

function attachHoverHandlers(dom: HTMLCanvasElement): void {
  const raycaster = new THREE.Raycaster();
  const pointer = new THREE.Vector2();

  const onPointerMove = (ev: PointerEvent) => {
    if (ev.buttons !== 0 || !camera || !props.hasData || layerHitTargets.length === 0) return;
    const now = performance.now();
    if (now - lastHoverRaycastMs < 48) return; // throttled ~20 Hz hover check
    lastHoverRaycastMs = now;

    const rect = dom.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
    pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;

    raycaster.setFromCamera(pointer, camera);
    const visibleTargets = layerHitTargets.filter((m) => m.visible);
    if (visibleTargets.length === 0) {
      if (hoveredLayerIndex.value !== null) hoveredLayerIndex.value = null;
      return;
    }
    const hits = raycaster.intersectObjects(visibleTargets, false);
    if (hits.length > 0) {
      const idx = Number(hits[0].object.userData.layerIndex);
      if (Number.isFinite(idx) && hoveredLayerIndex.value !== idx) {
        hoveredLayerIndex.value = idx;
      }
    } else if (hoveredLayerIndex.value !== null) {
      hoveredLayerIndex.value = null;
    }
  };

  const onPointerLeave = () => {
    if (hoveredLayerIndex.value !== null) hoveredLayerIndex.value = null;
  };

  dom.addEventListener("pointermove", onPointerMove);
  dom.addEventListener("pointerleave", onPointerLeave);
  pointerCleanup = () => {
    dom.removeEventListener("pointermove", onPointerMove);
    dom.removeEventListener("pointerleave", onPointerLeave);
  };
}

function initThreeScene(): void {
  const host = hostEl.value;
  if (!host) return;

  const check = detectWebGLAvailability();
  if (!check.ok) {
    webglError.value = check.reason;
    return;
  }
  webglError.value = null;

  try {
    const width = Math.max(280, host.clientWidth || 640);
    const height = Math.max(320, host.clientHeight || 440);

    scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf5f2ec);

    camera = new THREE.PerspectiveCamera(42, width / height, 0.5, 25000);
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "default" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height, false);
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    renderer.domElement.style.display = "block";
    renderer.domElement.setAttribute("data-testid", props.canvasTestId);

    host.innerHTML = "";
    host.appendChild(renderer.domElement);

    renderer.domElement.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      webglError.value = "三维画面渲染中断，请重新打开预览。";
    });

    const ambient = new THREE.AmbientLight(0xfffdf9, 0.84);
    scene.add(ambient);
    const dir1 = new THREE.DirectionalLight(0xffffff, 0.86);
    dir1.position.set(420, 680, 440);
    scene.add(dir1);
    const dir2 = new THREE.DirectionalLight(0xeef5fc, 0.46);
    dir2.position.set(-420, 260, -360);
    scene.add(dir2);

    controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = true;
    controls.addEventListener("change", () => scheduleRender(0));
    controls.addEventListener("start", () => scheduleRender(20));
    controls.addEventListener("end", () => scheduleRender(24));

    rootGroup = new THREE.Group();
    modelGroup = new THREE.Group();
    layersRootGroup = new THREE.Group();
    bboxGroup = new THREE.Group();
    explodeGuidesGroup = new THREE.Group();
    calloutSpriteGroup = new THREE.Group();

    rootGroup.add(modelGroup);
    rootGroup.add(layersRootGroup);
    rootGroup.add(bboxGroup);
    rootGroup.add(explodeGuidesGroup);
    rootGroup.add(calloutSpriteGroup);
    scene.add(rootGroup);

    attachHoverHandlers(renderer.domElement);

    if (props.hasData) {
      rebuildModelMesh();
      rebuildLayers();
      setCameraPreset("iso");
      hasFramedOnce = host.clientWidth > 20;
    } else {
      setCameraPreset("iso");
    }

    scheduleRender(2);

    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => updateRendererSize());
      resizeObserver.observe(host);
    }
  } catch (err) {
    webglError.value = err instanceof Error ? err.message : "初始化三维预览失败";
    cleanupThreeScene();
  }
}

function cleanupThreeScene(): void {
  pointerCleanup?.();
  pointerCleanup = null;
  if (rafId !== null) {
    window.cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (resizeObserver) {
    resizeObserver.disconnect();
    resizeObserver = null;
  }
  if (controls) {
    controls.dispose();
    controls = null;
  }
  if (rootGroup) {
    disposeObject3D(rootGroup);
    rootGroup = null;
  }
  gridObj = null;
  modelGroup = null;
  layersRootGroup = null;
  bboxGroup = null;
  explodeGuidesGroup = null;
  calloutSpriteGroup = null;
  layerEntries = [];
  layerHitTargets = [];
  if (renderer) {
    renderer.dispose();
    if (renderer.domElement.parentElement) {
      renderer.domElement.parentElement.removeChild(renderer.domElement);
    }
    renderer = null;
  }
  scene = null;
  camera = null;
}

// Heavy geometry rebuild ONLY when mesh or active state actually changes
watch(
  () => [props.hasData, props.mesh],
  () => {
    if (!scene) return;
    const meshKey =
      props.hasData && props.mesh
        ? `1:${props.mesh.previewTriangleCount}:${props.mesh.verticesF32B64.slice(0, 48)}`
        : "0";
    if (meshKey !== lastMeshKey) {
      lastMeshKey = meshKey;
      rebuildModelMesh();
      rebuildFloorAndBbox();
      if (props.hasData) {
        setCameraPreset(activeCamPreset.value);
        hasFramedOnce = true;
      }
    }
  }
);

watch(
  () => [props.hasData, props.layers, props.bboxMm],
  () => {
    if (!scene) return;
    if (!props.hasData) {
      clearGroup(layersRootGroup);
      clearGroup(bboxGroup);
      clearGroup(explodeGuidesGroup);
      clearGroup(calloutSpriteGroup);
      layerEntries = [];
      layerHitTargets = [];
      explodeGapMm.value = 0;
      hoveredLayerIndex.value = null;
      return;
    }
    rebuildLayers();
    if (!hasFramedOnce) {
      setCameraPreset("iso");
      hasFramedOnce = true;
    }
  },
  { deep: false }
);

// Smoothly reframe camera distance when explode gap changes so all exploded layers stay visible
watch(
  () => explodeGapMm.value,
  () => {
    if (!scene || !props.hasData) return;
    updateExplodeAndStyles();
    setCameraPreset(activeCamPreset.value);
  }
);

// Lightweight O(N_layers) transform/material updates (zero geometry allocation, 60fps!)
watch(
  () => [
    effectiveIsolateLayer.value,
    hoveredLayerIndex.value,
    showLinerSlabs.value,
    showContours.value,
    showBbox.value,
    slabOpacityPct.value,
  ],
  () => {
    if (!scene || !props.hasData) return;
    updateExplodeAndStyles();
  }
);

onMounted(() => {
  initThreeScene();
});

onBeforeUnmount(() => {
  cleanupThreeScene();
});

defineExpose({
  setCameraPreset,
  resetExplode: () => {
    explodeGapMm.value = 0;
  },
});
</script>

<template>
  <section
    class="overall-preview-card"
    :data-testid="cardTestId"
    :data-overall-mode="mode"
    :data-layer-count="layers.length"
    :data-explode-mm="explodeGapMm"
    :data-isolated-layer="effectiveIsolateLayer ?? ''"
    :data-hovered-layer="hoveredLayerIndex ?? ''"
    :data-triangle-count="renderedTriangleCount"
    :data-decimated="isDecimatedAny ? '1' : '0'"
  >
    <!-- Unified Card Header -->
    <div class="overall-head">
      <div class="overall-head-left">
        <h3>{{ title }}</h3>
        <p class="overall-head-sub">{{ defaultSubtitle }}</p>
      </div>
      <div class="overall-head-badges">
        <span
          :class="mode === 'scan' ? 'pill pill-manual' : 'pill pill-warn'"
          data-testid="overall-mode-badge"
        >
          {{ mode === "scan" ? "真实扫描模型" : "近似预览 · 非测量级" }}
        </span>
        <span
          v-if="hasData && layers.length > 0"
          class="pill pill-neutral"
          data-testid="overall-layer-count-pill"
        >
          共 {{ layers.length }} 层
        </span>
        <slot name="header-extra" />
      </div>
    </div>

    <!-- Mode-Specific Concise Notice Bar -->
    <div
      :class="['overall-notice-bar', mode === 'scan' ? 'is-scan' : 'is-photo']"
      :role="mode === 'photo' ? 'alert' : 'note'"
      :data-testid="noticeTestId || (mode === 'photo' ? 'vh-disclaimer-banner' : 'scan-overall-notice')"
    >
      <span>{{ effectiveNoticeText }}</span>
    </div>

    <!-- Explicit Fallback Decimation Warning (never silent if stride fallback triggers) -->
    <div
      v-if="hasData && effectiveDecimationWarning"
      class="overall-notice-bar is-photo"
      role="status"
      data-testid="overall-decimation-warning"
    >
      <span>{{ effectiveDecimationWarning }}</span>
    </div>

    <!-- Optional Mode-Specific Pre-Controls (Photo readiness, generation, converged deviation summary) -->
    <slot name="before-controls" />

    <!-- Unified 3D Interactive Toolbar (Identical skeleton & control sizes in both modes) -->
    <div v-if="hasData" class="overall-toolbar" data-testid="overall-toolbar">
      <div class="overall-toolbar-group">
        <div class="overall-cam-group" role="group" aria-label="查看视角">
          <button
            type="button"
            :class="['overall-cam-btn', { active: activeCamPreset === 'iso' }]"
            data-testid="overall-cam-iso"
            @click="setCameraPreset('iso')"
          >
            等轴
          </button>
          <button
            type="button"
            :class="['overall-cam-btn', { active: activeCamPreset === 'top' }]"
            data-testid="overall-cam-top"
            @click="setCameraPreset('top')"
          >
            俯视
          </button>
          <button
            type="button"
            :class="['overall-cam-btn', { active: activeCamPreset === 'front' }]"
            data-testid="overall-cam-front"
            @click="setCameraPreset('front')"
          >
            正视
          </button>
          <button
            type="button"
            :class="['overall-cam-btn', { active: activeCamPreset === 'side' }]"
            data-testid="overall-cam-side"
            @click="setCameraPreset('side')"
          >
            侧视
          </button>
        </div>

        <!-- Exploded View Slider (0 = assembled closed state) -->
        <label class="overall-explode-ctrl" data-testid="overall-explode-ctrl">
          <span class="overall-explode-label">层间拉开</span>
          <input
            v-model.number="explodeGapMm"
            type="range"
            min="0"
            :max="maxExplodeGapMm"
            step="1"
            class="overall-explode-slider"
            :disabled="layers.length <= 1"
            data-testid="overall-explode-slider"
            aria-label="层间拉开距离（毫米）"
          />
          <span class="overall-explode-value" data-testid="overall-explode-value">
            {{ explodeGapMm === 0 ? "合拢 0 mm" : `+${explodeGapMm} mm` }}
          </span>
          <button
            v-if="explodeGapMm > 0"
            type="button"
            class="overall-explode-reset"
            data-testid="overall-explode-reset"
            @click="explodeGapMm = 0"
          >
            合拢
          </button>
        </label>
      </div>

      <div class="overall-toolbar-group">
        <label :class="['overall-toggle-chip', { active: showLinerSlabs }]">
          <input v-model="showLinerSlabs" type="checkbox" data-testid="overall-toggle-slabs" />
          <span>内衬板层</span>
        </label>
        <label :class="['overall-toggle-chip', { active: showContours }]">
          <input v-model="showContours" type="checkbox" data-testid="overall-toggle-contours" />
          <span>层轮廓线</span>
        </label>
        <label :class="['overall-toggle-chip', { active: showBbox }]">
          <input v-model="showBbox" type="checkbox" data-testid="overall-toggle-bbox" />
          <span>包围盒</span>
        </label>
        <label class="overall-opacity-ctrl">
          <span>板层透明</span>
          <input
            v-model.number="slabOpacityPct"
            type="range"
            min="12"
            max="65"
            step="4"
            data-testid="overall-opacity-slider"
            aria-label="内衬板层透明度"
          />
        </label>
      </div>
    </div>

    <!-- Unified Layer Isolation Strip -->
    <div
      v-if="hasData && layers.length > 0"
      class="overall-iso-bar"
      data-testid="overall-iso-bar"
    >
      <span class="overall-iso-caption">按层查看：</span>
      <button
        type="button"
        :class="['overall-iso-btn', { active: effectiveIsolateLayer === null }]"
        :data-testid="`${isolateTestIdPrefix}-isolate-all`"
        data-overall-role="isolate-all"
        @click="setIsolateLayer(null)"
      >
        全部 {{ layers.length }} 层
      </button>
      <button
        v-for="ly in layers"
        :key="ly.layerIndex"
        type="button"
        :class="[
          'overall-iso-btn',
          {
            active: effectiveIsolateLayer === ly.layerIndex,
            warn: isLayerWarning(ly),
          },
        ]"
        :data-testid="`${isolateTestIdPrefix}-isolate-layer-${ly.layerIndex}`"
        :data-overall-layer="ly.layerIndex"
        @mouseenter="hoveredLayerIndex = ly.layerIndex"
        @mouseleave="hoveredLayerIndex = null"
        @click="toggleIsolateLayer(ly.layerIndex)"
      >
        <span class="overall-swatch" :style="{ background: layerColorHex(ly.layerIndex) }" />
        <span>{{ ly.layerCode }}</span>
        <span
          v-if="isLayerWarning(ly)"
          class="overall-warn-dot"
          :title="mode === 'photo' ? '截面偏差超 5 mm' : (ly.warningMessage || '该层存在切片告警')"
          :data-testid="`${isolateTestIdPrefix}-warn-dot-${ly.layerIndex}`"
        >!</span>
      </button>
    </div>

    <!-- Unified 3D Viewport Stage -->
    <div class="overall-viewport" data-testid="overall-viewport">
      <div v-if="webglError" class="overall-webgl-fallback" data-testid="overall-webgl-fallback">
        <strong>三维画布暂不可用：</strong>
        <span>{{ webglError }}</span>
        <span v-if="bboxMm">
          模型包围盒：{{ bboxMm.length_x_mm.toFixed(1) }} × {{ bboxMm.width_y_mm.toFixed(1) }} ×
          {{ bboxMm.height_z_mm.toFixed(1) }} mm
        </span>
      </div>
      <div
        ref="hostEl"
        class="overall-canvas-host"
        :class="{ hidden: Boolean(webglError) }"
      />

      <!-- Non-overlapping Active Layer HUD (ONLY shown when isolated or hovered) -->
      <div
        v-if="hasData && !webglError && activeCalloutLayer"
        :class="['overall-hud-top-left', { 'is-warn': isLayerWarning(activeCalloutLayer) }]"
        data-testid="overall-active-layer-hud"
      >
        <span
          class="overall-swatch"
          :style="{ background: layerColorHex(activeCalloutLayer.layerIndex) }"
        />
        <strong>{{ activeCalloutLayer.layerCode }}</strong>
        <span>
          高度 {{ activeCalloutLayer.zStartMm.toFixed(0) }}–{{ activeCalloutLayer.zEndMm.toFixed(0) }} mm
        </span>
        <span>
          内衬 {{ activeCalloutLayer.contourWidthMm.toFixed(1) }}×{{ activeCalloutLayer.contourDepthMm.toFixed(1) }} mm
        </span>
        <span
          v-if="
            mode === 'photo' &&
            activeCalloutLayer.maxDeviationMm !== null &&
            activeCalloutLayer.maxDeviationMm !== undefined
          "
        >
          偏差 {{ activeCalloutLayer.maxDeviationMm.toFixed(1) }} mm
        </span>
        <span
          v-if="mode === 'scan' && activeCalloutLayer.warningMessage"
          class="overall-hud-warn-text"
          data-testid="overall-hud-warning"
        >
          ⚠ {{ activeCalloutLayer.warningMessage }}
        </span>
        <span class="overall-hud-tag">{{ activeCalloutReason }}</span>
      </div>

      <!-- Compact Bounding Box Dimensions HUD -->
      <div
        v-if="hasData && !webglError && bboxMm"
        class="overall-hud-top-right"
        data-testid="overall-bbox-hud"
      >
        <span>
          {{ bboxMm.length_x_mm.toFixed(1) }} × {{ bboxMm.width_y_mm.toFixed(1) }} ×
          {{ bboxMm.height_z_mm.toFixed(1) }} mm
        </span>
      </div>

      <!-- Loading State -->
      <div v-if="loading && !webglError" class="overall-empty-state" data-testid="overall-loading-state">
        <div class="overall-empty-card">
          <h4>{{ loadingText }}</h4>
          <p>原始高精度数据保持不变，预览画布就绪后自动展示。</p>
        </div>
      </div>

      <!-- Guided Empty State (No Errors) -->
      <div
        v-else-if="!hasData && !webglError"
        class="overall-empty-state"
        data-testid="overall-empty-state"
      >
        <div class="overall-empty-card">
          <h4>{{ emptyTitle }}</h4>
          <p>{{ emptyDescription }}</p>
          <p v-if="emptyNote" class="overall-empty-note">{{ emptyNote }}</p>
        </div>
      </div>
    </div>

    <!-- Unified Legend & Interaction Footer -->
    <div class="overall-legend-bar" data-testid="overall-legend-bar">
      <div class="overall-legend-items">
        <span class="overall-legend-item">
          <i class="overall-legend-swatch is-model" />
          {{ mode === "scan" ? "真实扫描模型" : "近似三维模型" }}
        </span>
        <span class="overall-legend-item">
          <i class="overall-legend-swatch is-slab" />
          EPE 内衬板层
        </span>
        <span class="overall-legend-item">
          <i class="overall-legend-line" />
          内衬轮廓线
        </span>
        <span class="overall-legend-item">
          <i class="overall-legend-line is-section" />
          模型截面线
        </span>
      </div>

      <div class="overall-footer-meta">
        <span>拖动旋转 · 滚轮缩放 · 右键平移</span>
        <span v-if="hasData && meshStatsText" data-testid="overall-mesh-stats">
          {{ meshStatsText }}
        </span>
        <slot name="footer-extra" />
      </div>
    </div>
  </section>
</template>
