import type {
  BoardPreset,
  BoxTypeCode,
  ForegroundMode,
  LabelOrientation,
  PackagingLevel,
} from "./tauri";

export type ArtifactPresetKey =
  | "flat_painting"
  | "low_porcelain"
  | "vase"
  | "bronze_large"
  | "irregular_ornament";

export type WizardViewKey = "top" | "front" | "side";

export interface ArtifactTypePreset {
  key: ArtifactPresetKey;
  label: string;
  artifactType: string;
  tagline: string;
  requiredViews: WizardViewKey[];
  recommendedViews: WizardViewKey[];
  viewGuidance: string;
  photoTips: Record<WizardViewKey, string>;
  materialPreferredName: string;
  equipmentPreferredName: string;
  sheetThicknessMm: number;
  thicknessComboLabel: string;
  defaultArtifactHeightMm: number;
  defaultWeightG: number;
  offsetMm: number;
  toleranceMm: number;
  boardPreset: BoardPreset;
  markerCenterDxMm: number;
  markerCenterDyMm: number;
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  boxType: BoxTypeCode;
  sideBufferMm: number;
  verticalBufferMm: number;
  wallThicknessMm: number;
  lidHeightRatio: number;
  orientation: LabelOrientation;
  fragile: boolean;
  packagingLevel: PackagingLevel;
  demoCaseCode: string;
}

