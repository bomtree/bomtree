#!/usr/bin/env python3
"""Compare CVEs in packages changed by a PR and fail on new HIGH/CRITICAL CVEs.

Outputs:
  - Optional JSON diff report (--out-json)
  - Optional Markdown PR comment with sticky marker (--out-comment)
  - Optional Markdown step summary appended to --summary

Exit codes:
  - 0: no new HIGH/CRITICAL CVEs introduced (or no changed packages)
  - 1: one or more new HIGH/CRITICAL CVEs introduced
"""

from __future__ import annotations

import argparse
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

COMMENT_MARKER = "<!-- bomtree-cve-presubmit -->"
MAX_COMMENT_ROWS = 100
SEVERITY_ORDER = {
    "CRITICAL": 0,
    "HIGH": 1,
    "MEDIUM": 2,
    "LOW": 3,
    "UNKNOWN": 4,
}


def run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if check and res.returncode != 0:
        sys.stderr.write(f"error: command failed ({res.returncode}): {' '.join(cmd)}\n")
        if res.stdout:
            sys.stderr.write(res.stdout)
            if not res.stdout.endswith("\n"):
                sys.stderr.write("\n")
        if res.stderr:
            sys.stderr.write(res.stderr)
            if not res.stderr.endswith("\n"):
                sys.stderr.write("\n")
        sys.exit(res.returncode or 1)
    return res


def resolve_commit(repo: str, rev: str) -> str:
    return run(["git", "-C", repo, "rev-parse", "--verify", f"{rev}^{{commit}}"]).stdout.strip()


