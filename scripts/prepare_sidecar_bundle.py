#!/usr/bin/env python3
"""Prepare a self-contained Python sidecar runtime bundle for Tauri packaging.

Copies the relocatable uv-managed standalone Python 3.13 runtime, locked
site-packages (OpenCV, NumPy, ezdxf, fontTools, trimesh, networkx), and
``packstudio_sidecar`` into ``src-tauri/resources/sidecar-runtime/`` so
installed Windows/macOS apps run with zero system Python or Node.js dependency.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
from pathlib import Path

PRUNE_STDLIB_DIRS = {
    "test",
    "tests",
    "idlelib",
    "tkinter",
    "turtledemo",
    "ensurepip",
    "pydoc_data",
    "lib2to3",
    "venv",
    "__pycache__",
}

PRUNE_SITE_DIRS = {
    "__pycache__",
    "tests",
    "test",
    "benchmarks",
    "pip",
    "setuptools",
    "wheel",
    "pkg_resources",
}

PRUNE_SITE_PREFIXES = (
    "packstudio_sidecar",
    "_editable",
    "pip-",
    "setuptools-",
    "wheel-",
)

RUN_SIDECAR_TEMPLATE = '''"""Isolated launcher for bundled PackStudio Python geometry sidecar."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def _bootstrap() -> None:
    bundle_root = Path(__file__).resolve().parent
    app_dir = str(bundle_root / "app")
    site_dir = str(bundle_root / "site-packages")

    # Prepend bundled directories so host packages can never shadow them.
    for entry in (site_dir, app_dir):
        if entry in sys.path:
            sys.path.remove(entry)
        sys.path.insert(0, entry)

    # Ensure Windows DLL search includes bundled native libraries if present.
    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        for candidate in (
            bundle_root / "python",
            bundle_root / "python" / "DLLs",
            bundle_root / "site-packages" / "cv2",
            bundle_root / "site-packages" / "numpy.libs",
        ):
            if candidate.is_dir():
                try:
                    os.add_dll_directory(str(candidate))
                except OSError:
                    pass


if __name__ == "__main__":
    _bootstrap()
    from packstudio_sidecar.__main__ import main

    raise SystemExit(main())
