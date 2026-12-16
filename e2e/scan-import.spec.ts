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

    function buildInspectForPath(filePath: string, scaleFactor: number) {
      if (filePath.endsWith("raw_cloud.ply")) {
        throw new Error(
          "检测到点云 PLY 文件（包含 12,400 个点、0 个面片），暂不支持直接导入点云。请先在 Revo Scan 中完成「融合 → 建网（Mesh）」并导出三角网格后再导入。"
        );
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

    function makeTaskDetail(t: Record<string, unknown>) {
      return {
        task: t,
        project: {
          id: t.capture_project_id,
          name: `${t.task_code} ${t.artifact_name}`,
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
          offset_mm: 2.0,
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
          layer_design_json: null,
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
        },
        material: null,
        equipment: null,
        trial_fittings: [],
        audit_logs: [],
        versions: [t],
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
          case "list_equipment":
          case "list_backups":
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
              .sort((a, b) => Number(b.version_no) - Number(a.version_no));
          }
          case "load_scan_model_preview": {
            const modelId = Number(args.modelId);
            const found = scanModels.find((m) => m.id === modelId);
            if (!found) throw new Error("model not found");
            const inspect = buildInspectForPath(
              String(found.source_path),
              Number(found.unit_scale_factor)
            );
            return { model: found, inspect };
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
