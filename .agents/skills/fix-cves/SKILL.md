---
name: fix-cves
description: Triage and remediate CVEs reported by the Daily CVE Check workflow or PR CVE presubmit in bomtree/bomtree. Always checks whether upgrading to a fixed upstream version is compatible first, and otherwise backports official upstream security patches using patch("<file>", fixes = ["CVE-..."]). Use when asked to fix CVEs, resolve failing CVE presubmits, or process Daily CVE Check findings.
---

# Fix CVEs

## 1. Identify the CVEs to fix

CVEs come from either a failing PR presubmit comment (`.github/workflows/presubmit-cve.yml`) or the latest `Daily CVE Check` workflow (`.github/workflows/daily-cve-check.yml`):

```bash
# Option A: Inspect a failing PR's CVE presubmit comment
gh pr view <pr-number> -R bomtree/bomtree --comments

# Option B: Fetch the latest Daily CVE Check report artifact
RUN_ID="$(gh run list -R bomtree/bomtree -w daily-cve-check.yml --status success -L 1 --json databaseId -q '.[0].databaseId')"
rm -rf /tmp/bomtree-cves && mkdir -p /tmp/bomtree-cves
gh run download "$RUN_ID" -R bomtree/bomtree -n cve-report -D /tmp/bomtree-cves

jq -r '.matches[] | "\(.severity)\t\(.cve_id)\t\(.package):\(.version)\t\(.affected_range)"' /tmp/bomtree-cves/cve-report.json
```

Prioritize **CRITICAL** and **HIGH** CVEs first. Before creating a branch for `<pkg>`, check for existing open PRs or active branches to avoid duplicate work:

```bash
git fetch --all --prune
gh pr list -R bomtree/bomtree --state open --search "<pkg>" --json number,title,headRefName,url
git branch -a --list "*<pkg>*"
git ls-remote --heads https://github.com/bomtree/bomtree.git "*<pkg>*"
```

## 2. Check for a fixed upstream version first (preferred)

Look up each CVE via NVD, `cve.org`, upstream advisories, or distro security trackers (Debian Security Tracker, Ubuntu Security, Red Hat, Yocto) to determine:

1. The **first fixed upstream release** (if one exists).
2. The **exact upstream fix commit(s)** (including any small prerequisite or follow-up commits).

**Always evaluate upgrading first**:

- Check downstream references in this repo (`git grep "<pkg>"`) to assess ABI/API or version-pinning compatibility.
- If a newer upstream release fixes the CVE(s) and has no compatibility issues, **upgrade the package** following `.agents/skills/update-outdated/SKILL.md`:
  - Bump version, URL, verified `sha256:` hash, and any version-checked `test_cmd`.
  - Remove any existing `.patch` files in the package directory that are superseded by the new release.
- If a major version bump could break downstream consumers, either keep the previous version alongside the new `default = True` version (and patch the older version if still pinned) or backport patches to the current version (Section 3).

## 3. Backport upstream security patches (when upgrading is not viable)

Use patches when no fixed upstream release exists yet, or when upgrading introduces breaking or compatibility issues:

1. **Gather the exact upstream fix commit(s)** from the CVE record, upstream repository, or distro security trackers (Debian/Ubuntu/Red Hat/Yocto), including any small prerequisite or follow-up bugfix commits required for a clean backport.
2. **Verify against the exact packaged tarball**: download and extract the upstream archive declared in `BUILD.bt` into `/tmp` and adapt/verify each unified diff (`--- a/...` / `+++ b/...`) against that exact source tree so it applies cleanly with **zero rejects and no fuzz**.
   - Avoid relying solely on `patch --dry-run`: Bomtree's built-in pure-Go patch applier performs strict context matching and rejects fuzzy mismatches that GNU `patch` silently accepts.
3. **Add the `.patch` files alongside `BUILD.bt`** under `pkgs/<first-letter>/<pkg>/` (or alongside the `.bt` file for `sources/`):
   - Name each file after the CVE or reason (e.g., `cve-2026-1234.patch`).
   - Add a short header comment at the top of the patch citing the upstream commit SHA(s) and CVE ID(s).
4. **Declare patches in `BUILD.bt`** using `patch("<file>", fixes = ["CVE-..."])`. One patch can list multiple CVEs when a single upstream fix resolves more than one:

   ```starlark
   patches = [
       patch("cve-2026-1234.patch", fixes = ["CVE-2026-1234", "CVE-2026-1235"]),
   ],
   ```

5. **Follow these guardrails**:
   - Only CVEs explicitly listed in `fixes = [...]` suppress findings in `bomtree cve-check` and `presubmit_cve.py` — filenames alone never suppress CVEs.
   - **Never** add a CVE ID to `fixes = [...]` unless the patch genuinely fixes the vulnerability in the packaged source (do not misuse `fixes` to silence unpatched CVEs or false positives).
   - `fixes` is metadata-only and excluded from `input_hash`, so tagging a late-assigned CVE ID on an existing patch does not trigger a rebuild.
   - For `kind = "source"` dependencies under `sources/`, see **Go modules and Rust crates** below to choose between in-place patching and `bomtree bump-dep`.

