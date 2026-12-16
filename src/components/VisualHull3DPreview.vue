<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import ActionButton from "./ActionButton.vue";
import ResizableRightPane from "./ResizableRightPane.vue";
import { runAsyncTask } from "../lib/asyncTask";
import {
  exportVisualHullStl,
  generateVisualHull3D,
  listenVisualHullProgress,
  pickStlSavePath,
  type ContourExtractionResult,
  type LayerPlanResult,
  type ThreeViewKind,
  type VisualHull3DResult,
  type VisualHullLayerValidationItem,
  type VisualHullStlExportResult,
} from "../lib/tauri";

const LAYER_PALETTE = [
  "#2563eb", // L1 blue
  "#0d9488", // L2 teal
  "#d97706", // L3 amber
  "#7c3aed", // L4 violet
  "#db2777", // L5 rose
  "#059669", // L6 emerald
  "#ea580c", // L7 orange
  "#0284c7", // L8 sky
];

const RESOLUTION_PRESETS_MM = [
  { label: "1.0 mm 精细", value: 1.0 },
  { label: "2.0 mm 默认", value: 2.0 },
  { label: "3.0 mm 快速", value: 3.0 },
  { label: "5.0 mm 粗略", value: 5.0 },
];

const props = defineProps<{
  projectId: number | null;
  projectName: string;
  taskCode: string;
  topHasPhoto: boolean;
  topPxPerMm: number | null;
  topContour: ContourExtractionResult | null;
  frontHasPhoto: boolean;
  frontPxPerMm: number | null;
  frontContour: ContourExtractionResult | null;
  sideHasPhoto: boolean;
  sidePxPerMm: number | null;
  sideContour: ContourExtractionResult | null;
  layerPlan: LayerPlanResult | null;
}>();

const emit = defineEmits<{
  (e: "switch-view", view: ThreeViewKind): void;
}>();

interface ViewReadiness {
  key: ThreeViewKind;
  label: string;
  axisHint: string;
  hasPhoto: boolean;
  calibrated: boolean;
  hasContour: boolean;
  ready: boolean;
  statusText: string;
  dimsText: string | null;
}

const viewReadinessList = computed<ViewReadiness[]>(() => {
  const buildItem = (
    key: ThreeViewKind,
    label: string,
    axisHint: string,
    hasPhoto: boolean,
    pxPerMm: number | null,
    contour: ContourExtractionResult | null
  ): ViewReadiness => {
    const calibrated = pxPerMm !== null && Number.isFinite(pxPerMm) && pxPerMm > 0;
    const poly = contour?.base_contour?.polyline_mm ?? [];
    const hasContour = poly.length >= 3;
    const ready = calibrated && hasContour;
    let statusText = "已就绪";
    if (!hasPhoto && !hasContour) {
      statusText = "缺少照片";
    } else if (!calibrated) {
      statusText = "标定缺失";
    } else if (!hasContour) {
      statusText = "未提取轮廓";
    }
    const bb = contour?.base_contour?.bbox_mm;
    const dimsText = bb ? `${bb.width_mm.toFixed(1)} × ${bb.height_mm.toFixed(1)} mm` : null;
    return { key, label, axisHint, hasPhoto, calibrated, hasContour, ready, statusText, dimsText };
  };

  return [
    buildItem("top", "俯视图", "限定 XY", props.topHasPhoto, props.topPxPerMm, props.topContour),
    buildItem("front", "正面图", "限定 XZ", props.frontHasPhoto, props.frontPxPerMm, props.frontContour),
    buildItem("side", "侧面图", "限定 YZ", props.sideHasPhoto, props.sidePxPerMm, props.sideContour),
  ];
});

const missingViews = computed<ViewReadiness[]>(() =>
  viewReadinessList.value.filter((v) => !v.ready)
);

const allThreeViewsReady = computed<boolean>(() => missingViews.value.length === 0);

const missingPromptText = computed<string | null>(() => {
  if (allThreeViewsReady.value) return null;
  const parts = missingViews.value.map((v) => `${v.label}（${v.statusText}）`);
  return `缺少必要视图或标定：${parts.join("、")}。请补齐全部三视图的标定与闭合轮廓后再生成近似三维模型。`;
});

// Generation & export state
const voxelSizeMm = ref<number>(2.0);
const generating = ref<boolean>(false);
const progressPercent = ref<number>(0);
const progressStage = ref<string>("");
const errorMessage = ref<string | null>(null);
const hullResult = ref<VisualHull3DResult | null>(null);
const resultSignature = ref<string | null>(null);
const exportingStl = ref<boolean>(false);
const lastStlExport = ref<VisualHullStlExportResult | null>(null);

// 3D display controls
const hostEl = ref<HTMLDivElement | null>(null);
const webglError = ref<string | null>(null);
const shellOpacityPct = ref<number>(48);
const showCutPlanes = ref<boolean>(true);
const showDesignContours3D = ref<boolean>(true);
const showBbox3D = ref<boolean>(true);
const isolateLayerIndex = ref<number | null>(null);
const selectedValidationLayerIndex = ref<number | null>(null);

const inputSignature = computed<string>(() => {
  const topLen = props.topContour?.base_contour.polyline_mm.length ?? 0;
  const topW = props.topContour?.base_contour.bbox_mm.width_mm ?? 0;
  const frontLen = props.frontContour?.base_contour.polyline_mm.length ?? 0;
  const frontH = props.frontContour?.base_contour.bbox_mm.height_mm ?? 0;
  const sideLen = props.sideContour?.base_contour.polyline_mm.length ?? 0;
  const sideH = props.sideContour?.base_contour.bbox_mm.height_mm ?? 0;
  const layersKey = (props.layerPlan?.layers ?? [])
    .map((l) => `${l.layer_index}:${l.scale_x_ratio}:${l.scale_y_ratio}:${l.offset_mm}:${l.z_end_mm}`)
    .join("|");
  return `${props.projectId}|${topLen}:${topW}:${props.topPxPerMm}|${frontLen}:${frontH}:${props.frontPxPerMm}|${sideLen}:${sideH}:${props.sidePxPerMm}|${layersKey}`;
});

const isStaleResult = computed<boolean>(
  () => Boolean(hullResult.value && resultSignature.value && resultSignature.value !== inputSignature.value)
);

const validationLayers = computed<VisualHullLayerValidationItem[]>(
  () => hullResult.value?.layer_validation.layers ?? []
);

const activeValidationLayer = computed<VisualHullLayerValidationItem | null>(() => {
  const list = validationLayers.value;
  if (!list.length) return null;
  if (selectedValidationLayerIndex.value !== null) {
    const found = list.find((l) => l.layer_index === selectedValidationLayerIndex.value);
    if (found) return found;
  }
  return list[0];
});

function layerColorHex(layerIndex: number): string {
  return LAYER_PALETTE[(Math.max(1, layerIndex) - 1) % LAYER_PALETTE.length];
}

// Reset preview cleanly when switching projects
watch(
  () => props.projectId,
  () => {
    hullResult.value = null;
    resultSignature.value = null;
    errorMessage.value = null;
    lastStlExport.value = null;
    isolateLayerIndex.value = null;
    selectedValidationLayerIndex.value = null;
    clearSceneContent();
  }
);

