import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * Pack-29 E2E Acceptance Suite:
 * 1. Scan Overall 3D Preview: guided empty state before layers, real posed model + 8 EPE slabs after
 *    slicing, layer count matches layer plan, camera presets, exploded view slider (0 <-> +24mm <-> 0),
 *    and single-layer isolation + anti-overlap HUD.
 * 2. Photo Overall 3D Preview: shared Overall3DPreview skeleton & controls, anti-overlap labels
 *    (hidden by default, shown only on isolate/hover), converged 1-line deviation summary + expandable
 *    details, and clear distinction between demo-data cross-view mismatch vs calibration issue.
 * 3. Dual-mode equal-width visual consistency & zero core dimension diff audit (exports side-by-side
 *    screenshots & core dimension JSON table).
 * 4. Near-1M-face decimated preview smooth interactivity benchmark (explode slider & layer isolation
 *    frame responsiveness without freeze).
 */

interface MockOverallOptions {
  captureMode?: "scan" | "photo";
  photoCrossViewMismatch?: boolean;
  isDemoTask?: boolean;
  densePreviewTriangles?: boolean;
  decimationWarning?: string;
}

async function installOverallPreviewMock(page: Page, opts: MockOverallOptions = {}): Promise<void> {
  await page.addInitScript((config: MockOverallOptions) => {
    const now = "2026-12-23 14:30:00";
    let captureMode: "scan" | "photo" = config.captureMode ?? "scan";
    let hasLayerPlan = false;

    function toBase64(buf: ArrayBuffer): string {
      const bytes = new Uint8Array(buf);
      let bin = "";
      const chunk = 0x8000;
      for (let i = 0; i < bytes.length; i += chunk) {
        bin += String.fromCharCode(...bytes.subarray(i, Math.min(i + chunk, bytes.length)));
      }
      return btoa(bin);
    }

    // Build a smooth Meiping bottle mesh (exact 120 x 120 x heightMm)
    function makeMeipingMesh(
      radialSegs = 28,
      ringCount = 16,
      originalFaceOverride?: number,
      heightMm = 240.0
    ) {
      const baseProfile: [number, number][] = [
        [0.0, 0.56],
        [0.06, 0.62],
        [0.16, 0.72],
        [0.3, 0.86],
        [0.46, 0.97],
        [0.57, 1.0],
        [0.68, 0.96],
        [0.78, 0.82],
        [0.86, 0.5],
        [0.92, 0.34],
        [0.96, 0.36],
        [1.0, 0.42],
      ];
      const rings: [number, number][] = [];
      for (let i = 0; i < ringCount; i++) {
        const zf = i / (ringCount - 1);
        let rf = baseProfile[baseProfile.length - 1][1];
        for (let j = 0; j < baseProfile.length - 1; j++) {
          const [z0, r0] = baseProfile[j];
          const [z1, r1] = baseProfile[j + 1];
          if (zf >= z0 && zf <= z1) {
            const t = (zf - z0) / Math.max(1e-6, z1 - z0);
            rf = r0 + t * (r1 - r0);
            break;
          }
        }
        rings.push([zf, rf]);
      }

      const vList: number[] = [];
      for (const [zf, rf] of rings) {
        const rad = 60.0 * rf;
        const z = heightMm * zf;
        for (let s = 0; s < radialSegs; s++) {
          const ang = (2 * Math.PI * s) / radialSegs;
          vList.push(rad * Math.cos(ang), rad * Math.sin(ang), z);
        }
      }
      const botIdx = rings.length * radialSegs;
      const topIdx = botIdx + 1;
      vList.push(0, 0, 0, 0, 0, heightMm);

      const iList: number[] = [];
      for (let r = 0; r < rings.length - 1; r++) {
        const b0 = r * radialSegs;
        const b1 = (r + 1) * radialSegs;
        for (let s = 0; s < radialSegs; s++) {
          const sn = (s + 1) % radialSegs;
          iList.push(b0 + s, b0 + sn, b1 + sn);
          iList.push(b0 + s, b1 + sn, b1 + s);
        }
      }
      const topBase = (rings.length - 1) * radialSegs;
      for (let s = 0; s < radialSegs; s++) {
        const sn = (s + 1) % radialSegs;
        iList.push(botIdx, sn, s);
        iList.push(topIdx, topBase + s, topBase + sn);
      }

      const verts = new Float32Array(vList);
      const idxs = new Uint32Array(iList);
      const triCount = Math.floor(idxs.length / 3);
      return {
        vertices_f32_b64: toBase64(verts.buffer),
        indices_u32_b64: toBase64(idxs.buffer),
        preview_vertex_count: Math.floor(verts.length / 3),
        preview_triangle_count: triCount,
        is_decimated: Boolean(originalFaceOverride && originalFaceOverride > triCount),
        center_offset_mm: [0, 0, 0],
        original_face_count: originalFaceOverride ?? triCount,
      };
    }

    function circlePoly(radiusMm: number, segs = 32): [number, number][] {
      const pts: [number, number][] = [];
      for (let i = 0; i < segs; i++) {
        const a = (2 * Math.PI * i) / segs;
        pts.push([Number((radiusMm * Math.cos(a)).toFixed(2)), Number((radiusMm * Math.sin(a)).toFixed(2))]);
      }
      return pts;
    }

    const demoMesh = config.densePreviewTriangles
      ? makeMeipingMesh(180, 160, 983_040, 240.0) // ~57,600 decimated triangles representing ~983k-face real scan
      : makeMeipingMesh(32, 18, undefined, 240.0);
    if (config.decimationWarning) demoMesh.decimation_warning = config.decimationWarning;
    const photoHullMesh = makeMeipingMesh(32, 18, undefined, 180.0);

    const isDemo = config.isDemoTask ?? true;
    const taskCode = isDemo ? "DEMO-PS-V1-VASE" : "RP-REAL-029";
    const artifactName = isDemo ? "【演示】三视图瓶体样件" : "青花梅瓶（实测样件）";

    const baseTopPoly = circlePoly(60, 32).map(([x, y]): [number, number] => [x + 120, y + 100]);
    const frontPoly: [number, number][] = [
      [60, 220],
      [180, 220],
      [168, 120],
      [148, 20],
      [92, 20],
      [72, 120],
    ];
    const sidePoly: [number, number][] = [
      [60, 220],
      [180, 220],
      [168, 120],
      [148, 20],
      [92, 20],
      [72, 120],
    ];

    const photoLayerRadii = [38, 52, 60, 58, 46, 30];
    const photoLayerPlan = {
      unit: "mm",
      artifact_height_mm: 180,
      sheet_thickness_mm: 30,
      layer_count: 6,
      total_liner_height_mm: 180,
      height_excess_mm: 0,
      default_offset_mm: 5,
      tolerance_mm: 0.5,
      profile_applied: true,
      profile_mode: "three_view",
      layers: photoLayerRadii.map((r, idx) => {
        const outR = r + 5;
        const poly = circlePoly(outR, 28).map(([x, y]): [number, number] => [x + 120, y + 100]);
        return {
          layer_index: idx + 1,
          layer_code: `L${idx + 1}`,
          z_start_mm: idx * 30,
          z_end_mm: (idx + 1) * 30,
          thickness_mm: 30,
          scale_ratio: Number((r / 60).toFixed(3)),
          scale_x_ratio: Number((r / 60).toFixed(3)),
          scale_y_ratio: Number((r / 60).toFixed(3)),
          scale_source: "three_view",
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

    const projectRecord: Record<string, unknown> = {
      id: 101,
      name: artifactName,
      photo_path: "/tmp/top_demo.png",
      photo_filename: "top_demo.png",
      photo_width_px: 400,
      photo_height_px: 400,
      calibration_p1_x_px: 20,
      calibration_p1_y_px: 20,
      calibration_p2_x_px: 220,
      calibration_p2_y_px: 20,
      calibration_length_mm: 100,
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
          bbox_mm: { min_x_mm: 60, max_x_mm: 180, min_y_mm: 40, max_y_mm: 160, width_mm: 120, height_mm: 120 },
          obb_mm: { length_mm: 120, width_mm: 120, angle_deg: 0 },
          area_mm2: 11310,
          perimeter_mm: 377,
          raw_vertex_count: 32,
          max_error_mm: 0.12,
        },
        offset_contour: {
          polyline_mm: baseTopPoly,
          bezier_segments_mm: [],
          bbox_mm: { min_x_mm: 55, max_x_mm: 185, min_y_mm: 35, max_y_mm: 165, width_mm: 130, height_mm: 130 },
          obb_mm: { length_mm: 130, width_mm: 130, angle_deg: 0 },
          area_mm2: 13273,
          perimeter_mm: 408,
          raw_vertex_count: 32,
          max_error_mm: 0.12,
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
      layer_design_json:
        captureMode === "photo"
          ? JSON.stringify({
              artifact_height_mm: 180,
              sheet_thickness_mm: 30,
              material_id: 1,
              plan: photoLayerPlan,
            })
          : null,
      nesting_design_json: null,
      front_photo_path: "/tmp/front_demo.png",
      front_photo_filename: "front_demo.png",
      front_photo_width_px: 400,
      front_photo_height_px: 400,
      side_photo_path: "/tmp/side_demo.png",
      side_photo_filename: "side_demo.png",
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
              polyline_mm: frontPoly,
              bezier_segments_mm: [],
              bbox_mm: { min_x_mm: 60, max_x_mm: 180, min_y_mm: 20, max_y_mm: 220, width_mm: 120, height_mm: 200 },
              obb_mm: { length_mm: 200, width_mm: 120, angle_deg: 0 },
              area_mm2: 16000,
              perimeter_mm: 560,
              raw_vertex_count: 6,
              max_error_mm: 0.1,
            },
            offset_contour: {
              polyline_mm: frontPoly,
              bezier_segments_mm: [],
              bbox_mm: { min_x_mm: 60, max_x_mm: 180, min_y_mm: 20, max_y_mm: 220, width_mm: 120, height_mm: 200 },
              obb_mm: { length_mm: 200, width_mm: 120, angle_deg: 0 },
              area_mm2: 16000,
              perimeter_mm: 560,
              raw_vertex_count: 6,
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
              bbox_mm: { min_x_mm: 60, max_x_mm: 180, min_y_mm: 20, max_y_mm: 220, width_mm: 120, height_mm: 200 },
              obb_mm: { length_mm: 200, width_mm: 120, angle_deg: 0 },
              area_mm2: 16000,
              perimeter_mm: 560,
              raw_vertex_count: 6,
              max_error_mm: 0.1,
            },
            offset_contour: {
              polyline_mm: sidePoly,
              bezier_segments_mm: [],
              bbox_mm: { min_x_mm: 60, max_x_mm: 180, min_y_mm: 20, max_y_mm: 220, width_mm: 120, height_mm: 200 },
              obb_mm: { length_mm: 200, width_mm: 120, angle_deg: 0 },
              area_mm2: 16000,
              perimeter_mm: 560,
              raw_vertex_count: 6,
              max_error_mm: 0.1,
            },
          },
        },
      }),
      created_at: now,
      updated_at: now,
    };

    const taskRecord: Record<string, unknown> = {
      id: 1,
      task_uid: "uid-overall-1",
      task_group_uid: "grp-overall-1",
      version_no: 1,
      parent_task_id: null,
      artifact_name: artifactName,
      task_code: taskCode,
      artifact_type: "瓶体",
      length_mm: 120,
      width_mm: 120,
      height_mm: 240,
      weight_g: 1600,
      packaging_level: "grade_1",
      status: "designing",
      assignee: "张工",
      notes: isDemo ? "【演示】合成样品" : "",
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
      has_layer_plan: captureMode === "photo",
      has_nesting: false,
      has_box_design: false,
      capture_mode: captureMode,
      created_at: now,
      updated_at: now,
    };

    const scanModels: Array<Record<string, unknown>> = [];

    function buildScanLayerPlan(thicknessMm = 30, gapMm = 5) {
      const radii = [38, 46, 54, 59, 60, 56, 44, 26]; // 8 layers for 240 mm Meiping bottle
      const layers = radii.map((r, idx) => {
        const outR = r + gapMm;
        return {
          layer_index: idx + 1,
          layer_code: `L${idx + 1}`,
          z_start_mm: idx * thicknessMm,
          z_end_mm: (idx + 1) * thicknessMm,
          thickness_mm: thicknessMm,
          scale_ratio: 1,
          scale_x_ratio: 1,
          scale_y_ratio: 1,
          scale_source: "scan_slice",
          offset_mm: gapMm,
          bbox_mm: {
            min_x_mm: -outR,
            max_x_mm: outR,
            min_y_mm: -outR,
            max_y_mm: outR,
            width_mm: outR * 2,
            height_mm: outR * 2,
          },
          section_bbox_mm: {
            min_x_mm: -r,
            max_x_mm: r,
            min_y_mm: -r,
            max_y_mm: r,
            width_mm: r * 2,
            height_mm: r * 2,
          },
          area_mm2: Math.PI * outR * outR,
          perimeter_mm: 2 * Math.PI * outR,
          raw_vertex_count: 32,
          polyline_mm: circlePoly(outR, 32),
          section_polyline_mm: circlePoly(r, 32),
          bezier_segments_mm: [],
          support_blocks: [],
          slice_sample_count: 10,
          is_multi_component: false,
          warning: null,
        };
      });
      return {
        unit: "mm",
        slice_source: "scan_slice",
        artifact_height_mm: 240,
        sheet_thickness_mm: thicknessMm,
        layer_count: layers.length,
        total_liner_height_mm: layers.length * thicknessMm,
        height_excess_mm: 0,
        default_offset_mm: gapMm,
        tolerance_mm: 0.5,
        profile_applied: false,
        model_filename: "POP4_演示瓶体_梅瓶.stl",
        model_bbox_mm: {
          min_x_mm: -60,
          max_x_mm: 60,
          min_y_mm: -60,
          max_y_mm: 60,
          min_z_mm: 0,
          max_z_mm: 240,
          length_x_mm: 120,
          width_y_mm: 120,
          height_z_mm: 240,
        },
        pose_rotation_deg: [0, 0, 0],
        pose_applied: true,
        cavity_policy: "outer_envelope_only",
        multi_component_layers: [],
        multi_component_warning: false,
        warnings: [],
        layers,
      };
    }

    const tinyPngBytes = Uint8Array.from(
      atob(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
      ),
      (c) => c.charCodeAt(0)
    ).buffer;

    const w = window as unknown as Record<string, unknown>;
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
              version: "1.2.0",
              platform: "macos",
              data_dir: "/tmp/ps",
              db_path: "/tmp/ps/packstudio.db",
              photos_dir: "/tmp/ps/photos",
              sidecar_mode: "bundled",
            };
          case "get_sidecar_version":
          case "get_sidecar_health":
            return { ok: true, name: "packstudio-sidecar", version: "1.2.0", pid: 1001 };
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
          case "save_project": {
            const inp = (args.input as Record<string, unknown>) || {};
            if (inp.layer_design_json !== undefined) {
              projectRecord.layer_design_json = inp.layer_design_json;
            }
            return projectRecord;
          }
          case "set_task_capture_mode":
          case "set_project_capture_mode": {
            const m = (args.mode ?? args.captureMode ?? (args.input as Record<string, unknown>)?.capture_mode) as
              | "scan"
              | "photo"
              | undefined;
            if (m) captureMode = m;
            taskRecord.capture_mode = captureMode;
            return { ...taskRecord, has_scan_model: scanModels.length > 0 };
          }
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
              unit: "mm",
              min_wall_thickness_mm: 15,
              max_wall_thickness_mm: 80,
              min_clearance_mm: 2,
              max_clearance_mm: 15,
              min_layer_thickness_mm: 10,
              max_layer_thickness_mm: 100,
              max_weight_kg: 500,
            };
          case "check_design_rationality":
          case "check_task_rationality":
          case "check_tasks_rationality":
            return { unit: "mm", passed: true, blocks_finalize: false, red_count: 0, yellow_count: 0, items: [], summary: "通过" };
          case "get_task_by_capture_project":
            return {
              ...taskRecord,
              has_layer_plan: hasLayerPlan || captureMode === "photo",
              has_scan_model: scanModels.length > 0,
              capture_mode: captureMode,
            };
          case "list_tasks":
            return [taskRecord];
          case "get_task_detail":
            return { task: taskRecord, versions: [taskRecord], trials: [], audit_logs: [] };
          case "list_materials":
            return [
              {
                id: 1,
                name: "EPE珍珠棉 30kg/m³",
                material_type: "EPE",
                density_kg_m3: 30,
                sheet_length_mm: 2000,
                sheet_width_mm: 1000,
                thickness_specs_mm: [10, 20, 30, 50],
                unit_price_cny_m2: 18,
                status: "active",
                is_default: true,
              },
            ];
          case "list_equipment":
            return [
              {
                id: 1,
                name: "POP 4 三维扫描仪",
                equipment_type: "scanner",
                model_code: "POP 4",
                bed_length_mm: 1600,
                bed_width_mm: 1200,
                status: "active",
                is_default: true,
              },
            ];
          case "read_capture_photo_bytes":
          case "read_capture_view_photo_bytes":
            return tinyPngBytes;
          case "get_scan_watch_config":
            return { enabled: false, watch_dir: "", last_error: null };
          case "list_task_scan_models":
            return scanModels;
          case "import_demo_bottle_scan_model": {
            const model = {
              id: 1,
              task_id: 1,
              version_no: 1,
              is_active: true,
              source_filename: config.densePreviewTriangles ? "POP4_真实扫描_百万面瓶体.stl" : "POP4_演示瓶体_梅瓶.stl",
              source_path: "/tmp/demo_bottle.stl",
              stored_path: "/tmp/demo_bottle.stl",
              file_format: "stl",
              file_size_bytes: config.densePreviewTriangles ? 49_152_084 : 102_484,
              scanner_model: "POP 4",
              vertex_count: demoMesh.original_face_count / 2,
              face_count: demoMesh.original_face_count,
              unit_scale_factor: 1,
              unit_note: "mm (原值)",
              raw_length_x_mm: 120,
              raw_width_y_mm: 120,
              raw_height_z_mm: 240,
              length_x_mm: 120,
              width_y_mm: 120,
              height_z_mm: 240,
              bbox_min_x_mm: -60,
              bbox_min_y_mm: -60,
              bbox_min_z_mm: 0,
              bbox_max_x_mm: 60,
              bbox_max_y_mm: 60,
              bbox_max_z_mm: 240,
              is_demo: true,
              imported_at: now,
              updated_at: now,
              pose_rotation_x_deg: 0,
              pose_rotation_y_deg: 0,
              pose_rotation_z_deg: 0,
              pose_source: "auto",
              upright_length_mm: 120,
              upright_width_mm: 120,
              upright_height_mm: 240,
              pose_confirmed_at: now,
            };
            scanModels.splice(0, scanModels.length, model);
            return {
              model,
              inspect: {
                unit: "mm",
                file_path: model.stored_path,
                filename: model.source_filename,
                file_format: "stl",
                format_variant: "stl_binary",
                file_size_bytes: model.file_size_bytes,
                vertex_count: model.vertex_count,
                face_count: model.face_count,
                scale_factor: 1,
                raw_bbox_mm: { min_x_mm: -60, max_x_mm: 60, min_y_mm: -60, max_y_mm: 60, min_z_mm: 0, max_z_mm: 240, length_x_mm: 120, width_y_mm: 120, height_z_mm: 240 },
                bbox_mm: { min_x_mm: -60, max_x_mm: 60, min_y_mm: -60, max_y_mm: 60, min_z_mm: 0, max_z_mm: 240, length_x_mm: 120, width_y_mm: 120, height_z_mm: 240 },
                pose_rotation_deg: [0, 0, 0],
                pose_applied: true,
                unit_check: { status: "ok", severity: "ok", suspected_unit: "mm", suggested_scale_factor: 1, reason_code: "OK", title: "", message: "", options: [] },
                preview_mesh: demoMesh,
              },
            };
          }
          case "inspect_scan_model_health":
            return {
              unit: "mm",
              file_path: "/tmp/demo_bottle.stl",
              filename: "POP4_演示瓶体_梅瓶.stl",
              metrics: {
                vertex_count: demoMesh.original_face_count / 2,
                face_count: demoMesh.original_face_count,
                bbox_mm: { min_x_mm: -60, max_x_mm: 60, min_y_mm: -60, max_y_mm: 60, min_z_mm: 0, max_z_mm: 240, length_x_mm: 120, width_y_mm: 120, height_z_mm: 240 },
                is_watertight: true,
                boundary_edges: 0,
                non_manifold_edges: 0,
                connected_components: 1,
                duplicate_faces: 0,
                degenerate_faces: 0,
                winding_consistent: true,
                outward_normals_ok: true,
                signed_volume_mm3: 1716000,
                surface_area_mm2: 75000,
              },
              needs_repair: false,
              status_label: "模型完整",
              summary_items: [],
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
            };
          case "load_scan_model_preview":
            return {
              unit: "mm",
              file_path: "/tmp/demo_bottle.stl",
              filename: "POP4_演示瓶体_梅瓶.stl",
              file_format: "stl",
              format_variant: "stl_binary",
              file_size_bytes: 102_484,
              vertex_count: demoMesh.original_face_count / 2,
              face_count: demoMesh.original_face_count,
              scale_factor: 1,
              raw_bbox_mm: { min_x_mm: -60, max_x_mm: 60, min_y_mm: -60, max_y_mm: 60, min_z_mm: 0, max_z_mm: 240, length_x_mm: 120, width_y_mm: 120, height_z_mm: 240 },
              bbox_mm: { min_x_mm: -60, max_x_mm: 60, min_y_mm: -60, max_y_mm: 60, min_z_mm: 0, max_z_mm: 240, length_x_mm: 120, width_y_mm: 120, height_z_mm: 240 },
              pose_rotation_deg: [0, 0, 0],
              pose_applied: true,
              unit_check: { status: "ok", severity: "ok", suspected_unit: "mm", suggested_scale_factor: 1, reason_code: "OK", title: "", message: "", options: [] },
              preview_mesh: demoMesh,
            };
          case "generate_scan_model_layer_plan": {
            const inp = (args.input ?? args) as Record<string, unknown>;
            const t = Number(inp.sheet_thickness_mm ?? 30);
            const g = Number(inp.default_offset_mm ?? 5);
            const plan = buildScanLayerPlan(t, g);
            hasLayerPlan = true;
            projectRecord.layer_design_json = JSON.stringify({
              artifact_height_mm: 240,
              sheet_thickness_mm: t,
              material_id: 1,
              plan,
            });
            return { plan, material_id: 1 };
          }
          case "generate_visual_hull_3d": {
            const mismatch = Boolean(config.photoCrossViewMismatch);
            const layers = photoLayerRadii.map((r, idx) => {
              const outR = r + 5;
              const dev = mismatch && idx === 2 ? 7.4 : 1.1;
              return {
                layer_index: idx + 1,
                layer_code: `L${idx + 1}`,
                z_start_mm: idx * 30,
                z_end_mm: (idx + 1) * 30,
                offset_mm: 5,
                hull_width_mm: r * 2,
                hull_depth_mm: r * 2,
                design_width_mm: outR * 2,
                design_depth_mm: outR * 2,
                max_deviation_mm: dev,
                mean_deviation_mm: dev * 0.6,
                exceeds_threshold: dev > 5.0,
                warning_message: dev > 5.0 ? `L${idx + 1} 截面偏差 ${dev.toFixed(1)} mm（超过 5 mm）。` : null,
                hull_section_centered_mm: circlePoly(r, 28),
                hull_section_offset_centered_mm: circlePoly(outR, 28),
                design_centered_mm: circlePoly(outR, 28),
              };
            });
            const warnCount = layers.filter((l) => l.exceeds_threshold).length;
            return {
              unit: "mm",
              is_approximate: true,
              measurement_grade: false,
              cutting_reference_allowed: false,
              disclaimer: "近似三维预览（三视图视觉外壳体素雕刻），非测量级，不作为切割依据。",
              requested_voxel_size_mm: 2.0,
              voxel_size_mm: 2.0,
              grid_dims: [68, 68, 96],
              occupied_voxel_count: 182000,
              approx_volume_mm3: 1456000,
              approx_volume_cm3: 1456.0,
              origin_top_mm: { cx_mm: 120, cy_mm: 100 },
              mesh: {
                vertex_count: photoHullMesh.preview_vertex_count,
                triangle_count: photoHullMesh.preview_triangle_count,
                vertices_f32_b64: photoHullMesh.vertices_f32_b64,
                indices_u32_b64: photoHullMesh.indices_u32_b64,
              },
              model_bbox_mm: {
                min_x_mm: -60,
                max_x_mm: 60,
                min_y_mm: -60,
                max_y_mm: 60,
                min_z_mm: 0,
                max_z_mm: 180,
                length_x_mm: mismatch ? 128.4 : 120.2,
                width_y_mm: 120.2,
                height_z_mm: 180.0,
              },
              measured_views_mm: {
                top_width_x_mm: 120.0,
                top_depth_y_mm: 120.0,
                front_width_x_mm: mismatch ? 136.0 : 120.0,
                front_height_z_mm: 180.0,
                side_width_y_mm: 120.0,
                side_height_z_mm: 180.0,
                reference_x_mm: mismatch ? 128.0 : 120.0,
                reference_y_mm: 120.0,
                reference_z_mm: 180.0,
              },
              bbox_deviation_mm: {
                dx_mm: mismatch ? 8.4 : 0.2,
                dy_mm: 0.2,
                dz_mm: 0.0,
                abs_dx_mm: mismatch ? 8.4 : 0.2,
                abs_dy_mm: 0.2,
                abs_dz_mm: 0.0,
                max_abs_deviation_mm: mismatch ? 8.4 : 0.2,
                threshold_mm: 5.0,
                within_threshold: !mismatch,
              },
              layer_validation: {
                threshold_mm: 5.0,
                layer_count: layers.length,
                warning_count: warnCount,
                layers,
              },
              warnings: mismatch
                ? [
                    "俯视图长向（120.0 mm）与正面图宽度（136.0 mm）相差 16.0 mm，建议复核正面标定。",
                    "以下分层截面轮廓与设计轮廓偏差超过 5 mm：L3。",
                  ]
                : [],
            };
          }
          default:
            return null;
        }
      },
    };
  }, opts);
}

