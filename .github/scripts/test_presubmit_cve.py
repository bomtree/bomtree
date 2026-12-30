#!/usr/bin/env python3
"""Unit tests for presubmit_cve.py."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from presubmit_cve import make_scan_dir  # noqa: E402


class TestMakeScanDir(unittest.TestCase):
    def test_meta_only_omits_fetch_load_src_and_patches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fetch_bt = tmp_path / "fetch.bt"
            fetch_bt.write_text('def https(url, hash):\n    return None\n', encoding="utf-8")
            dest = tmp_path / "scan"
            make_scan_dir(
                [
                    {
                        "name": "desktop-labwc",
                        "version": "1.0.0",
                        "kind": "meta",
                        "license": "MIT",
                        "patches": ["should-be-omitted.patch"],
                        "patched_cves": ["CVE-2026-0001"],
                    }
                ],
                fetch_bt,
                dest,
            )
            content = (dest / "pkgs" / "s" / "scan" / "BUILD.bt").read_text(encoding="utf-8")
            self.assertIn('kind = "meta"', content)
            self.assertNotIn("src =", content)
            self.assertNotIn("patches =", content)
            self.assertNotIn('load("//lib/fetch.bt", "https")', content)
            self.assertFalse((dest / "pkgs" / "s" / "scan" / "should-be-omitted.patch").exists())

    def test_mixed_binary_and_meta(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            fetch_bt = tmp_path / "fetch.bt"
            fetch_bt.write_text('def https(url, hash):\n    return None\n', encoding="utf-8")
            dest = tmp_path / "scan"
            make_scan_dir(
                [
                    {
                        "name": "labwc",
                        "version": "0.8.4",
                        "kind": "binary",
                        "license": "GPL-2.0-only",
                    },
                    {
                        "name": "desktop-labwc",
                        "version": "1.0.0",
                        "kind": "meta",
                        "license": "MIT",
                    },
                ],
                fetch_bt,
                dest,
            )
            content = (dest / "pkgs" / "s" / "scan" / "BUILD.bt").read_text(encoding="utf-8")
            self.assertIn('load("//lib/fetch.bt", "https")', content)
            blocks = [b for b in content.split("package(")[1:]]
            self.assertEqual(len(blocks), 2)
            self.assertIn('name = "labwc"', blocks[0])
            self.assertIn("src = https(", blocks[0])
            self.assertIn('name = "desktop-labwc"', blocks[1])
            self.assertIn('kind = "meta"', blocks[1])
            self.assertNotIn("src =", blocks[1])
            self.assertNotIn("patches =", blocks[1])


if __name__ == "__main__":
    unittest.main()
