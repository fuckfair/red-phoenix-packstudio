//! Background folder watcher for Revo Scan exported 3D models (STL / OBJ / PLY).
//!
//! Uses a lightweight polling loop with write-stabilization (zero extra crate
//! dependencies) so partially written large scans are never parsed prematurely.
//! On new or modified model files, emits the Tauri event `scan-watch-file-detected`
//! together with any matching already-imported scan models for overwrite/versioning UX.

use crate::db::DatabaseState;
use crate::scan_models_db::{
    find_scan_models_by_filename_conn, load_scan_watch_settings_conn, MatchingScanModelSummary,
};
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::Emitter;

pub const EVENT_SCAN_WATCH_DETECTED: &str = "scan-watch-file-detected";
const SUPPORTED_EXTS: &[&str] = &["stl", "obj", "ply"];

#[derive(Debug, Clone, PartialEq, Eq)]
struct FileFingerprint {
    size_bytes: u64,
    modified_ms: u128,
}

#[derive(Debug, Clone)]
struct PendingFile {
    fingerprint: FileFingerprint,
    event_kind: String, // "created" | "updated"
    stable_ticks: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScanWatchDetectedEvent {
    pub file_path: String,
    pub filename: String,
    pub file_format: String,
    pub file_size_bytes: u64,
    pub modified_epoch_ms: u64,
    pub event_kind: String, // "created" | "updated"
    pub matching_models: Vec<MatchingScanModelSummary>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ScanWatchConfig {
    pub enabled: bool,
    pub watch_dir: String,
    pub dir_exists: bool,
    pub is_running: bool,
    pub supported_extensions: Vec<String>,
    pub last_event_at: Option<String>,
    pub last_detected_filename: Option<String>,
    pub last_error: Option<String>,
}

pub fn is_supported_scan_filename(name: &str) -> Option<&'static str> {
    if name.starts_with('.') || name.starts_with('~') {
        return None;
    }
    let lower = name.to_ascii_lowercase();
    if lower.ends_with(".tmp") || lower.ends_with(".part") || lower.ends_with(".crdownload") {
        return None;
    }
    let ext = Path::new(name)
        .extension()
        .and_then(|s| s.to_str())
        .map(|s| s.to_ascii_lowercase())?;
    SUPPORTED_EXTS
        .iter()
        .copied()
        .find(|allowed| *allowed == ext.as_str())
}

fn read_dir_fingerprints(dir: &Path) -> Result<HashMap<String, (PathBuf, &'static str, FileFingerprint)>, String> {
    let entries = fs::read_dir(dir)
        .map_err(|err| format!("读取监听目录失败（{}）：{err}", dir.display()))?;
    let mut out = HashMap::new();
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_file() {
            continue;
        }
        let Some(name_os) = path.file_name() else {
            continue;
        };
        let filename = name_os.to_string_lossy().to_string();
        let Some(fmt) = is_supported_scan_filename(&filename) else {
            continue;
        };
        let Ok(meta) = entry.metadata() else {
            continue;
        };
        let modified_ms = meta
            .modified()
            .ok()
            .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
            .map(|d| d.as_millis())
            .unwrap_or(0);
        out.insert(
            filename,
            (
                path,
                fmt,
                FileFingerprint {
                    size_bytes: meta.len(),
                    modified_ms,
                },
            ),
        );
    }
    Ok(out)
}

/// Pure, deterministic directory snapshot tracker (easily unit-tested without sleeps).
pub struct ScanWatchTracker {
    active_dir: Option<PathBuf>,
    baseline_ready: bool,
    known: HashMap<String, FileFingerprint>,
    pending: HashMap<String, PendingFile>,
    stable_ticks_required: u32,
}

impl ScanWatchTracker {
    pub fn new(stable_ticks_required: u32) -> Self {
        Self {
            active_dir: None,
            baseline_ready: false,
            known: HashMap::new(),
            pending: HashMap::new(),
            stable_ticks_required,
        }
    }

    pub fn reset(&mut self) {
        self.active_dir = None;
        self.baseline_ready = false;
        self.known.clear();
        self.pending.clear();
    }