export const ARTIFACT_TYPE_PRESETS: ArtifactTypePreset[] = [
  {
    key: "flat_painting",
    label: "平面书画",
    artifactType: "平面书画",
    tagline: "画轴、册页、镜片、碑拓等薄平器物",
    requiredViews: ["top"],
    recommendedViews: ["top"],
    viewGuidance: "只需拍/导入 1 张垂直俯视图即可；正面与侧面图可选（平面器物默认等截面单层内衬）。",
    photoTips: {
      top: "相机垂直向下正拍画心/画框全貌，四角留出标定板或钢尺。",
      front: "可选：如需核对画框厚度可水平补拍正面照。",
      side: "可选：如需近似 3D 预览可补拍侧面照。",
    },
    materialPreferredName: "无酸 EPE 珍珠棉",
    equipmentPreferredName: "振动刀-默认",
    sheetThicknessMm: 10,
    thicknessComboLabel: "10 mm 单层薄垫",
    defaultArtifactHeightMm: 10,
    defaultWeightG: 450,
    offsetMm: 3,
    toleranceMm: 0.5,
    boardPreset: "A4",
    markerCenterDxMm: 400,
    markerCenterDyMm: 300,
    sheetLengthMm: 1200,
    sheetWidthMm: 1000,
    marginMm: 10,
    partGapMm: 10,
    boxType: "clamshell_case",
    sideBufferMm: 15,
    verticalBufferMm: 10,
    wallThicknessMm: 6,
    lidHeightRatio: 0.25,
    orientation: "keep_flat",
    fragile: false,
    packagingLevel: "grade_2",
    demoCaseCode: "DEMO-PS-V1-FLAT",
  },
  {
    key: "low_porcelain",
    label: "低矮瓷器",
    artifactType: "低矮瓷器",
    tagline: "盘、碗、碟、盏、洗等宽口浅腹瓷器",
    requiredViews: ["top"],
    recommendedViews: ["top", "front"],
    viewGuidance: "必拍俯视图，建议补拍正面平拍图以自动识别浅腹高度与底足收窄（侧面图可选）。",
    photoTips: {
      top: "垂直俯拍器口最大外廓，确保器沿完整无反光遮挡。",
      front: "建议：与器腹中段同高水平拍摄，旁置竖立标定尺。",
      side: "可选：补齐侧面照即可生成三视图近似 3D 预览。",
    },
    materialPreferredName: "无酸 EPE 珍珠棉",
    equipmentPreferredName: "振动刀-默认",
    sheetThicknessMm: 20,
    thicknessComboLabel: "20 mm × 2 层缓冲叠层",
    defaultArtifactHeightMm: 40,
    defaultWeightG: 1650,
    offsetMm: 3,
    toleranceMm: 0.5,
    boardPreset: "A4",
    markerCenterDxMm: 400,
    markerCenterDyMm: 300,
    sheetLengthMm: 1200,
    sheetWidthMm: 1000,
    marginMm: 10,
    partGapMm: 10,
    boxType: "clamshell_case",
    sideBufferMm: 20,
    verticalBufferMm: 15,
    wallThicknessMm: 8,
    lidHeightRatio: 0.25,
    orientation: "this_way_up",
    fragile: true,
    packagingLevel: "grade_1",
    demoCaseCode: "DEMO-PS-V1-BOWL",
  },
  {
    key: "vase",
    label: "瓶体",
    artifactType: "瓶体",
    tagline: "梅瓶、玉壶春瓶、尊、罐等上下收放明显的立件",
    requiredViews: ["top", "front", "side"],
    recommendedViews: ["top", "front", "side"],
    viewGuidance: "需导入俯视 + 正面 + 侧面全部 3 张视图，自动提取上小下大高度剖面并生成近似 3D 预览。",
    photoTips: {
      top: "垂直正拍瓶体最大外廓（瓶腹投影），四角标定标记完整可见。",
      front: "镜头与瓶身中段同高平拍，清晰呈现瓶颈、瓶肩、瓶腹轮廓。",
      side: "旋转 90° 同高平拍侧面，用于双轴核对对称度与近似 3D 预览。",
    },
    materialPreferredName: "无酸 EPE 珍珠棉",
    equipmentPreferredName: "振动刀-默认",
    sheetThicknessMm: 30,
    thicknessComboLabel: "30 mm 多层随型阶梯层",
    defaultArtifactHeightMm: 120,
    defaultWeightG: 2100,
    offsetMm: 4,
    toleranceMm: 0.5,
    boardPreset: "A3",
    markerCenterDxMm: 600,
    markerCenterDyMm: 400,
    sheetLengthMm: 1200,
    sheetWidthMm: 1000,
    marginMm: 10,
    partGapMm: 10,
    boxType: "clamshell_case",
    sideBufferMm: 25,
    verticalBufferMm: 20,
    wallThicknessMm: 10,
    lidHeightRatio: 0.25,
    orientation: "no_invert",
    fragile: true,
    packagingLevel: "grade_1",
    demoCaseCode: "DEMO-PS-V1-VASE",
  },
  {
    key: "bronze_large",
    label: "青铜大件",
    artifactType: "青铜大件",
    tagline: "青铜鼎、簋、编钟等大尺寸重载礼器",
    requiredViews: ["top", "front", "side"],
    recommendedViews: ["top", "front", "side"],
    viewGuidance: "需导入俯视 + 正面 + 侧面全部 3 张视图，便于核对耳足外廓、高密 EVA 分板与木箱承重余量。",
    photoTips: {
      top: "使用大号背景垫垂直俯拍，注意避开鼎足遮挡四角标记。",
      front: "同高平拍正面，清晰展示双耳高度与三足/圈足落点。",
      side: "旋转 90° 同高平拍侧面，用于三维包络与木箱内净尺寸校核。",
    },
    materialPreferredName: "无酸 EVA 泡棉",
    equipmentPreferredName: "振动刀-默认",
    sheetThicknessMm: 50,
    thicknessComboLabel: "50 mm 高密 EVA 承重厚层",
    defaultArtifactHeightMm: 200,
    defaultWeightG: 18500,
    offsetMm: 5,
    toleranceMm: 0.5,
    boardPreset: "custom",
    markerCenterDxMm: 800,
    markerCenterDyMm: 600,
    sheetLengthMm: 1200,
    sheetWidthMm: 1000,
    marginMm: 10,
    partGapMm: 10,
    boxType: "wooden_crate",
    sideBufferMm: 35,
    verticalBufferMm: 30,
    wallThicknessMm: 18,
    lidHeightRatio: 0.2,
    orientation: "no_invert",
    fragile: true,
    packagingLevel: "grade_1",
    demoCaseCode: "DEMO-PS-V1-DING",
  },
  {
    key: "irregular_ornament",
    label: "异形摆件",
    artifactType: "异形摆件",
    tagline: "玉雕、造像、山子、多棱异形陈设工艺品",
    requiredViews: ["top", "front", "side"],
    recommendedViews: ["top", "front", "side"],
    viewGuidance: "需导入俯视 + 正面 + 侧面 3 张视图，便于识别非对称凸起部位并在近似 3D 中核对安全间隙。",
    photoTips: {
      top: "垂直俯拍最大投影，避开强反光防止漏掉突出部位边界。",
      front: "平拍正面呈现高低起伏与悬空凸出部位。",
      side: "旋转 90° 平拍侧面，完整记录非对称厚度变化。",
    },
    materialPreferredName: "无酸 EPE 珍珠棉",
    equipmentPreferredName: "振动刀-默认",
    sheetThicknessMm: 30,
    thicknessComboLabel: "30 mm 随型多阶保护层",
    defaultArtifactHeightMm: 90,
    defaultWeightG: 2800,
    offsetMm: 4,
    toleranceMm: 0.5,
    boardPreset: "A3",
    markerCenterDxMm: 600,
    markerCenterDyMm: 400,
    sheetLengthMm: 1200,
    sheetWidthMm: 1000,
    marginMm: 10,
    partGapMm: 10,
    boxType: "wooden_crate",
    sideBufferMm: 25,
    verticalBufferMm: 20,
    wallThicknessMm: 12,
    lidHeightRatio: 0.25,
    orientation: "no_invert",
    fragile: true,
    packagingLevel: "grade_1",
    demoCaseCode: "DEMO-PS-V1-ORNAMENT",
  },
];