def export_tree(repo: str, sha: str, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    res = subprocess.run(
        ["git", "-C", repo, "archive", "--format=tar", sha],
        capture_output=True,
    )
    if res.returncode != 0:
        sys.stderr.write(f"error: git archive {sha} failed:\n{res.stderr.decode('utf-8', 'replace')}\n")
        sys.exit(res.returncode or 1)
    with tarfile.open(fileobj=io.BytesIO(res.stdout), mode="r:") as tf:
        tf.extractall(dest)


def list_packages(bomtree_bin: str, repo_dir: Path) -> list[dict]:
    res = run([bomtree_bin, "cve-check", "--list-packages", "--json", "--repo-dir", str(repo_dir)])
    data = json.loads(res.stdout)
    return data if isinstance(data, list) else []


def changed_files_between(repo: str, base_sha: str, head_sha: str) -> set[str]:
    res = run(["git", "-C", repo, "diff", "--name-only", base_sha, head_sha])
    return {line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()}


def starlark_str(val: str) -> str:
    return json.dumps(val, ensure_ascii=False)


def make_scan_dir(pkgs: list[dict], fetch_bt_src: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    (dest_dir / "REPO.bt").write_text('name = "bomtree"\n', encoding="utf-8")
    lib_dir = dest_dir / "lib"
    lib_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(fetch_bt_src, lib_dir / "fetch.bt")

    build_dir = dest_dir / "pkgs" / "s" / "scan"
    build_dir.mkdir(parents=True, exist_ok=True)

    has_non_meta = any((p.get("kind") or "binary") != "meta" for p in pkgs)
    lines = ['load("//lib/fetch.bt", "https")', ""] if has_non_meta else []
    for idx, p in enumerate(pkgs):
        kind = p.get("kind") or "binary"
        is_meta = kind == "meta"
        lic = p.get("license") or "UNKNOWN"
        lines.append("package(")
        lines.append(f"    name = {starlark_str(p['name'])},")
        lines.append(f"    version = {starlark_str(p['version'])},")
        lines.append(f"    kind = {starlark_str(kind)},")
        lines.append(f"    license = {starlark_str(lic)},")
        if p.get("purl"):
            lines.append(f"    purl = {starlark_str(p['purl'])},")
        if p.get("homepage"):
            lines.append(f"    homepage = {starlark_str(p['homepage'])},")
        touch_names = []
        if not is_meta:
            patches = list(p.get("patches") or [])
            patched_cves = list(p.get("patched_cves") or [])
            if patched_cves:
                fixes_list = ", ".join(starlark_str(cid) for cid in patched_cves)
                if patches:
                    first_patch = patches[0]
                    rest_patches = patches[1:]
                    entries_expr = [f"patch({starlark_str(first_patch)}, fixes = [{fixes_list}])"]
                    entries_expr.extend(starlark_str(name) for name in rest_patches)
                    touch_names = patches
                else:
                    entries_expr = [f'patch("cve-fixes.patch", fixes = [{fixes_list}])']
                    touch_names = ["cve-fixes.patch"]
                lines.append(f"    patches = [{', '.join(entries_expr)}],")
            elif patches:
                patch_list = ", ".join(starlark_str(name) for name in patches)
                lines.append(f"    patches = [{patch_list}],")
                touch_names = patches
        if touch_names:
            build_dir_resolved = build_dir.resolve()
            for name in touch_names:
                if not isinstance(name, str) or not name or name.startswith("/") or "\\" in name:
                    continue
                target = (build_dir / name).resolve()
                if build_dir_resolved in target.parents:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.touch()
        if p.get("ignored_cves"):
            lines.append("    ignored_cves = {")
            for cid, reason in sorted(p["ignored_cves"].items()):
                lines.append(f"        {starlark_str(cid)}: {starlark_str(reason)},")
            lines.append("    },")
        if not is_meta:
            lines.append(
                f'    src = https(url = "https://example.invalid/scan-{idx}", hash = "sha256:{"0" * 64}"),'
            )
        lines.append(")")
        lines.append("")

    (build_dir / "BUILD.bt").write_text("\n".join(lines), encoding="utf-8")


def run_cve_scan(bomtree_bin: str, scan_dir: Path, feed_args: list[str]) -> dict:
    cmd = [bomtree_bin, "cve-check", "--repo-dir", str(scan_dir), "--json", *feed_args]
    res = run(cmd)
    return json.loads(res.stdout)


def normalize_severity(severity: str | None, score: float | int | None) -> str:
    sev = (severity or "").strip().upper()
    if sev in SEVERITY_ORDER:
        return sev
    if score is not None:
        try:
            s = float(score)
        except (TypeError, ValueError):
            s = 0.0
        if s >= 9.0:
            return "CRITICAL"
        if s >= 7.0:
            return "HIGH"
        if s >= 4.0:
            return "MEDIUM"
        if s > 0:
            return "LOW"
    return "UNKNOWN"


def md_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def truncate(text: str, limit: int = 120) -> str:
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 3].rstrip() + "..."


def detect_changes(
    base_pkgs: list[dict],
    head_pkgs: list[dict],
    changed_files: set[str],
) -> tuple[set[str], set[tuple[str, str]], list[str]]:
    base_by_nvk: dict[tuple[str, str, str], dict] = {}
    base_versions_by_name: dict[str, list[str]] = {}
    for p in base_pkgs:
        nvk = (p["name"], p["version"], p.get("kind") or "binary")
        base_by_nvk[nvk] = p
        base_versions_by_name.setdefault(p["name"], []).append(p["version"])

    head_by_name: dict[str, list[dict]] = {}
    for p in head_pkgs:
        head_by_name.setdefault(p["name"], []).append(p)

    changed_pkg_names: set[str] = set()
    changed_head_pkgs: set[tuple[str, str]] = set()
    added_or_meta_by_name: dict[str, list[dict]] = {}

    for p in head_pkgs:
        name = p["name"]
        ver = p["version"]
        kind = p.get("kind") or "binary"
        nvk = (name, ver, kind)
        prev = base_by_nvk.get(nvk)
        if prev is None:
            changed_pkg_names.add(name)
            changed_head_pkgs.add((name, ver))
            added_or_meta_by_name.setdefault(name, []).append(p)
        elif (
            prev.get("purl", ""),
            prev.get("homepage", ""),
            tuple(prev.get("patches") or ()),
            tuple(prev.get("patched_cves") or ()),
            prev.get("ignored_cves") or {},
        ) != (
            p.get("purl", ""),
            p.get("homepage", ""),
            tuple(p.get("patches") or ()),
            tuple(p.get("patched_cves") or ()),
            p.get("ignored_cves") or {},
        ):
            changed_pkg_names.add(name)
            changed_head_pkgs.add((name, ver))
            added_or_meta_by_name.setdefault(name, []).append(p)

    # Also catch in-place recipe or patch edits where version/metadata didn't change.
    for p in head_pkgs:
        fp = (p.get("file_path") or "").replace("\\", "/")
        pkg_dir_prefix = Path(fp).parent.as_posix() + "/" if fp else ""
        patch_changed = bool(pkg_dir_prefix) and any(
            cf.startswith(pkg_dir_prefix) and cf.endswith(".patch") for cf in changed_files
        )
        if fp and (fp in changed_files or patch_changed):
            name = p["name"]
            changed_pkg_names.add(name)
            if name not in added_or_meta_by_name:
                changed_head_pkgs.add((name, p["version"]))

    # Build human-readable summaries of changed packages.
    summary_lines: list[str] = []
    for name in sorted(changed_pkg_names):
        base_vers = sorted(set(base_versions_by_name.get(name, [])))
        head_vers = sorted(set(p["version"] for p in head_by_name.get(name, [])))
        if not base_vers:
            summary_lines.append(f"`{name}`: {', '.join(head_vers)} (new)")
        elif name in added_or_meta_by_name:
            added_vers = sorted(set(p["version"] for p in added_or_meta_by_name[name]))
            if base_vers != head_vers:
                summary_lines.append(f"`{name}`: {', '.join(base_vers)} → {', '.join(head_vers)}")
            else:
                summary_lines.append(f"`{name}`: {', '.join(added_vers)} (metadata updated)")
        else:
            summary_lines.append(f"`{name}`: {', '.join(head_vers)} (modified)")

    return changed_pkg_names, changed_head_pkgs, summary_lines


def dedup_packages(pkgs: list[dict]) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    out: list[dict] = []
    for p in pkgs:
        key = (p["name"], p["version"])
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def format_markdown(
    *,
    base_sha: str,
    head_sha: str,
    pkg_summaries: list[str],
    entries: list[dict],
    blocking_count: int,
    new_count: int,
    preexisting_count: int,
    resolved: list[tuple[str, str]],
    cves_scanned: int,
    feed_sources: list[str],
    failed: bool,
    include_marker: bool,
    patched_cves_declared: list[tuple[str, str, list[str]]] | None = None,
    ignored: list[dict] | None = None,
) -> str:
    status = "FAIL" if failed else "PASS"
    lines: list[str] = []
    if include_marker:
        lines.append(COMMENT_MARKER)
    lines.append(f"### CVE Presubmit: {status}")
    lines.append("")
    lines.append(f"- **Range:** `{base_sha[:12]}` → `{head_sha[:12]}` ({cves_scanned} CVEs scanned)")
    if pkg_summaries:
        lines.append(f"- **Changed packages ({len(pkg_summaries)}):** " + "; ".join(pkg_summaries))
    if patched_cves_declared:
        parts = [
            f"`{pkg}:{ver}`: " + ", ".join(f"`{cid}`" for cid in cves)
            for pkg, ver, cves in patched_cves_declared
        ]
        lines.append("- **Patched CVEs declared:** " + "; ".join(parts))
    lines.append(f"- **Blocking (new HIGH/CRITICAL):** {blocking_count}")
    lines.append(f"- **CVEs in changed packages:** {len(entries)} total ({new_count} new, {preexisting_count} pre-existing)")
    if ignored:
        lines.append(f"- **Ignored CVEs (justified):** {len(ignored)}")
    if resolved:
        lines.append(f"- **Resolved CVEs:** {len(resolved)}")
    if feed_sources:
        lines.append(f"- **Feed:** {', '.join(f'`{s}`' for s in feed_sources)}")
    lines.append("")

    if not entries:
        lines.append("No CVEs found in changed packages.")
    else:
        if failed:
            lines.append("This PR introduces new **HIGH** or **CRITICAL** CVE(s) not present in the base branch.")
        else:
            lines.append("No new **HIGH** or **CRITICAL** CVEs introduced by this PR.")
        lines.append("")
        lines.append("| Status | Severity | CVE | Package | Affected Range | Summary |")
        lines.append("| --- | --- | --- | --- | --- | --- |")

        display_entries = entries[:MAX_COMMENT_ROWS]
        for e in display_entries:
            if e["blocking"]:
                st = "**NEW (blocking)**"
            elif e["new"]:
                st = "NEW"
            else:
                st = "Pre-existing"
            sev_label = e["severity"]
            if e.get("score"):
                sev_label = f"{sev_label} ({e['score']:.1f})"
            cve_id = e["cve_id"]
            cve_link = f"[{cve_id}](https://www.cve.org/CVERecord?id={cve_id})"
            pkg_label = f"`{e['package']}:{e['version']}`"
            rng = md_escape(e.get("affected_range") or "-")
            summary = md_escape(truncate(e.get("summary") or "-"))
            lines.append(f"| {st} | {sev_label} | {cve_link} | {pkg_label} | {rng} | {summary} |")

        if len(entries) > MAX_COMMENT_ROWS:
            lines.append("")
            lines.append(
                f"*Showing first {MAX_COMMENT_ROWS} of {len(entries)} CVEs. "
                "See the uploaded `cve-presubmit-report` artifact for the full list.*"
            )

    if ignored:
        lines.append("")
        lines.append("#### Ignored CVEs")
        lines.append("")
        lines.append("| Severity | CVE | Package | Justification |")
        lines.append("| --- | --- | --- | --- |")
        for e in ignored[:MAX_COMMENT_ROWS]:
            sev_label = e["severity"]
            if e.get("score"):
                sev_label = f"{sev_label} ({e['score']:.1f})"
            cve_id = e["cve_id"]
            cve_link = f"[{cve_id}](https://www.cve.org/CVERecord?id={cve_id})"
            pkg_label = f"`{e['package']}:{e['version']}`"
            reason = md_escape(e.get("ignore_reason") or "-")
            lines.append(f"| {sev_label} | {cve_link} | {pkg_label} | {reason} |")

    if resolved:
        lines.append("")
        resolved_preview = ", ".join(f"`{pkg}`: `{cid}`" for pkg, cid in resolved[:20])
        suffix = f" (+{len(resolved) - 20} more)" if len(resolved) > 20 else ""
        lines.append(f"**Resolved vs base:** {resolved_preview}{suffix}")

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="path to bomtree git repository")
    parser.add_argument("--base", required=True, help="base git revision or SHA")
    parser.add_argument("--head", required=True, help="head git revision or SHA")
    parser.add_argument("--bomtree", required=True, help="path to bomtree binary")
    parser.add_argument("--feed-dir", help="optional local CVE JSON 5.0 directory")
    parser.add_argument("--feed-zip", help="optional local CVE JSON 5.0 zip file")
    parser.add_argument("--feed-url", help="optional custom CVE JSON 5.0 zip URL")
    parser.add_argument("--delta", action="store_true", help="use daily delta CVE feed instead of full archive")
    parser.add_argument("--out-json", help="optional path to write JSON diff report")
    parser.add_argument("--out-comment", help="optional path to write Markdown PR comment")
    parser.add_argument("--summary", help="optional path to append Markdown summary")
    args = parser.parse_args()

    repo = os.path.abspath(args.repo)
    bomtree_bin = os.path.abspath(args.bomtree)

    base_sha = resolve_commit(repo, args.base)
    head_sha = resolve_commit(repo, args.head)

    feed_args: list[str] = []
    if args.feed_dir:
        feed_args.extend(["--feed-dir", os.path.abspath(args.feed_dir)])
    if args.feed_zip:
        feed_args.extend(["--feed-zip", os.path.abspath(args.feed_zip)])
    if args.feed_url:
        feed_args.extend(["--feed-url", args.feed_url])
    if args.delta:
        feed_args.append("--delta")

    with tempfile.TemporaryDirectory(prefix="bomtree-cve-presubmit-") as tmp:
        tmp_path = Path(tmp)
        base_dir = tmp_path / "base"
        head_dir = tmp_path / "head"
        export_tree(repo, base_sha, base_dir)
        export_tree(repo, head_sha, head_dir)

        base_pkgs = list_packages(bomtree_bin, base_dir)
        head_pkgs = list_packages(bomtree_bin, head_dir)
        changed_files = changed_files_between(repo, base_sha, head_sha)

        changed_pkg_names, changed_head_pkgs, pkg_summaries = detect_changes(
            base_pkgs, head_pkgs, changed_files
        )

        if not changed_head_pkgs:
            print("No changed packages detected; skipping CVE check.")
            report = {
                "base_sha": base_sha,
                "head_sha": head_sha,
                "changed_packages": [],
                "cves_scanned": 0,
                "feed_sources": [],
                "blocking_count": 0,
                "new_count": 0,
                "preexisting_count": 0,
                "resolved": [],
                "failed": False,
                "matches": [],
            }
            if args.out_json:
                Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
                Path(args.out_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
            if args.summary:
                with open(args.summary, "a", encoding="utf-8") as fh:
                    fh.write("### CVE Presubmit\n\nNo changed packages — CVE check skipped.\n\n")
            return 0

        fetch_bt = head_dir / "lib" / "fetch.bt"
        if not fetch_bt.is_file():
            fetch_bt = base_dir / "lib" / "fetch.bt"

        base_subset = [p for p in base_pkgs if p["name"] in changed_pkg_names]
        head_subset = [p for p in head_pkgs if p["name"] in changed_pkg_names]

        base_meta = {
            (p["name"], p["version"]): (
                p.get("purl", ""),
                p.get("homepage", ""),
                tuple(p.get("patches") or ()),
                tuple(p.get("patched_cves") or ()),
                json.dumps(p.get("ignored_cves") or {}, sort_keys=True),
            )
            for p in base_subset
        }
        head_meta = {
            (p["name"], p["version"]): (
                p.get("purl", ""),
                p.get("homepage", ""),
                tuple(p.get("patches") or ()),
                tuple(p.get("patched_cves") or ()),
                json.dumps(p.get("ignored_cves") or {}, sort_keys=True),
            )
            for p in head_subset
        }
        has_metadata_collision = any(
            key in base_meta and base_meta[key] != val for key, val in head_meta.items()
        )

        base_nv = {(p["name"], p["version"]) for p in base_subset}
        head_nv = {(p["name"], p["version"]) for p in head_subset}

        base_matches: list[dict] = []
        head_matches: list[dict] = []
        head_ignored: list[dict] = []
        cves_scanned = 0
        feed_sources: list[str] = []

        if not has_metadata_collision:
            combined = dedup_packages(base_subset + head_subset)
            scan_dir = tmp_path / "scan-combined"
            make_scan_dir(combined, fetch_bt, scan_dir)
            scan_report = run_cve_scan(bomtree_bin, scan_dir, feed_args)
            cves_scanned = int(scan_report.get("cves_scanned") or 0)
            feed_sources = list(scan_report.get("feed_sources") or [])
            for m in scan_report.get("matches") or []:
                nv = (m["package"], m["version"])
                if nv in base_nv:
                    base_matches.append(m)
                if nv in head_nv:
                    head_matches.append(m)
            for m in scan_report.get("ignored") or []:
                nv = (m["package"], m["version"])
                if nv in head_nv:
                    head_ignored.append(m)
        else:
            if base_subset:
                base_scan_dir = tmp_path / "scan-base"
                make_scan_dir(dedup_packages(base_subset), fetch_bt, base_scan_dir)
                base_report = run_cve_scan(bomtree_bin, base_scan_dir, feed_args)
                base_matches = list(base_report.get("matches") or [])
                cves_scanned = int(base_report.get("cves_scanned") or 0)
                feed_sources = list(base_report.get("feed_sources") or [])
            head_scan_dir = tmp_path / "scan-head"
            make_scan_dir(dedup_packages(head_subset), fetch_bt, head_scan_dir)
            head_report = run_cve_scan(bomtree_bin, head_scan_dir, feed_args)
            head_matches = list(head_report.get("matches") or [])
            head_ignored = list(head_report.get("ignored") or [])
            cves_scanned = int(head_report.get("cves_scanned") or cves_scanned)
            if not feed_sources:
                feed_sources = list(head_report.get("feed_sources") or [])

    base_cves_by_pkg: dict[str, set[str]] = {}
    for m in base_matches:
        base_cves_by_pkg.setdefault(m["package"], set()).add(m["cve_id"])

    head_cves_by_pkg: dict[str, set[str]] = {}
    for m in head_matches:
        head_cves_by_pkg.setdefault(m["package"], set()).add(m["cve_id"])

    entries: list[dict] = []
    seen_entry: set[tuple[str, str, str]] = set()
    for m in head_matches:
        nv = (m["package"], m["version"])
        if nv not in changed_head_pkgs:
            continue
        key = (m["cve_id"], m["package"], m["version"])
        if key in seen_entry:
            continue
        seen_entry.add(key)
        sev = normalize_severity(m.get("severity"), m.get("score"))
        is_new = m["cve_id"] not in base_cves_by_pkg.get(m["package"], set())
        is_blocking = is_new and sev in ("CRITICAL", "HIGH")
        entries.append(
            {
                "cve_id": m["cve_id"],
                "severity": sev,
                "score": float(m.get("score") or 0.0),
                "package": m["package"],
                "version": m["version"],
                "affected_range": m.get("affected_range") or "",
                "summary": m.get("summary") or "",
                "references": list(m.get("references") or []),
                "new": is_new,
                "blocking": is_blocking,
            }
        )

    entries.sort(
        key=lambda e: (
            0 if e["blocking"] else (1 if e["new"] else 2),
            SEVERITY_ORDER.get(e["severity"], 4),
            -e["score"],
            e["package"],
            e["version"],
            e["cve_id"],
        )
    )

    resolved: list[tuple[str, str]] = []
    for pkg in sorted(changed_pkg_names):
        base_ids = base_cves_by_pkg.get(pkg, set())
        head_ids = head_cves_by_pkg.get(pkg, set())
        for cid in sorted(base_ids - head_ids):
            resolved.append((pkg, cid))

    patched_by_nv: dict[tuple[str, str], set[str]] = {}
    for p in head_pkgs:
        nv = (p["name"], p["version"])
        if nv in changed_head_pkgs:
            cves = p.get("patched_cves") or []
            if cves:
                patched_by_nv.setdefault(nv, set()).update(cves)
    patched_cves_declared: list[tuple[str, str, list[str]]] = [
        (pkg, ver, sorted(cves))
        for (pkg, ver), cves in sorted(patched_by_nv.items())
    ]

    ignored_entries: list[dict] = []
    seen_ignored: set[tuple[str, str, str]] = set()
    for m in head_ignored:
        nv = (m["package"], m["version"])
        if nv not in changed_head_pkgs:
            continue
        key = (m["cve_id"], m["package"], m["version"])
        if key in seen_ignored:
            continue
        seen_ignored.add(key)
        sev = normalize_severity(m.get("severity"), m.get("score"))
        ignored_entries.append(
            {
                "cve_id": m["cve_id"],
                "severity": sev,
                "score": float(m.get("score") or 0.0),
                "package": m["package"],
                "version": m["version"],
                "affected_range": m.get("affected_range") or "",
                "summary": m.get("summary") or "",
                "references": list(m.get("references") or []),
                "ignore_reason": m.get("ignore_reason") or "",
            }
        )
    ignored_entries.sort(
        key=lambda e: (
            SEVERITY_ORDER.get(e["severity"], 4),
            -e["score"],
            e["package"],
            e["version"],
            e["cve_id"],
        )
    )

    blocking_count = sum(1 for e in entries if e["blocking"])
    new_count = sum(1 for e in entries if e["new"])
    preexisting_count = len(entries) - new_count
    failed = blocking_count > 0

    report = {
        "base_sha": base_sha,
        "head_sha": head_sha,
        "changed_packages": pkg_summaries,
        "patched_cves": [
            {"package": pkg, "version": ver, "cve_ids": cves}
            for pkg, ver, cves in patched_cves_declared
        ],
        "cves_scanned": cves_scanned,
        "feed_sources": feed_sources,
        "blocking_count": blocking_count,
        "new_count": new_count,
        "preexisting_count": preexisting_count,
        "ignored_count": len(ignored_entries),
        "resolved": [{"package": pkg, "cve_id": cid} for pkg, cid in resolved],
        "failed": failed,
        "matches": entries,
        "ignored": ignored_entries,
    }

    if args.out_json:
        Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    comment_md = format_markdown(
        base_sha=base_sha,
        head_sha=head_sha,
        pkg_summaries=pkg_summaries,
        entries=entries,
        blocking_count=blocking_count,
        new_count=new_count,
        preexisting_count=preexisting_count,
        resolved=resolved,
        cves_scanned=cves_scanned,
        feed_sources=feed_sources,
        failed=failed,
        include_marker=True,
        patched_cves_declared=patched_cves_declared,
        ignored=ignored_entries,
    )
    if args.out_comment:
        Path(args.out_comment).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out_comment).write_text(comment_md, encoding="utf-8")

    if args.summary:
        summary_md = format_markdown(
            base_sha=base_sha,
            head_sha=head_sha,
            pkg_summaries=pkg_summaries,
            entries=entries,
            blocking_count=blocking_count,
            new_count=new_count,
            preexisting_count=preexisting_count,
            resolved=resolved,
            cves_scanned=cves_scanned,
            feed_sources=feed_sources,
            failed=failed,
            include_marker=False,
            patched_cves_declared=patched_cves_declared,
            ignored=ignored_entries,
        )
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write(summary_md)
            fh.write("\n")

    print(
        f"CVE presubmit {'FAIL' if failed else 'PASS'}: "
        f"changed_packages={len(pkg_summaries)} cves={len(entries)} "
        f"(new={new_count}, preexisting={preexisting_count}, blocking={blocking_count}, "
        f"ignored={len(ignored_entries)}, resolved={len(resolved)})"
    )
    for e in entries:
        tag = "NEW-BLOCKING" if e["blocking"] else ("NEW" if e["new"] else "PREEXISTING")
        print(f"  [{tag}] {e['severity']} {e['cve_id']} {e['package']}:{e['version']}")
    for e in ignored_entries:
        print(f"  [IGNORED] {e['severity']} {e['cve_id']} {e['package']}:{e['version']} — {e['ignore_reason']}")

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