    /// Scan `dir` once. First call on a directory establishes baseline (returns empty).
    /// Subsequent calls emit newly created or modified model files once their size & mtime stabilize.
    pub fn poll_dir(&mut self, dir: &Path) -> Result<Vec<(PathBuf, String, &'static str, u64, u128, String)>, String> {
        if self.active_dir.as_deref() != Some(dir) {
            self.reset();
            self.active_dir = Some(dir.to_path_buf());
        }

        let current = read_dir_fingerprints(dir)?;

        if !self.baseline_ready {
            for (name, (_, _, fp)) in current {
                self.known.insert(name, fp);
            }
            self.baseline_ready = true;
            return Ok(Vec::new());
        }

        // Prune deleted files from known & pending so re-adding the same filename later triggers cleanly
        self.known.retain(|name, _| current.contains_key(name));
        self.pending.retain(|name, _| current.contains_key(name));

        let mut ready_events = Vec::new();

        for (filename, (path, fmt, fp)) in current {
            if fp.size_bytes == 0 {
                // Still empty / being created
                continue;
            }

            if let Some(prev_known) = self.known.get(&filename) {
                if *prev_known == fp {
                    self.pending.remove(&filename);
                    continue;
                }
            }

            let event_kind = if self.known.contains_key(&filename) {
                "updated"
            } else {
                "created"
            };

            let should_emit = match self.pending.get_mut(&filename) {
                Some(entry) if entry.fingerprint == fp => {
                    entry.stable_ticks += 1;
                    entry.stable_ticks >= self.stable_ticks_required
                }
                _ => {
                    if self.stable_ticks_required == 0 {
                        true
                    } else {
                        self.pending.insert(
                            filename.clone(),
                            PendingFile {
                                fingerprint: fp.clone(),
                                event_kind: event_kind.to_string(),
                                stable_ticks: 0,
                            },
                        );
                        false
                    }
                }
            };

            if should_emit {
                let kind = self
                    .pending
                    .remove(&filename)
                    .map(|p| p.event_kind)
                    .unwrap_or_else(|| event_kind.to_string());
                self.known.insert(filename.clone(), fp.clone());
                ready_events.push((path, filename, fmt, fp.size_bytes, fp.modified_ms, kind));
            }
        }

        ready_events.sort_by(|a, b| a.1.cmp(&b.1));
        Ok(ready_events)
    }
}

struct WatcherRuntimeState {
    enabled: bool,
    watch_dir: String,
    dirty_reset: bool,
    last_event_at: Option<String>,
    last_detected_filename: Option<String>,
    last_error: Option<String>,
}

pub struct ScanWatcherManager {
    stop_flag: Arc<AtomicBool>,
    runtime: Arc<Mutex<WatcherRuntimeState>>,
    handle: Mutex<Option<JoinHandle<()>>>,
}

impl ScanWatcherManager {
    pub fn start(app_handle: tauri::AppHandle, database: DatabaseState) -> Self {
        let initial = database
            .with_conn(|conn| load_scan_watch_settings_conn(conn))
            .unwrap_or(crate::scan_models_db::PersistedScanWatchSettings {
                enabled: false,
                watch_dir: String::new(),
            });

        let stop_flag = Arc::new(AtomicBool::new(false));
        let runtime = Arc::new(Mutex::new(WatcherRuntimeState {
            enabled: initial.enabled,
            watch_dir: initial.watch_dir,
            dirty_reset: true,
            last_event_at: None,
            last_detected_filename: None,
            last_error: None,
        }));

        let thread_stop = Arc::clone(&stop_flag);
        let thread_runtime = Arc::clone(&runtime);

        let handle = thread::Builder::new()
            .name("packstudio-scan-watcher".to_string())
            .spawn(move || {
                // Require 1 consecutive stable poll tick (~1s unchanged size & mtime) before emitting
                let mut tracker = ScanWatchTracker::new(1);

                while !thread_stop.load(Ordering::Relaxed) {
                    let (enabled, watch_dir, need_reset) = {
                        match thread_runtime.lock() {
                            Ok(mut guard) => {
                                let reset = guard.dirty_reset;
                                guard.dirty_reset = false;
                                (guard.enabled, guard.watch_dir.clone(), reset)
                            }
                            Err(_) => (false, String::new(), true),
                        }
                    };

                    if need_reset {
                        tracker.reset();
                    }

                    if enabled && !watch_dir.trim().is_empty() {
                        let dir = PathBuf::from(watch_dir.trim());
                        if dir.is_dir() {
                            match tracker.poll_dir(&dir) {
                                Ok(events) => {
                                    if let Ok(mut guard) = thread_runtime.lock() {
                                        guard.last_error = None;
                                    }
                                    for (path, filename, fmt, size_bytes, mod_ms, mut event_kind) in
                                        events
                                    {
                                        let matching = database
                                            .with_conn(|conn| {
                                                find_scan_models_by_filename_conn(conn, &filename)
                                            })
                                            .unwrap_or_default();
                                        if !matching.is_empty() {
                                            event_kind = "updated".to_string();
                                        }
                                        let now_epoch = SystemTime::now()
                                            .duration_since(UNIX_EPOCH)
                                            .map(|d| d.as_secs())
                                            .unwrap_or(0);
                                        let payload = ScanWatchDetectedEvent {
                                            file_path: path.display().to_string(),
                                            filename: filename.clone(),
                                            file_format: fmt.to_string(),
                                            file_size_bytes: size_bytes,
                                            modified_epoch_ms: mod_ms as u64,
                                            event_kind,
                                            matching_models: matching,
                                        };
                                        if let Ok(mut guard) = thread_runtime.lock() {
                                            guard.last_event_at = Some(format!("{now_epoch}"));
                                            guard.last_detected_filename = Some(filename);
                                        }
                                        let _ = app_handle.emit(EVENT_SCAN_WATCH_DETECTED, payload);
                                    }
                                }
                                Err(err) => {
                                    if let Ok(mut guard) = thread_runtime.lock() {
                                        guard.last_error = Some(err);
                                    }
                                }
                            }
                        } else if let Ok(mut guard) = thread_runtime.lock() {
                            guard.last_error =
                                Some(format!("监听目录不存在或不可访问：{}", dir.display()));
                        }
                    } else {
                        tracker.reset();
                    }

                    // Sleep in short slices so app exit is snappy
                    for _ in 0..10 {
                        if thread_stop.load(Ordering::Relaxed) {
                            break;
                        }
                        thread::sleep(Duration::from_millis(100));
                    }
                }
            })
            .ok();

        Self {
            stop_flag,
            runtime,
            handle: Mutex::new(handle),
        }
    }