export function findArtifactPreset(key: ArtifactPresetKey | null): ArtifactTypePreset | null {
  if (!key) return null;
  return ARTIFACT_TYPE_PRESETS.find((p) => p.key === key) ?? null;
}

export interface WizardAdvancedParams {
  artifactName: string;
  taskCode: string;
  materialId: number | null;
  equipmentId: number | null;
  sheetThicknessMm: number;
  artifactHeightMm: number;
  weightG: number;
  offsetMm: number;
  toleranceMm: number;
  thresholdValue: number;
  foregroundMode: ForegroundMode;
  boardPreset: BoardPreset;
  markerCenterDxMm: number;
  markerCenterDyMm: number;
  sheetLengthMm: number;
  sheetWidthMm: number;
  marginMm: number;
  partGapMm: number;
  boxType: BoxTypeCode;
  sideBufferMm: number;
  verticalBufferMm: number;
  wallThicknessMm: number;
  lidHeightPct: number;
  orientation: LabelOrientation;
  fragile: boolean;
}

export interface WizardDraftState {
  version: 1;
  savedAt: string;
  step: number;
  presetKey: ArtifactPresetKey | null;
  captureMode?: "photo" | "scan";
  taskId: number | null;
  projectId: number | null;
  params: WizardAdvancedParams;
}

export function generateAutoTaskCode(presetKey: ArtifactPresetKey): string {
  const shortMap: Record<ArtifactPresetKey, string> = {
    flat_painting: "FLAT",
    low_porcelain: "BOWL",
    vase: "VASE",
    bronze_large: "BRNZ",
    irregular_ornament: "ORNA",
  };
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  const seq = String(Math.floor(100 + Math.random() * 900));
  return `RP-${y}${m}${day}-${shortMap[presetKey]}-${seq}`;
}

/**
 * Generates a crisp synthetic PNG file in-browser matching the selected artifact type & view,
 * allowing newcomers to try the full wizard end-to-end without needing local photos on disk.
 */
