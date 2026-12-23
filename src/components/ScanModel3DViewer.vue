<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import {
  computePoseDeltaMatrix,
  type Matrix3,
  type ScanModelBboxMm,
  type ScanPreviewMesh,
} from "../lib/scanTauri";

type RenderMode = "solid" | "wireframe" | "solid_wireframe";

const props = defineProps<{
  previewMesh: ScanPreviewMesh | null;
  bboxMm: ScanModelBboxMm | null;
  modelLabel?: string;
  /** Draft model pose (XYZ degrees); preview mesh already includes saved pose. */
  rotationDeg?: [number, number, number];
  savedRotationDeg?: [number, number, number];
  /** Three-point base selection mode: click model surface to pick points (mm). */
  pickMode?: boolean;
  pickPoints?: [number, number, number][];
  /** Camera move requested by the picking flow. */
  viewPreset?: "iso" | "top" | "bottom" | "front" | "side" | null;
  /** Optional repair preview highlight overlays (in the same coordinate frame as previewMesh). */
  filledHolesMesh?: ScanPreviewMesh | null;
  removedFragmentsMesh?: ScanPreviewMesh | null;
}>();

const emit = defineEmits<{
  (e: "pick", point: [number, number, number]): void;
}>();

const hostEl = ref<HTMLDivElement | null>(null);
const webglError = ref<string | null>(null);
const renderMode = ref<RenderMode>("solid");
const showBbox = ref<boolean>(true);
const showGrid = ref<boolean>(true);