// Decode base64 little-endian typed arrays from sidecar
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

// =========================================================================
// Three.js scene lifecycle (non-reactive handles for smooth 60fps orbit)
// =========================================================================
let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let contentGroup: THREE.Group | null = null;
let resizeObserver: ResizeObserver | null = null;
let rafId: number | null = null;
let cachedVerts: Float32Array | null = null;
let cachedIndices: Uint32Array | null = null;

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
      return { ok: false, reason: "当前设备暂不支持三维画面渲染（右侧尺寸偏差与逐层截面校验仍可正常查看）" };
    }
    return { ok: true, reason: "" };
  } catch (err) {
    return {
      ok: false,
      reason: err instanceof Error ? err.message : "检测三维渲染环境失败",
    };
  }
}

function disposeObject3D(root: THREE.Object3D): void {
  root.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    if (mesh.geometry) {
      mesh.geometry.dispose();
    }
    const mat = (mesh as { material?: THREE.Material | THREE.Material[] }).material;
    if (Array.isArray(mat)) {
      for (const m of mat) {
        disposeMaterial(m);
      }
    } else if (mat) {
      disposeMaterial(mat);
    }
  });
}

function disposeMaterial(material: THREE.Material): void {
  const matRecord = material as unknown as Record<string, unknown>;
  if (matRecord.map instanceof THREE.Texture) {
    matRecord.map.dispose();
  }
  material.dispose();
}

function clearSceneContent(): void {
  if (!contentGroup) return;
  while (contentGroup.children.length > 0) {
    const child = contentGroup.children[0];
    contentGroup.remove(child);
    disposeObject3D(child);
  }
}

