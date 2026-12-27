#!/usr/bin/env python3
"""Diff Bomtree package input hashes between two Git commits and emit changed refs."""

from __future__ import annotations

import argparse
import ast
import heapq
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def run(
    cmd: list[str],
    cwd: str | None = None,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=check, env=env)


def resolve_commit(repo: str, rev: str) -> str:
    res = run(["git", "-C", repo, "rev-parse", "--verify", f"{rev}^{{commit}}"], check=False)
    if res.returncode != 0:
        sys.stderr.write(f"error: failed to resolve git commit {rev!r}: {res.stderr.strip()}\n")
        sys.exit(res.returncode or 1)
    return res.stdout.strip()


def extract_versions(source: str) -> list[str]:
    """Extract literal version strings from top-level package calls in a BUILD.bt file."""
    tree = ast.parse(source)

    helper_ver_idx: dict[str, int] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            params = list(stmt.args.posonlyargs) + list(stmt.args.args)
            for idx, arg in enumerate(params):
                if arg.arg == "version":
                    helper_ver_idx[stmt.name] = idx
                    break

    versions: list[str] = []
    seen: set[str] = set()

    def add_version(ver: str) -> None:
        if ver and ver not in seen:
            seen.add(ver)
            versions.append(ver)

    def walk_node(node: ast.AST) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, ast.Call):
            found_kw = False
            for kw in node.keywords:
                if kw.arg == "version":
                    found_kw = True
                    if isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        add_version(kw.value.value)
                    break
            if not found_kw and isinstance(node.func, ast.Name):
                idx = helper_ver_idx.get(node.func.id)
                if idx is not None and len(node.args) > idx:
                    arg = node.args[idx]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        add_version(arg.value)
        for child in ast.iter_child_nodes(node):
            walk_node(child)

    for stmt in tree.body:
        walk_node(stmt)

    return versions


def discover_refs(repo: str, sha: str) -> list[str]:
    """Discover all bomtree#<pkg>[:<ver>] package references at commit sha."""
    res = run(["git", "-C", repo, "ls-tree", "-r", "--name-only", sha, "pkgs/"], check=False)
    if res.returncode != 0:
        return []

    refs: list[str] = []
    for raw_line in res.stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split("/")
        if len(parts) == 4 and parts[0] == "pkgs" and parts[3] == "BUILD.bt":
            pkg = parts[2]
            show = run(["git", "-C", repo, "show", f"{sha}:{line}"], check=False)
            if show.returncode != 0:
                refs.append(f"bomtree#{pkg}")
                continue
            try:
                versions = extract_versions(show.stdout)
            except SyntaxError:
                versions = []
            if versions:
                for ver in versions:
                    refs.append(f"bomtree#{pkg}:{ver}")
            else:
                refs.append(f"bomtree#{pkg}")

    return sorted(set(refs))


def eval_commit(
    bomtree_bin: str,
    store_dir: str,
    arch: str,
    mirror_url: str,
    sha: str,
    ws_path: Path,
    refs: list[str],
    label: str,
) -> dict[str, dict]:
    if not refs:
        return {}
    ws_content = f'repos = {{\n    "bomtree": repo(\n        url = {json.dumps(mirror_url)},\n        rev = {json.dumps(sha)},\n    ),\n}}\n'
    ws_path.write_text(ws_content, encoding="utf-8")

    cmd = [bomtree_bin, "eval", "--store", store_dir, "--target", arch, "-f", str(ws_path), *refs]
    res = run(cmd, check=False)
    if res.returncode != 0:
        sys.stderr.write(f"error: bomtree eval failed for {label} ({sha[:12]}, arch={arch}):\n")
        if res.stderr:
            sys.stderr.write(res.stderr)
            if not res.stderr.endswith("\n"):
                sys.stderr.write("\n")
        if res.stdout:
            sys.stderr.write(res.stdout)
            if not res.stdout.endswith("\n"):
                sys.stderr.write("\n")
        sys.exit(res.returncode or 1)

    graph = json.loads(res.stdout)
    return graph.get("nodes") or {}


def node_enabled_features(node: dict) -> list[str]:
    feats = node.get("features") or {}
    return sorted(k for k, v in feats.items() if v)


def node_ident(node: dict) -> tuple[str, str, tuple[str, ...], str, str]:
    return (
        node.get("package", ""),
        node.get("version", ""),
        tuple(node_enabled_features(node)),
        node.get("target_os", ""),
        node.get("target_arch", ""),
    )


def format_ref(node: dict) -> str:
    enabled = node_enabled_features(node)
    suffix = ""
    if enabled:
        suffix = "[" + ",".join(f"+{f}" for f in enabled) + "]"
    return f"bomtree#{node['package']}:{node['version']}{suffix}"


