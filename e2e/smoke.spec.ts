import { expect, test, type Page } from "@playwright/test";

/**
 * End-to-end smoke suite covering PackStudio's release-critical flows:
 * 1. 启动 -> 顶栏 9 页签布局与逐页签切换
 * 2. 新建用户任务 -> 设置页「先备份清旧并导入演示数据」二次确认核对条数 -> 回执显示备份路径 & 旧任务清除 & 五状态演示链齐备
 * 3. 清除演示数据 -> 标准内置档案仍在 -> 重新导入演示数据
 * 4. 「使用流程」页 13 步引导 + 一键跳转演示任务实操
 * 5. 「外箱装载」调出多件多层演示装载单 -> 切换三维立体视图 (3D) -> 校验编号一致 / 按层隔离 / 无 WebGL 自动回退 2D 提示
 * 6. 打开设计 -> 导出作业单 PDF
 * Zero console errors / page errors required throughout.
 */
async function installTauriMock(
  page: Page,
  options: { disableWebGL?: boolean; failAutoCalibration?: boolean; posedScanModel?: boolean } = {}
): Promise<void> {
  await page.addInitScript(({ disableWebGL, failAutoCalibration, posedScanModel }) => {
    if (disableWebGL) {
      const origGetContext = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (
        type: string,
        ...rest: unknown[]
      ): RenderingContext | null {
        if (type === "webgl" || type === "webgl2" || type === "experimental-webgl") {
          return null;
        }
        return (origGetContext as (...args: unknown[]) => RenderingContext | null).call(
          this,
          type,
          ...rest
        );
      } as typeof HTMLCanvasElement.prototype.getContext;
    }

    // 1x1 transparent PNG bytes for demo photo rendering
    const TINY_PNG = [
      137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82, 0, 0, 0, 1, 0, 0, 0, 1, 8, 6,
      0, 0, 0, 31, 21, 196, 137, 0, 0, 0, 13, 73, 68, 65, 84, 120, 156, 99, 248, 255, 255, 63, 0,
      5, 254, 2, 254, 167, 53, 129, 132, 0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130,
    ];

    const now = "2026-12-15 14:00:00";

    function createStandardMaterials(): Record<string, unknown>[] {
      return [
        {
          id: 1,
          name: "无酸 EPE 珍珠棉",
          material_type: "cushion",
          grade: "EPE-AF-25",
          supplier: "标准内置档案（可编辑）",
          density_kg_m3: 25,
          thickness_specs_mm: [10, 20, 30, 50],
          ph_value: 7.0,
          unit_price_cny_m2: 88,
          report_no: "STD-PAT-EPE-01",
          report_valid_until: "2028-12-31",
          status: "active",
          created_at: now,
          updated_at: now,
        },
        {
          id: 2,
          name: "EPE-DEFAULT",
          material_type: "cushion",
          grade: "EPE-DEFAULT",
          supplier: "待定（内置未定版占位）",
          density_kg_m3: 25,
          thickness_specs_mm: [10, 20, 30, 50],
          ph_value: 7.0,
          unit_price_cny_m2: null,
          report_no: "PAT000001",
          report_valid_until: "2027-12-31",
          status: "draft",
          created_at: now,
          updated_at: now,
        },
        {
          id: 3,
          name: "无酸 EVA 泡棉",
          material_type: "cushion",
          grade: "EVA-AF-38",
          supplier: "标准内置档案（可编辑）",
          density_kg_m3: 38,
          thickness_specs_mm: [10, 20, 30],
          ph_value: 7.1,
          unit_price_cny_m2: 120,
          report_no: "STD-PAT-EVA-01",
          report_valid_until: "2028-12-31",
          status: "active",
          created_at: now,
          updated_at: now,
        },
        {
          id: 4,
          name: "酸性普通瓦楞纸板（禁用示例）",
          material_type: "box",
          grade: "ACID-CORR-BAN",
          supplier: "禁用警示示例",
          density_kg_m3: 180,
          thickness_specs_mm: [5, 10],
          ph_value: 5.2,
          unit_price_cny_m2: 18,
          report_no: "BANNED-ACIDIC",
          report_valid_until: "2026-01-01",
          status: "retired",
          created_at: now,
          updated_at: now,
        },
      ];
    }

    function createStandardEquipment(): Record<string, unknown>[] {
      return [
        {
          id: 1,
          name: "振动刀-默认",
          equipment_type: "oscillating_knife",
          model: "常见规格占位（未定版）",
          bed_length_mm: 2500,
          bed_width_mm: 1600,
          max_thickness_mm: 50,
          kerf_mm: 0.2,
          output_format: "dxf",
          status: "draft",
          created_at: now,
          updated_at: now,
        },
        {
          id: 2,
          name: "数控铣-默认",
          equipment_type: "cnc_mill",
          model: "常见规格占位（未定版）",
          bed_length_mm: 1300,
          bed_width_mm: 2500,
          max_thickness_mm: 80,
          kerf_mm: 3.0,
          output_format: "none",
          status: "draft",
          created_at: now,
          updated_at: now,
        },
        {
          id: 3,
          name: "激光切割机-默认",
          equipment_type: "laser",
          model: "常见规格占位（未定版）",
          bed_length_mm: 1600,
          bed_width_mm: 1000,
          max_thickness_mm: 20,
          kerf_mm: 0.15,
          output_format: "dxf",
          status: "draft",
          created_at: now,
          updated_at: now,
        },
        {
          id: 4,
          name: "外协-默认",
          equipment_type: "outsource",
          model: "外协加工占位（未定版）",
          bed_length_mm: 2000,
          bed_width_mm: 1200,
          max_thickness_mm: 50,
          kerf_mm: 0.3,
          output_format: "outsource_zip",
          status: "draft",
          created_at: now,
          updated_at: now,
        },
      ];
    }

    function createStandardCrates(): Record<string, unknown>[] {
      return [
        {
          id: 1,
          name: "标准木箱-小型",
          crate_type: "wooden_crate",
          inner_length_mm: 600,
          inner_width_mm: 500,
          inner_height_mm: 450,
          max_payload_kg: 80,
          tare_weight_kg: 18,
          status: "active",
          notes: "标准内置外箱规格",
          created_at: now,
          updated_at: now,
        },
        {
          id: 2,
          name: "标准木箱-中型",
          crate_type: "wooden_crate",
          inner_length_mm: 1000,
          inner_width_mm: 700,
          inner_height_mm: 650,
          max_payload_kg: 200,
          tare_weight_kg: 32,
          status: "active",
          notes: "标准内置外箱规格",
          created_at: now,
          updated_at: now,
        },
        {
          id: 3,
          name: "标准木箱-大型",
          crate_type: "wooden_crate",
          inner_length_mm: 1400,
          inner_width_mm: 900,
          inner_height_mm: 850,
          max_payload_kg: 400,
          tare_weight_kg: 52,
          status: "active",
          notes: "标准内置外箱规格",
          created_at: now,
          updated_at: now,
        },
        {
          id: 4,
          name: "航空减震箱-标准",
          crate_type: "flight_case",
          inner_length_mm: 1100,
          inner_width_mm: 750,
          inner_height_mm: 700,
          max_payload_kg: 220,
          tare_weight_kg: 38,
          status: "active",
          notes: "标准内置航空箱规格",
          created_at: now,
          updated_at: now,
        },
      ];
    }

    let materials = createStandardMaterials();
    let equipment = createStandardEquipment();
    let crates = createStandardCrates();
    const persistedTasks = window.sessionStorage.getItem("__ps_e2e_tasks__");
    const persistedProjects = window.sessionStorage.getItem("__ps_e2e_projects__");
    let tasks: Record<string, unknown>[] = persistedTasks ? JSON.parse(persistedTasks) : [];
    let projects: Record<string, unknown>[] = persistedProjects ? JSON.parse(persistedProjects) : [];
    function syncMockStorage(): void {
      window.sessionStorage.setItem("__ps_e2e_tasks__", JSON.stringify(tasks));
      window.sessionStorage.setItem("__ps_e2e_projects__", JSON.stringify(projects));
    }
    let batches: Record<string, unknown>[] = [];
    let remnants: Record<string, unknown>[] = [];
    let loadingPlans: Record<string, unknown>[] = [];
    let loadingPlanDetails: Record<number, Record<string, unknown>> = {};
    const backups: Record<string, unknown>[] = [];
    const invokedCommands: Array<{ cmd: string; args: Record<string, unknown> }> = [];

    let nextTaskId = tasks.reduce((m, t) => Math.max(m, Number(t.id || 0)), 0) + 1;
    let nextProjectId = projects.reduce((m, p) => Math.max(m, Number(p.id || 0)), 0) + 1;
    let demoImported = false;

    const storedWizardDraft = window.sessionStorage.getItem("__ps_e2e_wizard_draft__");
    const session: Record<string, unknown> = {
      active_tab: "wizard",
      selected_task_id: null,
      active_capture_project_id: null,
      task_draft_json: null,
      wizard_draft_json: storedWizardDraft || null,
    };

    function makeProject(
      id: number,
      name: string,
      withDemoGeometry = false,
      isThreeViewVase = false
    ): Record<string, unknown> {
      const poly: [number, number][] = [
        [20, 32],
        [220, 32],
        [220, 142],
        [20, 142],
      ];
      const offsetPoly: [number, number][] = [
        [15, 27],
        [225, 27],
        [225, 147],
        [15, 147],
      ];
      return {
        id,
        name,
        photo_path: withDemoGeometry ? "/tmp/ps-demo-flat.png" : null,
        photo_filename: withDemoGeometry ? "ps-demo-flat.png" : null,
        photo_width_px: withDemoGeometry ? 480 : null,
        photo_height_px: withDemoGeometry ? 360 : null,
        calibration_p1_x_px: withDemoGeometry ? 40 : null,
        calibration_p1_y_px: withDemoGeometry ? 336 : null,
        calibration_p2_x_px: withDemoGeometry ? 240 : null,
        calibration_p2_y_px: withDemoGeometry ? 336 : null,
        calibration_length_mm: withDemoGeometry ? 100 : null,
        px_per_mm: withDemoGeometry ? 2.0 : null,
        threshold_value: 128,
        foreground_mode: "auto",
        offset_mm: 5.0,
        tolerance_mm: 0.5,
        manual_control_points_json: null,
        contour_result_json: withDemoGeometry
          ? JSON.stringify({
              unit: "mm",
              image_width_px: 480,
              image_height_px: 360,
              image_width_mm: 240,
              image_height_mm: 180,
              px_per_mm: 2.0,
              base_px_per_mm: 2.0,
              height_compensation: null,
              threshold: 128,
              foreground_mode: "auto",
              resolved_foreground_mode: "dark",
              candidate_contour_count: 1,
              offset_mm: 5.0,
              tolerance_mm: 0.5,
              is_manual_edited: false,
              base_contour: {
                raw_point_count: 4,
                simplified_point_count: 4,
                max_error_mm: 0,
                area_mm2: 22000,
                perimeter_mm: 620,
                bbox_mm: {
                  min_x_mm: 20,
                  min_y_mm: 32,
                  max_x_mm: 220,
                  max_y_mm: 142,
                  width_mm: 200,
                  height_mm: 110,
                },
                obb_mm: { length_mm: 200, width_mm: 110, angle_deg: 0, corners_mm: poly },
                polyline_mm: poly,
                control_points_mm: poly,
                bezier_segments_mm: [],
              },
              offset_contour: {
                raw_point_count: 4,
                simplified_point_count: 4,
                max_error_mm: 0,
                area_mm2: 25200,
                perimeter_mm: 660,
                bbox_mm: {
                  min_x_mm: 15,
                  min_y_mm: 27,
                  max_x_mm: 225,
                  max_y_mm: 147,
                  width_mm: 210,
                  height_mm: 120,
                },
                obb_mm: { length_mm: 210, width_mm: 120, angle_deg: 0, corners_mm: offsetPoly },
                polyline_mm: offsetPoly,
                control_points_mm: offsetPoly,
                bezier_segments_mm: [],
              },
            })
          : null,
        calibration_mode: "manual",
        board_preset: "custom",
        marker_center_dx_mm: 100,
        marker_center_dy_mm: 0,
        rectified_photo_path: null,
        rectified_width_px: null,
        rectified_height_px: null,
        calibration_params_json: null,
        layer_design_json: withDemoGeometry
          ? JSON.stringify({
              artifact_height_mm: isThreeViewVase ? 195 : 8,
              material_id: 1,
              sheet_thickness_mm: isThreeViewVase ? 50 : 10,
              export_mode: "multi_layer",
              selected_layer_index: 1,
              show_layer_preview: true,
              plan: {
                unit: "mm",
                artifact_height_mm: isThreeViewVase ? 195 : 8,
                sheet_thickness_mm: isThreeViewVase ? 50 : 10,
                layer_count: isThreeViewVase ? 4 : 1,
                total_liner_height_mm: isThreeViewVase ? 200 : 10,
                height_excess_mm: isThreeViewVase ? 5 : 2,
                default_offset_mm: 5,
                tolerance_mm: 0.5,
                layers: (isThreeViewVase
                  ? [1.0, 0.88, 0.68, 0.46]
                  : [1.0]
                ).map((ratio, idx) => ({
                  layer_index: idx + 1,
                  layer_code: `L${idx + 1}`,
                  z_start_mm: idx * (isThreeViewVase ? 50 : 10),
                  z_end_mm: (idx + 1) * (isThreeViewVase ? 50 : 10),
                  thickness_mm: isThreeViewVase ? 50 : 10,
                  scale_ratio: ratio,
                  scale_x_ratio: ratio,
                  scale_y_ratio: ratio,
                  scale_source: isThreeViewVase ? "profile_auto" : "default",
                  offset_mm: 5,
                  bbox_mm: {
                    min_x_mm: 15,
                    min_y_mm: 27,
                    max_x_mm: 225,
                    max_y_mm: 147,
                    width_mm: Math.round(210 * ratio),
                    height_mm: Math.round(120 * ratio),
                  },
                  area_mm2: Math.round(25200 * ratio * ratio),
                  perimeter_mm: Math.round(660 * ratio),
                  raw_vertex_count: 4,
                  polyline_mm: offsetPoly,
                  bezier_segments_mm: [],
                  support_blocks: [],
                })),
              },
            })
          : null,
        nesting_design_json: null,
        three_view_json: isThreeViewVase
          ? JSON.stringify({
              front: {
                p1_px: [40, 310],
                p2_px: [40, 110],
                calibration_length_mm: 100,
                px_per_mm: 2.0,
                calibration_reference: "vertical_board",
                threshold_value: 128,
                foreground_mode: "auto",
                tolerance_mm: 0.5,
                contour_result: {
                  unit: "mm",
                  image_width_px: 480,
                  image_height_px: 360,
                  image_width_mm: 240,
                  image_height_mm: 180,
                  px_per_mm: 2.0,
                  threshold: 128,
                  foreground_mode: "auto",
                  resolved_foreground_mode: "dark",
                  candidate_contour_count: 1,
                  offset_mm: 0,
                  tolerance_mm: 0.5,
                  is_manual_edited: false,
                  base_contour: {
                    raw_point_count: 10,
                    simplified_point_count: 10,
                    max_error_mm: 0,
                    area_mm2: 14000,
                    perimeter_mm: 500,
                    bbox_mm: {
                      min_x_mm: 45,
                      min_y_mm: 35,
                      max_x_mm: 195,
                      max_y_mm: 155,
                      width_mm: 150,
                      height_mm: 120,
                    },
                    obb_mm: { length_mm: 150, width_mm: 120, angle_deg: 0, corners_mm: [] },
                    polyline_mm: [
                      [85.5, 35],
                      [154.5, 35],
                      [195, 155],
                      [45, 155],
                    ],
                    control_points_mm: [],
                    bezier_segments_mm: [],
                  },
                  offset_contour: {
                    raw_point_count: 4,
                    simplified_point_count: 4,
                    max_error_mm: 0,
                    area_mm2: 15000,
                    perimeter_mm: 520,
                    bbox_mm: {
                      min_x_mm: 45,
                      min_y_mm: 35,
                      max_x_mm: 195,
                      max_y_mm: 155,
                      width_mm: 150,
                      height_mm: 120,
                    },
                    obb_mm: { length_mm: 150, width_mm: 120, angle_deg: 0, corners_mm: [] },
                    polyline_mm: [
                      [85.5, 35],
                      [154.5, 35],
                      [195, 155],
                      [45, 155],
                    ],
                    control_points_mm: [],
                    bezier_segments_mm: [],
                  },
                },
                manual_control_points_mm: null,
                edit_nodes_mode: false,
              },
              side: {
                p1_px: [40, 310],
                p2_px: [40, 110],
                calibration_length_mm: 100,
                px_per_mm: 2.0,
                calibration_reference: "vertical_board",
                threshold_value: 128,
                foreground_mode: "auto",
                tolerance_mm: 0.5,
                contour_result: {
                  unit: "mm",
                  image_width_px: 480,
                  image_height_px: 360,
                  image_width_mm: 240,
                  image_height_mm: 180,
                  px_per_mm: 2.0,
                  threshold: 128,
                  foreground_mode: "auto",
                  resolved_foreground_mode: "dark",
                  candidate_contour_count: 1,
                  offset_mm: 0,
                  tolerance_mm: 0.5,
                  is_manual_edited: false,
                  base_contour: {
                    raw_point_count: 10,
                    simplified_point_count: 10,
                    max_error_mm: 0,
                    area_mm2: 14000,
                    perimeter_mm: 500,
                    bbox_mm: {
                      min_x_mm: 45,
                      min_y_mm: 35,
                      max_x_mm: 195,
                      max_y_mm: 155,
                      width_mm: 150,
                      height_mm: 120,
                    },
                    obb_mm: { length_mm: 150, width_mm: 120, angle_deg: 0, corners_mm: [] },
                    polyline_mm: [
                      [85.5, 35],
                      [154.5, 35],
                      [195, 155],
                      [45, 155],
                    ],
                    control_points_mm: [],
                    bezier_segments_mm: [],
                  },
                  offset_contour: {
                    raw_point_count: 4,
                    simplified_point_count: 4,
                    max_error_mm: 0,
                    area_mm2: 15000,
                    perimeter_mm: 520,
                    bbox_mm: {
                      min_x_mm: 45,
                      min_y_mm: 35,
                      max_x_mm: 195,
                      max_y_mm: 155,
                      width_mm: 150,
                      height_mm: 120,
                    },
                    obb_mm: { length_mm: 150, width_mm: 120, angle_deg: 0, corners_mm: [] },
                    polyline_mm: [
                      [85.5, 35],
                      [154.5, 35],
                      [195, 155],
                      [45, 155],
                    ],
                    control_points_mm: [],
                    bezier_segments_mm: [],
                  },
                },
                manual_control_points_mm: null,
                edit_nodes_mode: false,
              },
              profile_result: null,
              profile_error: null,
              use_profile_for_layers: true,
            })
          : null,
        show_base_contour: true,
        show_offset_contour: true,
        show_bbox: true,
        created_at: now,
        updated_at: now,
      };
    }

    function makeTaskDetail(task: Record<string, unknown>): Record<string, unknown> {
      const project =
        projects.find((p) => p.id === task.capture_project_id) ??
        makeProject(Number(task.capture_project_id), String(task.artifact_name));
      return {
        task,
        project,
        versions: [
          {
            id: task.id,
            version_no: task.version_no,
            status: task.status,
            is_locked: task.is_locked,
            finalized_at: task.finalized_at,
            created_at: task.created_at,
          },
        ],
        trial_fittings:
          task.task_code === "DEMO-PS-V1-BOWL"
            ? [
                {
                  id: 1,
                  task_id: task.id,
                  recorded_at: now,
                  fit_rating: "too_loose",
                  gap_adjustment_mm: -2.0,
                  notes:
                    "【演示·失败记录】首次试装按 5.0 mm 间隙切样偏松晃动，建议收紧至 3.0 mm（-2.0 mm）。",
                  operator: "演示账号",
                  photo_path: null,
                  photo_filename: null,
                  created_at: now,
                },
                {
                  id: 2,
                  task_id: task.id,
                  recorded_at: now,
                  fit_rating: "good",
                  gap_adjustment_mm: 0.0,
                  notes: "【演示·修正后复测】间隙改为 3.0 mm 后复测贴合稳固无晃动。",
                  operator: "演示账号",
                  photo_path: null,
                  photo_filename: null,
                  created_at: now,
                },
              ]
            : String(task.task_code || "").startsWith("DEMO-PS-V1-")
              ? [
                  {
                    id: 10 + Number(task.id),
                    task_id: task.id,
                    recorded_at: now,
                    fit_rating: task.task_code === "DEMO-PS-V1-VASE" ? "slightly_tight" : "good",
                    gap_adjustment_mm: task.task_code === "DEMO-PS-V1-VASE" ? 1.0 : 0.0,
                    notes: `【演示】${String(task.artifact_name)}试装记录`,
                    operator: "演示账号",
                    photo_path: null,
                    photo_filename: null,
                    created_at: now,
                  },
                ]
              : [],
        audit_logs: (() => {
          const logs: Record<string, unknown>[] = [
            {
              id: 1,
              task_id: task.id,
              action: "created",
              actor: String(task.assignee || "测试员"),
              material_name: "",
              material_status: "",
              reason: "创建包装设计任务",
              details_json: null,
              created_at: now,
            },
          ];
          if (task.task_code === "DEMO-PS-V1-BOWL") {
            logs.unshift({
              id: 201,
              task_id: task.id,
              action: "trial_gap_applied",
              actor: "演示账号",
              material_name: "无酸 EPE 珍珠棉",
              material_status: "active",
              reason: "失败修正：首件试装间隙 5.0 mm 过松晃动 → 调整 -2.0 mm 改为 3.0 mm",
              details_json: JSON.stringify({
                failure_fix: true,
                failure_stage: "试装间隙过松",
                before_label: "修正前间隙",
                before_value: "5.0 mm（试装过松晃动）",
                after_label: "修正后间隙",
                after_value: "3.0 mm（复测贴合良好）",
                delta_label: "修正差值",
                delta_value: "-2.0 mm",
                previous_offset_mm: 5.0,
                gap_adjustment_mm: -2.0,
                new_offset_mm: 3.0,
                fix_summary: "根据首件试装反馈将全局外扩间隙从 5.0 mm 收紧至 3.0 mm",
              }),
              created_at: now,
            });
          } else if (task.task_code === "DEMO-PS-V1-ORNAMENT") {
            logs.unshift({
              id: 202,
              task_id: task.id,
              action: "contour_manual_fixed",
              actor: "演示账号",
              material_name: "无酸 EPE 珍珠棉",
              material_status: "active",
              reason: "失败修正：自动轮廓识别漏掉右侧凸耳（宽 142.0 mm）→ 人工补点修正至 160.0 mm",
              details_json: JSON.stringify({
                failure_fix: true,
                failure_stage: "自动轮廓识别漏边",
                before_label: "自动识别（漏右侧凸耳）",
                before_value: "宽 142.0 mm · 面积 11280 mm² · 5 顶点",
                after_label: "人工拖点修正后",
                after_value: "宽 160.0 mm · 面积 12684 mm² · 6 顶点",
                delta_label: "轮廓补全变化",
                delta_value: "宽度 +18.0 mm · 面积 +1404 mm²",
                before_bbox_width_mm: 142.0,
                after_bbox_width_mm: 160.0,
                fix_summary: "人工补点拉回右侧反光漏边并校验外扩 4.0 mm 安全间隙",
              }),
              created_at: now,
            });
          } else if (task.task_code === "DEMO-PS-V1-DING") {
            logs.unshift({
              id: 203,
              task_id: task.id,
              action: "calibration_fallback_fixed",
              actor: "演示账号",
              material_name: "无酸 EVA 泡棉",
              material_status: "active",
              reason: "失败修正：自动 ArUco 标定缺角（3/4 标记）→ 切换手动两点钢尺标定（0.80 px/mm）",
              details_json: JSON.stringify({
                failure_fix: true,
                failure_stage: "自动标定缺角失败",
                before_label: "首次自动 ArUco 标定",
                before_value: "检出 3/4 标记（缺 ID=2）· 标定失败",
                after_label: "改手动两点钢尺标定",
                after_value: "100.0 mm = 80.0 px · 0.80 px/mm",
                delta_label: "修正结果",
                delta_value: "460.0 × 360.0 mm 外廓恢复精度",
                fix_summary: "改用钢尺两点标定后完成轮廓提取与 50 mm EVA 分板",
              }),
              created_at: now,
            });
          }
          return logs;
        })(),
      };
    }

    function buildDemoLoadingPlanResult(): Record<string, unknown> {
      return {
        unit: "mm",
        weight_unit: "kg",
        weight_conversion_note: "1 kg = 1000 g",
        safety_disclaimer: "装载方案仅供现场作业参考，最终摆放由文保人员现场确认。",
        gap_mm: 20,
        strategy: "heavy_bottom_multi_layer",
        summary: {
          total_item_count: 3,
          placed_item_count: 3,
          unplaced_item_count: 0,
          all_placed: true,
          available_crate_count: 1,
          used_crate_count: 1,
          total_input_weight_kg: 18.9,
          total_placed_weight_kg: 18.9,
          overall_utilization_pct: 36.4,
          max_cog_xy_offset_pct: 4.2,
        },
        verification: {
          passed: true,
          no_silent_drop_ok: true,
          all_crates_valid: true,
          total_overlap_pairs: 0,
          total_orientation_violations: 0,
          total_stacking_violations: 0,
          total_heavy_bottom_violations: 0,
          all_weights_within_limit: true,
        },
        recommendations: [],
        filler_summary: {
          volume_conversion_note: "1 L = 1,000,000 mm³",
          total_crate_inner_volume_l: 1071,
          total_items_volume_l: 204.8,
          total_void_volume_mm3: 866_200_000,
          total_void_volume_l: 866.2,
          total_void_volume_m3: 0.8662,
          materials: [],
        },
        unplaced_items: [],
        crates: [
          {
            crate_index: 1,
            crate_code: "C1",
            crate_id: 3,
            name: "标准木箱-大型",
            crate_type: "wooden_crate",
            crate_type_label: "木箱",
            inner_length_mm: 1400,
            inner_width_mm: 900,
            inner_height_mm: 850,
            max_payload_kg: 400,
            tare_weight_kg: 52,
            item_count: 3,
            layer_count: 2,
            total_weight_kg: 18.9,
            gross_weight_kg: 70.9,
            payload_utilization_pct: 4.7,
            volume_utilization_pct: 36.4,
            center_of_gravity: {
              cog_x_mm: 680,
              cog_y_mm: 430,
              cog_z_mm: 280,
              crate_center_x_mm: 700,
              crate_center_y_mm: 450,
              crate_center_z_mm: 425,
              offset_x_mm: -20,
              offset_y_mm: -20,
              offset_x_pct: -2.9,
              offset_y_pct: -4.4,
              xy_radial_offset_mm: 28.3,
              xy_offset_pct: 4.2,
              z_height_ratio_pct: 32.9,
              balance_rating: "balanced",
              balance_label: "重心居中",
            },
            verification: {
              passed: true,
              bounds_ok: true,
              no_overlap_ok: true,
              gap_ok: true,
              orientation_ok: true,
              stacking_ok: true,
              heavy_bottom_ok: true,
              weight_ok: true,
              out_of_bounds_count: 0,
              overlap_pair_count: 0,
              gap_violation_count: 0,
              orientation_violation_count: 0,
              non_stackable_violation_count: 0,
              heavy_on_light_violation_count: 0,
              unsupported_count: 0,
              min_clearance_mm: 20,
            },
            layers: [
              {
                layer_index: 1,
                layer_code: "L1",
                z_start_mm: 0,
                z_end_mm: 360,
                layer_height_mm: 360,
                item_count: 2,
                layer_weight_kg: 15.8,
                layer_cog_x_mm: 670,
                layer_cog_y_mm: 420,
                item_uids: ["u-ding", "u-vase"],
                protruding_items: [],
              },
              {
                layer_index: 2,
                layer_code: "L2",
                z_start_mm: 360,
                z_end_mm: 560,
                layer_height_mm: 200,
                item_count: 1,
                layer_weight_kg: 3.1,
                layer_cog_x_mm: 320,
                layer_cog_y_mm: 300,
                item_uids: ["u-orn"],
                protruding_items: [
                  {
                    item_uid: "u-ding",
                    task_code: "DEMO-PS-V1-DING",
                    label_name: "【演示】大件青铜鼎样件",
                    origin_layer_index: 1,
                    x_mm: 760,
                    y_mm: 60,
                    dx_mm: 560,
                    dy_mm: 520,
                    z_end_mm: 480,
                  },
                ],
              },
            ],
            placements: [
              {
                seq_no: 1,
                crate_code: "C1",
                layer_index: 1,
                layer_code: "L1",
                item_uid: "u-ding",
                source_type: "task",
                task_id: 5,
                task_code: "DEMO-PS-V1-DING",
                label_name: "【演示】大件青铜鼎样件",
                orig_length_mm: 560,
                orig_width_mm: 520,
                orig_height_mm: 480,
                x_mm: 760,
                y_mm: 60,
                z_mm: 0,
                placed_length_mm: 560,
                placed_width_mm: 520,
                placed_height_mm: 480,
                orientation_code: "LWH",
                orientation_label: "正放",
                yaw_deg: 0,
                is_upright: true,
                is_inverted: false,
                orientation_rule: "no_invert",
                orientation_rule_label: "严禁倒置",
                stackable: false,
                fragility_level: "high",
                fragility_label: "极易碎",
                weight_kg: 12.6,
                weight_source_g: 12600,
                volume_l: 139.8,
              },
              {
                seq_no: 2,
                crate_code: "C1",
                layer_index: 1,
                layer_code: "L1",
                item_uid: "u-vase",
                source_type: "task",
                task_id: 2,
                task_code: "DEMO-PS-V1-VASE",
                label_name: "【演示】三视图瓶体样件",
                orig_length_mm: 420,
                orig_width_mm: 360,
                orig_height_mm: 320,
                x_mm: 60,
                y_mm: 80,
                z_mm: 0,
                placed_length_mm: 420,
                placed_width_mm: 360,
                placed_height_mm: 320,
                orientation_code: "LWH",
                orientation_label: "正放",
                yaw_deg: 0,
                is_upright: true,
                is_inverted: false,
                orientation_rule: "no_invert",
                orientation_rule_label: "严禁倒置",
                stackable: true,
                fragility_level: "high",
                fragility_label: "极易碎",
                weight_kg: 3.2,
                weight_source_g: 3200,
                volume_l: 48.4,
              },
              {
                seq_no: 3,
                crate_code: "C1",
                layer_index: 2,
                layer_code: "L2",
                item_uid: "u-orn",
                source_type: "task",
                task_id: 4,
                task_code: "DEMO-PS-V1-ORNAMENT",
                label_name: "【演示】异形摆件样件",
                orig_length_mm: 320,
                orig_width_mm: 260,
                orig_height_mm: 200,
                x_mm: 80,
                y_mm: 100,
                z_mm: 360,
                placed_length_mm: 320,
                placed_width_mm: 260,
                placed_height_mm: 200,
                orientation_code: "LWH",
                orientation_label: "正放",
                yaw_deg: 0,
                is_upright: true,
                is_inverted: false,
                orientation_rule: "this_way_up",
                orientation_rule_label: "此面朝上",
                stackable: false,
                fragility_level: "normal",
                fragility_label: "易碎",
                weight_kg: 3.1,
                weight_source_g: 3100,
                volume_l: 16.6,
              },
            ],
            filler_materials: {
              volume_conversion_note: "1 L = 1,000,000 mm³",
              crate_inner_volume_l: 1071,
              items_volume_l: 204.8,
              total_void_volume_mm3: 866_200_000,
              total_void_volume_l: 866.2,
              total_void_volume_m3: 0.8662,
              materials: [
                {
                  category: "epe_pad",
                  name: "无酸 EPE 层间隔板 (30 mm)",
                  area_m2: 1.26,
                  volume_l: 37.8,
                  volume_m3: 0.0378,
                  note: "多层分隔减震",
                },
              ],
            },
          },
        ],
      };
    }

    function seedDemoData(): Record<string, unknown> {
      if (demoImported) {
        return {
          already_complete: true,
          created_tasks: 0,
          created_materials: 0,
          created_equipment: 0,
          created_batches: 0,
          created_remnants: 0,
          created_loading_plans: 0,
          created_crates: 0,
          demo_task_count: 5,
          demo_batch_count: 2,
          demo_remnant_count: 2,
          demo_loading_plan_count: 2,
          message: "演示数据已存在，无需重复导入。",
        };
      }
      demoImported = true;

      const fullBoxJson = JSON.stringify({
        unit: "mm",
        standard: "GB/T 23862",
        liner_source: "task_dims",
        inputs: {
          liner_length_mm: 200,
          liner_width_mm: 110,
          liner_height_mm: 8,
          side_buffer_mm: 20,
          vertical_buffer_mm: 15,
          uniform_buffer: false,
          wall_thickness_mm: 5,
          lid_height_ratio: 0.25,
          lid_height_pct: 25,
        },
        inner_mm: { length_mm: 240, width_mm: 150, height_mm: 38 },
        outer_mm: { length_mm: 250, width_mm: 160, height_mm: 48 },
        lid_split_mm: {
          lid_height_ratio: 0.25,
          lid_height_pct: 25,
          lid_outer_height_mm: 12,
          base_outer_height_mm: 36,
          lid_inner_height_mm: 9.5,
          base_inner_height_mm: 28.5,
        },
        weight_g: 420,
        weight_kg: 0.42,
        tier_code: "tier_1_clamshell",
        tier_range_label: "≤ 30 kg",
        recommended_box_type: "clamshell_case",
        recommended_box_label: "囊匣",
        selected_box_type: "clamshell_case",
        selected_box_label: "囊匣",
        over_limit: false,
        warnings: [],
        formulas: [],
      });

      const legacyPartialBoxJson = JSON.stringify({
        unit: "mm",
        liner_source: "task_dims",
        inputs: {
          liner_length_mm: 140,
          liner_width_mm: 96,
          liner_height_mm: 40,
          side_buffer_mm: 20,
          vertical_buffer_mm: 15,
          uniform_buffer: false,
          wall_thickness_mm: 5,
          lid_height_ratio: 0.25,
          lid_height_pct: 25,
        },
        selected_box_type: "clamshell_case",
        recommended_box_type: "clamshell_case",
      });

      const demoSpecs = [
        {
          code: "DEMO-PS-V1-FLAT",
          name: "【演示】平面书画样张",
          type: "平面书画",
          status: "draft",
          l: 200,
          w: 110,
          h: 8,
          weight: 420,
          boxJson: fullBoxJson,
          outer: [250, 160, 48],
          inner: [240, 150, 38],
          isVase: false,
          trialCount: 1,
        },
        {
          code: "DEMO-PS-V1-VASE",
          name: "【演示】三视图瓶体样件",
          type: "瓶体",
          status: "designing",
          l: 168,
          w: 168,
          h: 195,
          weight: 3200,
          boxJson: fullBoxJson,
          outer: [420, 360, 320],
          inner: [400, 340, 300],
          isVase: true,
          trialCount: 1,
        },
        {
          code: "DEMO-PS-V1-BOWL",
          name: "【演示】低矮瓷器样件",
          type: "低矮瓷器",
          status: "trial_pending",
          l: 140,
          w: 96,
          h: 40,
          weight: 1650,
          boxJson: legacyPartialBoxJson,
          outer: [190, 146, 80],
          inner: [180, 136, 70],
          isVase: true,
          trialCount: 2,
        },
        {
          code: "DEMO-PS-V1-ORNAMENT",
          name: "【演示】异形摆件样件",
          type: "异形摆件",
          status: "finalized",
          l: 160,
          w: 114,
          h: 90,
          weight: 2800,
          boxJson: fullBoxJson,
          outer: [320, 260, 200],
          inner: [300, 240, 180],
          isVase: true,
          trialCount: 1,
        },
        {
          code: "DEMO-PS-V1-DING",
          name: "【演示】大件青铜鼎样件",
          type: "青铜大件",
          status: "packed",
          l: 480,
          w: 420,
          h: 390,
          weight: 12600,
          boxJson: fullBoxJson,
          outer: [560, 520, 480],
          inner: [540, 500, 460],
          isVase: true,
          trialCount: 1,
        },
      ];

      for (const spec of demoSpecs) {
        const pid = nextProjectId++;
        const tid = nextTaskId++;
        projects.push(makeProject(pid, `${spec.code} ${spec.name}`, true, spec.isVase));
        tasks.unshift({
          id: tid,
          task_uid: `demo-uid-${tid}`,
          task_group_uid: `demo-grp-${tid}`,
          version_no: 1,
          parent_task_id: null,
          artifact_name: spec.name,
          task_code: spec.code,
          artifact_type: spec.type,
          length_mm: spec.l,
          width_mm: spec.w,
          height_mm: spec.h,
          weight_g: spec.weight,
          packaging_level: "grade_2",
          status: spec.status,
          assignee: "演示账号",
          notes: "【演示】合成样品，不是真实文物。ps-demo:v1",
          orientation_notes: "【演示】正放朝上",
          orientation_decided_by: "演示账号",
          orientation_photo_path: null,
          orientation_photo_filename: null,
          material_id: 1,
          equipment_id: 1,
          capture_project_id: pid,
          material_name: "无酸 EPE 珍珠棉",
          material_status: "active",
          equipment_name: "振动刀-默认",
          has_photo: true,
          has_contour: true,
          has_layer_plan: true,
          has_nesting: spec.code === "DEMO-PS-V1-DING",
          has_box_design: true,
          trial_count: spec.trialCount,
          box_design_json: spec.boxJson,
          unit_outer_length_mm: spec.outer[0],
          unit_outer_width_mm: spec.outer[1],
          unit_outer_height_mm: spec.outer[2],
          unit_inner_length_mm: spec.inner[0],
          unit_inner_width_mm: spec.inner[1],
          unit_inner_height_mm: spec.inner[2],
          box_type: "clamshell_case",
          label_orientation: "no_invert",
          label_fragile: true,
          material_area_mm2: 240000,
          material_unit_price_cny_m2: 88,
          material_cost_cny: 21.12,
          cost_material_name: "无酸 EPE 珍珠棉",
          cost_sheet_thickness_mm: 30,
          cost_source_batch_id: 1,
          cost_source_batch_code: "BATCH-202612-DEMO1",
          cost_updated_at: now,
          is_locked: spec.status === "finalized" || spec.status === "packed",
          finalized_at: spec.status === "finalized" || spec.status === "packed" ? now : null,
          finalized_by: spec.status === "finalized" || spec.status === "packed" ? "演示账号" : "",
          finalized_material_name: "无酸 EPE 珍珠棉",
          finalized_material_status: "active",
          finalize_forced: false,
          finalize_override_reason: "",
          created_at: now,
          updated_at: now,
        });
      }

      const planResult = buildDemoLoadingPlanResult();
      loadingPlans = [
        {
          id: 1,
          plan_code: "LOAD-202612-DEMO1",
          plan_name: "【演示】巡展多件多层装载单",
          shipment_no: "SHIP-DEMO-01",
          gap_mm: 20,
          total_item_count: 3,
          placed_item_count: 3,
          unplaced_item_count: 0,
          crate_used_count: 1,
          total_weight_kg: 18.9,
          overall_utilization_pct: 36.4,
          all_placed: true,
          notes: "【演示】含严禁倒置与不可堆叠件 ps-demo:v1",
          created_by: "演示账号",
          created_at: now,
          updated_at: now,
          item_codes: ["DEMO-PS-V1-DING", "DEMO-PS-V1-VASE", "DEMO-PS-V1-ORNAMENT"],
        },
        {
          id: 2,
          plan_code: "LOAD-202612-DEMO2",
          plan_name: "【演示】大件青铜鼎航空箱专运装载单",
          shipment_no: "SHIP-DEMO-02",
          gap_mm: 20,
          total_item_count: 2,
          placed_item_count: 2,
          unplaced_item_count: 0,
          crate_used_count: 1,
          total_weight_kg: 15.8,
          overall_utilization_pct: 42.1,
          all_placed: true,
          notes: "【演示】航空箱专运 ps-demo:v1",
          created_by: "演示账号",
          created_at: now,
          updated_at: now,
          item_codes: ["DEMO-PS-V1-DING", "DEMO-PS-V1-VASE"],
        },
      ];
      loadingPlanDetails = {
        1: {
          plan: loadingPlans[0],
          items: [],
          selected_crates_json: "[]",
          items_json: "[]",
          result_json: JSON.stringify(planResult),
        },
        2: {
          plan: loadingPlans[1],
          items: [],
          selected_crates_json: "[]",
          items_json: "[]",
          result_json: JSON.stringify(planResult),
        },
      };

      remnants = [
        {
          id: 1,
          material_id: 1,
          material_name: "无酸 EPE 珍珠棉",
          thickness_mm: 30,
          length_mm: 800,
          width_mm: 360,
          status: "available",
          source_batch_code: "BATCH-202612-DEMO1",
          notes: "【演示】可用余料 ps-demo:v1:remnant",
          created_at: now,
        },
        {
          id: 2,
          material_id: 1,
          material_name: "无酸 EPE 珍珠棉",
          thickness_mm: 20,
          length_mm: 650,
          width_mm: 280,
          status: "available",
          source_batch_code: "BATCH-202611-DEMO2",
          notes: "【演示】可用余料 ps-demo:v1:remnant",
          created_at: now,
        },
      ];

      batches = [
        {
          id: 1,
          batch_code: "BATCH-202612-DEMO1",
          batch_name: "【演示】当月巡展拼板批次",
          batch_month: "2026-12",
          equipment_id: 1,
          equipment_name: "振动刀-默认",
          sheet_length_mm: 2000,
          sheet_width_mm: 1200,
          margin_mm: 10,
          part_gap_mm: 10,
          kerf_mm: 0.2,
          allow_rotation: true,
          task_count: 3,
          group_count: 1,
          total_sheet_count: 2,
          single_task_total_sheets: 3,
          sheets_saved: 1,
          overall_utilization_pct: 70.8,
          overall_bbox_utilization_pct: 74.2,
          single_task_utilization_pct: 52.0,
          single_task_bbox_utilization_pct: 55.0,
          total_allocated_area_mm2: 960000,
          total_allocated_area_m2: 0.96,
          total_material_cost_cny: 84.48,
          has_unfinalized_tasks: false,
          notes: "【演示】当月批次 ps-demo:v1",
          created_by: "演示账号",
          created_at: now,
          task_codes: ["DEMO-PS-V1-VASE", "DEMO-PS-V1-BOWL", "DEMO-PS-V1-ORNAMENT"],
        },
        {
          id: 2,
          batch_code: "BATCH-202611-DEMO2",
          batch_name: "【演示】上月大件鼎类拼板批次",
          batch_month: "2026-11",
          equipment_id: 1,
          equipment_name: "振动刀-默认",
          sheet_length_mm: 2000,
          sheet_width_mm: 1200,
          margin_mm: 10,
          part_gap_mm: 10,
          kerf_mm: 0.2,
          allow_rotation: true,
          task_count: 2,
          group_count: 1,
          total_sheet_count: 2,
          single_task_total_sheets: 2,
          sheets_saved: 0,
          overall_utilization_pct: 70.6,
          overall_bbox_utilization_pct: 73.1,
          single_task_utilization_pct: 64.0,
          single_task_bbox_utilization_pct: 66.5,
          total_allocated_area_mm2: 1020000,
          total_allocated_area_m2: 1.02,
          total_material_cost_cny: 89.76,
          has_unfinalized_tasks: false,
          notes: "【演示】上月批次 ps-demo:v1",
          created_by: "演示账号",
          created_at: "2026-11-18 10:00:00",
          task_codes: ["DEMO-PS-V1-DING", "DEMO-PS-V1-FLAT"],
        },
      ];

      return {
        already_complete: false,
        created_tasks: 5,
        created_materials: 0,
        created_equipment: 0,
        created_batches: 2,
        created_remnants: 2,
        created_loading_plans: 2,
        created_crates: 0,
        demo_task_count: 5,
        demo_batch_count: 2,
        demo_remnant_count: 2,
        demo_loading_plan_count: 2,
        message: "已导入完整流程演示数据（5 项任务覆盖 5 种状态、2 拼板批次、2 余料、2 装载单）。",
      };
    }

    function clearDemoOnly(): Record<string, unknown> {
      const beforeTasks = tasks.length;
      tasks = tasks.filter((t) => !String(t.task_code || "").startsWith("DEMO-PS-V1-"));
      projects = projects.filter((p) => !String(p.name || "").startsWith("DEMO-PS-V1-"));
      const deletedTasks = beforeTasks - tasks.length;
      const deletedBatches = batches.length;
      const deletedRemnants = remnants.length;
      const deletedPlans = loadingPlans.length;
      batches = [];
      remnants = [];
      loadingPlans = [];
      loadingPlanDetails = {};
      demoImported = false;
      return {
        deleted_tasks: deletedTasks,
        deleted_projects: deletedTasks,
        deleted_materials: 0,
        deleted_equipment: 0,
        deleted_batches: deletedBatches,
        deleted_remnants: deletedRemnants,
        deleted_loading_plans: deletedPlans,
        deleted_crates: 0,
        deleted_photos: deletedTasks,
        message: "已清除全部演示数据，标准内置档案与真实任务已保留。",
      };
    }

    const w = window as unknown as Record<string, unknown>;
    w.__PACKSTUDIO_E2E_COMMANDS__ = invokedCommands;
    w.__TAURI_INTERNALS__ = {
      transformCallback: () => 0,
      invoke: async (
        cmd: string,
        args: Record<string, unknown> = {},
        opts?: { headers?: Record<string, string> }
      ) => {
        invokedCommands.push({ cmd, args: args && typeof args === "object" ? args : {} });
        switch (cmd) {
          case "get_app_info":
            return {
              product_name: "PackStudio",
              version: "1.0.0",
              identifier: "com.redphoenix.packstudio",
              publisher: "Red Phoenix",
              target_os: "macos",
              target_arch: "aarch64",
              sidecar_mode: "dev_venv",
              sidecar_path: "/mock/sidecar",
              db_path: "/mock/packstudio.db",
              photos_dir: "/mock/capture_photos",
              trial_photos_dir: "/mock/trial_photos",
              updater_status: "manual",
              unit: "mm",
            };
          case "get_sidecar_version":
            return {
              service: "packstudio-geometry-sidecar",
              version: "1.0.0",
              protocol_version: 1,
              python_version: "3.13.17",
              pid: 12345,
              unit: "mm",
            };
          case "get_db_status":
            return {
              db_path: "/mock/packstudio.db",
              sqlite_version: "3.54.1",
              schema_version: 15,
              applied_migrations: 15,
            };
          case "get_workspace_session":
            return { ...session };
          case "save_workspace_session":
            if (args.state && typeof args.state === "object") {
              Object.assign(session, args.state);
            }
            return null;
          case "save_task_draft":
            session.task_draft_json = args.draftJson ?? null;
            return null;
          case "save_wizard_draft":
            session.wizard_draft_json = args.draftJson ?? null;
            if (args.draftJson) {
              window.sessionStorage.setItem("__ps_e2e_wizard_draft__", String(args.draftJson));
            } else {
              window.sessionStorage.removeItem("__ps_e2e_wizard_draft__");
            }
            syncMockStorage();
            return null;
          case "update_task": {
            const found = tasks.find((t) => t.id === args.id);
            const input = (args.input ?? {}) as Record<string, unknown>;
            if (found) {
              Object.assign(found, input, { updated_at: now });
              return makeTaskDetail(found);
            }
            throw new Error(`Task not found: ${String(args.id)}`);
          }
          case "save_task_box_design": {
            const input = (args.input ?? {}) as Record<string, unknown>;
            const found = tasks.find((t) => t.id === input.task_id);
            if (found) {
              const l0 = Number(input.liner_length_mm || 200);
              const w0 = Number(input.liner_width_mm || 150);
              const h0 = Number(input.liner_height_mm || 120);
              const bs = Number(input.side_buffer_mm || 20);
              const bv = Number(input.vertical_buffer_mm ?? bs);
              const wt = Number(input.wall_thickness_mm || 10);
              Object.assign(found, {
                unit_inner_length_mm: l0 + 2 * bs,
                unit_inner_width_mm: w0 + 2 * bs,
                unit_inner_height_mm: h0 + 2 * bv,
                unit_outer_length_mm: l0 + 2 * bs + 2 * wt,
                unit_outer_width_mm: w0 + 2 * bs + 2 * wt,
                unit_outer_height_mm: h0 + 2 * bv + 2 * wt,
                box_type: String(input.selected_box_type || "clamshell_case"),
                has_box_design: true,
                updated_at: now,
              });
              return makeTaskDetail(found);
            }
            throw new Error(`Task not found: ${String(input.task_id)}`);
          }
          case "import_capture_photo": {
            const pid = Number(opts?.headers?.["x-project-id"] || 1);
            const fname = decodeURIComponent(opts?.headers?.["x-photo-filename"] || "top.png");
            const proj = projects.find((p) => p.id === pid) ?? makeProject(pid, "向导项目");
            Object.assign(proj, {
              photo_path: `/tmp/${fname}`,
              photo_filename: fname,
              photo_width_px: 480,
              photo_height_px: 360,
            });
            return {
              project: proj,
              inspect: {
                width_px: 480,
                height_px: 360,
                suggested_threshold: 128,
                suggested_foreground_mode: "dark",
              },
            };
          }
          case "import_capture_view_photo": {
            const pid = Number(opts?.headers?.["x-project-id"] || 1);
            const viewKind = opts?.headers?.["x-view-kind"] || "front";
            const fname = decodeURIComponent(opts?.headers?.["x-photo-filename"] || `${viewKind}.png`);
            const proj = projects.find((p) => p.id === pid) ?? makeProject(pid, "向导项目");
            if (viewKind === "front") {
              Object.assign(proj, {
                front_photo_path: `/tmp/${fname}`,
                front_photo_filename: fname,
                front_photo_width_px: 480,
                front_photo_height_px: 360,
              });
            } else {
              Object.assign(proj, {
                side_photo_path: `/tmp/${fname}`,
                side_photo_filename: fname,
                side_photo_width_px: 480,
                side_photo_height_px: 360,
              });
            }
            return {
              project: proj,
              inspect: {
                width_px: 480,
                height_px: 360,
                suggested_threshold: 128,
                suggested_foreground_mode: "dark",
              },
            };
          }
          case "auto_calibrate_capture_photo": {
            const pid = Number(args.projectId || 1);
            const proj = projects.find((p) => p.id === pid) ?? makeProject(pid, "向导项目");
            if (failAutoCalibration) {
              return {
                project: proj,
                calibration: {
                  success: false,
                  failure_reason: "未完整检出四角 ArUco 标记（检出 2/4），请改用手动两点标定。",
                  unit: "mm",
                  aruco_dict: "DICT_4X4_50",
                  board_preset: String(args.boardPreset || "A3"),
                  marker_center_dx_mm: Number(args.markerCenterDxMm || 600),
                  marker_center_dy_mm: Number(args.markerCenterDyMm || 400),
                  detected_marker_ids: [0, 1],
                  missing_marker_ids: [2, 3],
                  detected_markers: [],
                  quality: {
                    passed: false,
                    blur: { passed: true, laplacian_var: 120, threshold: 50 },
                    glare: { passed: true, overexposed_ratio: 0.01, threshold: 0.15, luma_threshold: 245 },
                    markers: { passed: false, detected_count: 2, required_count: 4, detected_ids: [0, 1], missing_ids: [2, 3] },
                    issues: [],
                  },
                  rectified_image_path: null,
                  rectified_width_px: null,
                  rectified_height_px: null,
                  px_per_mm: null,
                  mm_per_px: null,
                  homography_matrix: null,
                  reprojection_error_px: null,
                  inspect: null,
                },
              };
            }
            Object.assign(proj, { px_per_mm: 2.0, calibration_mode: "auto" });
            return {
              project: proj,
              calibration: {
                success: true,
                failure_reason: null,
                unit: "mm",
                aruco_dict: "DICT_4X4_50",
                board_preset: String(args.boardPreset || "A3"),
                marker_center_dx_mm: Number(args.markerCenterDxMm || 600),
                marker_center_dy_mm: Number(args.markerCenterDyMm || 400),
                detected_marker_ids: [0, 1, 2, 3],
                missing_marker_ids: [],
                detected_markers: [],
                quality: {
                  passed: true,
                  blur: { passed: true, laplacian_var: 180, threshold: 50 },
                  glare: { passed: true, overexposed_ratio: 0.01, threshold: 0.15, luma_threshold: 245 },
                  markers: { passed: true, detected_count: 4, required_count: 4, detected_ids: [0, 1, 2, 3], missing_ids: [] },
                  issues: [],
                },
                rectified_image_path: null,
                rectified_width_px: 480,
                rectified_height_px: 360,
                px_per_mm: 2.0,
                mm_per_px: 0.5,
                homography_matrix: null,
                reprojection_error_px: 0.25,
                inspect: null,
              },
            };
          }
          case "calibrate_capture_scale": {
            const p1 = (args.point1Px as [number, number]) || [40, 310];
            const p2 = (args.point2Px as [number, number]) || [240, 310];
            const actualLen = Number(args.actualLengthMm || 100);
            const dist = Math.hypot(p2[0] - p1[0], p2[1] - p1[1]) || 200;
            const pxPerMm = dist / actualLen;
            return {
              pixel_distance_px: dist,
              actual_length_mm: actualLen,
              px_per_mm: pxPerMm,
              mm_per_px: 1 / pxPerMm,
            };
          }
          case "extract_capture_contour":
          case "extract_view_contour": {
            const off = Number(args.offsetMm ?? 4);
            const basePoly: [number, number][] = [
              [45, 35],
              [195, 35],
              [195, 155],
              [45, 155],
            ];
            const offPoly: [number, number][] = [
              [45 - off, 35 - off],
              [195 + off, 35 - off],
              [195 + off, 155 + off],
              [45 - off, 155 + off],
            ];
            return {
              unit: "mm",
              image_width_px: 480,
              image_height_px: 360,
              image_width_mm: 240,
              image_height_mm: 180,
              px_per_mm: Number(args.pxPerMm || 2.0),
              base_px_per_mm: Number(args.pxPerMm || 2.0),
              height_compensation: null,
              threshold: Number(args.threshold || 128),
              foreground_mode: String(args.foregroundMode || "auto"),
              resolved_foreground_mode: "dark",
              candidate_contour_count: 1,
              offset_mm: off,
              tolerance_mm: Number(args.toleranceMm || 0.5),
              is_manual_edited: false,
              base_contour: {
                raw_point_count: 4,
                simplified_point_count: 4,
                max_error_mm: 0,
                area_mm2: 18000,
                perimeter_mm: 540,
                bbox_mm: {
                  min_x_mm: 45,
                  min_y_mm: 35,
                  max_x_mm: 195,
                  max_y_mm: 155,
                  width_mm: 150,
                  height_mm: 120,
                },
                obb_mm: { length_mm: 150, width_mm: 120, angle_deg: 0, corners_mm: basePoly },
                polyline_mm: basePoly,
                control_points_mm: basePoly,
                bezier_segments_mm: [],
              },
              offset_contour: {
                raw_point_count: 4,
                simplified_point_count: 4,
                max_error_mm: 0,
                area_mm2: (150 + 2 * off) * (120 + 2 * off),
                perimeter_mm: 2 * (150 + 120 + 4 * off),
                bbox_mm: {
                  min_x_mm: 45 - off,
                  min_y_mm: 35 - off,
                  max_x_mm: 195 + off,
                  max_y_mm: 155 + off,
                  width_mm: 150 + 2 * off,
                  height_mm: 120 + 2 * off,
                },
                obb_mm: {
                  length_mm: 150 + 2 * off,
                  width_mm: 120 + 2 * off,
                  angle_deg: 0,
                  corners_mm: offPoly,
                },
                polyline_mm: offPoly,
                control_points_mm: offPoly,
                bezier_segments_mm: [],
              },
            };
          }
          case "extract_height_profile": {
            const h = Number(args.artifactHeightMm || 120);
            const t = Number(args.sheetThicknessMm || 30);
            const cnt = Math.max(1, Math.ceil(h / t));
            const scales = Array.from({ length: cnt }, (_, idx) => {
              const s = Math.max(0.5, Number((1 - idx * 0.12).toFixed(2)));
              return {
                layer_index: idx + 1,
                layer_code: `L${idx + 1}`,
                z_start_mm: idx * t,
                z_end_mm: (idx + 1) * t,
                height_ratio_start: idx / cnt,
                height_ratio_end: (idx + 1) / cnt,
                front_width_mm: 150 * s,
                side_width_mm: 150 * s,
                scale_x_ratio: s,
                scale_y_ratio: s,
                scale_ratio: s,
                scale_source: "auto_profile",
              };
            });
            return {
              success: true,
              fallback_to_manual: false,
              failure_reason: null,
              unit: "mm",
              mode: "dual_view",
              artifact_height_mm: h,
              sheet_thickness_mm: t,
              layer_count: cnt,
              front_height_mm: h,
              front_max_width_mm: 150,
              side_height_mm: h,
              side_max_width_mm: 150,
              measured_height_mm: h,
              warnings: [],
              front_profile_samples: [],
              side_profile_samples: [],
              layer_scales: scales,
            };
          }
          case "generate_layer_plan": {
            const h = Number(args.artifactHeightMm || 120);
            const t = Number(args.sheetThicknessMm || 30);
            const off = Number(args.defaultOffsetMm ?? 4);
            const cnt = Math.max(1, Math.ceil(h / t));
            const scales = (args.profileLayerScales as Array<{ scale_ratio: number }> | null) ?? null;
            const layers = Array.from({ length: cnt }, (_, idx) => {
              const ratio = scales?.[idx]?.scale_ratio ?? 1.0;
              const w = Math.round((150 * ratio + 2 * off) * 10) / 10;
              const d = Math.round((120 * ratio + 2 * off) * 10) / 10;
              const poly: [number, number][] = [
                [0, 0],
                [w, 0],
                [w, d],
                [0, d],
              ];
              return {
                layer_index: idx + 1,
                layer_code: `L${idx + 1}`,
                z_start_mm: idx * t,
                z_end_mm: (idx + 1) * t,
                thickness_mm: t,
                scale_ratio: ratio,
                scale_x_ratio: ratio,
                scale_y_ratio: ratio,
                scale_source: scales ? "auto_profile" : "default",
                offset_mm: off,
                bbox_mm: {
                  min_x_mm: 0,
                  min_y_mm: 0,
                  max_x_mm: w,
                  max_y_mm: d,
                  width_mm: w,
                  height_mm: d,
                },
                area_mm2: Math.round(w * d),
                perimeter_mm: Math.round(2 * (w + d)),
                raw_vertex_count: 4,
                polyline_mm: poly,
                bezier_segments_mm: [],
                support_blocks: [],
                no_pressure_zones_applied: [] as Array<Record<string, unknown>>,
                has_no_pressure_avoidance: false,
              };
            });
            const zones = Array.isArray(args.noPressureZones)
              ? (args.noPressureZones as Array<Record<string, unknown>>)
              : [];
            for (const zone of zones) {
              const scope = String(zone.layer_scope || "all");
              const indices =
                scope === "specific" && Array.isArray(zone.layer_indices)
                  ? (zone.layer_indices as number[])
                  : layers.map((layer) => layer.layer_index);
              for (const layer of layers) {
                if (!indices.includes(layer.layer_index)) continue;
                const pts = (zone.points_mm as [number, number][]) || [];
                layer.no_pressure_zones_applied.push({
                  zone_id: String(zone.id || ""),
                  zone_name: String(zone.name || "禁压区"),
                  shape: String(zone.shape || "rect"),
                  clearance_mm: Number(zone.clearance_mm ?? 5),
                  notes: String(zone.notes || ""),
                  status: "applied",
                  covered: true,
                  area_delta_mm2: 12,
                  points_mm: pts,
                });
                layer.has_no_pressure_avoidance = true;
                if (pts.length >= 3) {
                  const maxX = Math.max(...pts.map((p) => p[0])) + Number(zone.clearance_mm ?? 5);
                  if (maxX > layer.bbox_mm.max_x_mm) {
                    layer.bbox_mm.max_x_mm = maxX;
                    layer.bbox_mm.width_mm = maxX - layer.bbox_mm.min_x_mm;
                    layer.polyline_mm = [
                      [layer.bbox_mm.min_x_mm, layer.bbox_mm.min_y_mm],
                      [maxX, layer.bbox_mm.min_y_mm],
                      [maxX, layer.bbox_mm.max_y_mm],
                      [layer.bbox_mm.min_x_mm, layer.bbox_mm.max_y_mm],
                    ];
                  }
                }
              }
            }
            return {
              unit: "mm",
              artifact_height_mm: h,
              sheet_thickness_mm: t,
              layer_count: cnt,
              total_liner_height_mm: cnt * t,
              height_excess_mm: cnt * t - h,
              default_offset_mm: off,
              tolerance_mm: Number(args.toleranceMm || 0.5),
              no_pressure_zones: zones,
              layers,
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
                offset_mm: Number(lyr.offset_mm || 4),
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
            return {
              unit: "mm",
              sheet_length_mm: sl,
              sheet_width_mm: sw,
              margin_mm: margin,
              part_gap_mm: gap,
              kerf_mm: Number(args.kerfMm || 0.2),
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
              collision_check: {
                passed: true,
                overlap_pair_count: 0,
                out_of_bounds_count: 0,
                min_clearance_mm: gap,
              },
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
                  collision_check: {
                    passed: true,
                    overlap_pair_count: 0,
                    out_of_bounds_count: 0,
                    min_clearance_mm: gap,
                  },
                  parts,
                },
              ],
            };
          }
          case "get_nesting_batch_detail": {
            const found = batches.find((b) => b.id === Number(args.batchId)) ?? batches[0];
            return {
              batch: found,
              result_json: JSON.stringify({
                unit: "mm",
                cost_scope: "material_only",
                cost_scope_note: "仅材料费",
                sheet_length_mm: 2000,
                sheet_width_mm: 1200,
                margin_mm: 10,
                part_gap_mm: 10,
                kerf_mm: 0.2,
                effective_gap_mm: 10,
                allow_rotation: true,
                task_count: 3,
                group_count: 1,
                total_sheet_count: 2,
                total_placed_count: 6,
                total_unplaced_count: 0,
                has_unplaced: false,
                total_allocated_area_mm2: 960000,
                total_allocated_area_m2: 0.96,
                total_contour_area_mm2: 680000,
                total_bbox_area_mm2: 710000,
                total_material_cost_cny: 84.48,
                overall_utilization_pct: 70.8,
                overall_bbox_utilization_pct: 74.2,
                comparison: {
                  batch_total_sheets: 2,
                  single_task_total_sheets: 3,
                  sheets_saved: 1,
                  batch_overall_utilization_pct: 70.8,
                  single_task_overall_utilization_pct: 52.0,
                  utilization_gain_pct: 18.8,
                  batch_overall_bbox_utilization_pct: 74.2,
                  single_task_overall_bbox_utilization_pct: 55.0,
                  bbox_utilization_gain_pct: 19.2,
                  single_task_total_area_mm2: 1440000,
                  single_task_total_area_m2: 1.44,
                  sheet_area_saved_mm2: 480000,
                  sheet_area_saved_m2: 0.48,
                  single_task_total_material_cost_cny: 126.72,
                  material_cost_saved_cny: 42.24,
                },
                collision_check: {
                  passed: true,
                  overlap_pair_count: 0,
                  out_of_bounds_count: 0,
                  min_clearance_mm: 10,
                },
                has_unfinalized_tasks: false,
                unfinalized_tasks: [],
                has_unpriced_materials: false,
                warnings: [],
                messages: [],
                unplaced_parts: [],
                groups: [],
                task_allocations: [],
              }),
              tasks: [],
            };
          }
          case "list_tasks":
            return [...tasks];
          case "get_task_detail": {
            const found = tasks.find((t) => t.id === args.taskId);
            if (!found) throw new Error(`Task not found: ${String(args.taskId)}`);
            return makeTaskDetail(found);
          }
          case "get_task_by_capture_project": {
            const pid = Number(args.projectId ?? args.captureProjectId ?? 0);
            const found = tasks.find((t) => Number(t.capture_project_id) === pid);
            return found ?? null;
          }
          case "set_task_capture_mode": {
            const id = Number(args.taskId ?? args.task_id);
            const mode = String(args.mode || "");
            const found = tasks.find((t) => t.id === id);
            if (!found) throw new Error("task not found");
            found.capture_mode = mode;
            syncMockStorage();
            return found;
          }
          case "list_task_scan_models": {
            if (!posedScanModel) return [];
            const taskId = Number(args.taskId);
            return [
              {
                id: 1,
                task_id: taskId,
                version_no: 1,
                is_active: true,
                source_filename: "POP4_演示瓶体_梅瓶.stl",
                source_path: "/mock/demo/POP4_演示瓶体_梅瓶.stl",
                stored_path: `/mock/app_data/scan_models/task_${taskId}_v1.stl`,
                file_format: "stl",
                file_size_bytes: 160084,
                scanner_model: "POP 4",
                vertex_count: 1026,
                face_count: 2048,
                unit_scale_factor: 1.0,
                unit_note: "mm",
                raw_length_x_mm: 120.0,
                raw_width_y_mm: 120.0,
                raw_height_z_mm: 90.0,
                length_x_mm: 120.0,
                width_y_mm: 120.0,
                height_z_mm: 90.0,
                bbox_min_x_mm: -60,
                bbox_min_y_mm: -60,
                bbox_min_z_mm: 0,
                bbox_max_x_mm: 60,
                bbox_max_y_mm: 60,
                bbox_max_z_mm: 90,
                pose_source: "auto",
                pose_rotation_x_deg: 0,
                pose_rotation_y_deg: 0,
                pose_rotation_z_deg: 0,
                pose_confirmed_at: now,
                upright_length_mm: 120.0,
                upright_width_mm: 120.0,
                upright_height_mm: 90.0,
                is_demo: true,
                imported_at: now,
                updated_at: now,
              },
            ];
          }
          case "load_scan_model_preview": {
            const bbox = {
              min_x_mm: -60,
              min_y_mm: -60,
              min_z_mm: 0,
              max_x_mm: 60,
              max_y_mm: 60,
              max_z_mm: 90,
              length_x_mm: 120,
              width_y_mm: 120,
              height_z_mm: 90,
            };
            const previewTaskId = Number(
              tasks.find((task) => Number(task.capture_project_id) > 0)?.id || 1
            );
            return {
              model: {
                id: Number(args.modelId || 1),
                task_id: previewTaskId,
                version_no: 1,
                is_active: true,
                source_filename: "POP4_演示瓶体_梅瓶.stl",
                source_path: "/mock/demo/POP4_演示瓶体_梅瓶.stl",
                stored_path: `/mock/app_data/scan_models/task_${previewTaskId}_v1.stl`,
                file_format: "stl",
                file_size_bytes: 160084,
                scanner_model: "POP 4",
                vertex_count: 1026,
                face_count: 2048,
                unit_scale_factor: 1.0,
                unit_note: "mm",
                raw_length_x_mm: 120.0,
                raw_width_y_mm: 120.0,
                raw_height_z_mm: 90.0,
                length_x_mm: 120.0,
                width_y_mm: 120.0,
                height_z_mm: 90.0,
                bbox_min_x_mm: -60,
                bbox_min_y_mm: -60,
                bbox_min_z_mm: 0,
                bbox_max_x_mm: 60,
                bbox_max_y_mm: 60,
                bbox_max_z_mm: 90,
                pose_source: "auto",
                pose_rotation_x_deg: 0,
                pose_rotation_y_deg: 0,
                pose_rotation_z_deg: 0,
                pose_confirmed_at: now,
                upright_length_mm: 120.0,
                upright_width_mm: 120.0,
                upright_height_mm: 90.0,
                is_demo: true,
                imported_at: now,
                updated_at: now,
              },
              inspect: {
                unit: "mm",
                file_path: "/mock/demo/POP4_演示瓶体_梅瓶.stl",
                filename: "POP4_演示瓶体_梅瓶.stl",
                file_format: "stl",
                format_variant: "binary",
                file_size_bytes: 160084,
                vertex_count: 1026,
                face_count: 2048,
                scale_factor: 1,
                bbox_mm: bbox,
                raw_bbox_mm: bbox,
                preview_mesh: null,
              },
            };
          }
          case "inspect_scan_model_health":
            return {
              unit: "mm",
              file_path: "/mock/demo/POP4_演示瓶体_梅瓶.stl",
              filename: "POP4_演示瓶体_梅瓶.stl",
              model_id: Number(args.modelId || 1),
              is_watertight: true,
              hole_count: 0,
              fragment_count: 0,
              needs_repair: false,
              status_label: "网格可用",
              summary_items: ["已封闭"],
              issues: {
                total_hole_count: 0,
                fillable_hole_count: 0,
                open_mouth_count: 0,
                non_simple_boundary_count: 0,
                over_threshold_hole_count: 0,
                floating_fragment_count: 0,
                preserved_part_count: 0,
                duplicate_faces: 0,
                degenerate_faces: 0,
                winding_issue: false,
              },
              components: [],
              holes: [],
              metrics: {
                vertex_count: 1026,
                face_count: 2048,
                bbox_mm: {
                  min_x_mm: -60,
                  min_y_mm: -60,
                  min_z_mm: 0,
                  max_x_mm: 60,
                  max_y_mm: 60,
                  max_z_mm: 90,
                  length_x_mm: 120,
                  width_y_mm: 120,
                  height_z_mm: 90,
                },
                is_watertight: true,
                boundary_edges: 0,
                non_manifold_edges: 0,
                connected_components: 1,
                duplicate_faces: 0,
                degenerate_faces: 0,
                winding_consistent: true,
                outward_normals_ok: true,
                signed_volume_mm3: 1,
                surface_area_mm2: 1,
              },
            };
          case "generate_scan_model_layer_plan": {
            const inp = (args.input as Record<string, unknown>) || {};
            const thickness = Number(inp.sheet_thickness_mm || 30);
            const gap = Number(inp.default_offset_mm ?? 5);
            const height = 90;
            const layerCount = Math.max(1, Math.ceil(height / thickness - 1e-9));
            const layers = Array.from({ length: layerCount }, (_, idx) => {
              const w = 120 + gap * 2;
              const d = 90 + gap * 2;
              return {
                layer_index: idx + 1,
                layer_code: `L${idx + 1}`,
                z_start_mm: idx * thickness,
                z_end_mm: (idx + 1) * thickness,
                thickness_mm: thickness,
                scale_ratio: 1,
                scale_x_ratio: 1,
                scale_y_ratio: 1,
                scale_source: "scan_slice",
                offset_mm: gap,
                bbox_mm: {
                  min_x_mm: 0,
                  min_y_mm: 0,
                  max_x_mm: w,
                  max_y_mm: d,
                  width_mm: w,
                  height_mm: d,
                },
                area_mm2: w * d,
                perimeter_mm: 2 * (w + d),
                raw_vertex_count: 4,
                polyline_mm: [
                  [0, 0],
                  [w, 0],
                  [w, d],
                  [0, d],
                ],
                bezier_segments_mm: [],
                support_blocks: [],
              };
            });
            const plan = {
              unit: "mm",
              slice_source: "scan_slice",
              artifact_height_mm: height,
              sheet_thickness_mm: thickness,
              layer_count: layerCount,
              total_liner_height_mm: layerCount * thickness,
              height_excess_mm: Math.max(0, layerCount * thickness - height),
              default_offset_mm: gap,
              tolerance_mm: 0.5,
              layers,
            };
            return { plan, material_id: inp.material_id ?? 1, project: projects[0] };
          }
          case "get_scan_watch_config":
            return null;
          case "create_task": {
            const input = (args.input ?? {}) as Record<string, unknown>;
            const pid = nextProjectId++;
            const tid = nextTaskId++;
            projects.push(makeProject(pid, `${String(input.task_code)} ${String(input.artifact_name)}`));
            const created: Record<string, unknown> = {
              id: tid,
              task_uid: `uid-${tid}`,
              task_group_uid: `grp-${tid}`,
              version_no: 1,
              parent_task_id: null,
              artifact_name: input.artifact_name,
              task_code: input.task_code,
              artifact_type: input.artifact_type ?? "",
              length_mm: input.length_mm ?? null,
              width_mm: input.width_mm ?? null,
              height_mm: input.height_mm ?? null,
              weight_g: input.weight_g ?? null,
              packaging_level: input.packaging_level ?? "grade_2",
              status: input.status ?? "draft",
              assignee: input.assignee ?? "",
              notes: input.notes ?? "",
              orientation_notes: input.orientation_notes ?? "",
              orientation_decided_by: input.orientation_decided_by ?? "",
              orientation_photo_path: null,
              orientation_photo_filename: null,
              material_id: input.material_id ?? 1,
              equipment_id: input.equipment_id ?? 1,
              capture_project_id: pid,
              material_name: "无酸 EPE 珍珠棉",
              material_status: "active",
              equipment_name: "振动刀-默认",
              has_photo: false,
              has_contour: false,
              has_layer_plan: false,
              has_nesting: false,
              has_box_design: false,
              trial_count: 0,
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
              material_unit_price_cny_m2: null,
              material_cost_cny: null,
              cost_material_name: "",
              cost_sheet_thickness_mm: null,
              cost_source_batch_id: null,
              cost_source_batch_code: "",
              cost_updated_at: null,
              is_locked: false,
              finalized_at: null,
              finalized_by: "",
              finalized_material_name: "",
              finalized_material_status: "",
              finalize_forced: false,
              finalize_override_reason: "",
              created_at: now,
              updated_at: now,
            };
            tasks.unshift(created);
            syncMockStorage();
            return makeTaskDetail(created);
          }
          case "list_materials":
            return [...materials];
          case "list_equipment":
            return [...equipment];
          case "list_outer_crates":
            return [...crates];
          case "list_loading_plans":
            return [...loadingPlans];
          case "get_loading_plan_detail": {
            const detail = loadingPlanDetails[Number(args.planId)];
            if (!detail) throw new Error(`Loading plan not found: ${String(args.planId)}`);
            return detail;
          }
          case "list_nesting_batches":
            return [...batches];
          case "list_capture_projects":
            return [...projects];
          case "create_capture_project": {
            const pid = nextProjectId++;
            const created = makeProject(pid, String(args.name || "默认取型项目"));
            projects.unshift(created);
            return created;
          }
          case "save_capture_project": {
            const input = (args.input ?? {}) as Record<string, unknown>;
            const found = projects.find((p) => p.id === input.id);
            if (found) {
              Object.assign(found, input, { updated_at: now });
              syncMockStorage();
              return found;
            }
            return makeProject(Number(input.id || 1), String(input.name || "默认取型项目"));
          }
          case "list_calibration_presets":
            return [
              {
                id: 1,
                name: "背景垫-小幅面 (600×400 mm)",
                marker_center_dx_mm: 520,
                marker_center_dy_mm: 320,
                is_builtin: true,
              },
            ];
          case "list_remnant_stock":
            return [...remnants];
          case "read_capture_photo_bytes":
          case "read_capture_view_photo_bytes":
            return TINY_PNG;
          case "list_cost_report_months":
            return batches.length > 0
              ? [
                  {
                    month: "2026-12",
                    is_current: true,
                    task_count: 3,
                    batch_count: 1,
                    total_area_m2: 0.96,
                    total_cost_cny: 84.48,
                  },
                  {
                    month: "2026-11",
                    is_current: false,
                    task_count: 2,
                    batch_count: 1,
                    total_area_m2: 1.02,
                    total_cost_cny: 89.76,
                  },
                ]
              : [];
          case "get_monthly_cost_report":
            return {
              month: String(args.month || "2026-12"),
              is_current_month: String(args.month || "2026-12") === "2026-12",
              generated_at: now,
              cost_scope_note: "仅统计材料成本，不含人工费用",
              total_task_count: batches.length > 0 ? 3 : 0,
              total_batch_count: batches.length > 0 ? 1 : 0,
              total_material_groups: batches.length > 0 ? 1 : 0,
              total_area_mm2: batches.length > 0 ? 960000 : 0,
              total_area_m2: batches.length > 0 ? 0.96 : 0,
              total_cost_cny: batches.length > 0 ? 84.48 : 0,
              unpriced_task_count: 0,
              materials: [],
              tasks: [],
            };
          case "get_rules_thresholds":
            return {
              gap_min_mm: 2,
              gap_max_mm: 15,
              remnant_min_mm: 200,
              height_mismatch_tolerance_mm: 0.5,
              common_edge_gap_mm: null,
              sheet_specs_mm: [
                [2000, 1200],
                [1200, 1000],
                [600, 400],
              ],
            };
          case "get_backup_config":
            return {
              backup_dir: "",
              effective_backup_dir: "/mock/backups",
              default_backup_dir: "/mock/backups",
              pre_restore_dir: "/mock/pre_restore_backups",
              auto_backup_enabled: true,
              retain_count: 7,
              last_auto_backup_at: null,
              last_auto_backup_date: null,
              last_backup_at: backups[0]?.created_at ?? null,
              last_backup_path: backups[0]?.backup_path ?? null,
              last_backup_error: null,
            };
          case "list_backups":
            return [...backups];
          case "preview_clean_old_data": {
            const demoCount = tasks.filter((t) =>
              String(t.task_code || "").startsWith("DEMO-PS-V1-")
            ).length;
            return {
              total_tasks: tasks.length,
              non_demo_tasks: tasks.length - demoCount,
              demo_tasks: demoCount,
              orphan_capture_projects: 0,
              nesting_batches: batches.length,
              loading_plans: loadingPlans.length,
              remnant_stock: remnants.length,
              custom_materials: 0,
              custom_equipment: 0,
              custom_crates: 0,
              custom_calibration_presets: 0,
              photo_files: projects.filter((p) => Boolean(p.photo_path)).length,
            };
          }
          case "backup_clean_and_import_demo":
          case "backup_and_reset_to_standard": {
            const deletedTasks = tasks.length;
            const deletedBatches = batches.length;
            const deletedPlans = loadingPlans.length;
            const deletedRemnants = remnants.length;
            const backupPath = "/mock/backups/packstudio_backup_pre_clean_20261215_140500";
            backups.unshift({
              folder_name: "packstudio_backup_pre_clean_20261215_140500",
              backup_path: backupPath,
              kind: "manual",
              created_at: now,
              app_version: "1.0.0",
              total_size_bytes: 128000,
              is_safety_copy: false,
              counts: {
                tasks: deletedTasks,
                projects: projects.length,
                materials: materials.length,
                equipment: equipment.length,
                trial_fittings: 0,
                capture_photos: 0,
                trial_photos: 0,
              },
            });
            // Clear all old user & demo data, restore standard defaults
            tasks = [];
            projects = [];
            batches = [];
            remnants = [];
            loadingPlans = [];
            loadingPlanDetails = {};
            materials = createStandardMaterials();
            equipment = createStandardEquipment();
            crates = createStandardCrates();
            demoImported = false;

            const demoReport =
              cmd === "backup_clean_and_import_demo" ? seedDemoData() : null;
            return {
              backup_path: backupPath,
              backup_size_bytes: 128000,
              deleted_tasks: deletedTasks,
              deleted_projects: deletedTasks,
              deleted_batches: deletedBatches,
              deleted_loading_plans: deletedPlans,
              deleted_remnants: deletedRemnants,
              deleted_custom_materials: 0,
              deleted_custom_equipment: 0,
              deleted_custom_crates: 0,
              deleted_custom_presets: 0,
              deleted_photos: 0,
              restored_standard_materials: materials.length,
              restored_standard_equipment: equipment.length,
              restored_standard_crates: crates.length,
              restored_standard_presets: 4,
              demo_report: demoReport,
              message:
                cmd === "backup_clean_and_import_demo"
                  ? "已先完成完整备份，清空旧数据并导入完整演示流程。"
                  : "已先完成完整备份并恢复出厂标准数据。",
            };
          }
          case "import_demo_dataset":
            return seedDemoData();
          case "clear_demo_dataset":
            return clearDemoOnly();
          case "check_design_rationality":
          case "check_task_rationality":
          case "check_tasks_rationality": {
            const payload = (args.payload ?? {}) as Record<string, unknown>;
            const zones = Array.isArray(payload.no_pressure_zones)
              ? (payload.no_pressure_zones as Array<Record<string, unknown>>)
              : [];
            const layers = Array.isArray(payload.no_pressure_layers)
              ? (payload.no_pressure_layers as Array<Record<string, unknown>>)
              : [];
            const missing = zones.length > 0 && (
              layers.length === 0 ||
              layers.some((layer) => {
                const applied = Array.isArray(layer.no_pressure_zones_applied)
                  ? (layer.no_pressure_zones_applied as Array<Record<string, unknown>>)
                  : [];
                return zones.some((zone) => {
                  const scope = String(zone.layer_scope || "all");
                  const indices = Array.isArray(zone.layer_indices) ? (zone.layer_indices as number[]) : [];
                  const layerIndex = Number(layer.layer_index || 0);
                  const effective = scope !== "specific" || indices.includes(layerIndex);
                  if (!effective) return false;
                  return !applied.some((rec) => String(rec.zone_id || "") === String(zone.id || ""));
                });
              })
            );
            if (missing) {
              return {
                unit: "mm",
                passed: false,
                blocks_finalize: false,
                red_count: 0,
                yellow_count: 1,
                items: [
                  {
                    code: "no_pressure_zone_unavoided",
                    severity: "yellow",
                    title: "禁压区存在未完成避让的生效层",
                    message: "已标记禁压区，但生效层尚未完成避让。建议重新生成分层后再导出。",
                    measured_mm: null,
                    threshold_mm: null,
                  },
                ],
                summary: "检查未通过（0 红 · 1 黄）。",
              };
            }
            return {
              unit: "mm",
              passed: true,
              blocks_finalize: false,
              red_count: 0,
              yellow_count: 0,
              items: [],
              summary: "检查通过（0 红 · 0 黄）。",
            };
          }
          case "pick_stl_save_path": {
            const defName = String(
              (args.defaultFilename as string) || "DEMO-PS-V1-VASE_近似模型-三视图生成-非测量级.stl"
            );
            return `/tmp/${defName}`;
          }
          case "generate_visual_hull_3d": {
            // Minimal valid tapered bottle frustum mesh (base 150mm, top 69mm, height 120mm)
            const verts = new Float32Array([
              -75, -75, 0, 75, -75, 0, 75, 75, 0, -75, 75, 0,
              -34.5, -34.5, 120, 34.5, -34.5, 120, 34.5, 34.5, 120, -34.5, 34.5, 120,
            ]);
            const idxs = new Uint32Array([
              0, 2, 1, 0, 3, 2,
              4, 5, 6, 4, 6, 7,
              0, 1, 5, 0, 5, 4,
              1, 2, 6, 1, 6, 5,
              2, 3, 7, 2, 7, 6,
              3, 0, 4, 3, 4, 7,
            ]);
            const toB64 = (arr: ArrayBufferView) => {
              const bytes = new Uint8Array(arr.buffer);
              let s = "";
              for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i]);
              return window.btoa(s);
            };
            const mkBox = (half: number): [number, number][] => [
              [-half, -half],
              [half, -half],
              [half, half],
              [-half, half],
            ];
            return {
              unit: "mm",
              is_approximate: true,
              measurement_grade: false,
              cutting_reference_allowed: false,
              disclaimer: "近似三维预览（三视图视觉外壳体素雕刻），非测量级，不作为切割依据。",
              requested_voxel_size_mm: 2.0,
              voxel_size_mm: 2.0,
              grid_dims: [79, 79, 64],
              occupied_voxel_count: 150000,
              approx_volume_mm3: 1200000,
              approx_volume_cm3: 1200.0,
              origin_top_mm: { cx_mm: 120, cy_mm: 95 },
              mesh: {
                vertex_count: 8,
                triangle_count: 12,
                vertices_f32_b64: toB64(verts),
                indices_u32_b64: toB64(idxs),
              },
              model_bbox_mm: {
                min_x_mm: -75,
                max_x_mm: 75,
                min_y_mm: -75,
                max_y_mm: 75,
                min_z_mm: 0,
                max_z_mm: 120,
                length_x_mm: 150.3,
                width_y_mm: 150.3,
                height_z_mm: 120.0,
              },
              measured_views_mm: {
                top_width_x_mm: 150,
                top_depth_y_mm: 150,
                front_width_x_mm: 150,
                front_height_z_mm: 120,
                side_width_y_mm: 150,
                side_height_z_mm: 120,
                reference_x_mm: 150,
                reference_y_mm: 150,
                reference_z_mm: 120,
              },
              bbox_deviation_mm: {
                dx_mm: 0.3,
                dy_mm: 0.3,
                dz_mm: 0.0,
                abs_dx_mm: 0.3,
                abs_dy_mm: 0.3,
                abs_dz_mm: 0.0,
                max_abs_deviation_mm: 0.3,
                threshold_mm: 5.0,
                within_threshold: true,
                top_vs_front_x_diff_mm: 0,
                top_vs_side_y_diff_mm: 0,
                front_vs_side_z_diff_mm: 0,
              },
              layer_validation: {
                threshold_mm: 5.0,
                layer_count: 4,
                warning_count: 0,
                layers: [
                  { layer_index: 1, layer_code: "L1", z_start_mm: 0, z_end_mm: 30, offset_mm: 5, has_hull_section: true, hull_width_mm: 150, hull_depth_mm: 150, expected_design_width_mm: 160, expected_design_depth_mm: 160, design_width_mm: 160, design_depth_mm: 160, width_diff_mm: 0, depth_diff_mm: 0, max_deviation_mm: 0.4, mean_deviation_mm: 0.2, exceeds_threshold: false, warning_message: null, hull_section_centered_mm: mkBox(75), hull_section_offset_centered_mm: mkBox(80), design_centered_mm: mkBox(80) },
                  { layer_index: 2, layer_code: "L2", z_start_mm: 30, z_end_mm: 60, offset_mm: 5, has_hull_section: true, hull_width_mm: 140, hull_depth_mm: 140, expected_design_width_mm: 150, expected_design_depth_mm: 150, design_width_mm: 149.5, design_depth_mm: 149.5, width_diff_mm: -0.5, depth_diff_mm: -0.5, max_deviation_mm: 1.4, mean_deviation_mm: 0.8, exceeds_threshold: false, warning_message: null, hull_section_centered_mm: mkBox(70), hull_section_offset_centered_mm: mkBox(75), design_centered_mm: mkBox(74.8) },
                  { layer_index: 3, layer_code: "L3", z_start_mm: 60, z_end_mm: 90, offset_mm: 5, has_hull_section: true, hull_width_mm: 124, hull_depth_mm: 124, expected_design_width_mm: 134, expected_design_depth_mm: 134, design_width_mm: 134.5, design_depth_mm: 134.5, width_diff_mm: 0.5, depth_diff_mm: 0.5, max_deviation_mm: 1.8, mean_deviation_mm: 1.0, exceeds_threshold: false, warning_message: null, hull_section_centered_mm: mkBox(62), hull_section_offset_centered_mm: mkBox(67), design_centered_mm: mkBox(67.2) },
                  { layer_index: 4, layer_code: "L4", z_start_mm: 90, z_end_mm: 120, offset_mm: 5, has_hull_section: true, hull_width_mm: 96, hull_depth_mm: 96, expected_design_width_mm: 106, expected_design_depth_mm: 106, design_width_mm: 106.2, design_depth_mm: 106.2, width_diff_mm: 0.2, depth_diff_mm: 0.2, max_deviation_mm: 2.5, mean_deviation_mm: 1.2, exceeds_threshold: false, warning_message: null, hull_section_centered_mm: mkBox(48), hull_section_offset_centered_mm: mkBox(53), design_centered_mm: mkBox(53.1) },
                ],
              },
              warnings: [],
            };
          }
          case "export_visual_hull_stl": {
            const payload = (args.payload as Record<string, unknown>) || {};
            const outPath = String(payload.output_path || "/tmp/DEMO-PS-V1-VASE_近似模型-三视图生成-非测量级.stl");
            const filename = outPath.split("/").pop() || "DEMO-PS-V1-VASE_近似模型-三视图生成-非测量级.stl";
            return {
              output_path: outPath,
              filename,
              triangle_count: 12,
              vertex_count: 8,
              file_size_bytes: 684,
              unit: "mm",
              is_approximate: true,
              measurement_grade: false,
              disclaimer: "近似三维预览，非测量级，不作为切割依据。",
              bbox_mm: { length_x_mm: 150.3, width_y_mm: 150.3, height_z_mm: 120.0 },
            };
          }
          case "pick_job_sheet_pdf_path":
            return "/tmp/packstudio-e2e-jobsheet.pdf";
          case "pick_outsource_zip_path":
            return "/tmp/packstudio-e2e-outsource.zip";
          case "generate_job_sheet_pdf":
            (window as unknown as Record<string, unknown>).__ps_e2e_last_job_sheet_zones__ =
              args.noPressureZones ?? args.no_pressure_zones ?? null;
            return {
              file_path: "/tmp/packstudio-e2e-jobsheet.pdf",
              unit: "mm",
              page_count: 1,
              page_width_mm: 210,
              page_height_mm: 297,
              file_size_bytes: 42_500,
              task_code: "DEMO-PS-V1-FLAT",
              project_name: "DEMO-PS-V1-FLAT 【演示】平面书画样张",
              qr_content: "PACKSTUDIO:DEMO-PS-V1-FLAT",
              qr_module_count: 25,
              has_sample_photo: true,
              has_orientation_record: true,
              has_orientation_photo: false,
              support_block_count: 0,
              equipment_name: "振动刀-默认",
              material_name: "无酸 EPE 珍珠棉",
              material_unfinalized: false,
              layer_count: 1,
              sheet_count: 1,
              has_box_design: true,
              warnings: [],
              generated_at: now,
            };
          case "export_outsource_package":
            (window as unknown as Record<string, unknown>).__ps_e2e_last_outsource_zones__ =
              args.noPressureZones ?? args.no_pressure_zones ?? null;
            return {
              file_path: "/tmp/packstudio-e2e-outsource.zip",
              dxf_files: ["L1.dxf"],
              archive_entries: ["L1.dxf", "jobsheet.pdf", "bom.json"],
              material_unfinalized: false,
            };
          case "export_task_job_sheet_pdf": {
            const taskId = Number(args.taskId ?? args.task_id);
            const task = tasks.find((item) => Number(item.id) === taskId);
            const project = projects.find((item) => Number(item.id) === Number(task?.capture_project_id));
            let savedZones: unknown[] = [];
            try {
              const design = project?.layer_design_json
                ? (JSON.parse(String(project.layer_design_json)) as {
                    no_pressure_zones?: unknown[];
                  })
                : null;
              savedZones = Array.isArray(design?.no_pressure_zones) ? design.no_pressure_zones : [];
            } catch {
              savedZones = [];
            }
            (window as unknown as Record<string, unknown>).__ps_e2e_last_job_sheet_zones__ = savedZones;
            return {
              file_path: "/tmp/packstudio-e2e-jobsheet.pdf",
              unit: "mm",
              page_count: 1,
              page_width_mm: 210,
              page_height_mm: 297,
              file_size_bytes: 42_500,
              task_code: "DEMO-PS-V1-FLAT",
              project_name: "DEMO-PS-V1-FLAT 【演示】平面书画样张",
              qr_content: "PACKSTUDIO:DEMO-PS-V1-FLAT",
              qr_module_count: 25,
              has_sample_photo: true,
              has_orientation_record: true,
              has_orientation_photo: false,
              support_block_count: 0,
              equipment_name: "振动刀-默认",
              material_name: "无酸 EPE 珍珠棉",
              material_unfinalized: false,
              layer_count: 1,
              sheet_count: 1,
              has_box_design: true,
              warnings: [],
              generated_at: now,
            };
          }
          default:
            return null;
        }
      },
    };
  }, options);
}