function createTextSprite(
  text: string,
  opts: { bgColor: string; borderColor: string; textColor: string; scaleWorldWidth: number }
): THREE.Sprite {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const fontSize = 28;
  const padX = 18;
  const padY = 10;
  if (ctx) {
    ctx.font = `700 ${fontSize}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`;
    const w = Math.max(96, Math.ceil(ctx.measureText(text).width) + padX * 2);
    const h = fontSize + padY * 2;
    canvas.width = Math.min(768, w);
    canvas.height = h;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    const r = 10;
    ctx.beginPath();
    ctx.roundRect(0, 0, canvas.width, canvas.height, r);
    ctx.fillStyle = opts.bgColor;
    ctx.fill();
    ctx.lineWidth = 3;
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
  sprite.renderOrder = 25;
  return sprite;
}

function buildPolygonLineLoop(
  ptsCenteredMm: [number, number][],
  zHeightMm: number,
  colorHex: string,
  dashed = false
): THREE.Line | null {
  if (ptsCenteredMm.length < 3) return null;
  // Coordinate mapping: PackStudio (X, Y, Z_up) -> Three.js (X, Z_up, Y)
  const pts3d: THREE.Vector3[] = ptsCenteredMm.map(
    ([x, y]) => new THREE.Vector3(x, zHeightMm, y)
  );
  pts3d.push(pts3d[0].clone());
  const geo = new THREE.BufferGeometry().setFromPoints(pts3d);
  if (dashed) {
    const mat = new THREE.LineDashedMaterial({
      color: new THREE.Color(colorHex),
      dashSize: 4,
      gapSize: 2.5,
      transparent: true,
      opacity: 0.95,
    });
    const line = new THREE.Line(geo, mat);
    line.computeLineDistances();
    line.renderOrder = 14;
    return line;
  }
  const mat = new THREE.LineBasicMaterial({
    color: new THREE.Color(colorHex),
    transparent: true,
    opacity: 0.95,
  });
  const line = new THREE.Line(geo, mat);
  line.renderOrder = 14;
  return line;
}

function rebuildSceneContent(): void {
  if (!scene || !contentGroup || !hullResult.value || !cachedVerts || !cachedIndices) return;
  clearSceneContent();

  const res = hullResult.value;
  const bb = res.model_bbox_mm;
  const L = Math.max(20, bb.length_x_mm);
  const W = Math.max(20, bb.width_y_mm);
  const H = Math.max(20, bb.height_z_mm);
  const maxDim = Math.max(L, W, H);
  const shellOpacity = Math.max(0.12, Math.min(0.9, shellOpacityPct.value / 100));

  // Floor reference grid
  const gridSpan = Math.ceil((Math.max(L, W) * 1.6) / 20) * 20;
  const gridDivs = Math.max(8, Math.min(30, Math.round(gridSpan / 20)));
  const grid = new THREE.GridHelper(gridSpan, gridDivs, 0xcbd5e1, 0xe2e8f0);
  grid.position.set(0, -0.3, 0);
  contentGroup.add(grid);

  // Split triangles into per-layer buckets by centroid Z (mm) so layers can be colored & isolated
  const layers = res.layer_validation.layers;
  const bucketPositions = new Map<number, number[]>(); // layer_index (or 0 for default/unlayered) -> flat xyz in Three.js frame

  const triCount = cachedIndices.length / 3;
  for (let t = 0; t < triCount; t++) {
    const i0 = cachedIndices[t * 3] * 3;
    const i1 = cachedIndices[t * 3 + 1] * 3;
    const i2 = cachedIndices[t * 3 + 2] * 3;

    const x0 = cachedVerts[i0];
    const y0 = cachedVerts[i0 + 1];
    const z0 = cachedVerts[i0 + 2];
    const x1 = cachedVerts[i1];
    const y1 = cachedVerts[i1 + 1];
    const z1 = cachedVerts[i1 + 2];
    const x2 = cachedVerts[i2];
    const y2 = cachedVerts[i2 + 1];
    const z2 = cachedVerts[i2 + 2];

    const zCent = (z0 + z1 + z2) / 3.0;
    let assignedLayer = 0;
    if (layers.length > 0) {
      for (const ly of layers) {
        if (zCent >= ly.z_start_mm - 1e-4 && zCent <= ly.z_end_mm + 1e-4) {
          assignedLayer = ly.layer_index;
          break;
        }
      }
      if (assignedLayer === 0) {
        assignedLayer = zCent < layers[0].z_start_mm ? layers[0].layer_index : layers[layers.length - 1].layer_index;
      }
    }

    let arr = bucketPositions.get(assignedLayer);
    if (!arr) {
      arr = [];
      bucketPositions.set(assignedLayer, arr);
    }
    // Map PackStudio right-handed (X, Y, Z_up) -> Three.js (X, Z_up, Y)
    // Swapping Y and Z flips handedness, so reverse winding (v0, v2, v1) to keep outward normals!
    arr.push(x0, z0, y0, x2, z2, y2, x1, z1, y1);
  }

  for (const [layerIdx, coords] of bucketPositions.entries()) {
    if (coords.length === 0) continue;
    const isIsolatedTarget = isolateLayerIndex.value !== null && isolateLayerIndex.value === layerIdx;
    const isDimmed = isolateLayerIndex.value !== null && isolateLayerIndex.value !== layerIdx;

    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(coords, 3));
    geo.computeVertexNormals();

    const colorHex = layerIdx > 0 ? layerColorHex(layerIdx) : "#3b82f6";
    const mat = new THREE.MeshPhysicalMaterial({
      color: new THREE.Color(colorHex),
      transparent: true,
      opacity: isDimmed ? 0.08 : isIsolatedTarget ? Math.min(0.76, shellOpacity + 0.22) : shellOpacity,
      roughness: 0.42,
      metalness: 0.05,
      side: THREE.DoubleSide,
      depthWrite: isIsolatedTarget,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.renderOrder = isIsolatedTarget ? 8 : isDimmed ? 2 : 5;
    contentGroup.add(mesh);
  }

  // Layer cutting planes & design contour overlays
  const planeSpanX = Math.max(L, ...layers.map((l) => l.design_width_mm || 0)) * 1.18;
  const planeSpanY = Math.max(W, ...layers.map((l) => l.design_depth_mm || 0)) * 1.18;

  for (const ly of layers) {
    const isIsolated = isolateLayerIndex.value === null || isolateLayerIndex.value === ly.layer_index;
    const isSelected = selectedValidationLayerIndex.value === ly.layer_index;
    const colorHex = ly.exceeds_threshold ? "#d97706" : layerColorHex(ly.layer_index);
    const zPlane = Math.min(ly.z_end_mm, H + 2);
    const zMid = 0.5 * (ly.z_start_mm + ly.z_end_mm);

    if (showCutPlanes.value && isIsolated) {
      // Translucent horizontal cutting plane at layer top boundary z_end_mm
      const planeGeo = new THREE.PlaneGeometry(planeSpanX, planeSpanY);
      const planeMat = new THREE.MeshBasicMaterial({
        color: new THREE.Color(colorHex),
        transparent: true,
        opacity: isSelected || isolateLayerIndex.value === ly.layer_index ? 0.16 : 0.07,
        side: THREE.DoubleSide,
        depthWrite: false,
      });
      const planeMesh = new THREE.Mesh(planeGeo, planeMat);
      planeMesh.rotation.x = -Math.PI / 2;
      planeMesh.position.set(0, zPlane, 0);
      planeMesh.renderOrder = 3;
      contentGroup.add(planeMesh);

      // Thin border around cutting plane
      const planeBorderGeo = new THREE.EdgesGeometry(planeGeo);
      const planeBorderMat = new THREE.LineBasicMaterial({
        color: new THREE.Color(colorHex),
        transparent: true,
        opacity: isSelected ? 0.85 : 0.35,
      });
      const planeBorder = new THREE.LineSegments(planeBorderGeo, planeBorderMat);
      planeBorder.rotation.x = -Math.PI / 2;
      planeBorder.position.set(0, zPlane, 0);
      contentGroup.add(planeBorder);

      // Layer label sprite at right side of cut plane
      const tagText = ly.exceeds_threshold
        ? `${ly.layer_code} (${ly.z_start_mm}-${ly.z_end_mm}mm · 偏差${ly.max_deviation_mm?.toFixed(1)}mm)`
        : `${ly.layer_code} (${ly.z_start_mm}-${ly.z_end_mm}mm)`;
      const sprite = createTextSprite(tagText, {
        bgColor: ly.exceeds_threshold ? "rgba(254, 243, 199, 0.95)" : "rgba(255, 255, 255, 0.92)",
        borderColor: colorHex,
        textColor: ly.exceeds_threshold ? "#92400e" : "#1e293b",
        scaleWorldWidth: Math.max(42, maxDim * 0.34),
      });
      sprite.position.set(planeSpanX * 0.54, zMid, 0);
      contentGroup.add(sprite);
    }

    if (showDesignContours3D.value && isIsolated) {
      // Visual-hull cross-section outline at layer mid-height
      const hullLoop = buildPolygonLineLoop(
        ly.hull_section_centered_mm,
        zMid,
        layerColorHex(ly.layer_index),
        false
      );
      if (hullLoop) contentGroup.add(hullLoop);

      // Layer design cavity contour at layer mid-height (dashed, highlighted yellow if > 5mm)
      const designLoop = buildPolygonLineLoop(
        ly.design_centered_mm,
        zMid + 0.4,
        ly.exceeds_threshold ? "#eab308" : "#dc2626",
        true
      );
      if (designLoop) contentGroup.add(designLoop);
    }
  }

  // Model bounding box wireframe + mm dimension labels
  if (showBbox3D.value) {
    const cx = 0.5 * (bb.min_x_mm + bb.max_x_mm);
    const cy = 0.5 * (bb.min_y_mm + bb.max_y_mm);
    const cz = 0.5 * (bb.min_z_mm + bb.max_z_mm);
    const boxGeo = new THREE.BoxGeometry(L, H, W);
    const edgeGeo = new THREE.EdgesGeometry(boxGeo);
    const edgeMat = new THREE.LineBasicMaterial({
      color: 0x334155,
      transparent: true,
      opacity: 0.65,
    });
    const wire = new THREE.LineSegments(edgeGeo, edgeMat);
    wire.position.set(cx, cz, cy);
    contentGroup.add(wire);
    boxGeo.dispose();

    const lblW = Math.max(44, maxDim * 0.32);
    const xLbl = createTextSprite(`X = ${L.toFixed(1)} mm`, {
      bgColor: "rgba(255, 255, 255, 0.92)",
      borderColor: "#475569",
      textColor: "#0f172a",
      scaleWorldWidth: lblW,
    });
    xLbl.position.set(cx, 2, bb.max_y_mm + Math.max(14, maxDim * 0.1));
    contentGroup.add(xLbl);

    const yLbl = createTextSprite(`Y = ${W.toFixed(1)} mm`, {
      bgColor: "rgba(255, 255, 255, 0.92)",
      borderColor: "#475569",
      textColor: "#0f172a",
      scaleWorldWidth: lblW,
    });
    yLbl.position.set(bb.min_x_mm - Math.max(18, maxDim * 0.13), 2, cy);
    contentGroup.add(yLbl);

    const zLbl = createTextSprite(`Z = ${H.toFixed(1)} mm`, {
      bgColor: "rgba(255, 255, 255, 0.92)",
      borderColor: "#475569",
      textColor: "#0f172a",
      scaleWorldWidth: lblW,
    });
    zLbl.position.set(bb.min_x_mm - Math.max(18, maxDim * 0.13), cz, bb.min_y_mm);
    contentGroup.add(zLbl);
  }
}

function setCameraPreset(preset: "iso" | "top" | "front" | "side"): void {
  if (!camera || !controls) return;
  const bb = hullResult.value?.model_bbox_mm;
  const L = Math.max(60, bb?.length_x_mm ?? 150);
  const W = Math.max(60, bb?.width_y_mm ?? 150);
  const H = Math.max(60, bb?.height_z_mm ?? 120);
  const maxDim = Math.max(L, W, H);
  const target = new THREE.Vector3(0, H * 0.48, 0);

  if (preset === "iso") {
    camera.position.set(maxDim * 1.35, maxDim * 1.05, maxDim * 1.45);
  } else if (preset === "top") {
    camera.position.set(0, maxDim * 2.1, 1);
  } else if (preset === "front") {
    camera.position.set(0, H * 0.52, maxDim * 1.85);
  } else if (preset === "side") {
    camera.position.set(maxDim * 1.85, H * 0.52, 0);
  }

  controls.target.copy(target);
  controls.update();
}

function updateRendererSize(): void {
  if (!hostEl.value || !renderer || !camera) return;
  const width = Math.max(280, hostEl.value.clientWidth);
  const height = Math.max(320, hostEl.value.clientHeight);
  camera.aspect = width / height;
  camera.updateProjectionMatrix();
  renderer.setSize(width, height, false);
}

function startRenderLoop(): void {
  const tick = () => {
    rafId = window.requestAnimationFrame(tick);
    if (controls) controls.update();
    if (renderer && scene && camera) {
      renderer.render(scene, camera);
    }
  };
  tick();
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
    const height = Math.max(320, host.clientHeight || 420);

    scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf8fafc);

    camera = new THREE.PerspectiveCamera(42, width / height, 1, 20000);
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false, powerPreference: "default" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height, false);
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    renderer.domElement.style.display = "block";
    renderer.domElement.setAttribute("data-testid", "vh-3d-canvas");

    host.innerHTML = "";
    host.appendChild(renderer.domElement);

    renderer.domElement.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      webglError.value = "三维画面渲染中断，请刷新视图。";
    });

    const ambient = new THREE.AmbientLight(0xffffff, 0.78);
    scene.add(ambient);
    const dir1 = new THREE.DirectionalLight(0xffffff, 0.72);
    dir1.position.set(400, 650, 420);
    scene.add(dir1);
    const dir2 = new THREE.DirectionalLight(0xdbeafe, 0.4);
    dir2.position.set(-420, 320, -380);
    scene.add(dir2);

    controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = true;
    controls.minDistance = 40;
    controls.maxDistance = 6000;

    contentGroup = new THREE.Group();
    scene.add(contentGroup);

    if (hullResult.value && cachedVerts && cachedIndices) {
      rebuildSceneContent();
      setCameraPreset("iso");
    } else {
      setCameraPreset("iso");
    }
    startRenderLoop();

    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => updateRendererSize());
      resizeObserver.observe(host);
    }
  } catch (err) {
    webglError.value = err instanceof Error ? err.message : "初始化 Three.js 渲染器失败";
    cleanupThreeScene();
  }
}

