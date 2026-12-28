#!/usr/bin/env python3
"""File and update deduplicated GitHub issues for Tag Daily package build failures."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

TITLE_PREFIX = "[daily-build-failure] "
TITLE_RE = re.compile(
    r"^\[daily-build-failure\] (?P<package>[^:\s\[]+):(?P<version>[^\s\[]+)(?:\[(?P<features>[^\]]+)\])?$"
)
MARKER_PREFIX = "<!-- bomtree-daily-failure: "
MARKER_SUFFIX = " -->"

LABEL_BUG = "bug"
LABEL_DAILY = "daily-build-failure"
LABEL_DAILY_COLOR = "d73a4a"
LABEL_DAILY_DESCRIPTION = "Automated build failure detected by the Tag Daily workflow"

GITHUB_API_BASE = "https://api.github.com"
GITHUB_API_VERSION = "2022-11-28"
HTTP_USER_AGENT = "bomtree-daily-failure-issues/1"
MAX_BODY_CHARS = 60000
CLOSED_ISSUES_MAX_PAGES = 5

_NEXT_LINK_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
_BACKTICK_RUN_RE = re.compile(r"`+")


def strip_repo_prefix(ref: str) -> str:
    raw = (ref or "").strip()
    if "#" in raw:
        return raw.split("#", 1)[1]
    return raw


def format_issue_title(ref: str, package: str = "", version: str = "") -> str:
    clean_ref = strip_repo_prefix(ref)
    if clean_ref:
        return f"{TITLE_PREFIX}{clean_ref}"
    pkg = (package or "").strip()
    ver = (version or "").strip()
    if pkg and ver:
        return f"{TITLE_PREFIX}{pkg}:{ver}"
    return f"{TITLE_PREFIX}{pkg or ver or 'unknown'}"


def parse_issue_title(title: str) -> dict[str, str] | None:
    match = TITLE_RE.match((title or "").strip())
    if not match:
        return None
    return {
        "package": match.group("package"),
        "version": match.group("version"),
        "features": match.group("features") or "",
    }


def parse_marker(body: str) -> dict[str, Any] | None:
    if not body:
        return None
    first_line = body.lstrip().splitlines()[0].strip() if body.lstrip().splitlines() else ""
    if not (first_line.startswith(MARKER_PREFIX) and first_line.endswith(MARKER_SUFFIX)):
        return None
    raw_json = first_line[len(MARKER_PREFIX) : -len(MARKER_SUFFIX)].strip()
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def parse_iso_utc(raw: str) -> datetime | None:
    s = (raw or "").strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolve_commit_timestamp(git_repo: str, commit_sha: str) -> datetime | None:
    sha = (commit_sha or "").strip()
    if not sha:
        return None
    res = subprocess.run(
        ["git", "-C", git_repo, "show", "-s", "--format=%cI", sha],
        text=True,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        return None
    return parse_iso_utc(res.stdout.strip())


def load_latest_state(states_dir: Path) -> tuple[int | None, dict[str, Any] | None]:
    if states_dir.is_file():
        return None, json.loads(states_dir.read_text(encoding="utf-8"))
    if not states_dir.is_dir():
        return None, None
    candidates: list[tuple[int, Path]] = []
    for entry in states_dir.iterdir():
        if not entry.is_dir():
            continue
        m = re.match(r"daily-state-r(\d+)$", entry.name)
        sf = entry / "state.json"
        if m and sf.is_file():
            candidates.append((int(m.group(1)), sf))
    if not candidates:
        direct = states_dir / "state.json"
        if direct.is_file():
            return None, json.loads(direct.read_text(encoding="utf-8"))
        return None, None
    candidates.sort(key=lambda pair: pair[0])
    last_round, state_file = candidates[-1]
    return last_round, json.loads(state_file.read_text(encoding="utf-8"))


def collect_build_failures(state: dict[str, Any]) -> list[dict[str, Any]]:
    details_by_arch = state.get("failed_details") or {}
    grouped: dict[str, dict[str, Any]] = {}

    for arch in sorted(details_by_arch.keys()):
        arch_entries = details_by_arch.get(arch) or {}
        if not isinstance(arch_entries, dict):
            continue
        for raw_hash, entry in sorted(arch_entries.items()):
            if not isinstance(entry, dict):
                continue
            if entry.get("stage") != "build":
                continue
            pkg = str(entry.get("package") or "").strip()
            ver = str(entry.get("version") or "").strip()
            raw_ref = str(entry.get("ref") or "").strip()
            ref = raw_ref if raw_ref else (f"bomtree#{pkg}:{ver}" if pkg and ver else pkg or "unknown")
            input_hash = str(entry.get("input_hash") or raw_hash).strip()
            title = format_issue_title(ref, pkg, ver)
            rec = {
                "arch": arch,
                "package": pkg,
                "version": ver,
                "ref": ref,
                "input_hash": input_hash,
                "stage": "build",
                "error": str(entry.get("error") or ""),
                "error_tail": str(entry.get("error_tail") or ""),
                "round": int(entry.get("round") or 0),
                "shard": str(entry.get("shard") or ""),
            }
            group = grouped.get(title)
            if group is None:
                group = {
                    "title": title,
                    "ref": ref,
                    "package": pkg,
                    "version": ver,
                    "arches": {},
                }
                grouped[title] = group
            prev = group["arches"].get(arch)
            if prev is None or rec["round"] >= prev["round"]:
                group["arches"][arch] = rec

    failures: list[dict[str, Any]] = []
    for group in grouped.values():
        rounds = [r["round"] for r in group["arches"].values() if r["round"] > 0]
        group["min_round"] = min(rounds) if rounds else 0
        failures.append(group)

    failures.sort(key=lambda item: (item["min_round"], item["ref"]))
    return failures


def should_skip_closed_issue(
    closed_issues: list[dict[str, Any]],
    failure: dict[str, Any],
    commit_ts: datetime | None,
) -> tuple[bool, str]:
    current_hashes = {arch: rec["input_hash"] for arch, rec in failure["arches"].items()}
    for issue in closed_issues:
        issue_num = issue.get("number")
        closed_at = parse_iso_utc(str(issue.get("closed_at") or ""))
        if commit_ts is not None and closed_at is not None and closed_at > commit_ts:
            return (
                True,
                f"closed issue #{issue_num} was closed at {closed_at.isoformat()} after commit timestamp {commit_ts.isoformat()}",
            )
        marker = parse_marker(str(issue.get("body") or ""))
        if marker and isinstance(marker.get("arches"), dict):
            prev_arches = marker["arches"]
            if all(prev_arches.get(arch) == ih for arch, ih in current_hashes.items()):
                return (
                    True,
                    f"closed issue #{issue_num} already recorded identical failing input hash(es)",
                )
    return False, ""


def _short_sha(sha: str) -> str:
    return sha[:12] if sha else "-"


def _short_hash(h: str) -> str:
    if not h:
        return "-"
    if ":" in h:
        algo, digest = h.split(":", 1)
        return f"{algo}:{digest[:12]}"
    return h[:12]


def _escape_table_cell(text: str) -> str:
    return re.sub(r"[\r\n]+", " ", text or "").replace("|", "\\|").strip()


def _markdown_fence(text: str) -> str:
    longest = 0
    for match in _BACKTICK_RUN_RE.finditer(text or ""):
        longest = max(longest, len(match.group(0)))
    return "`" * max(3, longest + 1)


def _format_commit_cell(repo_slug: str, sha: str) -> str:
    if not sha:
        return "-"
    short = _short_sha(sha)
    if repo_slug:
        return f"[`{short}`](https://github.com/{repo_slug}/commit/{sha})"
    return f"`{short}`"


def _format_run_cell(run_url: str) -> str:
    if not run_url:
        return "-"
    return f"[Workflow run]({run_url})"


def _build_body_with_tails(
    marker_line: str,
    header_lines: list[str],
    failure: dict[str, Any],
    tail_limit: int,
) -> str:
    lines = [marker_line, "", *header_lines]
    tail_sections: list[str] = []
    for arch in sorted(failure["arches"].keys()):
        tail = failure["arches"][arch].get("error_tail") or ""
        if not tail:
            continue
        if tail_limit <= 0:
            shown = "(omitted to fit GitHub issue body limit; see workflow logs)"
        elif len(tail) > tail_limit:
            shown = "... (truncated)\n" + tail[-tail_limit:]
        else:
            shown = tail
        fence = _markdown_fence(shown)
        tail_sections.extend(
            [
                f"<details><summary>Build stderr tail (<code>{arch}</code>)</summary>",
                "",
                f"{fence}text",
                shown,
                fence,
                "",
                "</details>",
                "",
            ]
        )
    if tail_sections:
        lines.extend(["### Build Output", "", *tail_sections])
    return "\n".join(lines).rstrip() + "\n"


def render_issue_body(
    failure: dict[str, Any],
    commit_sha: str,
    repo_slug: str,
    run_url: str,
    existing_marker: dict[str, Any] | None = None,
) -> str:
    prev = existing_marker or {}
    first_seen_commit = str(prev.get("first_seen_commit") or commit_sha or "")
    first_seen_run = str(prev.get("first_seen_run") or run_url or "")

    arch_hashes = {arch: failure["arches"][arch]["input_hash"] for arch in sorted(failure["arches"].keys())}
    marker = {
        "arches": arch_hashes,
        "first_seen_commit": first_seen_commit,
        "first_seen_run": first_seen_run,
        "last_seen_commit": commit_sha or "",
        "package": failure["package"],
        "ref": failure["ref"],
        "version": failure["version"],
    }
    marker_line = f"{MARKER_PREFIX}{json.dumps(marker, sort_keys=True, separators=(',', ':'))}{MARKER_SUFFIX}"

    arches_list = ", ".join(f"`{a}`" for a in sorted(failure["arches"].keys()))
    header_lines = [
        f"The `Tag Daily` workflow failed to build `{failure['ref']}` on {arches_list}.",
        "",
        "| Field | Value |",
        "| --- | --- |",
        f"| Package ref | `{failure['ref']}` |",
        f"| Failing architectures | {arches_list} |",
        f"| Latest commit | {_format_commit_cell(repo_slug, commit_sha)} |",
        f"| Latest run | {_format_run_cell(run_url)} |",
        f"| First seen commit | {_format_commit_cell(repo_slug, first_seen_commit)} |",
        f"| First seen run | {_format_run_cell(first_seen_run)} |",
        "",
        "### Failures by Architecture",
        "",
        "| Arch | Input Hash | Round / Shard | Error |",
        "| --- | --- | --- | --- |",
    ]
    for arch in sorted(failure["arches"].keys()):
        rec = failure["arches"][arch]
        round_shard = f"r{rec['round']}" + (f" / shard `{rec['shard']}`" if rec["shard"] else "")
        err = _escape_table_cell(rec["error"])
        if len(err) > 240:
            err = err[:237] + "..."
        header_lines.append(f"| `{arch}` | `{_short_hash(rec['input_hash'])}` | {round_shard} | {err} |")

    header_lines.extend(
        [
            "",
            "### Reproduce locally",
            "",
            "```bash",
        ]
    )
    for arch in sorted(failure["arches"].keys()):
        header_lines.append(f"bomtree build --target {arch} {failure['ref']}")
    header_lines.extend(["```", ""])

    body = _build_body_with_tails(marker_line, header_lines, failure, tail_limit=4096)
    if len(body) > MAX_BODY_CHARS:
        num_arches = max(1, len(failure["arches"]))
        overhead = len(_build_body_with_tails(marker_line, header_lines, failure, tail_limit=0))
        budget = max(0, (MAX_BODY_CHARS - overhead) // num_arches - 64)
        body = _build_body_with_tails(marker_line, header_lines, failure, tail_limit=budget)
    if len(body) > MAX_BODY_CHARS:
        body = body[: MAX_BODY_CHARS - 64].rstrip() + "\n\n*(truncated)*\n"
    return body


class GitHubAPIError(RuntimeError):
    def __init__(self, method: str, url: str, status: int, body: str) -> None:
        super().__init__(f"GitHub API {method} {url} failed with HTTP {status}: {body[:500]}")
        self.method = method
        self.url = url
        self.status = status
        self.body = body


class GitHubClient:
    def __init__(self, repo: str, token: str, api_base: str = GITHUB_API_BASE) -> None:
        self.repo = repo
        self.token = token
        self.api_base = api_base.rstrip("/")

    def _request(
        self,
        method: str,
        path_or_url: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, Any, dict[str, str]]:
        url = path_or_url if path_or_url.startswith("http") else f"{self.api_base}{path_or_url}"
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": GITHUB_API_VERSION,
            "User-Agent": HTTP_USER_AGENT,
        }
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else None
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, parsed, resp_headers
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise GitHubAPIError(method, url, exc.code, err_body) from exc

    def ensure_label(self, name: str, color: str, description: str) -> None:
        try:
            self._request(
                "POST",
                f"/repos/{self.repo}/labels",
                {"name": name, "color": color, "description": description},
            )
        except GitHubAPIError as exc:
            if exc.status == 422 and "already_exists" in exc.body:
                return
            raise

    def list_issues(
        self,
        state: str,
        label: str,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        query = urllib.parse.urlencode(
            {
                "state": state,
                "labels": label,
                "sort": "updated",
                "direction": "desc",
                "per_page": "100",
            }
        )
        next_url: str | None = f"/repos/{self.repo}/issues?{query}"
        items: list[dict[str, Any]] = []
        pages = 0
        while next_url:
            if max_pages is not None and pages >= max_pages:
                break
            _, data, resp_headers = self._request("GET", next_url)
            pages += 1
            if not isinstance(data, list) or not data:
                break
            for item in data:
                if isinstance(item, dict) and "pull_request" not in item:
                    items.append(item)
            link_header = resp_headers.get("link", "")
            m = _NEXT_LINK_RE.search(link_header)
            next_url = m.group(1) if m else None
        return items

    def create_issue(self, title: str, body: str, labels: list[str]) -> dict[str, Any]:
        _, data, _ = self._request(
            "POST",
            f"/repos/{self.repo}/issues",
            {"title": title, "body": body, "labels": labels},
        )
        return data if isinstance(data, dict) else {}

    def update_issue(self, number: int, body: str, labels: list[str] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"body": body}
        if labels is not None:
            payload["labels"] = labels
        _, data, _ = self._request(
            "PATCH",
            f"/repos/{self.repo}/issues/{number}",
            payload,
        )
        return data if isinstance(data, dict) else {}


def _append_summary(path: str | None, lines: list[str]) -> None:
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def reconcile_failures(
    client: GitHubClient | None,
    failures: list[dict[str, Any]],
    commit_sha: str,
    commit_ts: datetime | None,
    repo_slug: str,
    run_url: str,
    max_issues: int = 20,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    if not failures:
        return actions

    open_issues: list[dict[str, Any]] = []
    closed_issues: list[dict[str, Any]] = []
    if client is not None:
        if not dry_run:
            client.ensure_label(LABEL_DAILY, LABEL_DAILY_COLOR, LABEL_DAILY_DESCRIPTION)
        open_issues = client.list_issues(state="open", label=LABEL_DAILY, max_pages=None)
        closed_issues = client.list_issues(
            state="closed",
            label=LABEL_DAILY,
            max_pages=CLOSED_ISSUES_MAX_PAGES,
        )

    open_by_title: dict[str, dict[str, Any]] = {}
    for issue in open_issues:
        t = str(issue.get("title") or "").strip()
        if t and t not in open_by_title:
            open_by_title[t] = issue

    closed_by_title: dict[str, list[dict[str, Any]]] = {}
    for issue in closed_issues:
        t = str(issue.get("title") or "").strip()
        if t:
            closed_by_title.setdefault(t, []).append(issue)

    created_count = 0
    for failure in failures:
        title = failure["title"]
        arches = ", ".join(sorted(failure["arches"].keys()))
        open_match = open_by_title.get(title)
        if open_match is not None:
            issue_num = int(open_match["number"])
            existing_body = str(open_match.get("body") or "")
            existing_marker = parse_marker(existing_body)
            new_body = render_issue_body(
                failure=failure,
                commit_sha=commit_sha,
                repo_slug=repo_slug,
                run_url=run_url,
                existing_marker=existing_marker,
            )
            if existing_body == new_body:
                actions.append(
                    {
                        "title": title,
                        "arches": arches,
                        "action": "unchanged",
                        "issue": f"#{issue_num}",
                        "reason": "already open with identical body",
                    }
                )
                continue
            if not dry_run:
                assert client is not None
                client.update_issue(issue_num, new_body)
            actions.append(
                {
                    "title": title,
                    "arches": arches,
                    "action": "would_update" if dry_run else "updated",
                    "issue": f"#{issue_num}",
                    "reason": "updated open issue in-place",
                }
            )
            continue

        skip_closed, reason = should_skip_closed_issue(
            closed_by_title.get(title, []),
            failure,
            commit_ts,
        )
        if skip_closed:
            actions.append(
                {
                    "title": title,
                    "arches": arches,
                    "action": "skipped_closed",
                    "issue": "-",
                    "reason": reason,
                }
            )
            continue

        if max_issues >= 0 and created_count >= max_issues:
            actions.append(
                {
                    "title": title,
                    "arches": arches,
                    "action": "deferred_cap",
                    "issue": "-",
                    "reason": f"reached max-issues cap ({max_issues})",
                }
            )
            continue

        new_body = render_issue_body(
            failure=failure,
            commit_sha=commit_sha,
            repo_slug=repo_slug,
            run_url=run_url,
            existing_marker=None,
        )
        created_count += 1
        if dry_run:
            actions.append(
                {
                    "title": title,
                    "arches": arches,
                    "action": "would_create",
                    "issue": "(new)",
                    "reason": "no matching open issue",
                }
            )
        else:
            assert client is not None
            created = client.create_issue(
                title=title,
                body=new_body,
                labels=[LABEL_BUG, LABEL_DAILY],
            )
            num = created.get("number")
            actions.append(
                {
                    "title": title,
                    "arches": arches,
                    "action": "created",
                    "issue": f"#{num}" if num else "(new)",
                    "reason": "created new issue",
                }
            )

    return actions


def write_summary(
    path: str | None,
    last_round: int | None,
    failures: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    dry_run: bool,
    note: str = "",
) -> None:
    lines = ["### Build Failure Issues", ""]
    if dry_run:
        lines.append("- **Mode:** `dry-run` (no GitHub issues created or modified)")
    if last_round is not None:
        lines.append(f"- **State round:** {last_round}")
    lines.append(f"- **Failing package versions (`stage == \"build\"`):** {len(failures)}")
    if note:
        lines.append(f"- **Status:** {note}")
    lines.append("")
    if actions:
        lines.extend(
            [
                "| Title | Arches | Action | Issue | Detail |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for act in actions:
            lines.append(
                f"| `{act['title']}` | {act['arches']} | `{act['action']}` | "
                f"{act['issue']} | {_escape_table_cell(act['reason'])} |"
            )
        lines.append("")
    _append_summary(path, lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--states-dir", required=True, help="directory containing daily-state-r*/state.json")
    parser.add_argument("--repo", required=True, help="GitHub repository slug (owner/repo)")
    parser.add_argument("--git-repo", default=".", help="local git checkout used to resolve commit timestamp")
    parser.add_argument("--commit", default="", help="candidate commit SHA")
    parser.add_argument("--commit-timestamp", default="", help="optional ISO-8601 commit timestamp override")
    parser.add_argument("--run-url", default="", help="GitHub Actions workflow run URL")
    parser.add_argument(
        "--max-issues",
        type=int,
        default=20,
        help="maximum number of new issues to create per run (default: 20)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="preview issue actions without calling mutating GitHub API endpoints",
    )
    parser.add_argument("--summary", default="", help="optional path to append Markdown summary")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    states_dir = Path(args.states_dir)
    last_round, state = load_latest_state(states_dir)
    if state is None:
        msg = "No daily-state-r*/state.json found; skipping build failure issue reporting."
        print(msg)
        write_summary(args.summary or None, last_round, [], [], args.dry_run, note=msg)
        return 0

    failures = collect_build_failures(state)
    if not failures:
        msg = "No stage=build package failures recorded."
        print(msg)
        write_summary(args.summary or None, last_round, [], [], args.dry_run, note=msg)
        return 0

    commit_ts = (
        parse_iso_utc(args.commit_timestamp)
        if args.commit_timestamp
        else resolve_commit_timestamp(args.git_repo, args.commit)
    )

    token = os.environ.get("GITHUB_TOKEN", "").strip()
    client: GitHubClient | None = None
    if token:
        client = GitHubClient(repo=args.repo, token=token)
    elif not args.dry_run:
        sys.stderr.write("error: GITHUB_TOKEN is required when --dry-run is not set\n")
        return 1
    else:
        print("warning: GITHUB_TOKEN not set in --dry-run mode; previewing without existing GitHub issues")

    try:
        actions = reconcile_failures(
            client=client,
            failures=failures,
            commit_sha=args.commit,
            commit_ts=commit_ts,
            repo_slug=args.repo,
            run_url=args.run_url,
            max_issues=args.max_issues,
            dry_run=args.dry_run,
        )
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"error: failed to reconcile daily build failure issues: {exc}\n")
        return 1

    counts: dict[str, int] = {}
    for act in actions:
        counts[act["action"]] = counts.get(act["action"], 0) + 1
    summary_parts = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    print(f"build failure issues processed ({len(failures)} failing package version(s)): {summary_parts}")
    write_summary(args.summary or None, last_round, failures, actions, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
