#!/usr/bin/env python3
"""Unit tests for SPDX license expression evaluation in postsubmit_cache.py."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
ALLOWLIST_PATH = REPO_ROOT / ".github" / "cache-license-allowlist.txt"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from postsubmit_cache import is_license_allowed, load_allowlist  # noqa: E402


class TestSpdxLicenseEvaluator(unittest.TestCase):
    def setUp(self) -> None:
        self.base_allow = frozenset(
            {
                "Apache-2.0",
                "Apache-2.0 WITH LLVM-exception",
                "BSD-2-Clause",
                "BSD-3-Clause",
                "GPL-2.0-only",
                "GPL-2.0-or-later",
                "GPL-3.0-or-later",
                "GPL-3.0-or-later WITH Autoconf-exception-3.0",
                "LGPL-2.1-or-later",
                "MIT",
            }
        )

    def test_single_license(self) -> None:
        self.assertTrue(is_license_allowed("MIT", self.base_allow))
        self.assertTrue(is_license_allowed("  Apache-2.0  ", self.base_allow))
        self.assertFalse(is_license_allowed("LicenseRef-FDK-AAC", self.base_allow))
        self.assertFalse(is_license_allowed("Proprietary", self.base_allow))

    def test_and_expressions(self) -> None:
        self.assertTrue(is_license_allowed("MIT AND Apache-2.0", self.base_allow))
        self.assertTrue(
            is_license_allowed("BSD-2-Clause AND BSD-3-Clause AND GPL-2.0-or-later", self.base_allow)
        )
        self.assertFalse(is_license_allowed("MIT AND LicenseRef-UnRAR", self.base_allow))
        self.assertFalse(is_license_allowed("LicenseRef-UnRAR AND MIT", self.base_allow))
        self.assertFalse(
            is_license_allowed(
                "LGPL-2.1-or-later AND BSD-3-Clause AND BSD-2-Clause AND LicenseRef-UnRAR",
                self.base_allow,
            )
        )

    def test_or_expressions(self) -> None:
        self.assertTrue(is_license_allowed("MIT OR LicenseRef-Bad", self.base_allow))
        self.assertTrue(is_license_allowed("LicenseRef-Bad OR Apache-2.0", self.base_allow))
        self.assertTrue(
            is_license_allowed("LicenseRef-A OR LicenseRef-B OR BSD-3-Clause", self.base_allow)
        )
        self.assertFalse(is_license_allowed("LicenseRef-A OR LicenseRef-B", self.base_allow))

    def test_operator_precedence(self) -> None:
        # AND binds tighter than OR: A OR (B AND C)
        self.assertTrue(
            is_license_allowed("LicenseRef-Bad AND MIT OR Apache-2.0", self.base_allow)
        )
        self.assertTrue(
            is_license_allowed("MIT OR LicenseRef-Bad AND LicenseRef-Bad2", self.base_allow)
        )
        self.assertFalse(
            is_license_allowed("(MIT OR LicenseRef-Bad) AND LicenseRef-Bad2", self.base_allow)
        )

    def test_parentheses(self) -> None:
        self.assertTrue(
            is_license_allowed("((MIT AND BSD-3-Clause) OR LicenseRef-Bad)", self.base_allow)
        )
        self.assertTrue(is_license_allowed("(MIT)OR(Apache-2.0)", self.base_allow))
        self.assertTrue(is_license_allowed("(LicenseRef-Bad)OR(MIT)", self.base_allow))
        self.assertFalse(is_license_allowed("(MIT)AND(LicenseRef-Bad)", self.base_allow))

    def test_with_exception(self) -> None:
        self.assertTrue(is_license_allowed("Apache-2.0 WITH LLVM-exception", self.base_allow))
        self.assertTrue(
            is_license_allowed("GPL-3.0-or-later WITH Autoconf-exception-3.0", self.base_allow)
        )
        self.assertTrue(
            is_license_allowed("Apache-2.0   WITH   LLVM-exception", self.base_allow)
        )
        self.assertFalse(
            is_license_allowed("GPL-2.0-or-later WITH LicenseRef-OpenSSL-exception", self.base_allow)
        )
        self.assertFalse(
            is_license_allowed("GPL-2.0-only WITH GCC-exception-3.1", self.base_allow)
        )
        # Chained WITH is invalid SPDX syntax and must fail closed.
        self.assertFalse(
            is_license_allowed("Apache-2.0 WITH LLVM-exception WITH Extra", self.base_allow)
        )

    def test_malformed_fail_closed(self) -> None:
        malformed = [
            "",
            "   ",
            "MIT OR (",
            "(MIT",
            "MIT)",
            "()",
            "MIT AND",
            "OR MIT",
            "AND MIT",
            "MIT Apache-2.0",
            "MIT or Apache-2.0",
            "MIT and Apache-2.0",
            "Apache-2.0 with LLVM-exception",
            "MIT; Apache-2.0",
            "MIT WITH",
            "MIT WITH (",
            "MIT WITH AND",
            "MIT OR AND Apache-2.0",
            "MIT OR LicenseRef-Bad (",
        ]
        for expr in malformed:
            with self.subTest(expr=expr):
                self.assertFalse(is_license_allowed(expr, self.base_allow))


class TestRepoAllowlistIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.allowlist = load_allowlist(ALLOWLIST_PATH)
        cls.allowset = set(cls.allowlist)

    def test_allowlist_entry_count(self) -> None:
        self.assertEqual(len(self.allowlist), 46)

    def test_run_52099118284_allowed_expressions(self) -> None:
        allowed_cases = {
            "zstd": "BSD-3-Clause OR GPL-2.0-only",
            "llvm": "Apache-2.0 WITH LLVM-exception",
            "autoconf-archive": "GPL-3.0-or-later WITH Autoconf-exception-3.0",
            "util-linux": "GPL-2.0-or-later AND LGPL-2.1-or-later AND BSD-3-Clause",
            "perl": "Artistic-1.0-Perl OR GPL-1.0-or-later",
            "xz": "0BSD AND GPL-2.0-or-later",
            "libbsd": "BSD-3-Clause AND BSD-2-Clause AND ISC AND Beerware",
            "manpages": "Linux-man-pages-copyleft AND GPL-2.0-or-later AND BSD-3-Clause AND MIT",
            "ffmpeg": "LGPL-3.0-or-later",
            "nss": "MPL-2.0",
            "zlib": "Zlib",
            "boost": "BSL-1.0",
            "python": "PSF-2.0",
            "openssh": "SSH-OpenSSH",
            "curl": "curl",
            "lmdb": "OLDAP-2.8",
            "qhull": "Qhull",
            "zip": "Info-ZIP",
            "mosquitto": "EPL-2.0 OR BSD-3-Clause",
            "libraw": "LGPL-2.1-only OR CDDL-1.0",
            "dbus": "AFL-2.1 OR GPL-2.0-or-later",
            "e2fsprogs": "GPL-2.0-only AND LGPL-2.0-only",
        }
        for pkg, expr in allowed_cases.items():
            with self.subTest(pkg=pkg, expr=expr):
                self.assertTrue(is_license_allowed(expr, self.allowset))

    def test_run_52099118284_and_licenseref_still_denied(self) -> None:
        denied_cases = {
            "fdk-aac": "LicenseRef-FDK-AAC",
            "unrar": "LicenseRef-UnRAR",
            "7zip": "LGPL-2.1-or-later AND BSD-3-Clause AND BSD-2-Clause AND LicenseRef-UnRAR",
            "byacc/libmodplug/re2c": "LicenseRef-Public-Domain",
            "lsof": "LicenseRef-lsof",
            "stunnel": "GPL-2.0-or-later WITH LicenseRef-OpenSSL-exception",
            "npsl": "LicenseRef-NPSL-0.95",
            "gcc-exception": "GPL-2.0-only WITH GCC-exception-3.1",
        }
        for pkg, expr in denied_cases.items():
            with self.subTest(pkg=pkg, expr=expr):
                self.assertFalse(is_license_allowed(expr, self.allowset))


if __name__ == "__main__":
    unittest.main()
