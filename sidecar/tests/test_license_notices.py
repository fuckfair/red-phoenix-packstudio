"""Unit tests for PackStudio third-party license notices, manifests, and bundle packaging."""

from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import prepare_sidecar_bundle  # noqa: E402


class LicenseNoticesComplianceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.notices_path = REPO_ROOT / "THIRD_PARTY_LICENSES.md"
        self.notices_text = self.notices_path.read_text(encoding="utf-8")

    def test_manifests_declare_polyform_noncommercial_license(self) -> None:
        pkg = json.loads((REPO_ROOT / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(pkg.get("license"), "PolyForm-Noncommercial-1.0.0")

        cargo = tomllib.loads((REPO_ROOT / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8"))
        self.assertEqual(cargo["package"].get("license"), "PolyForm-Noncommercial-1.0.0")

        pyproject = tomllib.loads((REPO_ROOT / "sidecar" / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"].get("license"), "PolyForm-Noncommercial-1.0.0")

    def test_required_official_license_texts_exist_and_are_complete(self) -> None:
        licenses_dir = REPO_ROOT / "LICENSES"
        self.assertTrue(licenses_dir.is_dir(), "LICENSES/ directory must exist")

        expected_markers = {
            "LGPL-2.1-or-later.txt": (
                "GNU LESSER GENERAL PUBLIC LICENSE",
                "Version 2.1, February 1999",
                "END OF TERMS AND CONDITIONS",
            ),
            "MPL-2.0.txt": (
                "Mozilla Public License Version 2.0",
                "1. Definitions",
                "Exhibit A - Source Code Form License Notice",
            ),
            "Intel-Simplified-Software-License.txt": (
                "Intel Simplified Software License (Version October 2022)",
                "Copyright (C) 1997 Intel Corporation",
                "No reverse engineering, decompilation, or disassembly",
            ),
            "Apache-2.0.txt": (
                "Apache License",
                "Version 2.0, January 2004",
                "END OF TERMS AND CONDITIONS",
            ),
            "Unicode-3.0.txt": (
                "UNICODE LICENSE V3",
                "SPDX-License-Identifier: Unicode-3.0",
            ),
            "PSF-2.0.txt": (
                "PYTHON SOFTWARE FOUNDATION LICENSE VERSION 2",
            ),
            "GPL-3.0-or-later-WITH-GCC-exception-3.1.txt": (
                "GCC RUNTIME LIBRARY EXCEPTION",
                "Version 3.1, 31 March 2009",
                "GNU GENERAL PUBLIC LICENSE",
            ),
            "MIT.txt": ("MIT License", "Permission is hereby granted, free of charge"),
            "BSD-2-Clause.txt": ("BSD 2-Clause License",),
            "BSD-3-Clause.txt": ("BSD 3-Clause License",),
            "ISC.txt": ("ISC License",),
            "Zlib.txt": ("zlib License",),
        }

        self.assertEqual(
            set(expected_markers.keys()),
            set(prepare_sidecar_bundle.REQUIRED_LICENSE_FILES),
        )

        for filename, markers in expected_markers.items():
            path = licenses_dir / filename
            self.assertTrue(path.is_file(), f"Missing license text: {path}")
            content = path.read_text(encoding="utf-8")
            for marker in markers:
                self.assertIn(marker, content, f"{filename} missing expected text: {marker!r}")

    def test_third_party_notices_remove_false_claim_and_cover_copyleft_and_special_terms(self) -> None:
        # Must not claim all bundled packages are permissive
        self.assertNotIn("All bundled packages use permissive licenses", self.notices_text)

        # FFmpeg LGPL-2.1-or-later + PolyForm boundary + LGPL §6 3-year offer
        for token in (
            "FFmpeg",
            "LGPL-2.1-or-later",
            "LICENSES/LGPL-2.1-or-later.txt",
            "PolyForm Noncommercial License 1.0.0",
            "不及于也不限制",
            "https://ffmpeg.org/releases/",
            "三（3）年",
        ):
            self.assertIn(token, self.notices_text)

        # Intel IPP ICV
        for token in (
            "Intel(R) IPP ICV",
            "Intel Simplified Software License (Version October 2022)",
            "Copyright (C) 1997 Intel Corporation",
            "LICENSES/Intel-Simplified-Software-License.txt",
            "win_amd64",
        ):
            self.assertIn(token, self.notices_text)

        # Rust option-ext 0.2.0 MPL-2.0
        for token in (
            "option-ext 0.2.0",
            "MPL-2.0",
            "LICENSES/MPL-2.0.txt",
            "dirs-sys",
            "https://crates.io/crates/option-ext/0.2.0",
            "https://github.com/soc/option-ext",
            "未对 `option-ext 0.2.0` 的任何源代码文件作过修改",
        ):
            self.assertIn(token, self.notices_text)

        # Windows WebView2 Bootstrapper + standalone CPython + NumPy GCC exception
        for token in (
            "Microsoft Edge WebView2",
            "embedBootstrapper",
            "python-build-standalone",
            "3.13.17",
            "PSF-2.0",
            "OpenBLAS",
            "LAPACK",
            "GPL-3.0-or-later WITH GCC-exception-3.1",
            "SQLite",
            "Public Domain",
            "Unicode-3.0",
        ):
            self.assertIn(token, self.notices_text)

    def test_third_party_notices_match_locked_frontend_and_python_versions(self) -> None:
        # Frontend non-dev dependencies in package-lock.json
        pkg_lock = json.loads((REPO_ROOT / "package-lock.json").read_text(encoding="utf-8"))
        for key, meta in pkg_lock.get("packages", {}).items():
            if not key or meta.get("dev", False):
                continue
            pkg_name = key.removeprefix("node_modules/")
            ver = meta["version"]
            self.assertIn(
                f"| `{pkg_name}` | `{ver}` |",
                self.notices_text,
                f"Frontend prod package missing or version mismatch in THIRD_PARTY_LICENSES.md: {pkg_name}=={ver}",
            )

        # Python dependencies in sidecar/uv.lock
        uv_lock = tomllib.loads((REPO_ROOT / "sidecar" / "uv.lock").read_text(encoding="utf-8"))
        for pkg in uv_lock.get("package", []):
            name = pkg["name"]
            if name == "packstudio-sidecar":
                continue
            ver = pkg["version"]
            self.assertIn(
                f"| `{name}` | `{ver}` |",
                self.notices_text,
                f"Python sidecar package missing or version mismatch in THIRD_PARTY_LICENSES.md: {name}=={ver}",
            )

        # Key Rust runtime dependencies in src-tauri/Cargo.lock
        cargo_lock = tomllib.loads((REPO_ROOT / "src-tauri" / "Cargo.lock").read_text(encoding="utf-8"))
        by_name: dict[str, set[str]] = {}
        for pkg in cargo_lock.get("package", []):
            by_name.setdefault(pkg["name"], set()).add(pkg["version"])

        for crate in (
            "tauri",
            "tauri-plugin-dialog",
            "serde",
            "serde_json",
            "rusqlite",
            "libsqlite3-sys",
            "option-ext",
            "tao",
            "wry",
            "dpi",
            "brotli",
            "foldhash",
            "icu_provider",
        ):
            versions = by_name.get(crate, set())
            self.assertTrue(versions, f"Crate {crate} missing from src-tauri/Cargo.lock")
            self.assertTrue(
                any(f"| `{crate}` | `{ver}` |" in self.notices_text for ver in versions),
                f"Rust runtime crate {crate} ({versions}) missing from THIRD_PARTY_LICENSES.md",
            )

    def test_prepare_sidecar_bundle_copies_all_license_notices_and_rejects_missing(self) -> None:
        with tempfile.TemporaryDirectory(prefix="packstudio-license-bundle-") as tmp:
            out_dir = Path(tmp) / "out"
            out_dir.mkdir()

            manifest_part = prepare_sidecar_bundle._copy_license_notices(REPO_ROOT, out_dir)
            self.assertEqual(manifest_part["license_file"], "LICENSE")
            self.assertEqual(manifest_part["license_notice_file"], "THIRD_PARTY_LICENSES.md")
            self.assertEqual(manifest_part["license_texts_dir"], "LICENSES")
            self.assertTrue((out_dir / "LICENSE").is_file())
            self.assertTrue((out_dir / "THIRD_PARTY_LICENSES.md").is_file())

            for req in prepare_sidecar_bundle.REQUIRED_LICENSE_FILES:
                self.assertIn(req, manifest_part["license_text_files"])
                self.assertTrue((out_dir / "LICENSES" / req).is_file())

            # Negative check: missing a required license file must fail fast
            fake_repo = Path(tmp) / "fake_repo"
            fake_repo.mkdir()
            shutil.copy2(REPO_ROOT / "LICENSE", fake_repo / "LICENSE")
            shutil.copy2(REPO_ROOT / "THIRD_PARTY_LICENSES.md", fake_repo / "THIRD_PARTY_LICENSES.md")
            shutil.copytree(REPO_ROOT / "LICENSES", fake_repo / "LICENSES")
            (fake_repo / "LICENSES" / "LGPL-2.1-or-later.txt").unlink()

            with self.assertRaises(RuntimeError) as ctx:
                prepare_sidecar_bundle._copy_license_notices(fake_repo, Path(tmp) / "out_fail")
            self.assertIn("LGPL-2.1-or-later.txt", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
