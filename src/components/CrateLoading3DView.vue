<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import type { PlacedCrateUnit, SolvedCratePlan } from "../lib/tauri";

export interface UnitPaletteColor {
  fill: string;
  stroke: string;
  text: string;
}

const props = defineProps<{
  cratePlan: SolvedCratePlan;
  activeLayerIndex: number;
  selectedUnitUid: string | null;
  unitColors: Record<string, UnitPaletteColor>;
}>();

const emit = defineEmits<{
  (e: "select-unit", unit: PlacedCrateUnit | null): void;
  (e: "webgl-unavailable", reason: string): void;
}>();

const hostEl = ref<HTMLDivElement | null>(null);
const isolateActiveLayer = ref<boolean>(false);
const showLabels = ref<boolean>(true);
const showCog = ref<boolean>(true);
const webglError = ref<string | null>(null);

const activeLayerSummary = computed(() => {
  return (
    props.cratePlan.layers.find((l) => l.layer_index === props.activeLayerIndex) ??
    props.cratePlan.layers[0] ??
    null
  );
});

const visiblePlacements = computed<PlacedCrateUnit[]>(() => {
  if (!isolateActiveLayer.value) return props.cratePlan.placements;
  return props.cratePlan.placements.filter((p) => p.layer_index === props.activeLayerIndex);
});

// Three.js lifecycle handles (kept non-reactive for performance & clean disposal)
let renderer: THREE.WebGLRenderer | null = null;
let scene: THREE.Scene | null = null;
let camera: THREE.PerspectiveCamera | null = null;
let controls: OrbitControls | null = null;
let contentGroup: THREE.Group | null = null;
let resizeObserver: ResizeObserver | null = null;
let rafId: number | null = null;
let pointerDownPos: { x: number; y: number } | null = null;

const pickableMeshes: THREE.Mesh[] = [];
const meshToUnit = new Map<THREE.Object3D, PlacedCrateUnit>();
const raycaster = new THREE.Raycaster();
const pointerNdc = new THREE.Vector2();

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
      return { ok: false, reason: "当前设备暂不支持三维画面渲染，无法显示三维视图" };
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

function createTextSprite(
  lines: string[],
  opts: {
    bgColor: string;
    borderColor: string;
    textColor: string;
    scaleWorldWidth: number;
    fontSizePx?: number;
  }
): THREE.Sprite {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d");
  const fontSize = opts.fontSizePx ?? 34;
  const lineHeight = Math.round(fontSize * 1.28);
  const padX = 20;
  const padY = 12;

  if (ctx) {
    ctx.font = `700 ${fontSize}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`;
    const maxLineW = Math.max(
      120,
      ...lines.map((line) => Math.ceil(ctx.measureText(line).width))
    );
    canvas.width = Math.min(1024, maxLineW + padX * 2);
    canvas.height = lines.length * lineHeight + padY * 2;

    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Rounded background pill
    const r = 12;
    const w = canvas.width;
    const h = canvas.height;
    ctx.beginPath();
    ctx.moveTo(r, 0);
    ctx.lineTo(w - r, 0);
    ctx.quadraticCurveTo(w, 0, w, r);
    ctx.lineTo(w, h - r);
    ctx.quadraticCurveTo(w, h, w - r, h);
    ctx.lineTo(r, h);
    ctx.quadraticCurveTo(0, h, 0, h - r);
    ctx.lineTo(0, r);
    ctx.quadraticCurveTo(0, 0, r, 0);
    ctx.closePath();
    ctx.fillStyle = opts.bgColor;
    ctx.fill();
    ctx.lineWidth = 4;
    ctx.strokeStyle = opts.borderColor;
    ctx.stroke();

    ctx.fillStyle = opts.textColor;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    lines.forEach((line, idx) => {
      ctx.font =
        idx === 0
          ? `700 ${fontSize}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`
          : `600 ${Math.round(fontSize * 0.78)}px -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif`;
      ctx.fillText(line, w / 2, padY + lineHeight * (idx + 0.5));
    });
  }

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearFilter;
  texture.needsUpdate = true;

  const material = new THREE.SpriteMaterial({
    map: texture,
    transparent: true,
    depthTest: false,
    depthWrite: false,
  });
  const sprite = new THREE.Sprite(material);
  const aspect = canvas.height > 0 ? canvas.width / canvas.height : 2.5;
  sprite.scale.set(opts.scaleWorldWidth, opts.scaleWorldWidth / aspect, 1);
  sprite.renderOrder = 20;
  return sprite;
}