let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let contentGroup: THREE.Group | null = null;
let resizeObserver: ResizeObserver | null = null;
let rafId: number | null = null;
let pickTargets: THREE.Mesh[] = [];
let pickDownPos: { x: number; y: number } | null = null;
let pickDragging = false;
let pickCleanup: Array<() => void> = [];
let hoverMarker: THREE.Mesh | null = null;
const SNAP_SCREEN_PX = 48;
const PICK_DRAG_PX = 8;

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
        reason: "当前图形环境暂不支持 3D 硬件加速，无法渲染三维模型（下方包围盒尺寸核对与模型信息仍可正常查看）",
      };
    }
    return { ok: true, reason: "" };
  } catch (err) {
    return {
      ok: false,
      reason: err instanceof Error ? err.message : "检测 3D 图形环境失败",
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

function clearSceneContent(): void {
  if (!contentGroup) return;
  while (contentGroup.children.length > 0) {
    const child = contentGroup.children[0];
    contentGroup.remove(child);
    disposeObject3D(child);
  }
}

function createTextSprite(text: string, scaleWorldWidth: number): THREE.Sprite {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const fontSize = 26;
  const padX = 16;
  const padY = 8;
  if (ctx) {
    ctx.font = `700 ${fontSize}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`;
    const w = Math.max(96, Math.ceil(ctx.measureText(text).width) + padX * 2);
    const h = fontSize + padY * 2;
    canvas.width = Math.min(720, w);
    canvas.height = h;
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    ctx.beginPath();
    ctx.roundRect(0, 0, canvas.width, canvas.height, 8);
    ctx.fillStyle = "rgba(255, 255, 255, 0.94)";
    ctx.fill();
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = "#475569";
    ctx.stroke();

    ctx.fillStyle = "#0f172a";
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
  sprite.scale.set(scaleWorldWidth, scaleWorldWidth / aspect, 1);
  sprite.renderOrder = 25;
  return sprite;
}

function buildGeometryFromPreview(mesh: ScanPreviewMesh): THREE.BufferGeometry {
  const rawVerts = decodeFloat32Base64(mesh.vertices_f32_b64);
  const rawIndices = decodeUint32Base64(mesh.indices_u32_b64);

  // Preview mesh already contains the saved pose. Apply delta rotation for live draft angles.
  // While picking three-point base markers, always use the saved-pose frame so
  // clicked coordinates match backend current-pose coordinates.
  const draft: [number, number, number] = props.pickMode
    ? [0, 0, 0]
    : (props.rotationDeg ?? [0, 0, 0]);
  const saved: [number, number, number] = props.pickMode
    ? [0, 0, 0]
    : (props.savedRotationDeg ?? [0, 0, 0]);
  const m: Matrix3 = computePoseDeltaMatrix(draft, saved);
  const isIdentityDelta =
    Math.abs(m[0] - 1) < 1e-9 &&
    Math.abs(m[4] - 1) < 1e-9 &&
    Math.abs(m[8] - 1) < 1e-9 &&
    Math.abs(m[1]) < 1e-9 &&
    Math.abs(m[2]) < 1e-9 &&
    Math.abs(m[3]) < 1e-9 &&
    Math.abs(m[5]) < 1e-9 &&
    Math.abs(m[6]) < 1e-9 &&
    Math.abs(m[7]) < 1e-9;

  const vCount = rawVerts.length / 3;
  let workingVerts: Float32Array;
  if (isIdentityDelta) {
    workingVerts = rawVerts;
  } else {
    // Rotate around bbox center then recenter XY / base Z=0 (same as sidecar transform).
    let minX = Infinity;
    let minY = Infinity;
    let minZ = Infinity;
    let maxX = -Infinity;
    let maxY = -Infinity;
    let maxZ = -Infinity;
    for (let i = 0; i < vCount; i++) {
      const x = rawVerts[i * 3];
      const y = rawVerts[i * 3 + 1];
      const z = rawVerts[i * 3 + 2];
      if (x < minX) minX = x;
      if (x > maxX) maxX = x;
      if (y < minY) minY = y;
      if (y > maxY) maxY = y;
      if (z < minZ) minZ = z;
      if (z > maxZ) maxZ = z;
    }
    const cx = 0.5 * (minX + maxX);
    const cy = 0.5 * (minY + maxY);
    const cz = 0.5 * (minZ + maxZ);
    const rotated = new Float32Array(rawVerts.length);
    minX = Infinity;
    minY = Infinity;
    minZ = Infinity;
    maxX = -Infinity;
    maxY = -Infinity;
    maxZ = -Infinity;
    for (let i = 0; i < vCount; i++) {
      const x = rawVerts[i * 3] - cx;
      const y = rawVerts[i * 3 + 1] - cy;
      const z = rawVerts[i * 3 + 2] - cz;
      const rx = m[0] * x + m[1] * y + m[2] * z;
      const ry = m[3] * x + m[4] * y + m[5] * z;
      const rz = m[6] * x + m[7] * y + m[8] * z;
      rotated[i * 3] = rx;
      rotated[i * 3 + 1] = ry;
      rotated[i * 3 + 2] = rz;
      if (rx < minX) minX = rx;
      if (rx > maxX) maxX = rx;
      if (ry < minY) minY = ry;
      if (ry > maxY) maxY = ry;
      if (rz < minZ) minZ = rz;
      if (rz > maxZ) maxZ = rz;
    }
    const ox = -(minX + maxX) * 0.5;
    const oy = -(minY + maxY) * 0.5;
    const oz = -minZ;
    workingVerts = new Float32Array(rawVerts.length);
    for (let i = 0; i < vCount; i++) {
      workingVerts[i * 3] = rotated[i * 3] + ox;
      workingVerts[i * 3 + 1] = rotated[i * 3 + 1] + oy;
      workingVerts[i * 3 + 2] = rotated[i * 3 + 2] + oz;
    }
  }

  // PackStudio (X, Y, Z_up) -> Three.js (X, Z_up, Y)
  const threeVerts = new Float32Array(rawVerts.length);
  for (let i = 0; i < vCount; i++) {
    const base = i * 3;
    threeVerts[base] = workingVerts[base];
    threeVerts[base + 1] = workingVerts[base + 2];
    threeVerts[base + 2] = workingVerts[base + 1];
  }

  // Flip triangle winding after swapping Y and Z to keep outward normals
  const threeIndices = new Uint32Array(rawIndices.length);
  for (let i = 0; i < rawIndices.length; i += 3) {
    threeIndices[i] = rawIndices[i];
    threeIndices[i + 1] = rawIndices[i + 2];
    threeIndices[i + 2] = rawIndices[i + 1];
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.BufferAttribute(threeVerts, 3));
  geo.setIndex(new THREE.BufferAttribute(threeIndices, 1));
  geo.computeVertexNormals();
  geo.computeBoundingBox();
  return geo;
}

function rebuildSceneContent(reframeCamera = false): void {
  if (!scene || !contentGroup) return;
  clearSceneContent();
  pickTargets = [];

  const pm = props.previewMesh;
  const bb = props.bboxMm;
  if (!pm || !bb) return;

  const L = Math.max(1, bb.length_x_mm);
  const W = Math.max(1, bb.width_y_mm);
  const H = Math.max(1, bb.height_z_mm);
  const maxDim = Math.max(L, W, H, 10);

  // Reference floor grid (in mm)
  if (showGrid.value) {
    const gridSpan = Math.max(40, Math.ceil((Math.max(L, W) * 1.8) / 20) * 20);
    const gridDivs = Math.max(8, Math.min(30, Math.round(gridSpan / 20)));
    const grid = new THREE.GridHelper(gridSpan, gridDivs, 0xd4cbc0, 0xe8e1d7);
    grid.position.set(0, -0.2, 0);
    contentGroup.add(grid);
  }

  const geo = buildGeometryFromPreview(pm);

  let solidMesh: THREE.Mesh | null = null;
  if (renderMode.value === "solid" || renderMode.value === "solid_wireframe") {
    const solidMat = new THREE.MeshStandardMaterial({
      color: 0x5c7f91,
      roughness: 0.4,
      metalness: 0.08,
      side: THREE.DoubleSide,
      polygonOffset: renderMode.value === "solid_wireframe",
      polygonOffsetFactor: 1,
      polygonOffsetUnits: 1,
    });
    solidMesh = new THREE.Mesh(geo, solidMat);
    contentGroup.add(solidMesh);
  }

  if (renderMode.value === "wireframe" || renderMode.value === "solid_wireframe") {
    const wireGeo = renderMode.value === "wireframe" ? geo : geo.clone();
    const wireMat = new THREE.MeshBasicMaterial({
      color: renderMode.value === "wireframe" ? 0x324a55 : 0x1c1917,
      wireframe: true,
      transparent: renderMode.value === "solid_wireframe",
      opacity: renderMode.value === "solid_wireframe" ? 0.24 : 0.9,
    });
    const wireMesh = new THREE.Mesh(wireGeo, wireMat);
    contentGroup.add(wireMesh);
    if (!solidMesh) pickTargets.push(wireMesh);
  }
  if (solidMesh) pickTargets.push(solidMesh);

  // Repair preview highlight: newly filled hole patches (bright emerald)
  if (props.filledHolesMesh && props.filledHolesMesh.preview_triangle_count > 0) {
    const holeGeo = buildGeometryFromPreview(props.filledHolesMesh);
    const holeMat = new THREE.MeshStandardMaterial({
      color: 0x10b981,
      emissive: 0x047857,
      emissiveIntensity: 0.35,
      roughness: 0.35,
      metalness: 0.05,
      side: THREE.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -2,
    });
    const holeMesh = new THREE.Mesh(holeGeo, holeMat);
    holeMesh.renderOrder = 8;
    contentGroup.add(holeMesh);
  }

  // Repair preview highlight: removed floating fragments (vivid translucent red + wireframe)
  if (props.removedFragmentsMesh && props.removedFragmentsMesh.preview_triangle_count > 0) {
    const fragGeo = buildGeometryFromPreview(props.removedFragmentsMesh);
    const fragMat = new THREE.MeshStandardMaterial({
      color: 0xef4444,
      emissive: 0x991b1b,
      emissiveIntensity: 0.3,
      roughness: 0.45,
      metalness: 0.05,
      transparent: true,
      opacity: 0.72,
      side: THREE.DoubleSide,
      polygonOffset: true,
      polygonOffsetFactor: -1,
      polygonOffsetUnits: -1,
    });
    const fragMesh = new THREE.Mesh(fragGeo, fragMat);
    fragMesh.renderOrder = 9;
    contentGroup.add(fragMesh);

    const fragWireGeo = fragGeo.clone();
    const fragWireMat = new THREE.MeshBasicMaterial({
      color: 0x991b1b,
      wireframe: true,
      transparent: true,
      opacity: 0.55,
    });
    const fragWireMesh = new THREE.Mesh(fragWireGeo, fragWireMat);
    fragWireMesh.renderOrder = 10;
    contentGroup.add(fragWireMesh);
  }

  // Bounding box wireframe + L/W/H mm labels (placed cleanly outside edges)
  if (showBbox.value) {
    const boxGeo = new THREE.BoxGeometry(L, H, W);
    const edgeGeo = new THREE.EdgesGeometry(boxGeo);
    const edgeMat = new THREE.LineBasicMaterial({
      color: 0x5a6a72,
      transparent: true,
      opacity: 0.62,
    });
    const wire = new THREE.LineSegments(edgeGeo, edgeMat);
    wire.position.set(0, H * 0.5, 0);
    contentGroup.add(wire);
    boxGeo.dispose();

    if (!props.pickMode) {
      const lblW = Math.max(34, maxDim * 0.3);
      const pad = Math.max(14, maxDim * 0.14);

      const xLbl = createTextSprite(`长 X ${bb.length_x_mm.toFixed(1)} mm`, lblW);
      xLbl.position.set(0, 3, W * 0.5 + pad);
      contentGroup.add(xLbl);

      const yLbl = createTextSprite(`宽 Y ${bb.width_y_mm.toFixed(1)} mm`, lblW);
      yLbl.position.set(L * 0.5 + pad * 1.15, 3, 0);
      contentGroup.add(yLbl);

      const zLbl = createTextSprite(`高 Z ${bb.height_z_mm.toFixed(1)} mm`, lblW);
      zLbl.position.set(-L * 0.5 - pad * 1.2, H * 0.55, W * 0.5 + pad * 0.4);
      contentGroup.add(zLbl);
    }
  }

  // Three-point picked markers (PackStudio mm -> Three X, Z_up, Y swap)
  const pts = props.pickPoints ?? [];
  if (pts.length > 0) {
    const markerRadius = Math.max(3.2, maxDim * 0.028);
    const colors = [0xf97316, 0x0ea5e9, 0x22c55e];
    const markerVecs: THREE.Vector3[] = [];
    for (let i = 0; i < Math.min(pts.length, 3); i++) {
      const [px, py, pz] = pts[i];
      const vec = new THREE.Vector3(px, pz, py);
      markerVecs.push(vec);
      const sphereGeo = new THREE.SphereGeometry(markerRadius, 16, 12);
      const sphereMat = new THREE.MeshBasicMaterial({
        color: colors[i % colors.length],
        depthTest: false,
        depthWrite: false,
      });
      const marker = new THREE.Mesh(sphereGeo, sphereMat);
      marker.position.copy(vec);
      marker.renderOrder = 30;
      contentGroup.add(marker);
      const num = createTextSprite(String(i + 1), Math.max(18, markerRadius * 3.2));
      num.position.set(vec.x, vec.y + markerRadius * 2.4, vec.z);
      contentGroup.add(num);
    }
    if (markerVecs.length >= 2) {
      const lineGeo = new THREE.BufferGeometry().setFromPoints(markerVecs);
      const lineMat = new THREE.LineBasicMaterial({
        color: 0xf59e0b,
        depthTest: false,
        depthWrite: false,
      });
      const lineObj =
        markerVecs.length >= 3 ? new THREE.LineLoop(lineGeo, lineMat) : new THREE.Line(lineGeo, lineMat);
      lineObj.renderOrder = 29;
      contentGroup.add(lineObj);
    }
  }

  if (reframeCamera) {
    setCameraPreset(props.pickMode ? "bottom" : "iso");
  }
}

function setCameraPreset(preset: "iso" | "top" | "bottom" | "front" | "side"): void {
  if (!camera || !controls) return;
  const bb = props.bboxMm;
  const L = Math.max(10, bb?.length_x_mm ?? 120);
  const W = Math.max(10, bb?.width_y_mm ?? 120);
  const H = Math.max(10, bb?.height_z_mm ?? 180);
  const maxDim = Math.max(L, W, H);
  const target = new THREE.Vector3(0, H * 0.48, 0);

  camera.near = Math.max(0.05, maxDim * 0.002);
  camera.far = Math.max(10000, maxDim * 40);
  camera.updateProjectionMatrix();

  controls.minDistance = Math.max(2, maxDim * 0.2);
  controls.maxDistance = Math.max(4000, maxDim * 12);

  if (preset === "iso") {
    camera.position.set(maxDim * 1.35, maxDim * 1.05, maxDim * 1.45);
  } else if (preset === "top") {
    camera.position.set(0, maxDim * 2.15, 0.5);
  } else if (preset === "front") {
    camera.position.set(0, H * 0.5, maxDim * 1.9);
  } else if (preset === "bottom") {
    // Look up at the base, pulled back so the whole bottom stays inside the frame.
    const aspect = Math.max(0.4, camera.aspect || 1);
    const vFov = (camera.fov * Math.PI) / 180;
    const hFov = 2 * Math.atan(Math.tan(vFov / 2) * aspect);
    const radius = Math.hypot(L, W, H) * 0.55;
    const dist = (radius / Math.sin(Math.min(vFov, hFov) / 2)) * 1.35;
    const dir = new THREE.Vector3(0.35, -1, 0.35).normalize();
    camera.position.copy(target).addScaledVector(dir, dist);
  } else if (preset === "side") {
    camera.position.set(maxDim * 1.9, H * 0.5, 0);
  }

  controls.target.copy(target);
  controls.update();
}

function updateRendererSize(): void {
  if (!hostEl.value || !renderer || !camera) return;
  const width = Math.max(240, hostEl.value.clientWidth);
  const height = Math.max(260, hostEl.value.clientHeight);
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

function detachPickHandlers(): void {
  for (const fn of pickCleanup) fn();
  pickCleanup = [];
  pickDownPos = null;
}

function packPoint(hit: THREE.Vector3): [number, number, number] {
  return [Number(hit.x.toFixed(3)), Number(hit.z.toFixed(3)), Number(hit.y.toFixed(3))];
}

function nearestSurfacePoint(
  ndcX: number,
  ndcY: number
): { point: THREE.Vector3; kind: "direct" | "snap" } | null {
  if (!camera || !renderer || pickTargets.length === 0) return null;
  const raycaster = new THREE.Raycaster();
  raycaster.setFromCamera(new THREE.Vector2(ndcX, ndcY), camera);
  const direct = raycaster.intersectObjects(pickTargets, false);
  if (direct.length > 0) return { point: direct[0].point.clone(), kind: "direct" };

  const rect = renderer.domElement.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  const pxToNdcX = 2 / rect.width;
  const pxToNdcY = 2 / rect.height;
  let bestDist = SNAP_SCREEN_PX;
  let best: THREE.Vector3 | null = null;
  const step = 8;
  for (let dy = -SNAP_SCREEN_PX; dy <= SNAP_SCREEN_PX; dy += step) {
    for (let dx = -SNAP_SCREEN_PX; dx <= SNAP_SCREEN_PX; dx += step) {
      const dist = Math.hypot(dx, dy);
      if (dist === 0 || dist > SNAP_SCREEN_PX || dist >= bestDist) continue;
      raycaster.setFromCamera(
        new THREE.Vector2(ndcX + dx * pxToNdcX, ndcY - dy * pxToNdcY),
        camera
      );
      const hits = raycaster.intersectObjects(pickTargets, false);
      if (hits.length > 0) {
        bestDist = dist;
        best = hits[0].point.clone();
      }
    }
  }
  return best ? { point: best, kind: "snap" } : null;
}

function pointerNdc(ev: PointerEvent): { ndcX: number; ndcY: number } | null {
  if (!renderer) return null;
  const rect = renderer.domElement.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return null;
  return {
    ndcX: ((ev.clientX - rect.left) / rect.width) * 2 - 1,
    ndcY: -((ev.clientY - rect.top) / rect.height) * 2 + 1,
  };
}

function updateHoverMarker(point: THREE.Vector3 | null): void {
  if (!scene) return;
  if (!hoverMarker) {
    hoverMarker = new THREE.Mesh(
      new THREE.SphereGeometry(1, 16, 12),
      new THREE.MeshBasicMaterial({
        color: 0xe4572e,
        transparent: true,
        opacity: 0.85,
        depthTest: false,
      })
    );
    hoverMarker.renderOrder = 45;
    hoverMarker.visible = false;
    scene.add(hoverMarker);
  }
  if (!point || !props.pickMode) {
    hoverMarker.visible = false;
    if (renderer) renderer.domElement.dataset.pickHover = "0";
    return;
  }
  const bb = props.bboxMm;
  const maxDim = Math.max(10, bb?.length_x_mm ?? 120, bb?.width_y_mm ?? 120, bb?.height_z_mm ?? 180);
  const radius = Math.max(2.4, maxDim * 0.02);
  hoverMarker.scale.setScalar(radius);
  hoverMarker.position.copy(point);
  hoverMarker.visible = true;
  if (renderer) renderer.domElement.dataset.pickHover = "1";
}

function performPick(ev: PointerEvent): void {
  if (!camera || !renderer || pickTargets.length === 0) return;
  const ndc = pointerNdc(ev);
  if (!ndc) return;
  const found = nearestSurfacePoint(ndc.ndcX, ndc.ndcY);
  renderer.domElement.dataset.lastPick = found ? found.kind : "miss";
  if (!found) return;
  emit("pick", packPoint(found.point));
}

function attachPickHandlers(dom: HTMLCanvasElement): void {
  detachPickHandlers();
  const onPointerDown = (ev: PointerEvent) => {
    if (!props.pickMode || ev.button !== 0) return;
    pickDownPos = { x: ev.clientX, y: ev.clientY };
    pickDragging = false;
  };
  const onPointerMove = (ev: PointerEvent) => {
    if (!props.pickMode) {
      updateHoverMarker(null);
      return;
    }
    if (pickDownPos) {
      const moved = Math.hypot(ev.clientX - pickDownPos.x, ev.clientY - pickDownPos.y);
      if (moved > PICK_DRAG_PX) pickDragging = true;
    }
    if (pickDragging) {
      updateHoverMarker(null);
      return;
    }
    const ndc = pointerNdc(ev);
    if (!ndc) return;
    const found = nearestSurfacePoint(ndc.ndcX, ndc.ndcY);
    updateHoverMarker(found ? found.point : null);
  };
  const onPointerUp = (ev: PointerEvent) => {
    if (!props.pickMode || ev.button !== 0 || !pickDownPos) return;
    const moved = Math.hypot(ev.clientX - pickDownPos.x, ev.clientY - pickDownPos.y);
    const dragged = pickDragging || moved > PICK_DRAG_PX;
    pickDownPos = null;
    pickDragging = false;
    if (!dragged) performPick(ev);
  };
  dom.addEventListener("pointerdown", onPointerDown);
  dom.addEventListener("pointermove", onPointerMove);
  dom.addEventListener("pointerup", onPointerUp);
  dom.addEventListener("pointerleave", () => updateHoverMarker(null));
  pickCleanup.push(() => {
    dom.removeEventListener("pointerdown", onPointerDown);
    dom.removeEventListener("pointermove", onPointerMove);
    dom.removeEventListener("pointerup", onPointerUp);
  });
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
    const width = Math.max(240, host.clientWidth || 480);
    const height = Math.max(260, host.clientHeight || 300);

    scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf5f0e8);

    camera = new THREE.PerspectiveCamera(42, width / height, 0.5, 20000);
    renderer = new THREE.WebGLRenderer({ antialias: true, alpha: false });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height, false);
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    renderer.domElement.style.display = "block";
    renderer.domElement.setAttribute("data-testid", "scan-3d-canvas");

    host.innerHTML = "";
    host.appendChild(renderer.domElement);

    renderer.domElement.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      webglError.value = "3D 画面暂时中断，请重新加载预览。";
    });

    const ambient = new THREE.AmbientLight(0xfffdf9, 0.88);
    scene.add(ambient);
    const dir1 = new THREE.DirectionalLight(0xffffff, 0.92);
    dir1.position.set(450, 680, 480);
    scene.add(dir1);
    const dir2 = new THREE.DirectionalLight(0xfef3e2, 0.55);
    dir2.position.set(-420, -300, -360);
    scene.add(dir2);

    controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = true;
    attachPickHandlers(renderer.domElement);

    contentGroup = new THREE.Group();
    scene.add(contentGroup);

    rebuildSceneContent(true);
    lastPreviewMesh = props.previewMesh;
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
  detachPickHandlers();
  if (rafId !== null) {
    window.cancelAnimationFrame(rafId);
    rafId = null;
  }
  if (resizeObserver) {
    resizeObserver.disconnect();
    resizeObserver = null;
  }
  if (hoverMarker) {
    scene?.remove(hoverMarker);
    hoverMarker.geometry.dispose();
    disposeMaterial(hoverMarker.material as THREE.Material);
    hoverMarker = null;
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

let lastPreviewMesh: ScanPreviewMesh | null = null;
watch(
  () => [
    props.previewMesh,
    props.bboxMm,
    props.rotationDeg,
    props.savedRotationDeg,
    props.pickMode,
    props.pickPoints,
    props.filledHolesMesh,
    props.removedFragmentsMesh,
  ],
  () => {
    if (!scene || !contentGroup) return;
    const meshChanged = props.previewMesh !== lastPreviewMesh;
    lastPreviewMesh = props.previewMesh;
    // Camera orbit only reframes when a different preview mesh is loaded,
    // not while live draft pose rotation updates the bounding box.
    rebuildSceneContent(meshChanged);
  }
);

watch(
  () => props.pickMode,
  (on) => {
    if (renderer) renderer.domElement.style.cursor = on ? "crosshair" : "";
    if (on) setCameraPreset(props.viewPreset === "bottom" || !props.viewPreset ? "bottom" : props.viewPreset);
    if (!on) updateHoverMarker(null);
  }
);

watch(
  () => props.viewPreset,
  (preset) => {
    if (preset) setCameraPreset(preset);
  }
);

watch(
  () => [renderMode.value, showBbox.value, showGrid.value],
  () => {
    if (scene && contentGroup) {
      rebuildSceneContent(false);
    }
  }
);

onMounted(() => {
  initThreeScene();
});

onBeforeUnmount(() => {
  cleanupThreeScene();
});
</script>

<template>
  <div class="viewer-shell">
    <div class="viewer-toolbar">
      <div class="toolbar-group" role="group" aria-label="显示模式">
        <button
          type="button"
          :class="['tb-btn', { active: renderMode === 'solid' }]"
          @click="renderMode = 'solid'"
        >
          实体
        </button>
        <button
          type="button"
          :class="['tb-btn', { active: renderMode === 'wireframe' }]"
          @click="renderMode = 'wireframe'"
        >
          线框
        </button>
        <button
          type="button"
          :class="['tb-btn', { active: renderMode === 'solid_wireframe' }]"
          @click="renderMode = 'solid_wireframe'"
        >
          实体+线框
        </button>
      </div>

      <div class="toolbar-group" role="group" aria-label="视角预设">
        <span class="tb-group-label">查看视角</span>
        <button type="button" class="tb-btn" @click="setCameraPreset('iso')">等轴</button>
        <button type="button" class="tb-btn" @click="setCameraPreset('top')">俯视</button>
        <button type="button" class="tb-btn" @click="setCameraPreset('bottom')">仰视</button>
        <button type="button" class="tb-btn" @click="setCameraPreset('front')">正视</button>
        <button type="button" class="tb-btn" @click="setCameraPreset('side')">侧视</button>
      </div>

      <div class="toolbar-toggles">
        <label class="toggle-chip">
          <input v-model="showBbox" type="checkbox" />
          <span>包围盒</span>
        </label>
        <label class="toggle-chip">
          <input v-model="showGrid" type="checkbox" />
          <span>网格</span>
        </label>
      </div>
    </div>

    <div class="viewer-stage">
      <div v-if="webglError" class="viewer-fallback">
        <div class="fallback-title">三维渲染回退提示</div>
        <p class="fallback-msg">{{ webglError }}</p>
        <p v-if="bboxMm" class="fallback-dims">
          模型包围盒：{{ bboxMm.length_x_mm.toFixed(1) }} × {{ bboxMm.width_y_mm.toFixed(1) }} ×
          {{ bboxMm.height_z_mm.toFixed(1) }} mm
        </p>
      </div>
      <div
        ref="hostEl"
        class="viewer-canvas-host"
        :class="{ hidden: Boolean(webglError), 'pick-mode': Boolean(pickMode) }"
      ></div>
      <div
        v-if="pickMode && !webglError"
        class="viewer-pick-banner"
        data-testid="scan-pick-hint"
      >
        <span class="pick-banner-dot"></span>
        <strong>点选底面第 {{ Math.min(3, (pickPoints?.length ?? 0) + 1) }}/3 个点</strong>
        <span class="pick-banner-sub">拖动旋转视角，不会误触发选点</span>
      </div>
      <div
        v-if="previewMesh?.decimation_warning && !webglError"
        class="viewer-decimation-banner"
        role="status"
        data-testid="scan-decimation-warning"
      >
        {{ previewMesh.decimation_warning }}
      </div>
      <div v-if="bboxMm && !webglError" class="viewer-hud">
        <span v-if="modelLabel" class="hud-name">{{ modelLabel }}</span>
        <span class="hud-dims">
          {{ bboxMm.length_x_mm.toFixed(1) }} × {{ bboxMm.width_y_mm.toFixed(1) }} ×
          {{ bboxMm.height_z_mm.toFixed(1) }} mm
        </span>
        <span
          v-if="filledHolesMesh || removedFragmentsMesh"
          class="hud-legend"
          data-testid="scan-3d-repair-legend"
        >
          <span v-if="filledHolesMesh" class="legend-item">
            <i class="legend-swatch swatch-hole"></i>补洞面片
          </span>
          <span v-if="removedFragmentsMesh" class="legend-item">
            <i class="legend-swatch swatch-frag"></i>待删碎片
          </span>
        </span>
        <span v-if="!pickMode" class="hud-tip" data-testid="scan-pick-hint">
          左键拖动旋转视角，滚轮缩放。
        </span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.viewer-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  background: var(--bg-surface);
}

.viewer-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
  padding: var(--space-2) var(--space-3);
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border);
}

