import { expect, test, type Page } from "@playwright/test";

/**
 * Pack-34 E2E Acceptance Suite: Scan Slicing Warnings Closed Loop
 * 1. Empty-layer fallback (L2←L1) + multi-component 2D convex-hull merge (L3) +
 *    minor disconnected island diagnostic (L4):
 *    - Step 3 converged 1-line warning banner (collapsed by default, expandable, clickable layer jump)
 *    - TaskScanModelPanel completion notice surfaces warning tone instead of pure green
 *    - Overall3DPreview generalized `!` warning dots & warning HUD
 *    - ScanLayerPreview header alert pill, chip badges, exact per-layer detail, ZERO duplicate warning
 *      rendering on multi-component layers (fixes L79-82 bug), and distinct minor-island diagnostics
 *    - Export action triggers RulesCheckDialog yellow cards with checkbox + reason acknowledgement
 * 2. Clean scan model: zero slicing warning banner / pills / warning dots.
 * 3. Legacy SQLite layer_design_json containing historical L307 policy sentence: zero false alarms.
 */

type ScenarioKind = "anomalies" | "clean" | "legacy_policy_only";

async function installSlicingWarningsMock(page: Page, scenario: ScenarioKind): Promise<void> {
  await page.addInitScript((mode: ScenarioKind) => {
    const now = "2026-12-24 17:30:00";

    function toBase64(buf: ArrayBuffer): string {
      const bytes = new Uint8Array(buf);
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) {
        bin += String.fromCharCode(...bytes.subarray(i, Math.min(i + 0x8000, bytes.length)));
      }
      return btoa(bin);
    }

    function makeSimpleMesh(heightMm = 120.0) {
      const r = 40;
      const verts = new Float32Array([
        -r, -r, 0,
        r, -r, 0,
        r, r, 0,
        -r, r, 0,
        -r, -r, heightMm,
        r, -r, heightMm,
        r, r, heightMm,
        -r, r, heightMm,
      ]);
      const idxs = new Uint32Array([
        0, 2, 1, 0, 3, 2,
        4, 5, 6, 4, 6, 7,
        0, 1, 5, 0, 5, 4,
        2, 3, 7, 2, 7, 6,
        1, 2, 6, 1, 6, 5,
        3, 0, 4, 3, 4, 7,
      ]);
      return {
        vertices_f32_b64: toBase64(verts.buffer),
        indices_u32_b64: toBase64(idxs.buffer),
        preview_vertex_count: 8,
        preview_triangle_count: 12,
        is_decimated: false,
        center_offset_mm: [0, 0, 0],
        original_face_count: 12,
      };
    }

    function rectPoly(halfW: number, halfH: number): [number, number][] {
      return [
        [-halfW, -halfH],
        [halfW, -halfH],
        [halfW, halfH],
        [-halfW, halfH],
      ];
    }

    function makeLayer(
      idx: number,
      halfW: number,
      halfH: number,
      extra: Record<string, unknown> = {}
    ) {
      const gap = 5;
      const outW = halfW + gap;
      const outH = halfH + gap;
      return {
        layer_index: idx,
        layer_code: `L${idx}`,
        z_start_mm: (idx - 1) * 30,
        z_end_mm: idx * 30,
        thickness_mm: 30,
        scale_ratio: 1,
        scale_x_ratio: 1,
        scale_y_ratio: 1,
        scale_source: "scan_slice",
        offset_mm: gap,
        bbox_mm: {
          min_x_mm: -outW,
          max_x_mm: outW,
          min_y_mm: -outH,
          max_y_mm: outH,
          width_mm: outW * 2,
          height_mm: outH * 2,
        },
        section_bbox_mm: {
          min_x_mm: -halfW,
          max_x_mm: halfW,
          min_y_mm: -halfH,
          max_y_mm: halfH,
          width_mm: halfW * 2,
          height_mm: halfH * 2,
        },
        area_mm2: outW * outH * 4,
        perimeter_mm: (outW + outH) * 4,
        raw_vertex_count: 4,
        polyline_mm: rectPoly(outW, outH),
        section_polyline_mm: rectPoly(halfW, halfH),
        bezier_segments_mm: [],
        support_blocks: [],
        slice_sample_count: 10,
        ...extra,
      };
    }

    function buildPlanForMode(targetMode: ScenarioKind) {
      const basePlan = {
        unit: "mm",
        slice_source: "scan_slice",
        artifact_height_mm: 120,
        sheet_thickness_mm: 30,
        layer_count: 4,
        total_liner_height_mm: 120,
        height_excess_mm: 0,
        default_offset_mm: 5,
        tolerance_mm: 0.5,
        profile_applied: false,
        model_filename: "双耳铜壶_扫描件.stl",
        model_bbox_mm: {
          min_x_mm: -40,
          max_x_mm: 40,
          min_y_mm: -40,
          max_y_mm: 40,
          min_z_mm: 0,
          max_z_mm: 120,
          length_x_mm: 80,
          width_y_mm: 80,
          height_z_mm: 120,
        },
        pose_rotation_deg: [0, 0, 15],
        pose_applied: true,
        cavity_policy: "outer_envelope_only",
      };

      if (targetMode === "anomalies") {
        return {
          ...basePlan,
          empty_fallback_layers: [2],
          empty_fallback_warning: true,
          multi_component_layers: [3],
          multi_component_warning: true,
          minor_component_layers: [4],
          dropped_minor_component_total: 2,
          policy_notes: ["轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面采用二维凸包外包合并。"],
          diagnostic_notes: [
            "L4 检测到 2 处微小分离岛（面积低于 max(1.0 mm², 主截面 1%)），已排除且未并入凸包轮廓。",
          ],
          warnings: [
            "L2 在 Z 30.0–60.0 mm 区间内无有效截面，已沿用相邻层 L1 外轮廓，请复核贴合度。",
            "L3 截面存在 2 个不连通主区域，已采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。",
          ],
          layers: [
            makeLayer(1, 40, 35, {
              is_empty_fallback: false,
              fallback_from_layer_index: null,
              fallback_from_layer_code: null,
              is_multi_component: false,
              component_count: 1,
              major_component_count: 1,
              dropped_minor_component_count: 0,
              merge_strategy: "none",
              warning: null,
            }),
            makeLayer(2, 40, 35, {
              is_empty_fallback: true,
              fallback_from_layer_index: 1,
              fallback_from_layer_code: "L1",
              is_multi_component: false,
              component_count: 0,
              major_component_count: 0,
              dropped_minor_component_count: 0,
              merge_strategy: "none",
              warning: "L2 在 Z 30.0–60.0 mm 区间内无有效截面，已沿用相邻层 L1 外轮廓，请复核贴合度。",
            }),
            makeLayer(3, 52, 34, {
              is_empty_fallback: false,
              fallback_from_layer_index: null,
              fallback_from_layer_code: null,
              is_multi_component: true,
              component_count: 2,
              major_component_count: 2,
              dropped_minor_component_count: 0,
              merge_strategy: "convex_hull",
              warning:
                "L3 截面存在 2 个不连通主区域，已采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。",
            }),
            makeLayer(4, 30, 30, {
              is_empty_fallback: false,
              fallback_from_layer_index: null,
              fallback_from_layer_code: null,
              is_multi_component: false,
              component_count: 3,
              major_component_count: 1,
              dropped_minor_component_count: 2,
              merge_strategy: "none",
              warning: null,
            }),
          ],
        };
      }

      if (targetMode === "legacy_policy_only") {
        // Historical SQLite schema: no new structured fields, only the old unconditional L307 note.
        return {
          ...basePlan,
          multi_component_layers: [],
          multi_component_warning: false,
          warnings: [
            "模型尚未保存摆正姿态，已按当前导入方向沿 Z 轴切片；建议先完成摆正。",
            "轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面已合并为并集外轮廓。",
          ],
          layers: [
            makeLayer(1, 40, 35, { is_multi_component: false, warning: null }),
            makeLayer(2, 38, 34, { is_multi_component: false, warning: null }),
            makeLayer(3, 35, 32, { is_multi_component: false, warning: null }),
            makeLayer(4, 30, 30, { is_multi_component: false, warning: null }),
          ],
        };
      }

      // Clean new schema
      return {
        ...basePlan,
        empty_fallback_layers: [],
        empty_fallback_warning: false,
        multi_component_layers: [],
        multi_component_warning: false,
        minor_component_layers: [],
        dropped_minor_component_total: 0,
        policy_notes: ["轮廓仅取各层截面外包轮廓，未挖内孔/内腔；多连通域截面采用二维凸包外包合并。"],
        diagnostic_notes: [],
        warnings: [],
        layers: [
          makeLayer(1, 40, 35, {
            is_empty_fallback: false,
            is_multi_component: false,
            component_count: 1,
            major_component_count: 1,
            dropped_minor_component_count: 0,
            merge_strategy: "none",
            warning: null,
          }),
          makeLayer(2, 38, 34, {
            is_empty_fallback: false,
            is_multi_component: false,
            component_count: 1,
            major_component_count: 1,
            dropped_minor_component_count: 0,
            merge_strategy: "none",
            warning: null,
          }),
          makeLayer(3, 35, 32, {
            is_empty_fallback: false,
            is_multi_component: false,
            component_count: 1,
            major_component_count: 1,
            dropped_minor_component_count: 0,
            merge_strategy: "none",
            warning: null,
          }),
          makeLayer(4, 30, 30, {
            is_empty_fallback: false,
            is_multi_component: false,
            component_count: 1,
            major_component_count: 1,
            dropped_minor_component_count: 0,
            merge_strategy: "none",
            warning: null,
          }),
        ],
      };
    }

    const mesh = makeSimpleMesh(120);
    const activeModelRecord = {
      id: 21,
      task_id: 1,
      version_no: 1,
      source_filename: "双耳铜壶_扫描件.stl",
      stored_path: "/tmp/scan_21.stl",
      file_format: "stl",
      file_size_bytes: 4096,
      vertex_count: 8,
      face_count: 12,
      unit_scale_factor: 1.0,
      unit_confirmed: true,
      unit_note: "mm (原值)",
      length_x_mm: 80,
      width_y_mm: 80,
      height_z_mm: 120,
      bbox_json: JSON.stringify({
        min_x_mm: -40,
        max_x_mm: 40,
        min_y_mm: -40,
        max_y_mm: 40,
        min_z_mm: 0,
        max_z_mm: 120,
        length_x_mm: 80,
        width_y_mm: 80,
        height_z_mm: 120,
      }),
      is_watertight: true,
      pose_source: "manual",
      pose_rotation_x_deg: 0,
      pose_rotation_y_deg: 0,
      pose_rotation_z_deg: 15,
      upright_length_x_mm: 80,
      upright_width_y_mm: 80,
      upright_height_z_mm: 120,
      upright_bbox_json: JSON.stringify({
        min_x_mm: -40,
        max_x_mm: 40,
        min_y_mm: -40,
        max_y_mm: 40,
        min_z_mm: 0,
        max_z_mm: 120,
        length_x_mm: 80,
        width_y_mm: 80,
        height_z_mm: 120,
      }),
      scanner_model: "Revopoint POP 4",
      is_active: true,
      is_repaired: false,
      parent_model_id: null,
      repair_summary_json: null,
      created_at: now,
      updated_at: now,
    };

    const preloadedPlan = mode === "legacy_policy_only" ? buildPlanForMode("legacy_policy_only") : null;
    let hasLayerPlan = Boolean(preloadedPlan);
    let lastRationalityPayload: Record<string, unknown> | null = null;
    let acknowledgedCalls = 0;

    const projectRecord: Record<string, unknown> = {
      id: 101,
      name: "双耳铜壶",
      photo_path: null,
      photo_filename: null,
      photo_width_px: null,
      photo_height_px: null,
      px_per_mm: null,
      threshold_value: 128,
      foreground_mode: "auto",
      offset_mm: 5.0,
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
      layer_design_json: preloadedPlan
        ? JSON.stringify({
            artifact_height_mm: 120,
            sheet_thickness_mm: 30,
            material_id: 1,
            export_mode: "multi_layer",
            plan: preloadedPlan,
            selected_layer_index: 1,
            show_layer_preview: true,
          })
        : null,
      nesting_design_json: null,
      front_photo_path: null,
      front_photo_filename: null,
      front_photo_width_px: null,
      front_photo_height_px: null,
      side_photo_path: null,
      side_photo_filename: null,
      side_photo_width_px: null,
      side_photo_height_px: null,
      three_view_json: null,
      created_at: now,
      updated_at: now,
    };

    const taskRecord: Record<string, unknown> = {
      id: 1,
      task_uid: "uid-slice-34",
      task_group_uid: "grp-slice-34",
      version_no: 1,
      parent_task_id: null,
      artifact_name: "双耳铜壶",
      task_code: "RP-SLICE-34",
      artifact_type: "壶",
      length_mm: 80,
      width_mm: 80,
      height_mm: 120,
      weight_g: 1200,
      packaging_level: "grade_1",
      status: "designing",
      assignee: "李工",
      notes: "",
      capture_project_id: 101,
      material_id: 1,
      equipment_id: 1,
      is_locked: false,
      finalized_at: null,
      finalized_by: "",
      finalized_material_name: "",
      finalized_material_status: "",
      finalize_forced: false,
      finalize_override_reason: "",
      box_design_json: null,
      box_type: "",
      label_orientation: "this_way_up",
      label_fragile: true,
      has_layer_plan: hasLayerPlan,
      has_nesting: false,
      has_box_design: false,
      capture_mode: "scan",
      created_at: now,
      updated_at: now,
    };

    const w = window as unknown as Record<string, unknown>;
    w.__PACK34_STATE__ = {
      getLastRationalityPayload: () => lastRationalityPayload,
      getAcknowledgedCalls: () => acknowledgedCalls,
    };

    w.__TAURI_INTERNALS__ = {
      transformCallback: () => 1,
      invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
        switch (cmd) {
          case "plugin:event|listen":
          case "plugin:event|unlisten":
            return 1;
          case "get_app_info":
          case "get_app_meta":
            return {
              name: "PackStudio",
              version: "1.3.0",
              platform: "macos",
              data_dir: "/tmp/ps",
              db_path: "/tmp/ps/packstudio.db",
              photos_dir: "/tmp/ps/photos",
              sidecar_mode: "bundled",
            };
          case "get_sidecar_version":
          case "get_sidecar_health":
            return { ok: true, name: "packstudio-sidecar", version: "1.3.0", pid: 1002 };
          case "get_db_status":
            return { ok: true, schema_version: 20, path: "/tmp/ps/packstudio.db" };
          case "get_workspace_session":
            return { active_tab: "capture", active_project_id: 101, active_task_id: 1 };
          case "save_workspace_session":
          case "save_task_draft":
            return null;
          case "list_capture_projects":
          case "list_projects":
            return [projectRecord];
          case "get_project":
            return projectRecord;
          case "save_capture_project":
          case "save_project":
            return projectRecord;
          case "list_materials":
            return [
              {
                id: 1,
                name: "EPE-30A",
                material_type: "cushion",
                grade: "EPE-30A",
                supplier: "标准库",
                density_kg_m3: 25,
                thickness_specs_mm: [20, 30, 50],
                ph_value: 7.0,
                test_report_no: "TR-001",
                test_report_valid_until: "2028-01-01",
                status: "active",
                unit_price_cny_m2: 68,
                created_at: now,
                updated_at: now,
              },
            ];
          case "list_equipments":
            return [
              {
                id: 1,
                name: "振动刀-1",
                equipment_type: "oscillating_knife",
                model: "VK-2516",
                bed_length_mm: 2500,
                bed_width_mm: 1600,
                max_thickness_mm: 60,
                kerf_mm: 0.2,
                output_format: "dxf",
                status: "active",
                created_at: now,
                updated_at: now,
              },
            ];
          case "list_calibration_presets":
          case "list_backups":
          case "list_nesting_batches":
          case "list_loading_plans":
          case "list_remnants":
            return [];
          case "get_backup_config":
            return { auto_backup_enabled: true, retention_count: 7, backup_dir: "/tmp/ps/backups" };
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
            return { enabled: false, watch_dir: "", scanner_model: "Revopoint POP 4" };
          case "get_task_by_capture_project":
            return { ...taskRecord, has_layer_plan: hasLayerPlan, has_scan_model: true };
          case "list_tasks":
            return [{ ...taskRecord, has_layer_plan: hasLayerPlan, has_scan_model: true }];
          case "list_task_scan_models":
            return [activeModelRecord];
          case "inspect_scan_model_health":
            return {
              unit: "mm",
              needs_repair: false,
              is_watertight: true,
              boundary_edge_count: 0,
              hole_count: 0,
              component_count: 1,
              floating_fragment_count: 0,
              degenerate_face_count: 0,
              duplicate_vertex_count: 0,
              non_manifold_edge_count: 0,
              bbox_mm: JSON.parse(activeModelRecord.bbox_json),
            };
          case "load_scan_model_preview":
            return {
              model: activeModelRecord,
              inspect: {
                unit: "mm",
                format: "stl",
                filename: activeModelRecord.source_filename,
                vertex_count: 8,
                face_count: 12,
                bbox_mm: JSON.parse(activeModelRecord.upright_bbox_json),
                preview_mesh: mesh,
                warnings: [],
              },
            };
          case "generate_scan_model_layer_plan": {
            const plan = buildPlanForMode(mode);
            hasLayerPlan = true;
            projectRecord.layer_design_json = JSON.stringify({
              artifact_height_mm: plan.artifact_height_mm,
              sheet_thickness_mm: plan.sheet_thickness_mm,
              material_id: 1,
              export_mode: "multi_layer",
              plan,
              selected_layer_index: 1,
              show_layer_preview: true,
            });
            return { plan, material_id: 1, project: projectRecord };
          }
          case "check_design_rationality": {
            const payload = (args.payload as Record<string, unknown>) || {};
            lastRationalityPayload = payload;
            const sw = (payload.slicing_warnings as Record<string, unknown>) || {};
            const items: Array<Record<string, unknown>> = [];
            if (sw.empty_fallback_warning) {
              items.push({
                code: "scan_slice_empty_fallback",
                severity: "yellow",
                title: "扫描切片存在空层沿用邻层",
                message:
                  "L2（沿用 L1） 在对应 Z 区间内无有效截面，已沿用相邻层外轮廓，局部贴合度可能存在偏差，请复核贴合。确认并填写理由后可放行，写入留痕。",
              });
            }
            if (sw.multi_component_warning) {
              items.push({
                code: "scan_slice_multi_component_hull",
                severity: "yellow",
                title: "扫描切片存在分离轮廓凸包合并",
                message:
                  "L3 截面存在多个不连通主区域，已采用二维凸包外包合并，可能放大凹陷处空隙，建议核对贴合度。确认并填写理由后可放行，写入留痕。",
              });
            }
            return {
              unit: "mm",
              engine: "rules",
              mutates_drawing: false,
              items,
              red_count: 0,
              yellow_count: items.length,
              blocks_finalize: false,
              requires_acknowledgement: items.length > 0,
              summary: items.length > 0 ? "存在黄色项，确认并留痕后可以放行。" : "合理性检查通过。",
            };
          }
          case "acknowledge_rules_export":
            acknowledgedCalls += 1;
            return { ok: true };
          case "plugin:dialog|save":
            return null; // User cancels save dialog after RulesCheckDialog confirmation
          default:
            return null;
        }
      },
    };
  }, scenario);
}

