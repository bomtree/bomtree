#!/usr/bin/env python3
"""Unit tests for SPDX license expression evaluation in postsubmit_cache.py."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
ALLOWLIST_PATH = REPO_ROOT / ".github" / "cache-license-allowlist.txt"

if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from postsubmit_cache import (  # noqa: E402
    build_parser,
    compute_wave,
    is_license_allowed,
    load_allowlist,
    pack_shards,
    probe_cache_hashes,
)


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
        self.assertEqual(len(self.allowlist), 48)

    def test_run_52099118284_allowed_expressions(self) -> None:
        allowed_cases = {
            "zstd": "BSD-3-Clause OR GPL-2.0-only",
            "llvm": "Apache-2.0 WITH LLVM-exception",
            "autoconf-archive": "GPL-3.0-or-later WITH Autoconf-exception-3.0",
            "openjdk": "GPL-2.0-only WITH Classpath-exception-2.0",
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
            "tzdata/byacc/libmodplug/re2c": "LicenseRef-Public-Domain",
        }
        for pkg, expr in allowed_cases.items():
            with self.subTest(pkg=pkg, expr=expr):
                self.assertTrue(is_license_allowed(expr, self.allowset))

    def test_run_52099118284_and_licenseref_still_denied(self) -> None:
        denied_cases = {
            "fdk-aac": "LicenseRef-FDK-AAC",
            "unrar": "LicenseRef-UnRAR",
            "7zip": "LGPL-2.1-or-later AND BSD-3-Clause AND BSD-2-Clause AND LicenseRef-UnRAR",
            "lsof": "LicenseRef-lsof",
            "stunnel": "GPL-2.0-or-later WITH LicenseRef-OpenSSL-exception",
            "npsl": "LicenseRef-NPSL-0.95",
            "gcc-exception": "GPL-2.0-only WITH GCC-exception-3.1",
        }
        for pkg, expr in denied_cases.items():
            with self.subTest(pkg=pkg, expr=expr):
                self.assertFalse(is_license_allowed(expr, self.allowset))


def _node(
    nid: str,
    pkg: str,
    h: str,
    lic: str = "MIT",
    kind: str = "binary",
    build_deps: list[str] | None = None,
    runtime_deps: list[str] | None = None,
) -> dict:
    return {
        "kind": kind,
        "package": pkg,
        "version": "1.0",
        "input_hash": h,
        "license": lic,
        "build_deps": build_deps or [],
        "runtime_deps": runtime_deps or [],
        "features": {},
    }


class TestWavePlanning(unittest.TestCase):
    def setUp(self) -> None:
        self.allow = frozenset({"MIT", "Apache-2.0"})

    def test_direct_and_source_deps(self) -> None:
        nodes = {
            "src1": _node("src1", "src-a", "sha256:s1", lic="MIT", kind="source"),
            "lib": _node("lib", "liba", "sha256:h1", lic="MIT", build_deps=["src1"]),
            "app": _node("app", "appa", "sha256:h2", lic="MIT", runtime_deps=["lib"]),
        }
        w1 = compute_wave(nodes, self.allow, cached_hashes=set(), excluded_failed_hashes=set())
        self.assertEqual([i["package"] for i in w1["ready"]], ["liba"])
        self.assertEqual([i["package"] for i in w1["blocked"]], ["appa"])
        self.assertEqual(w1["remaining_count"], 2)

        w2 = compute_wave(nodes, self.allow, cached_hashes={"sha256:h1"}, excluded_failed_hashes=set())
        self.assertEqual([i["package"] for i in w2["ready"]], ["appa"])
        self.assertEqual(w2["blocked"], [])
        self.assertEqual(w2["remaining_count"], 1)

    def test_transitive_allowlisted_dep_behind_non_allowlisted(self) -> None:
        # app (MIT) -> unrar (LicenseRef-UnRAR) -> libc (MIT)
        nodes = {
            "libc": _node("libc", "libc", "sha256:hc", lic="MIT"),
            "unrar": _node("unrar", "unrar", "sha256:hu", lic="LicenseRef-UnRAR", runtime_deps=["libc"]),
            "app": _node("app", "app", "sha256:ha", lic="MIT", runtime_deps=["unrar"]),
        }
        w1 = compute_wave(nodes, self.allow, cached_hashes=set(), excluded_failed_hashes=set())
        self.assertEqual([i["package"] for i in w1["ready"]], ["libc"])
        self.assertEqual([i["package"] for i in w1["blocked"]], ["app"])
        self.assertEqual(w1["blocked"][0]["blocked_by"], ["sha256:hc"])

        # Once libc is cached, app is ready even though unrar is NOT cached.
        w2 = compute_wave(nodes, self.allow, cached_hashes={"sha256:hc"}, excluded_failed_hashes=set())
        self.assertEqual([i["package"] for i in w2["ready"]], ["app"])
        self.assertEqual(w2["ready_unallowlisted"]["sha256:ha"], ["sha256:hu"])
        self.assertEqual([i["package"] for i in w2["skipped"]], ["unrar"])

    def test_cycle_and_failed_exclusion(self) -> None:
        nodes = {
            "a": _node("a", "pkga", "sha256:a", lic="MIT", build_deps=["b"]),
            "b": _node("b", "pkgb", "sha256:b", lic="LicenseRef-Bad", build_deps=["a"]),
            "ok": _node("ok", "pkgok", "sha256:ok", lic="MIT"),
            "dep_on_ok": _node("dep_on_ok", "pkgdep", "sha256:dep", lic="MIT", runtime_deps=["ok"]),
        }
        w = compute_wave(nodes, self.allow, cached_hashes=set(), excluded_failed_hashes={"sha256:ok"})
        # a traverses through b back to itself (cycle guard ignores start node -> ready).
        self.assertEqual([i["package"] for i in w["ready"]], ["pkga"])
        self.assertEqual([i["package"] for i in w["failed"]], ["pkgok"])
        self.assertEqual([i["package"] for i in w["blocked_by_failed"]], ["pkgdep"])

    def test_deduplicates_identical_input_hashes(self) -> None:
        nodes = {
            "n1": _node("n1", "foo", "sha256:same", lic="MIT"),
            "n2": _node("n2", "foo", "sha256:same", lic="MIT"),
        }
        w = compute_wave(nodes, self.allow, cached_hashes=set(), excluded_failed_hashes=set())
        self.assertEqual(w["total_allowed"], 1)
        self.assertEqual(len(w["ready"]), 1)


class TestPackShards(unittest.TestCase):
    def _items(self, count: int) -> list[dict]:
        return [
            {
                "package": f"pkg-{i:02d}",
                "version": "1.0",
                "ref": f"bomtree#pkg-{i:02d}:1.0",
                "new_input_hash": f"sha256:{i:02d}",
            }
            for i in range(count)
        ]

    def test_empty_and_under_cap(self) -> None:
        self.assertEqual(pack_shards([], 10), [])
        shards = pack_shards(self._items(3), 10)
        self.assertEqual(len(shards), 3)
        self.assertTrue(all(len(s) == 1 for s in shards))

    def test_balanced_and_groups_unallowlisted_deps(self) -> None:
        items = self._items(7)
        dep_map = {
            "sha256:00": ["sha256:u1"],
            "sha256:05": ["sha256:u1"],
            "sha256:01": ["sha256:u2"],
            "sha256:06": ["sha256:u2"],
        }
        shards = pack_shards(items, 3, dep_map)
        self.assertEqual([len(s) for s in shards], [3, 2, 2])
        shard_sets = [{it["package"] for it in s} for s in shards]
        self.assertIn({"pkg-00", "pkg-05"}, shard_sets)
        self.assertIn({"pkg-01", "pkg-06"}, shard_sets)


class TestProbeCacheHashes(unittest.TestCase):
    def test_file_cache_concurrent_probe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real_dir = Path(tmp) / "realisations"
            real_dir.mkdir()
            (real_dir / "aaa.json").write_text("{}", encoding="utf-8")
            (real_dir / "ccc.json").write_text("{}", encoding="utf-8")
            cached, errs = probe_cache_hashes(
                f"file://{tmp}",
                ["sha256:aaa", "sha256:bbb", "sha256:ccc", "sha256:ddd"],
                workers=4,
            )
            self.assertEqual(errs, [])
            self.assertEqual(cached, {"sha256:aaa", "sha256:ccc"})


class TestMergeRoundState(unittest.TestCase):
    def test_merge_round_state_progress_and_stop(self) -> None:
        from postsubmit_cache import cmd_merge_round_state

        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            plan_dir = t / "plans"
            res_dir = t / "results"
            sign_dir = t / "sign"
            plan_dir.mkdir()
            res_dir.mkdir()
            sign_dir.mkdir()
            (plan_dir / "plan-wave-x86_64.json").write_text(
                json.dumps({"total_allowed": 5, "cached_count": 2, "ready_count": 2, "shard_count": 2, "blocked_count": 1}),
                encoding="utf-8",
            )
            (plan_dir / "plan-wave-aarch64.json").write_text(
                json.dumps({"total_allowed": 5, "cached_count": 5, "ready_count": 0, "shard_count": 0, "blocked_count": 0}),
                encoding="utf-8",
            )
            (res_dir / "result-x86_64-00.json").write_text(
                json.dumps({"failed": [{"input_hash": "sha256:bad1"}], "deferred_time": []}),
                encoding="utf-8",
            )
            # Duplicate input_hash across shards must only count once.
            (sign_dir / "sign-push-x86_64.json").write_text(
                json.dumps([{"input_hash": "sha256:ok1"}, {"input_hash": "sha256:ok1"}]),
                encoding="utf-8",
            )
            gh_out = t / "gh_out.txt"
            state_out = t / "state.json"
            failed_dir = t / "failed"
            args = parser.parse_args([
                "merge-round-state",
                "--round", "1",
                "--arches", "x86_64,aarch64",
                "--plan-dir", str(plan_dir),
                "--results-dir", str(res_dir),
                "--sign-dir", str(sign_dir),
                "--out-state", str(state_out),
                "--out-failed-dir", str(failed_dir),
                "--github-output", str(gh_out),
            ])
            self.assertEqual(cmd_merge_round_state(args), 0)
            out_kv = dict(line.split("=", 1) for line in gh_out.read_text().splitlines() if "=" in line)
            self.assertEqual(out_kv["newly_pushed"], "1")
            self.assertEqual(out_kv["remaining_count"], "2")
            self.assertEqual(out_kv["made_progress"], "true")
            self.assertEqual((failed_dir / "failed-x86_64.txt").read_text().strip(), "sha256:bad1")
            state1 = json.loads(state_out.read_text(encoding="utf-8"))
            self.assertIn("sha256:bad1", state1["failed_details"]["x86_64"])
            self.assertEqual(state1["failed_details"]["x86_64"]["sha256:bad1"]["round"], 1)
            self.assertEqual(state1["failed_details"]["x86_64"]["sha256:bad1"]["shard"], "00")

            # Round 2 with zero pushed and zero deferred stops early.
            (sign_dir / "sign-push-x86_64.json").write_text("[]", encoding="utf-8")
            gh_out2 = t / "gh_out2.txt"
            args2 = parser.parse_args([
                "merge-round-state",
                "--round", "2",
                "--arches", "x86_64,aarch64",
                "--prev-state", str(state_out),
                "--plan-dir", str(plan_dir),
                "--results-dir", str(res_dir),
                "--sign-dir", str(sign_dir),
                "--out-state", str(t / "state2.json"),
                "--github-output", str(gh_out2),
            ])
            self.assertEqual(cmd_merge_round_state(args2), 0)
            out_kv2 = dict(line.split("=", 1) for line in gh_out2.read_text().splitlines() if "=" in line)
            self.assertEqual(out_kv2["made_progress"], "false")

    def test_failed_details_persist_and_clear_on_push(self) -> None:
        from postsubmit_cache import cmd_merge_round_state

        parser = build_parser()
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            plan_dir = t / "plans"
            res_dir = t / "results"
            sign_dir = t / "sign"
            plan_dir.mkdir()
            res_dir.mkdir()
            sign_dir.mkdir()
            (plan_dir / "plan-wave-x86_64.json").write_text(
                json.dumps({"total_allowed": 3, "cached_count": 0, "ready_count": 2, "shard_count": 1, "blocked_count": 0}),
                encoding="utf-8",
            )
            (res_dir / "result-x86_64-03.json").write_text(
                json.dumps({
                    "failed": [
                        {
                            "package": "ffmpeg",
                            "version": "7.1.1",
                            "ref": "bomtree#ffmpeg:7.1.1",
                            "input_hash": "sha256:ff1",
                            "stage": "build",
                            "error": "exit 1",
                            "error_tail": "line1\nline2",
                        }
                    ],
                    "deferred_time": [],
                }),
                encoding="utf-8",
            )
            (sign_dir / "sign-push-x86_64.json").write_text("[]", encoding="utf-8")
            state1_path = t / "state1.json"
            args1 = parser.parse_args([
                "merge-round-state",
                "--round", "1",
                "--arches", "x86_64",
                "--plan-dir", str(plan_dir),
                "--results-dir", str(res_dir),
                "--sign-dir", str(sign_dir),
                "--out-state", str(state1_path),
            ])
            self.assertEqual(cmd_merge_round_state(args1), 0)
            s1 = json.loads(state1_path.read_text(encoding="utf-8"))
            detail = s1["failed_details"]["x86_64"]["sha256:ff1"]
            self.assertEqual(detail["package"], "ffmpeg")
            self.assertEqual(detail["version"], "7.1.1")
            self.assertEqual(detail["ref"], "bomtree#ffmpeg:7.1.1")
            self.assertEqual(detail["stage"], "build")
            self.assertEqual(detail["error_tail"], "line1\nline2")
            self.assertEqual(detail["round"], 1)
            self.assertEqual(detail["shard"], "03")

            # Round 2 has no new failure results; detail persists.
            res_dir2 = t / "results2"
            res_dir2.mkdir()
            state2_path = t / "state2.json"
            args2 = parser.parse_args([
                "merge-round-state",
                "--round", "2",
                "--arches", "x86_64",
                "--prev-state", str(state1_path),
                "--plan-dir", str(plan_dir),
                "--results-dir", str(res_dir2),
                "--sign-dir", str(sign_dir),
                "--out-state", str(state2_path),
            ])
            self.assertEqual(cmd_merge_round_state(args2), 0)
            s2 = json.loads(state2_path.read_text(encoding="utf-8"))
            self.assertIn("sha256:ff1", s2["failed_details"]["x86_64"])

            # Round 3 pushes sha256:ff1; both failed_hashes and failed_details are cleared.
            (sign_dir / "sign-push-x86_64.json").write_text(
                json.dumps([{"input_hash": "sha256:ff1"}]),
                encoding="utf-8",
            )
            state3_path = t / "state3.json"
            args3 = parser.parse_args([
                "merge-round-state",
                "--round", "3",
                "--arches", "x86_64",
                "--prev-state", str(state2_path),
                "--plan-dir", str(plan_dir),
                "--results-dir", str(res_dir2),
                "--sign-dir", str(sign_dir),
                "--out-state", str(state3_path),
            ])
            self.assertEqual(cmd_merge_round_state(args3), 0)
            s3 = json.loads(state3_path.read_text(encoding="utf-8"))
            self.assertEqual(s3["failed_hashes"]["x86_64"], [])
            self.assertEqual(s3["failed_details"]["x86_64"], {})


class TestRunBuildStreaming(unittest.TestCase):
    def test_captures_bounded_stderr_tail_and_truncates(self) -> None:
        from postsubmit_cache import MAX_ERROR_TAIL_CHARS, MAX_ERROR_TAIL_LINES, run_build_streaming

        script = (
            "import sys; "
            "print('{\"ok\":true}'); "
            "[sys.stderr.write(f'err-line-{i:03d}\\n') for i in range(60)]; "
            "sys.exit(7)"
        )
        rc, stdout, last_err, tail = run_build_streaming([sys.executable, "-c", script])
        self.assertEqual(rc, 7)
        self.assertEqual(stdout.strip(), '{"ok":true}')
        self.assertEqual(last_err, "err-line-059")
        lines = tail.splitlines()
        self.assertEqual(len(lines), MAX_ERROR_TAIL_LINES)
        self.assertEqual(lines[0], "err-line-020")
        self.assertEqual(lines[-1], "err-line-059")

        long_script = f"import sys; sys.stderr.write('x' * {MAX_ERROR_TAIL_CHARS + 500} + '\\n')"
        rc2, _, _, long_tail = run_build_streaming([sys.executable, "-c", long_script])
        self.assertEqual(rc2, 0)
        self.assertTrue(long_tail.startswith("... (truncated)\n"))
        self.assertEqual(len(long_tail), len("... (truncated)\n") + MAX_ERROR_TAIL_CHARS)


if __name__ == "__main__":
    unittest.main()