.toolbar-group {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  height: 32px;
  background: var(--bg-app);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  padding: 2px;
  box-sizing: border-box;
}

.tb-btn {
  appearance: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 26px;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--text-xs);
  font-weight: 500;
  line-height: 1;
  padding: 0 9px;
  border-radius: var(--radius-sm);
  cursor: pointer;
  box-sizing: border-box;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.tb-group-label {
  font-size: var(--text-xs);
  color: var(--text-secondary);
  padding: 0 4px 0 6px;
  align-self: center;
}

.tb-btn:hover {
  color: var(--text-primary);
  background: var(--bg-subtle);
}

.tb-btn.active {
  background: var(--bg-surface);
  color: var(--accent);
  font-weight: 600;
  box-shadow: var(--shadow-xs);
}

.toolbar-toggles {
  display: inline-flex;
  align-items: center;
  gap: var(--space-2);
}

.toggle-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--text-xs);
  color: var(--text-secondary);
  cursor: pointer;
}

.viewer-stage {
  position: relative;
  width: 100%;
  flex: 1 1 auto;
  min-height: 280px;
  background: #f5f0e8;
}

.viewer-pick-banner {
  position: absolute;
  top: 12px;
  left: 50%;
  transform: translateX(-50%);
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  border-radius: var(--radius-pill);
  background: rgba(28, 25, 23, 0.9);
  color: #fffdf9;
  font-size: var(--text-sm);
  box-shadow: var(--shadow-md);
  pointer-events: none;
  z-index: 4;
  white-space: nowrap;
}

