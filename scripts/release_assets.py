#!/usr/bin/env python3
"""PackStudio release asset hygiene, collection, checksum generation, and pre-publish verification.

Prevents stale installer artifacts (e.g. old versions restored from Cargo target cache)
from ever entering CI artifacts, SHA256SUMS files, or GitHub Releases.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Iterable

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from check_versions import SEMVER_RE, read_versions  # noqa: E402

PRODUCT_PREFIX = "PackStudio"
PLATFORM_INSTALLER_EXTS: dict[str, tuple[str, ...]] = {
    "macos": (".dmg",),
    "windows": (".msi", ".exe"),
}
PLATFORM_BUNDLE_SUBDIRS: dict[str, dict[str, str]] = {
    "macos": {".dmg": "dmg"},
    "windows": {".msi": "msi", ".exe": "nsis"},
}
SHA256_LINE_RE = re.compile(r"^([0-9a-fA-F]{64}) [ \*](.+)$")
ANY_INSTALLER_VERSION_RE = re.compile(
    rf"^{re.escape(PRODUCT_PREFIX)}_([^_/\\]+)_[^/\\]+\.(dmg|msi|exe)$"
)


def resolve_release_version(
    version_arg: str = "",
    tag_arg: str = "",
    check_manifests: bool = False,
) -> str:
    """Resolve and validate the canonical SemVer string for a release."""
    manifest_ver: str | None = None
    if check_manifests or (not version_arg and not tag_arg):
        versions = read_versions(REPO_ROOT)
        unique = set(versions.values())
        if len(unique) != 1:
            detail = ", ".join(f"{k}={v}" for k, v in versions.items())
            raise ValueError(f"Manifest versions do not match: {detail}")
        manifest_ver = next(iter(unique))

    candidate = ""
    if tag_arg.strip():
        tag = tag_arg.strip()
        if tag.startswith("refs/tags/"):
            tag = tag[len("refs/tags/") :]
        if not tag.startswith("v"):
            raise ValueError(f"Release tag must start with 'v', got: {tag!r}")
        candidate = tag[1:]
    elif version_arg.strip():
        candidate = version_arg.strip()
        if candidate.startswith("v"):
            candidate = candidate[1:]
    else:
        assert manifest_ver is not None
        candidate = manifest_ver

    if not SEMVER_RE.match(candidate):
        raise ValueError(f"Invalid semantic version: {candidate!r}")

    if check_manifests and manifest_ver is not None and candidate != manifest_ver:
        raise ValueError(
            f"Release version {candidate!r} does not match repository manifest version {manifest_ver!r}."
        )
    return candidate


def installer_pattern(version: str, ext: str) -> re.Pattern[str]:
    clean_ext = ext if ext.startswith(".") else f".{ext}"
    return re.compile(
        rf"^{re.escape(PRODUCT_PREFIX)}_{re.escape(version)}_[^/\\]+{re.escape(clean_ext)}$"
    )


def matches_current_version_installer(
    filename: str,
    version: str,
    allowed_exts: Iterable[str] = (".dmg", ".msi", ".exe"),
) -> bool:
    return any(installer_pattern(version, ext).match(filename) for ext in allowed_exts)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def clean_artifact_dirs(
    bundle_dir: Path,
    extra_dirs: Iterable[Path] = (),
) -> list[str]:
    """Remove stale bundle & staging directories before building installers."""
    removed: list[str] = []
    targets = [bundle_dir, *extra_dirs]
    for target in targets:
        if target.exists():
            shutil.rmtree(target)
            removed.append(str(target))
    return removed


def collect_platform_assets(
    platform: str,
    version: str,
    bundle_dir: Path,
    output_dir: Path,
    require_macos_app_sidecar: bool = False,
) -> list[Path]:
    """Collect ONLY current-version installers for a platform and emit SHA256SUMS."""
    if platform not in PLATFORM_INSTALLER_EXTS:
        raise ValueError(f"Unsupported platform {platform!r}; expected macos or windows.")

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    subdirs = PLATFORM_BUNDLE_SUBDIRS[platform]
    collected: list[Path] = []
    stale_found: list[str] = []

    for ext, sub in subdirs.items():
        search_root = bundle_dir / sub
        if not search_root.is_dir():
            raise RuntimeError(
                f"Expected bundle directory not found for {platform} ({ext}): {search_root}"
            )
        candidates = sorted(
            p for p in search_root.rglob(f"*{ext}") if p.is_file()
        )
        matched_for_ext: list[Path] = []
        for cand in candidates:
            if matches_current_version_installer(cand.name, version, (ext,)):
                matched_for_ext.append(cand)
            else:
                stale_found.append(f"{cand.name} (in {cand.parent})")

        if stale_found:
            raise RuntimeError(
                f"Stale or non-matching installer files found in {bundle_dir} for v{version}: "
                + ", ".join(stale_found)
            )
        if not matched_for_ext:
            raise RuntimeError(
                f"No {ext} installer matching {PRODUCT_PREFIX}_{version}_*{ext} found in {search_root}"
            )

        for src in matched_for_ext:
            dst = output_dir / src.name
            shutil.copy2(src, dst)
            collected.append(dst)

    if platform == "macos" and require_macos_app_sidecar:
        macos_dir = bundle_dir / "macos"
        apps = sorted(p for p in macos_dir.glob("*.app") if p.is_dir()) if macos_dir.is_dir() else []
        if not apps:
            raise RuntimeError(f"No .app bundle found in {macos_dir}")
        sidecar_runner = apps[0] / "Contents" / "Resources" / "sidecar-runtime" / "run_sidecar.py"
        if not sidecar_runner.is_file():
            raise RuntimeError(f"Bundled sidecar runtime missing: {sidecar_runner}")

    # Emit SHA256SUMS-<platform>.txt containing strictly current-version installers
    collected.sort(key=lambda p: p.name)
    checksum_path = output_dir / f"SHA256SUMS-{platform}.txt"
    lines = [f"{sha256_file(p)}  {p.name}\n" for p in collected]
    checksum_path.write_text("".join(lines), encoding="utf-8")

    # Verify immediately
    return verify_release_dir(output_dir, version, [platform])


def verify_release_dir(
    release_dir: Path,
    version: str,
    platforms: list[str],
    manifest_out: Path | None = None,
) -> list[Path]:
    """Assert release_dir contains ONLY current-version installers & valid SHA256SUMS."""
    if not release_dir.is_dir():
        raise RuntimeError(f"Release directory does not exist: {release_dir}")

    for plat in platforms:
        if plat not in PLATFORM_INSTALLER_EXTS:
            raise ValueError(f"Unsupported platform: {plat!r}")

    allowed_exts: set[str] = set()
    expected_checksum_names: dict[str, str] = {}
    for plat in platforms:
        allowed_exts.update(PLATFORM_INSTALLER_EXTS[plat])
        expected_checksum_names[plat] = f"SHA256SUMS-{plat}.txt"

    entries = sorted(release_dir.iterdir(), key=lambda p: p.name)
    if not entries:
        raise RuntimeError(f"Release directory is empty: {release_dir}")

    errors: list[str] = []
    installer_files: dict[str, Path] = {}
    checksum_files: dict[str, Path] = {}

    for entry in entries:
        if entry.is_dir():
            errors.append(f"Unexpected subdirectory in release assets: {entry.name}/")
            continue
        name = entry.name
        if name in expected_checksum_names.values():
            checksum_files[name] = entry
            continue
        if matches_current_version_installer(name, version, allowed_exts):
            installer_files[name] = entry
            continue
        other_match = ANY_INSTALLER_VERSION_RE.match(name)
        if other_match:
            errors.append(
                f"Other-version installer detected (expected v{version}, found v{other_match.group(1)}): {name}"
            )
        else:
            errors.append(
                f"Unexpected file in release assets (does not match {PRODUCT_PREFIX}_{version}_*): {name}"
            )

    # Check required installer extensions per platform
    for plat in platforms:
        for ext in PLATFORM_INSTALLER_EXTS[plat]:
            matched = [
                n for n in installer_files if installer_pattern(version, ext).match(n)
            ]
            if not matched:
                errors.append(
                    f"Missing required {plat} installer matching {PRODUCT_PREFIX}_{version}_*{ext}"
                )

        cs_name = expected_checksum_names[plat]
        if cs_name not in checksum_files:
            errors.append(f"Missing required checksum file: {cs_name}")

    # Validate checksum files: every line must belong to current version, exist, and match SHA-256
    covered_installers: set[str] = set()
    for plat in platforms:
        cs_name = expected_checksum_names[plat]
        cs_path = checksum_files.get(cs_name)
        if cs_path is None:
            continue
        plat_exts = PLATFORM_INSTALLER_EXTS[plat]
        raw_lines = [
            ln.rstrip("\r\n")
            for ln in cs_path.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        if not raw_lines:
            errors.append(f"Checksum file is empty: {cs_name}")
            continue

        seen_in_file: set[str] = set()
        for idx, line in enumerate(raw_lines, start=1):
            m = SHA256_LINE_RE.match(line)
            if not m:
                errors.append(f"{cs_name}:{idx} invalid SHA256SUMS format: {line!r}")
                continue
            expected_hash = m.group(1).lower()
            ref_name = m.group(2).strip()
            if ref_name in seen_in_file:
                errors.append(f"{cs_name}:{idx} duplicate checksum entry: {ref_name}")
                continue
            seen_in_file.add(ref_name)

            if not matches_current_version_installer(ref_name, version, plat_exts):
                errors.append(
                    f"{cs_name}:{idx} references non-current-version or invalid asset (expected v{version}): {ref_name}"
                )
                continue

            target_file = installer_files.get(ref_name)
            if target_file is None:
                errors.append(
                    f"{cs_name}:{idx} references missing asset not present in {release_dir}: {ref_name}"
                )
                continue

            actual_hash = sha256_file(target_file)
            if actual_hash != expected_hash:
                errors.append(
                    f"{cs_name}:{idx} SHA-256 mismatch for {ref_name}: expected {expected_hash}, got {actual_hash}"
                )
                continue

            covered_installers.add(ref_name)

    uncovered = sorted(set(installer_files.keys()) - covered_installers)
    for name in uncovered:
        errors.append(f"Installer missing from SHA256SUMS checksum file: {name}")

    if errors:
        bullet_list = "\n".join(f"  - {err}" for err in errors)
        raise RuntimeError(
            f"Release asset verification FAILED for v{version} in {release_dir}:\n{bullet_list}"
        )

    verified_files = sorted(
        [*installer_files.values(), *checksum_files.values()],
        key=lambda p: p.name,
    )

    if manifest_out is not None:
        manifest_out.parent.mkdir(parents=True, exist_ok=True)
        manifest_out.write_text(
            "".join(f"{p.as_posix()}\n" for p in verified_files),
            encoding="utf-8",
        )

    print(f"=== Verified Release Upload Manifest (v{version}) ===")
    for p in verified_files:
        size_bytes = p.stat().st_size
        print(f"  [OK] {p.name} ({size_bytes} bytes)")
    print(f"Total verified release assets: {len(verified_files)} (strictly v{version} only)")
    return verified_files


def run_dry_run(version: str) -> int:
    """Execute an end-to-end dry-run verifying clean collection + stale-version rejection."""
    with tempfile.TemporaryDirectory(prefix="packstudio-release-dryrun-") as tmp:
        root = Path(tmp)

        # 1) Simulate stale 0.1.0 cache in bundle_dir, clean it, then build current version
        bundle_dir = root / "target" / "release" / "bundle"
        (bundle_dir / "dmg").mkdir(parents=True)
        (bundle_dir / "msi").mkdir(parents=True)
        (bundle_dir / "nsis").mkdir(parents=True)

        stale_dmg = bundle_dir / "dmg" / f"{PRODUCT_PREFIX}_0.1.0_aarch64.dmg"
        stale_dmg.write_bytes(b"stale-0.1.0-dmg")
        clean_artifact_dirs(bundle_dir)
        assert not stale_dmg.exists(), "clean_artifact_dirs failed to delete stale bundle dir"

        # 2) Populate fresh current-version build outputs for macOS and Windows
        (bundle_dir / "dmg").mkdir(parents=True)
        (bundle_dir / "msi").mkdir(parents=True)
        (bundle_dir / "nsis").mkdir(parents=True)
        (bundle_dir / "dmg" / f"{PRODUCT_PREFIX}_{version}_aarch64.dmg").write_bytes(
            f"mock-dmg-{version}".encode()
        )
        (bundle_dir / "msi" / f"{PRODUCT_PREFIX}_{version}_x64_zh-CN.msi").write_bytes(
            f"mock-msi-{version}".encode()
        )
        (bundle_dir / "nsis" / f"{PRODUCT_PREFIX}_{version}_x64-setup.exe").write_bytes(
            f"mock-exe-{version}".encode()
        )

        out_mac = root / "release-artifacts-macos"
        out_win = root / "release-artifacts-windows"
        collect_platform_assets("macos", version, bundle_dir, out_mac)
        collect_platform_assets("windows", version, bundle_dir, out_win)

        # 3) Merge into dist-release as publish-release job does & verify full upload manifest
        dist_release = root / "dist-release"
        dist_release.mkdir(parents=True)
        for src_dir in (out_mac, out_win):
            for f in src_dir.iterdir():
                shutil.copy2(f, dist_release / f.name)

        manifest_path = root / "upload-manifest.txt"
        verified = verify_release_dir(
            dist_release, version, ["macos", "windows"], manifest_out=manifest_path
        )
        expected_names = sorted(
            [
                f"{PRODUCT_PREFIX}_{version}_aarch64.dmg",
                f"{PRODUCT_PREFIX}_{version}_x64-setup.exe",
                f"{PRODUCT_PREFIX}_{version}_x64_zh-CN.msi",
                "SHA256SUMS-macos.txt",
                "SHA256SUMS-windows.txt",
            ]
        )
        actual_names = [p.name for p in verified]
        assert actual_names == expected_names, f"Unexpected manifest: {actual_names}"

        # 4) Negative check A: mixed old 0.1.0 file MUST fail verification
        (dist_release / f"{PRODUCT_PREFIX}_0.1.0_aarch64.dmg").write_bytes(b"old-asset")
        try:
            verify_release_dir(dist_release, version, ["macos", "windows"])
        except RuntimeError as exc:
            assert "0.1.0" in str(exc)
            print(f"[DRY-RUN PASS] Mixed 0.1.0 installer properly rejected.")
        else:
            raise AssertionError("Expected mixed 0.1.0 installer to fail verification!")
        (dist_release / f"{PRODUCT_PREFIX}_0.1.0_aarch64.dmg").unlink()

        # 5) Negative check B: old 0.1.0 entry inside SHA256SUMS MUST fail verification
        cs_mac = dist_release / "SHA256SUMS-macos.txt"
        orig_cs = cs_mac.read_text(encoding="utf-8")
        cs_mac.write_text(
            orig_cs + f"{'0' * 64}  {PRODUCT_PREFIX}_0.1.0_aarch64.dmg\n",
            encoding="utf-8",
        )
        try:
            verify_release_dir(dist_release, version, ["macos", "windows"])
        except RuntimeError as exc:
            assert "0.1.0" in str(exc)
            print(f"[DRY-RUN PASS] Stale 0.1.0 entry in SHA256SUMS properly rejected.")
        else:
            raise AssertionError("Expected stale SHA256SUMS entry to fail verification!")

    print(f"DRY-RUN OK: Release workflow asset verification passed for v{version}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="PackStudio release asset cleaner, collector, and verifier."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_clean = subparsers.add_parser(
        "clean", help="Clean stale bundle and release staging directories prior to build."
    )
    p_clean.add_argument(
        "--bundle-dir",
        default="src-tauri/target/release/bundle",
        help="Tauri bundle output directory to clean.",
    )
    p_clean.add_argument(
        "--extra-dir",
        action="append",
        default=[],
        help="Additional staging directories to clear (may be passed multiple times).",
    )

    p_collect = subparsers.add_parser(
        "collect", help="Collect current-version installers for one platform and write SHA256SUMS."
    )
    p_collect.add_argument("--platform", required=True, choices=["macos", "windows"])
    p_collect.add_argument("--version", default="")
    p_collect.add_argument("--tag", default="")
    p_collect.add_argument("--check-manifests", action="store_true")
    p_collect.add_argument("--bundle-dir", default="src-tauri/target/release/bundle")
    p_collect.add_argument("--output-dir", default="release-artifacts")
    p_collect.add_argument("--require-macos-app-sidecar", action="store_true")

    p_verify = subparsers.add_parser(
        "verify", help="Verify staged release assets match ONLY the current version."
    )
    p_verify.add_argument("--dir", required=True, dest="release_dir")
    p_verify.add_argument("--version", default="")
    p_verify.add_argument("--tag", default="")
    p_verify.add_argument("--check-manifests", action="store_true")
    p_verify.add_argument(
        "--platforms",
        default="macos,windows",
        help="Comma-separated platforms to verify (e.g. macos,windows or macos).",
    )
    p_verify.add_argument("--manifest-out", default="")

    p_dry = subparsers.add_parser(
        "dry-run", help="Run a simulated release asset hygiene dry-run check."
    )
    p_dry.add_argument("--version", default="")
    p_dry.add_argument("--tag", default="")

    args = parser.parse_args(argv)

    try:
        if args.command == "clean":
            removed = clean_artifact_dirs(
                Path(args.bundle_dir),
                [Path(d) for d in args.extra_dir],
            )
            if removed:
                print("Cleaned stale artifact directories: " + ", ".join(removed))
            else:
                print("No stale artifact directories present; clean slate confirmed.")
            return 0

        if args.command == "collect":
            ver = resolve_release_version(
                version_arg=args.version,
                tag_arg=args.tag,
                check_manifests=args.check_manifests,
            )
            collect_platform_assets(
                platform=args.platform,
                version=ver,
                bundle_dir=Path(args.bundle_dir),
                output_dir=Path(args.output_dir),
                require_macos_app_sidecar=args.require_macos_app_sidecar,
            )
            return 0

        if args.command == "verify":
            ver = resolve_release_version(
                version_arg=args.version,
                tag_arg=args.tag,
                check_manifests=args.check_manifests,
            )
            platforms = [p.strip() for p in args.platforms.split(",") if p.strip()]
            manifest_out = Path(args.manifest_out) if args.manifest_out else None
            verify_release_dir(
                release_dir=Path(args.release_dir),
                version=ver,
                platforms=platforms,
                manifest_out=manifest_out,
            )
            return 0

        if args.command == "dry-run":
            ver = resolve_release_version(
                version_arg=args.version,
                tag_arg=args.tag,
                check_manifests=not bool(args.version or args.tag),
            )
            return run_dry_run(ver)

    except (ValueError, RuntimeError, AssertionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