interface CoreMetrics {
  cardPaddingTop: number;
  cardBorderRadius: number;
  titleFontSize: number;
  modeBadgeHeight: number;
  modeBadgeFontSize: number;
  toolbarHeight: number;
  camGroupHeight: number;
  camBtnHeight: number;
  explodeCtrlHeight: number;
  explodeSliderWidth: number;
  toggleChipHeight: number;
  isoBtnHeight: number;
  isoBtnFontSize: number;
  viewportHeight: number;
  viewportBorderRadius: number;
  legendFontSize: number;
}

async function measureOverallPreviewCard(page: Page, cardTestId: string): Promise<CoreMetrics> {
  const card = page.getByTestId(cardTestId);
  await expect(card).toBeVisible();
  return card.evaluate((el) => {
    const px = (v: string) => Math.round(parseFloat(v) * 10) / 10;
    const cs = getComputedStyle(el);
    const title = el.querySelector(".overall-head-left h3") as HTMLElement;
    const badge = el.querySelector('[data-testid="overall-mode-badge"]') as HTMLElement;
    const toolbar = el.querySelector('[data-testid="overall-toolbar"]') as HTMLElement;
    const camGroup = el.querySelector(".overall-cam-group") as HTMLElement;
    const camBtn = el.querySelector(".overall-cam-btn") as HTMLElement;
    const explodeCtrl = el.querySelector('[data-testid="overall-explode-ctrl"]') as HTMLElement;
    const explodeSlider = el.querySelector('[data-testid="overall-explode-slider"]') as HTMLElement;
    const toggleChip = el.querySelector(".overall-toggle-chip") as HTMLElement;
    const isoBtn = el.querySelector(".overall-iso-btn") as HTMLElement;
    const viewport = el.querySelector('[data-testid="overall-viewport"]') as HTMLElement;
    const legend = el.querySelector('[data-testid="overall-legend-bar"]') as HTMLElement;

    const r = (node: HTMLElement | null) =>
      node ? Math.round(node.getBoundingClientRect().height * 10) / 10 : -1;
    const rw = (node: HTMLElement | null) =>
      node ? Math.round(node.getBoundingClientRect().width * 10) / 10 : -1;

    return {
      cardPaddingTop: px(cs.paddingTop),
      cardBorderRadius: px(cs.borderRadius),
      titleFontSize: px(getComputedStyle(title).fontSize),
      modeBadgeHeight: r(badge),
      modeBadgeFontSize: px(getComputedStyle(badge).fontSize),
      toolbarHeight: r(toolbar),
      camGroupHeight: r(camGroup),
      camBtnHeight: r(camBtn),
      explodeCtrlHeight: r(explodeCtrl),
      explodeSliderWidth: rw(explodeSlider),
      toggleChipHeight: r(toggleChip),
      isoBtnHeight: r(isoBtn),
      isoBtnFontSize: px(getComputedStyle(isoBtn).fontSize),
      viewportHeight: r(viewport),
      viewportBorderRadius: px(getComputedStyle(viewport).borderRadius),
      legendFontSize: px(getComputedStyle(legend).fontSize),
    };
  });
}

