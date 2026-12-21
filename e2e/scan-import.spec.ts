import { expect, test, type Page } from "@playwright/test";

/**
 * Acceptance E2E suite for PackStudio 3D Scan Import (POP 4):
 * 1. Built-in synthetic bottle STL demo one-click import -> exact 120.0 × 120.0 × 240.0 mm display,
 *    scanner model POP 4, solid/wireframe toggle, and >5mm deviation yellow highlight.
 * 2. Unit-anomaly file (suspected meters) -> explicit warning, NOT silently rescaled,
 *    one-click ×1000 conversion confirmation updates bbox to mm before saving.
 * 3. Point-cloud PLY -> explicit Revo Scan mesh guidance error.
 * 4. Watch folder settings -> enable/disable toggle & directory persistence.
 * 5. Watch folder event popup -> new model import to current task OR new task,
 *    and same-name file update offers overwrite vs save-new-version.
 */
async function installScanTauriMock(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const now = "2026-12-16 12:00:00";

    // Minimal valid box mesh (8 vertices, 12 triangles) encoded as little-endian base64
    function makePreviewMesh(lx: number, wy: number, hz: number) {
      const hx = lx / 2;
      const hy = wy / 2;
      const verts = new Float32Array([
        -hx, -hy, 0,
        hx, -hy, 0,
        hx, hy, 0,
        -hx, hy, 0,
        -hx, -hy, hz,
        hx, -hy, hz,
        hx, hy, hz,
        -hx, hy, hz,
      ]);
      const indices = new Uint32Array([
        0, 2, 1, 0, 3, 2,
        4, 5, 6, 4, 6, 7,
        0, 1, 5, 0, 5, 4,
        2, 3, 7, 2, 7, 6,
        1, 2, 6, 1, 6, 5,
        3, 0, 4, 3, 4, 7,
      ]);
      const toB64 = (buf: ArrayBuffer) => {
        const bytes = new Uint8Array(buf);
        let bin = "";
        for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
        return btoa(bin);
      };
      return {
        vertices_f32_b64: toB64(verts.buffer),
        indices_u32_b64: toB64(indices.buffer),
        preview_vertex_count: 8,
        preview_triangle_count: 12,
        is_decimated: false,
        center_offset_mm: [0, 0, 0],
      };
    }

    const tasks: Array<Record<string, unknown>> = [
      {
        id: 1,
        task_uid: "uid-scan-1",
        task_group_uid: "grp-scan-1",
        version_no: 1,
        parent_task_id: null,
        artifact_name: "青花梅瓶（偏差核对测试）",
        task_code: "RP-POP4-001",
        artifact_type: "陶瓷器",
        length_mm: 120.0,
        width_mm: 120.0,
        height_mm: 225.0, // 15mm difference vs 240mm demo bottle -> triggers >5mm yellow warning!
        weight_g: 1600,
        packaging_level: "grade_1",
        status: "draft",
        assignee: "张工",
        notes: "",
        capture_project_id: 101,
        material_id: null,
        equipment_id: null,
        is_locked: false,
        finalized_at: null,
        finalized_by: "",
        finalized_material_name: "",
        finalized_material_status: "",
        finalize_forced: false,
        finalize_override_reason: "",
        box_design_json: null,
        unit_outer_length_mm: null,
        unit_outer_width_mm: null,
        unit_outer_height_mm: null,
        unit_inner_length_mm: null,
        unit_inner_width_mm: null,
        unit_inner_height_mm: null,
        box_type: "",
        label_orientation: "this_way_up",
        label_fragile: true,
        material_area_mm2: null,
        material_cost_cny: null,
        material_unit_price_cny_m2: null,
        cost_material_name: "",
        cost_sheet_thickness_mm: null,
        cost_source_batch_id: null,
        cost_source_batch_code: "",
        cost_updated_at: null,
        orientation_notes: "",
        orientation_decided_by: "",
        orientation_photo_path: null,
        orientation_photo_filename: null,
        created_at: now,
        updated_at: now,
        has_photo: false,
        has_contour: false,
        has_layer_plan: false,
        has_nesting: false,
        has_box_design: false,
        trial_count: 0,
        material_name: null,
        material_status: null,
        equipment_name: null,
      },
    ];

    const scanModels: Array<Record<string, unknown>> = [];
    const projectOverrides: Record<
      number,
      {
        layer_design_json?: string | null;
        nesting_design_json?: string | null;
        offset_mm?: number;
        three_view_json?: string | null;
      }
    > = {};
    let nextModelId = 1;
    let nextTaskId = 2;

    let watchConfig = {
      enabled: false,
      watch_dir: "",
      dir_exists: false,
      is_running: false,
      supported_extensions: ["stl", "obj", "ply"],
      last_event_at: null as string | null,
      last_detected_filename: null as string | null,
      last_error: null as string | null,
    };

    let nextPickedScanFile = "/mock/revo/meter_vase.stl";
    (window as unknown as Record<string, unknown>).__setMockPickedScanFile = (p: string) => {
      nextPickedScanFile = p;
    };
    (window as unknown as Record<string, unknown>).__setMockTaskProgress = (
      patch: Record<string, unknown>
    ) => {
      Object.assign(tasks[0], patch);
    };

    function buildInspectForPath(filePath: string, scaleFactor: number) {
      if (filePath.endsWith("raw_cloud.ply")) {
        throw new Error(
          "检测到点云 PLY 文件（包含 12,400 个点、0 个面片），暂不支持直接导入点云。请先在 Revo Scan 中完成「融合 → 建网（Mesh）」并导出三角网格后再导入。"
        );
      }

      if (
        filePath.endsWith("ornament_tilted.stl") ||
        filePath.endsWith("bowl_squat.stl") ||
        filePath.endsWith("irregular_figurine.stl")
      ) {
        const isBowl = filePath.endsWith("bowl_squat.stl");
        const isFigurine = filePath.endsWith("irregular_figurine.stl");
        const rawDims = isBowl
          ? { length_x_mm: 180.0, width_y_mm: 180.0, height_z_mm: 60.0 }
          : isFigurine
            ? { length_x_mm: 170.0, width_y_mm: 130.0, height_z_mm: 150.0 }
            : { length_x_mm: 180.0, width_y_mm: 150.0, height_z_mm: 160.0 };
        const bbox = {
          min_x_mm: -rawDims.length_x_mm / 2,
          min_y_mm: -rawDims.width_y_mm / 2,
          min_z_mm: 0,
          max_x_mm: rawDims.length_x_mm / 2,
          max_y_mm: rawDims.width_y_mm / 2,
          max_z_mm: rawDims.height_z_mm,
          ...rawDims,
        };
        return {
          unit: "mm",
          file_path: filePath,
          filename: isBowl
            ? "bowl_squat.stl"
            : isFigurine
              ? "irregular_figurine.stl"
              : "ornament_tilted.stl",
          file_format: "stl",
          format_variant: "stl_binary",
          file_size_bytes: 140016,
          vertex_count: 1500,
          face_count: 2800,
          scale_factor: scaleFactor,
          raw_bbox_mm: bbox,
          scaled_raw_bbox_mm: bbox,
          bbox_mm: bbox,
          pose_rotation_deg: [0, 0, 0],
          pose_applied: false,
          unit_check: {
            status: "ok",
            severity: "ok",
            suspected_unit: "mm",
            suggested_scale_factor: 1.0,
            reason_code: "OK_MM",
            title: "单位校验正常（毫米 mm）",
            message: `包围盒尺寸 ${rawDims.length_x_mm.toFixed(1)} × ${rawDims.width_y_mm.toFixed(1)} × ${rawDims.height_z_mm.toFixed(1)} mm 处于合理毫米范围内。`,
            options: [],
          },
          preview_mesh: makePreviewMesh(rawDims.length_x_mm, rawDims.width_y_mm, rawDims.height_z_mm),
        };
      }

      if (filePath.endsWith("meter_vase.stl")) {
        const raw = {
          min_x_mm: -0.06,
          min_y_mm: -0.06,
          min_z_mm: 0.0,
          max_x_mm: 0.06,
          max_y_mm: 0.06,
          max_z_mm: 0.24,
          length_x_mm: 0.12,
          width_y_mm: 0.12,
          height_z_mm: 0.24,
        };
        const lx = Number((raw.length_x_mm * scaleFactor).toFixed(3));
        const wy = Number((raw.width_y_mm * scaleFactor).toFixed(3));
        const hz = Number((raw.height_z_mm * scaleFactor).toFixed(3));
        return {
          unit: "mm",
          file_path: filePath,
          filename: "meter_vase.stl",
          file_format: "stl",
          format_variant: "stl_binary",
          file_size_bytes: 92400,
          vertex_count: 1602,
          face_count: 3200,
          scale_factor: scaleFactor,
          raw_bbox_mm: raw,
          bbox_mm: {
            min_x_mm: -lx / 2,
            min_y_mm: -wy / 2,
            min_z_mm: 0,
            max_x_mm: lx / 2,
            max_y_mm: wy / 2,
            max_z_mm: hz,
            length_x_mm: lx,
            width_y_mm: wy,
            height_z_mm: hz,
          },
          unit_check: {
            status: "warning",
            severity: "warning",
            suspected_unit: "m",
            suggested_scale_factor: 1000.0,
            reason_code: "SUSPECTED_METERS",
            title: "尺寸异常：疑似以「米 (m)」为单位导出",
            message:
              "模型原始包围盒为 0.120 × 0.120 × 0.240，疑似以「米 (m)」导出。换算为毫米（×1000）后约为 120.0 × 120.0 × 240.0 mm。系统不会静默修改，请核对后手动选择换算倍率或保持原值。",
            options: [
              {
                scale_factor: 1000.0,
                label: "米 → 毫米 (×1000)",
                unit_from: "m",
                recommended: true,
                preview_bbox_mm: { length_x_mm: 120.0, width_y_mm: 120.0, height_z_mm: 240.0 },
              },
              {
                scale_factor: 1.0,
                label: "保持原数值 (×1，按毫米导入)",
                unit_from: "mm",
                recommended: false,
                preview_bbox_mm: { length_x_mm: 0.12, width_y_mm: 0.12, height_z_mm: 0.24 },
              },
            ],
          },
          preview_mesh: makePreviewMesh(Math.max(1, lx), Math.max(1, wy), Math.max(1, hz)),
        };
      }

      const filename = filePath.split("/").pop() || "POP4_演示瓶体_梅瓶.stl";
      const lx = Number((120.0 * scaleFactor).toFixed(3));
      const wy = Number((120.0 * scaleFactor).toFixed(3));
      const hz = Number((240.0 * scaleFactor).toFixed(3));
      const bbox = {
        min_x_mm: -lx / 2,
        min_y_mm: -wy / 2,
        min_z_mm: 0,
        max_x_mm: lx / 2,
        max_y_mm: wy / 2,
        max_z_mm: hz,
        length_x_mm: lx,
        width_y_mm: wy,
        height_z_mm: hz,
      };
      return {
        unit: "mm",
        file_path: filePath,
        filename,
        file_format: filename.endsWith(".obj") ? "obj" : filename.endsWith(".ply") ? "ply" : "stl",
        format_variant: "stl_binary",
        file_size_bytes: 160084,
        vertex_count: 1026,
        face_count: 2048,
        scale_factor: scaleFactor,
        raw_bbox_mm: bbox,
        bbox_mm: bbox,
        unit_check: {
          status: "ok",
          severity: "ok",
          suspected_unit: "mm",
          suggested_scale_factor: 1.0,
          reason_code: "OK_MM",
          title: "单位校验正常（毫米 mm）",
          message: `包围盒尺寸 ${lx.toFixed(1)} × ${wy.toFixed(1)} × ${hz.toFixed(1)} mm 处于合理毫米范围内。`,
          options: [],
        },
        preview_mesh: makePreviewMesh(lx, wy, hz),
      };
    }

    function makeSuggestionForModel(found: Record<string, unknown>) {
      const sourcePath = String(found.source_path || "");
      const isBowl = sourcePath.endsWith("bowl_squat.stl");
      const isFigurine = sourcePath.endsWith("irregular_figurine.stl");
      const isDemoBottle =
        sourcePath.includes("POP4_演示瓶体") || sourcePath.includes("/mock/demo/") || Boolean(found.is_demo);
      const rawDims = isBowl
        ? { length_x_mm: 180.0, width_y_mm: 180.0, height_z_mm: 60.0 }
        : isFigurine
          ? { length_x_mm: 170.0, width_y_mm: 130.0, height_z_mm: 150.0 }
          : isDemoBottle
            ? { length_x_mm: 120.0, width_y_mm: 120.0, height_z_mm: 240.0 }
            : { length_x_mm: 180.0, width_y_mm: 150.0, height_z_mm: 160.0 };
      const afterDims = isBowl
        ? { length_x_mm: 180.0, width_y_mm: 180.0, height_z_mm: 60.0 }
        : isFigurine
          ? { length_x_mm: 160.0, width_y_mm: 125.0, height_z_mm: 155.0 }
          : isDemoBottle
            ? { length_x_mm: 120.0, width_y_mm: 120.0, height_z_mm: 240.0 }
            : { length_x_mm: 120.0, width_y_mm: 90.0, height_z_mm: 170.0 };
      const mkBbox = (d: { length_x_mm: number; width_y_mm: number; height_z_mm: number }) => ({
        min_x_mm: -d.length_x_mm / 2,
        min_y_mm: -d.width_y_mm / 2,
        min_z_mm: 0,
        max_x_mm: d.length_x_mm / 2,
        max_y_mm: d.width_y_mm / 2,
        max_z_mm: d.height_z_mm,
        ...d,
      });
      const beforeVol = rawDims.length_x_mm * rawDims.width_y_mm * rawDims.height_z_mm;
      const afterVol = afterDims.length_x_mm * afterDims.width_y_mm * afterDims.height_z_mm;
      const reduction = ((beforeVol - afterVol) / beforeVol) * 100;
      const angles = isBowl || isDemoBottle
        ? [0.0, 0.0, 0.0]
        : isFigurine
          ? [18.0, -9.5, 4.0]
          : [12.5, -8.0, 25.0];
      return {
        unit: "mm",
        file_path: sourcePath,
        filename: String(found.source_filename),
        scale_factor: Number(found.unit_scale_factor ?? 1.0),
        angles_deg: angles,
        rotation_matrix: [
          [1, 0, 0],
          [0, 1, 0],
          [0, 0, 1],
        ],
        before_bbox_mm: mkBbox(rawDims),
        after_bbox_mm: mkBbox(afterDims),
        bbox_change: {
          volume_before_mm3: beforeVol,
          volume_after_mm3: afterVol,
          volume_reduction_percent: Number(reduction.toFixed(2)),
        },
        confidence: isBowl || isFigurine ? "low" : "high",
        confidence_label: isBowl || isFigurine ? "低置信度" : "高置信度",
        is_squat_wide: isBowl,
        requires_manual_confirmation: isBowl || isFigurine,
        notes: isBowl
          ? [
              "检测到矮宽器物：最小主轴尺寸 60.0 mm 明显小于次大主轴 180.0 mm（类似碗/盘）。已降低置信度，不会将器物立起，请人工确认后采用或手动微调。",
              "建议姿态仅在确认后写入数据库；取消不会修改模型姿态或任务尺寸。",
            ]
          : isFigurine
            ? [
                "未检测到明确底面支撑平面且三向尺寸接近，主轴朝向不确定，置信度低，请人工确认或改用三点定底面。",
                "建议姿态仅在确认后写入数据库；取消不会修改模型姿态或任务尺寸。",
              ]
            : [
                "检测到明显底面支撑平面（面积约 3200 mm²，平面拟合残差 0.05 mm）。已按 PCA 主轴分析并将底面法线对齐 -Z（Z 轴为高）。",
                "建议姿态仅在确认后写入数据库；取消不会修改模型姿态或任务尺寸。",
              ],
        method: isBowl
          ? "pca_principal_axis_fallback_squat"
          : isFigurine
            ? "pca_principal_axis_fallback"
            : "pca_principal_axis+bottom_plane_fit",
        base_plane: {
          detected: !isFigurine,
          area_mm2: isBowl ? 6051 : isFigurine ? 0 : 3200,
          area_ratio: isBowl ? 0.09 : isFigurine ? 0 : 0.045,
          rms_mm: isFigurine ? null : 0.05,
          normal: isFigurine ? null : [0, 0, -1],
        },
        principal_extents_mm: isBowl
          ? { major: 180, middle: 180, minor: 60 }
          : isFigurine
            ? { major: 150, middle: 140, minor: 130 }
            : { major: 170, middle: 120, minor: 90 },
        preview_mesh: makePreviewMesh(afterDims.length_x_mm, afterDims.width_y_mm, afterDims.height_z_mm),
        persisted: false,
      };
    }

    function makePosedInspectForRecord(found: Record<string, unknown>) {
      const sourcePath = String(found.source_path || "");
      const isBowl = sourcePath.endsWith("bowl_squat.stl");
      const isFigurine = sourcePath.endsWith("irregular_figurine.stl");
      const isSpecial =
        sourcePath.endsWith("ornament_tilted.stl") || isBowl || isFigurine;
      if (!isSpecial) {
        return buildInspectForPath(sourcePath, Number(found.unit_scale_factor ?? 1));
      }
      const rawDims = isBowl
        ? { length_x_mm: 180.0, width_y_mm: 180.0, height_z_mm: 60.0 }
        : isFigurine
          ? { length_x_mm: 170.0, width_y_mm: 130.0, height_z_mm: 150.0 }
          : { length_x_mm: 180.0, width_y_mm: 150.0, height_z_mm: 160.0 };
      const mkBbox = (d: { length_x_mm: number; width_y_mm: number; height_z_mm: number }) => ({
        min_x_mm: -d.length_x_mm / 2,
        min_y_mm: -d.width_y_mm / 2,
        min_z_mm: 0,
        max_x_mm: d.length_x_mm / 2,
        max_y_mm: d.width_y_mm / 2,
        max_z_mm: d.height_z_mm,
        ...d,
      });
      const hasPose = String(found.pose_source || "none") !== "none";
      const posedDims = hasPose
        ? {
            length_x_mm: Number(found.upright_length_mm ?? rawDims.length_x_mm),
            width_y_mm: Number(found.upright_width_mm ?? rawDims.width_y_mm),
            height_z_mm: Number(found.upright_height_mm ?? rawDims.height_z_mm),
          }
        : rawDims;
      return {
        unit: "mm",
        file_path: sourcePath,
        filename: String(found.source_filename),
        file_format: "stl",
        format_variant: "stl_binary",
        file_size_bytes: 140016,
        vertex_count: 1500,
        face_count: 2800,
        scale_factor: Number(found.unit_scale_factor ?? 1.0),
        raw_bbox_mm: mkBbox(rawDims),
        raw_scaled_bbox_mm: mkBbox(rawDims),
        bbox_mm: mkBbox(posedDims),
        pose_rotation_deg: hasPose
          ? [
              Number(found.pose_rotation_x_deg ?? 0),
              Number(found.pose_rotation_y_deg ?? 0),
              Number(found.pose_rotation_z_deg ?? 0),
            ]
          : [0, 0, 0],
        pose_applied: hasPose,
        unit_check: {
          status: "ok",
          severity: "ok",
          suspected_unit: "mm",
          suggested_scale_factor: 1.0,
          reason_code: "OK_MM",
          title: "单位校验正常（毫米 mm）",
          message: `包围盒尺寸 ${rawDims.length_x_mm} × ${rawDims.width_y_mm} × ${rawDims.height_z_mm} mm 处于合理毫米范围内。`,
          options: [],
        },
        preview_mesh: makePreviewMesh(posedDims.length_x_mm, posedDims.width_y_mm, posedDims.height_z_mm),
      };
    }

    function makeProjectRecord(t: Record<string, unknown>) {
      const pid = Number(t.capture_project_id ?? 0);
      const ov = projectOverrides[pid] ?? {};
      return {
        id: pid,
        name: `${String(t.task_code || "")} ${String(t.artifact_name || "")}`.trim(),
        photo_path: null,
        photo_filename: null,
        photo_width_px: null,
        photo_height_px: null,
        calibration_p1_x_px: null,
        calibration_p1_y_px: null,
        calibration_p2_x_px: null,
        calibration_p2_y_px: null,
        calibration_length_mm: null,
        px_per_mm: null,
        threshold_value: 128,
        foreground_mode: "auto",
        offset_mm: ov.offset_mm ?? 2.0,
        tolerance_mm: 0.5,
        contour_result_json: null,
        manual_control_points_json: null,
        show_base_contour: true,
        show_offset_contour: true,
        show_bbox: true,
        edit_nodes_mode: false,
        calibration_mode: "auto",
        board_preset: "A4",
        marker_center_dx_mm: 240,
        marker_center_dy_mm: 150,
        rectified_photo_path: null,
        rectified_width_px: null,
        rectified_height_px: null,
        calibration_params_json: null,
        layer_design_json: ov.layer_design_json ?? null,
        nesting_design_json: ov.nesting_design_json ?? null,
        front_photo_path: null,
        front_photo_filename: null,
        front_photo_width_px: null,
        front_photo_height_px: null,
        side_photo_path: null,
        side_photo_filename: null,
        side_photo_width_px: null,
        side_photo_height_px: null,
        three_view_json: ov.three_view_json ?? null,
        created_at: now,
        updated_at: now,
      };
    }

    function makeTaskDetail(t: Record<string, unknown>) {
      return {
        task: t,
        project: makeProjectRecord(t),
        material: null,
        equipment: null,
        trial_fittings: [],
        audit_logs: [],
        versions: [t],
      };
    }

    function makeScanSlicePlan(
      model: Record<string, unknown>,
      thickness: number,
      gap: number,
      tolerance: number
    ) {
      const hasPose = String(model.pose_source || "none") !== "none";
      const baseL = Number(hasPose ? (model.upright_length_mm ?? model.length_x_mm) : model.length_x_mm);
      const baseW = Number(hasPose ? (model.upright_width_mm ?? model.width_y_mm) : model.width_y_mm);
      const height = Number(hasPose ? (model.upright_height_mm ?? model.height_z_mm) : model.height_z_mm);
      const layerCount = Math.max(1, Math.ceil(height / thickness - 1e-9));
      const profile = [
        [0.0, 0.56],
        [0.08, 0.62],
        [0.24, 0.8],
        [0.47, 1.0],
        [0.66, 1.0],
        [0.74, 0.9],
        [0.855, 0.5],
        [0.935, 0.32],
        [1.0, 0.42],
      ];
      const factorAt = (t: number) => {
        if (t <= profile[0][0]) return profile[0][1];
        for (let i = 1; i < profile.length; i++) {
          if (t <= profile[i][0]) {
            const [t0, f0] = profile[i - 1];
            const [t1, f1] = profile[i];
            return f0 + ((t - t0) / Math.max(t1 - t0, 1e-9)) * (f1 - f0);
          }
        }
        return profile[profile.length - 1][1];
      };
      const circlePts = (rx: number, ry: number): [number, number][] => {
        const pts: [number, number][] = [];
        const n = 48;
        for (let i = 0; i < n; i++) {
          const a = (2 * Math.PI * i) / n;
          pts.push([Number((rx * Math.cos(a)).toFixed(3)), Number((ry * Math.sin(a)).toFixed(3))]);
        }
        return pts;
      };
      const layers = Array.from({ length: layerCount }, (_, idx) => {
        const z0 = idx * thickness;
        const z1 = Math.min((idx + 1) * thickness, height);
        const mid = (z0 + Math.min((idx + 1) * thickness, height)) / 2;
        const f = factorAt(height > 0 ? mid / height : 0);
        const secRx = (baseL / 2) * f;
        const secRy = (baseW / 2) * f;
        const outRx = secRx + gap;
        const outRy = secRy + gap;
        const w = Number((outRx * 2).toFixed(3));
        const h = Number((outRy * 2).toFixed(3));
        const secW = Number((secRx * 2).toFixed(3));
        const secH = Number((secRy * 2).toFixed(3));
        const polyline = circlePts(outRx, outRy);
        const sectionPolyline = circlePts(secRx, secRy);
        return {
          layer_index: idx + 1,
          layer_code: `L${idx + 1}`,
          z_start_mm: Number(z0.toFixed(4)),
          z_end_mm: Number(((idx + 1) * thickness).toFixed(4)),
          thickness_mm: thickness,
          scale_ratio: 1,
          scale_x_ratio: 1,
          scale_y_ratio: 1,
          scale_source: "scan_slice",
          offset_mm: gap,
          bbox_mm: {
            min_x_mm: -outRx,
            min_y_mm: -outRy,
            max_x_mm: outRx,
            max_y_mm: outRy,
            width_mm: w,
            height_mm: h,
          },
          area_mm2: Number((Math.PI * outRx * outRy).toFixed(3)),
          perimeter_mm: Number((2 * Math.PI * Math.hypot(outRx, outRy)).toFixed(3)),
          raw_vertex_count: polyline.length,
          polyline_mm: polyline,
          bezier_segments_mm: [],
          support_blocks: [],
          section_polyline_mm: sectionPolyline,
          section_bbox_mm: {
            min_x_mm: -secRx,
            min_y_mm: -secRy,
            max_x_mm: secRx,
            max_y_mm: secRy,
            width_mm: secW,
            height_mm: secH,
          },
          section_bezier_segments_mm: [],
          slice_sample_count: 7,
          is_multi_component: false,
          warning: null,
        };
      });
      const total = Number((layerCount * thickness).toFixed(4));
      return {
        unit: "mm",
        slice_source: "scan_slice",
        artifact_height_mm: Number(height.toFixed(4)),
        sheet_thickness_mm: thickness,
        layer_count: layerCount,
        total_liner_height_mm: total,
        height_excess_mm: Number(Math.max(0, total - height).toFixed(4)),
        default_offset_mm: gap,
        tolerance_mm: tolerance,
        profile_applied: false,
        profile_mode: null,
        profile_fallback_reason: null,
        model_filename: String(model.source_filename || "scan_model.stl"),
        model_bbox_mm: {
          min_x_mm: -baseL / 2,
          min_y_mm: -baseW / 2,
          min_z_mm: 0,
          max_x_mm: baseL / 2,
          max_y_mm: baseW / 2,
          max_z_mm: height,
          length_x_mm: baseL,
          width_y_mm: baseW,
          height_z_mm: height,
        },
        pose_rotation_deg: [
          Number(model.pose_rotation_x_deg ?? 0),
          Number(model.pose_rotation_y_deg ?? 0),
          Number(model.pose_rotation_z_deg ?? 0),
        ],
        pose_applied: hasPose,
        cavity_policy: "outer_envelope_only",
        multi_component_layers: [],
        multi_component_warning: false,
        warnings: ["轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。"],
        layers,
      };
    }

    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {
      invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
        switch (cmd) {
          case "get_app_info":
            return {
              product_name: "PackStudio",
              version: "1.0.0",
              target_os: "macos",
              target_arch: "aarch64",
              sidecar_mode: "dev_venv",
              sidecar_path: "/mock/sidecar",
              db_path: "/mock/packstudio.db",
              photos_dir: "/mock/photos",
              trial_photos_dir: "/mock/trials",
            };
          case "get_sidecar_version":
            return {
              service: "packstudio-sidecar",
              version: "1.0.0",
              protocol_version: 1,
              python_version: "3.13.17",
              pid: 4321,
              unit: "mm",
            };
          case "get_db_status":
            return {
              db_path: "/mock/packstudio.db",
              sqlite_version: "3.54.1",
              schema_version: 16,
              applied_migrations: 16,
            };
          case "get_workspace_session":
            return {
              active_tab: "tasks",
              selected_task_id: 1,
              active_capture_project_id: 101,
              task_draft_json: null,
            };
          case "save_workspace_session":
          case "save_task_draft":
            return null;
          case "list_tasks":
            return tasks;
          case "get_task_detail": {
            const id = Number(args.id ?? args.taskId ?? 1);
            const found = tasks.find((t) => t.id === id) ?? tasks[0];
            return makeTaskDetail(found);
          }
          case "list_materials":
            return [];
          case "list_equipment":
            return [
              {
                id: 10,
                name: "振动刀-默认",
                equipment_type: "oscillating_knife",
                bed_length_mm: 2000,
                bed_width_mm: 1200,
                max_thickness_mm: 50,
                kerf_mm: 0.2,
                output_format: "dxf",
                status: "active",
                notes: "默认振动刀切割台",
                created_at: now,
                updated_at: now,
              },
            ];
          case "list_backups":
          case "list_nesting_batches":
          case "list_loading_plans":
          case "list_remnants":
            return [];
          case "get_backup_config":
            return {
              backup_dir: "",
              effective_backup_dir: "/mock/backups",
              default_backup_dir: "/mock/backups",
              pre_restore_dir: "/mock/pre_restore",
              auto_backup_enabled: true,
              retain_count: 7,
              last_auto_backup_at: null,
              last_auto_backup_date: null,
              last_backup_at: null,
              last_backup_path: null,
              last_backup_error: null,
            };
          case "get_rules_thresholds":
            return {
              gap_min_mm: 2,
              gap_max_mm: 15,
              remnant_min_mm: 200,
              height_mismatch_tolerance_mm: 0.5,
              common_edge_gap_mm: null,
              sheet_specs_mm: [[2000, 1200]],
            };
          case "get_scan_watch_config":
            return { ...watchConfig };
          case "save_scan_watch_config": {
            const inp = (args.input as Record<string, unknown>) || {};
            const dir = String(inp.watch_dir || "").trim();
            const en = Boolean(inp.enabled);
            watchConfig = {
              ...watchConfig,
              enabled: en,
              watch_dir: dir,
              dir_exists: dir.length > 0,
              is_running: en && dir.length > 0,
            };
            return { ...watchConfig };
          }
          case "pick_scan_watch_directory":
            return "/Users/studio/RevoScan_Exports";
          case "pick_scan_model_file":
            return nextPickedScanFile;
          case "inspect_scan_model_file": {
            const fp = String(args.filePath || "");
            const sf = Number(args.scaleFactor ?? 1.0);
            const tid = args.taskId !== null && args.taskId !== undefined ? Number(args.taskId) : null;
            const inspect = buildInspectForPath(fp, sf);
            const matching = scanModels
              .filter((m) => String(m.source_filename).toLowerCase() === inspect.filename.toLowerCase())
              .map((m) => ({
                id: m.id,
                task_id: m.task_id,
                task_code: "RP-POP4-001",
                artifact_name: "青花梅瓶",
                version_no: m.version_no,
                source_filename: m.source_filename,
                imported_at: m.imported_at,
              }));
            return {
              inspect,
              matching_models: matching,
              has_same_name_in_task: tid !== null && matching.some((m) => m.task_id === tid),
            };
          }
          case "import_demo_bottle_scan_model": {
            const taskId = Number(args.taskId);
            const inspect = buildInspectForPath("/mock/demo/POP4_演示瓶体_梅瓶.stl", 1.0);
            for (const m of scanModels) {
              if (m.task_id === taskId) m.is_active = false;
            }
            const ver = scanModels.filter((m) => m.task_id === taskId).length + 1;
            const rec = {
              id: nextModelId++,
              task_id: taskId,
              version_no: ver,
              is_active: true,
              source_filename: "POP4_演示瓶体_梅瓶.stl",
              source_path: "/mock/demo/POP4_演示瓶体_梅瓶.stl",
              stored_path: `/mock/app_data/scan_models/task_${taskId}_v${ver}.stl`,
              file_format: "stl",
              file_size_bytes: 160084,
              scanner_model: "POP 4",
              vertex_count: inspect.vertex_count,
              face_count: inspect.face_count,
              unit_scale_factor: 1.0,
              unit_note: "mm (演示瓶体预置 120×120×240 mm)",
              raw_length_x_mm: 120.0,
              raw_width_y_mm: 120.0,
              raw_height_z_mm: 240.0,
              length_x_mm: 120.0,
              width_y_mm: 120.0,
              height_z_mm: 240.0,
              bbox_min_x_mm: -60,
              bbox_min_y_mm: -60,
              bbox_min_z_mm: 0,
              bbox_max_x_mm: 60,
              bbox_max_y_mm: 60,
              bbox_max_z_mm: 240,
              is_demo: true,
              imported_at: now,
              updated_at: now,
            };
            scanModels.push(rec);
            return { model: rec, inspect };
          }
          case "import_task_scan_model": {
            const inp = (args.input as Record<string, unknown>) || {};
            const taskId = Number(inp.task_id);
            const fp = String(inp.file_path || "");
            const sf = Number(inp.scale_factor ?? 1.0);
            const conflictMode = String(inp.conflict_mode || "new_version");
            if (
              fp.endsWith("ornament_tilted.stl") ||
              fp.endsWith("bowl_squat.stl") ||
              fp.endsWith("irregular_figurine.stl")
            ) {
              const isBowl = fp.endsWith("bowl_squat.stl");
              const isFigurine = fp.endsWith("irregular_figurine.stl");
              for (const m of scanModels) {
                if (m.task_id === taskId) m.is_active = false;
              }
              const ver = scanModels.filter((m) => m.task_id === taskId).length + 1;
              const inspect = buildInspectForPath(fp, sf);
              const rec = {
                id: nextModelId++,
                task_id: taskId,
                version_no: ver,
                is_active: true,
                source_filename: isBowl
                  ? "bowl_squat.stl"
                  : isFigurine
                    ? "irregular_figurine.stl"
                    : "ornament_tilted.stl",
                source_path: fp,
                stored_path: `/mock/app_data/scan_models/task_${taskId}_v${ver}_${isBowl ? "bowl" : isFigurine ? "figurine" : "ornament"}.stl`,
                file_format: "stl",
                file_size_bytes: inspect.file_size_bytes,
                scanner_model: String(inp.scanner_model || "POP 4"),
                vertex_count: inspect.vertex_count,
                face_count: inspect.face_count,
                unit_scale_factor: sf,
                unit_note: String(inp.unit_note || "mm (原值)"),
                raw_length_x_mm: inspect.raw_bbox_mm.length_x_mm,
                raw_width_y_mm: inspect.raw_bbox_mm.width_y_mm,
                raw_height_z_mm: inspect.raw_bbox_mm.height_z_mm,
                length_x_mm: inspect.bbox_mm.length_x_mm,
                width_y_mm: inspect.bbox_mm.width_y_mm,
                height_z_mm: inspect.bbox_mm.height_z_mm,
                bbox_min_x_mm: inspect.bbox_mm.min_x_mm,
                bbox_min_y_mm: inspect.bbox_mm.min_y_mm,
                bbox_min_z_mm: inspect.bbox_mm.min_z_mm,
                bbox_max_x_mm: inspect.bbox_mm.max_x_mm,
                bbox_max_y_mm: inspect.bbox_mm.max_y_mm,
                bbox_max_z_mm: inspect.bbox_mm.max_z_mm,
                pose_rotation_x_deg: 0,
                pose_rotation_y_deg: 0,
                pose_rotation_z_deg: 0,
                pose_source: "none",
                upright_length_mm: null,
                upright_width_mm: null,
                upright_height_mm: null,
                pose_confirmed_at: null,
                is_demo: false,
                imported_at: now,
                updated_at: now,
              };
              scanModels.push(rec);
              return { model: rec, inspect };
            }
            const inspect = buildInspectForPath(fp, sf);
            for (const m of scanModels) {
              if (m.task_id === taskId) m.is_active = false;
            }
            const existingSame =
              conflictMode === "overwrite"
                ? scanModels.find(
                    (m) =>
                      m.task_id === taskId &&
                      String(m.source_filename).toLowerCase() === inspect.filename.toLowerCase()
                  )
                : undefined;
            if (existingSame) {
              existingSame.is_active = true;
              existingSame.unit_scale_factor = sf;
              existingSame.unit_note = String(inp.unit_note || "mm (原值)");
              existingSame.length_x_mm = inspect.bbox_mm.length_x_mm;
              existingSame.width_y_mm = inspect.bbox_mm.width_y_mm;
              existingSame.height_z_mm = inspect.bbox_mm.height_z_mm;
              existingSame.scanner_model = String(inp.scanner_model || "POP 4");
              return { model: existingSame, inspect };
            }
            const ver = scanModels.filter((m) => m.task_id === taskId).length + 1;
            const rec = {
              id: nextModelId++,
              task_id: taskId,
              version_no: ver,
              is_active: true,
              source_filename: inspect.filename,
              source_path: fp,
              stored_path: `/mock/app_data/scan_models/task_${taskId}_v${ver}_${inspect.filename}`,
              file_format: inspect.file_format,
              file_size_bytes: inspect.file_size_bytes,
              scanner_model: String(inp.scanner_model || "POP 4"),
              vertex_count: inspect.vertex_count,
              face_count: inspect.face_count,
              unit_scale_factor: sf,
              unit_note: String(inp.unit_note || "mm (原值)"),
              raw_length_x_mm: inspect.raw_bbox_mm.length_x_mm,
              raw_width_y_mm: inspect.raw_bbox_mm.width_y_mm,
              raw_height_z_mm: inspect.raw_bbox_mm.height_z_mm,
              length_x_mm: inspect.bbox_mm.length_x_mm,
              width_y_mm: inspect.bbox_mm.width_y_mm,
              height_z_mm: inspect.bbox_mm.height_z_mm,
              bbox_min_x_mm: inspect.bbox_mm.min_x_mm,
              bbox_min_y_mm: inspect.bbox_mm.min_y_mm,
              bbox_min_z_mm: inspect.bbox_mm.min_z_mm,
              bbox_max_x_mm: inspect.bbox_mm.max_x_mm,
              bbox_max_y_mm: inspect.bbox_mm.max_y_mm,
              bbox_max_z_mm: inspect.bbox_mm.max_z_mm,
              is_demo: false,
              imported_at: now,
              updated_at: now,
            };
            scanModels.push(rec);
            return { model: rec, inspect };
          }
          case "list_task_scan_models": {
            const taskId = Number(args.taskId);
            return scanModels
              .filter((m) => m.task_id === taskId)
              .sort((a, b) => Number(b.version_no) - Number(a.version_no))
              .map((m) => ({ ...m }));
          }
          case "load_scan_model_preview": {
            const modelId = Number(args.modelId);
            const found = scanModels.find((m) => m.id === modelId);
            if (!found) throw new Error("model not found");
            const inspect = makePosedInspectForRecord(found);
            return { model: { ...found }, inspect };
          }
          case "suggest_scan_model_pose": {
            const modelId = Number(args.modelId);
            const found = scanModels.find((m) => m.id === modelId);
            if (!found) throw new Error("model not found");
            return makeSuggestionForModel(found);
          }
          case "save_scan_model_pose": {
            const inp = (args.input as Record<string, unknown>) || {};
            const modelId = Number(inp.model_id);
            const found = scanModels.find((m) => m.id === modelId);
            if (!found) throw new Error("model not found");
            const angles: [number, number, number] = [
              Number(inp.rotation_x_deg ?? 0),
              Number(inp.rotation_y_deg ?? 0),
              Number(inp.rotation_z_deg ?? 0),
            ];
            const source = String(inp.source || "manual");
            const sourcePath = String(found.source_path || "");
            const isBowl = sourcePath.endsWith("bowl_squat.stl");
            const isFigurine = sourcePath.endsWith("irregular_figurine.stl");
            const isDemoBottle =
              sourcePath.includes("POP4_演示瓶体") || sourcePath.includes("/mock/demo/") || Boolean(found.is_demo);
            const rawDims = isBowl
              ? { length_x_mm: 180.0, width_y_mm: 180.0, height_z_mm: 60.0 }
              : isFigurine
                ? { length_x_mm: 170.0, width_y_mm: 130.0, height_z_mm: 150.0 }
                : isDemoBottle
                  ? { length_x_mm: 120.0, width_y_mm: 120.0, height_z_mm: 240.0 }
                  : { length_x_mm: 180.0, width_y_mm: 150.0, height_z_mm: 160.0 };
            const isZero = angles.every((a) => Math.abs(a) < 1e-6);
            let uprightDims = rawDims;
            if (!isZero) {
              if (isBowl) {
                uprightDims = { length_x_mm: 180.0, width_y_mm: 180.0, height_z_mm: 60.0 };
              } else if (isDemoBottle) {
                uprightDims = rawDims;
              } else if (source === "auto") {
                uprightDims = { length_x_mm: 120.0, width_y_mm: 90.0, height_z_mm: 170.0 };
              } else {
                uprightDims = { length_x_mm: 130.0, width_y_mm: 100.0, height_z_mm: 175.0 };
              }
            }
            found.pose_rotation_x_deg = angles[0];
            found.pose_rotation_y_deg = angles[1];
            found.pose_rotation_z_deg = angles[2];
            found.pose_source = source;
            found.upright_length_mm = uprightDims.length_x_mm;
            found.upright_width_mm = uprightDims.width_y_mm;
            found.upright_height_mm = uprightDims.height_z_mm;
            found.pose_confirmed_at = now;
            found.updated_at = now;
            const backfill = inp.backfill_task_dims !== false;
            const targetTask = tasks.find((t) => t.id === found.task_id);
            if (backfill && targetTask) {
              targetTask.length_mm = uprightDims.length_x_mm;
              targetTask.width_mm = uprightDims.width_y_mm;
              targetTask.height_mm = uprightDims.height_z_mm;
            }
            return {
              model: { ...found },
              inspect: makePosedInspectForRecord(found),
              dims_backfilled: backfill,
              task_dims_mm: backfill
                ? {
                    length_mm: uprightDims.length_x_mm,
                    width_mm: uprightDims.width_y_mm,
                    height_mm: uprightDims.height_z_mm,
                    model_mm: {
                      length_x_mm: uprightDims.length_x_mm,
                      width_y_mm: uprightDims.width_y_mm,
                      height_z_mm: uprightDims.height_z_mm,
                    },
                  }
                : null,
            };
          }
          case "apply_scan_model_three_point_pose": {
            const inp = (args.input as Record<string, unknown>) || {};
            const modelId = Number(inp.model_id);
            const found = scanModels.find((m) => m.id === modelId);
            if (!found) throw new Error("model not found");
            const pts = (inp.points_mm as Array<[number, number, number]>) || [];
            if (pts.length !== 3) throw new Error("三点定底面必须提供恰好 3 个点。");
            (window as unknown as Record<string, unknown>).__lastThreePointPoints = pts;
            const commit = inp.commit !== false;
            const sourcePath = String(found.source_path || "");
            const isBowl = sourcePath.endsWith("bowl_squat.stl");
            const isFigurine = sourcePath.endsWith("irregular_figurine.stl");
            const uprightDims = isBowl
              ? { length_x_mm: 180.0, width_y_mm: 180.0, height_z_mm: 60.0 }
              : isFigurine
                ? { length_x_mm: 110.0, width_y_mm: 80.0, height_z_mm: 185.0 }
                : { length_x_mm: 120.0, width_y_mm: 90.0, height_z_mm: 170.0 };
            const angles: [number, number, number] = isFigurine
              ? [-33.2, 21.4, 57.8]
              : [0.0, 0.0, 0.0];
            if (!commit) {
              return {
                model: { ...found },
                inspect: makePosedInspectForRecord(found),
                angles_deg: angles,
                plane_normal_current: [0.12, -0.08, -0.9896],
                triangle_area_mm2: 1420.5,
                dims_backfilled: false,
                task_dims_mm: null,
                after_bbox_mm: uprightDims,
              };
            }
            found.pose_rotation_x_deg = angles[0];
            found.pose_rotation_y_deg = angles[1];
            found.pose_rotation_z_deg = angles[2];
            found.pose_source = "manual";
            found.upright_length_mm = uprightDims.length_x_mm;
            found.upright_width_mm = uprightDims.width_y_mm;
            found.upright_height_mm = uprightDims.height_z_mm;
            found.pose_confirmed_at = now;
            found.updated_at = now;
            const backfill = inp.backfill_task_dims !== false;
            const targetTask = tasks.find((t) => t.id === found.task_id);
            if (backfill && targetTask) {
              targetTask.length_mm = uprightDims.length_x_mm;
              targetTask.width_mm = uprightDims.width_y_mm;
              targetTask.height_mm = uprightDims.height_z_mm;
            }
            return {
              model: { ...found },
              inspect: makePosedInspectForRecord(found),
              angles_deg: angles,
              plane_normal_current: [0.12, -0.08, -0.9896],
              triangle_area_mm2: 1420.5,
              dims_backfilled: backfill,
              task_dims_mm: backfill
                ? {
                    length_mm: uprightDims.length_x_mm,
                    width_mm: uprightDims.width_y_mm,
                    height_mm: uprightDims.height_z_mm,
                    model_mm: {
                      length_x_mm: uprightDims.length_x_mm,
                      width_y_mm: uprightDims.width_y_mm,
                      height_z_mm: uprightDims.height_z_mm,
                    },
                  }
                : null,
            };
          }
          case "reset_scan_model_pose": {
            const modelId = Number(args.modelId);
            const found = scanModels.find((m) => m.id === modelId);
            if (!found) throw new Error("model not found");
            const hadPose = String(found.pose_source || "none") !== "none";
            const oldDims = hadPose
              ? {
                  length_mm: Number(found.upright_length_mm ?? 0),
                  width_mm: Number(found.upright_width_mm ?? 0),
                  height_mm: Number(found.upright_height_mm ?? 0),
                }
              : null;
            found.pose_rotation_x_deg = 0;
            found.pose_rotation_y_deg = 0;
            found.pose_rotation_z_deg = 0;
            found.pose_source = "none";
            found.upright_length_mm = null;
            found.upright_width_mm = null;
            found.upright_height_mm = null;
            found.pose_confirmed_at = null;
            found.updated_at = now;
            let dimsRestored = false;
            const targetTask = tasks.find((t) => t.id === found.task_id);
            if (
              hadPose &&
              oldDims &&
              targetTask &&
              Math.abs(Number(targetTask.length_mm) - oldDims.length_mm) <= 0.5 &&
              Math.abs(Number(targetTask.width_mm) - oldDims.width_mm) <= 0.5 &&
              Math.abs(Number(targetTask.height_mm) - oldDims.height_mm) <= 0.5
            ) {
              targetTask.length_mm = Number(found.length_x_mm);
              targetTask.width_mm = Number(found.width_y_mm);
              targetTask.height_mm = Number(found.height_z_mm);
              dimsRestored = true;
            }
            return {
              model: { ...found },
              inspect: makePosedInspectForRecord(found),
              dims_restored: dimsRestored,
              task_dims_mm: dimsRestored
                ? {
                    length_mm: found.length_x_mm,
                    width_mm: found.width_y_mm,
                    height_mm: found.height_z_mm,
                  }
                : null,
            };
          }
          case "create_task_and_import_scan_model": {
            const inp = (args.input as Record<string, unknown>) || {};
            const fp = String(inp.file_path || "");
            const sf = Number(inp.scale_factor ?? 1.0);
            const inspect = buildInspectForPath(fp, sf);
            const newId = nextTaskId++;
            const newTask = {
              ...tasks[0],
              id: newId,
              task_uid: `uid-scan-${newId}`,
              task_group_uid: `grp-scan-${newId}`,
              artifact_name: String(inp.artifact_name || "新扫描文物"),
              task_code: String(inp.task_code || `RP-SCAN-${newId}`),
              length_mm: inspect.bbox_mm.length_x_mm,
              width_mm: inspect.bbox_mm.width_y_mm,
              height_mm: inspect.bbox_mm.height_z_mm,
              capture_project_id: 100 + newId,
              capture_mode: "scan",
              has_scan_model: true,
            };
            tasks.unshift(newTask);
            const rec = {
              id: nextModelId++,
              task_id: newId,
              version_no: 1,
              is_active: true,
              source_filename: inspect.filename,
              source_path: fp,
              stored_path: `/mock/app_data/scan_models/task_${newId}_v1_${inspect.filename}`,
              file_format: inspect.file_format,
              file_size_bytes: inspect.file_size_bytes,
              scanner_model: String(inp.scanner_model || "POP 4"),
              vertex_count: inspect.vertex_count,
              face_count: inspect.face_count,
              unit_scale_factor: sf,
              unit_note: String(inp.unit_note || "mm (原值)"),
              raw_length_x_mm: inspect.raw_bbox_mm.length_x_mm,
              raw_width_y_mm: inspect.raw_bbox_mm.width_y_mm,
              raw_height_z_mm: inspect.raw_bbox_mm.height_z_mm,
              length_x_mm: inspect.bbox_mm.length_x_mm,
              width_y_mm: inspect.bbox_mm.width_y_mm,
              height_z_mm: inspect.bbox_mm.height_z_mm,
              bbox_min_x_mm: inspect.bbox_mm.min_x_mm,
              bbox_min_y_mm: inspect.bbox_mm.min_y_mm,
              bbox_min_z_mm: inspect.bbox_mm.min_z_mm,
              bbox_max_x_mm: inspect.bbox_mm.max_x_mm,
              bbox_max_y_mm: inspect.bbox_mm.max_y_mm,
              bbox_max_z_mm: inspect.bbox_mm.max_z_mm,
              is_demo: false,
              imported_at: now,
              updated_at: now,
            };
            scanModels.push(rec);
            return { detail: makeTaskDetail(newTask), model: rec, inspect };
          }
          case "list_capture_projects":
            return tasks.map((t) => makeProjectRecord(t));
          case "get_task_by_capture_project": {
            const pid = Number(args.projectId ?? args.captureProjectId ?? 0);
            const found = tasks.find((t) => Number(t.capture_project_id) === pid);
            if (!found) return null;
            return {
              ...found,
              capture_mode: found.capture_mode ?? null,
              has_scan_model: scanModels.some((m) => m.task_id === found.id),
            };
          }
          case "set_task_capture_mode": {
            const id = Number(args.taskId ?? args.task_id);
            const mode = String(args.mode || "");
            const found = tasks.find((t) => t.id === id);
            if (!found) throw new Error("task not found");
            if (mode !== "photo" && mode !== "scan") throw new Error("bad capture mode");
            found.capture_mode = mode;
            (window as unknown as Record<string, unknown>).__mockCaptureMode = mode;
            return {
              ...found,
              has_scan_model: scanModels.some((m) => m.task_id === found.id),
            };
          }
          case "save_capture_project": {
            const inp = (args.input as Record<string, unknown>) || {};
            const pid = Number(inp.id ?? 0);
            const prev = projectOverrides[pid] ?? {};
            projectOverrides[pid] = {
              ...prev,
              layer_design_json:
                inp.layer_design_json !== undefined
                  ? (inp.layer_design_json as string | null)
                  : (prev.layer_design_json ?? null),
              nesting_design_json:
                inp.nesting_design_json !== undefined
                  ? (inp.nesting_design_json as string | null)
                  : (prev.nesting_design_json ?? null),
              offset_mm:
                inp.offset_mm !== undefined ? Number(inp.offset_mm) : (prev.offset_mm ?? 2.0),
              three_view_json:
                inp.three_view_json !== undefined
                  ? (inp.three_view_json as string | null)
                  : (prev.three_view_json ?? null),
            };
            const task = tasks.find((t) => Number(t.capture_project_id) === pid) ?? tasks[0];
            return makeProjectRecord(task);
          }
          case "list_calibration_presets":
            return [];
          case "check_design_rationality":
          case "check_task_rationality":
          case "check_tasks_rationality":
            return {
              unit: "mm",
              passed: true,
              blocks_finalize: false,
              red_count: 0,
              yellow_count: 0,
              items: [],
              summary: "检查通过（0 红 · 0 黄）。",
            };
          case "generate_scan_model_layer_plan": {
            const inp = (args.input as Record<string, unknown>) || {};
            const taskId = Number(inp.task_id);
            const task = tasks.find((t) => t.id === taskId) ?? tasks[0];
            const requestedId = inp.model_id !== null && inp.model_id !== undefined ? Number(inp.model_id) : null;
            const model =
              requestedId !== null
                ? scanModels.find((m) => m.id === requestedId)
                : scanModels.find((m) => m.task_id === taskId && m.is_active);
            if (!model) throw new Error("当前任务尚未导入三维扫描模型，请先在「扫描模型」页导入并摆正模型。");
            const thickness = Number(inp.sheet_thickness_mm);
            const gap = Number(inp.default_offset_mm ?? 0);
            const tolerance = Number(inp.tolerance_mm ?? 0.5);
            const plan = makeScanSlicePlan(model, thickness, gap, tolerance);
            const effectiveMaterialId =
              inp.material_id !== null && inp.material_id !== undefined
                ? Number(inp.material_id)
                : task.material_id !== null && task.material_id !== undefined
                  ? Number(task.material_id)
                  : null;
            if (effectiveMaterialId !== null) {
              task.material_id = effectiveMaterialId;
            }
            const pid = Number(task.capture_project_id);
            const design = {
              artifact_height_mm: plan.artifact_height_mm,
              material_id: effectiveMaterialId,
              sheet_thickness_mm: plan.sheet_thickness_mm,
              export_mode: "multi_layer",
              plan,
              selected_layer_index: 1,
              show_layer_preview: true,
            };
            projectOverrides[pid] = {
              ...(projectOverrides[pid] ?? {}),
              layer_design_json: JSON.stringify(design),
              offset_mm: gap,
            };
            task.has_layer_plan = true;
            task.updated_at = now;
            return {
              plan,
              material_id: effectiveMaterialId,
              project: makeProjectRecord(task),
            };
          }
          case "nest_layers": {
            const layers = (args.layers as Array<Record<string, unknown>>) || [];
            const sl = Number(args.sheetLengthMm || 1200);
            const sw = Number(args.sheetWidthMm || 1000);
            const margin = Number(args.marginMm || 10);
            const gap = Number(args.partGapMm || 10);
            let x = margin;
            const y = margin;
            let usedArea = 0;
            const parts = layers.map((lyr, idx) => {
              const bb = (lyr.bbox_mm as { width_mm: number; height_mm: number }) || {
                width_mm: 160,
                height_mm: 130,
              };
              const pw = bb.width_mm;
              const ph = bb.height_mm;
              const px = x;
              x += pw + gap;
              usedArea += pw * ph;
              return {
                layer_index: idx + 1,
                layer_code: String(lyr.layer_code || `L${idx + 1}`),
                sheet_index: 1,
                x_mm: px,
                y_mm: y,
                placed_width_mm: pw,
                placed_height_mm: ph,
                rotation_deg: 0,
                thickness_mm: Number(lyr.thickness_mm || 30),
                offset_mm: Number(lyr.offset_mm || 0),
                scale_ratio: Number(lyr.scale_ratio || 1),
                z_start_mm: Number(lyr.z_start_mm || 0),
                z_end_mm: Number(lyr.z_end_mm || 30),
                area_mm2: pw * ph,
                perimeter_mm: 2 * (pw + ph),
                bbox_mm: {
                  min_x_mm: px,
                  min_y_mm: y,
                  max_x_mm: px + pw,
                  max_y_mm: y + ph,
                  width_mm: pw,
                  height_mm: ph,
                },
                placed_polyline_mm: [
                  [px, y],
                  [px + pw, y],
                  [px + pw, y + ph],
                  [px, y + ph],
                ],
              };
            });
            const sheetArea = sl * sw;
            const util = Math.round((usedArea / sheetArea) * 1000) / 10;
            const collision = {
              passed: true,
              overlap_pair_count: 0,
              out_of_bounds_count: 0,
              min_clearance_mm: gap,
            };
            return {
              unit: "mm",
              sheet_length_mm: sl,
              sheet_width_mm: sw,
              margin_mm: margin,
              part_gap_mm: gap,
              kerf_mm: Number(args.kerfMm || 0),
              effective_gap_mm: gap,
              allow_rotation: true,
              total_layers: layers.length,
              placed_count: layers.length,
              unplaced_count: 0,
              sheet_count: 1,
              split_required: false,
              has_unplaced: false,
              total_sheet_area_mm2: sheetArea,
              total_contour_area_mm2: usedArea,
              total_bbox_area_mm2: usedArea,
              overall_utilization_pct: util,
              overall_bbox_utilization_pct: util,
              collision_check: collision,
              messages: [],
              unplaced_layers: [],
              sheets: [
                {
                  sheet_index: 1,
                  sheet_code: "S1",
                  sheet_length_mm: sl,
                  sheet_width_mm: sw,
                  sheet_area_mm2: sheetArea,
                  part_count: parts.length,
                  used_contour_area_mm2: usedArea,
                  used_bbox_area_mm2: usedArea,
                  utilization_pct: util,
                  bbox_utilization_pct: util,
                  collision_check: collision,
                  parts,
                },
              ],
            };
          }
          case "pick_job_sheet_pdf_path":
            return "/tmp/packstudio-scan-e2e-jobsheet.pdf";
          case "generate_job_sheet_pdf":
          case "export_task_job_sheet_pdf": {
            const designRaw = projectOverrides[Number(tasks[0].capture_project_id)]?.layer_design_json ?? "";
            let lc = 1;
            try {
              const parsed = JSON.parse(designRaw) as { plan?: { layer_count?: number } };
              lc = Number(parsed.plan?.layer_count ?? 1);
            } catch {
              lc = 1;
            }
            return {
              file_path: "/tmp/packstudio-scan-e2e-jobsheet.pdf",
              unit: "mm",
              page_count: 1,
              page_width_mm: 210,
              page_height_mm: 297,
              file_size_bytes: 42_500,
              task_code: String(tasks[0].task_code || "RP-POP4-001"),
              project_name: `${String(tasks[0].task_code || "")} ${String(tasks[0].artifact_name || "")}`,
              qr_content: `PACKSTUDIO:${String(tasks[0].task_code || "RP-POP4-001")}`,
              qr_module_count: 25,
              has_sample_photo: false,
              has_orientation_record: false,
              has_orientation_photo: false,
              support_block_count: 0,
              equipment_name: "振动刀-默认",
              material_name: "EPE-DEFAULT",
              material_unfinalized: true,
              layer_count: lc,
              sheet_count: 1,
              has_box_design: false,
              warnings: [],
              generated_at: now,
            };
          }
          case "pick_dxf_save_path":
            return "/tmp/packstudio-scan-e2e-layered.dxf";
          case "pick_dxf_export_directory":
            return "/tmp/packstudio-scan-e2e-dxf-dir";
          case "export_layered_dxf": {
            const layers = Array.isArray(args.layers)
              ? (args.layers as Array<Record<string, unknown>>)
              : [];
            const mode = String(args.exportMode || "multi_layer");
            const outPath = String(args.outputPath || "/tmp/packstudio-scan-e2e-layered.dxf");
            return {
              unit: "mm",
              export_mode: mode,
              primary_path: outPath,
              output_files: [outPath],
              layer_count: layers.length,
              artifact_height_mm: Number(args.artifactHeightMm ?? 240),
              sheet_thickness_mm: Number(args.sheetThicknessMm ?? 30),
              material_name: String(args.materialName || "EPE-DEFAULT"),
              material_status: String(args.materialStatus || "active"),
              material_unfinalized: false,
              total_raw_vertex_count: layers.length * 48,
              total_decimated_vertex_count: layers.length * 36,
              max_chord_error_mm: 0.042,
              max_bbox_error_mm: 0.015,
              layers: layers.map((l, idx) => ({
                layer_index: Number(l.layer_index ?? idx + 1),
                layer_code: String(l.layer_code ?? `L${idx + 1}`),
                bbox_mm: l.bbox_mm ?? { width_mm: 130, height_mm: 130 },
                offset_mm: Number(l.offset_mm ?? 5),
                scale_ratio: Number(l.scale_ratio ?? 1),
                raw_vertex_count: 48,
                decimated_vertex_count: 36,
              })),
            };
          }
          case "export_nested_dxf": {
            const nr = (args.nestingResult as Record<string, unknown>) || {};
            const outPath = String(args.outputPath || "/tmp/packstudio-scan-e2e-nested.dxf");
            return {
              unit: "mm",
              sheet_count: Number(nr.sheet_count ?? 1),
              primary_path: outPath,
              output_files: [outPath],
            };
          }
          case "pick_outsource_zip_path":
            return "/tmp/packstudio-scan-e2e-outsource.zip";
          case "export_outsource_package": {
            const outPath = String(args.outputPath || "/tmp/packstudio-scan-e2e-outsource.zip");
            return {
              file_path: outPath,
              unit: "mm",
              file_size_bytes: 98_400,
              dxf_files: ["RP-POP4-001_分层.dxf"],
              archive_entries: [
                "RP-POP4-001_分层.dxf",
                "RP-POP4-001_作业单.pdf",
                "material_bom.csv",
              ],
              material_name: "EPE-DEFAULT",
              material_unfinalized: false,
            };
          }
          default:
            return null;
        }
      },
    };
  });
}

