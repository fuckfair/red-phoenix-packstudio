mod db;
mod sidecar;

use db::{DatabaseState, DatabaseStatus};
use sidecar::{resolve_sidecar_dir, SidecarManager, SidecarVersionInfo};
use std::env;
use std::path::PathBuf;
use tauri::{Manager, RunEvent};

#[tauri::command]
fn get_sidecar_version(sidecar: tauri::State<'_, SidecarManager>) -> Result<SidecarVersionInfo, String> {
    sidecar.get_version()
}

#[tauri::command]
fn get_db_status(database: tauri::State<'_, DatabaseState>) -> Result<DatabaseStatus, String> {
    database.status()
}

fn resolve_db_path(app: &tauri::App) -> Result<PathBuf, String> {
    if let Ok(custom) = env::var("PACKSTUDIO_DB_PATH") {
        return Ok(PathBuf::from(custom));
    }
    let data_dir = app
        .path()
        .app_data_dir()
        .map_err(|err| format!("failed to resolve app data directory: {err}"))?;
    Ok(data_dir.join("packstudio.db"))
}

pub fn run() {
    let sidecar_manager = SidecarManager::new(resolve_sidecar_dir());

    let app = tauri::Builder::default()
        .manage(sidecar_manager)
        .setup(|app| {
            let db_path = resolve_db_path(app)?;
            let db_state = DatabaseState::open_and_migrate(db_path)?;
            app.manage(db_state);

            // Best-effort pre-warm of the Python sidecar; UI call will retry if needed.
            let _ = app.state::<SidecarManager>().start();
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![get_sidecar_version, get_db_status])
        .build(tauri::generate_context!())
        .expect("error while building PackStudio Tauri application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            app_handle.state::<SidecarManager>().shutdown();
        }
    });
}
