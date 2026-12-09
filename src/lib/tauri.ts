import { invoke } from "@tauri-apps/api/core";

export interface SidecarVersionInfo {
  service: string;
  version: string;
  protocol_version: number;
  python_version: string;
  pid: number;
  unit: string;
}

export interface DatabaseStatus {
  db_path: string;
  sqlite_version: string;
  schema_version: number;
  applied_migrations: number;
}

export async function fetchSidecarVersion(): Promise<SidecarVersionInfo> {
  return invoke<SidecarVersionInfo>("get_sidecar_version");
}

export async function fetchDatabaseStatus(): Promise<DatabaseStatus> {
  return invoke<DatabaseStatus>("get_db_status");
}