export async function generateSyntheticSampleFile(
  presetKey: ArtifactPresetKey,
  view: WizardViewKey
): Promise<File> {
  const width = 480;
  const height = 360;
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d");

  if (ctx) {
    ctx.fillStyle = "#ece8dc";
    ctx.fillRect(0, 0, width, height);

    ctx.fillStyle = "#2a303a";
    ctx.fillRect(0, 0, width, 34);
    ctx.fillStyle = "#fff4d6";
    ctx.font = "bold 13px sans-serif";
    ctx.fillText(`SAMPLE ${presetKey.toUpperCase()} · ${view.toUpperCase()}`, 14, 22);

    const colorMap: Record<ArtifactPresetKey, string> = {
      flat_painting: "#4670a8",
      low_porcelain: "#5c9c8a",
      vase: "#4480a4",
      bronze_large: "#768660",
      irregular_ornament: "#b05c40",
    };

    ctx.fillStyle = colorMap[presetKey];
    ctx.strokeStyle = "#1c2026";
    ctx.lineWidth = 2;
    ctx.beginPath();

    if (view === "top") {
      if (presetKey === "flat_painting") {
        ctx.rect(50, 74, 380, 210);
      } else if (presetKey === "low_porcelain") {
        ctx.ellipse(240, 180, 140, 96, 0, 0, Math.PI * 2);
      } else if (presetKey === "vase") {
        ctx.arc(240, 180, 130, 0, Math.PI * 2);
      } else if (presetKey === "bronze_large") {
        ctx.rect(64, 62, 352, 240);
      } else {
        ctx.moveTo(72, 100);
        ctx.lineTo(300, 76);
        ctx.lineTo(380, 156);
        ctx.lineTo(352, 260);
        ctx.lineTo(192, 294);
        ctx.lineTo(64, 224);
        ctx.closePath();
      }
    } else {
      // Elevation (front / side)
      if (presetKey === "flat_painting") {
        ctx.rect(50, 286, 380, 20);
      } else if (presetKey === "low_porcelain") {
        ctx.moveTo(100, 220);
        ctx.lineTo(380, 220);
        ctx.lineTo(348, 270);
        ctx.lineTo(312, 304);
        ctx.lineTo(168, 304);
        ctx.lineTo(132, 270);
        ctx.closePath();
      } else if (presetKey === "vase") {
        ctx.moveTo(176, 70);
        ctx.lineTo(304, 70);
        ctx.lineTo(324, 114);
        ctx.lineTo(354, 160);
        ctx.lineTo(376, 224);
        ctx.lineTo(388, 304);
        ctx.lineTo(92, 304);
        ctx.lineTo(104, 224);
        ctx.lineTo(126, 160);
        ctx.lineTo(156, 114);
        ctx.closePath();
      } else if (presetKey === "bronze_large") {
        ctx.moveTo(116, 120);
        ctx.lineTo(156, 120);
        ctx.lineTo(166, 162);
        ctx.lineTo(314, 162);
        ctx.lineTo(324, 120);
        ctx.lineTo(364, 120);
        ctx.lineTo(376, 228);
        ctx.lineTo(348, 304);
        ctx.lineTo(132, 304);
        ctx.lineTo(104, 228);
        ctx.closePath();
      } else {
        ctx.moveTo(132, 126);
        ctx.lineTo(264, 126);
        ctx.lineTo(356, 174);
        ctx.lineTo(376, 228);
        ctx.lineTo(336, 304);
        ctx.lineTo(94, 304);
        ctx.lineTo(94, 204);
        ctx.closePath();
      }
    }
    ctx.fill();
    ctx.stroke();

    // 100 mm calibration ruler bar
    ctx.fillStyle = "#1c2026";
    if (view === "top") {
      ctx.fillRect(40, 334, 200, 3);
      ctx.fillRect(40, 326, 2, 18);
      ctx.fillRect(238, 326, 2, 18);
      ctx.font = "bold 12px sans-serif";
      ctx.fillText("100 MM", 44, 352);
    } else {
      ctx.fillRect(36, 110, 3, 200);
      ctx.fillRect(28, 110, 18, 2);
      ctx.fillRect(28, 308, 18, 2);
      ctx.font = "bold 12px sans-serif";
      ctx.fillText("100 MM", 12, 330);
    }
  }

  const blob = await new Promise<Blob>((resolve) => {
    canvas.toBlob((b) => {
      if (b) {
        resolve(b);
      } else {
        // Fallback minimal PNG bytes
        resolve(
          new Blob(
            [
              new Uint8Array([
                137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 0, 1, 0, 0, 0,
                1, 8, 6, 0, 0, 0, 31, 21, 196, 137, 0, 0, 0, 13, 73, 68, 65, 84, 120, 156, 99, 248,
                255, 255, 63, 0, 5, 254, 2, 254, 167, 53, 129, 132, 0, 0, 0, 0, 73, 69, 78, 68,
                174, 66, 96, 130,
              ]),
            ],
            { type: "image/png" }
          )
        );
      }
    }, "image/png");
  });

  return new File([blob], `wizard-sample-${presetKey}-${view}.png`, { type: "image/png" });
}
