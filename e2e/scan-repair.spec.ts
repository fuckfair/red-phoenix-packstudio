import { expect, test, type Page } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

/**
 * E2E suite for pack-28-mesh-repair (3D Scan Mesh Repair):
 * 1. Step 1 Import card displays non-technical 「网格修复」 section (ZERO library/algorithm names).
 * 2. Preview repair shows before/after comparison table, 3D viewer with before/after toggle
 *    and highlighted removed fragments + filled hole patches, kept/removed component report
 *    (separate jar lid protected, floating noise removed), and holes report (open mouth & over-threshold skipped).
 * 3. Unconfirmed preview blocks advancing to Step 2 Pose and Step 3 Layers.
 * 4. Existing pose/layer plan triggers explicit downstream invalidation warning.
 * 5. Confirm apply creates repaired version record -> allows Pose & Layers;
 *    Undo / revert restores original version cleanly.
 * 6. Captures before & after repair comparison screenshots when PACK28_SCREENSHOT_DIR is set.
 */

async function installMeshRepairTauriMock(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const now = "2026-12-23 12:30:00";

    function encodeMesh(verts: Float32Array, indices: Uint32Array) {
      const toB64 = (buf: ArrayBuffer) => {
        const bytes = new Uint8Array(buf);
        let bin = "";
        for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
        return btoa(bin);
      };
      return {
        vertices_f32_b64: toB64(verts.buffer),
        indices_u32_b64: toB64(indices.buffer),
        preview_vertex_count: Math.floor(verts.length / 3),
        preview_triangle_count: Math.floor(indices.length / 3),
        is_decimated: false,
        center_offset_mm: [0, 0, 0],
      };
    }

    // Build a vase/bottle silhouette mesh (centered XY, Z in [0, 240]) for clear visual screenshots
    function makeBottlePreview(withSideHole: boolean, withFragments: boolean) {
      const nTheta = 32;
      const profile: Array<[number, number]> = [
        [0, 34],
        [36, 42],
        [84, 54],
        [136, 60],
        [180, 52],
        [208, 28],
        [226, 20],
        [240, 25],
      ];
      const verts: number[] = [];
      for (const [z, r] of profile) {
        for (let s = 0; s < nTheta; s++) {
          const th = (2 * Math.PI * s) / nTheta;
          verts.push(r * Math.cos(th), r * Math.sin(th), z);
        }
      }
      const botCenter = profile.length * nTheta;
      const topCenter = botCenter + 1;
      verts.push(0, 0, 0, 0, 0, 240);

      const indices: number[] = [];
      const holePatchIndices: number[] = [];
      for (let r = 0; r < profile.length - 1; r++) {
        const b0 = r * nTheta;
        const b1 = (r + 1) * nTheta;
        for (let s = 0; s < nTheta; s++) {
          const sn = (s + 1) % nTheta;
          const isHoleQuad = r >= 2 && r <= 3 && s >= 2 && s <= 6;
          if (withSideHole && isHoleQuad) continue;
          const triA = [b0 + s, b0 + sn, b1 + sn];
          const triB = [b0 + s, b1 + sn, b1 + s];
          if (!withSideHole && isHoleQuad) {
            holePatchIndices.push(...triA, ...triB);
          }
          indices.push(...triA, ...triB);
        }
      }
      // Bottom & top caps
      for (let s = 0; s < nTheta; s++) {
        const sn = (s + 1) % nTheta;
        if (!withSideHole) {
          indices.push(botCenter, sn, s);
          holePatchIndices.push(botCenter, sn, s);
        }
        const tb = (profile.length - 1) * nTheta;
        indices.push(topCenter, tb + s, tb + sn);
      }

      // Floating noise fragments
      const fragVerts: number[] = [];
      const fragIndices: number[] = [];
      const fragCenters: Array<[number, number, number]> = [
        [82, 12, 95],
        [-78, 65, 40],
        [10, -82, 248],
      ];
      const rad = 6;
      for (const [cx, cy, cz] of fragCenters) {
        const baseF = Math.floor(fragVerts.length / 3);
        fragVerts.push(
          cx + rad, cy, cz,
          cx - rad, cy, cz,
          cx, cy + rad, cz,
          cx, cy - rad, cz,
          cx, cy, cz + rad,
          cx, cy, cz - rad
        );
        const oct = [
          [0, 2, 4], [2, 1, 4], [1, 3, 4], [3, 0, 4],
          [2, 0, 5], [1, 2, 5], [3, 1, 5], [0, 3, 5],
        ];
        for (const [a, b, c] of oct) {
          fragIndices.push(baseF + a, baseF + b, baseF + c);
        }
        if (withFragments) {
          const baseV = Math.floor(verts.length / 3);
          verts.push(
            cx + rad, cy, cz,
            cx - rad, cy, cz,
            cx, cy + rad, cz,
            cx, cy - rad, cz,
            cx, cy, cz + rad,
            cx, cy, cz - rad
          );
          for (const [a, b, c] of oct) {
            indices.push(baseV + a, baseV + b, baseV + c);
          }
        }
      }

      return {
        mesh: encodeMesh(new Float32Array(verts), new Uint32Array(indices)),
        filledHoles: holePatchIndices.length
          ? encodeMesh(new Float32Array(verts), new Uint32Array(holePatchIndices))
          : null,
        removedFragments: encodeMesh(new Float32Array(fragVerts), new Uint32Array(fragIndices)),
      };
    }

    const brokenVisual = makeBottlePreview(true, true);
    const repairedVisual = makeBottlePreview(false, false);

    const task: Record<string, unknown> = {
      id: 1,
      task_uid: "uid-repair-1",
      task_group_uid: "grp-repair-1",
      version_no: 1,
      parent_task_id: null,
      artifact_name: "青花梅瓶（网格修复验收）",
      task_code: "RP-REPAIR-001",
      artifact_type: "陶瓷器",
      length_mm: 120.0,
      width_mm: 120.0,
      height_mm: 240.0,
      weight_g: 1650,
      packaging_level: "grade_1",
      status: "draft",
      assignee: "张工",
      notes: "",
      capture_project_id: 201,
      capture_mode: "scan",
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
      has_layer_plan: true, // existing scan layer plan to verify downstream invalidation warning!
      has_nesting: false,
      has_box_design: false,
      trial_count: 0,
      material_name: "EPE-DEFAULT",
      material_status: "draft",
      equipment_name: "振动刀-默认",
    };

    const brokenBbox = {
      min_x_mm: -81.0,
      min_y_mm: -87.5,
      min_z_mm: 0.0,
      max_x_mm: 85.5,
      max_y_mm: 79.0,
      max_z_mm: 258.5,
      length_x_mm: 166.5,
      width_y_mm: 166.5,
      height_z_mm: 258.5,
    };
    const cleanBbox = {
      min_x_mm: -60.0,
      min_y_mm: -60.0,
      min_z_mm: 0.0,
      max_x_mm: 60.0,
      max_y_mm: 60.0,
      max_z_mm: 240.0,
      length_x_mm: 120.0,
      width_y_mm: 120.0,
      height_z_mm: 240.0,
    };

    const scanModels: Array<Record<string, unknown>> = [
      {
        id: 1,
        task_id: 1,
        version_no: 1,
        is_active: true,
        source_filename: "bottle_std_broken.stl",
        source_path: "/mock/scan/bottle_std_broken.stl",
        stored_path: "/mock/app/scan_models/task_1_bottle_std_broken.stl",
        file_format: "stl",
        file_size_bytes: 103134,
        scanner_model: "POP 4",
        vertex_count: 1049,
        face_count: 2061,
        unit_scale_factor: 1.0,
        unit_note: "mm (原值)",
        raw_length_x_mm: 166.5,
        raw_width_y_mm: 166.5,
        raw_height_z_mm: 258.5,
        length_x_mm: 166.5,
        width_y_mm: 166.5,
        height_z_mm: 258.5,
        bbox_min_x_mm: -81.0,
        bbox_min_y_mm: -87.5,
        bbox_min_z_mm: 0.0,
        bbox_max_x_mm: 85.5,
        bbox_max_y_mm: 79.0,
        bbox_max_z_mm: 258.5,
        is_demo: false,
        imported_at: now,
        updated_at: now,
        pose_rotation_x_deg: 0.0,
        pose_rotation_y_deg: 0.0,
        pose_rotation_z_deg: 10.0,
        pose_source: "manual",
        upright_length_mm: 166.5,
        upright_width_mm: 166.5,
        upright_height_mm: 258.5,
        pose_confirmed_at: now,
        is_repaired: false,
        parent_model_id: null,
        repair_summary_json: null,
        repaired_at: null,
      },
    ];

    let nextModelId = 2;
    let currentLayerDesignJson: string | null = JSON.stringify({
      artifact_height_mm: 258.5,
      material_id: 1,
      sheet_thickness_mm: 30,
      export_mode: "multi_layer",
      plan: {
        unit: "mm",
        slice_source: "scan_slice",
        artifact_height_mm: 258.5,
        sheet_thickness_mm: 30,
        layer_count: 9,
        total_liner_height_mm: 270,
        height_excess_mm: 11.5,
        default_offset_mm: 5,
        tolerance_mm: 0.5,
        layers: [
          {
            layer_index: 1,
            layer_code: "L1",
            z_start_mm: 0,
            z_end_mm: 30,
            thickness_mm: 30,
            scale_ratio: 1,
            scale_x_ratio: 1,
            scale_y_ratio: 1,
            scale_source: "scan_slice",
            offset_mm: 5,
            bbox_mm: { min_x_mm: -85, min_y_mm: -85, max_x_mm: 85, max_y_mm: 85, width_mm: 170, height_mm: 170 },
            area_mm2: 22000,
            perimeter_mm: 600,
            raw_vertex_count: 4,
            polyline_mm: [[-85, -85], [85, -85], [85, 85], [-85, 85]],
            bezier_segments_mm: [],
            support_blocks: [],
          },
        ],
      },
    });

    function buildRepairReport(fillOpenMouth: boolean, maxHoleEdges: number) {
      const overThresholdSkipped = maxHoleEdges < 64;
      const filledCount = overThresholdSkipped ? 2 : 3;
      const skippedCount = (overThresholdSkipped ? 1 : 0) + (fillOpenMouth ? 0 : 1);
      return {
        unit: "mm",
        persisted: false,
        file_path: "/mock/app/scan_models/task_1_bottle_std_broken.stl",
        filename: "bottle_std_broken.stl",
        scale_factor: 1.0,
        options: {
          remove_duplicates_and_degenerates: true,
          remove_floating_fragments: true,
          fix_normals: true,
          fill_holes: true,
          fill_open_mouth: fillOpenMouth,
          max_hole_edges: maxHoleEdges,
        },
        before: {
          vertex_count: 1049,
          face_count: 2061,
          bbox_mm: brokenBbox,
          is_watertight: false,
          boundary_edges: 80,
          non_manifold_edges: 179,
          connected_components: 5,
          duplicate_faces: 59,
          degenerate_faces: 12,
          winding_consistent: false,
          outward_normals_ok: false,
          signed_volume_mm3: 1100000,
          surface_area_mm2: 75000,
        },
        after: {
          vertex_count: 1022,
          face_count: 2040,
          bbox_mm: cleanBbox,
          is_watertight: !overThresholdSkipped && fillOpenMouth ? true : !overThresholdSkipped,
          boundary_edges: overThresholdSkipped ? 64 : 0,
          non_manifold_edges: 0,
          connected_components: 2,
          duplicate_faces: 0,
          degenerate_faces: 0,
          winding_consistent: true,
          outward_normals_ok: true,
          signed_volume_mm3: 1715740,
          surface_area_mm2: 79200,
        },
        delta: {
          vertex_delta: -27,
          face_delta: -21,
          bbox_delta_mm: { length_x_mm: -46.5, width_y_mm: -46.5, height_z_mm: -18.5 },
          removed_duplicate_faces: 59,
          removed_degenerate_faces: 12,
          removed_fragment_count: 3,
          removed_fragment_faces: 24,
          preserved_part_count: 1,
          filled_hole_count: filledCount,
          skipped_hole_count: skippedCount,
          open_mouth_skipped_count: fillOpenMouth ? 0 : 1,
          added_hole_faces: overThresholdSkipped ? 12 : 74,
          filled_hole_area_mm2: overThresholdSkipped ? 956.3 : 4497.3,
          normals_fixed: true,
        },
        components: [
          {
            index: 1,
            role: "main",
            action: "kept",
            reason_code: "MAIN_BODY",
            reason: "主体器物",
            distance_to_main_mm: 0,
            face_ratio: 0.94,
            surface_area_ratio: 1.0,
            vertex_count: 960,
            face_count: 1900,
            bbox_mm: cleanBbox,
            bbox_max_dim_mm: 240.0,
            bbox_volume_mm3: 3456000,
            surface_area_mm2: 72000,
            volume_mm3: 1715740,
          },
          {
            index: 2,
            role: "preserved_part",
            action: "kept",
            reason_code: "SEPARATE_PART_PROTECTED",
            reason: "分体部件（罐盖，最大边 76.0 mm，占表面积 8.2%），已保护保留",
            distance_to_main_mm: 12.0,
            face_ratio: 0.048,
            surface_area_ratio: 0.082,
            vertex_count: 62,
            face_count: 140,
            bbox_mm: cleanBbox,
            bbox_max_dim_mm: 76.0,
            bbox_volume_mm3: 138600,
            surface_area_mm2: 5900,
            volume_mm3: 92000,
          },
          {
            index: 3,
            role: "removed_fragment",
            action: "removed",
            reason_code: "FLOATING_FRAGMENT_REMOVED",
            reason: "浮空小碎片（最大边 7.0 mm，距主体 24.5 mm），已清理",
            distance_to_main_mm: 24.5,
            face_ratio: 0.004,
            surface_area_ratio: 0.001,
            vertex_count: 6,
            face_count: 8,
            bbox_mm: brokenBbox,
            bbox_max_dim_mm: 7.0,
            bbox_volume_mm3: 343,
            surface_area_mm2: 84.9,
            volume_mm3: 57.2,
          },
        ],
        holes: [
          overThresholdSkipped
            ? {
                index: 1,
                component_index: 1,
                is_simple: true,
                edge_count: 64,
                diameter_mm: 67.2,
                location: "bottom",
                location_label: "底面",
                is_open_mouth: false,
                status: "skipped",
                reason_code: "EXCEEDS_EDGE_THRESHOLD",
                reason: "底面破洞边数（64 边）超过安全上限（32 边），已跳过避免生成坏面",
                added_face_count: 0,
                filled_area_mm2: 0,
              }
            : {
                index: 1,
                component_index: 1,
                is_simple: true,
                edge_count: 64,
                diameter_mm: 67.2,
                location: "bottom",
                location_label: "底面",
                is_open_mouth: false,
                status: "filled",
                reason_code: "FILLED_OK",
                reason: "已修补底面破洞（64 边，面积 3541.0 mm²）",
                added_face_count: 62,
                filled_area_mm2: 3541.0,
              },
          {
            index: 2,
            component_index: 1,
            is_simple: true,
            edge_count: 12,
            diameter_mm: 46.8,
            location: "side",
            location_label: "侧面",
            is_open_mouth: false,
            status: "filled",
            reason_code: "FILLED_OK",
            reason: "已修补侧面破洞（12 边，面积 937.5 mm²）",
            added_face_count: 10,
            filled_area_mm2: 937.5,
          },
          fillOpenMouth
            ? {
                index: 3,
                component_index: 1,
                is_simple: true,
                edge_count: 48,
                diameter_mm: 180.0,
                location: "top",
                location_label: "顶面",
                is_open_mouth: true,
                status: "filled",
                reason_code: "FILLED_OK",
                reason: "已封补顶部开放器口（48 边，面积 18.8 mm²）",
                added_face_count: 2,
                filled_area_mm2: 18.8,
              }
            : {
                index: 3,
                component_index: 1,
                is_simple: true,
                edge_count: 48,
                diameter_mm: 180.0,
                location: "top",
                location_label: "顶面",
                is_open_mouth: true,
                status: "skipped",
                reason_code: "OPEN_MOUTH_PROTECTED",
                reason: "检测到顶部开放器口（口径约 180.0 mm，48 边），默认保留不封口",
                added_face_count: 0,
                filled_area_mm2: 0,
              },
        ],
        warnings: [
          "检测到 1 个分体部件（如器盖或独立底座），已自动保护保留，未作删除。",
          ...(fillOpenMouth
            ? []
            : ["检测到 1 处顶部开放器口（如碗口/瓶口），默认保留不封口；如需封口可勾选「封闭开放器口」重新预览。"]),
        ],
        preview_mesh: repairedVisual.mesh,
        before_preview_mesh: brokenVisual.mesh,
        highlight_overlays: {
          filled_holes_mesh: repairedVisual.filledHoles,
          removed_fragments_mesh: repairedVisual.removedFragments,
          before_removed_fragments_mesh: brokenVisual.removedFragments,
        },
      };
    }

    function makeInspect(model: Record<string, unknown>) {
      const isRep = Boolean(model.is_repaired);
      const bb = isRep ? cleanBbox : brokenBbox;
      return {
        unit: "mm",
        file_path: String(model.stored_path),
        filename: String(model.source_filename),
        file_format: "stl",
        format_variant: "stl_binary",
        file_size_bytes: Number(model.file_size_bytes),
        vertex_count: Number(model.vertex_count),
        face_count: Number(model.face_count),
        scale_factor: 1.0,
        raw_bbox_mm: bb,
        bbox_mm: bb,
        pose_rotation_deg: [
          Number(model.pose_rotation_x_deg ?? 0),
          Number(model.pose_rotation_y_deg ?? 0),
          Number(model.pose_rotation_z_deg ?? 0),
        ],
        pose_applied: String(model.pose_source || "none") !== "none",
        unit_check: {
          status: "ok",
          severity: "ok",
          suspected_unit: "mm",
          suggested_scale_factor: 1.0,
          reason_code: "OK_MM",
          title: "单位校验正常（毫米 mm）",
          message: "毫米尺寸正常。",
          options: [],
        },
        preview_mesh: isRep ? repairedVisual.mesh : brokenVisual.mesh,
      };
    }

    function buildProject() {
      return {
        id: 201,
        name: "青花梅瓶（网格修复验收）",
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
        layer_design_json: currentLayerDesignJson,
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
    }

    let lastGeneratedSliceModelId: number | null = null;
    (window as unknown as Record<string, unknown>).__getLastSliceModelId = () => lastGeneratedSliceModelId;

    const materials = [
      {
        id: 1,
        name: "EPE-DEFAULT",
        material_type: "cushion",
        grade: "EPE-25",
        supplier: "内置默认",
        density_kg_m3: 25,
        thickness_specs_mm: [10, 20, 30, 50],
        ph_value: 7.0,
        test_report_no: "",
        test_report_valid_until: "",
        status: "draft",
        unit_price_cny_m2: 18.0,
        created_at: now,
        updated_at: now,
      },
    ];

    const equipment = [
      {
        id: 1,
        name: "振动刀-默认",
        equipment_type: "oscillating_knife",
        model: "JK-2516",
        bed_length_mm: 2500,
        bed_width_mm: 1600,
        max_thickness_mm: 60,
        kerf_mm: 0.5,
        output_format: "dxf",
        status: "active",
        created_at: now,
        updated_at: now,
      },
      {
        id: 2,
        name: "POP 4",
        equipment_type: "scanner",
        model: "Revopoint POP 4",
        bed_length_mm: 0,
        bed_width_mm: 0,
        max_thickness_mm: 0,
        kerf_mm: 0,
        output_format: "stl",
        status: "active",
        created_at: now,
        updated_at: now,
      },
    ];

    (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {
      invoke: async (cmd: string, args: Record<string, unknown> = {}) => {
        switch (cmd) {
          case "get_app_info":
            return {
              app_version: "1.2.0",
              platform: "macos",
              arch: "aarch64",
              sidecar_mode: "dev_venv",
              sidecar_path: "/mock/sidecar",
              db_path: "/mock/packstudio.db",
              photos_dir: "/mock/photos",
            };
          case "get_sidecar_version":
            return {
              service: "packstudio-geometry-sidecar",
              version: "1.2.0",
              protocol_version: 1,
              python_version: "3.13.17",
              pid: 4242,
              unit: "mm",
            };
          case "get_db_status":
            return {
              db_path: "/mock/packstudio.db",
              sqlite_version: "3.54.1",
              schema_version: 20,
              applied_migrations: 20,
            };
          case "load_workspace_session":
            return {
              active_tab: "capture",
              active_project_id: 201,
              active_task_id: 1,
              updated_at: now,
            };
          case "save_workspace_session":
            return { ok: true };
          case "list_tasks":
            return [task];
          case "get_task_detail":
            return {
              task,
              project: buildProject(),
              versions: [task],
              trial_fittings: [],
              audit_logs: [],
              material: materials[0],
              equipment: equipment[0],
            };
          case "get_task_by_capture_project":
            return task;
          case "list_capture_projects":
            return [buildProject()];
          case "get_capture_project":
            return buildProject();
          case "save_capture_project":
            return buildProject();
          case "set_task_capture_mode":
            task.capture_mode = args.mode ?? "scan";
            return task;
          case "list_materials":
            return materials;
          case "list_equipment":
            return equipment;
          case "list_calibration_presets":
            return [];
          case "get_calibration_board_presets":
            return { presets: [] };
          case "get_backup_config":
            return {
              backup_dir: "",
              auto_backup_enabled: false,
              keep_count: 7,
              last_backup_at: null,
              last_backup_status: "",
            };
          case "get_scan_watch_config":
            return {
              enabled: false,
              watch_dir: "",
              dir_exists: false,
              is_running: false,
              supported_extensions: ["stl", "obj", "ply"],
              last_event_at: null,
              last_detected_filename: null,
              last_error: null,
            };
          case "list_task_scan_models":
            return [...scanModels].sort((a, b) => Number(b.is_active) - Number(a.is_active) || Number(b.version_no) - Number(a.version_no));
          case "load_scan_model_preview": {
            const found = scanModels.find((m) => m.id === args.modelId) ?? scanModels[0];
            return { model: found, inspect: makeInspect(found) };
          }
          case "inspect_scan_model_health": {
            const found = scanModels.find((m) => m.id === args.modelId) ?? scanModels[0];
            if (found.is_repaired) {
              return {
                unit: "mm",
                file_path: found.stored_path,
                filename: found.source_filename,
                metrics: buildRepairReport(false, 256).after,
                needs_repair: false,
                status_label: "模型完整",
                summary_items: ["表面封闭完整，无需修复"],
                issues: {
                  total_hole_count: 0,
                  fillable_hole_count: 0,
                  open_mouth_count: 0,
                  non_simple_boundary_count: 0,
                  over_threshold_hole_count: 0,
                  floating_fragment_count: 0,
                  preserved_part_count: 1,
                  duplicate_faces: 0,
                  degenerate_faces: 0,
                  winding_issue: false,
                },
                components: [],
                holes: [],
              };
            }
            return {
              unit: "mm",
              file_path: found.stored_path,
              filename: found.source_filename,
              metrics: buildRepairReport(false, 256).before,
              needs_repair: true,
              status_label: "发现待修复问题",
              summary_items: ["破洞 3 处", "浮空碎片 3 处", "分体部件 1 处（自动保护）", "重叠/无效面 71 个", "表面朝向异常"],
              issues: {
                total_hole_count: 3,
                fillable_hole_count: 2,
                open_mouth_count: 1,
                non_simple_boundary_count: 0,
                over_threshold_hole_count: 0,
                floating_fragment_count: 3,
                preserved_part_count: 1,
                duplicate_faces: 59,
                degenerate_faces: 12,
                winding_issue: true,
              },
              components: [],
              holes: [],
            };
          }
          case "preview_repair_scan_model": {
            const inp = (args.input ?? {}) as { model_id: number; options?: { fill_open_mouth?: boolean; max_hole_edges?: number } };
            const cur = scanModels.find((m) => m.id === inp.model_id) ?? scanModels[0];
            const fillMouth = Boolean(inp.options?.fill_open_mouth);
            const maxEdges = Number(inp.options?.max_hole_edges ?? 256);
            const hadPose = String(cur.pose_source || "none") !== "none";
            const hadLayer = Boolean(currentLayerDesignJson);
            return {
              source_model_id: 1,
              preview: buildRepairReport(fillMouth, maxEdges),
              downstream_warning: {
                had_pose: hadPose,
                had_layer_plan: hadLayer,
                requires_redo: hadPose || hadLayer,
                message:
                  hadPose && hadLayer
                    ? "当前任务已有摆正姿态和分层设计，确认应用修复后二者将失效，需要重新摆正并生成分层。"
                    : hadPose
                      ? "当前任务已有摆正姿态，确认应用修复后原有摆正将失效，需要重新摆正。"
                      : "",
              },
            };
          }
          case "apply_repair_scan_model": {
            const inp = (args.input ?? {}) as { model_id: number; options?: { fill_open_mouth?: boolean; max_hole_edges?: number } };
            const cur = scanModels.find((m) => m.id === inp.model_id) ?? scanModels[0];
            const fillMouth = Boolean(inp.options?.fill_open_mouth);
            const maxEdges = Number(inp.options?.max_hole_edges ?? 256);
            const report = buildRepairReport(fillMouth, maxEdges);
            const hadPose = String(cur.pose_source || "none") !== "none";
            const hadLayer = Boolean(currentLayerDesignJson);
            for (const m of scanModels) m.is_active = false;
            const newId = nextModelId++;
            const repairedRecord: Record<string, unknown> = {
              ...scanModels[0],
              id: newId,
              version_no: scanModels.length + 1,
              is_active: true,
              source_filename: "bottle_std_broken_已修复.stl",
              stored_path: `/mock/app/scan_models/task_1_repaired_v${newId}.stl`,
              vertex_count: report.after.vertex_count,
              face_count: report.after.face_count,
              unit_note: "mm (修复版)",
              raw_length_x_mm: cleanBbox.length_x_mm,
              raw_width_y_mm: cleanBbox.width_y_mm,
              raw_height_z_mm: cleanBbox.height_z_mm,
              length_x_mm: cleanBbox.length_x_mm,
              width_y_mm: cleanBbox.width_y_mm,
              height_z_mm: cleanBbox.height_z_mm,
              bbox_min_x_mm: cleanBbox.min_x_mm,
              bbox_min_y_mm: cleanBbox.min_y_mm,
              bbox_min_z_mm: cleanBbox.min_z_mm,
              bbox_max_x_mm: cleanBbox.max_x_mm,
              bbox_max_y_mm: cleanBbox.max_y_mm,
              bbox_max_z_mm: cleanBbox.max_z_mm,
              pose_rotation_x_deg: 0,
              pose_rotation_y_deg: 0,
              pose_rotation_z_deg: 0,
              pose_source: "none",
              upright_length_mm: null,
              upright_width_mm: null,
              upright_height_mm: null,
              pose_confirmed_at: null,
              is_repaired: true,
              parent_model_id: 1,
              repair_summary_json: JSON.stringify({ delta: report.delta, after: report.after }),
              repaired_at: now,
            };
            scanModels.push(repairedRecord);
            currentLayerDesignJson = null;
            task.has_layer_plan = false;
            return {
              model: repairedRecord,
              inspect: makeInspect(repairedRecord),
              repair_report: report,
              downstream_invalidated: {
                had_pose: hadPose,
                had_layer_plan: hadLayer,
                requires_redo: hadPose || hadLayer,
                message: "已应用修复版模型；原有的摆正姿态与分层设计已失效，请重新摆正并生成分层。",
              },
            };
          }
          case "revert_scan_model_repair": {
            const targetId = Number(args.modelId);
            for (const m of scanModels) m.is_active = false;
            const orig = scanModels[0];
            orig.is_active = true;
            const hadLayer = Boolean(currentLayerDesignJson);
            currentLayerDesignJson = null;
            task.has_layer_plan = false;
            return {
              model: orig,
              inspect: makeInspect(orig),
              reverted_from_model_id: targetId,
              downstream_invalidated: {
                had_pose: false,
                had_layer_plan: hadLayer,
                requires_redo: hadLayer,
                message: hadLayer ? "已撤销修复；原有分层设计已失效，请重新生成分层。" : "",
              },
            };
          }
          case "generate_scan_model_layer_plan": {
            const inp = (args.input ?? {}) as { model_id?: number; sheet_thickness_mm: number; default_offset_mm: number };
            const active = scanModels.find((m) => m.id === inp.model_id) ?? scanModels.find((m) => m.is_active) ?? scanModels[0];
            lastGeneratedSliceModelId = Number(active.id);
            const plan = {
              unit: "mm",
              slice_source: "scan_slice",
              artifact_height_mm: 240,
              sheet_thickness_mm: inp.sheet_thickness_mm,
              layer_count: 8,
              total_liner_height_mm: 240,
              height_excess_mm: 0,
              default_offset_mm: inp.default_offset_mm,
              tolerance_mm: 0.5,
              layers: Array.from({ length: 8 }, (_, i) => ({
                layer_index: i + 1,
                layer_code: `L${i + 1}`,
                z_start_mm: i * 30,
                z_end_mm: (i + 1) * 30,
                thickness_mm: 30,
                scale_ratio: 1,
                scale_x_ratio: 1,
                scale_y_ratio: 1,
                scale_source: "scan_slice",
                offset_mm: inp.default_offset_mm,
                bbox_mm: { min_x_mm: -65, min_y_mm: -65, max_x_mm: 65, max_y_mm: 65, width_mm: 130, height_mm: 130 },
                area_mm2: 13273,
                perimeter_mm: 408,
                raw_vertex_count: 4,
                polyline_mm: [[-65, -65], [65, -65], [65, 65], [-65, 65]],
                bezier_segments_mm: [],
                support_blocks: [],
              })),
            };
            currentLayerDesignJson = JSON.stringify({ artifact_height_mm: 240, material_id: 1, sheet_thickness_mm: 30, plan });
            task.has_layer_plan = true;
            return { plan, material_id: 1, project: buildProject() };
          }
          default:
            return null;
        }
      },
    };
  });
}