'''


def _on_rm_error(func, path, _exc_info) -> None:
    try:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        func(path)
    except OSError:
        pass


def _clean_directory(target: Path, keep_gitkeep: bool = True) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for child in list(target.iterdir()):
        if keep_gitkeep and child.name == ".gitkeep":
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, onerror=_on_rm_error)
        else:
            child.unlink(missing_ok=True)


def _locate_venv_site_packages(sidecar_dir: Path) -> Path:
    venv_dir = sidecar_dir / ".venv"
    candidates = [
        venv_dir / "Lib" / "site-packages",
        venv_dir / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages",
    ]
    for cand in candidates:
        if cand.is_dir():
            return cand
    # Fallback glob for python3.x
    for match in (venv_dir / "lib").glob("python*/site-packages") if (venv_dir / "lib").is_dir() else []:
        if match.is_dir():
            return match
    raise RuntimeError(
        f"Could not locate sidecar/.venv site-packages under {venv_dir}. Run `(cd sidecar && uv sync --frozen)` first."
    )


def _copy_python_runtime(base_prefix: Path, dst_python: Path) -> Path:
    """Copy a pruned, relocatable Python runtime and return its executable path."""
    is_windows = os.name == "nt"
    dst_python.mkdir(parents=True, exist_ok=True)

    if is_windows:
        # Copy top-level runtime binaries & DLLs (python.exe, python313.dll, vcruntime*.dll, etc.)
        for item in base_prefix.iterdir():
            if item.is_file():
                lower = item.name.lower()
                if lower.endswith((".exe", ".dll", ".pyd", ".cat", "._pth")) or lower in (
                    "license.txt",
                ):
                    shutil.copy2(item, dst_python / item.name)
            elif item.is_dir() and item.name in ("DLLs", "Lib"):
                dst_sub = dst_python / item.name

                def _win_ignore(src_dir: str, names: list[str]) -> set[str]:
                    rel = Path(src_dir).relative_to(base_prefix)
                    ignored: set[str] = set()
                    for n in names:
                        if n in PRUNE_STDLIB_DIRS or n.endswith(".pyc") or n.endswith(".pyo"):
                            ignored.add(n)
                        elif rel == Path("Lib") and n == "site-packages":
                            ignored.add(n)
                        elif rel == Path("DLLs") and (
                            n.lower().startswith(("tcl", "tk", "_tkinter"))
                            or n.lower().endswith((".pdb", ".lib"))
                        ):
                            ignored.add(n)
                    return ignored

                shutil.copytree(item, dst_sub, symlinks=False, ignore=_win_ignore)

        py_exe = dst_python / "python.exe"
        if not py_exe.is_file():
            raise RuntimeError(f"Bundled Windows python.exe missing at {py_exe}")
        return py_exe

    # macOS / Linux layout from python-build-standalone
    py_ver = f"python{sys.version_info.major}.{sys.version_info.minor}"
    src_bin = base_prefix / "bin"
    dst_bin = dst_python / "bin"
    dst_bin.mkdir(parents=True, exist_ok=True)

    # Copy actual binary (dereferencing symlinks) as python3.13, plus python3 symlink
    src_py_bin = src_bin / py_ver
    if not src_py_bin.exists():
        src_py_bin = Path(sys.executable).resolve()
    dst_py_bin = dst_bin / py_ver
    shutil.copy2(src_py_bin.resolve(), dst_py_bin)
    dst_py_bin.chmod(0o755)

    for link_name in ("python3", "python"):
        link_path = dst_bin / link_name
        if link_path.exists() or link_path.is_symlink():
            link_path.unlink()
        os.symlink(py_ver, link_path)

    src_lib = base_prefix / "lib"
    dst_lib = dst_python / "lib"
    dst_lib.mkdir(parents=True, exist_ok=True)

    # Copy libpython shared library if present (harmless if statically linked, required on Linux/some builds)
    copied_lib_names = {
        item.name
        for item in src_lib.iterdir()
        if item.name.startswith("libpython")
        and (item.name.endswith(".dylib") or ".so" in item.name)
    }
    for lib_item in src_lib.iterdir():
        if lib_item.name not in copied_lib_names:
            continue
        dst_item = dst_lib / lib_item.name
        if lib_item.is_symlink():
            target_name = os.readlink(lib_item)
            # Only preserve intra-directory symlinks whose target is also copied;
            # dereference external targets (e.g. macOS Python.framework's ../Python)
            # so Tauri bundling never encounters a dangling symlink resource.
            if "/" not in target_name and target_name in copied_lib_names:
                os.symlink(target_name, dst_item)
            else:
                resolved = lib_item.resolve()
                if resolved.is_file():
                    shutil.copy2(resolved, dst_item)
        elif lib_item.is_file():
            shutil.copy2(lib_item, dst_item)

    src_stdlib = src_lib / py_ver
    dst_stdlib = dst_lib / py_ver

    def _unix_ignore(src_dir: str, names: list[str]) -> set[str]:
        rel = Path(src_dir).relative_to(src_stdlib)
        ignored: set[str] = set()
        for n in names:
            if n in PRUNE_STDLIB_DIRS or n.endswith(".pyc") or n.endswith(".pyo"):
                ignored.add(n)
            elif rel == Path(".") and n == "site-packages":
                ignored.add(n)
            elif rel == Path("lib-dynload") and n.startswith("_tkinter"):
                ignored.add(n)
            elif n.startswith("config-3."):
                ignored.add(n)
        return ignored

    shutil.copytree(src_stdlib, dst_stdlib, symlinks=True, ignore=_unix_ignore)
    return dst_py_bin


def _copy_site_packages(src_site: Path, dst_site: Path) -> None:
    dst_site.mkdir(parents=True, exist_ok=True)
    for entry in src_site.iterdir():
        name = entry.name
        if name in PRUNE_SITE_DIRS or name.endswith(".pth") or name.endswith(".pyc"):
            continue
        if any(name.startswith(pref) for pref in PRUNE_SITE_PREFIXES):
            continue
        dst_entry = dst_site / name
        if entry.is_dir():
            def _site_ignore(_src: str, names: list[str]) -> set[str]:
                out: set[str] = set()
                for n in names:
                    if n in ("__pycache__", "tests", "benchmarks"):
                        out.add(n)
                    elif n.endswith((".pyc", ".pyo", ".c", ".h", ".pyx", ".pxd")):
                        out.add(n)
                return out

            shutil.copytree(entry, dst_entry, symlinks=False, ignore=_site_ignore)
        elif entry.is_file():
            shutil.copy2(entry, dst_entry)


def _copy_sidecar_app(sidecar_dir: Path, dst_app: Path) -> None:
    src_pkg = sidecar_dir / "packstudio_sidecar"
    dst_pkg = dst_app / "packstudio_sidecar"
    dst_app.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        src_pkg,
        dst_pkg,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def _smoke_test_bundle(py_bin: Path, launcher: Path) -> dict:
    """Launch the bundled sidecar in a clean isolated env and verify real geometry RPC."""
    clean_env: dict[str, str] = {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    # Preserve minimal OS vars required by Windows/macOS dynamic loaders
    for key in (
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "HOME",
        "PATH",
    ):
        val = os.environ.get(key)
        if val:
            clean_env[key] = val

    requests = "\n".join(
        [
            json.dumps({"id": 1, "method": "version"}),
            json.dumps(
                {
                    "id": 2,
                    "method": "calibrate_scale",
                    "params": {
                        "point1_px": [0.0, 0.0],
                        "point2_px": [300.0, 400.0],
                        "actual_length_mm": 100.0,
                    },
                }
            ),
            json.dumps({"id": 3, "method": "get_calibration_board_presets"}),
            json.dumps({"id": 4, "method": "shutdown"}),
        ]
    ) + "\n"

    proc = subprocess.run(
        [str(py_bin), "-I", "-B", "-u", str(launcher)],
        input=requests,
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=clean_env,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Bundled sidecar smoke test failed (exit {proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )

    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    if len(lines) < 4:
        raise RuntimeError(
            f"Expected 4 JSON-RPC responses from bundled sidecar, got {len(lines)}:\n{proc.stdout}"
        )

    responses = [json.loads(ln) for ln in lines[:4]]
    for resp in responses:
        if not resp.get("ok"):
            raise RuntimeError(f"Bundled sidecar RPC returned error: {resp}")

    version_info = responses[0]["result"]
    px_per_mm = responses[1]["result"]["px_per_mm"]
    if abs(px_per_mm - 5.0) > 1e-6:
        raise RuntimeError(f"Unexpected calibrate_scale result: {px_per_mm}")

    # Verify bundled OpenCV ArUco, ezdxf, numpy, fontTools, trimesh, networkx all import cleanly in isolated mode
    import_check = subprocess.run(
        [
            str(py_bin),
            "-I",
            "-B",
            "-c",
            (
                "import sys; "
                f"sys.path.insert(0, {str(launcher.parent / 'site-packages')!r}); "
                "import cv2, numpy, ezdxf, fontTools, trimesh, networkx; "
                "assert hasattr(cv2, 'aruco'), 'cv2.aruco missing'; "
                "print('IMPORTS_OK', cv2.__version__, numpy.__version__, ezdxf.__version__, trimesh.__version__, networkx.__version__)"
            ),
        ],
        text=True,
        encoding="utf-8",
        capture_output=True,
        env=clean_env,
        timeout=30,
        check=False,
    )
    if import_check.returncode != 0 or "IMPORTS_OK" not in import_check.stdout:
        raise RuntimeError(
            f"Bundled dependency import check failed:\n{import_check.stdout}\n{import_check.stderr}"
        )

    return version_info


def _dir_size_mb(root: Path) -> float:
    total = 0
    for p in root.rglob("*"):
        if p.is_file() and not p.is_symlink():
            total += p.stat().st_size
    return total / (1024.0 * 1024.0)


def _collect_bundled_packages(site_packages_dir: Path) -> list[dict[str, str]]:
    """Inspect bundled dist-info metadata for package inventory & license manifest."""
    packages: list[dict[str, str]] = []
    for dist_info in sorted(site_packages_dir.glob("*.dist-info")):
        meta_file = dist_info / "METADATA"
        if not meta_file.is_file():
            continue
        name = ""
        version = ""
        license_expr = ""
        license_line = ""
        for raw_line in meta_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not raw_line.strip():
                break
            if raw_line.startswith("Name: "):
                name = raw_line[6:].strip()
            elif raw_line.startswith("Version: "):
                version = raw_line[9:].strip()
            elif raw_line.startswith("License-Expression: "):
                license_expr = raw_line[20:].strip()
            elif raw_line.startswith("License: "):
                license_line = raw_line[9:].strip()
        if name:
            packages.append(
                {
                    "name": name,
                    "version": version,
                    "license": license_expr or license_line or "See dist-info",
                }
            )
    return packages


REQUIRED_LICENSE_FILES: tuple[str, ...] = (
    "Apache-2.0.txt",
    "BSD-2-Clause.txt",
    "BSD-3-Clause.txt",
    "GPL-3.0-or-later-WITH-GCC-exception-3.1.txt",
    "ISC.txt",
    "Intel-Simplified-Software-License.txt",
    "LGPL-2.1-or-later.txt",
    "MIT.txt",
    "MPL-2.0.txt",
    "PSF-2.0.txt",
    "Unicode-3.0.txt",
    "Zlib.txt",
)


def _copy_license_notices(repo_root: Path, output_dir: Path) -> dict[str, object]:
    """Copy PackStudio LICENSE, THIRD_PARTY_LICENSES.md, and full LICENSES/ texts."""
    project_license = repo_root / "LICENSE"
    if not project_license.is_file():
        raise RuntimeError(f"Project LICENSE file missing: {project_license}")

    notices_doc = repo_root / "THIRD_PARTY_LICENSES.md"
    if not notices_doc.is_file():
        raise RuntimeError(f"Third-party notice file missing: {notices_doc}")

    licenses_dir = repo_root / "LICENSES"
    if not licenses_dir.is_dir():
        raise RuntimeError(f"LICENSES directory missing: {licenses_dir}")

    missing_texts = [
        name for name in REQUIRED_LICENSE_FILES if not (licenses_dir / name).is_file()
    ]
    if missing_texts:
        raise RuntimeError(
            f"Required third-party license text file(s) missing under {licenses_dir}: {missing_texts}"
        )

    shutil.copy2(project_license, output_dir / "LICENSE")
    shutil.copy2(notices_doc, output_dir / "THIRD_PARTY_LICENSES.md")

    dst_licenses_dir = output_dir / "LICENSES"
    if dst_licenses_dir.exists():
        shutil.rmtree(dst_licenses_dir, onerror=_on_rm_error)
    shutil.copytree(licenses_dir, dst_licenses_dir, symlinks=False)

    copied_files = sorted(
        p.name for p in dst_licenses_dir.iterdir() if p.is_file()
    )
    return {
        "license_file": "LICENSE",
        "license_notice_file": "THIRD_PARTY_LICENSES.md",
        "license_texts_dir": "LICENSES",
        "license_text_files": copied_files,
    }


def _verify_pure_python_packages(site_packages_dir: Path, package_dirs: tuple[str, ...]) -> None:
    """Assert that newly added pure-Python mesh repair packages ship zero native shared libraries."""
    native_exts = (".so", ".dylib", ".dll", ".pyd")
    found: list[str] = []
    for pkg in package_dirs:
        pkg_dir = site_packages_dir / pkg
        if not pkg_dir.is_dir():
            raise RuntimeError(f"Expected bundled package directory missing: {pkg_dir}")
        for f in pkg_dir.rglob("*"):
            if f.is_file() and f.suffix.lower() in native_exts:
                found.append(str(f.relative_to(site_packages_dir)))
    if found:
        raise RuntimeError(f"Unexpected native shared libraries in pure-Python packages: {found}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Assemble self-contained Python sidecar runtime for Tauri bundles."
    )
    parser.add_argument(
        "--output",
        default="",
        help="Override destination directory (defaults to src-tauri/resources/sidecar-runtime).",
    )
    parser.add_argument(
        "--skip-smoke-test",
        action="store_true",
        help="Skip isolated smoke test after bundling.",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    sidecar_dir = repo_root / "sidecar"
    output_dir = (
        Path(args.output).resolve()
        if args.output
        else repo_root / "src-tauri" / "resources" / "sidecar-runtime"
    )

    base_prefix = Path(sys.base_prefix).resolve()
    site_packages = _locate_venv_site_packages(sidecar_dir)

    print(f"[bundle-sidecar] Python base runtime : {base_prefix}")
    print(f"[bundle-sidecar] Venv site-packages  : {site_packages}")
    print(f"[bundle-sidecar] Target bundle dir   : {output_dir}")

    _clean_directory(output_dir, keep_gitkeep=True)
    py_bin = _copy_python_runtime(base_prefix, output_dir / "python")
    _copy_site_packages(site_packages, output_dir / "site-packages")
    _verify_pure_python_packages(output_dir / "site-packages", ("trimesh", "networkx"))
    cv2_third_party = output_dir / "site-packages" / "cv2" / "LICENSE-3RD-PARTY.txt"
    if not cv2_third_party.is_file():
        raise RuntimeError(f"Expected bundled OpenCV third-party notice missing: {cv2_third_party}")
    _copy_sidecar_app(sidecar_dir, output_dir / "app")

    license_manifest = _copy_license_notices(repo_root, output_dir)

    launcher = output_dir / "run_sidecar.py"
    launcher.write_text(RUN_SIDECAR_TEMPLATE, encoding="utf-8")

    # Read canonical version from packstudio_sidecar
    sys.path.insert(0, str(sidecar_dir))
    from packstudio_sidecar import PROTOCOL_VERSION, SERVICE_NAME, __version__

    bundled_packages = _collect_bundled_packages(output_dir / "site-packages")

    manifest = {
        "service": SERVICE_NAME,
        "version": __version__,
        "protocol_version": PROTOCOL_VERSION,
        "python_version": platform.python_version(),
        "platform": sys.platform,
        "arch": platform.machine(),
        "python_relpath": str(py_bin.relative_to(output_dir)).replace("\\", "/"),
        "entrypoint": "run_sidecar.py",
        "bundled_packages": bundled_packages,
        **license_manifest,
    }
    (output_dir / "bundle_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    if not args.skip_smoke_test:
        print("[bundle-sidecar] Running isolated smoke test...")
        info = _smoke_test_bundle(py_bin, launcher)
        print(
            f"[bundle-sidecar] Smoke test passed: {info['service']} v{info['version']} "
            f"(Python {info['python_version']}, unit={info['unit']})"
        )

    size_mb = _dir_size_mb(output_dir)
    print(f"[bundle-sidecar] Done! Bundle size: {size_mb:.1f} MB -> {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