test("Scan overall 3D preview: empty state -> 8 layers -> explode slider -> layer isolation -> screenshots", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 1120 });
  await installOverallPreviewMock(page, {
    captureMode: "scan",
    decimationWarning: "模型面片分布极端不均，预览已回退为均匀抽稀（画面可能出现局部稀疏，原始模型文件与分层切片精度不受影响）。",
  });
  await page.goto("/");

  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();

  // 1. Before generating layers: Step 3 shows Overall Preview card in guided empty state, NO errors
  await page.getByTestId("scan-step-layers").locator("button").click();
  const scanCard = page.getByTestId("scan-overall-preview-card");
  await expect(scanCard).toBeVisible();
  await expect(scanCard.getByTestId("overall-mode-badge")).toHaveText("真实扫描模型");
  await expect(scanCard.getByTestId("overall-empty-state")).toBeVisible();
  await expect(scanCard.getByTestId("overall-empty-state")).toContainText("生成分层后即可查看三维总体预览");
  await page.screenshot({ path: "test-results/overall-scan-empty.png", animations: "disabled" });

  // 2. Step 1 import demo bottle -> Step 3 generate 8 layers
  await page.getByTestId("scan-step-import").locator("button").click();
  await page.getByRole("button", { name: /一键导入演示瓶体 STL/ }).click();
  await page.getByTestId("scan-step-layers").locator("button").click();
  await page.getByTestId("scan-generate-layer-plan-btn").click();

  await expect(page.getByTestId("scan-layers-outcome")).toBeVisible();
  await expect(scanCard).toHaveAttribute("data-layer-count", "8");
  await expect(scanCard.getByTestId("overall-layer-count-pill")).toHaveText("共 8 层");
  await expect(scanCard.getByTestId("overall-empty-state")).toHaveCount(0);
  await expect(scanCard.getByTestId("overall-decimation-warning")).toBeVisible();
  await expect(scanCard.getByTestId("overall-decimation-warning")).toHaveText(
    "模型面片分布极端不均，预览已回退为均匀抽稀（画面可能出现局部稀疏，原始模型文件与分层切片精度不受影响）。"
  );
  await expect(scanCard.getByTestId("overall-bbox-hud")).toContainText("120.0 × 120.0 × 240.0 mm");

  // Default state: no stacked layer HUD overlap
  await expect(scanCard.getByTestId("overall-active-layer-hud")).toHaveCount(0);

  // Camera presets work cleanly
  await scanCard.getByTestId("overall-cam-top").click();
  await scanCard.getByTestId("overall-cam-front").click();
  await scanCard.getByTestId("overall-cam-side").click();
  await scanCard.getByTestId("overall-cam-iso").click();

  await scanCard.scrollIntoViewIfNeeded();
  await scanCard.screenshot({ path: "test-results/overall-scan-assembled.png", animations: "disabled" });

  // 3. Exploded view slider: 0 -> +24 mm -> reset to 0
  const slider = scanCard.getByTestId("overall-explode-slider");
  await expect(scanCard.getByTestId("overall-explode-value")).toHaveText("合拢 0 mm");
  await slider.fill("24");
  await expect(scanCard).toHaveAttribute("data-explode-mm", "24");
  await expect(scanCard.getByTestId("overall-explode-value")).toHaveText("+24 mm");
  await scanCard.screenshot({ path: "test-results/overall-scan-exploded.png", animations: "disabled" });

  await scanCard.getByTestId("overall-explode-reset").click();
  await expect(scanCard).toHaveAttribute("data-explode-mm", "0");
  await expect(scanCard.getByTestId("overall-explode-value")).toHaveText("合拢 0 mm");

  // 4. Single-layer isolation: shows single non-overlapping HUD for L5, then returns to All
  await scanCard.getByTestId("scan-overall-isolate-layer-5").click();
  await expect(scanCard).toHaveAttribute("data-isolated-layer", "5");
  await expect(scanCard.getByTestId("overall-active-layer-hud")).toBeVisible();
  await expect(scanCard.getByTestId("overall-active-layer-hud")).toContainText("L5");
  await expect(scanCard.getByTestId("overall-active-layer-hud")).toContainText("单层隔离");
  await scanCard.screenshot({ path: "test-results/overall-scan-isolated-L5.png", animations: "disabled" });

  await scanCard.getByTestId("scan-overall-isolate-all").click();
  await expect(scanCard).toHaveAttribute("data-isolated-layer", "");
  await expect(scanCard.getByTestId("overall-active-layer-hud")).toHaveCount(0);

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Photo overall preview optimization & dual-mode equal-width zero-diff dimension audit", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  // Equal viewport width for both modes
  await page.setViewportSize({ width: 1440, height: 1120 });

  // --- PART A: Photo mode (Demo dataset with cross-view mismatch warning) ---
  await installOverallPreviewMock(page, {
    captureMode: "photo",
    photoCrossViewMismatch: true,
    isDemoTask: true,
  });
  await page.goto("/");
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByTestId("tab-visual-hull-3d").click();

  const photoCard = page.getByTestId("photo-overall-preview-card");
  await expect(photoCard).toBeVisible();
  await expect(photoCard.getByTestId("overall-mode-badge")).toHaveText("近似预览 · 非测量级");
  await expect(photoCard.getByTestId("vh-disclaimer-banner")).toContainText("非测量级");
  await expect(photoCard.getByTestId("vh-disclaimer-banner")).toContainText("严禁作为切割依据");

  await page.getByTestId("vh-generate-btn").click();
  await expect(photoCard).toHaveAttribute("data-layer-count", "6");
  await expect(photoCard.getByTestId("overall-decimation-warning")).toHaveCount(0);

  // Converged 1-line deviation summary: collapsed by default (no wall of yellow!)
  await expect(page.getByTestId("vh-deviation-summary")).toBeVisible();
  await expect(page.getByTestId("vh-deviation-summary")).toContainText("演示数据固有差异");
  await expect(page.getByTestId("vh-deviation-details")).toHaveCount(0);

  // Expanding details clarifies demo-data vs calibration cause
  await page.getByTestId("vh-deviation-details-toggle").click();
  await expect(page.getByTestId("vh-deviation-details")).toBeVisible();
  await expect(page.getByTestId("vh-deviation-cause-note")).toContainText("演示数据问题");
  await expect(page.getByTestId("vh-deviation-cause-note")).toContainText("标定");
  await page.getByTestId("vh-deviation-details-toggle").click();
  await expect(page.getByTestId("vh-deviation-details")).toHaveCount(0);

  // Anti-overlap labels: hidden by default; shown on hover or single-layer isolation
  await expect(photoCard.getByTestId("overall-active-layer-hud")).toHaveCount(0);
  await photoCard.getByTestId("vh-isolate-layer-3").hover();
  await expect(photoCard.getByTestId("overall-active-layer-hud")).toBeVisible();
  await expect(photoCard.getByTestId("overall-active-layer-hud")).toContainText("L3");
  await expect(photoCard.getByTestId("overall-active-layer-hud")).toContainText("悬停查看");

  await photoCard.getByTestId("vh-isolate-layer-3").click();
  await expect(photoCard).toHaveAttribute("data-isolated-layer", "3");
  await photoCard.getByTestId("vh-isolate-all").click();
  await expect(photoCard).toHaveAttribute("data-isolated-layer", "");

  // Explode slider works identically in Photo mode
  await photoCard.getByTestId("overall-explode-slider").fill("18");
  await expect(photoCard).toHaveAttribute("data-explode-mm", "18");
  await photoCard.getByTestId("overall-explode-reset").click();
  await expect(photoCard).toHaveAttribute("data-explode-mm", "0");

  // Measure Photo core dimensions & capture equal-width screenshot
  const photoMetrics = await measureOverallPreviewCard(page, "photo-overall-preview-card");
  await photoCard.screenshot({ path: "test-results/side-by-side-photo.png", animations: "disabled" });

  // --- PART B: Scan mode at exact same viewport width ---
  await page.setViewportSize({ width: 1440, height: 1120 });
  await installOverallPreviewMock(page, { captureMode: "scan", isDemoTask: true });
  await page.goto("/");
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByRole("button", { name: /一键导入演示瓶体 STL/ }).click();
  await page.getByTestId("scan-step-layers").locator("button").click();
  await page.getByTestId("scan-generate-layer-plan-btn").click();
  await expect(page.getByTestId("scan-layers-outcome")).toBeVisible();

  const scanCard = page.getByTestId("scan-overall-preview-card");
  await scanCard.scrollIntoViewIfNeeded();
  const scanMetrics = await measureOverallPreviewCard(page, "scan-overall-preview-card");
  await scanCard.screenshot({ path: "test-results/side-by-side-scan.png", animations: "disabled" });

  // Core dimension diff MUST be strictly 0 across all shared tokens & controls
  const comparison: Record<string, { photo: number; scan: number; diff: number }> = {};
  for (const key of Object.keys(photoMetrics) as Array<keyof CoreMetrics>) {
    const pVal = photoMetrics[key];
    const sVal = scanMetrics[key];
    const diff = Math.round(Math.abs(pVal - sVal) * 10) / 10;
    comparison[key] = { photo: pVal, scan: sVal, diff };
    expect(diff, `Core dimension mismatch for ${key}: photo=${pVal} vs scan=${sVal}`).toBe(0);
  }

  fs.mkdirSync("test-results", { recursive: true });
  fs.writeFileSync(
    path.join("test-results", "overall-preview-dimension-audit.json"),
    JSON.stringify(comparison, null, 2),
    "utf-8"
  );

  // Also verify real-task (non-demo) cross-view mismatch clearly points to calibration issue
  await installOverallPreviewMock(page, {
    captureMode: "photo",
    photoCrossViewMismatch: true,
    isDemoTask: false,
  });
  await page.goto("/");
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByTestId("tab-visual-hull-3d").click();
  await page.getByTestId("vh-generate-btn").click();
  await expect(page.getByTestId("vh-deviation-summary")).toContainText("复核标定");
  await page.getByTestId("vh-deviation-details-toggle").click();
  await expect(page.getByTestId("vh-deviation-cause-note")).toContainText("标定或拍摄角度问题");

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});

