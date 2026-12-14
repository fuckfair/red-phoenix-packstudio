/**
 * Transparent live box/clamshell calculation helper (strictly in mm).
 * Mirrors sidecar/packstudio_sidecar/box_calc.py 1:1 for zero-lag UI preview;
 * authoritative persistence always validates via Python sidecar + Rust SQLite.
 */

import type {
  BoxCalculationResult,
  BoxFormulaItem,
  BoxTypeCode,
  ProcessWarning,
  TaskDetail,
} from "./tauri";

export interface BoxTypePresetMeta {
  code: BoxTypeCode;
  label: string;
  tierRangeLabel: string;
  rank: number;
  defaultSideBufferMm: number;
  defaultVerticalBufferMm: number;
  defaultWallThicknessMm: number;
  defaultLidHeightRatio: number;
  description: string;
}

export const BOX_TYPE_META: Record<BoxTypeCode, BoxTypePresetMeta> = {
  clamshell_case: {
    code: "clamshell_case",
    label: "囊匣",
    tierRangeLabel: "≤ 30 kg",
    rank: 1,
    defaultSideBufferMm: 15,
    defaultVerticalBufferMm: 15,
    defaultWallThicknessMm: 8,
    defaultLidHeightRatio: 0.25,
    description: "≤ 30 kg 轻中型文物，无酸纸板/锦盒或泡桐木囊匣",
  },
  wooden_crate: {
    code: "wooden_crate",
    label: "木箱",
    tierRangeLabel: "30–200 kg",
    rank: 2,
    defaultSideBufferMm: 30,
    defaultVerticalBufferMm: 30,
    defaultWallThicknessMm: 18,
    defaultLidHeightRatio: 0.2,
    description: "30–200 kg 中大型文物，框架多层板/松木箱",
  },
  skid_wooden_crate: {
    code: "skid_wooden_crate",
    label: "滑木箱",
    tierRangeLabel: "200–500 kg",
    rank: 3,
    defaultSideBufferMm: 50,
    defaultVerticalBufferMm: 50,
    defaultWallThicknessMm: 25,
    defaultLidHeightRatio: 0.15,
    description: "200–500 kg 重型文物，底配滑木承重梁",
  },
  over_limit: {
    code: "over_limit",
    label: "超档（需专项重型结构箱）",
    tierRangeLabel: "> 500 kg",
    rank: 4,
    defaultSideBufferMm: 60,
    defaultVerticalBufferMm: 60,
    defaultWallThicknessMm: 30,
    defaultLidHeightRatio: 0.15,
    description: "> 500 kg 超出 GB/T 23862 常规滑木箱上限，须专项校核",
  },
};

export interface DerivedLinerDims {
  length_mm: number;
  width_mm: number;
  height_mm: number;
  source: "layer_plan" | "contour" | "task_dims";
  sourceLabel: string;
}

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

