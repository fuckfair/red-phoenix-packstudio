#!/usr/bin/env python3
"""Verify PackStudio semantic version consistency across all project manifests."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$"
)


def read_versions(repo_root: Path) -> dict[str, str]:
    versions: dict[str, str] = {}

    pkg = json.loads((repo_root / "package.json").read_text(encoding="utf-8"))
    versions["package.json"] = str(pkg["version"])

    tauri_conf = json.loads(
        (repo_root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
    )
    versions["src-tauri/tauri.conf.json"] = str(tauri_conf["version"])

    cargo_toml = (repo_root / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")
    cargo_match = re.search(
        r'(?ms)^\[package\]\s.*?^version\s*=\s*"([^"]+)"', cargo_toml
    )
    if not cargo_match:
        raise RuntimeError("Could not parse [package].version in src-tauri/Cargo.toml")
    versions["src-tauri/Cargo.toml"] = cargo_match.group(1)

    pyproject = (repo_root / "sidecar" / "pyproject.toml").read_text(encoding="utf-8")
    py_match = re.search(
        r'(?ms)^\[project\]\s.*?^version\s*=\s*"([^"]+)"', pyproject
    )
    if not py_match:
        raise RuntimeError("Could not parse [project].version in sidecar/pyproject.toml")
    versions["sidecar/pyproject.toml"] = py_match.group(1)

    sidecar_init = (
        repo_root / "sidecar" / "packstudio_sidecar" / "__init__.py"
    ).read_text(encoding="utf-8")
    init_match = re.search(r'^__version__\s*=\s*"([^"]+)"', sidecar_init, re.MULTILINE)
    if not init_match:
        raise RuntimeError(
            "Could not parse __version__ in sidecar/packstudio_sidecar/__init__.py"
        )
    versions["sidecar/packstudio_sidecar/__init__.py"] = init_match.group(1)

    return versions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify SemVer validity and version parity across PackStudio manifests."
    )
    parser.add_argument(
        "--tag",
        default="",
        help="Optional git tag (e.g. v0.1.0) that must match the manifest version.",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    versions = read_versions(repo_root)

    unique = set(versions.values())
    for label, ver in versions.items():
        if not SEMVER_RE.match(ver):
            print(f"ERROR: {label} version {ver!r} is not valid SemVer.", file=sys.stderr)
            return 1

    if len(unique) != 1:
        print("ERROR: Version mismatch across manifests:", file=sys.stderr)
        for label, ver in versions.items():
            print(f"  - {label}: {ver}", file=sys.stderr)
        return 1

    canonical = next(iter(unique))
    if args.tag:
        tag_str = args.tag.strip()
        if tag_str.startswith("refs/tags/"):
            tag_str = tag_str[len("refs/tags/") :]
        expected_tag = f"v{canonical}"
        if tag_str != expected_tag:
            print(
                f"ERROR: Git tag {tag_str!r} does not match manifest version {expected_tag!r}.",
                file=sys.stderr,
            )
            return 1

    print(f"OK: All 5 manifests match SemVer {canonical}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