### Go modules and Rust crates (`sources/go-mod/`, `sources/cargo/`)

Choose the approach that keeps the diff minimal and avoids unintended transitive drift:

- **In-place `patches` on `sources/`** — **preferred** when multiple consumers share the vulnerable version, or when a focused upstream fix backports cleanly:
  - Place the `.patch` file beside the `.bt` file and declare `patches = {"<ver>": [patch("<file>", fixes = ["CVE-..."])]}` in `go_module_versions` or `crate_versions`.
  - No dependent `BUILD.bt` files need to change and no transitive dependencies drift.
  - Bomtree automatically unzips/re-zips patched Go module `.zip` files and rewrites consumer `go.sum` `h1:` hashes at build time (even with `-mod=readonly`), and re-hashes patched Rust files into `.cargo-checksum.json` while keeping `"package"` matching `Cargo.lock` so `cargo build --locked --offline` passes unchanged.
  - Note: all consumers sharing that `sources/` version will be rebuilt in CI because its `input_hash` changes.
- **`bomtree bump-dep --no-patch`** — best for a **single** consumer upgrading to a fixed patch release with **no** transitive dependency changes:
  - Example: `bomtree bump-dep --repo-dir . --no-patch caddy golang.org/x/crypto@0.58.0` (or `ripgrep regex@1.13.3`).
  - Imports the new version into `sources/` and updates the ref in `BUILD.bt`; build-time lockfile sync aligns `go.mod`+`go.sum` or `Cargo.lock` automatically without committing a lockfile `.patch`.
- **`bomtree bump-dep`** (default, generates a lockfile `.patch`) — use when upgrading to a fixed release that **adds or bumps transitive dependencies**, or when an explicit reviewed lockfile diff is preferred:
  - Runs `go get <mod>@v<ver>` or `cargo update -p <crate>@<old> --precise <new>`, generates and strictly verifies the lockfile unified diff, delta-imports only newly added versions into `sources/`, and updates `go_deps`/`crate_deps` and `patches = [patch(..., fixes = [...])]` in `BUILD.bt`.
  - Useful flags: `--fixes CVE-...`, `--patch-name <file>.patch`, `--pkg-version <ver>` (for multi-version recipes), `--verify` (verify Cargo crate checksums on import).
- **Vendored Go packages** (recipes using `extra_srcs` or upstream `vendor` tarballs such as `git-lfs` or `rclone`):
  - These bypass `sources/go-mod/` entirely, so `sources/` patches and `bomtree bump-dep` do not apply. Upgrade the upstream binary package if a fixed release exists, patch the affected files under `vendor/` on the binary package, or migrate the recipe to `go_deps`.

## 4. Verify before opening or updating the PR

1. Work on a dedicated branch off `origin/main` (e.g., `fix-<pkg>-cves` or `update-<pkg>-<new_version>`), or rebase an existing PR branch onto `origin/main`.
2. Commit your changes locally (Bomtree evaluates Git commits, not uncommitted working tree files) and verify using **Testing Additions** in `AGENTS.md`:
   - `bomtree eval` for both `x86_64` and `aarch64` (confirms all patches are found and hashed).
   - `bomtree build` (confirms Bomtree's built-in patch applier applies every hunk cleanly, compiles all patched files, and passes `test_cmd`).
   - `bomtree run` smoke check where applicable.
3. Run the CVE presubmit script locally against your commit:

   ```bash
   BASE_SHA="$(git merge-base origin/main HEAD)"
   python3 .github/scripts/presubmit_cve.py \
     --repo . \
     --base "$BASE_SHA" \
     --head HEAD \
     --bomtree "$(command -v bomtree)"
   ```

   Confirm exit code `0` (`CVE presubmit PASS`, `blocking=0`) and verify the fixed CVEs appear under **Patched CVEs declared** (for patches) or **Resolved vs base** (for version upgrades).
4. Clean up temporary `/tmp/bomtree-cves`, `/tmp/test.bt`, and extraction directories.

## 5. Open or update the PR

Follow **Pull Request Scope** in `AGENTS.md`: **one binary package per PR** (plus any directly required `sources/` updates). List every fixed CVE ID and link either the upstream release notes (for upgrades) or the upstream commit SHA(s) (for backported patches) in the PR description.

```bash
git push -u origin "<branch>"
gh pr create -R bomtree/bomtree \
  --title "Fix CVEs in <pkg>" \
  --body "Remediates <CVE-IDs> in \`<pkg>\`.

<Upstream release URL or backported commit links>"
```

If contributing from a fork without direct push access to `bomtree/bomtree`, push to your fork remote (e.g., `git push -u fork "<branch>"`) and pass `--head <your-user>:<branch>` to `gh pr create` (or open the PR using GitHub's compare link).
