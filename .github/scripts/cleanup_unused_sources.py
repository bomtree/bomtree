#!/usr/bin/env python3
"""Detect unused source package versions and open PRs to remove them.

PR title format (exact):
    unused source: <package> <version>

Usage detection combines two layers to avoid false positives:
  1. Exact evaluation via `bomtree eval` across all binary packages for x86_64 and aarch64.
  2. Static AST string scan across pkgs/ and lib/ for `//sources/<name>[:<version>]`
     (covers conditional darwin-only or optional feature dependencies).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile

SOURCE_REF_RE = re.compile(r"^//sources/([^:#\s]+)(?::([^#\s\[]+))?")


def run(
    cmd: list[str],
    *,
    check: bool = True,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, env=env)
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


def pr_title_for(name: str, version: str) -> str:
    return f"unused source: {name} {version}"


def branch_name_for(name: str, version: str) -> str:
    raw = f"{name}:{version}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:8]
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", f"{name}-{version}").strip("-").lower()
    if len(slug) > 48:
        slug = slug[:48].rstrip("-._")
    return f"cleanup/unused-source-{slug}-{digest}"


def list_packages(bomtree_bin: str, repo_dir: Path) -> list[dict]:
    res = run([bomtree_bin, "cve-check", "--list-packages", "--json", "--repo-dir", str(repo_dir)])
    data = json.loads(res.stdout)
    return data if isinstance(data, list) else []


def find_used_sources_via_eval(
    bomtree_bin: str,
    repo: Path,
    head_sha: str,
    binary_pkgs: list[dict],
) -> set[tuple[str, str]]:
    if not binary_pkgs:
        return set()

    refs = sorted({f"bomtree#{p['name']}:{p['version']}" for p in binary_pkgs})
    used: set[tuple[str, str]] = set()

    with tempfile.TemporaryDirectory(prefix="bomtree-unused-eval-") as tmp:
        tmp_path = Path(tmp)
        mirror_dir = tmp_path / "mirror.git"
        store_dir = tmp_path / "store"
        ws_path = tmp_path / "bomtree.bt"

        run(["git", "init", "--bare", "--quiet", str(mirror_dir)])

        is_shallow = (
            run(["git", "-C", str(repo), "rev-parse", "--is-shallow-repository"]).stdout.strip() == "true"
        )
        if is_shallow:
            snap_dir = tmp_path / "snapshot"
            snap_dir.mkdir(parents=True, exist_ok=True)
            arch = subprocess.run(
                ["git", "-C", str(repo), "archive", "--format=tar", head_sha],
                capture_output=True,
            )
            if arch.returncode != 0:
                sys.stderr.write(
                    f"error: git archive {head_sha} failed:\n{arch.stderr.decode('utf-8', 'replace')}\n"
                )
                sys.exit(arch.returncode or 1)
            with tarfile.open(fileobj=io.BytesIO(arch.stdout), mode="r:") as tf:
                tf.extractall(snap_dir)
            snap_env = dict(
                os.environ,
                GIT_AUTHOR_NAME="bomtree-cleanup",
                GIT_AUTHOR_EMAIL="cleanup@bomtree.local",
                GIT_AUTHOR_DATE="1970-01-01T00:00:00Z",
                GIT_COMMITTER_NAME="bomtree-cleanup",
                GIT_COMMITTER_EMAIL="cleanup@bomtree.local",
                GIT_COMMITTER_DATE="1970-01-01T00:00:00Z",
            )
            run(["git", "-C", str(snap_dir), "init", "-b", "main", "--quiet"], env=snap_env)
            run(["git", "-C", str(snap_dir), "add", "-A"], env=snap_env)
            run(["git", "-C", str(snap_dir), "commit", "--quiet", "-m", "snapshot"], env=snap_env)
            eval_rev = run(["git", "-C", str(snap_dir), "rev-parse", "HEAD"]).stdout.strip()
            run(["git", "-C", str(snap_dir), "push", "--quiet", str(mirror_dir), f"{eval_rev}:refs/heads/eval-head"])
        else:
            eval_rev = head_sha
            run(["git", "-C", str(repo), "push", "--quiet", str(mirror_dir), f"{head_sha}:refs/heads/eval-head"])

        ws_content = (
            "repos = {\n"
            '    "bomtree": repo(\n'
            f'        url = {json.dumps("file://" + mirror_dir.as_posix())},\n'
            f'        rev = {json.dumps(eval_rev)},\n'
            "    ),\n"
            "}\n"
        )
        ws_path.write_text(ws_content, encoding="utf-8")

        for arch in ("x86_64", "aarch64"):
            res = run(
                [bomtree_bin, "eval", "--store", str(store_dir), "--target", arch, "-f", str(ws_path), *refs]
            )
            graph = json.loads(res.stdout)
            nodes = graph.get("nodes") or {}
            for node in nodes.values():
                if node.get("kind") == "source":
                    used.add((node["package"], node["version"]))

    return used


def extract_string_literals(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return re.findall(r"""['"](//sources/[^'"]+)['"]""", text)
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
    return out


def find_used_sources_statically(repo: Path, source_pkgs: list[dict]) -> set[tuple[str, str]]:
    versions_by_name: dict[str, set[str]] = {}
    for p in source_pkgs:
        versions_by_name.setdefault(p["name"], set()).add(p["version"])

    used: set[tuple[str, str]] = set()
    for subdir in ("pkgs", "lib"):
        root = repo / subdir
        if not root.is_dir():
            continue
        for bt_file in sorted(root.rglob("*.bt")):
            for lit in extract_string_literals(bt_file):
                m = SOURCE_REF_RE.match(lit.strip())
                if not m:
                    continue
                src_name = m.group(1)
                src_ver = m.group(2)
                if src_ver:
                    used.add((src_name, src_ver))
                else:
                    # Bare //sources/<name> without :version — conservatively mark all versions used.
                    for ver in versions_by_name.get(src_name, ()):
                        used.add((src_name, ver))
    return used


def get_kwarg(call: ast.Call, key: str) -> ast.expr | None:
    for kw in call.keywords:
        if kw.arg == key:
            return kw.value
    return None


def const_str(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def prune_empty_parents(path: Path, stop_root: Path) -> None:
    stop_resolved = stop_root.resolve()
    parent = path.parent
    while True:
        try:
            parent_resolved = parent.resolve()
        except FileNotFoundError:
            break
        if parent_resolved == stop_resolved or stop_resolved not in parent_resolved.parents:
            break
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def remove_line_span(lines: list[str], start_line: int, end_line: int, drop_blank: bool = False) -> str:
    start_idx = start_line - 1
    end_idx = end_line
    if drop_blank:
        if end_idx < len(lines) and lines[end_idx].strip() == "":
            end_idx += 1
        elif start_idx > 0 and lines[start_idx - 1].strip() == "":
            start_idx -= 1
    new_lines = lines[:start_idx] + lines[end_idx:]
    return "".join(new_lines)


def remove_source_version(repo_dir: Path, rel_path: str, pkg_name: str, version: str) -> tuple[str, str]:
    target = repo_dir / rel_path
    if not target.is_file():
        raise RuntimeError(f"source file not found: {rel_path}")

    text = target.read_text(encoding="utf-8")
    tree = ast.parse(text, filename=rel_path)
    lines = text.splitlines(keepends=True)
    sources_root = repo_dir / "sources"

    # Pattern A: helper call with versions = { ... } dict (e.g. go_module_versions, crate_versions).
    helper_calls: list[ast.Call] = []
    package_stmts: list[ast.Expr] = []
    for stmt in tree.body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
            call = stmt.value
            if isinstance(call.func, ast.Name) and call.func.id == "package":
                package_stmts.append(stmt)
            elif isinstance(get_kwarg(call, "versions"), ast.Dict):
                helper_calls.append(call)

    for call in helper_calls:
        c_name = const_str(get_kwarg(call, "name"))
        if c_name != pkg_name and len(helper_calls) > 1:
            continue
        versions_dict = get_kwarg(call, "versions")
        if not isinstance(versions_dict, ast.Dict):
            continue
        match_idx = None
        for idx, k in enumerate(versions_dict.keys):
            if isinstance(k, ast.Constant) and k.value == version:
                match_idx = idx
                break
        if match_idx is None:
            continue

        if len(versions_dict.keys) == 1 and len(helper_calls) == 1 and len(package_stmts) == 0:
            target.unlink()
            prune_empty_parents(target, sources_root)
            return "deleted_file", f"Deleted {rel_path} (last remaining version {version})"

        k_node = versions_dict.keys[match_idx]
        v_node = versions_dict.values[match_idx]
        if k_node is None or k_node.lineno is None or v_node.end_lineno is None:
            raise RuntimeError(f"cannot determine line span for {pkg_name}:{version} in {rel_path}")
        if k_node.lineno == versions_dict.lineno or v_node.end_lineno == versions_dict.end_lineno:
            raise RuntimeError(
                f"inline dict entry for {pkg_name}:{version} in {rel_path} is not on its own lines"
            )
        new_text = remove_line_span(lines, k_node.lineno, v_node.end_lineno, drop_blank=False)
        ast.parse(new_text, filename=rel_path)
        target.write_text(new_text, encoding="utf-8")
        return "removed_entry", f"Removed version {version} from {rel_path}"

    # Pattern B: direct package(...) call(s).
    for stmt in package_stmts:
        call = stmt.value
        assert isinstance(call, ast.Call)
        if const_str(get_kwarg(call, "name")) == pkg_name and const_str(get_kwarg(call, "version")) == version:
            if len(package_stmts) == 1 and len(helper_calls) == 0:
                target.unlink()
                prune_empty_parents(target, sources_root)
                return "deleted_file", f"Deleted {rel_path} (sole package declaration {version})"
            if stmt.lineno is None or stmt.end_lineno is None:
                raise RuntimeError(f"cannot determine line span for {pkg_name}:{version} in {rel_path}")
            new_text = remove_line_span(lines, stmt.lineno, stmt.end_lineno, drop_blank=True)
            ast.parse(new_text, filename=rel_path)
            target.write_text(new_text, encoding="utf-8")
            return "removed_entry", f"Removed package({pkg_name}:{version}) from {rel_path}"

    raise RuntimeError(f"could not locate source declaration for {pkg_name}:{version} in {rel_path}")


def verify_removed(bomtree_bin: str, repo_dir: Path, pkg_name: str, version: str) -> None:
    pkgs = list_packages(bomtree_bin, repo_dir)
    for p in pkgs:
        if p.get("kind") == "source" and p["name"] == pkg_name and p["version"] == version:
            raise RuntimeError(f"source package {pkg_name}:{version} still present after removal")


def fetch_existing_pr_titles(repo: Path, existing_titles_json: str | None, skip_gh: bool) -> set[str]:
    if existing_titles_json:
        data = json.loads(Path(existing_titles_json).read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {
                (item["title"] if isinstance(item, dict) else str(item)).strip()
                for item in data
            }
        raise RuntimeError(f"expected JSON array in {existing_titles_json}")
    if skip_gh:
        return set()
    res = run(
        ["gh", "pr", "list", "--state", "open", "--limit", "1000", "--json", "number,title,headRefName"],
        cwd=str(repo),
    )
    prs = json.loads(res.stdout)
    return {str(pr.get("title", "")).strip() for pr in prs if pr.get("title")}


def open_cleanup_pr(
    *,
    bomtree_bin: str,
    repo: Path,
    head_sha: str,
    base_branch: str,
    pkg_name: str,
    version: str,
    rel_path: str,
) -> dict:
    title = pr_title_for(pkg_name, version)
    branch = branch_name_for(pkg_name, version)

    with tempfile.TemporaryDirectory(prefix="bomtree-unused-wt-") as tmp:
        wt_dir = Path(tmp) / "worktree"
        run(["git", "-C", str(repo), "worktree", "add", "--detach", str(wt_dir), head_sha])
        try:
            action, detail = remove_source_version(wt_dir, rel_path, pkg_name, version)
            verify_removed(bomtree_bin, wt_dir, pkg_name, version)

            run(["git", "-C", str(wt_dir), "add", "-A"])
            run(["git", "-C", str(wt_dir), "commit", "-m", title])
            run(["git", "-C", str(wt_dir), "push", "--force", "origin", f"HEAD:refs/heads/{branch}"])

            body = "\n".join(
                [
                    f"Removes unused source package version `{pkg_name}:{version}`.",
                    "",
                    f"- **Change:** {detail}",
                    f"- **Verification:** Checked via `bomtree eval` across all binary packages on `x86_64` and `aarch64`, plus a static scan of `pkgs/` and `lib/` for `//sources/...` references.",
                    "- `bomtree cve-check --list-packages` passed after removal.",
                    "",
                    "*(Opened automatically by Daily Unused Source Cleanup.)*",
                ]
            )
            res = run(
                [
                    "gh",
                    "pr",
                    "create",
                    "--base",
                    base_branch,
                    "--head",
                    branch,
                    "--title",
                    title,
                    "--body",
                    body,
                ],
                cwd=str(repo),
            )
            pr_url = res.stdout.strip().splitlines()[-1].strip() if res.stdout.strip() else ""
            return {"title": title, "branch": branch, "action": action, "detail": detail, "url": pr_url}
        finally:
            run(["git", "-C", str(repo), "worktree", "remove", "--force", str(wt_dir)], check=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="path to bomtree git repository")
    parser.add_argument("--bomtree", required=True, help="path to bomtree binary")
    parser.add_argument("--base-branch", default="main", help="base branch for created PRs")
    parser.add_argument("--max-prs", type=int, default=10, help="maximum PRs to create per run (0 = unlimited)")
    parser.add_argument("--dry-run", action="store_true", help="detect unused versions without pushing or creating PRs")
    parser.add_argument("--skip-gh", action="store_true", help="skip calling gh pr list (local testing)")
    parser.add_argument("--existing-titles-json", help="optional JSON file of existing open PR titles")
    parser.add_argument("--out-json", help="optional path to write JSON summary report")
    parser.add_argument("--summary", help="optional path to append Markdown step summary")
    parser.add_argument("--apply-one", help="apply removal of a single <pkg>:<ver> directly in --repo (testing)")
    args = parser.parse_args()

    repo = Path(os.path.abspath(args.repo))
    bomtree_bin = os.path.abspath(args.bomtree)

    if args.apply_one:
        pkg_name, sep, version = args.apply_one.rpartition(":")
        if not sep or not pkg_name or not version:
            sys.stderr.write(f"error: --apply-one expects <pkg>:<ver>, got {args.apply_one!r}\n")
            return 1
        all_pkgs = list_packages(bomtree_bin, repo)
        match = next(
            (p for p in all_pkgs if p.get("kind") == "source" and p["name"] == pkg_name and p["version"] == version),
            None,
        )
        if match is None:
            sys.stderr.write(f"error: source package {pkg_name}:{version} not found\n")
            return 1
        action, detail = remove_source_version(repo, match["file_path"], pkg_name, version)
        verify_removed(bomtree_bin, repo, pkg_name, version)
        print(f"{action}: {detail}")
        return 0

    head_sha = run(["git", "-C", str(repo), "rev-parse", "--verify", "HEAD^{commit}"]).stdout.strip()
    all_pkgs = list_packages(bomtree_bin, repo)
    source_pkgs = [p for p in all_pkgs if p.get("kind") == "source"]
    binary_pkgs = [p for p in all_pkgs if p.get("kind") in ("binary", "meta")]

    used_eval = find_used_sources_via_eval(bomtree_bin, repo, head_sha, binary_pkgs)
    used_static = find_used_sources_statically(repo, source_pkgs)
    used = used_eval | used_static

    unused = sorted(
        (p for p in source_pkgs if (p["name"], p["version"]) not in used),
        key=lambda p: (p["name"], p["version"]),
    )

    existing_titles = fetch_existing_pr_titles(repo, args.existing_titles_json, args.skip_gh)

    created: list[dict] = []
    skipped_existing: list[dict] = []
    deferred: list[dict] = []
    would_create: list[dict] = []

    for p in unused:
        name = p["name"]
        version = p["version"]
        rel_path = p["file_path"]
        title = pr_title_for(name, version)

        if title in existing_titles:
            skipped_existing.append({"name": name, "version": version, "file_path": rel_path, "title": title})
            continue
        if args.max_prs > 0 and len(created) + len(would_create) >= args.max_prs:
            deferred.append({"name": name, "version": version, "file_path": rel_path, "title": title})
            continue
        if args.dry_run:
            would_create.append({"name": name, "version": version, "file_path": rel_path, "title": title})
            continue

        info = open_cleanup_pr(
            bomtree_bin=bomtree_bin,
            repo=repo,
            head_sha=head_sha,
            base_branch=args.base_branch,
            pkg_name=name,
            version=version,
            rel_path=rel_path,
        )
        created.append({"name": name, "version": version, "file_path": rel_path, **info})
        existing_titles.add(title)

    report = {
        "commit": head_sha,
        "binary_packages": len(binary_pkgs),
        "source_packages": len(source_pkgs),
        "used_sources": len(used),
        "unused_count": len(unused),
        "dry_run": args.dry_run,
        "created": created,
        "would_create": would_create,
        "skipped_existing": skipped_existing,
        "deferred": deferred,
    }

    if args.out_json:
        out_path = Path(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.summary:
        lines = [
            "### Daily Unused Source Cleanup",
            "",
            f"- **Commit:** `{head_sha[:12]}`",
            f"- **Scanned:** {len(binary_pkgs)} binary versions, {len(source_pkgs)} source versions ({len(used)} used, {len(unused)} unused)",
            f"- **Created PRs:** {len(created)}",
            f"- **Skipped (PR already open):** {len(skipped_existing)}",
        ]
        if args.dry_run:
            lines.append(f"- **Would create (dry run):** {len(would_create)}")
        if deferred:
            lines.append(f"- **Deferred (max-prs={args.max_prs}):** {len(deferred)}")
        lines.append("")

        for group_label, items in (
            ("Created PRs", created),
            ("Would Create (Dry Run)", would_create),
            ("Skipped (Existing Open PR)", skipped_existing),
            ("Deferred", deferred),
        ):
            if not items:
                continue
            lines.append(f"#### {group_label}")
            for item in items:
                url = item.get("url")
                if url:
                    lines.append(f"- [`{item['title']}`]({url}) (`{item['file_path']}`)")
                else:
                    lines.append(f"- `{item['title']}` (`{item['file_path']}`)")
            lines.append("")

        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines))

    print(
        f"Unused sources: {len(unused)}/{len(source_pkgs)} "
        f"(created={len(created)}, would_create={len(would_create)}, "
        f"skipped_existing={len(skipped_existing)}, deferred={len(deferred)})"
    )
    for item in created:
        print(f"  [CREATED] {item['title']} -> {item['url']}")
    for item in would_create:
        print(f"  [WOULD-CREATE] {item['title']} ({item['file_path']})")
    for item in skipped_existing:
        print(f"  [SKIPPED] {item['title']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