    pub fn update_config(&self, enabled: bool, watch_dir: String) {
        if let Ok(mut guard) = self.runtime.lock() {
            let changed = guard.enabled != enabled || guard.watch_dir != watch_dir;
            guard.enabled = enabled;
            guard.watch_dir = watch_dir;
            if changed {
                guard.dirty_reset = true;
                guard.last_error = None;
            }
        }
    }

    pub fn status_config(&self, persisted_enabled: bool, persisted_dir: String) -> ScanWatchConfig {
        let dir_exists = !persisted_dir.trim().is_empty() && Path::new(persisted_dir.trim()).is_dir();
        let (last_event_at, last_detected_filename, last_error) = match self.runtime.lock() {
            Ok(guard) => (
                guard.last_event_at.clone(),
                guard.last_detected_filename.clone(),
                guard.last_error.clone(),
            ),
            Err(_) => (None, None, None),
        };
        ScanWatchConfig {
            enabled: persisted_enabled,
            watch_dir: persisted_dir,
            dir_exists,
            is_running: persisted_enabled && dir_exists && !self.stop_flag.load(Ordering::Relaxed),
            supported_extensions: SUPPORTED_EXTS.iter().map(|s| s.to_string()).collect(),
            last_event_at,
            last_detected_filename,
            last_error,
        }
    }

    pub fn shutdown(&self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        if let Ok(mut guard) = self.handle.lock() {
            if let Some(h) = guard.take() {
                let _ = h.join();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tracker_ignores_baseline_and_detects_new_and_updated_scan_files() {
        let epoch_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_millis())
            .unwrap_or(0);
        let dir = std::env::temp_dir().join(format!(
            "packstudio_scan_watch_test_{}_{}",
            std::process::id(),
            epoch_ms
        ));
        fs::create_dir_all(&dir).unwrap();

        // Pre-existing model file + unsupported file
        fs::write(dir.join("existing.stl"), b"solid existing\nendsolid\n").unwrap();
        fs::write(dir.join("readme.txt"), b"ignore me").unwrap();

        let mut tracker = ScanWatchTracker::new(1);

        // First poll establishes baseline -> no events
        let e0 = tracker.poll_dir(&dir).unwrap();
        assert!(e0.is_empty());

        // Drop a new STL + ignored txt file
        let new_stl = dir.join("pop4_vase.stl");
        fs::write(&new_stl, b"solid vase\nendsolid\n").unwrap();
        fs::write(dir.join("notes.txt"), b"still ignored").unwrap();

        // Tick 1: pending stabilization
        let e1 = tracker.poll_dir(&dir).unwrap();
        assert!(e1.is_empty());

        // Tick 2: stabilized -> emits "created"
        let e2 = tracker.poll_dir(&dir).unwrap();
        assert_eq!(e2.len(), 1);
        assert_eq!(e2[0].1, "pop4_vase.stl");
        assert_eq!(e2[0].2, "stl");
        assert_eq!(e2[0].5, "created");

        // Tick 3: unchanged -> no duplicate event
        let e3 = tracker.poll_dir(&dir).unwrap();
        assert!(e3.is_empty());

        // Overwrite same filename with updated bytes -> should emit "updated"
        fs::write(&new_stl, b"solid vase_v2_larger_content\nendsolid\n").unwrap();
        let e4 = tracker.poll_dir(&dir).unwrap();
        assert!(e4.is_empty());
        let e5 = tracker.poll_dir(&dir).unwrap();
        assert_eq!(e5.len(), 1);
        assert_eq!(e5[0].1, "pop4_vase.stl");
        assert_eq!(e5[0].5, "updated");

        let _ = fs::remove_dir_all(&dir);
    }
}