function cleanupThreeScene(): void {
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
  if (contentGroup) {
    disposeObject3D(contentGroup);
    contentGroup = null;
  }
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

watch(
  () => [
    shellOpacityPct.value,
    showCutPlanes.value,
    showDesignContours3D.value,
    showBbox3D.value,
    isolateLayerIndex.value,
    selectedValidationLayerIndex.value,
  ],
  () => {
    if (scene && contentGroup && hullResult.value) {
      rebuildSceneContent();
    }
  }
);

onMounted(() => {
  initThreeScene();
});

onBeforeUnmount(() => {
  cleanupThreeScene();
});

// =========================================================================
// Sidecar visual hull generation & STL export actions
// =========================================================================
async function handleGenerate(): Promise<void> {
  if (!allThreeViewsReady.value) {
    errorMessage.value = missingPromptText.value;
    return;
  }
  const vs = Number(voxelSizeMm.value);
  if (!Number.isFinite(vs) || vs < 0.5 || vs > 10.0) {
    errorMessage.value = "体素分辨率必须在 0.5–10.0 mm 之间（默认 2.0 mm）。";
    return;
  }

  generating.value = true;
  errorMessage.value = null;
  progressPercent.value = 5;
  progressStage.value = "正在提交三视图轮廓给计算服务…";

  const cleanupHolder: { unlisten: (() => void) | null } = { unlisten: null };
  try {
    await runAsyncTask(
      {
        key: "capture:visual-hull-3d",
        label: "正在执行三视图体素雕刻（近似 3D）…",
        delayMs: 300,
        initialProgress: 5,
        errorTitle: "近似三维模型生成失败",
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async (ctx) => {
        cleanupHolder.unlisten = await listenVisualHullProgress((ev) => {
          progressPercent.value = ev.percent;
          progressStage.value = ev.stage;
          ctx.setProgress(ev.percent, ev.stage);
        });

        const res = await generateVisualHull3D({
          topPolylineMm: props.topContour?.base_contour.polyline_mm ?? null,
          frontPolylineMm: props.frontContour?.base_contour.polyline_mm ?? null,
          sidePolylineMm: props.sideContour?.base_contour.polyline_mm ?? null,
          voxelSizeMm: vs,
          topPxPerMm: props.topPxPerMm,
          frontPxPerMm: props.frontPxPerMm,
          sidePxPerMm: props.sidePxPerMm,
          topCalibrated: Boolean(props.topPxPerMm && props.topPxPerMm > 0),
          frontCalibrated: Boolean(props.frontPxPerMm && props.frontPxPerMm > 0),
          sideCalibrated: Boolean(props.sidePxPerMm && props.sidePxPerMm > 0),
          layerPlan: props.layerPlan,
        });

        cachedVerts = decodeFloat32Base64(res.mesh.vertices_f32_b64);
        cachedIndices = decodeUint32Base64(res.mesh.indices_u32_b64);
        hullResult.value = res;
        resultSignature.value = inputSignature.value;
        lastStlExport.value = null;
        isolateLayerIndex.value = null;
        selectedValidationLayerIndex.value = res.layer_validation.layers[0]?.layer_index ?? null;
        progressPercent.value = 100;
        progressStage.value = "近似三维预览已生成";

        await nextTick();
        if (!renderer && hostEl.value && !webglError.value) {
          initThreeScene();
        }
        if (scene && contentGroup) {
          rebuildSceneContent();
          setCameraPreset("iso");
        }
      }
    );
  } finally {
    cleanupHolder.unlisten?.();
    generating.value = false;
  }
}

async function handleExportStl(): Promise<void> {
  if (!hullResult.value || exportingStl.value) return;
  exportingStl.value = true;
  errorMessage.value = null;
  try {
    const prefix = (props.taskCode || props.projectName || "PackStudio").trim();
    const defaultName = `${prefix}_近似模型-三视图生成-非测量级.stl`;
    const savePath = await pickStlSavePath(defaultName);
    if (!savePath) return;

    await runAsyncTask(
      {
        key: "capture:export-visual-hull-stl",
        label: "正在导出近似三维模型 STL…",
        errorTitle: "导出近似 STL 失败",
        successToast: (res) =>
          res ? `已导出近似 STL：${res.filename}（非测量级，不作为切割依据）` : null,
        onError: (msg) => {
          errorMessage.value = msg;
        },
      },
      async () => {
        const exp = await exportVisualHullStl({
          outputPath: savePath,
          verticesF32B64: hullResult.value!.mesh.vertices_f32_b64,
          indicesU32B64: hullResult.value!.mesh.indices_u32_b64,
          projectName: props.projectName,
          taskCode: props.taskCode,
        });
        lastStlExport.value = exp;
        return exp;
      }
    );
  } finally {
    exportingStl.value = false;
  }
}

function selectAndIsolateLayer(layerIndex: number): void {
  selectedValidationLayerIndex.value = layerIndex;
  if (isolateLayerIndex.value === layerIndex) {
    isolateLayerIndex.value = null;
  } else {
    isolateLayerIndex.value = layerIndex;
  }
}

// =========================================================================
// 2D Cross-Section Overlay Comparison SVG helpers
// =========================================================================
const overlaySvgMetrics = computed(() => {
  const ly = activeValidationLayer.value;
  if (!ly) return null;
  const allPts: [number, number][] = [
    ...ly.hull_section_centered_mm,
    ...ly.hull_section_offset_centered_mm,
    ...ly.design_centered_mm,
  ];
  if (allPts.length === 0) return null;

  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const [x, y] of allPts) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }
  const span = Math.max(20, maxX - minX, maxY - minY);
  const pad = span * 0.14;
  const cx = 0.5 * (minX + maxX);
  const cy = 0.5 * (minY + maxY);
  const half = span * 0.5 + pad;
  const vb = `${(cx - half).toFixed(2)} ${(cy - half).toFixed(2)} ${(half * 2).toFixed(2)} ${(half * 2).toFixed(2)}`;

  const toPoints = (pts: [number, number][]) =>
    pts.map(([x, y]) => `${x.toFixed(2)},${y.toFixed(2)}`).join(" ");

  return {
    viewBox: vb,
    strokeWidth: Math.max(0.7, span * 0.011),
    hullPoints: toPoints(ly.hull_section_centered_mm),
    hullOffsetPoints: toPoints(ly.hull_section_offset_centered_mm),
    designPoints: toPoints(ly.design_centered_mm),
    dashArray: `${(span * 0.025).toFixed(1)} ${(span * 0.018).toFixed(1)}`,
  };
});