test("Scan slicing warnings closed loop: empty fallback + convex hull + minor island + RulesCheckDialog yellow card", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 1120 });
  await installSlicingWarningsMock(page, "anomalies");
  await page.goto("/");

  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();

  await page.getByTestId("scan-step-layers").locator("button").click();
  await page.getByTestId("scan-generate-layer-plan-btn").click();

  // 1. TaskScanModelPanel completion notice must surface warning tone (not pure green)
  const noticeBanner = page.getByTestId("scan-notice-banner");
  await expect(noticeBanner).toBeVisible();
  await expect(noticeBanner).toHaveAttribute("data-tone", "warn");
  await expect(noticeBanner).toContainText("切片告警");

  // 2. Step 3 converged 1-line warning banner: visible & collapsed by default (anti-spam)
  const warningBanner = page.getByTestId("scan-slicing-warning-banner");
  await expect(warningBanner).toBeVisible();
  await expect(warningBanner).toContainText("空层沿用邻层");
  await expect(warningBanner).toContainText("L2←L1");
  await expect(warningBanner).toContainText("分离轮廓凸包合并");
  await expect(warningBanner).toContainText("微小分离岛诊断 2 处");
  await expect(page.getByTestId("scan-slicing-details")).toHaveCount(0);

  // Expand details & jump directly to L2 via clickable layer button
  await page.getByTestId("scan-slicing-details-toggle").click();
  const details = page.getByTestId("scan-slicing-details");
  await expect(details).toBeVisible();
  await expect(details).toContainText("可能放大凹陷处空隙");
  await page.getByTestId("scan-slicing-jump-layer-2").click();

  // 3. Overall3DPreview generalized warning dots & isolated L2 warning HUD
  const scanCard = page.getByTestId("scan-overall-preview-card");
  await expect(scanCard).toHaveAttribute("data-isolated-layer", "2");
  await expect(scanCard.getByTestId("scan-overall-warn-dot-1")).toHaveCount(0);
  await expect(scanCard.getByTestId("scan-overall-warn-dot-2")).toBeVisible();
  await expect(scanCard.getByTestId("scan-overall-warn-dot-3")).toBeVisible();
  await expect(scanCard.getByTestId("scan-overall-warn-dot-4")).toHaveCount(0);
  await expect(scanCard.getByTestId("overall-active-layer-hud")).toBeVisible();
  await expect(scanCard.getByTestId("overall-hud-warning")).toContainText("空层沿用 L1");

  // 4. ScanLayerPreview: header pill, chip badges, exact detail, ZERO duplicate warning on L3
  const layerPreview = page.getByTestId("scan-layer-preview");
  await expect(layerPreview.getByTestId("scan-layer-plan-alert-pill")).toBeVisible();
  await expect(layerPreview.getByTestId("scan-layer-chip-badge-empty-L2")).toHaveText("沿用L1");
  await expect(layerPreview.getByTestId("scan-layer-chip-badge-multi-L3")).toHaveText("凸包合并");
  await expect(layerPreview.getByTestId("scan-layer-chip-badge-minor-L4")).toContainText("微小岛");

  // Active layer is L2 (synced from jump button)
  await expect(layerPreview.getByTestId("scan-layer-fallback-source")).toContainText("L1");
  await expect(layerPreview.getByTestId("scan-layer-warnings").locator("li")).toHaveCount(1);
  await expect(layerPreview.getByTestId("scan-layer-warnings")).toContainText("沿用相邻层 L1");

  // Switch to L3 (multi-component): MUST render exactly ONE warning (fixing L79-82 duplicate bug!)
  await layerPreview.getByTestId("scan-layer-chip-L3").click();
  await expect(layerPreview.getByTestId("scan-layer-merge-strategy")).toContainText("二维凸包外包");
  await expect(layerPreview.getByTestId("scan-layer-warnings").locator("li")).toHaveCount(1);
  await expect(layerPreview.getByTestId("scan-layer-warnings")).toContainText("二维凸包外包合并");
  await expect(layerPreview.getByTestId("scan-layer-warnings")).toContainText("可能放大凹陷处空隙");

  // Switch to L4 (minor island only): no convex-hull warning, separate diagnostic info box
  await layerPreview.getByTestId("scan-layer-chip-L4").click();
  await expect(layerPreview.getByTestId("scan-layer-warnings")).toHaveCount(0);
  await expect(layerPreview.getByTestId("scan-layer-minor-diagnostic")).toBeVisible();
  await expect(layerPreview.getByTestId("scan-layer-minor-diagnostic")).toContainText("2 处微小分离岛");

  // 5. Export triggers RulesCheckDialog yellow cards -> acknowledge with reason -> audit trace called
  await page.getByTestId("scan-quick-export-dxf-btn").click();
  const dialog = page.locator(".rules-dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("黄色项需要确认");
  await expect(dialog).toContainText("扫描切片存在空层沿用邻层");
  await expect(dialog).toContainText("扫描切片存在分离轮廓凸包合并");
  await expect(dialog).toContainText("可能放大凹陷处空隙");

  await dialog.locator('input[type="checkbox"]').check();
  await dialog.locator("textarea").fill("已现场复核 L2 沿用与 L3 凸包贴合度");
  await dialog.getByRole("button", { name: "确认后继续" }).click();
  await expect(dialog).toHaveCount(0);

  const ackCount = await page.evaluate(
    () => (window as unknown as { __PACK34_STATE__: { getAcknowledgedCalls: () => number } }).__PACK34_STATE__.getAcknowledgedCalls()
  );
  expect(ackCount).toBe(1);

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Clean scan plan shows no slicing warning banner, no alert pill, and green completion notice", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 1120 });
  await installSlicingWarningsMock(page, "clean");
  await page.goto("/");

  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByTestId("scan-step-layers").locator("button").click();
  await page.getByTestId("scan-generate-layer-plan-btn").click();

  await expect(page.getByTestId("scan-notice-banner")).toHaveAttribute("data-tone", "ok");
  await expect(page.getByTestId("scan-slicing-warning-banner")).toHaveCount(0);
  await expect(page.getByTestId("scan-layer-plan-alert-pill")).toHaveCount(0);
  await expect(page.locator(".overall-warn-dot")).toHaveCount(0);
  await expect(page.getByTestId("scan-layer-warnings")).toHaveCount(0);

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Legacy task with old L307 policy sentence in layer_design_json does not false-alarm", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 1120 });
  await installSlicingWarningsMock(page, "legacy_policy_only");
  await page.goto("/");

  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByTestId("scan-step-layers").locator("button").click();

  await expect(page.getByTestId("scan-layers-outcome")).toBeVisible();
  await expect(page.getByTestId("scan-slicing-warning-banner")).toHaveCount(0);
  await expect(page.getByTestId("scan-layer-plan-alert-pill")).toHaveCount(0);
  await expect(page.locator(".overall-warn-dot")).toHaveCount(0);
  await expect(page.getByTestId("scan-layer-warnings")).toHaveCount(0);

  // Trigger export -> rules check must NOT pop yellow card for legacy policy note
  await page.getByTestId("scan-quick-export-dxf-btn").click();
  await expect(page.locator(".rules-dialog")).toHaveCount(0);

  const payload = await page.evaluate(
    () =>
      (
        window as unknown as {
          __PACK34_STATE__: { getLastRationalityPayload: () => Record<string, unknown> | null };
        }
      ).__PACK34_STATE__.getLastRationalityPayload()
  );
  expect(payload).not.toBeNull();
  const sw = payload?.slicing_warnings as Record<string, unknown>;
  expect(sw.empty_fallback_warning).toBe(false);
  expect(sw.multi_component_warning).toBe(false);

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Photo mode Overall3DPreview: exceeds_threshold=false with non-empty warning_message does NOT alert; exceeds_threshold=true still alerts", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 1120 });
  await page.addInitScript(() => {
    const now = "2026-12-24 17:35:00";
    function toBase64(buf: ArrayBuffer): string {
      const bytes = new Uint8Array(buf);
      let bin = "";
      for (let i = 0; i < bytes.length; i += 0x8000) {
        bin += String.fromCharCode(...bytes.subarray(i, Math.min(i + 0x8000, bytes.length)));
      }
      return btoa(bin);
    }
    function circlePoly(radiusMm: number, segs = 24): [number, number][] {
      const pts: [number, number][] = [];
      for (let i = 0; i < segs; i++) {
        const a = (2 * Math.PI * i) / segs;
        pts.push([Number((radiusMm * Math.cos(a)).toFixed(2)), Number((radiusMm * Math.sin(a)).toFixed(2))]);
      }
      return pts;
    }
    const r = 40;
    const h = 150;
    const verts = new Float32Array([
      -r, -r, 0, r, -r, 0, r, r, 0, -r, r, 0,
      -r, -r, h, r, -r, h, r, r, h, -r, r, h,
    ]);
    const idxs = new Uint32Array([
      0, 2, 1, 0, 3, 2, 4, 5, 6, 4, 6, 7,
      0, 1, 5, 0, 5, 4, 2, 3, 7, 2, 7, 6,
      1, 2, 6, 1, 6, 5, 3, 0, 4, 3, 4, 7,
    ]);
    const mesh = {
      vertex_count: 8,
      triangle_count: 12,
      vertices_f32_b64: toBase64(verts.buffer),
      indices_u32_b64: toBase64(idxs.buffer),
    };
    const baseTopPoly = circlePoly(50, 24).map(([x, y]): [number, number] => [x + 120, y + 100]);
    const sidePoly: [number, number][] = [
      [70, 200],
      [170, 200],
      [165, 50],
      [75, 50],
    ];
    const radii = [42, 48, 50, 46, 36, 30];
    const photoPlan = {
      unit: "mm",
      artifact_height_mm: 180,
      sheet_thickness_mm: 30,
      layer_count: 6,
      total_liner_height_mm: 180,
      height_excess_mm: 0,
      default_offset_mm: 5,
      tolerance_mm: 0.5,
      profile_applied: true,
      profile_mode: "dual_view",
      layers: radii.map((rad, idx) => {
        const outR = rad + 5;
        const poly = circlePoly(outR, 24).map(([x, y]): [number, number] => [x + 120, y + 100]);
        return {
          layer_index: idx + 1,
          layer_code: `L${idx + 1}`,
          z_start_mm: idx * 30,
          z_end_mm: (idx + 1) * 30,
          thickness_mm: 30,
          scale_ratio: 1,
          scale_x_ratio: 1,
          scale_y_ratio: 1,
          scale_source: "auto_profile",
          offset_mm: 5,
          bbox_mm: {
            min_x_mm: 120 - outR,
            max_x_mm: 120 + outR,
            min_y_mm: 100 - outR,
            max_y_mm: 100 + outR,
            width_mm: outR * 2,
            height_mm: outR * 2,
          },
          area_mm2: Math.PI * outR * outR,
          perimeter_mm: 2 * Math.PI * outR,
          raw_vertex_count: poly.length,
          polyline_mm: poly,
          bezier_segments_mm: [],
          support_blocks: [],
        };
      }),
    };

    const projectRecord = {
      id: 201,
      name: "拍照顶层超界回归测试",
      photo_path: "/tmp/top_photo.png",
      photo_filename: "top_photo.png",
      photo_width_px: 400,
      photo_height_px: 400,
      px_per_mm: 2.0,
      threshold_value: 128,
      foreground_mode: "auto",
      offset_mm: 5.0,
      tolerance_mm: 0.5,
      contour_result_json: JSON.stringify({
        px_per_mm: 2.0,
        offset_mm: 5.0,
        tolerance_mm: 0.5,
        base_contour: {
          polyline_mm: baseTopPoly,
          bezier_segments_mm: [],
          bbox_mm: { min_x_mm: 70, max_x_mm: 170, min_y_mm: 50, max_y_mm: 150, width_mm: 100, height_mm: 100 },
          obb_mm: { length_mm: 100, width_mm: 100, angle_deg: 0 },
          area_mm2: 7854,
          perimeter_mm: 314,
          raw_vertex_count: 24,
          max_error_mm: 0.1,
        },
        offset_contour: {
          polyline_mm: baseTopPoly,
          bezier_segments_mm: [],
          bbox_mm: { min_x_mm: 65, max_x_mm: 175, min_y_mm: 45, max_y_mm: 155, width_mm: 110, height_mm: 110 },
          obb_mm: { length_mm: 110, width_mm: 110, angle_deg: 0 },
          area_mm2: 9503,
          perimeter_mm: 345,
          raw_vertex_count: 24,
          max_error_mm: 0.1,
        },
      }),
      manual_control_points_json: null,
      show_base_contour: true,
      show_offset_contour: true,
      show_bbox: true,
      edit_nodes_mode: false,
      calibration_mode: "manual",
      board_preset: "A4",
      marker_center_dx_mm: 240,
      marker_center_dy_mm: 150,
      rectified_photo_path: null,
      rectified_width_px: null,
      rectified_height_px: null,
      calibration_params_json: null,
      layer_design_json: JSON.stringify({
        artifact_height_mm: 180,
        sheet_thickness_mm: 30,
        material_id: 1,
        plan: photoPlan,
      }),
      nesting_design_json: null,
      front_photo_path: "/tmp/front_photo.png",
      front_photo_filename: "front_photo.png",
      front_photo_width_px: 400,
      front_photo_height_px: 400,
      side_photo_path: "/tmp/side_photo.png",
      side_photo_filename: "side_photo.png",
      side_photo_width_px: 400,
      side_photo_height_px: 400,
      three_view_json: JSON.stringify({
        front: {
          px_per_mm: 2.0,
          contour_result: {
            px_per_mm: 2.0,
            offset_mm: 5.0,
            tolerance_mm: 0.5,
            base_contour: {
              polyline_mm: sidePoly,
              bezier_segments_mm: [],
              bbox_mm: { min_x_mm: 70, max_x_mm: 170, min_y_mm: 50, max_y_mm: 200, width_mm: 100, height_mm: 150 },
              obb_mm: { length_mm: 150, width_mm: 100, angle_deg: 0 },
              area_mm2: 14000,
              perimeter_mm: 490,
              raw_vertex_count: 4,
              max_error_mm: 0.1,
            },
            offset_contour: {
              polyline_mm: sidePoly,
              bezier_segments_mm: [],
              bbox_mm: { min_x_mm: 70, max_x_mm: 170, min_y_mm: 50, max_y_mm: 200, width_mm: 100, height_mm: 150 },
              obb_mm: { length_mm: 150, width_mm: 100, angle_deg: 0 },
              area_mm2: 14000,
              perimeter_mm: 490,
              raw_vertex_count: 4,
              max_error_mm: 0.1,
            },
          },
        },
        side: {
          px_per_mm: 2.0,
          contour_result: {
            px_per_mm: 2.0,
            offset_mm: 5.0,
            tolerance_mm: 0.5,
            base_contour: {
              polyline_mm: sidePoly,
              bezier_segments_mm: [],
              bbox_mm: { min_x_mm: 70, max_x_mm: 170, min_y_mm: 50, max_y_mm: 200, width_mm: 100, height_mm: 150 },
              obb_mm: { length_mm: 150, width_mm: 100, angle_deg: 0 },
              area_mm2: 14000,
              perimeter_mm: 490,
              raw_vertex_count: 4,
              max_error_mm: 0.1,
            },
            offset_contour: {
              polyline_mm: sidePoly,
              bezier_segments_mm: [],
              bbox_mm: { min_x_mm: 70, max_x_mm: 170, min_y_mm: 50, max_y_mm: 200, width_mm: 100, height_mm: 150 },
              obb_mm: { length_mm: 150, width_mm: 100, angle_deg: 0 },
              area_mm2: 14000,
              perimeter_mm: 490,
              raw_vertex_count: 4,
              max_error_mm: 0.1,
            },
          },
        },
      }),
      created_at: now,
      updated_at: now,
    };

    const taskRecord = {
      id: 2,
      task_uid: "uid-photo-reg-34",
      task_group_uid: "grp-photo-reg-34",
      version_no: 1,
      parent_task_id: null,
      artifact_name: "拍照顶层超界回归测试",
      task_code: "RP-PHOTO-34",
      artifact_type: "瓶体",
      length_mm: 100,
      width_mm: 100,
      height_mm: 180,
      weight_g: 900,
      packaging_level: "grade_1",
      status: "designing",
      assignee: "张工",
      notes: "",
      capture_project_id: 201,
      material_id: 1,
      equipment_id: 1,
      is_locked: false,
      has_layer_plan: true,
      has_nesting: false,
      has_box_design: false,
      capture_mode: "photo",
      created_at: now,
      updated_at: now,
    };

    const tinyPngBytes = Uint8Array.from(
      atob(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
      ),
      (c) => c.charCodeAt(0)
    ).buffer;

    const w = window as unknown as Record<string, unknown>;
    w.__TAURI_INTERNALS__ = {
      transformCallback: () => 1,
      invoke: async (cmd: string) => {
        switch (cmd) {
          case "plugin:event|listen":
          case "plugin:event|unlisten":
            return 1;
          case "get_app_info":
          case "get_app_meta":
            return {
              name: "PackStudio",
              version: "1.3.0",
              platform: "macos",
              data_dir: "/tmp/ps",
              db_path: "/tmp/ps/packstudio.db",
              photos_dir: "/tmp/ps/photos",
              sidecar_mode: "bundled",
            };
          case "get_sidecar_version":
          case "get_sidecar_health":
            return { ok: true, name: "packstudio-sidecar", version: "1.3.0", pid: 1003 };
          case "get_db_status":
            return { ok: true, schema_version: 20, path: "/tmp/ps/packstudio.db" };
          case "get_workspace_session":
            return { active_tab: "capture", active_project_id: 201, active_task_id: 2 };
          case "save_workspace_session":
          case "save_task_draft":
            return null;
          case "list_capture_projects":
          case "list_projects":
            return [projectRecord];
          case "get_project":
            return projectRecord;
          case "read_project_photo_bytes":
          case "read_project_side_photo_bytes":
            return Array.from(new Uint8Array(tinyPngBytes));
          case "get_task_by_capture_project":
            return taskRecord;
          case "list_tasks":
            return [taskRecord];
          case "list_materials":
          case "list_equipments":
          case "list_calibration_presets":
          case "list_backups":
          case "list_nesting_batches":
          case "list_loading_plans":
          case "list_remnants":
            return [];
          case "get_backup_config":
            return { auto_backup_enabled: true, retention_count: 7, backup_dir: "/tmp/ps/backups" };
          case "get_rules_thresholds":
            return {
              gap_min_mm: 2,
              gap_max_mm: 15,
              remnant_min_mm: 200,
              height_mismatch_tolerance_mm: 0.5,
              common_edge_gap_mm: null,
              sheet_specs_mm: [[2000, 1200]],
            };
          case "generate_visual_hull_3d": {
            const layers = radii.map((rad, idx) => {
              const outR = rad + 5;
              // L3 exceeds threshold (>5mm) -> MUST alert in Photo mode.
              // L6 mimics visual_hull.py:523-524 (above hull top): exceeds_threshold=false
              // with a non-empty informational warning_message -> MUST NOT alert!
              if (idx === 5) {
                return {
                  layer_index: 6,
                  layer_code: "L6",
                  z_start_mm: 150,
                  z_end_mm: 180,
                  offset_mm: 5,
                  has_hull_section: false,
                  hull_width_mm: 0,
                  hull_depth_mm: 0,
                  expected_design_width_mm: 0,
                  expected_design_depth_mm: 0,
                  design_width_mm: outR * 2,
                  design_depth_mm: outR * 2,
                  width_diff_mm: null,
                  depth_diff_mm: null,
                  max_deviation_mm: null,
                  mean_deviation_mm: null,
                  exceeds_threshold: false,
                  warning_message: "该层高度区间超出近似模型顶部范围（无体素截面）。",
                  hull_section_centered_mm: [],
                  hull_section_offset_centered_mm: [],
                  design_centered_mm: circlePoly(outR, 24),
                };
              }
              const isExceed = idx === 2;
              const dev = isExceed ? 7.4 : 1.2;
              return {
                layer_index: idx + 1,
                layer_code: `L${idx + 1}`,
                z_start_mm: idx * 30,
                z_end_mm: (idx + 1) * 30,
                offset_mm: 5,
                has_hull_section: true,
                hull_width_mm: rad * 2,
                hull_depth_mm: rad * 2,
                expected_design_width_mm: outR * 2,
                expected_design_depth_mm: outR * 2,
                design_width_mm: outR * 2,
                design_depth_mm: outR * 2,
                width_diff_mm: isExceed ? 7.4 : 0.6,
                depth_diff_mm: isExceed ? 6.2 : 0.4,
                max_deviation_mm: dev,
                mean_deviation_mm: dev * 0.6,
                exceeds_threshold: isExceed,
                warning_message: isExceed ? "L3 截面偏差 7.4 mm（超过 5 mm）。" : null,
                hull_section_centered_mm: circlePoly(rad, 24),
                hull_section_offset_centered_mm: circlePoly(outR, 24),
                design_centered_mm: circlePoly(outR, 24),
              };
            });
            return {
              unit: "mm",
              is_approximate: true,
              measurement_grade: false,
              cutting_reference_allowed: false,
              disclaimer: "近似预览，非测量级，严禁作为切割依据。",
              requested_voxel_size_mm: 2.0,
              voxel_size_mm: 2.0,
              grid_dims: [50, 50, 75],
              occupied_voxel_count: 80000,
              approx_volume_mm3: 640000,
              approx_volume_cm3: 640,
              origin_top_mm: { cx_mm: 120, cy_mm: 100 },
              mesh,
              model_bbox_mm: {
                min_x_mm: -50,
                max_x_mm: 50,
                min_y_mm: -50,
                max_y_mm: 50,
                min_z_mm: 0,
                max_z_mm: 150,
                length_x_mm: 100,
                width_y_mm: 100,
                height_z_mm: 150,
              },
              measured_views_mm: {
                top_width_x_mm: 100,
                top_depth_y_mm: 100,
                front_width_x_mm: 100,
                front_height_z_mm: 150,
                side_width_y_mm: 100,
                side_height_z_mm: 150,
                reference_x_mm: 100,
                reference_y_mm: 100,
                reference_z_mm: 150,
              },
              bbox_deviation_mm: {
                dx_mm: 0,
                dy_mm: 0,
                dz_mm: 0,
                abs_dx_mm: 0,
                abs_dy_mm: 0,
                abs_dz_mm: 0,
                max_abs_deviation_mm: 0,
                threshold_mm: 5.0,
                within_threshold: true,
                top_vs_front_x_diff_mm: 0,
                top_vs_side_y_diff_mm: 0,
                front_vs_side_z_diff_mm: 0,
              },
              layer_validation: {
                threshold_mm: 5.0,
                layer_count: 6,
                warning_count: 1,
                layers,
              },
              warnings: [],
            };
          }
          default:
            return null;
        }
      },
    };
  });

  await page.goto("/");
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByTestId("tab-visual-hull-3d").click();

  const photoCard = page.getByTestId("photo-overall-preview-card");
  await expect(photoCard).toBeVisible();
  await page.getByTestId("vh-generate-btn").click();
  await expect(photoCard).toHaveAttribute("data-layer-count", "6");

  // L6 has exceeds_threshold=false and non-empty warning_message (above hull top):
  // MUST NOT show amber warning class, `!` dot, or warning HUD!
  const l6Btn = photoCard.getByTestId("vh-isolate-layer-6");
  await expect(l6Btn).toBeVisible();
  await expect(l6Btn).not.toHaveClass(/\bwarn\b/);
  await expect(photoCard.getByTestId("vh-warn-dot-6")).toHaveCount(0);

  await l6Btn.click();
  await expect(photoCard).toHaveAttribute("data-isolated-layer", "6");
  const hud = photoCard.getByTestId("overall-active-layer-hud");
  await expect(hud).toBeVisible();
  await expect(hud).toContainText("L6");
  await expect(hud).not.toHaveClass(/\bis-warn\b/);
  await expect(photoCard.getByTestId("overall-hud-warning")).toHaveCount(0);

  // L3 has exceeds_threshold=true: MUST still show amber warning class, `!` dot with
  // exact "截面偏差超 5 mm" title, and warning HUD!
  const l3Btn = photoCard.getByTestId("vh-isolate-layer-3");
  await expect(l3Btn).toHaveClass(/\bwarn\b/);
  const l3Dot = photoCard.getByTestId("vh-warn-dot-3");
  await expect(l3Dot).toBeVisible();
  await expect(l3Dot).toHaveAttribute("title", "截面偏差超 5 mm");

  await l3Btn.click();
  await expect(photoCard).toHaveAttribute("data-isolated-layer", "3");
  await expect(hud).toContainText("L3");
  await expect(hud).toHaveClass(/\bis-warn\b/);

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
