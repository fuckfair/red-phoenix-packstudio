<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { ScanModelBboxMm, ScanPreviewMesh } from "../lib/scanTauri";

type RenderMode = "solid" | "wireframe" | "solid_wireframe";

const props = defineProps<{
  previewMesh: ScanPreviewMesh | null;
  bboxMm: ScanModelBboxMm | null;
  modelLabel?: string;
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

  // PackStudio (X, Y, Z_up) -> Three.js (X, Z_up, Y)
  const vCount = rawVerts.length / 3;
  const threeVerts = new Float32Array(rawVerts.length);
  for (let i = 0; i < vCount; i++) {
    const base = i * 3;
    threeVerts[base] = rawVerts[base];
    threeVerts[base + 1] = rawVerts[base + 2];
    threeVerts[base + 2] = rawVerts[base + 1];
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
    const grid = new THREE.GridHelper(gridSpan, gridDivs, 0xcbd5e1, 0xe2e8f0);
    grid.position.set(0, -0.2, 0);
    contentGroup.add(grid);
  }

  const geo = buildGeometryFromPreview(pm);

  if (renderMode.value === "solid" || renderMode.value === "solid_wireframe") {
    const solidMat = new THREE.MeshStandardMaterial({
      color: 0x3b82f6,
      roughness: 0.45,
      metalness: 0.08,
      side: THREE.DoubleSide,
      polygonOffset: renderMode.value === "solid_wireframe",
      polygonOffsetFactor: 1,
      polygonOffsetUnits: 1,
    });
    const solidMesh = new THREE.Mesh(geo, solidMat);
    contentGroup.add(solidMesh);
  }

  if (renderMode.value === "wireframe" || renderMode.value === "solid_wireframe") {
    const wireGeo = renderMode.value === "wireframe" ? geo : geo.clone();
    const wireMat = new THREE.MeshBasicMaterial({
      color: renderMode.value === "wireframe" ? 0x1d4ed8 : 0x0f172a,
      wireframe: true,
      transparent: renderMode.value === "solid_wireframe",
      opacity: renderMode.value === "solid_wireframe" ? 0.28 : 0.92,
    });
    const wireMesh = new THREE.Mesh(wireGeo, wireMat);
    contentGroup.add(wireMesh);
  }

  // Bounding box wireframe + L/W/H mm labels (centered in XY, base at Z=0 matching preview mesh)
  if (showBbox.value) {
    const boxGeo = new THREE.BoxGeometry(L, H, W);
    const edgeGeo = new THREE.EdgesGeometry(boxGeo);
    const edgeMat = new THREE.LineBasicMaterial({
      color: 0x334155,
      transparent: true,
      opacity: 0.72,
    });
    const wire = new THREE.LineSegments(edgeGeo, edgeMat);
    wire.position.set(0, H * 0.5, 0);
    contentGroup.add(wire);
    boxGeo.dispose();

    const lblW = Math.max(36, maxDim * 0.34);
    const pad = Math.max(10, maxDim * 0.09);

    const xLbl = createTextSprite(`长 X = ${bb.length_x_mm.toFixed(1)} mm`, lblW);
    xLbl.position.set(0, 2, W * 0.5 + pad);
    contentGroup.add(xLbl);

    const yLbl = createTextSprite(`宽 Y = ${bb.width_y_mm.toFixed(1)} mm`, lblW);
    yLbl.position.set(-L * 0.5 - pad * 1.2, 2, 0);
    contentGroup.add(yLbl);

    const zLbl = createTextSprite(`高 Z = ${bb.height_z_mm.toFixed(1)} mm`, lblW);
    zLbl.position.set(-L * 0.5 - pad * 1.2, H * 0.5, -W * 0.5);
    contentGroup.add(zLbl);
  }

  if (reframeCamera) {
    setCameraPreset("iso");
  }
}

function setCameraPreset(preset: "iso" | "top" | "front" | "side"): void {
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
    scene.background = new THREE.Color(0xf8fafc);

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

    const ambient = new THREE.AmbientLight(0xffffff, 0.72);
    scene.add(ambient);
    const dir1 = new THREE.DirectionalLight(0xffffff, 0.8);
    dir1.position.set(450, 680, 480);
    scene.add(dir1);
    const dir2 = new THREE.DirectionalLight(0xdbeafe, 0.45);
    dir2.position.set(-420, 300, -360);
    scene.add(dir2);

    controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = true;

    contentGroup = new THREE.Group();
    scene.add(contentGroup);

    rebuildSceneContent(true);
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
  () => [props.previewMesh, props.bboxMm],
  () => {
    if (scene && contentGroup) {
      rebuildSceneContent(true);
    }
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
        <button type="button" class="tb-btn" @click="setCameraPreset('iso')">等轴</button>
        <button type="button" class="tb-btn" @click="setCameraPreset('top')">俯视</button>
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
      <div ref="hostEl" class="viewer-canvas-host" :class="{ hidden: Boolean(webglError) }"></div>
      <div v-if="bboxMm && !webglError" class="viewer-hud">
        <span v-if="modelLabel" class="hud-name">{{ modelLabel }}</span>
        <span class="hud-dims">
          {{ bboxMm.length_x_mm.toFixed(1) }} × {{ bboxMm.width_y_mm.toFixed(1) }} ×
          {{ bboxMm.height_z_mm.toFixed(1) }} mm
        </span>
        <span class="hud-tip">左键旋转 · 滚轮缩放 · 右键平移</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.viewer-shell {
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  background: var(--bg-surface);
}

.viewer-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 6px 8px;
  background: var(--bg-subtle);
  border-bottom: 1px solid var(--border);
}

.toolbar-group {
  display: inline-flex;
  gap: 2px;
  background: var(--bg-surface);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 2px;
}

.tb-btn {
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
  padding: 3px 8px;
  border-radius: 5px;
  cursor: pointer;
}

.tb-btn:hover {
  color: var(--text-primary);
  background: var(--bg-subtle);
}

.tb-btn.active {
  background: var(--accent);
  color: var(--text-on-accent);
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
  height: 300px;
  background: var(--bg-app);
}

.viewer-canvas-host {
  width: 100%;
  height: 100%;
}

.viewer-canvas-host.hidden {
  display: none;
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
</style>