export function deriveLinerDimsFromTaskDetail(detail: TaskDetail): DerivedLinerDims | null {
  // 1. Prefer layer plan max planar bbox + total_liner_height_mm
  if (detail.project.layer_design_json) {
    try {
      const ld = JSON.parse(detail.project.layer_design_json) as {
        plan?: {
          total_liner_height_mm?: number;
          layers?: Array<{ bbox_mm?: { width_mm?: number; height_mm?: number } }>;
        } | null;
      };
      const plan = ld?.plan;
      if (plan && Array.isArray(plan.layers) && plan.layers.length > 0) {
        let maxW = 0;
        let maxH = 0;
        for (const lyr of plan.layers) {
          const bw = Number(lyr?.bbox_mm?.width_mm ?? 0);
          const bh = Number(lyr?.bbox_mm?.height_mm ?? 0);
          if (bw > maxW) maxW = bw;
          if (bh > maxH) maxH = bh;
        }
        const totalH = Number(plan.total_liner_height_mm ?? 0);
        if (maxW > 0 && maxH > 0 && totalH > 0) {
          return {
            length_mm: round2(Math.max(maxW, maxH)),
            width_mm: round2(Math.min(maxW, maxH)),
            height_mm: round2(totalH),
            source: "layer_plan",
            sourceLabel: `来自当前分层方案（${plan.layers.length} 层最大外廓与总高）`,
          };
        }
      }
    } catch {
      // Fall through to contour / task dims
    }
  }

  // 2. Fallback to contour bbox + task height_mm
  if (detail.project.contour_result_json) {
    try {
      const cr = JSON.parse(detail.project.contour_result_json) as {
        offset_contour?: { bbox_mm?: { width_mm?: number; height_mm?: number } } | null;
        base_contour?: { bbox_mm?: { width_mm?: number; height_mm?: number } } | null;
      };
      const bb = cr?.offset_contour?.bbox_mm ?? cr?.base_contour?.bbox_mm;
      const bw = Number(bb?.width_mm ?? 0);
      const bh = Number(bb?.height_mm ?? 0);
      const th = Number(detail.task.height_mm ?? 0);
      if (bw > 0 && bh > 0 && th > 0) {
        return {
          length_mm: round2(Math.max(bw, bh)),
          width_mm: round2(Math.min(bw, bh)),
          height_mm: round2(th),
          source: "contour",
          sourceLabel: "来自提取轮廓包围盒与任务器物高度",
        };
      }
    } catch {
      // Fall through
    }
  }

  // 3. Fallback to task artifact dimensions
  const tl = Number(detail.task.length_mm ?? 0);
  const tw = Number(detail.task.width_mm ?? 0);
  const th = Number(detail.task.height_mm ?? 0);
  if (tl > 0 && tw > 0 && th > 0) {
    return {
      length_mm: round2(tl),
      width_mm: round2(tw),
      height_mm: round2(th),
      source: "task_dims",
      sourceLabel: "来自任务器物长宽高（参考）",
    };
  }
  return null;
}

export function evaluateGbt23862TierLocal(weightG: number | null): {
  weightKg: number | null;
  tierCode: string;
  tierRangeLabel: string;
  recommendedBoxType: BoxTypeCode;
  recommendedBoxLabel: string;
  overLimit: boolean;
  warnings: ProcessWarning[];
} {
  if (weightG === null || weightG === undefined || !Number.isFinite(weightG)) {
    return {
      weightKg: null,
      tierCode: "unspecified",
      tierRangeLabel: "未填重量",
      recommendedBoxType: "clamshell_case",
      recommendedBoxLabel: "囊匣（默认估算）",
      overLimit: false,
      warnings: [
        {
          code: "weight_missing",
          level: "warning",
          title: "未填写文物重量",
          message:
            "任务尚未填写重量（g），暂按 ≤30 kg 囊匣默认参数估算；请补充文物重量后复核 GB/T 23862 箱型分档。",
        },
      ],
    };
  }

  const wKg = Math.round((weightG / 1000) * 10000) / 10000;
  if (wKg <= 30) {
    const m = BOX_TYPE_META.clamshell_case;
    return {
      weightKg: wKg,
      tierCode: "tier_1_clamshell",
      tierRangeLabel: m.tierRangeLabel,
      recommendedBoxType: m.code,
      recommendedBoxLabel: m.label,
      overLimit: false,
      warnings: [],
    };
  }
  if (wKg <= 200) {
    const m = BOX_TYPE_META.wooden_crate;
    return {
      weightKg: wKg,
      tierCode: "tier_2_wooden_crate",
      tierRangeLabel: m.tierRangeLabel,
      recommendedBoxType: m.code,
      recommendedBoxLabel: m.label,
      overLimit: false,
      warnings: [],
    };
  }
  if (wKg <= 500) {
    const m = BOX_TYPE_META.skid_wooden_crate;
    return {
      weightKg: wKg,
      tierCode: "tier_3_skid_crate",
      tierRangeLabel: m.tierRangeLabel,
      recommendedBoxType: m.code,
      recommendedBoxLabel: m.label,
      overLimit: false,
      warnings: [],
    };
  }

  const m = BOX_TYPE_META.over_limit;
  return {
    weightKg: wKg,
    tierCode: "over_limit",
    tierRangeLabel: m.tierRangeLabel,
    recommendedBoxType: m.code,
    recommendedBoxLabel: m.label,
    overLimit: true,
    warnings: [
      {
        code: "weight_over_gbt_23862_limit",
        level: "danger",
        title: "超档警告（> 500 kg）",
        message: `当前任务重量 ${wKg.toFixed(2)} kg 超过 GB/T 23862 滑木箱上限（500 kg），请采用专用重型框架箱/钢木复合箱，并由结构工程师专项校核承重与吊装方案。`,
      },
    ],
  };
}

