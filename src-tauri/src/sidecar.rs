use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::env;
use std::io::{BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const DEFAULT_SIDECAR_RPC_TIMEOUT_SECS: u64 = 120;
const DEFAULT_MESH_REPAIR_TIMEOUT_SECS: u64 = 60;

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[cfg(target_os = "windows")]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Debug, Clone)]
pub enum SidecarLaunchConfig {
    /// Self-contained Python runtime + frozen site-packages bundled inside the installer.
    BundledRuntime {
        runtime_dir: PathBuf,
        python_bin: PathBuf,
        launcher_script: PathBuf,
    },
    /// Development / Cargo test mode running directly from `<repo>/sidecar`.
    DevSource { sidecar_dir: PathBuf },
}

impl SidecarLaunchConfig {
    pub fn mode_label(&self) -> &'static str {
        match self {
            SidecarLaunchConfig::BundledRuntime { .. } => "bundled_runtime",
            SidecarLaunchConfig::DevSource { .. } => "dev_venv",
        }
    }

    pub fn display_path(&self) -> String {
        match self {
            SidecarLaunchConfig::BundledRuntime { runtime_dir, .. } => {
                runtime_dir.display().to_string()
            }
            SidecarLaunchConfig::DevSource { sidecar_dir } => sidecar_dir.display().to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarVersionInfo {
    pub service: String,
    pub version: String,
    pub protocol_version: u32,
    pub python_version: String,
    pub pid: u32,
    pub unit: String,
}

#[derive(Debug, Deserialize)]
struct SidecarError {
    code: String,
    message: String,
}

#[derive(Debug, Deserialize)]
struct SidecarResponse {
    id: Option<u64>,
    ok: bool,
    result: Option<Value>,
    error: Option<SidecarError>,
}

struct RunningSidecar {
    child: Child,
    stdin: ChildStdin,
    stdout_rx: Receiver<Result<String, String>>,
    next_id: u64,
}

impl RunningSidecar {
    fn spawn(config: &SidecarLaunchConfig) -> Result<Self, String> {
        let mut cmd = match config {
            SidecarLaunchConfig::BundledRuntime {
                runtime_dir,
                python_bin,
                launcher_script,
            } => {
                let mut c = Command::new(python_bin);
                c.arg("-I")
                    .arg("-u")
                    .arg(launcher_script)
                    .current_dir(runtime_dir)
                    .env_remove("PYTHONPATH")
                    .env_remove("PYTHONHOME")
                    .env_remove("VIRTUAL_ENV");
                c
            }
            SidecarLaunchConfig::DevSource { sidecar_dir } => {
                let python_bin = resolve_python_bin(sidecar_dir);
                let mut c = Command::new(&python_bin);
                c.arg("-u")
                    .arg("-m")
                    .arg("packstudio_sidecar")
                    .current_dir(sidecar_dir)
                    .env("PYTHONPATH", sidecar_dir);
                c
            }
        };

        cmd.env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());

        #[cfg(target_os = "windows")]
        {
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd.spawn().map_err(|err| {
            format!(
                "failed to spawn Python sidecar (mode={}, path={}): {err}",
                config.mode_label(),
                config.display_path()
            )
        })?;

        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| "failed to acquire sidecar stdin".to_string())?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "failed to acquire sidecar stdout".to_string())?;

        // Dedicated reader thread enables cross-platform recv_timeout without blocking forever.
        let (tx, rx) = mpsc::channel::<Result<String, String>>();
        thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            loop {
                let mut line = String::new();
                match reader.read_line(&mut line) {
                    Ok(0) => break,
                    Ok(_) => {
                        if tx.send(Ok(line)).is_err() {
                            break;
                        }
                    }
                    Err(err) => {
                        let _ = tx.send(Err(format!("failed to read from sidecar stdout: {err}")));
                        break;
                    }
                }
            }
        });

        Ok(Self {
            child,
            stdin,
            stdout_rx: rx,
            next_id: 1,
        })
    }

    fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }

    fn call(
        &mut self,
        method: &str,
        params: Option<Value>,
        timeout: Duration,
    ) -> Result<Value, String> {
        self.call_internal(method, params, false, timeout, &mut |_, _| {})
    }

    fn call_with_progress<F>(
        &mut self,
        method: &str,
        params: Option<Value>,
        timeout: Duration,
        mut on_progress: F,
    ) -> Result<Value, String>
    where
        F: FnMut(u32, &str),
    {
        self.call_internal(method, params, true, timeout, &mut on_progress)
    }

    fn call_internal(
        &mut self,
        method: &str,
        params: Option<Value>,
        stream_progress: bool,
        timeout: Duration,
        on_progress: &mut dyn FnMut(u32, &str),
    ) -> Result<Value, String> {
        let req_id = self.next_id;
        self.next_id += 1;

        let mut payload = match params {
            Some(p) => json!({
                "id": req_id,
                "method": method,
                "params": p,
            }),
            None => json!({
                "id": req_id,
                "method": method,
            }),
        };
        if stream_progress {
            if let Some(obj) = payload.as_object_mut() {
                obj.insert("stream_progress".to_string(), json!(true));
            }
        }

        let line = serde_json::to_string(&payload)
            .map_err(|err| format!("failed to serialize sidecar request: {err}"))?;

        self.stdin
            .write_all(line.as_bytes())
            .and_then(|_| self.stdin.write_all(b"\n"))
            .and_then(|_| self.stdin.flush())
            .map_err(|err| format!("failed to write to sidecar stdin: {err}"))?;

        let deadline = Instant::now() + timeout;
        loop {
            let remaining = deadline.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Err(format!(
                    "SIDECAR_TIMEOUT: 几何计算超时（超过 {} 秒），模型面数可能过大或拓扑异常，请先适当抽稀后重试。",
                    timeout.as_secs().max(1)
                ));
            }

            let response_line = match self.stdout_rx.recv_timeout(remaining) {
                Ok(Ok(ln)) => ln,
                Ok(Err(err)) => return Err(err),
                Err(RecvTimeoutError::Timeout) => {
                    return Err(format!(
                        "SIDECAR_TIMEOUT: 几何计算超时（超过 {} 秒），模型面数可能过大或拓扑异常，请先适当抽稀后重试。",
                        timeout.as_secs().max(1)
                    ));
                }
                Err(RecvTimeoutError::Disconnected) => {
                    return Err("Python sidecar closed stdout unexpectedly".to_string());
                }
            };

            let trimmed = response_line.trim();
            if trimmed.is_empty() {
                continue;
            }

            let raw_val: Value = serde_json::from_str(trimmed)
                .map_err(|err| format!("invalid JSON response from sidecar: {err}"))?;

            if raw_val.get("type").and_then(|v| v.as_str()) == Some("progress") {
                if raw_val.get("id").and_then(|v| v.as_u64()) == Some(req_id) {
                    let pct = raw_val
                        .get("percent")
                        .and_then(|v| v.as_u64())
                        .unwrap_or(0)
                        .min(100) as u32;
                    let stage = raw_val
                        .get("stage")
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    on_progress(pct, stage);
                }
                continue;
            }

            let response: SidecarResponse = serde_json::from_value(raw_val)
                .map_err(|err| format!("invalid JSON response from sidecar: {err}"))?;

            if response.id != Some(req_id) {
                return Err(format!(
                    "sidecar response id mismatch: expected {req_id}, got {:?}",
                    response.id
                ));
            }

            if !response.ok {
                let err_msg = response
                    .error
                    .map(|e| format!("{}: {}", e.code, e.message))
                    .unwrap_or_else(|| "unknown sidecar error".to_string());
                return Err(err_msg);
            }

            return response
                .result
                .ok_or_else(|| "sidecar returned ok without result".to_string());
        }
    }

    fn force_kill(&mut self) {
        if matches!(self.child.try_wait(), Ok(None)) {
            let _ = self.child.kill();
        }
        let _ = self.child.wait();
    }

    fn shutdown(&mut self) {
        let _ = self.call("shutdown", None, Duration::from_secs(3));
        self.force_kill();
    }
}

