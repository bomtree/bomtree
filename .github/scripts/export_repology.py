#!/usr/bin/env python3
"""Export a Repology-ready JSON list of all binary packages and versions in bomtree."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

DOWNLOAD_SCHEMES = ("http://", "https://", "ftp://", "git://")


def run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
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


def raw_github_base(repo_url: str, ref: str) -> str:
    clean = repo_url.rstrip("/")
    if clean.endswith(".git"):
        clean = clean[:-4]
    prefix = "https://github.com/"
    if clean.startswith(prefix):
        slug = clean[len(prefix):]
        return f"https://raw.githubusercontent.com/{slug}/{ref}"
    return f"{clean}/raw/{ref}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", help="path to bomtree git repository")
    parser.add_argument("--bomtree", required=True, help="path to bomtree binary")
    parser.add_argument("--ref", default="daily", help="git ref/tag used for recipe URLs")
    parser.add_argument("--commit", default="", help="commit SHA (defaults to git rev-parse HEAD)")
    parser.add_argument(
        "--repo-url",
        default="https://github.com/bomtree/bomtree",
        help="canonical repository web URL",
    )
    parser.add_argument("--out", required=True, help="output path for packages.json")
    parser.add_argument("--sha256-out", default="", help="optional output path for packages.json.sha256")
    parser.add_argument("--summary", default="", help="optional path to append Markdown summary")
    args = parser.parse_args()

    repo = os.path.abspath(args.repo)
    bomtree_bin = os.path.abspath(args.bomtree)
    repo_url = args.repo_url.rstrip("/")
    if repo_url.endswith(".git"):
        repo_url = repo_url[:-4]

    commit_sha = args.commit.strip()
    if not commit_sha:
        commit_sha = run(["git", "-C", repo, "rev-parse", "HEAD"]).stdout.strip()

    res = run(
        [
            bomtree_bin,
            "cve-check",
            "--list-packages",
            "--include-sources=false",
            "--json",
            "--repo-dir",
            repo,
        ]
    )
    raw_pkgs = json.loads(res.stdout)
    if not isinstance(raw_pkgs, list):
        sys.stderr.write("error: unexpected JSON output from bomtree cve-check --list-packages\n")
        return 1

    version_counts = Counter(p["name"] for p in raw_pkgs if p.get("name"))
    raw_base = raw_github_base(repo_url, args.ref)

    packages: list[dict] = []
    for p in raw_pkgs:
        name = p["name"]
        version = p["version"]
        lic = p.get("license") or ""
        licenses = [lic] if lic else []
        homepage = p.get("homepage") or ""
        purl = p.get("purl") or ""
        recipe_path = (p.get("file_path") or "").replace("\\", "/")

        alias_map = p.get("aliases") or {}
        aliases = sorted(k for k, v in alias_map.items() if v == version)

        src_raw = p.get("source")
        source_obj = None
        downloads: list[str] = []
        if isinstance(src_raw, dict):
            src_url = src_raw.get("url") or ""
            source_obj = {
                "handler": src_raw.get("handler") or "",
                "url": src_url,
                "hash": src_raw.get("hash") or "",
            }
            if src_raw.get("rev"):
                source_obj["rev"] = src_raw["rev"]
            if src_url.startswith(DOWNLOAD_SCHEMES):
                downloads.append(src_url)

        entry = {
            "name": name,
            "version": version,
            "default": bool(p.get("default")) or version_counts[name] == 1,
            "aliases": aliases,
            "license": lic,
            "licenses": licenses,
            "homepage": homepage,
            "maintainer": p.get("maintainer") or "",
            "description": p.get("description") or "",
            "downloads": downloads,
            "outputs": list(p.get("outputs") or []),
            "features": sorted(p.get("features") or []),
            "recipe_path": recipe_path,
            "recipe_url": f"{repo_url}/blob/{args.ref}/{recipe_path}" if recipe_path else "",
            "recipe_raw_url": f"{raw_base}/{recipe_path}" if recipe_path else "",
        }
        if source_obj is not None:
            entry["source"] = source_obj
        if purl:
            entry["purl"] = purl

        packages.append(entry)

    packages.sort(key=lambda item: (item["name"], item["version"], item["recipe_path"]))

    doc = {
        "schema_version": 1,
        "repository": repo_url,
        "ref": args.ref,
        "commit": commit_sha,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "package_count": len(packages),
        "packages": packages,
    }

    payload = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(payload)

    digest = hashlib.sha256(payload).hexdigest()
    if args.sha256_out:
        sha_path = Path(args.sha256_out)
        sha_path.parent.mkdir(parents=True, exist_ok=True)
        sha_path.write_text(f"{digest}  {out_path.name}\n", encoding="utf-8")

    if args.summary:
        with_downloads = sum(1 for item in packages if item["downloads"])
        with_homepage = sum(1 for item in packages if item["homepage"])
        with_license = sum(1 for item in packages if item["license"])
        with_description = sum(1 for item in packages if item["description"])
        lines = [
            f"### Daily Package List (`{args.ref}`)",
            "",
            f"- **Commit:** `{commit_sha[:12]}`",
            f"- **Packages:** {len(packages)} ({len(version_counts)} unique names)",
            f"- **Metadata coverage:** downloads={with_downloads}/{len(packages)}, homepage={with_homepage}/{len(packages)}, license={with_license}/{len(packages)}, description={with_description}/{len(packages)}",
            f"- **SHA-256:** `{digest}`",
            "",
        ]
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines))

    print(
        f"Exported {len(packages)} package versions ({len(version_counts)} unique names) "
        f"to {out_path} (sha256={digest[:12]})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