export function computeBoxCalculationPreview(params: {
  linerLengthMm: number;
  linerWidthMm: number;
  linerHeightMm: number;
  sideBufferMm: number;
  verticalBufferMm: number;
  wallThicknessMm: number;
  lidHeightRatio: number;
  weightG: number | null;
  selectedBoxType: BoxTypeCode | null;
  linerSource: string;
}): BoxCalculationResult | null {
  const {
    linerLengthMm,
    linerWidthMm,
    linerHeightMm,
    sideBufferMm,
    verticalBufferMm,
    wallThicknessMm,
    lidHeightRatio,
    weightG,
    selectedBoxType,
    linerSource,
  } = params;

  if (
    !Number.isFinite(linerLengthMm) ||
    !Number.isFinite(linerWidthMm) ||
    !Number.isFinite(linerHeightMm) ||
    linerLengthMm <= 0 ||
    linerWidthMm <= 0 ||
    linerHeightMm <= 0
  ) {
    return null;
  }
  if (
    !Number.isFinite(sideBufferMm) ||
    sideBufferMm < 0 ||
    !Number.isFinite(verticalBufferMm) ||
    verticalBufferMm < 0 ||
    !Number.isFinite(wallThicknessMm) ||
    wallThicknessMm < 0 ||
    !Number.isFinite(lidHeightRatio) ||
    lidHeightRatio < 0.05 ||
    lidHeightRatio > 0.9
  ) {
    return null;
  }

  const l0 = round2(linerLengthMm);
  const w0 = round2(linerWidthMm);
  const h0 = round2(linerHeightMm);
  const bs = round2(sideBufferMm);
  const bv = round2(verticalBufferMm);
  const wt = round2(wallThicknessMm);
  const ratio = Math.round(lidHeightRatio * 10000) / 10000;
  const ratioPct = Math.round(ratio * 1000) / 10;

  const innerL = round2(l0 + 2 * bs);
  const innerW = round2(w0 + 2 * bs);
  const innerH = round2(h0 + 2 * bv);

  const outerL = round2(innerL + 2 * wt);
  const outerW = round2(innerW + 2 * wt);
  const outerH = round2(innerH + 2 * wt);

  const lidOuterH = round2(outerH * ratio);
  const baseOuterH = round2(outerH - lidOuterH);
  const lidInnerH = round2(innerH * ratio);
  const baseInnerH = round2(innerH - lidInnerH);

  const tier = evaluateGbt23862TierLocal(weightG);
  const effectiveType: BoxTypeCode = selectedBoxType ?? tier.recommendedBoxType;
  const selMeta = BOX_TYPE_META[effectiveType];
  const recMeta = BOX_TYPE_META[tier.recommendedBoxType];

  const warnings: ProcessWarning[] = [...tier.warnings];
  if (tier.weightKg !== null && selMeta.rank < recMeta.rank) {
    warnings.push({
      code: "box_type_below_gbt_23862_tier",
      level: "warning",
      title: "所选箱型低于 GB/T 23862 建议档位",
      message: `任务重量 ${tier.weightKg.toFixed(2)} kg 对应 GB/T 23862 建议箱型为「${recMeta.label}」，当前选定「${selMeta.label}」承载等级偏低，请复核箱体结构强度。`,
    });
  }

  const formulas: BoxFormulaItem[] = [
    {
      key: "inner_length_mm",
      label: "箱体内长",
      expression: `内衬长 ${l0.toFixed(2)} + 2 × 四周余量 ${bs.toFixed(2)} = ${innerL.toFixed(2)} mm`,
      result_mm: innerL,
    },
    {
      key: "inner_width_mm",
      label: "箱体内宽",
      expression: `内衬宽 ${w0.toFixed(2)} + 2 × 四周余量 ${bs.toFixed(2)} = ${innerW.toFixed(2)} mm`,
      result_mm: innerW,
    },
    {
      key: "inner_height_mm",
      label: "箱体内高",
      expression: `内衬高 ${h0.toFixed(2)} + 2 × 上下余量 ${bv.toFixed(2)} = ${innerH.toFixed(2)} mm`,
      result_mm: innerH,
    },
    {
      key: "outer_length_mm",
      label: "箱体外长",
      expression: `内衬长 ${l0.toFixed(2)} + 2 × 四周余量 ${bs.toFixed(2)} + 2 × 壁厚 ${wt.toFixed(2)} = 内长 ${innerL.toFixed(2)} + 2 × ${wt.toFixed(2)} = ${outerL.toFixed(2)} mm`,
      result_mm: outerL,
    },
    {
      key: "outer_width_mm",
      label: "箱体外宽",
      expression: `内衬宽 ${w0.toFixed(2)} + 2 × 四周余量 ${bs.toFixed(2)} + 2 × 壁厚 ${wt.toFixed(2)} = 内宽 ${innerW.toFixed(2)} + 2 × ${wt.toFixed(2)} = ${outerW.toFixed(2)} mm`,
      result_mm: outerW,
    },
    {
      key: "outer_height_mm",
      label: "箱体外高",
      expression: `内衬高 ${h0.toFixed(2)} + 2 × 上下余量 ${bv.toFixed(2)} + 2 × 壁厚 ${wt.toFixed(2)} = 内高 ${innerH.toFixed(2)} + 2 × ${wt.toFixed(2)} = ${outerH.toFixed(2)} mm`,
      result_mm: outerH,
    },
    {
      key: "lid_outer_height_mm",
      label: "箱盖外高",
      expression: `箱体外高 ${outerH.toFixed(2)} × 盖高占比 ${ratioPct.toFixed(1)}% = ${lidOuterH.toFixed(2)} mm`,
      result_mm: lidOuterH,
    },
    {
      key: "base_outer_height_mm",
      label: "箱身外高",
      expression: `箱体外高 ${outerH.toFixed(2)} − 箱盖外高 ${lidOuterH.toFixed(2)} = ${baseOuterH.toFixed(2)} mm`,
      result_mm: baseOuterH,
    },
  ];

  return {
    unit: "mm",
    standard: "GB/T 23862",
    liner_source: linerSource || "manual",
    inputs: {
      liner_length_mm: l0,
      liner_width_mm: w0,
      liner_height_mm: h0,
      side_buffer_mm: bs,
      vertical_buffer_mm: bv,
      uniform_buffer: Math.abs(bs - bv) < 1e-6,
      wall_thickness_mm: wt,
      lid_height_ratio: ratio,
      lid_height_pct: ratioPct,
    },
    inner_mm: {
      length_mm: innerL,
      width_mm: innerW,
      height_mm: innerH,
    },
    outer_mm: {
      length_mm: outerL,
      width_mm: outerW,
      height_mm: outerH,
    },
    lid_split_mm: {
      lid_height_ratio: ratio,
      lid_height_pct: ratioPct,
      lid_outer_height_mm: lidOuterH,
      base_outer_height_mm: baseOuterH,
      lid_inner_height_mm: lidInnerH,
      base_inner_height_mm: baseInnerH,
    },
    weight_g: weightG,
    weight_kg: tier.weightKg,
    tier_code: tier.tierCode,
    tier_range_label: tier.tierRangeLabel,
    recommended_box_type: tier.recommendedBoxType,
    recommended_box_label: tier.recommendedBoxLabel,
    selected_box_type: effectiveType,
    selected_box_label: selMeta.label,
    over_limit: tier.overLimit,
    warnings,
    formulas,
  };
}