struct SidecarManagerInner {
    launch_config: SidecarLaunchConfig,
    process: Mutex<Option<RunningSidecar>>,
}

impl Drop for SidecarManagerInner {
    fn drop(&mut self) {
        if let Ok(mut guard) = self.process.lock() {
            if let Some(mut proc) = guard.take() {
                proc.shutdown();
            }
        }
    }
}

#[derive(Clone)]
pub struct SidecarManager {
    inner: Arc<SidecarManagerInner>,
}

impl SidecarManager {
    #[allow(dead_code)]
    pub fn new(sidecar_dir: PathBuf) -> Self {
        Self::from_config(SidecarLaunchConfig::DevSource { sidecar_dir })
    }

    pub fn from_config(launch_config: SidecarLaunchConfig) -> Self {
        Self {
            inner: Arc::new(SidecarManagerInner {
                launch_config,
                process: Mutex::new(None),
            }),
        }
    }

    pub fn runtime_mode_info(&self) -> (&'static str, String) {
        (
            self.inner.launch_config.mode_label(),
            self.inner.launch_config.display_path(),
        )
    }

    pub fn start(&self) -> Result<(), String> {
        let mut guard = self
            .inner
            .process
            .lock()
            .map_err(|_| "sidecar mutex poisoned".to_string())?;
        if let Some(proc) = guard.as_mut() {
            if proc.is_alive() {
                return Ok(());
            }
        }
        *guard = Some(RunningSidecar::spawn(&self.inner.launch_config)?);
        Ok(())
    }

    pub fn call(&self, method: &str, params: Option<Value>) -> Result<Value, String> {
        self.call_with_timeout(method, params, Duration::from_secs(DEFAULT_SIDECAR_RPC_TIMEOUT_SECS))
    }

    pub fn call_with_timeout(
        &self,
        method: &str,
        params: Option<Value>,
        timeout: Duration,
    ) -> Result<Value, String> {
        let mut guard = self
            .inner
            .process
            .lock()
            .map_err(|_| "sidecar mutex poisoned".to_string())?;

        let needs_spawn = match guard.as_mut() {
            Some(proc) => !proc.is_alive(),
            None => true,
        };

        if needs_spawn {
            *guard = Some(RunningSidecar::spawn(&self.inner.launch_config)?);
        }

        let res = {
            let proc = guard
                .as_mut()
                .ok_or_else(|| "sidecar process unavailable".to_string())?;
            proc.call(method, params, timeout)
        };

        // If the RPC timed out, kill and drop the wedged sidecar so the next call respawns cleanly.
        if let Err(ref err) = res {
            if err.starts_with("SIDECAR_TIMEOUT:") {
                if let Some(mut stale) = guard.take() {
                    stale.force_kill();
                }
            }
        }
        res
    }

    pub fn call_with_progress<F>(
        &self,
        method: &str,
        params: Option<Value>,
        on_progress: F,
    ) -> Result<Value, String>
    where
        F: FnMut(u32, &str),
    {
        let mut guard = self
            .inner
            .process
            .lock()
            .map_err(|_| "sidecar mutex poisoned".to_string())?;

        let needs_spawn = match guard.as_mut() {
            Some(proc) => !proc.is_alive(),
            None => true,
        };

        if needs_spawn {
            *guard = Some(RunningSidecar::spawn(&self.inner.launch_config)?);
        }

        let timeout = Duration::from_secs(DEFAULT_SIDECAR_RPC_TIMEOUT_SECS);
        let res = {
            let proc = guard
                .as_mut()
                .ok_or_else(|| "sidecar process unavailable".to_string())?;
            proc.call_with_progress(method, params, timeout, on_progress)
        };
        if let Err(ref err) = res {
            if err.starts_with("SIDECAR_TIMEOUT:") {
                if let Some(mut stale) = guard.take() {
                    stale.force_kill();
                }
            }
        }
        res
    }

    pub fn get_version(&self) -> Result<SidecarVersionInfo, String> {
        let result = self.call("version", None)?;
        serde_json::from_value(result)
            .map_err(|err| format!("failed to parse sidecar version payload: {err}"))
    }

    pub fn inspect_image(&self, image_path: &str) -> Result<Value, String> {
        self.call("inspect_image", Some(json!({ "image_path": image_path })))
    }