def short_hash(h: str) -> str:
    if not h:
        return "-"
    if ":" in h:
        algo, digest = h.split(":", 1)
        return f"{algo}:{digest[:12]}"
    return h[:12]


def discover_directly_changed_packages(repo: str, base_sha: str, head_sha: str) -> set[str]:
    """Return package names whose files under pkgs/<letter>/<pkg>/ changed between base and head."""
    res = run(["git", "-C", repo, "diff", "--name-only", base_sha, head_sha], check=False)
    if res.returncode != 0:
        return set()
    pkgs: set[str] = set()
    for raw_line in res.stdout.splitlines():
        parts = raw_line.strip().split("/")
        if len(parts) >= 3 and parts[0] == "pkgs":
            pkgs.add(parts[2])
    return pkgs


def _topo_sort_group(
    items: list[dict],
    head_nodes: dict[str, dict],
    item_node_ids: dict[tuple[str, str], str],
) -> list[dict]:
    if len(items) <= 1:
        return list(items)

    def sort_key(nid: str) -> tuple[str, str, str]:
        n = head_nodes[nid]
        return (n.get("package", ""), n.get("version", ""), format_ref(n))

    by_node_id: dict[str, list[dict]] = {}
    group_node_ids: set[str] = set()
    unmapped: list[dict] = []
    for item in items:
        nid = item_node_ids.get((item["ref"], item["new_input_hash"]))
        if nid and nid in head_nodes:
            by_node_id.setdefault(nid, []).append(item)
            group_node_ids.add(nid)
        else:
            unmapped.append(item)

    indegree: dict[str, int] = {nid: 0 for nid in group_node_ids}
    dependents: dict[str, list[str]] = {nid: [] for nid in group_node_ids}
    for nid in group_node_ids:
        n = head_nodes[nid]
        deps = set(n.get("build_deps") or []) | set(n.get("runtime_deps") or [])
        for dep in deps:
            if dep in group_node_ids and dep != nid:
                dependents[dep].append(nid)
                indegree[nid] += 1

    heap: list[tuple[tuple[str, str, str], str]] = []
    for nid, deg in indegree.items():
        if deg == 0:
            heapq.heappush(heap, (sort_key(nid), nid))

    ordered: list[dict] = []
    emitted_ids: set[str] = set()
    while heap:
        _, nid = heapq.heappop(heap)
        emitted_ids.add(nid)
        ordered.extend(sorted(by_node_id[nid], key=lambda x: (x["package"], x["version"], x["ref"])))
        for dep_of in dependents[nid]:
            indegree[dep_of] -= 1
            if indegree[dep_of] == 0:
                heapq.heappush(heap, (sort_key(dep_of), dep_of))

    # Deterministic fallback if any cycle exists or an item could not be mapped to a node ID.
    remaining: list[dict] = list(unmapped)
    for nid, group_items in by_node_id.items():
        if nid not in emitted_ids:
            remaining.extend(group_items)
    remaining.sort(key=lambda x: (x["package"], x["version"], x["ref"]))
    ordered.extend(remaining)
    return ordered


def order_changed_items(
    changed: list[dict],
    head_nodes: dict[str, dict],
    item_node_ids: dict[tuple[str, str], str] | None = None,
) -> list[dict]:
    """Order changed packages with directly modified packages first, each group topologically sorted."""
    if item_node_ids is None:
        item_node_ids = {}
        for nid, n in head_nodes.items():
            if n.get("kind") == "binary":
                key = (format_ref(n), n.get("input_hash", ""))
                item_node_ids.setdefault(key, nid)

    direct = [item for item in changed if item.get("directly_changed")]
    indirect = [item for item in changed if not item.get("directly_changed")]
    return _topo_sort_group(direct, head_nodes, item_node_ids) + _topo_sort_group(
        indirect, head_nodes, item_node_ids
    )