function getUnitPalette(uid: string): UnitPaletteColor {
  return (
    props.unitColors[uid] ?? {
      fill: "rgba(37, 99, 235, 0.25)",
      stroke: "#1d4ed8",
      text: "#1e3a8a",
    }
  );
}

function rebuildSceneContent(): void {
  if (!scene || !contentGroup) return;

  // Clear previous geometries & materials
  while (contentGroup.children.length > 0) {
    const child = contentGroup.children[0];
    contentGroup.remove(child);
    disposeObject3D(child);
  }
  pickableMeshes.length = 0;
  meshToUnit.clear();

  const plan = props.cratePlan;
  const L = Math.max(100, plan.inner_length_mm);
  const W = Math.max(100, plan.inner_width_mm);
  const H = Math.max(100, plan.inner_height_mm);
  const maxDim = Math.max(L, W, H);

  // Subtle floor grid beneath crate
  const gridSpan = Math.ceil(Math.max(L, W) * 1.45 / 100) * 100;
  const gridDivs = Math.max(8, Math.min(28, Math.round(gridSpan / 100)));
  const grid = new THREE.GridHelper(gridSpan, gridDivs, 0xcbd5e1, 0xe2e8f0);
  grid.position.set(0, -1, 0);
  contentGroup.add(grid);

  // Semi-transparent outer crate shell + crisp wireframe
  const crateGeo = new THREE.BoxGeometry(L, H, W);
  const crateFaceMat = new THREE.MeshPhysicalMaterial({
    color: 0x94a3b8,
    transparent: true,
    opacity: 0.08,
    roughness: 0.6,
    metalness: 0.05,
    depthWrite: false,
    side: THREE.DoubleSide,
  });
  const crateShell = new THREE.Mesh(crateGeo, crateFaceMat);
  crateShell.position.set(0, H / 2, 0);
  crateShell.renderOrder = 1;
  contentGroup.add(crateShell);

  const crateEdgesGeo = new THREE.EdgesGeometry(crateGeo);
  const crateEdgesMat = new THREE.LineBasicMaterial({
    color: 0x1e293b,
    transparent: true,
    opacity: 0.85,
  });
  const crateWireframe = new THREE.LineSegments(crateEdgesGeo, crateEdgesMat);
  crateWireframe.position.set(0, H / 2, 0);
  contentGroup.add(crateWireframe);

  // Crate floor plate for depth grounding
  const floorGeo = new THREE.PlaneGeometry(L, W);
  const floorMat = new THREE.MeshBasicMaterial({
    color: 0xf8fafc,
    transparent: true,
    opacity: 0.78,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const floorMesh = new THREE.Mesh(floorGeo, floorMat);
  floorMesh.rotation.x = -Math.PI / 2;
  floorMesh.position.set(0, 0.5, 0);
  contentGroup.add(floorMesh);

  // Active layer height reference plane when isolating a layer
  const activeLayer = activeLayerSummary.value;
  if (isolateActiveLayer.value && activeLayer) {
    const planeGeo = new THREE.PlaneGeometry(L, W);
    const planeMat = new THREE.MeshBasicMaterial({
      color: 0x3b82f6,
      transparent: true,
      opacity: 0.09,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    const plane = new THREE.Mesh(planeGeo, planeMat);
    plane.rotation.x = -Math.PI / 2;
    plane.position.set(0, activeLayer.z_start_mm + 0.8, 0);
    contentGroup.add(plane);
  }

  // Axis & dimension callouts along crate outer edges (all in mm)
  const labelScale = Math.max(180, maxDim * 0.24);
  const xDimSprite = createTextSprite([`内长 X = ${L} mm`], {
    bgColor: "rgba(255, 255, 255, 0.9)",
    borderColor: "#64748b",
    textColor: "#1e293b",
    scaleWorldWidth: labelScale,
    fontSizePx: 26,
  });
  xDimSprite.position.set(0, 12, W / 2 + Math.max(70, maxDim * 0.08));
  contentGroup.add(xDimSprite);

  const yDimSprite = createTextSprite([`内宽 Y = ${W} mm`], {
    bgColor: "rgba(255, 255, 255, 0.9)",
    borderColor: "#64748b",
    textColor: "#1e293b",
    scaleWorldWidth: labelScale,
    fontSizePx: 26,
  });
  yDimSprite.position.set(-L / 2 - Math.max(85, maxDim * 0.1), 12, 0);
  contentGroup.add(yDimSprite);

  const zDimSprite = createTextSprite([`内高 Z = ${H} mm`], {
    bgColor: "rgba(255, 255, 255, 0.9)",
    borderColor: "#64748b",
    textColor: "#1e293b",
    scaleWorldWidth: labelScale,
    fontSizePx: 26,
  });
  zDimSprite.position.set(-L / 2 - Math.max(70, maxDim * 0.08), H / 2, -W / 2);
  contentGroup.add(zDimSprite);

  // Render placed units from the exact same data source as 2D SVG
  for (const unit of plan.placements) {
    const isCurrentLayer = unit.layer_index === props.activeLayerIndex;
    if (isolateActiveLayer.value && !isCurrentLayer) {
      continue;
    }

    const palette = getUnitPalette(unit.item_uid);
    const isSelected = props.selectedUnitUid === unit.item_uid;

    const dx = Math.max(10, unit.placed_length_mm);
    const dy = Math.max(10, unit.placed_width_mm);
    const dz = Math.max(10, unit.placed_height_mm);

    // Coordinate mapping: PackStudio (X=length, Y=width, Z=height) -> Three.js (X, Z, Y)
    const cx = unit.x_mm + dx / 2 - L / 2;
    const cy = unit.z_mm + dz / 2;
    const cz = unit.y_mm + dy / 2 - W / 2;

    const baseColor = new THREE.Color(palette.stroke);
    const boxGeo = new THREE.BoxGeometry(dx, dz, dy);
    const boxMat = new THREE.MeshStandardMaterial({
      color: baseColor,
      transparent: true,
      opacity: isSelected ? 0.88 : isCurrentLayer ? 0.72 : 0.42,
      roughness: 0.42,
      metalness: 0.08,
      emissive: isSelected ? new THREE.Color(0xb83b2a) : new THREE.Color(0x000000),
      emissiveIntensity: isSelected ? 0.28 : 0,
    });
    const boxMesh = new THREE.Mesh(boxGeo, boxMat);
    boxMesh.position.set(cx, cy, cz);
    boxMesh.renderOrder = isSelected ? 6 : 4;
    contentGroup.add(boxMesh);

    pickableMeshes.push(boxMesh);
    meshToUnit.set(boxMesh, unit);

    // Crisp edges around each unit box
    const edgeGeo = new THREE.EdgesGeometry(boxGeo);
    const edgeMat = new THREE.LineBasicMaterial({
      color: isSelected ? 0xb83b2a : baseColor.clone().multiplyScalar(0.55),
      transparent: true,
      opacity: isSelected ? 1.0 : isCurrentLayer ? 0.95 : 0.65,
    });
    const edgeLines = new THREE.LineSegments(edgeGeo, edgeMat);
    edgeLines.position.set(cx, cy, cz);
    edgeLines.renderOrder = 7;
    contentGroup.add(edgeLines);

    // Task code sprite floating centered on/above each box
    if (showLabels.value) {
      const codeText = unit.task_code || unit.item_uid;
      const badgeFlags: string[] = [];
      if (unit.orientation_rule === "no_invert") badgeFlags.push("禁倒置");
      if (!unit.stackable) badgeFlags.push("禁堆叠");
      const lines =
        badgeFlags.length > 0
          ? [codeText, `${unit.layer_code} · ${badgeFlags.join("/")}`]
          : [codeText, `${unit.layer_code} · ${unit.weight_kg.toFixed(1)}kg`];

      const spriteW = Math.max(150, Math.min(dx * 0.95, maxDim * 0.25));
      const labelSprite = createTextSprite(lines, {
        bgColor: isSelected ? "rgba(184, 59, 42, 0.94)" : "rgba(255, 255, 255, 0.92)",
        borderColor: isSelected ? "#7f1d1d" : palette.stroke,
        textColor: isSelected ? "#ffffff" : palette.text,
        scaleWorldWidth: spriteW,
        fontSizePx: 28,
      });
      labelSprite.position.set(cx, cy + dz / 2 + Math.max(24, dz * 0.14), cz);
      contentGroup.add(labelSprite);
    }
  }

  // Center of Gravity (CoG) 3D marker + geometric center reference
  if (showCog.value && plan.center_of_gravity) {
    const cog = plan.center_of_gravity;
    const cogX = cog.cog_x_mm - L / 2;
    const cogY = cog.cog_z_mm;
    const cogZ = cog.cog_y_mm - W / 2;

    const cogRadius = Math.max(16, maxDim * 0.018);
    const cogSphereGeo = new THREE.SphereGeometry(cogRadius, 20, 16);
    const cogSphereMat = new THREE.MeshBasicMaterial({
      color: 0xdc2626,
      depthTest: false,
    });
    const cogSphere = new THREE.Mesh(cogSphereGeo, cogSphereMat);
    cogSphere.position.set(cogX, cogY, cogZ);
    cogSphere.renderOrder = 15;
    contentGroup.add(cogSphere);

    // 3D crosshair lines at CoG
    const arm = Math.max(46, maxDim * 0.055);
    const crossPoints = [
      new THREE.Vector3(cogX - arm, cogY, cogZ),
      new THREE.Vector3(cogX + arm, cogY, cogZ),
      new THREE.Vector3(cogX, cogY - arm, cogZ),
      new THREE.Vector3(cogX, cogY + arm, cogZ),
      new THREE.Vector3(cogX, cogY, cogZ - arm),
      new THREE.Vector3(cogX, cogY, cogZ + arm),
    ];
    const crossGeo = new THREE.BufferGeometry().setFromPoints(crossPoints);
    const crossMat = new THREE.LineBasicMaterial({
      color: 0xdc2626,
      depthTest: false,
    });
    const crossLines = new THREE.LineSegments(crossGeo, crossMat);
    crossLines.renderOrder = 15;
    contentGroup.add(crossLines);

    // Vertical plumb line down to crate floor (Z=0)
    const plumbGeo = new THREE.BufferGeometry().setFromPoints([
      new THREE.Vector3(cogX, 0, cogZ),
      new THREE.Vector3(cogX, cogY, cogZ),
    ]);
    const plumbMat = new THREE.LineDashedMaterial({
      color: 0xdc2626,
      dashSize: 18,
      gapSize: 12,
      depthTest: false,
    });
    const plumbLine = new THREE.Line(plumbGeo, plumbMat);
    plumbLine.computeLineDistances();
    plumbLine.renderOrder = 14;
    contentGroup.add(plumbLine);

    // Floor projection ring for CoG
    const ringGeo = new THREE.RingGeometry(cogRadius * 0.8, cogRadius * 1.4, 24);
    const ringMat = new THREE.MeshBasicMaterial({
      color: 0xdc2626,
      side: THREE.DoubleSide,
      transparent: true,
      opacity: 0.85,
      depthTest: false,
    });
    const ringMesh = new THREE.Mesh(ringGeo, ringMat);
    ringMesh.rotation.x = -Math.PI / 2;
    ringMesh.position.set(cogX, 1.5, cogZ);
    ringMesh.renderOrder = 14;
    contentGroup.add(ringMesh);

    const cogSprite = createTextSprite(
      [`重心 CoG (${Math.round(cog.cog_x_mm)}, ${Math.round(cog.cog_y_mm)}, ${Math.round(cog.cog_z_mm)}) mm`],
      {
        bgColor: "rgba(254, 242, 242, 0.94)",
        borderColor: "#dc2626",
        textColor: "#991b1b",
        scaleWorldWidth: Math.max(250, maxDim * 0.3),
        fontSizePx: 24,
      }
    );
    cogSprite.position.set(cogX, cogY + arm + 28, cogZ);
    contentGroup.add(cogSprite);
  }
}

function setCameraPreset(preset: "iso" | "top" | "front" | "side"): void {
  if (!camera || !controls) return;
  const plan = props.cratePlan;
  const L = Math.max(100, plan.inner_length_mm);
  const W = Math.max(100, plan.inner_width_mm);
  const H = Math.max(100, plan.inner_height_mm);
  const maxDim = Math.max(L, W, H);
  const target = new THREE.Vector3(0, H * 0.45, 0);

  if (preset === "iso") {
    camera.position.set(maxDim * 1.15, maxDim * 0.95, maxDim * 1.25);
  } else if (preset === "top") {
    camera.position.set(0, maxDim * 1.95, 1);
  } else if (preset === "front") {
    camera.position.set(0, H * 0.55, maxDim * 1.65);
  } else if (preset === "side") {
    camera.position.set(maxDim * 1.65, H * 0.55, 0);
  }

  controls.target.copy(target);
  controls.update();
}

function handlePointerDown(ev: PointerEvent): void {
  pointerDownPos = { x: ev.clientX, y: ev.clientY };
}

function handlePointerUp(ev: PointerEvent): void {
  if (!pointerDownPos || !renderer || !camera) return;
  const dist = Math.hypot(ev.clientX - pointerDownPos.x, ev.clientY - pointerDownPos.y);
  pointerDownPos = null;
  // Only treat short pointer release as click (avoid interfering with orbit drag)
  if (dist > 6) return;

  const rect = renderer.domElement.getBoundingClientRect();
  if (rect.width <= 0 || rect.height <= 0) return;

  pointerNdc.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1;
  pointerNdc.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(pointerNdc, camera);

  const hits = raycaster.intersectObjects(pickableMeshes, false);
  if (hits.length > 0) {
    const unit = meshToUnit.get(hits[0].object);
    if (unit) {
      emit("select-unit", unit);
    }
  }
}

function updateRendererSize(): void {
  if (!hostEl.value || !renderer || !camera) return;
  const width = Math.max(320, hostEl.value.clientWidth);
  const height = Math.max(340, hostEl.value.clientHeight);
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

  const webglCheck = detectWebGLAvailability();
  if (!webglCheck.ok) {
    webglError.value = webglCheck.reason;
    emit("webgl-unavailable", webglCheck.reason);
    return;
  }

  try {
    const width = Math.max(320, host.clientWidth || 720);
    const height = Math.max(340, host.clientHeight || 420);

    scene = new THREE.Scene();
    scene.background = new THREE.Color(0xf8fafc);

    camera = new THREE.PerspectiveCamera(42, width / height, 10, 40000);

    renderer = new THREE.WebGLRenderer({
      antialias: true,
      alpha: false,
      powerPreference: "default",
    });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(width, height, false);
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    renderer.domElement.style.display = "block";
    renderer.domElement.setAttribute("data-testid", "crate-3d-canvas");

    host.innerHTML = "";
    host.appendChild(renderer.domElement);

    renderer.domElement.addEventListener("pointerdown", handlePointerDown);
    renderer.domElement.addEventListener("pointerup", handlePointerUp);
    renderer.domElement.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      webglError.value = "三维画面渲染中断，已切换回二维俯视图";
      emit("webgl-unavailable", webglError.value);
    });

    // Balanced studio lighting for clear box face differentiation
    const ambient = new THREE.AmbientLight(0xffffff, 0.78);
    scene.add(ambient);
    const dirLight1 = new THREE.DirectionalLight(0xffffff, 0.65);
    dirLight1.position.set(1600, 2600, 1400);
    scene.add(dirLight1);
    const dirLight2 = new THREE.DirectionalLight(0xe2e8f0, 0.35);
    dirLight2.position.set(-1400, 1200, -1600);
    scene.add(dirLight2);

    controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.enablePan = true;
    controls.minDistance = 260;
    controls.maxDistance = 12000;
    controls.maxPolarAngle = Math.PI * 0.495;

    contentGroup = new THREE.Group();
    scene.add(contentGroup);

    rebuildSceneContent();
    setCameraPreset("iso");
    startRenderLoop();

    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => {
        updateRendererSize();
      });
      resizeObserver.observe(host);
    }
  } catch (err) {
    const msg = err instanceof Error ? err.message : "初始化三维渲染器失败";
    webglError.value = msg;
    cleanupThreeScene();
    emit("webgl-unavailable", msg);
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
  if (renderer) {
    renderer.domElement.removeEventListener("pointerdown", handlePointerDown);
    renderer.domElement.removeEventListener("pointerup", handlePointerUp);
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
  pickableMeshes.length = 0;
  meshToUnit.clear();
}

watch(
  () => [
    props.cratePlan,
    props.activeLayerIndex,
    props.selectedUnitUid,
    isolateActiveLayer.value,
    showLabels.value,
    showCog.value,
  ],
  () => {
    if (scene && contentGroup) {
      rebuildSceneContent();
    }
  },
  { deep: false }
);

watch(
  () => props.cratePlan.crate_code,
  () => {
    if (camera && controls) {
      setCameraPreset("iso");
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
  <div class="crate-3d-shell" data-testid="crate-3d-view">
    <div class="crate-3d-toolbar">
      <div class="toolbar-group">
        <button type="button" class="mini-btn" @click="setCameraPreset('iso')">等轴测</button>
        <button type="button" class="mini-btn" @click="setCameraPreset('top')">俯视</button>
        <button type="button" class="mini-btn" @click="setCameraPreset('front')">正视</button>
        <button type="button" class="mini-btn" @click="setCameraPreset('side')">侧视</button>
      </div>

      <div class="toolbar-group">
        <label class="toggle-chip" :class="{ active: isolateActiveLayer }">
          <input
            v-model="isolateActiveLayer"
            type="checkbox"
            data-testid="crate-3d-isolate-layer"
          />
          <span>
            按层隔离显示（仅第 {{ activeLayerIndex }} 层
            <template v-if="activeLayerSummary">
              · {{ activeLayerSummary.layer_code }}
            </template>）
          </span>
        </label>
        <label class="toggle-chip" :class="{ active: showLabels }">
          <input v-model="showLabels" type="checkbox" />
          <span>编号标签</span>
        </label>
        <label class="toggle-chip" :class="{ active: showCog }">
          <input v-model="showCog" type="checkbox" />
          <span>重心标记</span>
        </label>
      </div>
    </div>

    <div v-if="webglError" class="webgl-fallback-box">
      <strong>三维视图不可用：</strong>{{ webglError }}
    </div>

    <div v-else ref="hostEl" class="crate-3d-canvas-host" />

    <div class="crate-3d-footer">
      <span>
        操作提示：左键拖动旋转 · 滚轮缩放 · 右键平移 · 单击箱体查看详情（只读展示，不修改摆放坐标）
      </span>
      <span class="footer-count">
        当前显示 {{ visiblePlacements.length }} / {{ cratePlan.placements.length }} 件 ·
        重心 ({{ cratePlan.center_of_gravity.cog_x_mm }}, {{ cratePlan.center_of_gravity.cog_y_mm }}, {{ cratePlan.center_of_gravity.cog_z_mm }}) mm
      </span>
    </div>
  </div>
</template>

<style scoped>
.crate-3d-shell {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.crate-3d-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.toolbar-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mini-btn {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--bg-surface);
  color: var(--text-primary);
  border-radius: var(--radius-sm);
  min-height: 30px;
  padding: 5px 11px;
  font-size: var(--text-xs);
  font-weight: 500;
  cursor: pointer;
  transition: background 0.14s ease, border-color 0.14s ease;
}

.mini-btn:hover {
  background: var(--bg-subtle);
  border-color: var(--border-strong);
}

.toggle-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 4px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg-surface);
  font-size: var(--text-xs);
  color: var(--text-primary);
  cursor: pointer;
  user-select: none;
}

.toggle-chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.toggle-chip input {
  margin: 0;
  accent-color: var(--accent);
}

.crate-3d-canvas-host {
  width: 100%;
  height: 430px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--bg-app);
  position: relative;
}

.webgl-fallback-box {
  padding: 14px 16px;
  border-radius: var(--radius-md);
  background: var(--warn-soft);
  border: 1px solid var(--warn-border);
  color: var(--warn-strong);
  font-size: var(--text-sm);
}

.crate-3d-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: var(--text-xs);
  color: var(--text-secondary);
}

.footer-count {
  font-variant-numeric: tabular-nums;
  font-weight: 500;
}
</style>
