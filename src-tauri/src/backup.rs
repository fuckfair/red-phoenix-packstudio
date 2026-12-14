use crate::db::{query_entity_counts_conn, DatabaseState, DbEntityCounts};
use rusqlite::{Connection, OpenFlags};
use serde::{Deserialize, Serialize};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::Duration;

pub const BACKUP_FORMAT_VERSION: u32 = 1;
pub const BACKUP_DIR_PREFIX: &str = "PackStudio_Backup_";
pub const DEFAULT_RETAIN_COUNT: usize = 7;

pub const SETTING_BACKUP_DIR: &str = "backup.dir";
pub const SETTING_AUTO_BACKUP_ENABLED: &str = "backup.auto_enabled";
pub const SETTING_AUTO_BACKUP_RETAIN_COUNT: &str = "backup.retain_count";
pub const SETTING_LAST_AUTO_BACKUP_AT: &str = "backup.last_auto_at";
pub const SETTING_LAST_AUTO_BACKUP_DATE: &str = "backup.last_auto_date";
pub const SETTING_LAST_BACKUP_AT: &str = "backup.last_at";
pub const SETTING_LAST_BACKUP_PATH: &str = "backup.last_path";
pub const SETTING_LAST_BACKUP_ERROR: &str = "backup.last_error";

#[derive(Debug, Clone)]
pub struct BackupPaths {
    pub photos_dir: PathBuf,
    pub trial_photos_dir: PathBuf,
    pub default_backup_dir: PathBuf,
    pub pre_restore_dir: PathBuf,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default, PartialEq, Eq)]
pub struct BackupDataCounts {
    pub tasks: i64,
    pub projects: i64,
    pub materials: i64,
    pub equipment: i64,
    pub trial_fittings: i64,
    pub capture_photos: usize,
    pub trial_photos: usize,
}

