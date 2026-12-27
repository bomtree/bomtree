---
name: update-outdated
description: Fetch the latest outdated package list from the bomtree/bomtree Update Check workflow, check for existing branches or open PRs, and open one tested PR per outdated package. Use when asked to update outdated packages or process Update Check results.
---

# Update Outdated Packages

## 1. Fetch the latest outdated package list

The `Update Check` workflow (`.github/workflows/update-check.yml`) runs periodically and uploads a `package-updates` artifact containing `updates.md` (human-readable summary) and `updates.json` (structured entries with `kind`, `name`, `file_path`, `current_latest`, `upstream_latest`, `candidate_download_url`, `release_url`, etc.).

```bash
RUN_ID="$(gh run list -R bomtree/bomtree -w update-check.yml --status success -L 1 --json databaseId -q '.[0].databaseId')"
rm -rf /tmp/bomtree-updates && mkdir -p /tmp/bomtree-updates
gh run download "$RUN_ID" -R bomtree/bomtree -n package-updates -D /tmp/bomtree-updates

# View Markdown summary or inspect structured entries
cat /tmp/bomtree-updates/updates.md
jq -r '.updates[] | "\(.kind)\t\(.name)\t\(.current_latest)\t->\t\(.upstream_latest)\t\(.file_path)"' /tmp/bomtree-updates/updates.json
```

Sanity-check the entries before opening PRs: skip obvious false positives (for example, an older version with unusual formatting sorting higher than `current_latest`, or pre-release/broken tags). If a package persistently misfires, add an override in `.github/update-check-config.json` in a separate PR.

## 2. Check for an existing branch or open PR

Before creating a branch or editing files for `<pkg>` -> `<new_version>`, check whether work is already in progress or already merged:

```bash
git fetch --all --prune

# Check open PRs on bomtree/bomtree mentioning the package
gh pr list -R bomtree/bomtree --state open --search "<pkg>" --json number,title,headRefName,url

# Check existing local and remote branches (including upstream in single-branch clones)
git branch -a --list "*<pkg>*"
git ls-remote --heads https://github.com/bomtree/bomtree.git "*<pkg>*"
```

- If an open PR or active update branch already exists for `<pkg>` (for example, `update-<pkg>-*`), **skip** that package to avoid duplicate PRs.
- Also check `file_path` on `origin/main` to confirm `<new_version>` was not already merged after the last `Update Check` run.

## 3. Update and test each package in its own PR

Follow **Pull Request Scope** in `AGENTS.md`: **one binary package update per PR** (plus any directly required `sources/` updates such as Go modules or Cargo crates). Never combine multiple unrelated binary package updates into one PR.

1. Create a dedicated branch from `origin/main` using the convention `update-<pkg>-<new_version>`:

   ```bash
   git fetch origin main
   git checkout -b "update-<pkg>-<new_version>" FETCH_HEAD
   ```

2. Verify the upstream release at `release_url` / `candidate_download_url`, download the archive to compute its real `sha256:` hash, and update `<file_path>` (version, URL, hash, `test_cmd` if version-checked, and any changed `sources/` dependencies).
3. Check `git grep "<pkg>:"` to see if any other recipe pins the old version; keep the old version alongside the new `default = True` version if needed.
4. Core bootstrap toolchain packages (`linux-headers`, `glibc`, `gcc`, `binutils`, `bash`, `coreutils`, `gawk`, `make`, `m4`, `openssl`, `pcre2`, etc.) **should still be updated**—do not skip them solely because they are in the bootstrap set. Check carefully for breaking or incompatible changes (and bootstrap stage impact); if a major update may break downstream packages, keep the previous version alongside the new version in `BUILD.bt` (for example, keeping two major versions of a compiler or library with `default = True` on the chosen default so packages that need the older major version can pin it).
5. Commit your changes locally and verify using **Testing Additions** in `AGENTS.md` (`bomtree eval` for `x86_64` and `aarch64`, `bomtree fetch`, `bomtree build` with `test_cmd`, and `bomtree run`).

## 4. Push and open the PR

Push the branch and open a PR against `bomtree/bomtree` `main`:

```bash
git push -u origin "update-<pkg>-<new_version>"
gh pr create -R bomtree/bomtree \
  --title "Update <pkg> to <new_version>" \
  --body "Updates \`<pkg>\` from \`<old_version>\` to \`<new_version>\`.

Upstream release: <release_url>"
```

If you are contributing from a fork without direct push access to `bomtree/bomtree`, push to your fork remote (e.g., `git push -u fork "update-<pkg>-<new_version>"`) and pass `--head <your-user>:update-<pkg>-<new_version>` to `gh pr create` (or open the PR using GitHub's compare link).

Clean up `/tmp/bomtree-updates` and `/tmp/test.bt` when done.
