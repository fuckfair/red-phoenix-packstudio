#!/usr/bin/env node
/**
 * Cross-platform launcher invoked by npm scripts / Tauri beforeBuildCommand.
 * Ensures sidecar/.venv exists (via `uv sync --frozen` if needed) and runs
 * scripts/prepare_sidecar_bundle.py with the locked Python 3.13.17 interpreter.
 */

import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const repoRoot = path.resolve(__dirname, "..");
const sidecarDir = path.join(repoRoot, "sidecar");
const isWin = process.platform === "win32";

function resolveVenvPython() {
  return isWin
    ? path.join(sidecarDir, ".venv", "Scripts", "python.exe")
    : path.join(sidecarDir, ".venv", "bin", "python");
}

let venvPython = resolveVenvPython();
if (!fs.existsSync(venvPython)) {
  console.log("[bundle-sidecar] sidecar/.venv missing, running `uv sync --frozen --managed-python`...");
  const syncRes = spawnSync("uv", ["sync", "--frozen", "--managed-python"], {
    cwd: sidecarDir,
    stdio: "inherit",
    shell: isWin,
  });
  if (syncRes.status !== 0) {
    process.exit(syncRes.status ?? 1);
  }
  venvPython = resolveVenvPython();
}

const scriptPath = path.join(repoRoot, "scripts", "prepare_sidecar_bundle.py");
const extraArgs = process.argv.slice(2);
const res = spawnSync(venvPython, [scriptPath, ...extraArgs], {
  cwd: repoRoot,
  stdio: "inherit",
});

process.exit(res.status ?? 1);