def write_summary(
    path: str,
    arch: str,
    base_sha: str,
    head_sha: str,
    base_count: int,
    head_count: int,
    changed: list[dict],
) -> None:
    lines = [
        f"### Presubmit (`{arch}`)",
        "",
        f"- **Base:** `{base_sha[:12]}` ({base_count} binary nodes)",
        f"- **Head:** `{head_sha[:12]}` ({head_count} binary nodes)",
        f"- **Changed input hashes:** {len(changed)}",
        "",
    ]
    if not changed:
        lines.append("No changed input hashes — build skipped.")
    else:
        lines.append("| Package | Ref | Direct | Old Input Hash | New Input Hash |")
        lines.append("| --- | --- | --- | --- | --- |")
        for item in changed:
            direct_label = "yes" if item.get("directly_changed") else "no"
            lines.append(
                f"| `{item['package']}:{item['version']}` | `{item['ref']}` | {direct_label} | "
                f"`{short_hash(item['old_input_hash'])}` | `{short_hash(item['new_input_hash'])}` |"
            )
    lines.append("")

    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="path to bomtree git repository")
    parser.add_argument("--base", required=True, help="base git revision or SHA")
    parser.add_argument("--head", required=True, help="head git revision or SHA")
    parser.add_argument("--bomtree", required=True, help="path to bomtree binary")
    parser.add_argument("--store", required=True, help="path to bomtree store directory for eval")
    parser.add_argument("--arch", required=True, help="target architecture (x86_64 or aarch64)")
    parser.add_argument("--out-json", help="optional path to write JSON diff report")
    parser.add_argument("--out-refs", help="optional path to write newline-separated changed refs")
    parser.add_argument("--summary", help="optional path to append Markdown summary")
    args = parser.parse_args()

    repo = os.path.abspath(args.repo)
    bomtree_bin = os.path.abspath(args.bomtree)
    store_dir = os.path.abspath(args.store)

    base_sha = resolve_commit(repo, args.base)
    head_sha = resolve_commit(repo, args.head)

    with tempfile.TemporaryDirectory(prefix="bomtree-presubmit-") as tmp:
        tmp_path = Path(tmp)
        mirror_dir = tmp_path / "mirror.git"
        run(["git", "init", "--bare", "--quiet", str(mirror_dir)])
        run(
            [
                "git",
                "-C",
                repo,
                "push",
                "--quiet",
                str(mirror_dir),
                f"{base_sha}:refs/heads/presubmit-base",
                f"{head_sha}:refs/heads/presubmit-head",
            ]
        )
        mirror_url = "file://" + mirror_dir.as_posix()

        base_refs = discover_refs(repo, base_sha)
        head_refs = discover_refs(repo, head_sha)

        base_nodes = eval_commit(
            bomtree_bin, store_dir, args.arch, mirror_url, base_sha, tmp_path / "base.bt", base_refs, "base"
        )
        head_nodes = eval_commit(
            bomtree_bin, store_dir, args.arch, mirror_url, head_sha, tmp_path / "head.bt", head_refs, "head"
        )

    base_bins = [n for n in base_nodes.values() if n.get("kind") == "binary"]
    head_bins = [(nid, n) for nid, n in head_nodes.items() if n.get("kind") == "binary"]

    directly_changed_pkgs = discover_directly_changed_packages(repo, base_sha, head_sha)

    base_hashes = {n["input_hash"] for n in base_bins}
    base_by_ident = {node_ident(n): n["input_hash"] for n in base_bins}

    seen_changed: set[tuple[str, str]] = set()
    item_node_ids: dict[tuple[str, str], str] = {}
    changed: list[dict] = []
    for nid, n in head_bins:
        new_hash = n["input_hash"]
        if new_hash in base_hashes:
            continue
        pkg_ref = format_ref(n)
        dedup_key = (pkg_ref, new_hash)
        if dedup_key in seen_changed:
            continue
        seen_changed.add(dedup_key)
        item_node_ids[dedup_key] = nid
        ident = node_ident(n)
        changed.append(
            {
                "ref": pkg_ref,
                "package": n["package"],
                "version": n["version"],
                "features": node_enabled_features(n),
                "directly_changed": n["package"] in directly_changed_pkgs,
                "old_input_hash": base_by_ident.get(ident, ""),
                "new_input_hash": new_hash,
            }
        )

    changed = order_changed_items(changed, head_nodes, item_node_ids)

    report = {
        "base_sha": base_sha,
        "head_sha": head_sha,
        "arch": args.arch,
        "base_binary_nodes": len(base_bins),
        "head_binary_nodes": len(head_bins),
        "directly_changed_packages": sorted(directly_changed_pkgs),
        "changed_count": len(changed),
        "changed": changed,
    }

    if args.out_json:
        Path(args.out_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.out_refs:
        refs_text = "\n".join(item["ref"] for item in changed)
        if refs_text:
            refs_text += "\n"
        Path(args.out_refs).write_text(refs_text, encoding="utf-8")

    if args.summary:
        write_summary(
            args.summary,
            args.arch,
            base_sha,
            head_sha,
            len(base_bins),
            len(head_bins),
            changed,
        )

    print(
        f"[{args.arch}] base={base_sha[:12]} ({len(base_bins)} binary nodes) "
        f"head={head_sha[:12]} ({len(head_bins)} binary nodes) changed={len(changed)}"
    )
    for item in changed:
        print(
            f"  {item['ref']} {short_hash(item['old_input_hash'])} -> {short_hash(item['new_input_hash'])}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
