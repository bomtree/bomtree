#!/usr/bin/env python3
"""Unit tests for presubmit_changed.py."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from presubmit_changed import format_ref, node_enabled_features  # noqa: E402


class TestFormatRef(unittest.TestCase):
    def test_no_features(self) -> None:
        node_empty = {"package": "zlib", "version": "1.3.1", "features": {}}
        node_missing = {"package": "zlib", "version": "1.3.1"}
        self.assertEqual(node_enabled_features(node_empty), [])
        self.assertEqual(node_enabled_features(node_missing), [])
        self.assertEqual(format_ref(node_empty), "bomtree#zlib:1.3.1")
        self.assertEqual(format_ref(node_missing), "bomtree#zlib:1.3.1")

    def test_only_disabled_features(self) -> None:
        node = {
            "package": "nginx",
            "version": "1.27.3",
            "features": {"http3": False, "geoip": False},
        }
        self.assertEqual(node_enabled_features(node), [])
        self.assertEqual(format_ref(node), "bomtree#nginx:1.27.3")

    def test_single_enabled_feature(self) -> None:
        node = {
            "package": "mesa",
            "version": "26.3.3",
            "features": {"llvm": True},
        }
        self.assertEqual(node_enabled_features(node), ["llvm"])
        self.assertEqual(format_ref(node), "bomtree#mesa:26.3.3[llvm]")

    def test_mixed_enabled_and_disabled_features(self) -> None:
        node = {
            "package": "nginx",
            "version": "1.27.3",
            "features": {"http3": True, "geoip": False, "brotli": True},
        }
        self.assertEqual(node_enabled_features(node), ["brotli", "http3"])
        self.assertEqual(format_ref(node), "bomtree#nginx:1.27.3[brotli,http3]")


if __name__ == "__main__":
    unittest.main()