impl BackupDataCounts {
    fn from_db_and_photos(
        db: DbEntityCounts,
        capture_photos: usize,
        trial_photos: usize,
    ) -> Self {
        Self {
            tasks: db.tasks,
            projects: db.projects,
            materials: db.materials,
            equipment: db.equipment,
            trial_fittings: db.trial_fittings,
            capture_photos,
            trial_photos,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BackupFileEntry {
    pub rel_path: String,
    pub size_bytes: u64,
    pub sha256: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BackupManifest {
    pub format_version: u32,
    pub app_name: String,
    pub app_version: String,
    pub kind: String, // "manual" | "auto" | "pre_restore"
    pub created_at: String,
    pub timestamp_tag: String,
    pub db_filename: String,
    pub db_size_bytes: u64,
    pub db_sha256: String,
    pub counts: BackupDataCounts,
    pub files: Vec<BackupFileEntry>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BackupConfig {
    pub backup_dir: String,
    pub effective_backup_dir: String,
    pub default_backup_dir: String,
    pub pre_restore_dir: String,
    pub auto_backup_enabled: bool,
    pub retain_count: usize,
    pub last_auto_backup_at: Option<String>,
    pub last_auto_backup_date: Option<String>,
    pub last_backup_at: Option<String>,
    pub last_backup_path: Option<String>,
    pub last_backup_error: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct UpdateBackupConfigInput {
    pub backup_dir: String,
    pub auto_backup_enabled: bool,
    pub retain_count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BackupEntrySummary {
    pub backup_path: String,
    pub folder_name: String,
    pub kind: String,
    pub created_at: String,
    pub app_version: String,
    pub counts: BackupDataCounts,
    pub total_size_bytes: u64,
    pub is_safety_copy: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CreateBackupResult {
    pub entry: BackupEntrySummary,
    pub pruned_auto_backups: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RestorePreview {
    pub backup_path: String,
    pub folder_name: String,
    pub kind: String,
    pub created_at: String,
    pub app_version: String,
    pub backup_counts: BackupDataCounts,
    pub current_counts: BackupDataCounts,
    pub total_size_bytes: u64,
    pub verified: bool,
    pub verification_message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct RestoreResult {
    pub restored_from: String,
    pub safety_backup_path: String,
    pub restored_counts: BackupDataCounts,
    pub rebased_photo_count: usize,
}

/// Pure-Rust FIPS 180-4 SHA-256 digest (zero external crates).
pub fn sha256_bytes(data: &[u8]) -> [u8; 32] {
    const K: [u32; 64] = [
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4,
        0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe,
        0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f,
        0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
        0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc,
        0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
        0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116,
        0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7,
        0xc67178f2,
    ];

    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];

    let bit_len = (data.len() as u64).wrapping_mul(8);
    let mut padded = Vec::with_capacity(((data.len() + 9 + 63) / 64) * 64);
    padded.extend_from_slice(data);
    padded.push(0x80);
    while (padded.len() % 64) != 56 {
        padded.push(0x00);
    }
    padded.extend_from_slice(&bit_len.to_be_bytes());

    let mut w = [0u32; 64];
    for chunk in padded.chunks_exact(64) {
        for (i, word) in w[..16].iter_mut().enumerate() {
            let off = i * 4;
            *word = u32::from_be_bytes([
                chunk[off],
                chunk[off + 1],
                chunk[off + 2],
                chunk[off + 3],
            ]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }

        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let temp1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let temp2 = s0.wrapping_add(maj);

            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(temp1);
            d = c;
            c = b;
            b = a;
            a = temp1.wrapping_add(temp2);
        }

        h[0] = h[0].wrapping_add(a);
        h[1] = h[1].wrapping_add(b);
        h[2] = h[2].wrapping_add(c);
        h[3] = h[3].wrapping_add(d);
        h[4] = h[4].wrapping_add(e);
        h[5] = h[5].wrapping_add(f);
        h[6] = h[6].wrapping_add(g);
        h[7] = h[7].wrapping_add(hh);
    }

    let mut out = [0u8; 32];
    for (i, word) in h.iter().enumerate() {
        out[i * 4..i * 4 + 4].copy_from_slice(&word.to_be_bytes());
    }
    out
}

pub fn sha256_file_hex(path: &Path) -> Result<(String, u64), String> {
    let mut file = fs::File::open(path)
        .map_err(|err| format!("无法打开文件计算校验和 ({}): {err}", path.display()))?;
    let mut buf = Vec::new();
    let size = file
        .read_to_end(&mut buf)
        .map_err(|err| format!("无法读取文件计算校验和 ({}): {err}", path.display()))? as u64;
    let digest = sha256_bytes(&buf);
    let mut hex = String::with_capacity(64);
    for b in digest {
        use std::fmt::Write;
        let _ = write!(&mut hex, "{b:02x}");
    }
    Ok((hex, size))
}

fn count_regular_files_in_dir(dir: &Path) -> usize {
    let Ok(entries) = fs::read_dir(dir) else {
        return 0;
    };
    entries
        .flatten()
        .filter(|e| e.path().is_file())
        .count()
}

pub fn get_backup_config(db: &DatabaseState, paths: &BackupPaths) -> Result<BackupConfig, String> {
    let custom_dir = db
        .get_setting(SETTING_BACKUP_DIR)?
        .unwrap_or_default()
        .trim()
        .to_string();
    let effective = if custom_dir.is_empty() {
        paths.default_backup_dir.display().to_string()
    } else {
        custom_dir.clone()
    };
    let auto_enabled = db
        .get_setting(SETTING_AUTO_BACKUP_ENABLED)?
        .map(|v| v == "true" || v == "1")
        .unwrap_or(true);
    let retain_count = db
        .get_setting(SETTING_AUTO_BACKUP_RETAIN_COUNT)?
        .and_then(|v| v.parse::<usize>().ok())
        .filter(|&n| n >= 1 && n <= 90)
        .unwrap_or(DEFAULT_RETAIN_COUNT);

    let non_empty = |opt: Option<String>| -> Option<String> {
        opt.map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
    };

    Ok(BackupConfig {
        backup_dir: custom_dir,
        effective_backup_dir: effective,
        default_backup_dir: paths.default_backup_dir.display().to_string(),
        pre_restore_dir: paths.pre_restore_dir.display().to_string(),
        auto_backup_enabled: auto_enabled,
        retain_count,
        last_auto_backup_at: non_empty(db.get_setting(SETTING_LAST_AUTO_BACKUP_AT)?),
        last_auto_backup_date: non_empty(db.get_setting(SETTING_LAST_AUTO_BACKUP_DATE)?),
        last_backup_at: non_empty(db.get_setting(SETTING_LAST_BACKUP_AT)?),
        last_backup_path: non_empty(db.get_setting(SETTING_LAST_BACKUP_PATH)?),
        last_backup_error: non_empty(db.get_setting(SETTING_LAST_BACKUP_ERROR)?),
    })
}

pub fn save_backup_config(
    db: &DatabaseState,
    paths: &BackupPaths,
    input: &UpdateBackupConfigInput,
) -> Result<BackupConfig, String> {
    let trimmed_dir = input.backup_dir.trim().to_string();
    let retain = input.retain_count.clamp(1, 90);

    // If user specified a custom path (local or NAS share), verify we can access/create it.
    if !trimmed_dir.is_empty() {
        let target = PathBuf::from(&trimmed_dir);
        fs::create_dir_all(&target).map_err(|err| {
            format!(
                "无法访问或创建备份目录（请检查本地或 NAS 共享目录权限/连接）({trimmed_dir}): {err}"
            )
        })?;
    }

    db.set_setting(SETTING_BACKUP_DIR, &trimmed_dir)?;
    db.set_setting(
        SETTING_AUTO_BACKUP_ENABLED,
        if input.auto_backup_enabled {
            "true"
        } else {
            "false"
        },
    )?;
    db.set_setting(SETTING_AUTO_BACKUP_RETAIN_COUNT, &retain.to_string())?;
    db.set_setting(SETTING_LAST_BACKUP_ERROR, "")?;

    get_backup_config(db, paths)
}

fn copy_managed_photos_dir(
    src_dir: &Path,
    dst_dir: &Path,
    rel_prefix: &str,
    entries: &mut Vec<BackupFileEntry>,
) -> Result<usize, String> {
    fs::create_dir_all(dst_dir)
        .map_err(|err| format!("创建备份照片目录失败 ({}): {err}", dst_dir.display()))?;
    if !src_dir.is_dir() {
        return Ok(0);
    }

    let mut copied = 0usize;
    let read_dir = fs::read_dir(src_dir)
        .map_err(|err| format!("读取照片目录失败 ({}): {err}", src_dir.display()))?;
    let mut file_paths: Vec<PathBuf> = read_dir
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_file())
        .collect();
    file_paths.sort();

    for src_file in file_paths {
        let Some(fname) = src_file.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        let dst_file = dst_dir.join(fname);
        fs::copy(&src_file, &dst_file).map_err(|err| {
            format!(
                "复制照片到备份目录失败 ({} -> {}): {err}",
                src_file.display(),
                dst_file.display()
            )
        })?;
        let (sha256, size_bytes) = sha256_file_hex(&dst_file)?;
        entries.push(BackupFileEntry {
            rel_path: format!("{rel_prefix}/{fname}"),
            size_bytes,
            sha256,
        });
        copied += 1;
    }
    Ok(copied)
}

fn verify_sqlite_file_integrity(db_file: &Path) -> Result<DbEntityCounts, String> {
    let conn = Connection::open_with_flags(db_file, OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(|err| format!("备份数据库无法打开 ({}): {err}", db_file.display()))?;
    let integrity: String = conn
        .query_row("PRAGMA integrity_check", [], |row| row.get(0))
        .map_err(|err| format!("执行备份数据库完整性校验失败：{err}"))?;
    if integrity.trim().to_lowercase() != "ok" {
        return Err(format!("备份数据库完整性校验未通过：{integrity}"));
    }
    query_entity_counts_conn(&conn)
}

fn unique_backup_folder_name(root: &Path, tag: &str, kind: &str) -> String {
    let base = format!("{BACKUP_DIR_PREFIX}{tag}_{kind}");
    if !root.join(&base).exists() {
        return base;
    }
    for seq in 1..1000 {
        let candidate = format!("{BACKUP_DIR_PREFIX}{tag}_{seq:02}_{kind}");
        if !root.join(&candidate).exists() {
            return candidate;
        }
    }
    format!("{BACKUP_DIR_PREFIX}{tag}_extra_{kind}")
}

/// Prunes old `*_auto` backups in `backup_root`, retaining only the newest `retain_count`.
/// Never deletes `*_manual` or non-PackStudio directories.
pub fn prune_old_auto_backups(
    backup_root: &Path,
    retain_count: usize,
) -> Result<Vec<String>, String> {
    let keep = retain_count.max(1);
    if !backup_root.is_dir() {
        return Ok(Vec::new());
    }

    let mut auto_dirs: Vec<(String, PathBuf)> = Vec::new();
    let entries = fs::read_dir(backup_root)
        .map_err(|err| format!("读取备份目录失败 ({}): {err}", backup_root.display()))?;

    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if name.starts_with(BACKUP_DIR_PREFIX)
            && name.ends_with("_auto")
            && path.join("backup_manifest.json").is_file()
        {
            auto_dirs.push((name.to_string(), path));
        }
    }

    // Folder names encode YYYYMMDD_HHMMSS lexicographically; sort newest first.
    auto_dirs.sort_by(|a, b| b.0.cmp(&a.0));

    let mut pruned = Vec::new();
    if auto_dirs.len() > keep {
        for (name, path) in auto_dirs.into_iter().skip(keep) {
            if fs::remove_dir_all(&path).is_ok() {
                pruned.push(name);
            }
        }
    }
    Ok(pruned)
}

pub fn create_backup(
    db: &DatabaseState,
    paths: &BackupPaths,
    target_root_override: Option<&Path>,
    kind: &str,
    app_version: &str,
) -> Result<CreateBackupResult, String> {
    let config = get_backup_config(db, paths)?;
    let target_root = match target_root_override {
        Some(p) => p.to_path_buf(),
        None if kind == "pre_restore" => paths.pre_restore_dir.clone(),
        None => PathBuf::from(&config.effective_backup_dir),
    };

    fs::create_dir_all(&target_root).map_err(|err| {
        format!(
            "无法创建或访问备份目录 ({}): {err}",
            target_root.display()
        )
    })?;

    let (timestamp_tag, created_at, local_date) = db.local_timestamp_parts()?;
    let final_name = unique_backup_folder_name(&target_root, &timestamp_tag, kind);
    let final_dir = target_root.join(&final_name);
    let staging_dir = target_root.join(format!(".tmp_{final_name}"));

    if staging_dir.exists() {
        let _ = fs::remove_dir_all(&staging_dir);
    }
    fs::create_dir_all(&staging_dir)
        .map_err(|err| format!("创建临时备份目录失败 ({}): {err}", staging_dir.display()))?;

    let build_res: Result<(BackupManifest, u64), String> = (|| {
        // 1. Create consistent SQLite snapshot via VACUUM INTO
        let snapshot_db = staging_dir.join("packstudio.db");
        db.vacuum_into_snapshot(&snapshot_db)?;

        // 2. Verify snapshot integrity and count entities directly from snapshot
        let db_counts = verify_sqlite_file_integrity(&snapshot_db)?;
        let (db_sha256, db_size_bytes) = sha256_file_hex(&snapshot_db)?;

        // 3. Copy managed photo directories and hash every photo
        let mut files: Vec<BackupFileEntry> = Vec::new();
        let capture_photo_count = copy_managed_photos_dir(
            &paths.photos_dir,
            &staging_dir.join("capture_photos"),
            "capture_photos",
            &mut files,
        )?;
        let trial_photo_count = copy_managed_photos_dir(
            &paths.trial_photos_dir,
            &staging_dir.join("trial_photos"),
            "trial_photos",
            &mut files,
        )?;

        let total_size_bytes =
            db_size_bytes + files.iter().map(|f| f.size_bytes).sum::<u64>();

        let manifest = BackupManifest {
            format_version: BACKUP_FORMAT_VERSION,
            app_name: "PackStudio".to_string(),
            app_version: app_version.to_string(),
            kind: kind.to_string(),
            created_at: created_at.clone(),
            timestamp_tag: timestamp_tag.clone(),
            db_filename: "packstudio.db".to_string(),
            db_size_bytes,
            db_sha256,
            counts: BackupDataCounts::from_db_and_photos(
                db_counts,
                capture_photo_count,
                trial_photo_count,
            ),
            files,
        };

        let manifest_json = serde_json::to_string_pretty(&manifest)
            .map_err(|err| format!("序列化备份清单失败：{err}"))?;
        fs::write(staging_dir.join("backup_manifest.json"), manifest_json)
            .map_err(|err| format!("写入备份清单失败：{err}"))?;

        Ok((manifest, total_size_bytes))
    })();

    let (manifest, total_size_bytes) = match build_res {
        Ok(v) => v,
        Err(err) => {
            let _ = fs::remove_dir_all(&staging_dir);
            if kind != "pre_restore" {
                let _ = db.set_setting(SETTING_LAST_BACKUP_ERROR, &err);
            }
            return Err(err);
        }
    };

    // Atomically publish completed backup directory
    if let Err(err) = fs::rename(&staging_dir, &final_dir) {
        let _ = fs::remove_dir_all(&staging_dir);
        let msg = format!(
            "完成备份目录提交失败 ({} -> {}): {err}",
            staging_dir.display(),
            final_dir.display()
        );
        if kind != "pre_restore" {
            let _ = db.set_setting(SETTING_LAST_BACKUP_ERROR, &msg);
        }
        return Err(msg);
    }

    let pruned_auto_backups = if kind == "auto" {
        prune_old_auto_backups(&target_root, config.retain_count)?
    } else {
        Vec::new()
    };

    if kind != "pre_restore" {
        let _ = db.set_setting(SETTING_LAST_BACKUP_AT, &created_at);
        let _ = db.set_setting(SETTING_LAST_BACKUP_PATH, &final_dir.display().to_string());
        let _ = db.set_setting(SETTING_LAST_BACKUP_ERROR, "");
        if kind == "auto" {
            let _ = db.set_setting(SETTING_LAST_AUTO_BACKUP_AT, &created_at);
            let _ = db.set_setting(SETTING_LAST_AUTO_BACKUP_DATE, &local_date);
        }
    }

    Ok(CreateBackupResult {
        entry: BackupEntrySummary {
            backup_path: final_dir.display().to_string(),
            folder_name: final_name,
            kind: manifest.kind,
            created_at: manifest.created_at,
            app_version: manifest.app_version,
            counts: manifest.counts,
            total_size_bytes,
            is_safety_copy: kind == "pre_restore",
        },
        pruned_auto_backups,
    })
}

fn read_manifest_from_dir(backup_dir: &Path) -> Result<BackupManifest, String> {
    let manifest_path = backup_dir.join("backup_manifest.json");
    if !manifest_path.is_file() {
        return Err(format!(
            "所选目录不是有效的 PackStudio 备份目录（缺少 backup_manifest.json）：{}",
            backup_dir.display()
        ));
    }
    let raw = fs::read_to_string(&manifest_path)
        .map_err(|err| format!("读取备份清单失败 ({}): {err}", manifest_path.display()))?;
    serde_json::from_str::<BackupManifest>(&raw)
        .map_err(|err| format!("备份清单格式损坏 ({}): {err}", manifest_path.display()))
}

fn scan_backups_in_root(root: &Path, is_safety_copy: bool, out: &mut Vec<BackupEntrySummary>) {
    let Ok(entries) = fs::read_dir(root) else {
        return;
    };
    for entry in entries.flatten() {
        let path = entry.path();
        if !path.is_dir() {
            continue;
        }
        let Some(name) = path.file_name().and_then(|n| n.to_str()) else {
            continue;
        };
        if name.starts_with(".tmp_") {
            continue;
        }
        let Ok(manifest) = read_manifest_from_dir(&path) else {
            continue;
        };
        let total_size_bytes =
            manifest.db_size_bytes + manifest.files.iter().map(|f| f.size_bytes).sum::<u64>();
        out.push(BackupEntrySummary {
            backup_path: path.display().to_string(),
            folder_name: name.to_string(),
            kind: manifest.kind,
            created_at: manifest.created_at,
            app_version: manifest.app_version,
            counts: manifest.counts,
            total_size_bytes,
            is_safety_copy,
        });
    }
}

pub fn list_backups(
    db: &DatabaseState,
    paths: &BackupPaths,
) -> Result<Vec<BackupEntrySummary>, String> {
    let config = get_backup_config(db, paths)?;
    let primary_root = PathBuf::from(&config.effective_backup_dir);
    let mut out = Vec::new();
    scan_backups_in_root(&primary_root, false, &mut out);

    if paths.pre_restore_dir != primary_root {
        scan_backups_in_root(&paths.pre_restore_dir, true, &mut out);
    }

    out.sort_by(|a, b| {
        b.created_at
            .cmp(&a.created_at)
            .then_with(|| b.folder_name.cmp(&a.folder_name))
    });
    Ok(out)
}

fn validate_safe_rel_path(rel_path: &str) -> Result<PathBuf, String> {
    let p = Path::new(rel_path);
    if p.is_absolute() {
        return Err(format!("备份清单包含非法绝对路径：{rel_path}"));
    }
    for comp in p.components() {
        match comp {
            std::path::Component::ParentDir
            | std::path::Component::RootDir
            | std::path::Component::Prefix(_) => {
                return Err(format!("备份清单包含非法越界路径：{rel_path}"));
            }
            _ => {}
        }
    }
    Ok(p.to_path_buf())
}

fn verify_backup_contents(backup_dir: &Path) -> Result<(BackupManifest, u64), String> {
    let manifest = read_manifest_from_dir(backup_dir)?;
    let db_file = backup_dir.join(&manifest.db_filename);
    if !db_file.is_file() {
        return Err(format!(
            "备份目录缺少 SQLite 数据库文件：{}",
            db_file.display()
        ));
    }

    let (actual_db_sha, actual_db_size) = sha256_file_hex(&db_file)?;
    if actual_db_sha != manifest.db_sha256 {
        return Err("备份数据库文件 SHA-256 校验不匹配，备份可能已损坏或被篡改。".to_string());
    }

    verify_sqlite_file_integrity(&db_file)?;

    let mut total_size = actual_db_size;
    for entry in &manifest.files {
        let rel = validate_safe_rel_path(&entry.rel_path)?;
        let full = backup_dir.join(rel);
        if !full.is_file() {
            return Err(format!("备份目录缺少照片文件：{}", entry.rel_path));
        }
        let (sha, size) = sha256_file_hex(&full)?;
        if sha != entry.sha256 {
            return Err(format!(
                "备份照片文件 SHA-256 校验不匹配（文件已损坏）：{}",
                entry.rel_path
            ));
        }
        total_size += size;
    }

    Ok((manifest, total_size))
}

pub fn inspect_backup(
    db: &DatabaseState,
    paths: &BackupPaths,
    backup_dir: &Path,
) -> Result<RestorePreview, String> {
    let current_db_counts = db.entity_counts()?;
    let current_counts = BackupDataCounts::from_db_and_photos(
        current_db_counts,
        count_regular_files_in_dir(&paths.photos_dir),
        count_regular_files_in_dir(&paths.trial_photos_dir),
    );

    let folder_name = backup_dir
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("backup")
        .to_string();

    match verify_backup_contents(backup_dir) {
        Ok((manifest, total_size_bytes)) => {
            let cap_photos = manifest.counts.capture_photos;
            let tr_photos = manifest.counts.trial_photos;
            Ok(RestorePreview {
                backup_path: backup_dir.display().to_string(),
                folder_name,
                kind: manifest.kind,
                created_at: manifest.created_at,
                app_version: manifest.app_version,
                backup_counts: manifest.counts,
                current_counts,
                total_size_bytes,
                verified: true,
                verification_message: format!(
                    "SHA-256 与 SQLite 完整性校验全部通过（含 {cap_photos} 张原图/校正图、{tr_photos} 张试装图）。"
                ),
            })
        }
        Err(err) => {
            // Try reading manifest metadata even if checksum failed so user gets clear diagnostics
            if let Ok(manifest) = read_manifest_from_dir(backup_dir) {
                let total_size_bytes = manifest.db_size_bytes
                    + manifest.files.iter().map(|f| f.size_bytes).sum::<u64>();
                Ok(RestorePreview {
                    backup_path: backup_dir.display().to_string(),
                    folder_name,
                    kind: manifest.kind,
                    created_at: manifest.created_at,
                    app_version: manifest.app_version,
                    backup_counts: manifest.counts,
                    current_counts,
                    total_size_bytes,
                    verified: false,
                    verification_message: err,
                })
            } else {
                Err(err)
            }
        }
    }
}

fn replace_photo_directory_from_backup(
    backup_photo_dir: &Path,
    target_photo_dir: &Path,
) -> Result<usize, String> {
    let parent = target_photo_dir
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    fs::create_dir_all(parent)
        .map_err(|err| format!("无法创建照片上级目录 ({}): {err}", parent.display()))?;

    let dir_name = target_photo_dir
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("photos");
    let staging = parent.join(format!(".restore_staging_{dir_name}"));
    let rollback = parent.join(format!(".restore_rollback_{dir_name}"));

    if staging.exists() {
        let _ = fs::remove_dir_all(&staging);
    }
    if rollback.exists() {
        let _ = fs::remove_dir_all(&rollback);
    }

    fs::create_dir_all(&staging)
        .map_err(|err| format!("创建照片恢复暂存目录失败： {err}"))?;

    let mut restored_count = 0usize;
    if backup_photo_dir.is_dir() {
        let entries = fs::read_dir(backup_photo_dir).map_err(|err| {
            format!(
                "读取备份照片目录失败 ({}): {err}",
                backup_photo_dir.display()
            )
        })?;
        for entry in entries.flatten() {
            let src = entry.path();
            if !src.is_file() {
                continue;
            }
            if let Some(fname) = src.file_name() {
                fs::copy(&src, staging.join(fname))
                    .map_err(|err| format!("复制恢复照片失败 ({}): {err}", src.display()))?;
                restored_count += 1;
            }
        }
    }

    let had_existing = target_photo_dir.exists();
    if had_existing {
        fs::rename(target_photo_dir, &rollback)
            .map_err(|err| format!("备份现有照片目录以便切换失败：{err}"))?;
    }

    if let Err(err) = fs::rename(&staging, target_photo_dir) {
        if had_existing {
            let _ = fs::rename(&rollback, target_photo_dir);
        }
        let _ = fs::remove_dir_all(&staging);
        return Err(format!("切换恢复后的照片目录失败：{err}"));
    }

    if rollback.exists() {
        let _ = fs::remove_dir_all(&rollback);
    }
    Ok(restored_count)
}

/// Restores SQLite database and managed photos from a verified backup folder.
///
/// Safety guarantees:
/// 1. Refuses to run unless `confirmed == true`.
/// 2. Fully verifies SHA-256 checksums and SQLite `PRAGMA integrity_check` before modifying live data.
/// 3. Automatically creates a complete `pre_restore` safety copy of current live data before overwriting.
/// 4. Closes SQLite handles before replacing the `.db` file (Windows compatibility) and rebases managed photo paths.
pub fn restore_backup(
    db: &DatabaseState,
    paths: &BackupPaths,
    backup_dir: &Path,
    confirmed: bool,
    app_version: &str,
) -> Result<RestoreResult, String> {
    if !confirmed {
        return Err(
            "安全保护：恢复操作必须经过用户显式二次确认（confirmed=true），已阻止覆盖现有数据。"
                .to_string(),
        );
    }

    // 1. Verify target backup integrity completely before touching live data
    let (manifest, _total_size) = verify_backup_contents(backup_dir)?;

    // Capture machine-local backup settings so restoring an older DB keeps this machine's NAS/auto-backup settings
    let mut preserved_settings: Vec<(String, String)> = Vec::new();
    for key in [
        SETTING_BACKUP_DIR,
        SETTING_AUTO_BACKUP_ENABLED,
        SETTING_AUTO_BACKUP_RETAIN_COUNT,
    ] {
        if let Some(val) = db.get_setting(key)? {
            preserved_settings.push((key.to_string(), val));
        }
    }

    // 2. Automatically save a full safety copy of current live data BEFORE overwriting anything
    let safety = create_backup(db, paths, Some(&paths.pre_restore_dir), "pre_restore", app_version)
        .map_err(|err| format!("恢复前自动备份当前数据失败，已中止恢复（现有数据未被修改）：{err}"))?;
    let safety_backup_path = safety.entry.backup_path;

    // 3. Replace managed photo directories first
    let restored_capture_photos = replace_photo_directory_from_backup(
        &backup_dir.join("capture_photos"),
        &paths.photos_dir,
    )?;
    let restored_trial_photos = replace_photo_directory_from_backup(
        &backup_dir.join("trial_photos"),
        &paths.trial_photos_dir,
    )?;

    // 4. Replace SQLite database file, re-open, migrate, and rebase photo paths
    let backup_db_file = backup_dir.join(&manifest.db_filename);
    let (restored_db_counts, rebased_photo_count) = db.replace_database_with_restored(
        &backup_db_file,
        &paths.photos_dir,
        &paths.trial_photos_dir,
        &preserved_settings,
    )?;

    Ok(RestoreResult {
        restored_from: backup_dir.display().to_string(),
        safety_backup_path,
        restored_counts: BackupDataCounts::from_db_and_photos(
            restored_db_counts,
            restored_capture_photos,
            restored_trial_photos,
        ),
        rebased_photo_count,
    })
}

/// Evaluates whether today's daily automatic backup is due and executes it if needed.
pub fn run_auto_backup_if_due(
    db: &DatabaseState,
    paths: &BackupPaths,
    app_version: &str,
) -> Result<Option<CreateBackupResult>, String> {
    let config = get_backup_config(db, paths)?;
    if !config.auto_backup_enabled {
        return Ok(None);
    }

    let (_tag, _iso, today_date) = db.local_timestamp_parts()?;
    if config.last_auto_backup_date.as_deref() == Some(today_date.as_str()) {
        return Ok(None);
    }

    let res = create_backup(db, paths, None, "auto", app_version)?;
    Ok(Some(res))
}

pub struct BackupScheduler {
    stop_flag: Arc<AtomicBool>,
    handle: Mutex<Option<JoinHandle<()>>>,
}

impl BackupScheduler {
    pub fn start(db: DatabaseState, paths: BackupPaths, app_version: String) -> Self {
        let stop_flag = Arc::new(AtomicBool::new(false));
        let stop_clone = Arc::clone(&stop_flag);

        let handle = thread::Builder::new()
            .name("packstudio-auto-backup".to_string())
            .spawn(move || {
                // Short initial delay so app startup UI renders immediately
                for _ in 0..10 {
                    if stop_clone.load(Ordering::Relaxed) {
                        return;
                    }
                    thread::sleep(Duration::from_secs(1));
                }

                loop {
                    if stop_clone.load(Ordering::Relaxed) {
                        break;
                    }
                    let _ = run_auto_backup_if_due(&db, &paths, &app_version);

                    // Check every 60 seconds (in 1-second sleep slices for prompt app exit)
                    for _ in 0..60 {
                        if stop_clone.load(Ordering::Relaxed) {
                            return;
                        }
                        thread::sleep(Duration::from_secs(1));
                    }
                }
            })
            .ok();

        Self {
            stop_flag,
            handle: Mutex::new(handle),
        }
    }

    pub fn shutdown(&self) {
        self.stop_flag.store(true, Ordering::Relaxed);
        if let Ok(mut guard) = self.handle.lock() {
            if let Some(handle) = guard.take() {
                let _ = handle.join();
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::db::{EquipmentInput, MaterialInput, SaveCaptureProjectInput};
    use crate::tasks_db::{TaskInput, TrialFittingInput};
    use std::time::{SystemTime, UNIX_EPOCH};

    fn make_temp_root(label: &str) -> PathBuf {
        let ns = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_nanos())
            .unwrap_or(0);
        let dir = std::env::temp_dir().join(format!(
            "packstudio_backup_test_{label}_{}_{ns}",
            std::process::id()
        ));
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn sha256_matches_fips_test_vectors() {
        let hex = |bytes: &[u8]| -> String {
            sha256_bytes(bytes)
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect()
        };
        assert_eq!(
            hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn backup_delete_and_restore_recovers_full_db_photos_and_keeps_safety_copy() {
        let root = make_temp_root("roundtrip");
        let db_path = root.join("data").join("packstudio.db");
        let paths = BackupPaths {
            photos_dir: root.join("data").join("capture_photos"),
            trial_photos_dir: root.join("data").join("trial_photos"),
            default_backup_dir: root.join("backups"),
            pre_restore_dir: root.join("data").join("pre_restore_backups"),
        };
        fs::create_dir_all(&paths.photos_dir).unwrap();
        fs::create_dir_all(&paths.trial_photos_dir).unwrap();

        let db = DatabaseState::open_and_migrate(db_path.clone()).expect("open db");

        // Configure custom backup folder (simulating NAS path)
        let nas_dir = root.join("nas_share").join("packstudio_backups");
        let cfg = save_backup_config(
            &db,
            &paths,
            &UpdateBackupConfigInput {
                backup_dir: nas_dir.display().to_string(),
                auto_backup_enabled: true,
                retain_count: 7,
            },
        )
        .expect("save backup config");
        assert_eq!(cfg.effective_backup_dir, nas_dir.display().to_string());

        // Populate rich domain data + photos
        let mat = db
            .create_material(&MaterialInput {
                name: "馆藏防震EVA-40".to_string(),
                material_type: "cushion".to_string(),
                grade: "EVA-40".to_string(),
                supplier: "文保材料厂".to_string(),
                density_kg_m3: Some(40.0),
                thickness_specs_mm: vec![10.0, 20.0, 30.0],
                ph_value: Some(7.0),
                test_report_no: "RPT-2026-01".to_string(),
                test_report_valid_until: "2028-12-31".to_string(),
                status: "active".to_string(),
                unit_price_cny_m2: Some(48.0),
            })
            .unwrap();
        let eq = db
            .create_equipment(&EquipmentInput {
                name: "车间振动刀-A".to_string(),
                equipment_type: "oscillating_knife".to_string(),
                model: "VK-2516".to_string(),
                bed_length_mm: 2500.0,
                bed_width_mm: 1600.0,
                max_thickness_mm: 60.0,
                kerf_mm: 0.2,
                output_format: "dxf".to_string(),
                status: "active".to_string(),
            })
            .unwrap();
        let detail = db
            .create_task(&TaskInput {
                artifact_name: "宋官窑青釉弦纹瓶".to_string(),
                task_code: "RP-2026-101".to_string(),
                artifact_type: "陶瓷器".to_string(),
                length_mm: Some(120.0),
                width_mm: Some(120.0),
                height_mm: Some(210.0),
                weight_g: Some(980.0),
                packaging_level: "grade_1".to_string(),
                status: "designing".to_string(),
                assignee: "李工".to_string(),
                notes: "器耳突出需重点防撞".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: Some(mat.id),
                equipment_id: Some(eq.id),
            })
            .unwrap();

        let orig_photo = paths.photos_dir.join("project_1_orig.png");
        let orig_bytes = b"FAKE_PNG_ORIGINAL_ARTIFACT_PHOTO_DATA_0123456789".to_vec();
        fs::write(&orig_photo, &orig_bytes).unwrap();
        db.update_capture_project_photo(
            detail.project.id,
            &orig_photo.display().to_string(),
            "vase.png",
            800,
            600,
            135,
        )
        .unwrap();

        db.save_capture_project(&SaveCaptureProjectInput {
            id: detail.project.id,
            name: "RP-2026-101 宋官窑青釉弦纹瓶".to_string(),
            calibration_p1_x_px: Some(50.0),
            calibration_p1_y_px: Some(50.0),
            calibration_p2_x_px: Some(250.0),
            calibration_p2_y_px: Some(50.0),
            calibration_length_mm: Some(100.0),
            px_per_mm: Some(2.0),
            threshold_value: 135,
            foreground_mode: "dark".to_string(),
            offset_mm: 6.5,
            tolerance_mm: 0.4,
            contour_result_json: Some("{\"unit\":\"mm\",\"offset_mm\":6.5}".to_string()),
            manual_control_points_json: Some("[[10,10],[100,10],[100,80],[10,80]]".to_string()),
            show_base_contour: true,
            show_offset_contour: true,
            show_bbox: false,
            edit_nodes_mode: true,
            calibration_mode: "manual".to_string(),
            board_preset: "A4".to_string(),
            marker_center_dx_mm: 240.0,
            marker_center_dy_mm: 150.0,
            calibration_params_json: None,
            layer_design_json: Some("{\"artifact_height_mm\":210}".to_string()),
            nesting_design_json: Some("{\"sheet_length_mm\":1200}".to_string()),
            three_view_json: None,
        })
        .unwrap();

        let trial = db
            .create_trial_fitting(&TrialFittingInput {
                task_id: detail.task.id,
                fit_rating: "slightly_tight".to_string(),
                gap_adjustment_mm: 1.0,
                notes: "颈部略紧".to_string(),
                operator: "李工".to_string(),
            })
            .unwrap();
        let trial_photo = paths.trial_photos_dir.join("trial_1.jpg");
        let trial_bytes = b"FAKE_JPG_TRIAL_FITTING_PHOTO_9876543210".to_vec();
        fs::write(&trial_photo, &trial_bytes).unwrap();
        db.update_trial_fitting_photo(trial.id, &trial_photo.display().to_string(), "trial_1.jpg")
            .unwrap();

        // 1. Create manual backup
        let created_backup = create_backup(&db, &paths, None, "manual", "0.1.0").expect("backup");
        let backup_dir = PathBuf::from(&created_backup.entry.backup_path);
        assert!(backup_dir.starts_with(&nas_dir));
        assert_eq!(created_backup.entry.counts.tasks, 1);
        assert_eq!(created_backup.entry.counts.capture_photos, 1);
        assert_eq!(created_backup.entry.counts.trial_photos, 1);

        // 2. Wipe live tasks & photos (and add one sentinel task that must be preserved in safety copy!)
        db.delete_task(detail.task.id).unwrap();
        fs::remove_file(&orig_photo).unwrap();
        fs::remove_file(&trial_photo).unwrap();
        let sentinel = db
            .create_task(&TaskInput {
                artifact_name: "恢复前现有未备份临时任务".to_string(),
                task_code: "TEMP-999".to_string(),
                artifact_type: "杂项".to_string(),
                length_mm: Some(50.0),
                width_mm: Some(50.0),
                height_mm: Some(50.0),
                weight_g: None,
                packaging_level: "grade_3".to_string(),
                status: "draft".to_string(),
                assignee: "".to_string(),
                notes: "".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: None,
                equipment_id: None,
            })
            .unwrap();
        assert_eq!(db.list_tasks().unwrap().len(), 1);
        assert_eq!(db.list_tasks().unwrap()[0].task_code, "TEMP-999");

        // 3. Inspect backup returns verified preview with current vs backup counts
        let preview = inspect_backup(&db, &paths, &backup_dir).expect("inspect backup");
        assert!(preview.verified);
        assert_eq!(preview.backup_counts.tasks, 1);
        assert_eq!(preview.backup_counts.capture_photos, 1);
        assert_eq!(preview.current_counts.tasks, 1);
        assert_eq!(preview.current_counts.capture_photos, 0);

        // 4. Unconfirmed restore MUST be rejected without overwriting current data
        let unconfirmed = restore_backup(&db, &paths, &backup_dir, false, "0.1.0");
        assert!(unconfirmed.is_err());
        assert_eq!(db.list_tasks().unwrap()[0].id, sentinel.task.id);

        // 5. Confirmed restore succeeds, restores DB + photos, AND creates pre-restore safety copy!
        let restored = restore_backup(&db, &paths, &backup_dir, true, "0.1.0").expect("restore");
        assert_eq!(restored.restored_counts.tasks, 1);
        assert_eq!(restored.restored_counts.capture_photos, 1);
        assert_eq!(restored.restored_counts.trial_photos, 1);

        let tasks_after = db.list_tasks().unwrap();
        assert_eq!(tasks_after.len(), 1);
        assert_eq!(tasks_after[0].task_code, "RP-2026-101");
        assert_eq!(tasks_after[0].artifact_name, "宋官窑青釉弦纹瓶");

        let restored_detail = db.get_task_detail(tasks_after[0].id).unwrap();
        assert!((restored_detail.project.offset_mm - 6.5).abs() < 1e-6);
        assert_eq!(fs::read(&orig_photo).unwrap(), orig_bytes);
        assert_eq!(fs::read(&trial_photo).unwrap(), trial_bytes);
        assert_eq!(restored_detail.trial_fittings.len(), 1);

        // Verify pre-restore safety copy actually contains the overwritten sentinel task TEMP-999!
        let safety_dir = PathBuf::from(&restored.safety_backup_path);
        assert!(safety_dir.is_dir());
        let safety_conn =
            Connection::open_with_flags(safety_dir.join("packstudio.db"), OpenFlags::SQLITE_OPEN_READ_ONLY)
                .unwrap();
        let saved_code: String = safety_conn
            .query_row("SELECT task_code FROM packaging_tasks LIMIT 1", [], |r| r.get(0))
            .unwrap();
        assert_eq!(saved_code, "TEMP-999");

        // Verify machine backup settings were preserved across restore
        let cfg_after = get_backup_config(&db, &paths).unwrap();
        assert_eq!(cfg_after.effective_backup_dir, nas_dir.display().to_string());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn restore_rebases_photo_paths_across_machines_and_rejects_corrupted_backup() {
        let root_a = make_temp_root("machine_a");
        let root_b = make_temp_root("machine_b");

        let paths_a = BackupPaths {
            photos_dir: root_a.join("capture_photos"),
            trial_photos_dir: root_a.join("trial_photos"),
            default_backup_dir: root_a.join("backups"),
            pre_restore_dir: root_a.join("pre_restore"),
        };
        fs::create_dir_all(&paths_a.photos_dir).unwrap();
        fs::create_dir_all(&paths_a.trial_photos_dir).unwrap();
        let db_a = DatabaseState::open_and_migrate(root_a.join("packstudio.db")).unwrap();

        let task = db_a
            .create_task(&TaskInput {
                artifact_name: "跨机器迁移测试".to_string(),
                task_code: "MIG-001".to_string(),
                artifact_type: "玉器".to_string(),
                length_mm: Some(60.0),
                width_mm: Some(40.0),
                height_mm: Some(20.0),
                weight_g: None,
                packaging_level: "grade_2".to_string(),
                status: "draft".to_string(),
                assignee: "".to_string(),
                notes: "".to_string(),
                orientation_notes: String::new(),
                orientation_decided_by: String::new(),
                material_id: None,
                equipment_id: None,
            })
            .unwrap();
        let photo_a = paths_a.photos_dir.join("migrated_photo.png");
        fs::write(&photo_a, b"MIGRATED_IMAGE_BYTES").unwrap();
        db_a.update_capture_project_photo(
            task.project.id,
            &photo_a.display().to_string(),
            "migrated_photo.png",
            200,
            200,
            120,
        )
        .unwrap();

        let backup = create_backup(&db_a, &paths_a, None, "manual", "0.1.0").unwrap();
        let backup_dir = PathBuf::from(&backup.entry.backup_path);

        // Restore onto completely different machine directory root_b
        let paths_b = BackupPaths {
            photos_dir: root_b.join("capture_photos"),
            trial_photos_dir: root_b.join("trial_photos"),
            default_backup_dir: root_b.join("backups"),
            pre_restore_dir: root_b.join("pre_restore"),
        };
        fs::create_dir_all(&paths_b.photos_dir).unwrap();
        fs::create_dir_all(&paths_b.trial_photos_dir).unwrap();
        let db_b = DatabaseState::open_and_migrate(root_b.join("packstudio.db")).unwrap();

        let res = restore_backup(&db_b, &paths_b, &backup_dir, true, "0.1.0").unwrap();
        assert_eq!(res.rebased_photo_count, 1);

        let restored_tasks = db_b.list_tasks().unwrap();
        let restored_detail = db_b.get_task_detail(restored_tasks[0].id).unwrap();
        let expected_b_path = paths_b.photos_dir.join("migrated_photo.png");
        assert_eq!(
            restored_detail.project.photo_path.as_deref(),
            Some(expected_b_path.display().to_string().as_str())
        );
        assert_eq!(fs::read(&expected_b_path).unwrap(), b"MIGRATED_IMAGE_BYTES");

        // Now corrupt one photo byte in backup and verify restore rejects it cleanly
        fs::write(
            backup_dir.join("capture_photos").join("migrated_photo.png"),
            b"CORRUPTED_BYTES",
        )
        .unwrap();
        let preview_bad = inspect_backup(&db_b, &paths_b, &backup_dir).unwrap();
        assert!(!preview_bad.verified);
        assert!(restore_backup(&db_b, &paths_b, &backup_dir, true, "0.1.0").is_err());

        let _ = fs::remove_dir_all(&root_a);
        let _ = fs::remove_dir_all(&root_b);
    }

    #[test]
    fn auto_backup_retains_latest_7_and_never_deletes_manual_backups() {
        let root = make_temp_root("retention");
        let backup_root = root.join("backups");
        fs::create_dir_all(&backup_root).unwrap();

        // Create 10 synthetic auto backups + 2 manual backups
        for day in 1..=10 {
            let d = backup_root.join(format!("{BACKUP_DIR_PREFIX}202612{day:02}_090000_auto"));
            fs::create_dir_all(&d).unwrap();
            fs::write(d.join("backup_manifest.json"), "{}").unwrap();
        }
        for m in 1..=2 {
            let d = backup_root.join(format!("{BACKUP_DIR_PREFIX}202611{m:02}_120000_manual"));
            fs::create_dir_all(&d).unwrap();
            fs::write(d.join("backup_manifest.json"), "{}").unwrap();
        }

        let pruned = prune_old_auto_backups(&backup_root, 7).unwrap();
        assert_eq!(pruned.len(), 3);
        assert!(pruned.contains(&format!("{BACKUP_DIR_PREFIX}20261201_090000_auto")));
        assert!(pruned.contains(&format!("{BACKUP_DIR_PREFIX}20261202_090000_auto")));
        assert!(pruned.contains(&format!("{BACKUP_DIR_PREFIX}20261203_090000_auto")));

        // Verify newest 7 auto backups remain
        for day in 4..=10 {
            assert!(backup_root
                .join(format!("{BACKUP_DIR_PREFIX}202612{day:02}_090000_auto"))
                .is_dir());
        }
        // Verify both manual backups remain untouched
        for m in 1..=2 {
            assert!(backup_root
                .join(format!("{BACKUP_DIR_PREFIX}202611{m:02}_120000_manual"))
                .is_dir());
        }

        let _ = fs::remove_dir_all(&root);
    }
}