.pick-banner-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent-bright);
  box-shadow: 0 0 0 3px rgba(228, 87, 46, 0.35);
}

.pick-banner-sub {
  color: var(--canvas-text-muted);
  font-size: var(--text-xs);
}

.viewer-canvas-host {
  width: 100%;
  height: 100%;
}

.viewer-canvas-host.hidden {
  display: none;
}

.viewer-canvas-host.pick-mode,
.viewer-canvas-host.pick-mode canvas {
  cursor: crosshair;
}

.viewer-canvas-host.pick-mode {
  cursor: crosshair;
}

.viewer-fallback {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 20px;
  text-align: center;
  color: var(--text-secondary);
}

.fallback-title {
  font-weight: 600;
  color: var(--text-primary);
  margin-bottom: 6px;
}

.fallback-msg {
  margin: 0 0 8px;
  font-size: var(--text-sm);
  max-width: 380px;
}

.fallback-dims {
  margin: 0;
  font-size: var(--text-base);
  font-weight: 600;
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}

.viewer-decimation-banner {
  position: absolute;
  top: 8px;
  left: 8px;
  right: 8px;
  z-index: 4;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-xs);
  line-height: 1.45;
  pointer-events: none;
}

.viewer-hud {
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 8px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--overlay-light);
  border: 1px solid var(--border);
  font-size: var(--text-xs);
  color: var(--text-primary);
  pointer-events: none;
}

.hud-name {
  font-weight: 600;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.hud-dims {
  font-weight: 600;
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}

.hud-tip {
  color: var(--text-secondary);
}

.hud-legend {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  font-weight: 500;
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.legend-swatch {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 2px;
}

.swatch-hole {
  background: #10b981;
}

.swatch-frag {
  background: #ef4444;
}
</style>