    pub fn calibrate_scale(
        &self,
        point1_px: [f64; 2],
        point2_px: [f64; 2],
        actual_length_mm: f64,
    ) -> Result<Value, String> {
        self.call(
            "calibrate_scale",
            Some(json!({
                "point1_px": point1_px,
                "point2_px": point2_px,
                "actual_length_mm": actual_length_mm,
            })),
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn extract_contour(
        &self,
        image_path: &str,
        px_per_mm: f64,
        threshold: i64,
        foreground_mode: &str,
        offset_mm: f64,
        tolerance_mm: f64,
        preview_max_dim: Option<i64>,
    ) -> Result<Value, String> {
        self.extract_contour_with_compensation(
            image_path,
            px_per_mm,
            threshold,
            foreground_mode,
            offset_mm,
            tolerance_mm,
            preview_max_dim,
            false,
            None,
            None,
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn extract_contour_with_compensation(
        &self,
        image_path: &str,
        px_per_mm: f64,
        threshold: i64,
        foreground_mode: &str,
        offset_mm: f64,
        tolerance_mm: f64,
        preview_max_dim: Option<i64>,
        height_compensation_enabled: bool,
        artifact_height_mm: Option<f64>,
        shooting_distance_mm: Option<f64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "image_path": image_path,
            "px_per_mm": px_per_mm,
            "threshold": threshold,
            "foreground_mode": foreground_mode,
            "offset_mm": offset_mm,
            "tolerance_mm": tolerance_mm,
            "preview_max_dim": preview_max_dim,
            "height_compensation_enabled": height_compensation_enabled,
        });
        if let Some(obj) = payload.as_object_mut() {
            if let Some(h) = artifact_height_mm {
                obj.insert("artifact_height_mm".to_string(), json!(h));
            }
            if let Some(d) = shooting_distance_mm {
                obj.insert("shooting_distance_mm".to_string(), json!(d));
            }
        }
        self.call("extract_contour", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn refit_manual_contour(
        &self,
        control_points_mm: &[[f64; 2]],
        px_per_mm: f64,
        image_width_px: i64,
        image_height_px: i64,
        threshold: i64,
        foreground_mode: &str,
        resolved_foreground_mode: &str,
        offset_mm: f64,
        tolerance_mm: f64,
    ) -> Result<Value, String> {
        self.refit_manual_contour_with_compensation(
            control_points_mm,
            px_per_mm,
            image_width_px,
            image_height_px,
            threshold,
            foreground_mode,
            resolved_foreground_mode,
            offset_mm,
            tolerance_mm,
            false,
            None,
            None,
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn refit_manual_contour_with_compensation(
        &self,
        control_points_mm: &[[f64; 2]],
        px_per_mm: f64,
        image_width_px: i64,
        image_height_px: i64,
        threshold: i64,
        foreground_mode: &str,
        resolved_foreground_mode: &str,
        offset_mm: f64,
        tolerance_mm: f64,
        height_compensation_enabled: bool,
        artifact_height_mm: Option<f64>,
        shooting_distance_mm: Option<f64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "control_points_mm": control_points_mm,
            "px_per_mm": px_per_mm,
            "image_width_px": image_width_px,
            "image_height_px": image_height_px,
            "threshold": threshold,
            "foreground_mode": foreground_mode,
            "resolved_foreground_mode": resolved_foreground_mode,
            "offset_mm": offset_mm,
            "tolerance_mm": tolerance_mm,
            "height_compensation_enabled": height_compensation_enabled,
        });
        if let Some(obj) = payload.as_object_mut() {
            if let Some(h) = artifact_height_mm {
                obj.insert("artifact_height_mm".to_string(), json!(h));
            }
            if let Some(d) = shooting_distance_mm {
                obj.insert("shooting_distance_mm".to_string(), json!(d));
            }
        }
        self.call("refit_manual_contour", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn export_dxf(
        &self,
        output_path: &str,
        polyline_mm: &[[f64; 2]],
        project_name: &str,
        task_code: &str,
        offset_mm: f64,
        tolerance_mm: f64,
        chord_tolerance_mm: Option<f64>,
        material_name: Option<&str>,
        material_status: Option<&str>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "output_path": output_path,
            "polyline_mm": polyline_mm,
            "project_name": project_name,
            "task_code": task_code,
            "offset_mm": offset_mm,
            "tolerance_mm": tolerance_mm,
        });
        if let Some(obj) = payload.as_object_mut() {
            if let Some(ct) = chord_tolerance_mm {
                obj.insert("chord_tolerance_mm".to_string(), json!(ct));
            }
            if let Some(mname) = material_name {
                obj.insert("material_name".to_string(), json!(mname));
            }
            if let Some(mstatus) = material_status {
                obj.insert("material_status".to_string(), json!(mstatus));
            }
        }
        self.call("export_dxf", Some(payload))
    }

    pub fn extract_height_profile(
        &self,
        artifact_height_mm: f64,
        sheet_thickness_mm: f64,
        front_polyline_mm: Option<&Value>,
        side_polyline_mm: Option<&Value>,
        top_bbox_mm: Option<&Value>,
    ) -> Result<Value, String> {
        self.call(
            "extract_height_profile",
            Some(json!({
                "artifact_height_mm": artifact_height_mm,
                "sheet_thickness_mm": sheet_thickness_mm,
                "front_polyline_mm": front_polyline_mm,
                "side_polyline_mm": side_polyline_mm,
                "top_bbox_mm": top_bbox_mm,
            })),
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn generate_layer_plan(
        &self,
        base_polyline_mm: &[[f64; 2]],
        artifact_height_mm: f64,
        sheet_thickness_mm: f64,
        default_offset_mm: f64,
        tolerance_mm: f64,
        layer_overrides: Option<&Value>,
        profile_layer_scales: Option<&Value>,
        profile_mode: Option<&str>,
        profile_fallback_reason: Option<&str>,
        no_pressure_zones: Option<&Value>,
    ) -> Result<Value, String> {
        self.call(
            "generate_layer_plan",
            Some(json!({
                "base_polyline_mm": base_polyline_mm,
                "artifact_height_mm": artifact_height_mm,
                "sheet_thickness_mm": sheet_thickness_mm,
                "default_offset_mm": default_offset_mm,
                "tolerance_mm": tolerance_mm,
                "layer_overrides": layer_overrides,
                "profile_layer_scales": profile_layer_scales,
                "profile_mode": profile_mode,
                "profile_fallback_reason": profile_fallback_reason,
                "no_pressure_zones": no_pressure_zones,
            })),
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn export_layered_dxf(
        &self,
        output_path: &str,
        export_mode: &str,
        layers: &Value,
        project_name: &str,
        task_code: &str,
        artifact_height_mm: f64,
        sheet_thickness_mm: f64,
        tolerance_mm: f64,
        chord_tolerance_mm: Option<f64>,
        material_name: &str,
        material_status: &str,
        filename_prefix: Option<&str>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "output_path": output_path,
            "export_mode": export_mode,
            "layers": layers,
            "project_name": project_name,
            "task_code": task_code,
            "artifact_height_mm": artifact_height_mm,
            "sheet_thickness_mm": sheet_thickness_mm,
            "tolerance_mm": tolerance_mm,
            "material_name": material_name,
            "material_status": material_status,
        });
        if let Some(obj) = payload.as_object_mut() {
            if let Some(ct) = chord_tolerance_mm {
                obj.insert("chord_tolerance_mm".to_string(), json!(ct));
            }
            if let Some(prefix) = filename_prefix {
                obj.insert("filename_prefix".to_string(), json!(prefix));
            }
        }
        self.call("export_layered_dxf", Some(payload))
    }

    pub fn get_calibration_board_presets(&self) -> Result<Value, String> {
        self.call("get_calibration_board_presets", None)
    }

    pub fn generate_calibration_board_pdf(
        &self,
        output_path: &str,
        paper_size: &str,
    ) -> Result<Value, String> {
        self.call(
            "generate_calibration_board_pdf",
            Some(json!({
                "output_path": output_path,
                "paper_size": paper_size,
            })),
        )
    }

    pub fn generate_marker_pads_pdf(
        &self,
        output_path: &str,
        marker_size_mm: f64,
    ) -> Result<Value, String> {
        self.call(
            "generate_marker_pads_pdf",
            Some(json!({
                "output_path": output_path,
                "marker_size_mm": marker_size_mm,
            })),
        )
    }

    #[allow(clippy::too_many_arguments)]
    pub fn auto_calibrate_aruco(
        &self,
        image_path: &str,
        output_image_path: &str,
        marker_center_dx_mm: f64,
        marker_center_dy_mm: f64,
        board_preset: &str,
        calibration_mode: &str,
        marker_size_mm: Option<f64>,
        preset_name: Option<&str>,
        mat_spec: Option<&str>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "image_path": image_path,
            "output_image_path": output_image_path,
            "marker_center_dx_mm": marker_center_dx_mm,
            "marker_center_dy_mm": marker_center_dy_mm,
            "board_preset": board_preset,
            "calibration_mode": calibration_mode,
        });
        if let Some(obj) = payload.as_object_mut() {
            if let Some(ms) = marker_size_mm {
                obj.insert("marker_size_mm".to_string(), json!(ms));
            }
            if let Some(pn) = preset_name {
                obj.insert("preset_name".to_string(), json!(pn));
            }
            if let Some(mspec) = mat_spec {
                obj.insert("mat_spec".to_string(), json!(mspec));
            }
        }
        self.call("auto_calibrate_aruco", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn nest_layers(
        &self,
        layers: &Value,
        sheet_length_mm: f64,
        sheet_width_mm: f64,
        margin_mm: f64,
        part_gap_mm: f64,
        kerf_mm: f64,
        allow_rotation: bool,
        forced_rotation_deg: Option<i64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "layers": layers,
            "sheet_length_mm": sheet_length_mm,
            "sheet_width_mm": sheet_width_mm,
            "margin_mm": margin_mm,
            "part_gap_mm": part_gap_mm,
            "kerf_mm": kerf_mm,
            "allow_rotation": allow_rotation,
        });
        if let (Some(obj), Some(deg)) = (payload.as_object_mut(), forced_rotation_deg) {
            obj.insert("forced_rotation_deg".to_string(), json!(deg));
        }
        self.call("nest_layers", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn export_nested_dxf(
        &self,
        output_path: &str,
        nesting_result: &Value,
        project_name: &str,
        task_code: &str,
        material_name: &str,
        material_status: &str,
        equipment_name: &str,
        chord_tolerance_mm: Option<f64>,
        bed_length_mm: Option<f64>,
        bed_width_mm: Option<f64>,
        common_edge_gap_mm: Option<f64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "output_path": output_path,
            "nesting_result": nesting_result,
            "project_name": project_name,
            "task_code": task_code,
            "material_name": material_name,
            "material_status": material_status,
            "equipment_name": equipment_name,
        });
        if let Some(obj) = payload.as_object_mut() {
            if let Some(ct) = chord_tolerance_mm {
                obj.insert("chord_tolerance_mm".to_string(), json!(ct));
            }
            if let Some(bed_l) = bed_length_mm {
                obj.insert("bed_length_mm".to_string(), json!(bed_l));
            }
            if let Some(bed_w) = bed_width_mm {
                obj.insert("bed_width_mm".to_string(), json!(bed_w));
            }
            if let Some(gap) = common_edge_gap_mm {
                obj.insert("common_edge_gap_mm".to_string(), json!(gap));
            }
        }
        self.call("export_nested_dxf", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn nest_multi_task_layers(
        &self,
        tasks: &Value,
        sheet_length_mm: f64,
        sheet_width_mm: f64,
        margin_mm: f64,
        part_gap_mm: f64,
        kerf_mm: f64,
        allow_rotation: bool,
        equipment: Option<&Value>,
        forced_rotation_deg: Option<i64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "tasks": tasks,
            "sheet_length_mm": sheet_length_mm,
            "sheet_width_mm": sheet_width_mm,
            "margin_mm": margin_mm,
            "part_gap_mm": part_gap_mm,
            "kerf_mm": kerf_mm,
            "allow_rotation": allow_rotation,
            "equipment": equipment,
        });
        if let (Some(obj), Some(deg)) = (payload.as_object_mut(), forced_rotation_deg) {
            obj.insert("forced_rotation_deg".to_string(), json!(deg));
        }
        self.call("nest_multi_task_layers", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn export_multi_task_nested_dxf(
        &self,
        output_dir: &str,
        multi_nesting_result: &Value,
        batch_code: &str,
        equipment_name: &str,
        chord_tolerance_mm: Option<f64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "output_dir": output_dir,
            "multi_nesting_result": multi_nesting_result,
            "batch_code": batch_code,
            "equipment_name": equipment_name,
        });
        if let (Some(obj), Some(ct)) = (payload.as_object_mut(), chord_tolerance_mm) {
            obj.insert("chord_tolerance_mm".to_string(), json!(ct));
        }
        self.call("export_multi_task_nested_dxf", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn generate_job_sheet_pdf(
        &self,
        output_path: &str,
        task_code: &str,
        project_name: &str,
        photo_path: Option<&str>,
        photo_filename: Option<&str>,
        contour_summary: Option<&Value>,
        material: Option<&Value>,
        equipment: Option<&Value>,
        layer_plan: Option<&Value>,
        nesting_result: Option<&Value>,
        box_design: Option<&Value>,
        material_cost: Option<&Value>,
        orientation_record: Option<&Value>,
        no_pressure_zones: Option<&Value>,
        offset_mm: f64,
        tolerance_mm: f64,
        chord_tolerance_mm: Option<f64>,
        calibration_mode: &str,
        px_per_mm: Option<f64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "output_path": output_path,
            "task_code": task_code,
            "project_name": project_name,
            "photo_path": photo_path,
            "photo_filename": photo_filename,
            "contour_summary": contour_summary,
            "material": material,
            "equipment": equipment,
            "layer_plan": layer_plan,
            "nesting_result": nesting_result,
            "box_design": box_design,
            "material_cost": material_cost,
            "orientation_record": orientation_record,
            "no_pressure_zones": no_pressure_zones,
            "offset_mm": offset_mm,
            "tolerance_mm": tolerance_mm,
            "calibration_mode": calibration_mode,
            "px_per_mm": px_per_mm,
        });
        if let (Some(obj), Some(ct)) = (payload.as_object_mut(), chord_tolerance_mm) {
            obj.insert("chord_tolerance_mm".to_string(), json!(ct));
        }
        self.call("generate_job_sheet_pdf", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn export_outsource_package(
        &self,
        output_path: &str,
        task_code: &str,
        project_name: &str,
        photo_path: Option<&str>,
        photo_filename: Option<&str>,
        contour_summary: Option<&Value>,
        material: Option<&Value>,
        equipment: Option<&Value>,
        layer_plan: Option<&Value>,
        nesting_result: Option<&Value>,
        box_design: Option<&Value>,
        material_cost: Option<&Value>,
        orientation_record: Option<&Value>,
        no_pressure_zones: Option<&Value>,
        offset_mm: f64,
        tolerance_mm: f64,
        chord_tolerance_mm: Option<f64>,
        calibration_mode: &str,
        px_per_mm: Option<f64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "output_path": output_path,
            "task_code": task_code,
            "project_name": project_name,
            "photo_path": photo_path,
            "photo_filename": photo_filename,
            "contour_summary": contour_summary,
            "material": material,
            "equipment": equipment,
            "layer_plan": layer_plan,
            "nesting_result": nesting_result,
            "box_design": box_design,
            "material_cost": material_cost,
            "orientation_record": orientation_record,
            "no_pressure_zones": no_pressure_zones,
            "offset_mm": offset_mm,
            "tolerance_mm": tolerance_mm,
            "calibration_mode": calibration_mode,
            "px_per_mm": px_per_mm,
        });
        if let (Some(obj), Some(ct)) = (payload.as_object_mut(), chord_tolerance_mm) {
            obj.insert("chord_tolerance_mm".to_string(), json!(ct));
        }
        self.call("export_outsource_package", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn calculate_box_dimensions(
        &self,
        liner_length_mm: f64,
        liner_width_mm: f64,
        liner_height_mm: f64,
        side_buffer_mm: f64,
        vertical_buffer_mm: Option<f64>,
        wall_thickness_mm: f64,
        lid_height_ratio: f64,
        weight_g: Option<f64>,
        selected_box_type: Option<&str>,
        liner_source: &str,
    ) -> Result<Value, String> {
        let payload = json!({
            "liner_length_mm": liner_length_mm,
            "liner_width_mm": liner_width_mm,
            "liner_height_mm": liner_height_mm,
            "side_buffer_mm": side_buffer_mm,
            "vertical_buffer_mm": vertical_buffer_mm,
            "wall_thickness_mm": wall_thickness_mm,
            "lid_height_ratio": lid_height_ratio,
            "weight_g": weight_g,
            "selected_box_type": selected_box_type,
            "liner_source": liner_source,
        });
        self.call("calculate_box_dimensions", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn generate_labels_pdf(
        &self,
        output_path: &str,
        items: &Value,
        layout_mode: &str,
        a4_preset: &str,
        thermal_width_mm: f64,
        thermal_height_mm: f64,
        copies_per_task: i64,
        show_cut_guides: bool,
    ) -> Result<Value, String> {
        let payload = json!({
            "output_path": output_path,
            "items": items,
            "layout_mode": layout_mode,
            "a4_preset": a4_preset,
            "thermal_width_mm": thermal_width_mm,
            "thermal_height_mm": thermal_height_mm,
            "copies_per_task": copies_per_task,
            "show_cut_guides": show_cut_guides,
        });
        self.call("generate_labels_pdf", Some(payload))
    }

    #[allow(clippy::too_many_arguments)]
    pub fn export_rppack(
        &self,
        output_path: &str,
        task: &Value,
        design_params: &Value,
        material: Option<&Value>,
        equipment: Option<&Value>,
        trial_fittings: &Value,
        audit_logs: &Value,
        original_photo_path: Option<&str>,
        rectified_photo_path: Option<&str>,
        chord_tolerance_mm: Option<f64>,
    ) -> Result<Value, String> {
        let mut payload = json!({
            "output_path": output_path,
            "task": task,
            "design_params": design_params,
            "material": material,
            "equipment": equipment,
            "trial_fittings": trial_fittings,
            "audit_logs": audit_logs,
            "original_photo_path": original_photo_path,
            "rectified_photo_path": rectified_photo_path,
        });
        if let (Some(obj), Some(ct)) = (payload.as_object_mut(), chord_tolerance_mm) {
            obj.insert("chord_tolerance_mm".to_string(), json!(ct));
        }
        self.call("export_rppack", Some(payload))
    }

    pub fn unpack_rppack(&self, rppack_path: &str, extract_dir: &str) -> Result<Value, String> {
        let payload = json!({
            "rppack_path": rppack_path,
            "extract_dir": extract_dir,
        });
        self.call("unpack_rppack", Some(payload))
    }

    pub fn solve_crate_loading(
        &self,
        crates: &Value,
        items: &Value,
        gap_mm: f64,
    ) -> Result<Value, String> {
        let payload = json!({
            "crates": crates,
            "items": items,
            "gap_mm": gap_mm,
        });
        self.call("solve_crate_loading", Some(payload))
    }

    pub fn generate_loading_work_order_pdf(
        &self,
        output_path: &str,
        plan_meta: &Value,
        loading_result: &Value,
    ) -> Result<Value, String> {
        let payload = json!({
            "output_path": output_path,
            "plan_meta": plan_meta,
            "loading_result": loading_result,
        });
        self.call("generate_loading_work_order_pdf", Some(payload))
    }

    pub fn generate_visual_hull_3d<F>(
        &self,
        params: Value,
        on_progress: F,
    ) -> Result<Value, String>
    where
        F: FnMut(u32, &str),
    {
        self.call_with_progress("generate_visual_hull_3d", Some(params), on_progress)
    }

    pub fn export_visual_hull_stl(&self, params: Value) -> Result<Value, String> {
        self.call("export_visual_hull_stl", Some(params))
    }

    pub fn inspect_scan_model(&self, params: Value) -> Result<Value, String> {
        self.call("inspect_scan_model", Some(params))
    }

    pub fn generate_demo_bottle_stl(&self, params: Value) -> Result<Value, String> {
        self.call("generate_demo_bottle_stl", Some(params))
    }

    pub fn suggest_scan_model_pose(&self, params: Value) -> Result<Value, String> {
        self.call("suggest_scan_model_pose", Some(params))
    }

    pub fn pose_from_three_points(&self, params: Value) -> Result<Value, String> {
        self.call("pose_from_three_points", Some(params))
    }

    pub fn generate_scan_model_layer_plan(&self, params: Value) -> Result<Value, String> {
        self.call("generate_scan_model_layer_plan", Some(params))
    }

    fn mesh_repair_timeout() -> Duration {
        let secs = env::var("PACKSTUDIO_REPAIR_TIMEOUT_SECS")
            .ok()
            .and_then(|v| v.parse::<u64>().ok())
            .filter(|&v| v > 0)
            .unwrap_or(DEFAULT_MESH_REPAIR_TIMEOUT_SECS);
        Duration::from_secs(secs)
    }

    pub fn inspect_scan_mesh_health(&self, params: Value) -> Result<Value, String> {
        self.call_with_timeout(
            "inspect_scan_mesh_health",
            Some(params),
            Self::mesh_repair_timeout(),
        )
    }

    pub fn preview_repair_scan_model(&self, params: Value) -> Result<Value, String> {
        self.call_with_timeout(
            "preview_repair_scan_model",
            Some(params),
            Self::mesh_repair_timeout(),
        )
    }

    pub fn repair_scan_mesh_to_file(&self, params: Value) -> Result<Value, String> {
        self.call_with_timeout(
            "repair_scan_mesh_to_file",
            Some(params),
            Self::mesh_repair_timeout(),
        )
    }

    pub fn shutdown(&self) {
        if let Ok(mut guard) = self.inner.process.lock() {
            if let Some(mut proc) = guard.take() {
                proc.shutdown();
            }
        }
    }
}

fn probe_bundled_runtime(candidate_dir: &Path) -> Option<SidecarLaunchConfig> {
    let launcher_script = candidate_dir.join("run_sidecar.py");
    if !launcher_script.is_file() {
        return None;
    }

    let python_candidates: Vec<PathBuf> = if cfg!(target_os = "windows") {
        vec![candidate_dir.join("python").join("python.exe")]
    } else {
        vec![
            candidate_dir.join("python").join("bin").join("python3.13"),
            candidate_dir.join("python").join("bin").join("python3"),
            candidate_dir.join("python").join("bin").join("python"),
        ]
    };

    for py in python_candidates {
        if py.is_file() {
            return Some(SidecarLaunchConfig::BundledRuntime {
                runtime_dir: candidate_dir.to_path_buf(),
                python_bin: py,
                launcher_script,
            });
        }
    }
    None
}

pub fn resolve_sidecar_config(resource_dir: Option<&Path>) -> SidecarLaunchConfig {
    // Explicit bundled runtime override (used by tests & packaged smoke checks)
    if let Ok(custom_bundle) = env::var("PACKSTUDIO_SIDECAR_BUNDLE_DIR") {
        if let Some(cfg) = probe_bundled_runtime(Path::new(&custom_bundle)) {
            return cfg;
        }
    }

    // Explicit dev source override
    if let Ok(custom_dir) = env::var("PACKSTUDIO_SIDECAR_DIR") {
        let path = PathBuf::from(custom_dir);
        if path.exists() {
            return SidecarLaunchConfig::DevSource { sidecar_dir: path };
        }
    }

    // In release builds (installed app), always prefer the bundled self-contained Python runtime.
    let mut bundle_candidates: Vec<PathBuf> = Vec::new();
    if let Some(res_dir) = resource_dir {
        bundle_candidates.push(res_dir.join("sidecar-runtime"));
        bundle_candidates.push(res_dir.join("resources").join("sidecar-runtime"));
    }
    if let Ok(exe_path) = env::current_exe() {
        if let Some(exe_dir) = exe_path.parent() {
            bundle_candidates.push(exe_dir.join("sidecar-runtime"));
            bundle_candidates.push(exe_dir.join("resources").join("sidecar-runtime"));
            if let Some(parent) = exe_dir.parent() {
                bundle_candidates.push(parent.join("Resources").join("sidecar-runtime"));
                bundle_candidates.push(
                    parent
                        .join("Resources")
                        .join("resources")
                        .join("sidecar-runtime"),
                );
            }
        }
    }

    #[cfg(not(debug_assertions))]
    {
        for cand in &bundle_candidates {
            if let Some(cfg) = probe_bundled_runtime(cand) {
                return cfg;
            }
        }
    }

    // Development fallback: use `<repo>/sidecar` if present, otherwise try bundled candidates.
    let dev_dir = resolve_sidecar_dir();
    if dev_dir.join("packstudio_sidecar").is_dir() {
        return SidecarLaunchConfig::DevSource {
            sidecar_dir: dev_dir,
        };
    }

    for cand in &bundle_candidates {
        if let Some(cfg) = probe_bundled_runtime(cand) {
            return cfg;
        }
    }

    SidecarLaunchConfig::DevSource {
        sidecar_dir: dev_dir,
    }
}

pub fn resolve_sidecar_dir() -> PathBuf {
    if let Ok(custom) = env::var("PACKSTUDIO_SIDECAR_DIR") {
        let path = PathBuf::from(custom);
        if path.exists() {
            return path;
        }
    }

    // Development layout: <repo>/src-tauri -> <repo>/sidecar
    let manifest_sidecar = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(|p| p.join("sidecar"));
    if let Some(path) = manifest_sidecar {
        if path.exists() {
            return path;
        }
    }

    // Fallback: relative to current working directory
    let cwd_sidecar = env::current_dir()
        .unwrap_or_else(|_| PathBuf::from("."))
        .join("sidecar");
    cwd_sidecar
}

fn resolve_python_bin(sidecar_dir: &Path) -> PathBuf {
    if let Ok(custom) = env::var("PACKSTUDIO_SIDECAR_PYTHON") {
        let path = PathBuf::from(custom);
        if path.exists() {
            return path;
        }
    }

    if cfg!(target_os = "windows") {
        let win_venv = sidecar_dir.join(".venv").join("Scripts").join("python.exe");
        if win_venv.exists() {
            return win_venv;
        }
        return PathBuf::from("python");
    }

    let venv_python = sidecar_dir.join(".venv").join("bin").join("python");
    if venv_python.exists() {
        return venv_python;
    }

    PathBuf::from("python3")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sidecar_returns_version_and_calibrates_scale_over_stdio_rpc() {
        let sidecar_dir = resolve_sidecar_dir();
        let manager = SidecarManager::new(sidecar_dir);

        let info = manager
            .get_version()
            .expect("sidecar should respond with version");
        assert_eq!(info.service, "packstudio-geometry-sidecar");
        assert_eq!(info.version, env!("CARGO_PKG_VERSION"));
        assert_eq!(info.protocol_version, 1);
        assert_eq!(info.unit, "mm");
        assert!(info.pid > 0);

        // Calling a second time reuses the same live sidecar process.
        let second = manager
            .get_version()
            .expect("second version call should succeed");
        assert_eq!(second.pid, info.pid);

        // Verify parameterized geometry RPC round-trip.
        let cal = manager
            .calibrate_scale([0.0, 0.0], [300.0, 400.0], 100.0)
            .expect("calibrate_scale should succeed");
        let px_per_mm = cal
            .get("px_per_mm")
            .and_then(|v| v.as_f64())
            .expect("px_per_mm should be present");
        assert!((px_per_mm - 5.0).abs() < 1e-6);

        // Verify end-to-end OpenCV contour extraction + 5mm outward offset over stdio RPC.
        let sample_path = std::env::temp_dir().join(format!(
            "packstudio_test_sample_{}.bmp",
            std::process::id()
        ));
        write_test_rect_bmp(&sample_path, 400, 300, 100, 75, 300, 225);

        let inspect = manager
            .inspect_image(&sample_path.display().to_string())
            .expect("inspect_image should succeed");
        assert_eq!(inspect.get("width_px").and_then(|v| v.as_i64()), Some(400));
        assert_eq!(inspect.get("height_px").and_then(|v| v.as_i64()), Some(300));

        // 2.0 px/mm => 200px x 150px rect = 100mm x 75mm; +5mm offset => ~110mm x 85mm
        let extracted = manager
            .extract_contour(
                &sample_path.display().to_string(),
                2.0,
                128,
                "auto",
                5.0,
                0.5,
                None,
            )
            .expect("extract_contour should succeed");

        let _ = std::fs::remove_file(&sample_path);

        let base_w = extracted["base_contour"]["bbox_mm"]["width_mm"]
            .as_f64()
            .expect("base width_mm");
        let base_h = extracted["base_contour"]["bbox_mm"]["height_mm"]
            .as_f64()
            .expect("base height_mm");
        let off_w = extracted["offset_contour"]["bbox_mm"]["width_mm"]
            .as_f64()
            .expect("offset width_mm");
        let off_h = extracted["offset_contour"]["bbox_mm"]["height_mm"]
            .as_f64()
            .expect("offset height_mm");
        let max_err = extracted["base_contour"]["max_error_mm"]
            .as_f64()
            .expect("max_error_mm");

        assert!((base_w - 100.0).abs() < 1.5, "base_w={base_w}");
        assert!((base_h - 75.0).abs() < 1.5, "base_h={base_h}");
        assert!(((off_w - base_w) - 10.0).abs() < 0.5, "delta_w={}", off_w - base_w);
        assert!(((off_h - base_h) - 10.0).abs() < 0.5, "delta_h={}", off_h - base_h);
        assert!(max_err <= 0.5, "max_err={max_err}");

        // Verify manual contour node refit RPC round-trip.
        let manual = manager
            .refit_manual_contour(
                &[[10.0, 10.0], [120.0, 10.0], [110.0, 70.0], [10.0, 70.0]],
                2.0,
                400,
                300,
                128,
                "auto",
                "dark",
                5.0,
                0.5,
            )
            .expect("refit_manual_contour should succeed");
        assert_eq!(manual["is_manual_edited"].as_bool(), Some(true));
        let manual_w = manual["base_contour"]["bbox_mm"]["width_mm"]
            .as_f64()
            .expect("manual width_mm");
        assert!((manual_w - 110.0).abs() < 0.3, "manual_w={manual_w}");

        // Verify DXF export RPC round-trip over live Rust <-> Python sidecar.
        let dxf_path = std::env::temp_dir().join(format!(
            "packstudio_test_export_{}.dxf",
            std::process::id()
        ));
        let offset_pts: Vec<[f64; 2]> = extracted["offset_contour"]["polyline_mm"]
            .as_array()
            .expect("offset polyline_mm array")
            .iter()
            .map(|pt| {
                [
                    pt[0].as_f64().expect("x_mm"),
                    pt[1].as_f64().expect("y_mm"),
                ]
            })
            .collect();
        let exported = manager
            .export_dxf(
                &dxf_path.display().to_string(),
                &offset_pts,
                "青铜器测试",
                "PS-0001",
                5.0,
                0.5,
                Some(0.1),
                Some("EPE-DEFAULT"),
                Some("draft"),
            )
            .expect("export_dxf should succeed");

        assert!(dxf_path.is_file(), "exported DXF file should exist");
        assert_eq!(exported["unit"].as_str(), Some("mm"));
        assert_eq!(exported["is_closed"].as_bool(), Some(true));
        assert_eq!(exported["material_unfinalized"].as_bool(), Some(true));
        let raw_v = exported["raw_vertex_count"].as_u64().expect("raw_vertex_count");
        let dec_v = exported["decimated_vertex_count"]
            .as_u64()
            .expect("decimated_vertex_count");
        assert!(raw_v >= dec_v && dec_v >= 4, "raw_v={raw_v}, dec_v={dec_v}");
        let max_chord_err = exported["max_chord_error_mm"]
            .as_f64()
            .expect("max_chord_error_mm");
        assert!(max_chord_err <= 0.1, "max_chord_err={max_chord_err}");
        let dxf_w = exported["bbox_mm"]["width_mm"]
            .as_f64()
            .expect("dxf width_mm");
        let dxf_h = exported["bbox_mm"]["height_mm"]
            .as_f64()
            .expect("dxf height_mm");
        assert!((dxf_w - off_w).abs() <= 0.1, "dxf_w={dxf_w}, off_w={off_w}");
        assert!((dxf_h - off_h).abs() <= 0.1, "dxf_h={dxf_h}, off_h={off_h}");
        let _ = std::fs::remove_file(&dxf_path);

        // Verify layered liner plan (90mm height / 30mm sheet -> 3 layers) + layered DXF export over RPC.
        let base_pts: Vec<[f64; 2]> = extracted["base_contour"]["polyline_mm"]
            .as_array()
            .expect("base polyline_mm array")
            .iter()
            .map(|pt| {
                [
                    pt[0].as_f64().expect("x_mm"),
                    pt[1].as_f64().expect("y_mm"),
                ]
            })
            .collect();
        let layer_overrides = json!([
            { "layer_index": 1, "scale_ratio": 1.0, "offset_mm": 5.0 },
            { "layer_index": 2, "scale_ratio": 1.0, "offset_mm": 10.0 },
            { "layer_index": 3, "scale_ratio": 0.9, "offset_mm": 3.0 },
        ]);
        let layer_plan = manager
            .generate_layer_plan(&base_pts, 90.0, 30.0, 5.0, 0.5, Some(&layer_overrides), None, None, None, None)
            .expect("generate_layer_plan should succeed");
        assert_eq!(layer_plan["layer_count"].as_u64(), Some(3));
        let layers_arr = layer_plan["layers"].as_array().expect("layers array");
        assert_eq!(layers_arr.len(), 3);
        let l1_w = layers_arr[0]["bbox_mm"]["width_mm"].as_f64().unwrap();
        let l2_w = layers_arr[1]["bbox_mm"]["width_mm"].as_f64().unwrap();
        assert!(((l2_w - l1_w) - 10.0).abs() < 0.8, "l1_w={l1_w}, l2_w={l2_w}");

        let multi_dxf = std::env::temp_dir().join(format!(
            "packstudio_test_layers_multi_{}.dxf",
            std::process::id()
        ));
        let layered_res = manager
            .export_layered_dxf(
                &multi_dxf.display().to_string(),
                "multi_layer",
                &layer_plan["layers"],
                "青铜器分层测试",
                "PS-0001",
                90.0,
                30.0,
                0.5,
                Some(0.1),
                "EPE-DEFAULT",
                "draft",
                None,
            )
            .expect("export_layered_dxf should succeed");
        assert!(multi_dxf.is_file(), "multi-layer DXF file should exist");
        assert_eq!(layered_res["layer_count"].as_u64(), Some(3));
        assert_eq!(layered_res["material_unfinalized"].as_bool(), Some(true));
        let _ = std::fs::remove_file(&multi_dxf);

        // Verify ArUco calibration board presets & A4/A3 PDF generation RPC round-trip.
        let presets = manager
            .get_calibration_board_presets()
            .expect("get_calibration_board_presets should succeed");
        assert_eq!(presets["aruco_dict"].as_str(), Some("DICT_4X4_50"));
        assert_eq!(
            presets["presets"]["A4"]["marker_center_dx_mm"].as_f64(),
            Some(240.0)
        );
        assert_eq!(
            presets["presets"]["A3"]["marker_center_dx_mm"].as_f64(),
            Some(340.0)
        );

        let pdf_path = std::env::temp_dir().join(format!(
            "packstudio_test_board_a4_{}.pdf",
            std::process::id()
        ));
        let pdf_res = manager
            .generate_calibration_board_pdf(&pdf_path.display().to_string(), "A4")
            .expect("generate_calibration_board_pdf should succeed");
        assert!(pdf_path.is_file(), "generated calibration PDF should exist");
        assert_eq!(pdf_res["paper_size"].as_str(), Some("A4"));
        assert_eq!(pdf_res["unit"].as_str(), Some("mm"));
        let _ = std::fs::remove_file(&pdf_path);

        // Verify 3-layer nesting + job sheet PDF + outsource ZIP over live Rust <-> Python RPC.
        let nested = manager
            .nest_layers(&layer_plan["layers"], 600.0, 400.0, 10.0, 10.0, 0.2, true, None)
            .expect("nest_layers should succeed");
        assert_eq!(nested["sheet_count"].as_u64(), Some(1));
        assert_eq!(nested["placed_count"].as_u64(), Some(3));
        assert_eq!(nested["collision_check"]["passed"].as_bool(), Some(true));
        assert_eq!(
            nested["collision_check"]["overlap_pair_count"].as_u64(),
            Some(0)
        );

        let mat_val = json!({
            "name": "EPE-DEFAULT",
            "material_type": "cushion",
            "grade": "EPE-DEFAULT",
            "supplier": "内置占位",
            "density_kg_m3": 25.0,
            "thickness_specs_mm": [10.0, 20.0, 30.0, 50.0],
            "ph_value": 7.0,
            "status": "draft",
        });
        let eq_val = json!({
            "name": "外协-默认",
            "equipment_type": "outsource",
            "model": "内置占位",
            "bed_length_mm": 2000.0,
            "bed_width_mm": 1200.0,
            "max_thickness_mm": 100.0,
            "kerf_mm": 0.0,
            "output_format": "outsource_zip",
            "status": "draft",
        });

        let job_pdf_path = std::env::temp_dir().join(format!(
            "packstudio_test_jobsheet_{}.pdf",
            std::process::id()
        ));
        let job_pdf_res = manager
            .generate_job_sheet_pdf(
                &job_pdf_path.display().to_string(),
                "PS-0001",
                "青铜器作业单测试",
                None,
                None,
                Some(&extracted),
                Some(&mat_val),
                Some(&eq_val),
                Some(&layer_plan),
                Some(&nested),
                None,
                None,
                None,
                None,
                5.0,
                0.5,
                Some(0.1),
                "auto",
                Some(2.0),
            )
            .expect("generate_job_sheet_pdf should succeed");
        assert!(job_pdf_path.is_file(), "job sheet PDF should exist");
        assert_eq!(job_pdf_res["page_count"].as_u64(), Some(1));
        assert_eq!(job_pdf_res["qr_content"].as_str(), Some("PS-0001"));
        let _ = std::fs::remove_file(&job_pdf_path);

        let zip_path = std::env::temp_dir().join(format!(
            "packstudio_test_outsource_{}.zip",
            std::process::id()
        ));
        let zip_res = manager
            .export_outsource_package(
                &zip_path.display().to_string(),
                "PS-0001",
                "青铜器外协包测试",
                None,
                None,
                Some(&extracted),
                Some(&mat_val),
                Some(&eq_val),
                Some(&layer_plan),
                Some(&nested),
                None,
                None,
                None,
                None,
                5.0,
                0.5,
                Some(0.1),
                "auto",
                Some(2.0),
            )
            .expect("export_outsource_package should succeed");
        assert!(zip_path.is_file(), "outsource zip should exist");
        assert!(!zip_res["dxf_files"].as_array().unwrap().is_empty());
        assert!(zip_res["pdf_file"].as_str().unwrap().ends_with(".pdf"));
        assert!(!zip_res["bom_files"].as_array().unwrap().is_empty());
        let _ = std::fs::remove_file(&zip_path);

        // Verify box calculation & label PDF over stdio RPC
        let box_calc = manager
            .calculate_box_dimensions(
                300.0,
                200.0,
                120.0,
                20.0,
                Some(20.0),
                10.0,
                0.25,
                Some(12500.0),
                None,
                "manual",
            )
            .expect("calculate_box_dimensions should succeed");
        assert_eq!(box_calc["outer_mm"]["length_mm"].as_f64(), Some(360.0));
        assert_eq!(box_calc["outer_mm"]["width_mm"].as_f64(), Some(260.0));
        assert_eq!(box_calc["outer_mm"]["height_mm"].as_f64(), Some(180.0));
        assert_eq!(
            box_calc["recommended_box_type"].as_str(),
            Some("clamshell_case")
        );

        let label_pdf_path = std::env::temp_dir().join(format!(
            "packstudio_test_labels_{}.pdf",
            std::process::id()
        ));
        let label_items = json!([
            {
                "task_code": "PS-0001",
                "artifact_name": "西周青铜鼎",
                "weight_g": 12500.0,
                "unit_outer_length_mm": 360.0,
                "unit_outer_width_mm": 260.0,
                "unit_outer_height_mm": 180.0,
                "box_type": "clamshell_case",
                "label_orientation": "this_way_up",
                "label_fragile": true
            }
        ]);
        let label_res = manager
            .generate_labels_pdf(
                &label_pdf_path.display().to_string(),
                &label_items,
                "a4_grid",
                "a4_2x4",
                100.0,
                70.0,
                1,
                true,
            )
            .expect("generate_labels_pdf should succeed");
        assert!(label_pdf_path.is_file(), "label PDF should exist");
        assert_eq!(label_res["page_count"].as_u64(), Some(1));
        assert_eq!(label_res["overflow_detected"].as_bool(), Some(false));
        let _ = std::fs::remove_file(&label_pdf_path);

        // Verify three-view visual hull 3D generation with live progress stream + binary STL export
        let mut progress_steps: Vec<(u32, String)> = Vec::new();
        let top_circle: Vec<[f64; 2]> = (0..24)
            .map(|i| {
                let a = (std::f64::consts::TAU * i as f64) / 24.0;
                [120.0 + 75.0 * a.cos(), 95.0 + 75.0 * a.sin()]
            })
            .collect();
        let vase_elev = json!([
            [85.5, 35.0],
            [154.5, 35.0],
            [162.0, 55.0],
            [176.0, 78.0],
            [188.0, 112.0],
            [195.0, 155.0],
            [45.0, 155.0],
            [52.0, 112.0],
            [64.0, 78.0],
            [78.0, 55.0]
        ]);
        let hull_res = manager
            .generate_visual_hull_3d(
                json!({
                    "top_polyline_mm": top_circle,
                    "front_polyline_mm": vase_elev,
                    "side_polyline_mm": vase_elev,
                    "voxel_size_mm": 3.0,
                    "top_px_per_mm": 2.0,
                    "front_px_per_mm": 2.0,
                    "side_px_per_mm": 2.0,
                }),
                |pct, stage| {
                    progress_steps.push((pct, stage.to_string()));
                },
            )
            .expect("generate_visual_hull_3d should succeed");
        assert!(progress_steps.len() >= 3, "expected streamed progress updates");
        assert_eq!(progress_steps.last().map(|x| x.0), Some(100));
        assert_eq!(hull_res["bbox_deviation_mm"]["within_threshold"].as_bool(), Some(true));
        let stl_path = std::env::temp_dir().join(format!(
            "packstudio_test_hull_{}.stl",
            std::process::id()
        ));
        let stl_res = manager
            .export_visual_hull_stl(json!({
                "output_path": stl_path.display().to_string(),
                "vertices_f32_b64": hull_res["mesh"]["vertices_f32_b64"],
                "indices_u32_b64": hull_res["mesh"]["indices_u32_b64"],
                "task_code": "DEMO-PS-V1-VASE",
            }))
            .expect("export_visual_hull_stl should succeed");
        let actual_stl_path = PathBuf::from(stl_res["output_path"].as_str().unwrap());
        assert!(actual_stl_path.is_file(), "exported STL should exist");
        assert!(
            stl_res["filename"]
                .as_str()
                .unwrap()
                .contains("近似模型-三视图生成-非测量级")
        );
        let _ = std::fs::remove_file(&actual_stl_path);

        manager.shutdown();
    }

    #[test]
    fn sidecar_timeout_returns_chinese_error_and_recovers_cleanly() {
        let sidecar_dir = resolve_sidecar_dir();
        let manager = SidecarManager::new(sidecar_dir);

        // Warm up once
        let first = manager.get_version().expect("initial version ok");
        assert!(first.pid > 0);

        // Force an immediate zero-duration timeout to verify Chinese timeout error & auto-kill
        let err = manager
            .call_with_timeout("version", None, Duration::from_nanos(1))
            .expect_err("1ns timeout should trigger SIDECAR_TIMEOUT");
        assert!(
            err.starts_with("SIDECAR_TIMEOUT:") && err.contains("几何计算超时"),
            "unexpected timeout error: {err}"
        );

        // Subsequent call must cleanly respawn a healthy sidecar process
        let recovered = manager
            .get_version()
            .expect("sidecar should respawn cleanly after timeout");
        assert!(recovered.pid > 0);
        assert_ne!(recovered.pid, first.pid);

        manager.shutdown();
    }

    fn write_test_rect_bmp(
        path: &PathBuf,
        width: u32,
        height: u32,
        x0: u32,
        y0: u32,
        x1: u32,
        y1: u32,
    ) {
        let row_stride = ((width * 3 + 3) / 4) * 4;
        let pixel_bytes = row_stride * height;
        let file_size = 54 + pixel_bytes;

        let mut buf = vec![0u8; file_size as usize];
        // BITMAPFILEHEADER
        buf[0..2].copy_from_slice(b"BM");
        buf[2..6].copy_from_slice(&file_size.to_le_bytes());
        buf[10..14].copy_from_slice(&54u32.to_le_bytes());
        // BITMAPINFOHEADER
        buf[14..18].copy_from_slice(&40u32.to_le_bytes());
        buf[18..22].copy_from_slice(&(width as i32).to_le_bytes());
        buf[22..26].copy_from_slice(&(height as i32).to_le_bytes());
        buf[26..28].copy_from_slice(&1u16.to_le_bytes());
        buf[28..30].copy_from_slice(&24u16.to_le_bytes());
        buf[34..38].copy_from_slice(&pixel_bytes.to_le_bytes());

        for y in 0..height {
            let bmp_row = height - 1 - y;
            let row_offset = 54 + (bmp_row * row_stride) as usize;
            for x in 0..width {
                let inside = x >= x0 && x < x1 && y >= y0 && y < y1;
                let color: u8 = if inside { 30 } else { 245 };
                let idx = row_offset + (x * 3) as usize;
                buf[idx] = color;
                buf[idx + 1] = color;
                buf[idx + 2] = color;
            }
        }

        std::fs::write(path, buf).expect("write test bmp");
    }
}
