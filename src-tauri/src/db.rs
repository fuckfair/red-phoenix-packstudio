use rusqlite::{params, Connection};
use serde::Serialize;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

pub struct Migration {
    pub version: i64,
    pub name: &'static str,
    pub sql: &'static str,
}

const MIGRATIONS: &[Migration] = &[Migration {
    version: 1,
    name: "0001_init",
    sql: include_str!("../migrations/0001_init.sql"),
}];

#[derive(Debug, Clone, Serialize)]
pub struct DatabaseStatus {
    pub db_path: String,
    pub sqlite_version: String,
    pub schema_version: i64,
    pub applied_migrations: i64,
}

pub struct DatabaseState {
    db_path: PathBuf,
    conn: Mutex<Connection>,
}

impl DatabaseState {
    pub fn open_and_migrate(db_path: PathBuf) -> Result<Self, String> {
        if let Some(parent) = db_path.parent() {
            if !parent.as_os_str().is_empty() {
                fs::create_dir_all(parent)
                    .map_err(|err| format!("failed to create database directory: {err}"))?;
            }
        }

        let mut conn = Connection::open(&db_path)
            .map_err(|err| format!("failed to open SQLite database at {}: {err}", db_path.display()))?;

        configure_connection(&conn)?;
        run_migrations(&mut conn)?;

        Ok(Self {
            db_path,
            conn: Mutex::new(conn),
        })
    }

    pub fn status(&self) -> Result<DatabaseStatus, String> {
        let conn = self
            .conn
            .lock()
            .map_err(|_| "database mutex poisoned".to_string())?;
        query_status(&conn, &self.db_path)
    }
}

fn configure_connection(conn: &Connection) -> Result<(), String> {
    conn.execute_batch(
        "PRAGMA journal_mode = WAL;
         PRAGMA foreign_keys = ON;",
    )
    .map_err(|err| format!("failed to configure SQLite pragmas: {err}"))
}

pub fn run_migrations(conn: &mut Connection) -> Result<i64, String> {
    conn.execute_batch(
        "CREATE TABLE IF NOT EXISTS schema_migrations (
             version INTEGER PRIMARY KEY,
             name TEXT NOT NULL,
             applied_at TEXT NOT NULL DEFAULT (datetime('now'))
         );",
    )
    .map_err(|err| format!("failed to create schema_migrations table: {err}"))?;

    let mut current_version: i64 = conn
        .query_row(
            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations",
            [],
            |row| row.get(0),
        )
        .map_err(|err| format!("failed to read current schema version: {err}"))?;

    for migration in MIGRATIONS {
        if migration.version <= current_version {
            continue;
        }

        let tx = conn
            .transaction()
            .map_err(|err| format!("failed to begin migration transaction: {err}"))?;

        tx.execute_batch(migration.sql).map_err(|err| {
            format!(
                "failed to execute migration {} ({}): {err}",
                migration.version, migration.name
            )
        })?;

        tx.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?1, ?2)",
            params![migration.version, migration.name],
        )
        .map_err(|err| {
            format!(
                "failed to record migration {} ({}): {err}",
                migration.version, migration.name
            )
        })?;

        tx.commit().map_err(|err| {
            format!(
                "failed to commit migration {} ({}): {err}",
                migration.version, migration.name
            )
        })?;

        current_version = migration.version;
    }

    Ok(current_version)
}

fn query_status(conn: &Connection, db_path: &Path) -> Result<DatabaseStatus, String> {
    let sqlite_version: String = conn
        .query_row("SELECT sqlite_version()", [], |row| row.get(0))
        .map_err(|err| format!("failed to query sqlite_version: {err}"))?;

    let schema_version: i64 = conn
        .query_row(
            "SELECT COALESCE(MAX(version), 0) FROM schema_migrations",
            [],
            |row| row.get(0),
        )
        .map_err(|err| format!("failed to query schema_version: {err}"))?;

    let applied_migrations: i64 = conn
        .query_row("SELECT COUNT(*) FROM schema_migrations", [], |row| {
            row.get(0)
        })
        .map_err(|err| format!("failed to count applied migrations: {err}"))?;

    Ok(DatabaseStatus {
        db_path: db_path.display().to_string(),
        sqlite_version,
        schema_version,
        applied_migrations,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn migrations_apply_cleanly_and_idempotently() {
        let mut conn = Connection::open_in_memory().expect("in-memory sqlite should open");
        let v1 = run_migrations(&mut conn).expect("first migration run should succeed");
        assert_eq!(v1, 1);

        let v2 = run_migrations(&mut conn).expect("second migration run should be idempotent");
        assert_eq!(v2, 1);

        let status = query_status(&conn, Path::new(":memory:")).expect("status query should work");
        assert_eq!(status.schema_version, 1);
        assert_eq!(status.applied_migrations, 1);
        assert!(!status.sqlite_version.is_empty());

        // Ensure no business tables were created in slice 01.
        let user_tables: i64 = conn
            .query_row(
                "SELECT COUNT(*) FROM sqlite_master WHERE type = 'table' AND name != 'schema_migrations'",
                [],
                |row| row.get(0),
            )
            .expect("sqlite_master query should work");
        assert_eq!(user_tables, 0);
    }
}
