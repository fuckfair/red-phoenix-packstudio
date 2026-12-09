use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::env;
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::Mutex;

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
    stdout: BufReader<ChildStdout>,
    next_id: u64,
}

impl RunningSidecar {
    fn spawn(sidecar_dir: &PathBuf) -> Result<Self, String> {
        let python_bin = resolve_python_bin(sidecar_dir);
        let mut cmd = Command::new(&python_bin);
        cmd.arg("-u")
            .arg("-m")
            .arg("packstudio_sidecar")
            .current_dir(sidecar_dir)
            .env("PYTHONPATH", sidecar_dir)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit());

        let mut child = cmd.spawn().map_err(|err| {
            format!(
                "failed to spawn Python sidecar ({} in {}): {err}",
                python_bin.display(),
                sidecar_dir.display()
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

        Ok(Self {
            child,
            stdin,
            stdout: BufReader::new(stdout),
            next_id: 1,
        })
    }

    fn is_alive(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }

    fn call(&mut self, method: &str) -> Result<Value, String> {
        let req_id = self.next_id;
        self.next_id += 1;

        let payload = json!({
            "id": req_id,
            "method": method,
        });

        let line = serde_json::to_string(&payload)
            .map_err(|err| format!("failed to serialize sidecar request: {err}"))?;

        self.stdin
            .write_all(line.as_bytes())
            .and_then(|_| self.stdin.write_all(b"\n"))
            .and_then(|_| self.stdin.flush())
            .map_err(|err| format!("failed to write to sidecar stdin: {err}"))?;

        let mut response_line = String::new();
        let bytes = self
            .stdout
            .read_line(&mut response_line)
            .map_err(|err| format!("failed to read from sidecar stdout: {err}"))?;

        if bytes == 0 {
            return Err("Python sidecar closed stdout unexpectedly".to_string());
        }

        let response: SidecarResponse = serde_json::from_str(response_line.trim())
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

        response
            .result
            .ok_or_else(|| "sidecar returned ok without result".to_string())
    }

    fn shutdown(&mut self) {
        let _ = self.call("shutdown");
        if matches!(self.child.try_wait(), Ok(None)) {
            let _ = self.child.kill();
        }
        let _ = self.child.wait();
    }
}

pub struct SidecarManager {
    sidecar_dir: PathBuf,
    process: Mutex<Option<RunningSidecar>>,
}

impl SidecarManager {
    pub fn new(sidecar_dir: PathBuf) -> Self {
        Self {
            sidecar_dir,
            process: Mutex::new(None),
        }
    }

    pub fn start(&self) -> Result<(), String> {
        let mut guard = self
            .process
            .lock()
            .map_err(|_| "sidecar mutex poisoned".to_string())?;
        if let Some(proc) = guard.as_mut() {
            if proc.is_alive() {
                return Ok(());
            }
        }
        *guard = Some(RunningSidecar::spawn(&self.sidecar_dir)?);
        Ok(())
    }

    pub fn get_version(&self) -> Result<SidecarVersionInfo, String> {
        let mut guard = self
            .process
            .lock()
            .map_err(|_| "sidecar mutex poisoned".to_string())?;

        let needs_spawn = match guard.as_mut() {
            Some(proc) => !proc.is_alive(),
            None => true,
        };

        if needs_spawn {
            *guard = Some(RunningSidecar::spawn(&self.sidecar_dir)?);
        }

        let proc = guard
            .as_mut()
            .ok_or_else(|| "sidecar process unavailable".to_string())?;

        let result = proc.call("version")?;
        serde_json::from_value(result)
            .map_err(|err| format!("failed to parse sidecar version payload: {err}"))
    }

    pub fn shutdown(&self) {
        if let Ok(mut guard) = self.process.lock() {
            if let Some(mut proc) = guard.take() {
                proc.shutdown();
            }
        }
    }
}

impl Drop for SidecarManager {
    fn drop(&mut self) {
        self.shutdown();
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

fn resolve_python_bin(sidecar_dir: &PathBuf) -> PathBuf {
    if let Ok(custom) = env::var("PACKSTUDIO_SIDECAR_PYTHON") {
        let path = PathBuf::from(custom);
        if path.exists() {
            return path;
        }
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
    fn sidecar_returns_version_over_stdio_rpc() {
        let sidecar_dir = resolve_sidecar_dir();
        let manager = SidecarManager::new(sidecar_dir);

        let info = manager
            .get_version()
            .expect("sidecar should respond with version");
        assert_eq!(info.service, "packstudio-geometry-sidecar");
        assert_eq!(info.version, "0.1.0");
        assert_eq!(info.protocol_version, 1);
        assert_eq!(info.unit, "mm");
        assert!(info.pid > 0);

        // Calling a second time reuses the same live sidecar process.
        let second = manager
            .get_version()
            .expect("second version call should succeed");
        assert_eq!(second.pid, info.pid);

        manager.shutdown();
    }
}
