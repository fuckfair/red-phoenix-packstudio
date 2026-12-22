"""Unit tests for scripts/release_assets.py release hygiene & pre-publish assertions."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import release_assets  # noqa: E402


class ReleaseAssetsHygieneTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_clean_collect_and_verify_only_current_version_files(self) -> None:
        ver = "1.2.0"
        bundle = self.tmp_path / "bundle"
        (bundle / "dmg").mkdir(parents=True)
        (bundle / "dmg" / "PackStudio_0.1.0_aarch64.dmg").write_bytes(b"stale-old")
        (bundle / "dmg" / "PackStudio_1.1.0_aarch64.dmg").write_bytes(b"stale-prev")

        # Clean removes stale 0.1.0 and 1.1.0 output
        removed = release_assets.clean_artifact_dirs(bundle)
        self.assertEqual(len(removed), 1)
        self.assertFalse(bundle.exists())

        # Populate fresh current-version installers
        (bundle / "dmg").mkdir(parents=True)
        (bundle / "msi").mkdir(parents=True)
        (bundle / "nsis").mkdir(parents=True)
        (bundle / "dmg" / f"PackStudio_{ver}_aarch64.dmg").write_bytes(b"dmg-1.2.0")
        (bundle / "msi" / f"PackStudio_{ver}_x64_zh-CN.msi").write_bytes(b"msi-1.2.0")
        (bundle / "nsis" / f"PackStudio_{ver}_x64-setup.exe").write_bytes(b"exe-1.2.0")

        out_mac = self.tmp_path / "out-mac"
        out_win = self.tmp_path / "out-win"
        release_assets.collect_platform_assets("macos", ver, bundle, out_mac)
        release_assets.collect_platform_assets("windows", ver, bundle, out_win)

        dist = self.tmp_path / "dist-release"
        dist.mkdir()
        for src_dir in (out_mac, out_win):
            for f in src_dir.iterdir():
                shutil.copy2(f, dist / f.name)

        manifest_file = self.tmp_path / "manifest.txt"
        verified = release_assets.verify_release_dir(
            dist, ver, ["macos", "windows"], manifest_out=manifest_file
        )
        names = [p.name for p in verified]
        self.assertEqual(
            names,
            [
                f"PackStudio_{ver}_aarch64.dmg",
                f"PackStudio_{ver}_x64-setup.exe",
                f"PackStudio_{ver}_x64_zh-CN.msi",
                "SHA256SUMS-macos.txt",
                "SHA256SUMS-windows.txt",
            ],
        )
        self.assertEqual(len(manifest_file.read_text(encoding="utf-8").splitlines()), 5)

        # Checksum files contain ONLY current version entries
        mac_cs = (dist / "SHA256SUMS-macos.txt").read_text(encoding="utf-8")
        win_cs = (dist / "SHA256SUMS-windows.txt").read_text(encoding="utf-8")
        self.assertNotIn("0.1.0", mac_cs)
        self.assertNotIn("0.1.0", win_cs)
        self.assertNotIn("1.1.0", mac_cs)
        self.assertNotIn("1.1.0", win_cs)
        self.assertIn(f"PackStudio_{ver}_aarch64.dmg", mac_cs)
        self.assertIn(f"PackStudio_{ver}_x64-setup.exe", win_cs)
        self.assertIn(f"PackStudio_{ver}_x64_zh-CN.msi", win_cs)

    def test_collect_rejects_mixed_old_version_in_bundle_dir(self) -> None:
        ver = "1.2.0"
        bundle = self.tmp_path / "bundle"
        (bundle / "dmg").mkdir(parents=True)
        (bundle / "dmg" / "PackStudio_1.1.0_aarch64.dmg").write_bytes(b"old")
        (bundle / "dmg" / f"PackStudio_{ver}_aarch64.dmg").write_bytes(b"new")

        with self.assertRaises(RuntimeError) as ctx:
            release_assets.collect_platform_assets("macos", ver, bundle, self.tmp_path / "out")
        self.assertIn("1.1.0", str(ctx.exception))

    def test_verify_rejects_old_version_asset_and_old_checksum_entry(self) -> None:
        ver = "1.2.0"
        bundle = self.tmp_path / "bundle"
        (bundle / "dmg").mkdir(parents=True)
        (bundle / "dmg" / f"PackStudio_{ver}_aarch64.dmg").write_bytes(b"new")
        out_mac = self.tmp_path / "out-mac"
        release_assets.collect_platform_assets("macos", ver, bundle, out_mac)

        # Inject stale 1.1.0 file
        stale = out_mac / "PackStudio_1.1.0_aarch64.dmg"
        stale.write_bytes(b"old")
        with self.assertRaises(RuntimeError) as ctx_file:
            release_assets.verify_release_dir(out_mac, ver, ["macos"])
        self.assertIn("1.1.0", str(ctx_file.exception))
        stale.unlink()

        # Inject stale 1.1.0 line in SHA256SUMS
        cs_file = out_mac / "SHA256SUMS-macos.txt"
        cs_file.write_text(
            cs_file.read_text(encoding="utf-8")
            + f"{'a' * 64}  PackStudio_1.1.0_aarch64.dmg\n",
            encoding="utf-8",
        )
        with self.assertRaises(RuntimeError) as ctx_cs:
            release_assets.verify_release_dir(out_mac, ver, ["macos"])
        self.assertIn("1.1.0", str(ctx_cs.exception))

    def test_dry_run_succeeds_for_repo_version(self) -> None:
        rc = release_assets.main(["dry-run"])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
