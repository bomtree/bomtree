#!/usr/bin/env python3
"""Unit tests for daily_failure_issues.py."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from daily_failure_issues import (  # noqa: E402
    GitHubAPIError,
    LABEL_BUG,
    LABEL_DAILY,
    MAX_BODY_CHARS,
    collect_build_failures,
    format_issue_title,
    load_latest_state,
    main,
    parse_issue_title,
    parse_marker,
    reconcile_failures,
    render_issue_body,
)


class FakeGitHubClient:
    def __init__(
        self,
        open_issues: list[dict] | None = None,
        closed_issues: list[dict] | None = None,
        fail_on_create: bool = False,
        fail_on_label: bool = False,
    ) -> None:
        self.open_issues = list(open_issues or [])
        self.closed_issues = list(closed_issues or [])
        self.fail_on_create = fail_on_create
        self.fail_on_label = fail_on_label
        self.ensured_labels: list[str] = []
        self.created: list[dict] = []
        self.updated: list[dict] = []
        self._next_number = 100

    def ensure_label(self, name: str, color: str, description: str) -> None:
        if self.fail_on_label:
            raise GitHubAPIError("POST", "/repos/o/r/labels", 403, "Resource not accessible")
        self.ensured_labels.append(name)

    def list_issues(self, state: str, label: str, max_pages: int | None = None) -> list[dict]:
        if state == "open":
            return list(self.open_issues)
        if state == "closed":
            return list(self.closed_issues)
        return []

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict:
        if self.fail_on_create:
            raise GitHubAPIError("POST", "/repos/o/r/issues", 403, "Forbidden")
        num = self._next_number
        self._next_number += 1
        rec = {"number": num, "title": title, "body": body, "labels": labels}
        self.created.append(rec)
        return rec

    def update_issue(self, number: int, body: str, labels: list[str] | None = None) -> dict:
        rec = {"number": number, "body": body, "labels": labels}
        self.updated.append(rec)
        return rec


def _make_detail(
    pkg: str,
    ver: str,
    ih: str,
    *,
    stage: str = "build",
    rnd: int = 1,
    shard: str = "01",
    ref: str | None = None,
    error: str = "exit 1",
    error_tail: str = "boom",
) -> dict:
    return {
        "package": pkg,
        "version": ver,
        "ref": ref if ref is not None else f"bomtree#{pkg}:{ver}",
        "input_hash": ih,
        "stage": stage,
        "error": error,
        "error_tail": error_tail,
        "round": rnd,
        "shard": shard,
    }


class TestTitleAndMarker(unittest.TestCase):
    def test_title_format_and_parse_round_trip(self) -> None:
        cases = [
            ("bomtree#ffmpeg:7.1.1", "[daily-build-failure] ffmpeg:7.1.1", {"package": "ffmpeg", "version": "7.1.1", "features": ""}),
            ("bomtree#openssl:3.5.0-rc1", "[daily-build-failure] openssl:3.5.0-rc1", {"package": "openssl", "version": "3.5.0-rc1", "features": ""}),
            ("bomtree#nginx:1.27.3[+http3,+quic]", "[daily-build-failure] nginx:1.27.3[+http3,+quic]", {"package": "nginx", "version": "1.27.3", "features": "+http3,+quic"}),
        ]
        for ref, expected_title, expected_parsed in cases:
            with self.subTest(ref=ref):
                title = format_issue_title(ref)
                self.assertEqual(title, expected_title)
                self.assertEqual(parse_issue_title(title), expected_parsed)

    def test_invalid_titles_rejected(self) -> None:
        for bad in [
            "ffmpeg:7.1.1",
            "[daily-build-failure] ffmpeg",
            "[daily-build-failure] ffmpeg:",
            "[daily-build-failure] :1.0",
            "[daily-build-failure] ffmpeg:7.1.1 (aarch64)",
            "[other] ffmpeg:7.1.1",
        ]:
            with self.subTest(title=bad):
                self.assertIsNone(parse_issue_title(bad))

    def test_marker_round_trip_and_body_fence(self) -> None:
        state = {
            "failed_details": {
                "x86_64": {"sha256:aaa": _make_detail("curl", "8.12.1", "sha256:aaa", error_tail="```backticks```\nfail")}
            }
        }
        failure = collect_build_failures(state)[0]
        body = render_issue_body(
            failure=failure,
            commit_sha="deadbeef1234567890",
            repo_slug="bomtree/bomtree",
            run_url="https://github.com/bomtree/bomtree/actions/runs/42",
        )
        self.assertIn("````text", body)
        self.assertLessEqual(len(body), MAX_BODY_CHARS)
        marker = parse_marker(body)
        self.assertIsNotNone(marker)
        assert marker is not None
        self.assertEqual(marker["ref"], "bomtree#curl:8.12.1")
        self.assertEqual(marker["arches"], {"x86_64": "sha256:aaa"})
        self.assertEqual(marker["first_seen_commit"], "deadbeef1234567890")
        self.assertEqual(marker["first_seen_run"], "https://github.com/bomtree/bomtree/actions/runs/42")


class TestCollectAndLoadState(unittest.TestCase):
    def test_load_latest_state_picks_highest_round(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(load_latest_state(root), (None, None))
            (root / "daily-state-r1").mkdir()
            (root / "daily-state-r3").mkdir()
            (root / "daily-state-r2").mkdir()
            (root / "daily-state-r1" / "state.json").write_text(json.dumps({"r": 1}), encoding="utf-8")
            (root / "daily-state-r2" / "state.json").write_text(json.dumps({"r": 2}), encoding="utf-8")
            (root / "daily-state-r3" / "state.json").write_text(json.dumps({"r": 3}), encoding="utf-8")
            rnd, state = load_latest_state(root)
            self.assertEqual(rnd, 3)
            self.assertEqual(state, {"r": 3})

    def test_collect_filters_stage_build_merges_arches_and_sorts(self) -> None:
        state = {
            "failed_details": {
                "x86_64": {
                    "sha256:ffx": _make_detail("ffmpeg", "7.1.1", "sha256:ffx", rnd=2, shard="04"),
                    "sha256:push1": _make_detail("zlib", "1.3.1", "sha256:push1", stage="push", rnd=1),
                    "sha256:allow1": _make_detail("unrar", "7.0", "sha256:allow1", stage="allowlist", rnd=1),
                    "sha256:curlx": _make_detail("curl", "8.12.1", "sha256:curlx", rnd=1, shard="00"),
                },
                "aarch64": {
                    "sha256:ffa": _make_detail("ffmpeg", "7.1.1", "sha256:ffa", rnd=1, shard="02"),
                    "sha256:bza": _make_detail("bzip2", "1.0.8", "sha256:bza", rnd=3, shard="01"),
                },
            }
        }
        failures = collect_build_failures(state)
        self.assertEqual(
            [f["title"] for f in failures],
            [
                "[daily-build-failure] curl:8.12.1",
                "[daily-build-failure] ffmpeg:7.1.1",
                "[daily-build-failure] bzip2:1.0.8",
            ],
        )
        ffmpeg = failures[1]
        self.assertEqual(sorted(ffmpeg["arches"].keys()), ["aarch64", "x86_64"])
        self.assertEqual(ffmpeg["min_round"], 1)


class TestReconcileFailures(unittest.TestCase):
    def test_open_issue_updates_in_place_and_skips_when_unchanged(self) -> None:
        state = {
            "failed_details": {
                "x86_64": {"sha256:ff1": _make_detail("ffmpeg", "7.1.1", "sha256:ff1")},
            }
        }
        failures = collect_build_failures(state)
        initial_body = render_issue_body(
            failures[0],
            commit_sha="111111111111",
            repo_slug="bomtree/bomtree",
            run_url="https://github.com/bomtree/bomtree/actions/runs/1",
        )
        client = FakeGitHubClient(
            open_issues=[{"number": 7, "title": "[daily-build-failure] ffmpeg:7.1.1", "body": initial_body}]
        )

        # Unchanged body -> no PATCH.
        acts_same = reconcile_failures(
            client=client,
            failures=failures,
            commit_sha="111111111111",
            commit_ts=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
            repo_slug="bomtree/bomtree",
            run_url="https://github.com/bomtree/bomtree/actions/runs/1",
            max_issues=0,
        )
        self.assertEqual(acts_same[0]["action"], "unchanged")
        self.assertEqual(client.updated, [])
        self.assertEqual(client.created, [])

        # New run/commit -> updates in place, preserves first_seen_*, ignores max_issues=0.
        acts_upd = reconcile_failures(
            client=client,
            failures=failures,
            commit_sha="222222222222",
            commit_ts=datetime(2026, 12, 28, 13, 0, tzinfo=timezone.utc),
            repo_slug="bomtree/bomtree",
            run_url="https://github.com/bomtree/bomtree/actions/runs/2",
            max_issues=0,
        )
        self.assertEqual(acts_upd[0]["action"], "updated")
        self.assertEqual(len(client.updated), 1)
        self.assertEqual(client.updated[0]["number"], 7)
        marker = parse_marker(client.updated[0]["body"])
        assert marker is not None
        self.assertEqual(marker["first_seen_commit"], "111111111111")
        self.assertEqual(marker["first_seen_run"], "https://github.com/bomtree/bomtree/actions/runs/1")
        self.assertEqual(marker["last_seen_commit"], "222222222222")

    def test_closed_issue_dedup_and_reopen_on_new_hash(self) -> None:
        state = {
            "failed_details": {
                "x86_64": {"sha256:v1": _make_detail("foo", "1.0", "sha256:v1")},
            }
        }
        failures = collect_build_failures(state)
        closed_body = render_issue_body(
            failures[0],
            commit_sha="oldsha",
            repo_slug="bomtree/bomtree",
            run_url="https://example/1",
        )

        # Case 1: closed after commit timestamp -> skip.
        c1 = FakeGitHubClient(
            closed_issues=[{
                "number": 10,
                "title": "[daily-build-failure] foo:1.0",
                "body": closed_body,
                "closed_at": "2026-12-28T15:00:00Z",
            }]
        )
        a1 = reconcile_failures(
            client=c1,
            failures=failures,
            commit_sha="commitsha",
            commit_ts=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
            repo_slug="bomtree/bomtree",
            run_url="https://example/2",
        )
        self.assertEqual(a1[0]["action"], "skipped_closed")
        self.assertEqual(c1.created, [])

        # Case 2: closed before commit timestamp, identical input_hash -> skip.
        c2 = FakeGitHubClient(
            closed_issues=[{
                "number": 11,
                "title": "[daily-build-failure] foo:1.0",
                "body": closed_body,
                "closed_at": "2026-12-27T12:00:00Z",
            }]
        )
        a2 = reconcile_failures(
            client=c2,
            failures=failures,
            commit_sha="commitsha",
            commit_ts=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
            repo_slug="bomtree/bomtree",
            run_url="https://example/2",
        )
        self.assertEqual(a2[0]["action"], "skipped_closed")
        self.assertEqual(c2.created, [])

        # Case 3: closed before commit timestamp, new input_hash -> create new issue.
        new_state = {
            "failed_details": {
                "x86_64": {"sha256:v2": _make_detail("foo", "1.0", "sha256:v2")},
            }
        }
        a3 = reconcile_failures(
            client=c2,
            failures=collect_build_failures(new_state),
            commit_sha="commitsha",
            commit_ts=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
            repo_slug="bomtree/bomtree",
            run_url="https://example/3",
        )
        self.assertEqual(a3[0]["action"], "created")
        self.assertEqual(len(c2.created), 1)
        self.assertEqual(c2.created[0]["labels"], [LABEL_BUG, LABEL_DAILY])

        # Case 4: closed before commit timestamp, newly failing arch added -> create new issue.
        multi_arch_state = {
            "failed_details": {
                "x86_64": {"sha256:v1": _make_detail("foo", "1.0", "sha256:v1")},
                "aarch64": {"sha256:a1": _make_detail("foo", "1.0", "sha256:a1")},
            }
        }
        c4 = FakeGitHubClient(
            closed_issues=[{
                "number": 12,
                "title": "[daily-build-failure] foo:1.0",
                "body": closed_body,
                "closed_at": "2026-12-27T12:00:00Z",
            }]
        )
        a4 = reconcile_failures(
            client=c4,
            failures=collect_build_failures(multi_arch_state),
            commit_sha="commitsha",
            commit_ts=datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc),
            repo_slug="bomtree/bomtree",
            run_url="https://example/4",
        )
        self.assertEqual(a4[0]["action"], "created")
        self.assertEqual(len(c4.created), 1)

    def test_max_issues_cap_orders_by_round_then_ref(self) -> None:
        state = {
            "failed_details": {
                "x86_64": {
                    "h1": _make_detail("zeta", "1.0", "h1", rnd=1),
                    "h2": _make_detail("alpha", "1.0", "h2", rnd=2),
                    "h3": _make_detail("beta", "1.0", "h3", rnd=1),
                }
            }
        }
        client = FakeGitHubClient()
        actions = reconcile_failures(
            client=client,
            failures=collect_build_failures(state),
            commit_sha="abc",
            commit_ts=None,
            repo_slug="bomtree/bomtree",
            run_url="https://example/run",
            max_issues=2,
        )
        self.assertEqual(
            [(a["title"], a["action"]) for a in actions],
            [
                ("[daily-build-failure] beta:1.0", "created"),
                ("[daily-build-failure] zeta:1.0", "created"),
                ("[daily-build-failure] alpha:1.0", "deferred_cap"),
            ],
        )
        self.assertEqual(len(client.created), 2)

    def test_dry_run_performs_no_writes(self) -> None:
        state = {
            "failed_details": {
                "x86_64": {
                    "h1": _make_detail("openpkg", "1.0", "h1"),
                    "h2": _make_detail("newpkg", "2.0", "h2"),
                }
            }
        }
        client = FakeGitHubClient(
            open_issues=[{"number": 5, "title": "[daily-build-failure] openpkg:1.0", "body": "old body"}]
        )
        actions = reconcile_failures(
            client=client,
            failures=collect_build_failures(state),
            commit_sha="abc",
            commit_ts=None,
            repo_slug="bomtree/bomtree",
            run_url="https://example/run",
            dry_run=True,
        )
        self.assertEqual(client.ensured_labels, [])
        self.assertEqual(client.created, [])
        self.assertEqual(client.updated, [])
        self.assertEqual({a["title"]: a["action"] for a in actions}, {
            "[daily-build-failure] newpkg:2.0": "would_create",
            "[daily-build-failure] openpkg:1.0": "would_update",
        })

    def test_cli_missing_states_and_api_error_propagation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            empty_dir = t / "empty"
            empty_dir.mkdir()
            summary = t / "summary.md"
            rc_empty = main([
                "--states-dir", str(empty_dir),
                "--repo", "bomtree/bomtree",
                "--summary", str(summary),
            ])
            self.assertEqual(rc_empty, 0)
            self.assertIn("No daily-state-r*/state.json found", summary.read_text(encoding="utf-8"))

            state_dir = t / "states" / "daily-state-r1"
            state_dir.mkdir(parents=True)
            (state_dir / "state.json").write_text(
                json.dumps({"failed_details": {"x86_64": {"h1": _make_detail("pkg", "1.0", "h1")}}}),
                encoding="utf-8",
            )
            failing_client = FakeGitHubClient(fail_on_create=True)
            with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "tok"}, clear=False):
                with mock.patch("daily_failure_issues.GitHubClient", return_value=failing_client):
                    rc_err = main([
                        "--states-dir", str(t / "states"),
                        "--repo", "bomtree/bomtree",
                        "--commit", "abc",
                    ])
            self.assertEqual(rc_err, 1)


if __name__ == "__main__":
    unittest.main()