const ALL_TABS: Array<{ label: string; expectedHeading: RegExp }> = [
  { label: "新建向导", expectedHeading: /新建包装任务向导/ },
  { label: "任务", expectedHeading: /包装设计任务/ },
  { label: "取型", expectedHeading: /标定与透视校正/ },
  { label: "拼板批次", expectedHeading: /多任务拼板排版与耗材分摊|生产批次详情/ },
  { label: "外箱装载", expectedHeading: /外箱三维装载设计|装载单参数/ },
  { label: "成本报表", expectedHeading: /月度耗材成本报表/ },
  { label: "材料库", expectedHeading: /材料档案库/ },
  { label: "设备库", expectedHeading: /设备档案库/ },
  { label: "使用流程", expectedHeading: /车间作业使用流程/ },
  { label: "设置与关于", expectedHeading: /系统设置、数据备份与关于/ },
];

test("PackStudio release smoke: 9 tabs, backup-first clean & 5-status demo, standard defaults, workflow guide, 3D loading view, export PDF", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") {
      consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  await installTauriMock(page);

  // 1. 启动与 9 页签顶栏布局校验
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /PackStudio/ })).toBeVisible();
  await expect(page.getByText(/计算服务 v1\.0\.0/)).toBeVisible();
  await expect(page.getByText(/SQLite 3\.54\.1/)).toBeVisible();

  const refreshBox = await page.getByRole("button", { name: "检测服务" }).boundingBox();
  expect(refreshBox).not.toBeNull();
  expect(refreshBox!.height).toBeLessThan(40);
  const topbarOverflow = await page.evaluate(() => {
    const header = document.querySelector("header.topbar");
    return header ? header.scrollWidth - header.clientWidth : 0;
  });
  expect(topbarOverflow).toBeLessThanOrEqual(1);

  // 2. 逐页签切换（共 9 个页签，含「使用流程」）
  for (const tab of ALL_TABS) {
    const btn = page.getByRole("tab", { name: tab.label, exact: true });
    await btn.click();
    await expect(btn).toHaveAttribute("aria-selected", "true");
    await expect(page.locator("main")).toContainText(tab.expectedHeading);
  }

  // 3. 新建旧用户任务（用于验证「先备份后清旧」确实清掉旧任务）
  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await page.getByRole("button", { name: "+ 新建任务" }).click();
  await page.getByLabel("文物名称 *").fill("冒烟测试旧青铜爵");
  await page.getByLabel("文物/任务编号 *").fill("SMOKE-OLD-001");
  await page.getByLabel("长 (mm)").fill("180");
  await page.getByLabel("宽 (mm)").fill("120");
  await page.getByLabel("高 (mm)").fill("210");
  await page.getByLabel("重量 (g)").fill("1250");
  await page.getByRole("button", { name: "仅创建任务" }).click();
  await expect(page.locator("main")).toContainText("SMOKE-OLD-001");

  // 4. 设置页：先备份清旧并导入演示数据（验证二次确认列出条数、备份路径回执、旧任务消失、5 状态演示链齐备）
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "先备份清旧并导入演示数据" }).click();
  await expect(page.locator("main")).toContainText("二次确认：先完整备份");
  await expect(page.locator("main")).toContainText("非演示 1 / 演示 0");
  await page.getByRole("button", { name: "确认：先备份再清旧并导入演示" }).click();
  await expect(page.locator("main")).toContainText("packstudio_backup_pre_clean_20261215_140500");

  // 回到任务页验证旧任务消失且 5 种状态的演示任务齐备
  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await expect(page.locator("main")).not.toContainText("SMOKE-OLD-001");
  for (const code of [
    "DEMO-PS-V1-FLAT",
    "DEMO-PS-V1-VASE",
    "DEMO-PS-V1-BOWL",
    "DEMO-PS-V1-ORNAMENT",
    "DEMO-PS-V1-DING",
  ]) {
    await expect(page.locator("main")).toContainText(code);
  }

  // 点击带 legacy partial box_design_json 的待试装任务，确保不崩且全页签仍可切换
  await page.locator("tr", { hasText: "DEMO-PS-V1-BOWL" }).click();
  await expect(page.locator("main")).toContainText("190.0 × 146.0 × 80.0 mm");
  for (const tab of ALL_TABS) {
    const btn = page.getByRole("tab", { name: tab.label, exact: true });
    await btn.click();
    await expect(btn).toHaveAttribute("aria-selected", "true");
    await expect(page.locator("main")).toContainText(tab.expectedHeading);
  }

  // 5. 清除演示数据后标准内置档案依然保留，随后再重导演示数据供后续步骤检验
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "清除演示数据" }).click();
  await page.getByRole("button", { name: "确认清除演示" }).click();
  await expect(page.locator("main")).toContainText("标准内置档案与真实任务已保留");

  await page.getByRole("tab", { name: "材料库", exact: true }).click();
  await expect(page.locator("main")).toContainText("无酸 EPE 珍珠棉");
  await expect(page.locator("main")).toContainText("EPE-DEFAULT");
  await expect(page.locator("main")).toContainText("无酸 EVA 泡棉");
  await expect(page.locator("main")).toContainText("酸性普通瓦楞纸板（禁用示例）");

  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "导入演示数据（保留现有任务）" }).click();
  await expect(page.locator("main")).toContainText("已导入完整流程演示数据");

  // 6. 「使用流程」页：验证 13 步引导并一键跳转至演示任务「取型」
  await page.getByRole("tab", { name: "使用流程", exact: true }).click();
  await expect(page.locator("main")).toContainText("13 步标准操作指南");
  await page.locator(".flow-chip", { hasText: "三视图取型" }).click();
  await expect(page.locator("main")).toContainText("三视图取型");
  await page.getByRole("button", { name: /打开三视图瓶体实操/ }).first().click();
  await expect(page.getByRole("tab", { name: "取型", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  await expect(page.locator("main")).toContainText("DEMO-PS-V1-VASE");

  // 7. 「外箱装载」：调出多件多层演示装载单，校验 2D 编号并与 3D 立体视图切换一致
  await page.getByRole("tab", { name: "外箱装载", exact: true }).click();
  await page
    .locator(".history-item", { hasText: "【演示】巡展多件多层装载单" })
    .getByRole("button", { name: "回看" })
    .click();
  await expect(page.locator("svg.floor-svg")).toBeVisible();
  await expect(page.locator("svg.floor-svg")).toContainText("DEMO-PS-V1-DING");
  await expect(page.locator("svg.floor-svg")).toContainText("DEMO-PS-V1-VASE");

  await page.getByTestId("crate-view-3d-btn").click();
  const has3DCanvas = await page
    .getByTestId("crate-3d-canvas")
    .isVisible({ timeout: 3000 })
    .catch(() => false);
  if (has3DCanvas) {
    // 3D rendered successfully: test layer isolation toggle & switch back to 2D
    const isolateCheckbox = page.getByTestId("crate-3d-isolate-layer");
    await isolateCheckbox.check();
    await expect(page.getByTestId("crate-3d-view")).toContainText("当前显示 2 / 3 件");
    await isolateCheckbox.uncheck();
    await expect(page.getByTestId("crate-3d-view")).toContainText("当前显示 3 / 3 件");
    await page.getByTestId("crate-view-2d-btn").click();
    await expect(page.locator("svg.floor-svg")).toBeVisible();
  } else {
    // Headless environment without WebGL: must cleanly fall back to 2D with notice
    await expect(page.getByTestId("webgl-fallback-notice")).toBeVisible();
    await expect(page.locator("svg.floor-svg")).toBeVisible();
  }

  // 8. 打开设计并导出作业单 PDF
  await page.getByRole("tab", { name: "任务", exact: true }).click();
  const flatRow = page.locator("tr", { hasText: "DEMO-PS-V1-FLAT" });
  await flatRow.getByRole("button", { name: "打开设计" }).click();
  await expect(page.getByRole("tab", { name: "取型", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  await page.getByRole("button", { name: /导出作业单 PDF（一页一任务）/ }).click();
  await expect(page.locator("body")).toContainText("packstudio-e2e-jobsheet.pdf");

  const invoked = await page.evaluate(
    () =>
      (window as unknown as { __PACKSTUDIO_E2E_COMMANDS__: Array<{ cmd: string }> })
        .__PACKSTUDIO_E2E_COMMANDS__
  );
  expect(invoked.some((entry) => entry.cmd === "backup_clean_and_import_demo")).toBe(true);
  expect(invoked.some((entry) => entry.cmd === "generate_job_sheet_pdf")).toBe(true);

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});

test("Crate loading 3D view falls back cleanly to 2D with Chinese notice when WebGL is unavailable", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") {
      consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  await installTauriMock(page, { disableWebGL: true });
  await page.goto("/");

  // Import demo dataset so we have a saved multi-layer loading plan
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "导入演示数据（保留现有任务）" }).click();

  await page.getByRole("tab", { name: "外箱装载", exact: true }).click();
  await page
    .locator(".history-item", { hasText: "【演示】巡展多件多层装载单" })
    .getByRole("button", { name: "回看" })
    .click();
  await expect(page.locator("svg.floor-svg")).toBeVisible();

  await page.getByTestId("crate-view-3d-btn").click();
  await expect(page.getByTestId("webgl-fallback-notice")).toBeVisible();
  await expect(page.getByTestId("webgl-fallback-notice")).toContainText("已自动回退至分层俯视图");
  await expect(page.locator("svg.floor-svg")).toBeVisible();

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});

test("Three-view approximate 3D visual hull preview: missing-view prompt, bottle generation, layer validation & STL export", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];

  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  await installTauriMock(page);
  await page.goto("/");

  // Import demo dataset
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "导入演示数据（保留现有任务）" }).click();
  await expect(page.locator("main")).toContainText("已导入完整流程演示数据");

  // 1) Missing side/front view case (DEMO-PS-V1-FLAT): must explicitly prompt missing views
  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await page
    .locator("tr", { hasText: "DEMO-PS-V1-FLAT" })
    .getByRole("button", { name: "打开设计" })
    .click();
  await page.getByTestId("tab-visual-hull-3d").click();
  await expect(page.getByTestId("vh-disclaimer-banner")).toContainText("非测量级");
  await expect(page.getByTestId("vh-disclaimer-banner")).toContainText("严禁作为切割依据");
  await expect(page.getByTestId("vh-missing-view-alert")).toContainText("侧面图");
  await expect(page.getByTestId("vh-missing-view-alert")).toContainText("正面图");
  await expect(page.getByTestId("vh-generate-btn")).toBeDisabled();

  // 2) Complete 3-view vase (DEMO-PS-V1-VASE): generate, inspect bbox deviation <= 5mm, isolate layer & export STL
  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await page
    .locator("tr", { hasText: "DEMO-PS-V1-VASE" })
    .getByRole("button", { name: "打开设计" })
    .click();
  await page.getByTestId("tab-visual-hull-3d").click();
  await expect(page.getByTestId("vh-missing-view-alert")).toHaveCount(0);
  await expect(page.getByTestId("vh-generate-btn")).toBeEnabled();

  await page.getByTestId("vh-generate-btn").click();
  await expect(page.getByTestId("vh-bbox-status-badge")).toContainText("偏差 ≤ 5 mm");
  await expect(page.getByTestId("vh-layer-validation-badge")).toContainText("全部层 ≤ 5 mm");
  await expect(page.getByTestId("vh-layer-overlay-svg")).toBeVisible();

  // Layer isolation toggle works cleanly
  await page.getByTestId("vh-isolate-layer-2").click();
  await page.getByTestId("vh-isolate-all").click();

  // Export approximate STL with mandatory filename tag
  await page.getByTestId("vh-export-stl-btn").click();
  await expect(page.getByTestId("vh-stl-export-receipt")).toContainText(
    "近似模型-三视图生成-非测量级.stl"
  );

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});