test("3D Scan Import acceptance: demo bottle STL, >5mm warning, unit anomaly confirmation, point-cloud PLY, and watch folder modal", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await installScanTauriMock(page);
  await page.goto("/");

  // 1. Open task's「三维扫描」sub-tab & one-click import demo bottle STL
  await page.getByRole("button", { name: "三维扫描", exact: true }).click();
  await expect(page.getByTestId("task-scan-panel")).toBeVisible();

  await page.getByRole("button", { name: /一键导入演示瓶体 STL/ }).click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("120.0 × 120.0 × 240.0 mm");
  await expect(page.getByTestId("scan-model-meta")).toContainText("POP 4");
  await expect(page.getByTestId("scan-model-meta")).toContainText("POP4_演示瓶体_梅瓶.stl");

  // Height Z differs by +15.0 mm (>5mm) from task height 225.0 mm -> highlighted yellow!
  await expect(page.getByTestId("scan-dim-warn-pill")).toContainText("偏差超 5 mm");
  await expect(page.getByTestId("scan-dim-row-height")).toHaveClass(/row-warn/);
  await expect(page.getByTestId("scan-dim-row-length")).not.toHaveClass(/row-warn/);

  // Toggle wireframe / solid
  await page.getByRole("button", { name: "线框", exact: true }).click();
  await page.getByRole("button", { name: "实体", exact: true }).click();

  // 2. Unit-anomaly file (suspected meters): must warn explicitly and NOT silently rescale
  await page.evaluate(() => {
    (window as unknown as { __setMockPickedScanFile: (p: string) => void }).__setMockPickedScanFile(
      "/mock/revo/meter_vase.stl"
    );
  });
  await page.getByRole("button", { name: "导入 STL / OBJ / PLY" }).click();
  await expect(page.getByTestId("scan-unit-warning")).toContainText("疑似以「米 (m)」为单位导出");
  // Confirm button disabled until operator explicitly picks a scale option
  await expect(page.getByRole("button", { name: /请先点击上方换算选项确认单位/ })).toBeDisabled();

  // Click one-click ×1000 conversion & confirm import
  await page.getByRole("button", { name: /米 → 毫米 \(×1000\)/ }).click();
  await page.getByRole("button", { name: /确认导入并存入任务/ }).click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("meter_vase.stl");
  await expect(page.getByTestId("scan-notice-banner")).toContainText("120.0 × 120.0 × 240.0 mm");

  // 3. Point-cloud PLY must display explicit Revo Scan mesh prompt
  await page.evaluate(() => {
    (window as unknown as { __setMockPickedScanFile: (p: string) => void }).__setMockPickedScanFile(
      "/mock/revo/raw_cloud.ply"
    );
  });
  await page.getByRole("button", { name: "导入 STL / OBJ / PLY" }).click();
  await expect(page.getByTestId("scan-error-banner")).toContainText("Revo Scan");
  await expect(page.getByTestId("scan-error-banner")).toContainText("建网");

  // 4. Settings -> watch folder toggle & path persistence
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await expect(page.getByTestId("scan-watch-settings-card")).toBeVisible();
  await page.getByTestId("scan-watch-enabled-toggle").check();
  await page.getByRole("button", { name: "浏览目录…" }).first().click();
  await page.locator("#scan-watch-dir-input").fill("/Users/studio/RevoScan_Exports");
  await page.getByRole("button", { name: "保存监听设置" }).click();
  await expect(page.getByTestId("scan-watch-status-pill")).toContainText("监听中");

  // 5. Watch folder detects new model file -> popup allows importing to current task or new task
  await page.evaluate(() => {
    window.dispatchEvent(
      new CustomEvent("packstudio:scan-watch-detected", {
        detail: {
          file_path: "/Users/studio/RevoScan_Exports/new_scan_urn.stl",
          filename: "new_scan_urn.stl",
          file_format: "stl",
          file_size_bytes: 160084,
          modified_epoch_ms: Date.now(),
          event_kind: "created",
          matching_models: [],
        },
      })
    );
  });
  await expect(page.getByTestId("scan-watch-modal")).toBeVisible();
  await expect(page.getByTestId("scan-watch-modal")).toContainText("new_scan_urn.stl");
  await page.getByRole("button", { name: "导入到所选任务" }).click();
  await expect(page.getByTestId("scan-watch-modal")).toBeHidden();
  await expect(page.getByTestId("task-scan-panel")).toBeVisible();
  await expect(page.getByTestId("scan-model-meta")).toContainText("new_scan_urn.stl");

  // 6. Same-name file update -> popup offers Overwrite vs Save New Version
  await page.evaluate(() => {
    window.dispatchEvent(
      new CustomEvent("packstudio:scan-watch-detected", {
        detail: {
          file_path: "/Users/studio/RevoScan_Exports/new_scan_urn.stl",
          filename: "new_scan_urn.stl",
          file_format: "stl",
          file_size_bytes: 165000,
          modified_epoch_ms: Date.now(),
          event_kind: "updated",
          matching_models: [
            {
              id: 3,
              task_id: 1,
              task_code: "RP-POP4-001",
              artifact_name: "青花梅瓶（偏差核对测试）",
              version_no: 3,
              source_filename: "new_scan_urn.stl",
              imported_at: "2026-12-16 12:00:00",
            },
          ],
        },
      })
    );
  });
  await expect(page.getByTestId("scan-watch-modal")).toContainText("同名模型文件已更新");
  await expect(page.getByTestId("watch-conflict-choice")).toContainText("覆盖原模型");
  await expect(page.getByTestId("watch-conflict-choice")).toContainText("另存为新版本");
  await page.getByRole("button", { name: "覆盖导入到任务" }).click();
  await expect(page.getByTestId("scan-watch-modal")).toBeHidden();

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Scan model pose slice: auto suggestion preview, cancel no backfill, confirm backfill, manual 90 flip, reset restore, and squat bowl low confidence", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await installScanTauriMock(page);
  await page.goto("/");
  await page.getByRole("button", { name: "三维扫描", exact: true }).click();
  await expect(page.getByTestId("task-scan-panel")).toBeVisible();

  // 1. Import tilted irregular ornament: raw orientation kept, no silent upright/backfill.
  await page.evaluate(() => {
    (window as unknown as { __setMockPickedScanFile: (p: string) => void }).__setMockPickedScanFile(
      "/mock/revo/ornament_tilted.stl"
    );
  });
  await page.getByRole("button", { name: "导入 STL / OBJ / PLY" }).click();
  await expect(page.getByTestId("scan-pending-import")).toContainText("ornament_tilted.stl");
  await page.getByRole("button", { name: /确认导入并存入任务/ }).click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("ornament_tilted.stl");
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("未摆正");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(1)).toHaveText("180.0");
  // Task dims were not backfilled on import.
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(2)).toHaveText("120.0");

  // 2. Auto upright is suggestion-only: preview before/after bbox + confidence.
  await page.getByTestId("scan-auto-upright-btn").click();
  const suggestion = page.getByTestId("scan-pose-suggestion");
  await expect(suggestion).toBeVisible();
  await expect(page.getByTestId("scan-pose-confidence")).toContainText("高置信度");
  await expect(page.getByTestId("scan-suggestion-before")).toContainText(
    "180.0 × 150.0 × 160.0 mm"
  );
  await expect(page.getByTestId("scan-suggestion-after")).toContainText(
    "120.0 × 90.0 × 170.0 mm"
  );
  await expect(page.getByTestId("scan-suggestion-shrink")).toContainText("包围盒体积缩小");
  await expect(page.getByTestId("scan-suggestion-angles")).toContainText("X 12.5° / Y -8.0° / Z 25.0°");
  await expect(page.getByTestId("scan-suggestion-notes")).toContainText("仅在确认后写入数据库");
  // Still not saved while previewing.
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("未摆正");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(2)).toHaveText("120.0");

  // 3. Cancel suggestion -> no DB change, no backfill.
  await page.getByTestId("scan-cancel-suggestion-btn").click();
  await expect(suggestion).toHaveCount(0);
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已取消自动摆正建议");
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("未摆正");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(1)).toHaveText("180.0");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(2)).toHaveText("120.0");

  // 4. Auto upright -> confirm -> saves pose and backfills task dims.
  await page.getByTestId("scan-auto-upright-btn").click();
  await expect(suggestion).toBeVisible();
  await page.getByTestId("scan-confirm-suggestion-btn").click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已确认自动摆正姿态");
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已回填任务");
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("自动建议（已确认）");
  await expect(page.getByTestId("scan-meta-upright-dims")).toContainText(
    "120.0 × 90.0 × 170.0 mm"
  );
  await expect(page.getByTestId("scan-meta-pose-angles")).toContainText(
    "X 12.5° / Y -8.0° / Z 25.0°"
  );
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(1)).toHaveText("120.0");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(2)).toHaveText("120.0");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(1)).toHaveText("170.0");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(2)).toHaveText("170.0");
  await expect(page.getByTestId("scan-dim-warn-pill")).toHaveCount(0);

  // 5. Manual fine-tune: 90° flip shortcut updates preview live, save writes manual source.
  await page.getByTestId("scan-flip-x-plus").click();
  await expect(page.getByTestId("scan-pose-dirty-hint")).toBeVisible();
  await expect(page.getByTestId("scan-angle-x")).toHaveValue("102.5");
  await page.getByTestId("scan-save-manual-pose-btn").click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已保存手动姿态");
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已回填任务");
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("手动微调");
  await expect(page.getByTestId("scan-meta-pose-angles")).toContainText("X 102.5°");
  await expect(page.getByTestId("scan-meta-upright-dims")).toContainText(
    "130.0 × 100.0 × 175.0 mm"
  );
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(1)).toHaveText("130.0");

  // 6. Reset pose -> pose cleared, bbox restored to raw, task dims restored (matched old upright dims).
  await page.getByTestId("scan-reset-pose-btn").click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已重置姿态为原始导入方向");
  await expect(page.getByTestId("scan-notice-banner")).toContainText("任务尺寸已恢复");
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("未摆正");
  await expect(page.getByTestId("scan-meta-upright-dims")).toContainText("未摆正");
  await expect(page.getByTestId("scan-meta-pose-angles")).toContainText("X 0.0° / Y 0.0° / Z 0.0°");
  await expect(page.getByTestId("scan-angle-x")).toHaveValue("0");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(1)).toHaveText("180.0");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(2)).toHaveText("180.0");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(1)).toHaveText("160.0");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(2)).toHaveText("160.0");

  // 7. Squat bowl model: low confidence warning, stays flat (height 60, not stood up).
  await page.evaluate(() => {
    (window as unknown as { __setMockPickedScanFile: (p: string) => void }).__setMockPickedScanFile(
      "/mock/revo/bowl_squat.stl"
    );
  });
  await page.getByRole("button", { name: "导入 STL / OBJ / PLY" }).click();
  await expect(page.getByTestId("scan-pending-import")).toContainText("bowl_squat.stl");
  await page.getByRole("button", { name: /确认导入并存入任务/ }).click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("bowl_squat.stl");
  await page.getByTestId("scan-auto-upright-btn").click();
  await expect(page.getByTestId("scan-pose-suggestion")).toBeVisible();
  await expect(page.getByTestId("scan-pose-confidence")).toContainText("低置信度");
  const squatWarning = page.getByTestId("scan-squat-warning");
  await expect(squatWarning).toBeVisible();
  await expect(squatWarning).toContainText("矮宽器物");
  await expect(squatWarning).toContainText("人工确认");
  await expect(page.getByTestId("scan-suggestion-before")).toContainText(
    "180.0 × 180.0 × 60.0 mm"
  );
  await expect(page.getByTestId("scan-suggestion-after")).toContainText(
    "180.0 × 180.0 × 60.0 mm"
  );
  // Cancel leaves bowl pose/raw data untouched.
  await page.getByTestId("scan-cancel-suggestion-btn").click();
  await expect(page.getByTestId("scan-pose-suggestion")).toHaveCount(0);
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("未摆正");

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Three-point base plane pose: low-confidence auto suggests three-point, pick 3 points uprights irregular figurine with matching height", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await installScanTauriMock(page);
  await page.goto("/");
  await page.getByRole("button", { name: "三维扫描", exact: true }).click();
  await expect(page.getByTestId("task-scan-panel")).toBeVisible();

  // Import irregular figurine (raw tilted AABB 170×130×150 mm), no silent pose/backfill.
  await page.evaluate(() => {
    (window as unknown as { __setMockPickedScanFile: (p: string) => void }).__setMockPickedScanFile(
      "/mock/revo/irregular_figurine.stl"
    );
  });
  await page.getByRole("button", { name: "导入 STL / OBJ / PLY" }).click();
  await expect(page.getByTestId("scan-pending-import")).toContainText("irregular_figurine.stl");
  await page.getByRole("button", { name: /确认导入并存入任务/ }).click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("irregular_figurine.stl");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(1)).toHaveText("170.0");

  // Auto suggestion retained, low confidence -> guides user to three-point method by default.
  await page.getByTestId("scan-auto-upright-btn").click();
  await expect(page.getByTestId("scan-pose-suggestion")).toBeVisible();
  await expect(page.getByTestId("scan-pose-confidence")).toContainText("低置信度");
  await expect(page.getByTestId("scan-three-point-guidance")).toBeVisible();
  await expect(page.getByTestId("scan-three-point-guidance")).toContainText("建议改用「三点定底面」");
  await expect(page.getByTestId("scan-suggestion-three-point-btn")).toContainText("改用三点定底面");
  await expect(page.getByTestId("scan-confirm-suggestion-btn")).toContainText("需人工确认");

  // Follow guidance -> enters three-point picking mode without saving anything yet.
  await page.getByTestId("scan-suggestion-three-point-btn").click();
  await expect(page.getByTestId("scan-pose-suggestion")).toHaveCount(0);
  await expect(page.getByTestId("scan-three-point-panel")).toBeVisible();
  await expect(page.getByTestId("scan-three-point-count")).toContainText("已选 0 / 3");
  await expect(page.getByTestId("scan-pick-hint")).toContainText("点选底面第 1/3 个点");
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("未摆正");

  const canvas = page.getByTestId("scan-3d-canvas");
  await expect(canvas).toBeVisible();
  await canvas.scrollIntoViewIfNeeded();
  const box = await canvas.boundingBox();
  expect(box).not.toBeNull();
  if (!box) return;
  const cx = box.x + box.width / 2;
  const cy = box.y + box.height / 2;

  // A click that misses the surface still snaps to the nearest point on the model.
  let snapped = false;
  for (let x = 6; x < box.width / 2; x += 6) {
    await page.mouse.click(box.x + x, cy);
    const kind = await canvas.getAttribute("data-last-pick");
    const countText = await page.getByTestId("scan-three-point-count").innerText();
    if (countText.includes("1 / 3")) {
      expect(kind).toBe("snap");
      snapped = true;
      break;
    }
  }
  expect(snapped).toBe(true);
  await page.getByTestId("scan-three-point-undo-btn").click();
  await expect(page.getByTestId("scan-three-point-count")).toContainText("已选 0 / 3");

  // Dragging the view must not add a point.
  await page.mouse.move(cx, cy);
  await page.mouse.down();
  await page.mouse.move(cx + 90, cy + 36, { steps: 8 });
  await page.mouse.up();
  await expect(page.getByTestId("scan-three-point-count")).toContainText("已选 0 / 3");

  await page.mouse.click(cx, cy);
  await expect(page.getByTestId("scan-three-point-count")).toContainText("已选 1 / 3");
  await expect(page.getByTestId("scan-picked-points")).toContainText("点 1");
  await page.mouse.click(cx + 24, cy + 12);
  await expect(page.getByTestId("scan-three-point-count")).toContainText("已选 2 / 3");
  await page.mouse.click(cx - 22, cy + 14);

  // 3 points preview the upright result and do not save until confirmed.
  await expect(page.getByTestId("scan-three-point-compare")).toBeVisible();
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("未摆正");
  await page.getByTestId("scan-three-point-apply-btn").click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已按三点定底面扶正");
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已回填任务");
  await expect(page.getByTestId("scan-three-point-panel")).toHaveCount(0);
  await expect(page.getByTestId("scan-meta-pose-source")).toContainText("手动微调");
  await expect(page.getByTestId("scan-meta-upright-dims")).toContainText(
    "110.0 × 80.0 × 185.0 mm"
  );
  await expect(page.getByTestId("scan-meta-pose-angles")).toContainText(
    "X -33.2° / Y 21.4° / Z 57.8°"
  );
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(1)).toHaveText("110.0");
  await expect(page.getByTestId("scan-dim-row-length").locator("td").nth(2)).toHaveText("110.0");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(1)).toHaveText("185.0");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(2)).toHaveText("185.0");
  await expect(page.getByTestId("scan-dim-warn-pill")).toHaveCount(0);

  const picked = await page.evaluate(
    () => (window as unknown as { __lastThreePointPoints?: number[][] }).__lastThreePointPoints
  );
  expect(Array.isArray(picked)).toBe(true);
  expect(picked?.length).toBe(3);
  for (const p of picked ?? []) {
    expect(p.length).toBe(3);
    for (const v of p) expect(Number.isFinite(v)).toBe(true);
  }

  // Reset restores raw orientation and task raw dims (matched prior upright dims).
  await page.getByTestId("scan-reset-pose-btn").click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已重置姿态为原始导入方向");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(1)).toHaveText("150.0");
  await expect(page.getByTestId("scan-dim-row-height").locator("td").nth(2)).toHaveText("150.0");

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Scan mesh slicing acceptance: demo bottle pose -> generate 8-layer design -> layer preview -> nesting -> job sheet export", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await installScanTauriMock(page);
  await page.goto("/");

  // 1. Open task「三维扫描」-> import demo bottle -> auto upright -> confirm pose & backfill.
  await page.getByRole("button", { name: "三维扫描", exact: true }).click();
  await expect(page.getByTestId("task-scan-panel")).toBeVisible();
  await page.getByRole("button", { name: /一键导入演示瓶体 STL/ }).click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("120.0 × 120.0 × 240.0 mm");

  await page.getByTestId("scan-auto-upright-btn").click();
  await expect(page.getByTestId("scan-pose-suggestion")).toBeVisible();
  await page.getByTestId("scan-confirm-suggestion-btn").click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已确认自动摆正姿态");
  await expect(page.getByTestId("scan-meta-upright-dims")).toContainText("120.0 × 120.0 × 240.0 mm");

  // 2. Slice design card: default material inherits task binding, 30 mm thickness -> 8 layers, gap 5 mm.
  await expect(page.getByTestId("scan-slice-card")).toBeVisible();
  await expect(page.getByTestId("scan-slice-hint")).toContainText("8 层");
  await page.getByTestId("scan-slice-thickness-input").fill("30");
  await page.getByTestId("scan-slice-gap-input").fill("5");
  await expect(page.getByTestId("scan-slice-hint")).toContainText("8 层");
  await page.getByTestId("scan-generate-layer-plan-btn").click();

  // 3. Automatically jumps to「取型」layer page with per-layer contour vs model section preview.
  await expect(page.getByRole("tab", { name: "取型", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("scan-layer-preview")).toBeVisible();
  await expect(page.getByTestId("scan-layer-plan-banner")).toContainText("8 层");
  await expect(page.getByTestId("scan-layer-preview")).toContainText("共 8 层");
  for (let i = 1; i <= 8; i++) {
    await expect(page.getByTestId(`scan-layer-chip-L${i}`)).toBeVisible();
    await expect(page.getByTestId(`layer-row-L${i}`)).toBeVisible();
  }

  // 4. Per-layer comparison: L5 max outline = 120 + 2*5 = 130 mm vs 120 mm model section.
  await page.getByTestId("scan-layer-chip-L5").click();
  await expect(page.getByTestId("scan-layer-section-dims")).toContainText("120.00 × 120.00 mm");
  await expect(page.getByTestId("scan-layer-contour-dims")).toContainText("130.00 × 130.00 mm");
  await expect(page.getByTestId("layer-row-L5")).toContainText("扫描切片");

  // 5. Existing nesting flow consumes the generated layer plan (8 task layers on sheet).
  await page.getByRole("button", { name: /执行整板排版/ }).click();
  await expect(page.getByTestId("scan-layer-preview")).toBeVisible();
  await expect(page.locator(".nesting-result-box")).toContainText("8/8");
  await expect(page.locator(".nesting-result-box")).toContainText("0 重叠");
  await expect(page.locator(".sheet-preview-svg")).toContainText("L1");
  await expect(page.locator(".sheet-preview-svg")).toContainText("L8");

  // 6. Existing job sheet PDF export works for scan-slice layers (no photo contour required).
  await page.getByRole("button", { name: /导出作业单 PDF（一页一任务）/ }).click();
  await expect(page.locator("body")).toContainText("packstudio-scan-e2e-jobsheet.pdf");

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Capture page modes stay exclusive, keep scan data, and default the slice gap to 5 mm", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 960 });
  await installScanTauriMock(page);
  await page.goto("/");
  await expect(page.locator(".startup-splash")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "包装设计任务" })).toBeVisible();
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await expect(page.getByTestId("capture-mode-bar")).toBeVisible();

  // 1. Photo mode: 3-view thumbnail cards + independent approx-3D zone + left-canvas right-inspector workbench.
  await expect(page.getByTestId("capture-mode-photo")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("photo-mode-flow")).toBeVisible();
  await expect(page.getByTestId("card-view-top")).toBeVisible();
  await expect(page.getByTestId("card-view-front")).toBeVisible();
  await expect(page.getByTestId("card-view-side")).toBeVisible();
  await expect(page.getByTestId("approx-3d-section")).toBeVisible();
  await expect(page.getByTestId("capture-scan-view")).toBeHidden();
  await expect(page.getByRole("heading", { name: /标定与透视校正/ })).toBeVisible();
  const photoCols = await page.getByTestId("photo-view-cards").evaluate((el) =>
    getComputedStyle(el).gridTemplateColumns.split(" ").filter((part) => part && part !== "none").length
  );
  expect(photoCols).toBe(3);
  const workbenchCols = await page.locator(".photo-workbench").evaluate((el) =>
    getComputedStyle(el).gridTemplateColumns.split(" ").filter((part) => part && part !== "none").length
  );
  expect(workbenchCols).toBe(2);
  await page.screenshot({ path: "test-results/capture-photo-mode.png", animations: "disabled" });

  // 2. Switch to Scan mode: photo UI completely hidden; focused 3-step workbench starts at Step 1 Import.
  await page.getByTestId("capture-mode-scan").click();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toHaveCount(0);
  await expect(page.getByTestId("capture-mode-scan")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();
  await expect(page.getByTestId("photo-mode-flow")).toBeHidden();
  await expect(page.getByTestId("card-view-top")).toBeHidden();
  await expect(page.getByTestId("approx-3d-section")).toBeHidden();
  await expect(page.getByTestId("scan-step-bar")).toBeVisible();
  await expect(page.getByTestId("scan-step-import")).toHaveClass(/current/);
  await expect(page.getByTestId("scan-step-pose")).not.toHaveClass(/current|done/);
  await expect(page.getByTestId("scan-step-layers")).not.toHaveClass(/current|done/);
  await expect(page.getByTestId("scan-step-card-import")).toBeVisible();
  await expect(page.getByTestId("scan-step-card-pose")).toBeHidden();
  await page.screenshot({ path: "test-results/capture-scan-step1-import.png", animations: "disabled" });

  // 3. Import demo bottle -> automatically focuses Step 2 (Pose) with full 3D workbench & before/after comparison.
  await page.getByRole("button", { name: /一键导入演示瓶体 STL/ }).click();
  await expect(page.getByTestId("scan-model-meta")).toContainText("POP4_演示瓶体_梅瓶.stl");
  await expect(page.getByTestId("scan-step-import")).toHaveClass(/done/);
  await expect(page.getByTestId("scan-step-pose")).toHaveClass(/current/);
  await expect(page.getByTestId("scan-step-card-pose")).toBeVisible();
  await expect(page.getByTestId("scan-before-after")).toBeVisible();
  await expect(page.getByTestId("scan-step-card-import")).toBeHidden();
  await page.screenshot({ path: "test-results/capture-scan-step2-pose.png", animations: "disabled" });

  // 4. Enter Three-Point Picking mode -> floating top-center prompt & progress dots, then cancel cleanly.
  await page.getByTestId("scan-three-point-btn").click();
  await expect(page.getByTestId("scan-three-point-panel")).toBeVisible();
  await expect(page.getByTestId("scan-pick-hint")).toContainText("点选底面第 1/3 个点");
  await page.screenshot({ path: "test-results/capture-scan-step2-threepoint.png", animations: "disabled" });
  await page.getByTestId("scan-three-point-cancel-btn").click();
  await expect(page.getByTestId("scan-three-point-panel")).toHaveCount(0);

  // 5. Switch to Photo and back to Scan -> scan data preserved without loss.
  await page.getByTestId("capture-mode-photo").click();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toHaveCount(0);
  await expect(page.getByTestId("photo-mode-flow")).toBeVisible();
  await expect(page.getByTestId("capture-scan-view")).toBeHidden();
  await page.getByTestId("capture-mode-scan").click();
  await expect(page.getByTestId("scan-model-meta")).toContainText("POP4_演示瓶体_梅瓶.stl");

  // 6. Advance to Step 3 (Generate Layers): aligned 3-column inline form, default 5 mm gap.
  await page.getByTestId("scan-next-to-layers-btn").click();
  await expect(page.getByTestId("scan-step-layers")).toHaveClass(/current/);
  await expect(page.getByTestId("scan-slice-card")).toBeVisible();
  await expect(page.getByTestId("scan-slice-gap-input")).toHaveValue("5");
  await expect(page.getByTestId("scan-slice-hint")).toContainText("间隙 5 mm");
  const formCols = await page.locator(".slice-form-grid").evaluate((el) =>
    getComputedStyle(el).gridTemplateColumns.split(" ").filter((part) => part && part !== "none").length
  );
  expect(formCols).toBe(3);
  const fieldCols = await page.locator(".slice-field").first().evaluate((el) =>
    getComputedStyle(el).gridTemplateColumns.split(" ").filter((part) => part && part !== "none").length
  );
  expect(fieldCols).toBe(2);

  await page.getByTestId("scan-generate-layer-plan-btn").click();
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已生成扫描切片分层设计");
  await expect(page.getByTestId("scan-step-layers")).toHaveClass(/done/);
  await expect(page.getByTestId("scan-next-steps-card")).toBeVisible();
  await expect(page.getByTestId("scan-layer-preview")).toBeVisible();
  await page.screenshot({ path: "test-results/capture-scan-step3-layers.png", animations: "disabled" });

  // 7. Switching mode after layers exist shows modal warning with layer source; cancel stays, confirm persists mode.
  await page.getByTestId("capture-mode-photo").click();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toBeVisible();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toContainText("已有分层来自「三维扫描」");
  await page.getByTestId("capture-mode-switch-cancel").click();
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();
  await expect(page.getByTestId("scan-model-meta")).toContainText("POP4_演示瓶体_梅瓶.stl");

  await page.getByTestId("capture-mode-photo").click();
  await page.getByTestId("capture-mode-switch-confirm").click();
  await expect(page.getByTestId("photo-mode-flow")).toBeVisible();
  await expect(page.getByTestId("capture-scan-view")).toBeHidden();
  await page.waitForFunction(
    () => (window as unknown as { __mockCaptureMode?: string }).__mockCaptureMode === "photo"
  );

  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await expect(page.getByTestId("capture-mode-photo")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("capture-scan-view")).toBeHidden();
  await expect(page.getByTestId("photo-mode-flow")).toBeVisible();

  await page.getByTestId("capture-mode-scan").click();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toContainText("已有分层来自「三维扫描」");
  await page.getByTestId("capture-mode-switch-confirm").click();
  await expect(page.getByTestId("scan-model-meta")).toContainText("POP4_演示瓶体_梅瓶.stl");
  await expect(page.getByTestId("scan-slice-gap-input")).toHaveValue("5");

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Scan 3-step focused workbench guides to nesting, task job sheet, and DXF export after slicing", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 960 });
  await installScanTauriMock(page);
  await page.goto("/");
  await expect(page.locator(".startup-splash")).toHaveCount(0);

  // 1. Capture -> 3D Scan: Step 1 Import -> Step 2 Auto Upright -> Step 3 Generate 8 Layers.
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByTestId("capture-mode-scan").click();
  await expect(page.getByTestId("scan-step-import")).toHaveClass(/current/);
  await expect(page.getByTestId("scan-step-pose")).toBeVisible();
  await expect(page.getByTestId("scan-step-layers")).toBeVisible();

  await page.getByRole("button", { name: /一键导入演示瓶体 STL/ }).click();
  await expect(page.getByTestId("scan-step-import")).toHaveClass(/done/);
  await expect(page.getByTestId("scan-step-pose")).toHaveClass(/current/);

  await page.getByTestId("scan-auto-upright-btn").click();
  await page.getByTestId("scan-confirm-suggestion-btn").click();
  await expect(page.getByTestId("scan-step-pose")).toHaveClass(/done/);

  await page.getByTestId("scan-next-to-layers-btn").click();
  await expect(page.getByTestId("scan-step-layers")).toHaveClass(/current/);
  await page.getByTestId("scan-generate-layer-plan-btn").click();
  await expect(page.getByTestId("scan-step-layers")).toHaveClass(/done/);

  // 2. Lightweight outcome bar: preview slices, quick DXF export, and direct navigation to Nesting & Task Job Sheet.
  await expect(page.getByTestId("scan-next-steps-card")).toBeVisible();
  await expect(page.getByTestId("scan-layer-preview")).toContainText("共 8 层");
  await page.getByTestId("scan-layer-chip-L5").click();
  await expect(page.getByTestId("scan-layer-contour-dims")).toContainText("130.00 × 130.00 mm");

  await page.getByTestId("scan-goto-nesting-btn").click();
  await expect(page.getByRole("tab", { name: "拼板批次", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );

  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByTestId("scan-step-layers").locator("button").click();
  await page.getByTestId("scan-goto-jobsheet-btn").click();
  await expect(page.getByRole("tab", { name: "任务", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  await expect(page.getByText("GB/T 23862 按重分档箱型建议")).toBeVisible();

  // 3. Workflow Guide still includes scan route and deep-links cleanly to Scan mode.
  await page.getByRole("tab", { name: "使用流程", exact: true }).click();
  await page.getByTestId("guide-route-scan").click();
  await expect(page.getByTestId("guide-route-scan")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("guide-step-chip-scan-pose").click();
  await page
    .locator(".spotlight-card")
    .getByRole("button", { name: /去「三维扫描」摆正模型/ })
    .click();
  await expect(page.getByRole("tab", { name: "取型", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  await expect(page.getByTestId("capture-mode-scan")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