function formatSignedMm(val: number | null): string {
  if (val === null || !Number.isFinite(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(1)} mm`;
}
</script>

<template>
  <div class="vh-workspace" data-testid="visual-hull-3d-workspace">
    <!-- Left main 3D preview column -->
    <section class="vh-main-col">
      <!-- Mandatory Non-Measurement / Non-Cutting Disclaimer Banner -->
      <div class="vh-disclaimer-banner" role="alert" data-testid="vh-disclaimer-banner">
        <strong>近似预览 · 非测量级 · 严禁作为切割依据：</strong>
        本模型由俯视（XY）∩ 正面（XZ）∩ 侧面（YZ）三视图轮廓体素雕刻生成，仅作形体与分层校验参考；
        <strong>凹陷、内部空腔与遮挡面无法还原</strong>，贵重或复杂器物仍须走三维扫描路线。
      </div>

      <!-- Three-View Readiness Strip -->
      <div class="vh-readiness-bar" data-testid="vh-readiness-bar">
        <div
          v-for="item in viewReadinessList"
          :key="item.key"
          class="vh-view-chip"
          :class="{ ready: item.ready, missing: !item.ready }"
          :data-testid="`vh-view-status-${item.key}`"
        >
          <span class="vh-chip-dot" />
          <span class="vh-chip-label">{{ item.label }}（{{ item.axisHint }}）</span>
          <span class="vh-chip-state">
            {{ item.ready ? item.dimsText || "已就绪" : item.statusText }}
          </span>
          <button
            v-if="!item.ready"
            type="button"
            class="vh-jump-btn"
            @click="emit('switch-view', item.key)"
          >
            去补齐
          </button>
        </div>
      </div>

      <!-- Explicit missing-view / error alert -->
      <div v-if="missingPromptText" class="vh-missing-alert" data-testid="vh-missing-view-alert">
        {{ missingPromptText }}
      </div>
      <div v-if="errorMessage && errorMessage !== missingPromptText" class="vh-error-alert" data-testid="vh-error-alert">
        {{ errorMessage }}
      </div>
      <div v-if="isStaleResult" class="vh-stale-alert">
        三视图轮廓或分层方案已更新，请重新点击「生成近似三维模型」同步校验结果。
      </div>

      <!-- Action & Resolution Toolbar -->
      <div class="vh-controls-bar">
        <div class="vh-controls-group">
          <label class="vh-res-label">
            <span>体素分辨率</span>
            <input
              v-model.number="voxelSizeMm"
              type="number"
              min="0.5"
              max="10"
              step="0.5"
              class="vh-res-input"
              :disabled="generating"
              data-testid="vh-voxel-size-input"
            />
            <span class="vh-unit">mm</span>
          </label>
          <div class="vh-preset-pills">
            <button
              v-for="p in RESOLUTION_PRESETS_MM"
              :key="p.value"
              type="button"
              class="vh-mini-btn"
              :class="{ active: Math.abs(voxelSizeMm - p.value) < 1e-6 }"
              :disabled="generating"
              @click="voxelSizeMm = p.value"
            >
              {{ p.label }}
            </button>
          </div>
        </div>

        <div class="vh-controls-group">
          <ActionButton
            type="button"
            class="btn btn-primary"
            :loading="generating"
            :disabled="!allThreeViewsReady"
            loading-text="体素雕刻中…"
            data-testid="vh-generate-btn"
            @click="handleGenerate"
          >
            {{ hullResult ? "重新生成近似三维模型" : "一键生成近似三维模型" }}
          </ActionButton>
          <ActionButton
            type="button"
            class="btn btn-secondary"
            :loading="exportingStl"
            :disabled="!hullResult || generating"
            loading-text="导出 STL…"
            data-testid="vh-export-stl-btn"
            @click="handleExportStl"
          >
            导出近似 STL
          </ActionButton>
        </div>
      </div>

      <!-- Non-blocking Live Progress Strip -->
      <div v-if="generating" class="vh-progress-strip" data-testid="vh-progress-strip">
        <div class="vh-progress-header">
          <span>{{ progressStage || "正在体素雕刻…" }}</span>
          <strong>{{ progressPercent }}%</strong>
        </div>
        <div class="vh-progress-track">
          <div class="vh-progress-fill" :style="{ width: `${progressPercent}%` }" />
        </div>
      </div>

      <!-- 3D Viewport Toolbar (Camera + Layer Isolation + Overlays) -->
      <div v-if="hullResult" class="vh-scene-toolbar">
        <div class="vh-controls-group">
          <button type="button" class="vh-mini-btn" @click="setCameraPreset('iso')">等轴测</button>
          <button type="button" class="vh-mini-btn" @click="setCameraPreset('top')">俯视</button>
          <button type="button" class="vh-mini-btn" @click="setCameraPreset('front')">正视</button>
          <button type="button" class="vh-mini-btn" @click="setCameraPreset('side')">侧视</button>
        </div>

        <div class="vh-controls-group">
          <label class="vh-toggle-chip" :class="{ active: showCutPlanes }">
            <input v-model="showCutPlanes" type="checkbox" />
            <span>分层切割面</span>
          </label>
          <label class="vh-toggle-chip" :class="{ active: showDesignContours3D }">
            <input v-model="showDesignContours3D" type="checkbox" />
            <span>设计轮廓叠加</span>
          </label>
          <label class="vh-toggle-chip" :class="{ active: showBbox3D }">
            <input v-model="showBbox3D" type="checkbox" />
            <span>包围盒 (mm)</span>
          </label>
          <label class="vh-opacity-ctrl">
            <span>外壳透明</span>
            <input v-model.number="shellOpacityPct" type="range" min="15" max="85" step="5" />
          </label>
        </div>
      </div>

      <!-- Layer Isolation Chips -->
      <div v-if="hullResult && validationLayers.length > 0" class="vh-layer-iso-bar">
        <span class="vh-iso-caption">按层隔离：</span>
        <button
          type="button"
          class="vh-mini-btn"
          :class="{ active: isolateLayerIndex === null }"
          data-testid="vh-isolate-all"
          @click="isolateLayerIndex = null"
        >
          全部 {{ validationLayers.length }} 层
        </button>
        <button
          v-for="ly in validationLayers"
          :key="ly.layer_index"
          type="button"
          class="vh-mini-btn vh-layer-pill"
          :class="{
            active: isolateLayerIndex === ly.layer_index,
            warn: ly.exceeds_threshold,
          }"
          :data-testid="`vh-isolate-layer-${ly.layer_index}`"
          @click="selectAndIsolateLayer(ly.layer_index)"
        >
          <span class="vh-swatch" :style="{ background: layerColorHex(ly.layer_index) }" />
          <span>{{ ly.layer_code }}</span>
          <span v-if="ly.exceeds_threshold" class="vh-warn-dot" title="截面偏差超 5 mm">!</span>
        </button>
      </div>

      <!-- Three.js WebGL Canvas Container -->
      <div class="vh-viewport-box">
        <div v-if="webglError" class="vh-webgl-fallback" data-testid="vh-webgl-fallback">
          <strong>三维画布不可用：</strong>{{ webglError }}
        </div>
        <div v-else ref="hostEl" class="vh-canvas-host" />

        <div v-if="!hullResult && !generating && !webglError" class="vh-empty-overlay">
          <div class="vh-empty-card">
            <h4>三视图视觉外壳近似 3D 预览</h4>
            <p>
              当俯视图、正面图、侧面图均完成标定并提取闭合轮廓后，点击上方
              <strong>「一键生成近似三维模型」</strong>
              即可在右侧核对包围盒偏差与逐层切割面轮廓。
            </p>
            <p class="vh-empty-note">
              仅用于直观检视与分层交叉校验（非测量级，不作为切割依据）。
            </p>
          </div>
        </div>
      </div>

      <div class="vh-viewport-footer">
        <span>操作：左键拖动旋转 · 滚轮缩放 · 右键平移 · 点击层按钮可单独隔离查看</span>
        <span v-if="hullResult" class="vh-mesh-meta">
          分辨率 {{ hullResult.voxel_size_mm }} mm ·
          {{ hullResult.mesh.triangle_count.toLocaleString() }} 三角面 ·
          近似体积 {{ hullResult.approx_volume_cm3.toFixed(1) }} cm³
        </span>
      </div>
    </section>

    <!-- Right Resizable Analysis & Layer Validation Pane -->
    <ResizableRightPane
      storage-key="visual-hull-3d-pane-width"
      :default-width="410"
      :min-width="330"
      :max-width="640"
      title="近似模型校验与导出"
    >
      <div class="vh-side-content">
        <!-- 1. Bounding Box vs Three-View Measured Dimensions -->
        <section class="vh-card" data-testid="vh-bbox-deviation-card">
          <div class="vh-card-header">
            <h4>模型包围盒与三视图实测偏差（mm）</h4>
            <span
              v-if="hullResult"
              class="vh-badge"
              :class="hullResult.bbox_deviation_mm.within_threshold ? 'ok' : 'warn'"
              data-testid="vh-bbox-status-badge"
            >
              {{
                hullResult.bbox_deviation_mm.within_threshold
                  ? `偏差 ≤ ${hullResult.bbox_deviation_mm.threshold_mm} mm`
                  : `最大偏差 ${hullResult.bbox_deviation_mm.max_abs_deviation_mm.toFixed(1)} mm`
              }}
            </span>
          </div>

          <div v-if="!hullResult" class="vh-muted-text">
            生成近似三维模型后，此处显示模型包围盒与俯视/正面/侧面实测尺寸（mm）的逐轴偏差。
          </div>

          <template v-else>
            <table class="vh-table">
              <thead>
                <tr>
                  <th>轴向</th>
                  <th>三视图实测</th>
                  <th>近似模型</th>
                  <th>偏差 Δ</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>长 X</td>
                  <td>{{ hullResult.measured_views_mm.reference_x_mm.toFixed(1) }} mm</td>
                  <td>{{ hullResult.model_bbox_mm.length_x_mm.toFixed(1) }} mm</td>
                  <td :class="{ 'vh-text-warn': hullResult.bbox_deviation_mm.abs_dx_mm > 5 }">
                    {{ formatSignedMm(hullResult.bbox_deviation_mm.dx_mm) }}
                  </td>
                </tr>
                <tr>
                  <td>宽 Y</td>
                  <td>{{ hullResult.measured_views_mm.reference_y_mm.toFixed(1) }} mm</td>
                  <td>{{ hullResult.model_bbox_mm.width_y_mm.toFixed(1) }} mm</td>
                  <td :class="{ 'vh-text-warn': hullResult.bbox_deviation_mm.abs_dy_mm > 5 }">
                    {{ formatSignedMm(hullResult.bbox_deviation_mm.dy_mm) }}
                  </td>
                </tr>
                <tr>
                  <td>高 Z</td>
                  <td>{{ hullResult.measured_views_mm.reference_z_mm.toFixed(1) }} mm</td>
                  <td>{{ hullResult.model_bbox_mm.height_z_mm.toFixed(1) }} mm</td>
                  <td :class="{ 'vh-text-warn': hullResult.bbox_deviation_mm.abs_dz_mm > 5 }">
                    {{ formatSignedMm(hullResult.bbox_deviation_mm.dz_mm) }}
                  </td>
                </tr>
              </tbody>
            </table>

            <div class="vh-cross-view-meta">
              <span>俯视 {{ hullResult.measured_views_mm.top_width_x_mm.toFixed(1) }}×{{ hullResult.measured_views_mm.top_depth_y_mm.toFixed(1) }} mm</span>
              <span>正面 {{ hullResult.measured_views_mm.front_width_x_mm.toFixed(1) }}×{{ hullResult.measured_views_mm.front_height_z_mm.toFixed(1) }} mm</span>
              <span>侧面 {{ hullResult.measured_views_mm.side_width_y_mm.toFixed(1) }}×{{ hullResult.measured_views_mm.side_height_z_mm.toFixed(1) }} mm</span>
            </div>

            <ul v-if="hullResult.warnings.length > 0" class="vh-warnings-list">
              <li v-for="(w, idx) in hullResult.warnings" :key="idx">{{ w }}</li>
            </ul>
          </template>
        </section>

        <!-- 2. Per-Layer Cross-Section Validation -->
        <section class="vh-card" data-testid="vh-layer-validation-card">
          <div class="vh-card-header">
            <h4>逐层截面与分层设计轮廓校验</h4>
            <span
              v-if="hullResult && validationLayers.length > 0"
              class="vh-badge"
              :class="hullResult.layer_validation.warning_count === 0 ? 'ok' : 'warn'"
              data-testid="vh-layer-validation-badge"
            >
              {{
                hullResult.layer_validation.warning_count === 0
                  ? "全部层 ≤ 5 mm"
                  : `${hullResult.layer_validation.warning_count} 层偏差 > 5 mm`
              }}
            </span>
          </div>

          <div v-if="!hullResult" class="vh-muted-text">
            生成近似三维模型后，将逐层提取视觉外壳截面轮廓并与当前分层方案的设计轮廓叠加比对；单层偏差超过 5.0 mm 将标黄提示检查标定或缩放。
          </div>

          <div v-else-if="validationLayers.length === 0" class="vh-muted-text">
            当前项目尚未生成分层内衬方案，请先在「俯视图」中生成分层方案后再做逐层截面校验。
          </div>

          <template v-else>
            <div
              v-if="hullResult.layer_validation.warning_count > 0"
              class="vh-yellow-banner"
              data-testid="vh-layer-yellow-warning"
            >
              发现 <strong>{{ hullResult.layer_validation.warning_count }}</strong> 层截面与设计轮廓偏差超过 5.0 mm，请检查三视图标定（px/mm）或核对对应层的缩放比例。
            </div>

            <div class="vh-layer-rows">
              <button
                v-for="ly in validationLayers"
                :key="ly.layer_index"
                type="button"
                class="vh-layer-row"
                :class="{
                  selected: activeValidationLayer?.layer_index === ly.layer_index,
                  warning: ly.exceeds_threshold,
                }"
                :data-testid="`vh-layer-row-${ly.layer_index}`"
                @click="selectedValidationLayerIndex = ly.layer_index"
              >
                <div class="vh-layer-row-top">
                  <span class="vh-layer-title">
                    <span class="vh-swatch" :style="{ background: layerColorHex(ly.layer_index) }" />
                    <strong>{{ ly.layer_code }}</strong>
                    <span class="vh-z-range">{{ ly.z_start_mm }}–{{ ly.z_end_mm }} mm</span>
                  </span>
                  <span
                    class="vh-dev-pill"
                    :class="ly.exceeds_threshold ? 'warn' : 'ok'"
                  >
                    {{
                      ly.max_deviation_mm !== null
                        ? `偏差 ${ly.max_deviation_mm.toFixed(1)} mm`
                        : "无截面"
                    }}
                  </span>
                </div>
                <div class="vh-layer-row-sub">
                  <span>外壳 {{ ly.hull_width_mm.toFixed(1) }}×{{ ly.hull_depth_mm.toFixed(1) }} mm</span>
                  <span>设计 {{ ly.design_width_mm.toFixed(1) }}×{{ ly.design_depth_mm.toFixed(1) }} mm（含 +{{ ly.offset_mm }}mm）</span>
                </div>
                <div v-if="ly.warning_message" class="vh-layer-row-warn">
                  {{ ly.warning_message }}
                </div>
              </button>
            </div>

            <!-- 2D Cross-Section Overlay Comparison SVG -->
            <div v-if="activeValidationLayer && overlaySvgMetrics" class="vh-overlay-box">
              <div class="vh-overlay-header">
                <strong>{{ activeValidationLayer.layer_code }} 截面叠加对比（XY 平面 · mm）</strong>
                <button
                  type="button"
                  class="vh-mini-btn"
                  @click="selectAndIsolateLayer(activeValidationLayer.layer_index)"
                >
                  {{ isolateLayerIndex === activeValidationLayer.layer_index ? "取消三维隔离" : "在三维中隔离此层" }}
                </button>
              </div>

              <svg
                class="vh-overlay-svg"
                :viewBox="overlaySvgMetrics.viewBox"
                preserveAspectRatio="xMidYMid meet"
                data-testid="vh-layer-overlay-svg"
              >
                <!-- Visual hull slab cross-section -->
                <polygon
                  v-if="overlaySvgMetrics.hullPoints"
                  :points="overlaySvgMetrics.hullPoints"
                  fill="rgba(37, 99, 235, 0.14)"
                  stroke="#2563eb"
                  :stroke-width="overlaySvgMetrics.strokeWidth"
                />
                <!-- Visual hull + layer clearance offset reference -->
                <polygon
                  v-if="overlaySvgMetrics.hullOffsetPoints"
                  :points="overlaySvgMetrics.hullOffsetPoints"
                  fill="none"
                  stroke="#0d9488"
                  :stroke-width="overlaySvgMetrics.strokeWidth * 0.9"
                  :stroke-dasharray="overlaySvgMetrics.dashArray"
                />
                <!-- Current layer design contour -->
                <polygon
                  v-if="overlaySvgMetrics.designPoints"
                  :points="overlaySvgMetrics.designPoints"
                  fill="none"
                  :stroke="activeValidationLayer.exceeds_threshold ? '#d97706' : '#dc2626'"
                  :stroke-width="overlaySvgMetrics.strokeWidth * 1.15"
                />
              </svg>

              <div class="vh-overlay-legend">
                <span><i class="leg-line leg-hull" /> 外壳截面</span>
                <span><i class="leg-line leg-exp" /> 外壳 + 间隙参考</span>
                <span>
                  <i
                    class="leg-line"
                    :class="activeValidationLayer.exceeds_threshold ? 'leg-warn' : 'leg-design'"
                  />
                  分层设计轮廓
                </span>
              </div>
            </div>
          </template>
        </section>

        <!-- 3. STL Export Result & Boundary Notice -->
        <section class="vh-card">
          <div class="vh-card-header">
            <h4>近似 STL 导出与使用边界</h4>
          </div>
          <p class="vh-muted-text">
            导出为二进制 STL（单位：<code>mm</code>），文件名自动标记
            <strong>「近似模型-三视图生成-非测量级」</strong>。
            严禁将此近似模型直接导入 CAM / CNC 或作为内衬切割依据。
          </p>
          <div v-if="lastStlExport" class="vh-export-receipt" data-testid="vh-stl-export-receipt">
            <div><strong>已导出：</strong>{{ lastStlExport.filename }}</div>
            <div class="vh-export-path">{{ lastStlExport.output_path }}</div>
            <div>
              三角面 {{ lastStlExport.triangle_count.toLocaleString() }} ·
              {{ (lastStlExport.file_size_bytes / 1024).toFixed(1) }} KB ·
              包围盒 {{ lastStlExport.bbox_mm.length_x_mm.toFixed(1) }} ×
              {{ lastStlExport.bbox_mm.width_y_mm.toFixed(1) }} ×
              {{ lastStlExport.bbox_mm.height_z_mm.toFixed(1) }} mm
            </div>
          </div>
        </section>
      </div>
    </ResizableRightPane>
  </div>
</template>

<style scoped>
.vh-workspace {
  display: flex;
  flex: 1;
  min-height: 0;
  gap: 0;
  background: var(--bg-app);
}

.vh-main-col {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  overflow: hidden;
}

.vh-disclaimer-banner {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  font-size: var(--text-xs);
  line-height: 1.5;
}

.vh-readiness-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.vh-view-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: var(--radius-pill);
  font-size: var(--text-xs);
  border: 1px solid var(--border);
  background: var(--bg-surface);
}

.vh-view-chip.ready {
  border-color: var(--ok-border);
  background: var(--ok-soft);
  color: var(--ok-strong);
}

.vh-view-chip.missing {
  border-color: var(--err-border);
  background: var(--err-soft);
  color: var(--err-strong);
}

.vh-chip-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}

.vh-chip-label {
  font-weight: 600;
}

.vh-chip-state {
  font-variant-numeric: tabular-nums;
}

.vh-jump-btn {
  appearance: none;
  border: 1px solid var(--err);
  background: var(--bg-surface);
  color: var(--err);
  border-radius: var(--radius-xs);
  padding: 1px 7px;
  font-size: var(--text-xs);
  font-weight: 600;
  cursor: pointer;
}

.vh-jump-btn:hover {
  background: var(--err-soft);
}

.vh-missing-alert,
.vh-error-alert {
  background: var(--err-soft);
  border: 1px solid var(--err-border);
  color: var(--err-strong);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  font-size: var(--text-sm);
  font-weight: 500;
}

.vh-stale-alert {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  border-radius: var(--radius-md);
  padding: 6px 12px;
  font-size: var(--text-xs);
}

.vh-controls-bar,
.vh-scene-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.vh-controls-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.vh-res-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: var(--text-xs);
  font-weight: 600;
  color: var(--text-primary);
}

.vh-res-input {
  width: 64px;
  padding: 4px 6px;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
  background: var(--bg-input);
  color: var(--text-primary);
}

.vh-unit {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.vh-preset-pills {
  display: inline-flex;
  gap: 4px;
}

.vh-mini-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: var(--radius-sm);
  min-height: 30px;
  padding: 4px 10px;
  font-size: var(--text-xs);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.vh-mini-btn:hover:not(:disabled) {
  background: var(--bg-subtle);
}

.vh-mini-btn.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.vh-mini-btn.warn {
  border-color: var(--warn-border);
  background: var(--warn-soft);
  color: var(--warn-strong);
}

.vh-progress-strip {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vh-progress-header {
  display: flex;
  justify-content: space-between;
  font-size: var(--text-xs);
  color: var(--text-primary);
}

.vh-progress-track {
  height: 7px;
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  overflow: hidden;
}

.vh-progress-fill {
  height: 100%;
  background: var(--accent);
  transition: width 0.16s ease;
}

.vh-toggle-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 30px;
  padding: 4px 9px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  font-size: var(--text-xs);
  cursor: pointer;
  user-select: none;
}

.vh-toggle-chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.vh-opacity-ctrl {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.vh-opacity-ctrl input {
  width: 72px;
  accent-color: var(--accent);
}

.vh-layer-iso-bar {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}

.vh-iso-caption {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.vh-swatch {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 2px;
}

.vh-warn-dot {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--warn);
  color: var(--text-on-accent);
  font-size: 10px;
  font-weight: 700;
}

.vh-viewport-box {
  position: relative;
  flex: 1;
  min-height: 320px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--bg-surface);
  overflow: hidden;
}

.vh-canvas-host {
  width: 100%;
  height: 100%;
}

.vh-webgl-fallback {
  padding: 20px;
  color: var(--warn-strong);
  background: var(--warn-soft);
  font-size: var(--text-sm);
  line-height: 1.6;
}

.vh-empty-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  pointer-events: none;
  padding: 16px;
}

.vh-empty-card {
  max-width: 440px;
  background: var(--overlay-light);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 16px 20px;
  text-align: center;
  box-shadow: var(--shadow-md);
}

.vh-empty-card h4 {
  margin: 0 0 8px;
  font-size: var(--text-base);
}

.vh-empty-card p {
  margin: 0 0 6px;
  font-size: var(--text-sm);
  color: var(--text-secondary);
  line-height: 1.55;
}

.vh-empty-note {
  color: var(--warn) !important;
  font-weight: 600;
}

.vh-viewport-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.vh-mesh-meta {
  font-variant-numeric: tabular-nums;
}

.vh-side-content {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 10px 12px 18px;
}

.vh-card {
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.vh-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.vh-card-header h4 {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--text-primary);
}

.vh-badge {
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 2px 8px;
  border-radius: var(--radius-pill);
  white-space: nowrap;
}

.vh-badge.ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
}

.vh-badge.warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
  border: 1px solid var(--warn-border);
}

.vh-muted-text {
  margin: 0;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  line-height: 1.5;
}

.vh-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.vh-table th,
.vh-table td {
  padding: 5px 6px;
  border-bottom: 1px solid var(--border-subtle);
  text-align: right;
}

.vh-table th:first-child,
.vh-table td:first-child {
  text-align: left;
  font-weight: 600;
}

.vh-text-warn {
  color: var(--warn-strong);
  font-weight: 700;
  background: var(--warn-soft);
}

.vh-cross-view-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.vh-warnings-list {
  margin: 0;
  padding-left: 16px;
  font-size: var(--text-xs);
  color: var(--warn-strong);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  border-radius: var(--radius-sm);
  padding-top: 6px;
  padding-bottom: 6px;
  padding-right: 8px;
}

.vh-yellow-banner {
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  border-radius: var(--radius-sm);
  padding: 7px 10px;
  font-size: var(--text-xs);
  line-height: 1.45;
}

.vh-layer-rows {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vh-layer-row {
  appearance: none;
  text-align: left;
  border: 1px solid var(--border);
  background: var(--bg-app);
  border-radius: var(--radius-md);
  padding: 7px 9px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.vh-layer-row.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
}

.vh-layer-row.warning {
  border-color: var(--warn-border);
  background: var(--warn-soft);
}

.vh-layer-row-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--text-xs);
}

.vh-layer-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.vh-z-range {
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.vh-dev-pill {
  font-size: var(--text-xs);
  font-weight: 600;
  padding: 1px 7px;
  border-radius: var(--radius-pill);
  font-variant-numeric: tabular-nums;
}

.vh-dev-pill.ok {
  background: var(--ok-soft);
  color: var(--ok-strong);
}

.vh-dev-pill.warn {
  background: var(--warn-soft);
  color: var(--warn-strong);
}

.vh-layer-row-sub {
  display: flex;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}

.vh-layer-row-warn {
  font-size: var(--text-xs);
  color: var(--warn-strong);
  font-weight: 600;
}

.vh-overlay-box {
  border-top: 1px solid var(--border-subtle);
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vh-overlay-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  font-size: var(--text-xs);
}

.vh-overlay-svg {
  width: 100%;
  height: 170px;
  background: var(--bg-app);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
}

.vh-overlay-legend {
  display: flex;
  justify-content: center;
  gap: 12px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.leg-line {
  display: inline-block;
  width: 14px;
  height: 2px;
  vertical-align: middle;
  margin-right: 4px;
}

.leg-hull {
  background: var(--info);
}

.leg-exp {
  border-top: 2px dashed var(--ok);
  height: 0;
}

.leg-design {
  background: var(--accent);
}

.leg-warn {
  background: var(--warn);
}

.vh-export-receipt {
  background: var(--ok-soft);
  border: 1px solid var(--ok-border);
  color: var(--ok-strong);
  border-radius: var(--radius-sm);
  padding: 8px 10px;
  font-size: var(--text-xs);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.vh-export-path {
  font-family: var(--font-mono);
  font-size: var(--text-xs);
  word-break: break-all;
}
</style>