test("Newcomer wizard end-to-end: default entry, zero advanced settings & zero parameter inputs, reaches job sheet PDF", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  await installTauriMock(page);
  await page.goto("/");

  // Default entry must be 「新建向导」
  await expect(page.getByRole("tab", { name: "新建向导", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  await expect(page.getByTestId("wizard-step-1")).toBeVisible();

  // Step 1: pick artifact type (瓶体) — zero inputs
  await expect(page.locator("[data-testid='wizard-step-1'] input[type='text'], [data-testid='wizard-step-1'] input[type='number']")).toHaveCount(0);
  await page.getByTestId("wizard-type-vase").click();
  await expect(page.getByTestId("wizard-step-1")).toContainText("无酸 EPE 珍珠棉");
  await expect(page.getByTestId("wizard-step-1")).toContainText("30 mm");
  await page.getByTestId("wizard-next-step1").click();

  // Step 2: 3-view prompt & sample photo import — zero text/number inputs
  await expect(page.getByTestId("wizard-step-2")).toBeVisible();
  await expect(page.getByTestId("wizard-view-card-top")).toContainText("必传");
  await expect(page.getByTestId("wizard-view-card-front")).toContainText("必传");
  await expect(page.getByTestId("wizard-view-card-side")).toContainText("必传");
  await page.getByTestId("wizard-load-sample-photos").click();
  await expect(page.getByTestId("wizard-next-step2")).toBeEnabled();
  await page.getByTestId("wizard-next-step2").click();

  // Step 3: auto calibration & contour extraction succeeds without manual panel or inputs
  await expect(page.getByTestId("wizard-step-3")).toBeVisible();
  await expect(page.getByTestId("wizard-calib-success")).toBeVisible();
  await expect(page.getByTestId("wizard-manual-fix-panel")).toHaveCount(0);
  await expect(page.getByTestId("wizard-advanced-body")).toHaveCount(0);
  await page.getByTestId("wizard-next-step3").click();

  // Step 4: automatic layering & nesting
  await expect(page.getByTestId("wizard-step-4")).toBeVisible();
  await expect(page.getByTestId("wizard-step-4")).toContainText("零重叠零越界校验通过");
  await page.getByTestId("wizard-next-step4").click();

  // Step 5: preview confirmation (approx 3D + box dims + material usage) with Advanced Settings collapsed
  await expect(page.getByTestId("wizard-step-5")).toBeVisible();
  await expect(page.getByTestId("wizard-preview-3d")).toContainText("近似三维预览");
  await expect(page.getByTestId("wizard-preview-box")).toContainText("GB/T 23862");
  await expect(page.getByTestId("wizard-preview-material")).toContainText("无酸 EPE 珍珠棉");
  await expect(page.getByTestId("wizard-advanced-body")).toHaveCount(0);
  await page.getByTestId("wizard-next-step5").click();

  // Step 6: generate job sheet PDF
  await expect(page.getByTestId("wizard-step-6")).toBeVisible();
  await page.getByTestId("wizard-generate-jobsheet-btn").click();
  await expect(page.getByTestId("wizard-jobsheet-receipt")).toContainText(
    "packstudio-e2e-jobsheet.pdf"
  );

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});

test("Wizard advanced settings live preview, mid-way draft save/resume, and auto-calibration failure manual fallback", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  // Start with auto-calibration failure enabled to verify manual correction appears ONLY on failure
  await installTauriMock(page, { failAutoCalibration: true });
  await page.goto("/");

  await page.getByTestId("wizard-type-flat_painting").click();
  await page.getByTestId("wizard-next-step1").click();
  await page.getByTestId("wizard-load-sample-photos").click();
  await page.getByTestId("wizard-next-step2").click();

  // Step 3 must display manual fix panel on auto-calibration failure
  await expect(page.getByTestId("wizard-manual-fix-panel")).toBeVisible();
  const stage = page.locator(".stage-canvas-wrap");
  const box = await stage.boundingBox();
  expect(box).not.toBeNull();
  await page.mouse.click(box!.x + box!.width * 0.15, box!.y + box!.height * 0.85);
  await page.mouse.click(box!.x + box!.width * 0.65, box!.y + box!.height * 0.85);
  await page.getByTestId("wizard-apply-manual-calib").click();
  await expect(page.getByTestId("wizard-calib-success")).toBeVisible();

  await page.getByTestId("wizard-next-step3").click();
  await page.getByTestId("wizard-next-step4").click();
  await expect(page.getByTestId("wizard-step-5")).toBeVisible();

  // Expand Advanced Settings and verify live preview update on box outer dimensions
  const beforeOuter = await page.getByTestId("wizard-box-outer-dims").textContent();
  await page.getByTestId("wizard-advanced-toggle").click();
  await expect(page.getByTestId("wizard-advanced-body")).toBeVisible();
  await page.getByTestId("adv-side-buffer-mm").fill("45");
  await expect(page.getByTestId("wizard-box-outer-dims")).not.toHaveText(beforeOuter || "");

  // Save draft mid-way and exit to Tasks, then reload and resume draft
  await page.getByTestId("wizard-save-draft-btn").click();
  await expect(page.getByRole("tab", { name: "任务", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );

  await page.reload();
  await expect(page.getByTestId("wizard-draft-banner")).toBeVisible();
  await page.getByTestId("wizard-resume-draft-btn").click();
  await expect(page.getByTestId("wizard-step-5")).toBeVisible();

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});

test("Enriched 5 demo cases failure-to-fix records & workflow guide direct case deep links", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  await installTauriMock(page);
  await page.goto("/");

  // Import demo dataset
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "导入演示数据（保留现有任务）" }).click();
  await expect(page.locator("main")).toContainText("已导入完整流程演示数据");

  // Open Workflow Guide and verify 5-case matrix + direct deep links
  await page.getByRole("tab", { name: "使用流程", exact: true }).click();
  await expect(page.getByTestId("guide-demo-cases-matrix")).toBeVisible();
  for (const code of [
    "DEMO-PS-V1-FLAT",
    "DEMO-PS-V1-BOWL",
    "DEMO-PS-V1-VASE",
    "DEMO-PS-V1-ORNAMENT",
    "DEMO-PS-V1-DING",
  ]) {
    await expect(page.getByTestId(`guide-case-${code}`)).toBeVisible();
  }

  // Case 1 failure->fix: BOWL gap 5.0 mm -> 3.0 mm
  await page
    .getByTestId("guide-case-DEMO-PS-V1-BOWL")
    .getByRole("button", { name: "试装记录" })
    .click();
  await expect(page.getByRole("tab", { name: "任务", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  await expect(page.getByTestId("trials-failure-fix-summary")).toContainText("5.0 mm");
  await expect(page.getByTestId("trials-failure-fix-summary")).toContainText("3.0 mm");
  await expect(page.getByTestId("trials-failure-fix-summary")).toContainText("-2.0 mm");

  // Case 2 failure->fix: ORNAMENT contour missed edge 142.0 mm -> 160.0 mm
  await page.getByRole("tab", { name: "使用流程", exact: true }).click();
  await page
    .getByTestId("guide-case-DEMO-PS-V1-ORNAMENT")
    .getByRole("button", { name: "修正留痕" })
    .click();
  await expect(page.getByTestId("task-failure-fix-summary")).toContainText("142.0 mm");
  await expect(page.getByTestId("task-failure-fix-summary")).toContainText("160.0 mm");

  // Step 9 deep link directly recalls demo crate loading plan
  await page.getByRole("tab", { name: "使用流程", exact: true }).click();
  await page.locator(".flow-chip", { hasText: "外箱装载" }).click();
  await page.getByRole("button", { name: /打开演示装载单/ }).first().click();
  await expect(page.getByRole("tab", { name: "外箱装载", exact: true })).toHaveAttribute(
    "aria-selected",
    "true"
  );
  await expect(page.locator("svg.floor-svg")).toBeVisible();

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});

test("Photo-mode no-pressure zones: draw, edit, persist, yellow check, regenerate, scan UI stays clean", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  async function mmToClient(xMm: number, yMm: number): Promise<{ x: number; y: number }> {
    const viewport = page.getByTestId("capture-viewport");
    await expect(viewport).toBeVisible();
    const box = await viewport.boundingBox();
    expect(box).not.toBeNull();
    const photoW = 480;
    const photoH = 360;
    const pxPerMm = 2;
    const pad = 44;
    const availW = Math.max(100, box!.width - pad * 2);
    const availH = Math.max(100, box!.height - pad * 2);
    const scale = Math.max(0.05, Math.min(8, Math.min(availW / photoW, availH / photoH)));
    const panX = (box!.width - photoW * scale) / 2;
    const panY = (box!.height - photoH * scale) / 2;
    return {
      x: box!.x + panX + xMm * pxPerMm * scale,
      y: box!.y + panY + yMm * pxPerMm * scale,
    };
  }

  await installTauriMock(page);
  await page.goto("/");
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "导入演示数据（保留现有任务）" }).click();
  await expect(page.locator("main")).toContainText("已导入完整流程演示数据");

  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await page
    .locator("tr", { hasText: "DEMO-PS-V1-VASE" })
    .getByRole("button", { name: "打开设计" })
    .click();
  await expect(page.getByTestId("capture-photo-view")).toBeVisible();
  await page.getByTestId("card-view-top").click();
  await page.getByRole("button", { name: "适应" }).click();

  const panel = page.getByTestId("no-pressure-zone-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toContainText("禁压区避让");
  await expect(panel).not.toContainText("no_pressure");
  await expect(panel).not.toContainText("NO_PRESSURE_ZONE");
  await expect(panel).not.toContainText("already_clear");
  await expect(panel).not.toContainText("layer_scope");
  await expect(panel).not.toContainText("clearance_mm");

  await page.getByTestId("npz-draw-rect-btn").click();
  await expect(page.getByTestId("npz-drawing-tip")).toContainText("框选不可受压的矩形范围");
  const rectStart = await mmToClient(200, 70);
  const rectEnd = await mmToClient(228, 100);
  await page.mouse.move(rectStart.x, rectStart.y);
  await page.mouse.down();
  await page.mouse.move(rectEnd.x, rectEnd.y, { steps: 8 });
  await page.mouse.up();

  const rectItem = page.getByTestId("npz-list").locator(".npz-item-card").first();
  await expect(rectItem).toBeVisible();
  const rectId = (await rectItem.getAttribute("data-testid"))!.replace("npz-item-", "");
  await page.getByTestId(`npz-name-${rectId}`).fill("右侧口沿彩绘");
  await page.getByTestId(`npz-note-${rectId}`).fill("口沿彩绘不可受压");
  await page.getByTestId(`npz-clearance-${rectId}`).fill("6");
  await expect(page.getByTestId(`npz-scope-all-${rectId}`)).toHaveClass(/active/);
  await expect(page.getByTestId(`npz-scope-all-${rectId}`)).toContainText("全部层生效");
  await page.getByTestId(`npz-scope-specific-${rectId}`).click();
  await expect(page.getByTestId(`npz-layer-picker-${rectId}`)).toBeVisible();
  await expect(page.getByTestId(`npz-layer-picker-${rectId}`)).toContainText("选择生效层");
  await page.getByTestId(`npz-layer-check-${rectId}-L2`).check();
  await expect(page.getByTestId("npz-stale-banner")).toContainText("尚未重新生成分层");

  await page.getByTestId("export-jobsheet-pdf-btn").scrollIntoViewIfNeeded();
  await page.getByTestId("export-jobsheet-pdf-btn").click();
  await expect(page.locator(".rules-dialog")).toBeVisible();
  await expect(page.locator(".rules-dialog")).toContainText("禁压区存在未完成避让的生效层");
  await expect(page.locator(".rules-dialog")).not.toContainText("no_pressure");
  await page.locator(".rules-dialog").getByRole("button", { name: "取消" }).click();
  await expect(page.locator(".rules-dialog")).toHaveCount(0);

  await page.getByRole("button", { name: /重新生成分层方案|按三视图剖面重算分层/ }).click();
  await expect(page.getByTestId("layer-npz-badge-L2")).toBeVisible();
  await expect(page.getByTestId("layer-npz-badge-L1")).toHaveCount(0);
  await expect(page.getByTestId(`npz-status-${rectId}`)).toContainText("已在 1 层完成避让");
  await expect(page.getByTestId("npz-stale-banner")).toHaveCount(0);

  await page.getByTestId("export-jobsheet-pdf-btn").click();
  await expect(page.locator("body")).toContainText("packstudio-e2e-jobsheet.pdf");
  await expect(page.locator(".rules-dialog")).toHaveCount(0);

  await page.getByTestId("npz-draw-poly-btn").click();
  const polyPts = [
    await mmToClient(12, 70),
    await mmToClient(28, 68),
    await mmToClient(30, 96),
    await mmToClient(14, 98),
  ];
  for (const pt of polyPts) {
    await page.mouse.click(pt.x, pt.y);
  }
  await page.getByTestId("npz-finish-poly-btn").click();
  await expect(page.getByTestId("npz-list").locator(".npz-item-card")).toHaveCount(2);
  const polyItem = page.getByTestId("npz-list").locator(".npz-item-card").nth(1);
  const polyId = (await polyItem.getAttribute("data-testid"))!.replace("npz-item-", "");
  await page.getByTestId(`npz-name-${polyId}`).fill("左侧耳饰");
  await expect(page.getByTestId(`npz-scope-all-${polyId}`)).toHaveClass(/active/);
  await page.getByRole("button", { name: /重新生成分层方案|按三视图剖面重算分层/ }).click();
  await expect(page.getByTestId("layer-npz-badge-L1")).toBeVisible();
  await expect(page.getByTestId(`npz-status-${polyId}`)).toContainText("已在 4 层完成避让");

  await page.waitForTimeout(400);
  await page.reload();
  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await page
    .locator("tr", { hasText: "DEMO-PS-V1-VASE" })
    .getByRole("button", { name: "打开设计" })
    .click();
  await expect(page.getByTestId("no-pressure-zone-panel")).toBeVisible();
  await expect(page.getByTestId("npz-list").locator(".npz-name-input").nth(0)).toHaveValue("右侧口沿彩绘");
  await expect(page.getByTestId("npz-list").locator(".npz-name-input").nth(1)).toHaveValue("左侧耳饰");
  await expect(page.getByTestId("npz-list").locator(".npz-note-input").nth(0)).toHaveValue("口沿彩绘不可受压");

  const restoredPoly = page.getByTestId("npz-list").locator(".npz-item-card").nth(1);
  const restoredPolyId = (await restoredPoly.getAttribute("data-testid"))!.replace("npz-item-", "");
  await page.getByTestId(`npz-delete-${restoredPolyId}`).click();
  await expect(page.getByTestId("npz-list").locator(".npz-item-card")).toHaveCount(1);

  await page.getByTestId("capture-mode-scan").click();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toBeVisible();
  await page.getByTestId("capture-mode-switch-confirm").click();
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();
  await expect(page.getByTestId("scan-step-bar")).toBeVisible();
  await expect(page.getByTestId("no-pressure-zone-panel")).toHaveCount(0);
  await expect(page.getByTestId("capture-scan-view")).not.toContainText("禁压区");
  await expect(page.getByTestId("capture-scan-view")).not.toContainText("还没有绑定包装任务");

  await page.getByTestId("capture-mode-photo").click();
  if (await page.getByTestId("capture-mode-switch-dialog").isVisible()) {
    await page.getByTestId("capture-mode-switch-confirm").click();
  }
  await expect(page.getByTestId("no-pressure-zone-panel")).toBeVisible();
  await expect(page.getByTestId("npz-list").locator(".npz-name-input").nth(0)).toHaveValue("右侧口沿彩绘");

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});

test("Scan-slice persist and export drop leftover photo no-pressure zones", async ({ page }) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => {
    pageErrors.push(`${err.name}: ${err.message}`);
  });

  async function mmToClient(xMm: number, yMm: number): Promise<{ x: number; y: number }> {
    const viewport = page.getByTestId("capture-viewport");
    await expect(viewport).toBeVisible();
    const box = await viewport.boundingBox();
    expect(box).not.toBeNull();
    const photoW = 480;
    const photoH = 360;
    const pxPerMm = 2;
    const pad = 44;
    const availW = Math.max(100, box!.width - pad * 2);
    const availH = Math.max(100, box!.height - pad * 2);
    const scale = Math.max(0.05, Math.min(8, Math.min(availW / photoW, availH / photoH)));
    const panX = (box!.width - photoW * scale) / 2;
    const panY = (box!.height - photoH * scale) / 2;
    return {
      x: box!.x + panX + xMm * pxPerMm * scale,
      y: box!.y + panY + yMm * pxPerMm * scale,
    };
  }

  await installTauriMock(page, { posedScanModel: true });
  await page.goto("/");
  await page.getByRole("tab", { name: "设置与关于", exact: true }).click();
  await page.getByRole("button", { name: "导入演示数据（保留现有任务）" }).click();
  await expect(page.locator("main")).toContainText("已导入完整流程演示数据");

  await page.getByRole("tab", { name: "任务", exact: true }).click();
  await page
    .locator("tr", { hasText: "DEMO-PS-V1-VASE" })
    .getByRole("button", { name: "打开设计" })
    .click();
  await expect(page.getByTestId("capture-photo-view")).toBeVisible();
  await page.getByTestId("card-view-top").click();
  await page.getByRole("button", { name: "适应" }).click();

  await page.getByTestId("npz-draw-rect-btn").click();
  const rectStart = await mmToClient(200, 70);
  const rectEnd = await mmToClient(228, 100);
  await page.mouse.move(rectStart.x, rectStart.y);
  await page.mouse.down();
  await page.mouse.move(rectEnd.x, rectEnd.y, { steps: 8 });
  await page.mouse.up();
  const rectItem = page.getByTestId("npz-list").locator(".npz-item-card").first();
  await expect(rectItem).toBeVisible();
  const rectId = (await rectItem.getAttribute("data-testid"))!.replace("npz-item-", "");
  await page.getByTestId(`npz-name-${rectId}`).fill("右侧口沿彩绘");
  await page.getByRole("button", { name: /重新生成分层方案|按三视图剖面重算分层/ }).click();
  await expect(page.getByTestId(`npz-status-${rectId}`)).toContainText("已在");

  await page.getByTestId("capture-mode-scan").click();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toBeVisible();
  await page.getByTestId("capture-mode-switch-confirm").click();
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();
  await expect(page.getByTestId("no-pressure-zone-panel")).toHaveCount(0);
  await page.getByTestId("scan-step-layers").getByRole("button").click();
  await expect(page.getByTestId("scan-slice-card")).toBeVisible();
  await page.getByTestId("scan-generate-layer-plan-btn").click();
  await expect(page.getByTestId("scan-layers-outcome")).toBeVisible();

  await expect
    .poll(async () => {
      return page.evaluate(() => {
        const raw = window.sessionStorage.getItem("__ps_e2e_projects__");
        const projects = raw
          ? (JSON.parse(raw) as Array<{ name?: string; layer_design_json?: string | null }>)
          : [];
        const vase =
          projects.find((project) => String(project.name || "").includes("三视图瓶体")) ?? projects[0];
        const saved = vase?.layer_design_json ? JSON.parse(vase.layer_design_json) : null;
        return {
          slice_source: saved?.plan?.slice_source ?? null,
          no_pressure_zones: saved?.no_pressure_zones ?? null,
        };
      });
    })
    .toEqual({ slice_source: "scan_slice", no_pressure_zones: [] });

  await page.getByTestId("capture-mode-photo").click();
  if (await page.getByTestId("capture-mode-switch-dialog").isVisible()) {
    await page.getByTestId("capture-mode-switch-confirm").click();
  }
  await expect(page.getByTestId("no-pressure-zone-panel")).toHaveCount(0);
  await page.getByTestId("export-jobsheet-pdf-btn").scrollIntoViewIfNeeded();
  await page.getByTestId("export-jobsheet-pdf-btn").click();
  if (await page.locator(".rules-dialog").isVisible()) {
    await expect(page.locator(".rules-dialog")).not.toContainText("禁压区存在未完成避让的生效层");
    await expect(page.locator(".rules-dialog")).not.toContainText("右侧口沿彩绘");
    await page.locator(".rules-dialog").getByRole("checkbox").check();
    await page.locator(".rules-dialog").locator("textarea").fill("扫描切片导出核对");
    await page.locator(".rules-dialog").getByRole("button", { name: "确认后继续" }).click();
  }
  await expect(page.locator("body")).toContainText("packstudio-e2e-jobsheet.pdf");
  const exportedZones = await page.evaluate(
    () => (window as unknown as Record<string, unknown>).__ps_e2e_last_job_sheet_zones__
  );
  expect(exportedZones ?? []).toEqual([]);

  await page.getByTestId("export-outsource-zip-btn").click();
  if (await page.locator(".rules-dialog").isVisible()) {
    await expect(page.locator(".rules-dialog")).not.toContainText("禁压区存在未完成避让的生效层");
    await page.locator(".rules-dialog").getByRole("checkbox").check();
    await page.locator(".rules-dialog").locator("textarea").fill("扫描切片外协核对");
    await page.locator(".rules-dialog").getByRole("button", { name: "确认后继续" }).click();
  }
  await expect(page.locator("body")).toContainText("packstudio-e2e-outsource.zip");
  const outsourceZones = await page.evaluate(
    () => (window as unknown as Record<string, unknown>).__ps_e2e_last_outsource_zones__
  );
  expect(outsourceZones ?? []).toEqual([]);

  await page.getByRole("button", { name: /重新生成分层方案|按三视图剖面重算分层/ }).click();
  await expect(page.getByTestId("no-pressure-zone-panel")).toBeVisible();
  await expect(page.getByTestId("npz-list").locator(".npz-name-input").nth(0)).toHaveValue("右侧口沿彩绘");

  await page.getByTestId("capture-mode-scan").click();
  await expect(page.getByTestId("capture-mode-switch-dialog")).toBeVisible();
  await page.getByTestId("capture-mode-switch-confirm").click();
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();
  await page.getByTestId("scan-step-layers").getByRole("button").click();
  await expect(page.getByTestId("scan-slice-card")).toBeVisible();
  await page.getByTestId("scan-generate-layer-plan-btn").click();
  await expect(page.getByTestId("scan-layers-outcome")).toBeVisible();

  await expect
    .poll(async () => {
      return page.evaluate(() => {
        const raw = window.sessionStorage.getItem("__ps_e2e_projects__");
        const projects = raw
          ? (JSON.parse(raw) as Array<{ name?: string; layer_design_json?: string | null }>)
          : [];
        const vase =
          projects.find((project) => String(project.name || "").includes("三视图瓶体")) ?? projects[0];
        const saved = vase?.layer_design_json ? JSON.parse(vase.layer_design_json) : null;
        return {
          slice_source: saved?.plan?.slice_source ?? null,
          no_pressure_zones: saved?.no_pressure_zones ?? null,
        };
      });
    })
    .toEqual({ slice_source: "scan_slice", no_pressure_zones: [] });

  await page.getByTestId("scan-goto-jobsheet-btn").click();
  await expect(page.getByRole("heading", { name: /包装设计任务/ })).toBeVisible();
  await page.getByRole("button", { name: "导出作业单 PDF" }).first().click();
  if (await page.locator(".rules-dialog").isVisible()) {
    await expect(page.locator(".rules-dialog")).not.toContainText("禁压区存在未完成避让的生效层");
    await expect(page.locator(".rules-dialog")).not.toContainText("右侧口沿彩绘");
    await page.locator(".rules-dialog").getByRole("checkbox").check();
    await page.locator(".rules-dialog").locator("textarea").fill("扫描切片导出核对");
    await page.locator(".rules-dialog").getByRole("button", { name: "确认后继续" }).click();
  }
  await expect(page.locator("body")).toContainText("packstudio-e2e-jobsheet.pdf");
  const taskExportedZones = await page.evaluate(
    () => (window as unknown as Record<string, unknown>).__ps_e2e_last_job_sheet_zones__
  );
  expect(taskExportedZones ?? []).toEqual([]);

  expect(consoleErrors, `Console errors detected:\n${consoleErrors.join("\n")}`).toEqual([]);
  expect(pageErrors, `Uncaught page errors detected:\n${pageErrors.join("\n")}`).toEqual([]);
});