test("scan mode mesh repair: non-technical copy, preview highlights, guard, downstream invalidation, apply, slice, and undo", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1360, height: 920 });
  await installMeshRepairTauriMock(page);
  await page.goto("/");

  // Navigate to the Capture workspace (scan mode is bound to task #1)
  await page.getByRole("tab", { name: "取型" }).click();
  await expect(page.getByTestId("capture-scan-view")).toBeVisible();

  // Step 1 Import card -> click step 1 explicitly to view import & mesh repair section
  await page.getByTestId("scan-step-import").locator("button").click();
  const repairSection = page.getByTestId("scan-repair-section");
  await expect(repairSection).toBeVisible();

  // 1. Non-technical copy assertion: ZERO library names or algorithm names in visible repair UI!
  const repairText = (await repairSection.innerText()).toLowerCase();
  for (const forbidden of [
    "trimesh",
    "networkx",
    "numpy",
    "liepa",
    "open3d",
    "pymeshlab",
    "pymeshfix",
    "动态规划",
    "非流形",
    "绕序",
  ]) {
    expect(repairText, `Forbidden technical term "${forbidden}" found in repair UI`).not.toContain(
      forbidden
    );
  }
  await expect(page.getByTestId("scan-repair-status-pill")).toHaveText("发现待修复问题");
  await expect(page.getByTestId("scan-repair-health")).toContainText("破洞 3 处");
  await expect(page.getByTestId("scan-repair-health")).toContainText("浮空碎片 3 处");

  // 2. Stage A: Generate repair preview -> shows 3D viewer, before/after table, components, holes, downstream warning
  await page.getByTestId("scan-repair-preview-btn").click();
  const previewPanel = page.getByTestId("scan-repair-preview");
  await expect(previewPanel).toBeVisible();
  await expect(page.getByTestId("scan-repair-status-pill")).toHaveText("预览待确认");

  // Comparison table checks
  const compareTable = page.getByTestId("scan-repair-compare-table");
  await expect(compareTable).toContainText("1,049 / 2,061");
  await expect(compareTable).toContainText("1,022 / 2,040");
  await expect(compareTable).toContainText("166.5 × 166.5 × 258.5");
  await expect(compareTable).toContainText("120.0 × 120.0 × 240.0");
  await expect(page.getByTestId("scan-repair-removed-frags")).toContainText("3 处");
  await expect(page.getByTestId("scan-repair-filled-holes")).toContainText("3 处 · 4497.3 mm²");

  // Separate jar lid protected & floating fragments removed in report
  await expect(page.getByTestId("scan-repair-components")).toContainText("已保护保留");
  await expect(page.getByTestId("scan-repair-components")).toContainText("罐盖");
  await expect(page.getByTestId("scan-repair-components")).toContainText("已清理");

  // Open mouth protected by default in holes report
  await expect(page.getByTestId("scan-repair-holes")).toContainText("开放器口");
  await expect(page.getByTestId("scan-repair-holes")).toContainText("已跳过");

  // Downstream invalidation warning visible because task already had pose & scan layer plan
  await expect(page.getByTestId("scan-repair-downstream-warn")).toContainText("已有摆正姿态和分层设计");
  await expect(page.getByTestId("scan-repair-downstream-warn")).toContainText("失效");

  // Optional screenshot capture of Repair Preview (After + Before)
  const shotDir = process.env.PACK28_SCREENSHOT_DIR;
  if (shotDir) {
    fs.mkdirSync(shotDir, { recursive: true });
    await previewPanel.scrollIntoViewIfNeeded();
    await page.waitForTimeout(350);
    await page.screenshot({ path: path.join(shotDir, "repair_preview_after_highlights.png") });
    await page.getByTestId("scan-repair-view-before").click();
    await page.waitForTimeout(350);
    await page.screenshot({ path: path.join(shotDir, "repair_preview_before_raw.png") });
    await page.getByTestId("scan-repair-view-after").click();
    await page.waitForTimeout(200);
  }

  // 3. Unconfirmed preview MUST block entering Step 2 Pose and Step 3 Layers!
  await expect(page.getByTestId("scan-next-to-pose-btn")).toBeDisabled();
  await page.getByTestId("scan-step-pose").locator("button").click();
  await expect(page.getByTestId("scan-error-banner")).toContainText("尚未确认");
  await expect(page.getByTestId("scan-step-card-import")).toBeVisible();

  await page.getByTestId("scan-step-layers").locator("button").click();
  await expect(page.getByTestId("scan-error-banner")).toContainText("尚未确认");
  await expect(page.getByTestId("scan-step-card-import")).toBeVisible();

  // Blocker #1: Changing ANY repair option after preview MUST invalidate preview & hide confirm button!
  await page.getByTestId("scan-repair-fill-mouth-checkbox").check();
  await expect(page.getByTestId("scan-repair-preview")).toBeHidden();
  await expect(page.getByTestId("scan-repair-apply-btn")).toBeHidden();
  await expect(page.getByTestId("scan-repair-invalidated-hint")).toContainText("原预览已作废");
  // Uncheck back and verify max-edges change also invalidates an active preview
  await page.getByTestId("scan-repair-fill-mouth-checkbox").uncheck();
  await page.getByTestId("scan-repair-preview-btn").click();
  await expect(page.getByTestId("scan-repair-preview")).toBeVisible();

  await page.getByTestId("scan-repair-max-edges-input").fill("32");
  await expect(page.getByTestId("scan-repair-preview")).toBeHidden();
  await expect(page.getByTestId("scan-repair-invalidated-hint")).toContainText("重新点击");
  await page.getByTestId("scan-repair-preview-btn").click();
  await expect(page.getByTestId("scan-repair-holes")).toContainText("超过安全上限");
  // Restore 256 edges and regenerate preview before applying
  await page.getByTestId("scan-repair-max-edges-input").fill("256");
  await expect(page.getByTestId("scan-repair-preview")).toBeHidden();
  await page.getByTestId("scan-repair-preview-btn").click();
  await expect(page.getByTestId("scan-repair-filled-holes")).toContainText("3 处");

  // 4. Stage B: Confirm apply repair -> repaired model becomes active, status pill shows 「已修复」
  await page.getByTestId("scan-repair-apply-btn").click();
  await expect(page.getByTestId("scan-repair-preview")).toBeHidden();
  await expect(page.getByTestId("scan-repair-status-pill")).toHaveText("已修复");
  await expect(page.getByTestId("scan-repair-applied-bar")).toContainText("当前为已修复版本");
  await expect(page.getByTestId("scan-notice-banner")).toContainText("已失效");

  // Medium-risk b): Original model delete button MUST be protected/disabled while repaired child exists
  const origDelBtn = page.getByTestId("scan-version-del-1");
  await expect(origDelBtn).toBeDisabled();
  await expect(origDelBtn).toHaveText("原始留底");

  if (shotDir) {
    await page.screenshot({ path: path.join(shotDir, "repair_applied_state.png") });
  }

  // 5. Confirmed repaired model enters Step 3 Layers and slices using repaired model id=2!
  await page.getByTestId("scan-step-layers").locator("button").click();
  await expect(page.getByTestId("scan-slice-card")).toBeVisible();
  await page.getByTestId("scan-generate-layer-plan-btn").click();
  await expect(page.getByTestId("scan-layers-outcome")).toBeVisible();
  const slicedModelId = await page.evaluate(
    () => (window as unknown as { __getLastSliceModelId: () => number | null }).__getLastSliceModelId()
  );
  expect(slicedModelId).toBe(2);

  // 6. Undo / revert repair -> restores original untouched model (v1) & accurately reports only layers invalidated
  await page.getByTestId("scan-step-import").locator("button").click();
  await page.getByTestId("scan-repair-revert-btn").click();
  await expect(page.getByTestId("scan-repair-applied-bar")).toBeHidden();
  const revertBanner = page.getByTestId("scan-notice-banner");
  await expect(revertBanner).toContainText("恢复为原始模型");
  await expect(revertBanner).toContainText("分层");
  await expect(revertBanner).not.toContainText("摆正");
  await expect(page.getByTestId("scan-repair-status-pill")).toHaveText("发现待修复问题");
});