test("Near-1M-face decimated scan model renders smoothly with fast explode & layer-isolation updates", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") consoleErrors.push(msg.text());
  });
  page.on("pageerror", (err) => pageErrors.push(`${err.name}: ${err.message}`));

  await page.setViewportSize({ width: 1440, height: 1120 });
  await installOverallPreviewMock(page, { captureMode: "scan", densePreviewTriangles: true });
  await page.goto("/");
  await page.getByRole("tab", { name: "取型", exact: true }).click();
  await page.getByRole("button", { name: /一键导入演示瓶体 STL/ }).click();
  await page.getByTestId("scan-step-layers").locator("button").click();

  const tLoadStart = Date.now();
  await page.getByTestId("scan-generate-layer-plan-btn").click();
  const scanCard = page.getByTestId("scan-overall-preview-card");
  await expect(scanCard).toHaveAttribute("data-layer-count", "8");
  await expect(scanCard).toHaveAttribute("data-decimated", "1");
  const renderedTris = Number(await scanCard.getAttribute("data-triangle-count"));
  expect(renderedTris).toBeGreaterThan(20_000);
  const loadMs = Date.now() - tLoadStart;

  await expect(scanCard.getByTestId("overall-mesh-stats")).toContainText("983,040");
  await expect(scanCard.getByTestId("overall-mesh-stats")).toContainText("抽稀");
  await expect(scanCard.getByTestId("overall-decimation-warning")).toHaveCount(0);

  // Benchmark rapid explode slider sweeps + layer isolation switches (recorded for local perf inspection;
  // CI asserts functional state integrity & zero errors rather than hardware-dependent timings)
  const slider = scanCard.getByTestId("overall-explode-slider");
  const tExplodeStart = Date.now();
  for (const val of ["4", "8", "12", "16", "20", "24", "28", "32", "16", "0"]) {
    await slider.fill(val);
    await expect(scanCard).toHaveAttribute("data-explode-mm", val);
  }
  const explode10StepsMs = Date.now() - tExplodeStart;

  const tIsoStart = Date.now();
  for (let idx = 1; idx <= 8; idx++) {
    await scanCard.getByTestId(`scan-overall-isolate-layer-${idx}`).click();
    await expect(scanCard).toHaveAttribute("data-isolated-layer", String(idx));
  }
  await scanCard.getByTestId("scan-overall-isolate-all").click();
  await expect(scanCard).toHaveAttribute("data-isolated-layer", "");
  const iso9StepsMs = Date.now() - tIsoStart;

  // Measure animation frame cadence during continuous rendering (recorded locally, non-flaky in CI)
  const fpsMetrics = await page.evaluate(async () => {
    return new Promise<{ frames: number; durationMs: number; fps: number }>((resolve) => {
      let frames = 0;
      const start = performance.now();
      function step(now: number) {
        frames += 1;
        if (now - start >= 600) {
          const durationMs = now - start;
          resolve({
            frames,
            durationMs: Math.round(durationMs),
            fps: Math.round((frames * 1000) / durationMs),
          });
        } else {
          requestAnimationFrame(step);
        }
      }
      requestAnimationFrame(step);
    });
  });

  fs.mkdirSync("test-results", { recursive: true });
  fs.writeFileSync(
    path.join("test-results", "overall-preview-perf-browser.json"),
    JSON.stringify(
      {
        original_face_count: 983_040,
        rendered_preview_triangles: renderedTris,
        load_to_ready_ms: loadMs,
        explode_10_updates_ms: explode10StepsMs,
        explode_avg_ms: Math.round((explode10StepsMs / 10) * 10) / 10,
        isolate_9_switches_ms: iso9StepsMs,
        isolate_avg_ms: Math.round((iso9StepsMs / 9) * 10) / 10,
        raf_fps: fpsMetrics.fps,
      },
      null,
      2
    ),
    "utf-8"
  );

  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
