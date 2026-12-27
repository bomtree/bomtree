# AGENTS.md

Guidelines for contributors and AI agents working on package recipes in `bomtree/bomtree`.

## Repository Layout

- `pkgs/<first-letter>/<pkg>/BUILD.bt` — binary package recipes (built into `/usr` outputs)
- `sources/` — source-only dependency definitions (`sources/c/`, `sources/go-mod/`, and `sources/cargo/` as needed)
- `lib/` — shared Starlark helpers:
  - `lib/fetch.bt` — Phase 1 fetch constructors (`https`, `https_tarball`, `git`, `oci`)
  - `lib/c.bt` — C / Autotools helpers (`c_package`, `autotools_package`)
  - `lib/go.bt` — Go package helper (`go_package`)
  - `lib/rust.bt` — Rust / Cargo package helper (`rust_package`)
  - `lib/systemd.bt` — systemd unit helpers

## Pull Request Scope

- **One new package per PR**: Only add (or update) **one binary package** under `pkgs/` in a single pull request.
- **Source dependencies are allowed in small numbers**: A PR may include a few `kind = "source"` dependency packages under `sources/` (e.g., `sources/c/...`, `sources/go-mod/...`, or `sources/cargo/...`) that are directly required by that package.
- **Do not bundle extra binary packages**: If a required shared library, runtime dependency, or build tool under `pkgs/` is missing, open a separate PR for it first and build on top of it after it lands.

## When to Use `extra_srcs` vs Dependencies

`extra_srcs` (mounted read-only at `$SRC_EXTRA/<key>` during Phase 2) must **only** be used for files that are clearly part of that single package itself and are **not** third-party libraries or external dependencies.

- **Allowed in `extra_srcs`**:
  - A companion datafile published as part of the same package's release.
  - The package's own bootstrap archive (for example, Go's prebuilt bootstrap toolchain in `pkgs/g/go/BUILD.bt`).
- **Not allowed in `extra_srcs`**:
  - Any third-party library, vendored dependency, or separate upstream project.
  - Use **`runtime_deps` / `build_deps`** referencing a binary package under `pkgs/` (preferred).
  - Use **`source_deps` / `go_deps` / `cargo_deps`** referencing a `kind = "source"` package under `sources/` when an upstream build requires an in-tree source dependency, so it remains tracked in the dependency graph, SBOM, and CVE scans.

## Recipe Conventions

- Use the appropriate helper from `//lib/c.bt`, `//lib/go.bt`, `//lib/rust.bt`, and `//lib/fetch.bt`.
- Set accurate `license`, `homepage`, and real verified `sha256:` hashes (never placeholders).
- Add a `test_cmd` whenever practical (e.g., verifying `<bin> --version` or a quick smoke check against the installed binary). `bomtree build` runs `test_cmd` automatically after building.
- Keep Phase 2 builds hermetic:
  - Builds run offline (`CLONE_NEWNET`); never fetch files during `build_cmd`.
  - Explicitly disable optional host-library auto-detection (e.g., `--disable-nls`, `--without-...`).
  - Install into the merged-`/usr` layout (`$OUT/out/usr/bin`, `$OUT/out/usr/lib`, etc.) and handle `ctx.target.os == "darwin"` cleanly where supported.
- **Default versions**: Omitting the version in a dependency ref (e.g., `//pkgs/z/zlib`) selects the sole version in `BUILD.bt`, or the single version marked `default = True` when multiple versions exist.

## Testing Additions

Bomtree evaluates **Git commits**, not uncommitted working tree files. Commit your changes locally before running `bomtree`, and place any temporary workspace file outside the repository (e.g., `/tmp/test.bt`) so it is not accidentally committed.

1. Create `/tmp/test.bt` pointing to your local checkout:

   ```starlark
   repos = {
       "bomtree": repo(
           url = "file:///absolute/path/to/bomtree",
           rev = "HEAD",
       ),
   }
   ```

2. Evaluate, fetch, build, and smoke-test the package:

   ```bash
   # Inspect the evaluated dependency DAG without fetching or building
   bomtree eval -f /tmp/test.bt --tree bomtree#<pkg>
   bomtree eval -f /tmp/test.bt --target x86_64 --tree bomtree#<pkg>
   bomtree eval -f /tmp/test.bt --target aarch64 --tree bomtree#<pkg>

   # Fetch and verify all source hashes (Phase 1)
   bomtree fetch -f /tmp/test.bt bomtree#<pkg>

   # Build the package and run test_cmd (Phase 2)
   bomtree build -f /tmp/test.bt bomtree#<pkg>

   # Dev fallback if you don't have a bootstrapped store yet
   bomtree build --store /tmp/bt-store -f /tmp/test.bt --host-toolchain bomtree#<pkg>

   # Smoke-test the installed binary in an isolated environment
   bomtree run -f /tmp/test.bt bomtree#<pkg> -- <cmd> --version
   bomtree shell -f /tmp/test.bt bomtree#<pkg>

   # Optional: verify SPDX SBOM output
   bomtree sbom -f /tmp/test.bt --format spdx bomtree#<pkg>
   ```

   *(If you pass `--store /tmp/bt-store` to `build`, pass the same `--store` flag to `run` and `sbom`.)*

3. Remove `/tmp/test.bt` when done if desired.

## Update Outdated

### 1. Fetch the latest outdated package list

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

### 2. Check for an existing branch or open PR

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

### 3. Update and test each package in its own PR

Follow **Pull Request Scope**: **one binary package update per PR** (plus any directly required `sources/` updates such as Go modules or Cargo crates). Never combine multiple unrelated binary package updates into one PR.

1. Create a dedicated branch from `origin/main` using the convention `update-<pkg>-<new_version>`:

   ```bash
   git fetch origin main
   git checkout -b "update-<pkg>-<new_version>" FETCH_HEAD
   ```

2. Verify the upstream release at `release_url` / `candidate_download_url`, download the archive to compute its real `sha256:` hash, and update `<file_path>` (version, URL, hash, `test_cmd` if version-checked, and any changed `sources/` dependencies).
3. Check `git grep "<pkg>:"` to see if any other recipe pins the old version; keep the old version alongside the new `default = True` version if needed.
4. Core bootstrap toolchain packages (`linux-headers`, `glibc`, `gcc`, `binutils`, `bash`, `coreutils`, `gawk`, `make`, `m4`, `openssl`, `pcre2`, etc.) **should still be updated**—do not skip them solely because they are in the bootstrap set. Check carefully for breaking or incompatible changes (and bootstrap stage impact); if a major update may break downstream packages, keep the previous version alongside the new version in `BUILD.bt` (for example, keeping two major versions of a compiler or library with `default = True` on the chosen default so packages that need the older major version can pin it).
5. Commit your changes locally and verify using **Testing Additions** (`bomtree eval` for `x86_64` and `aarch64`, `bomtree fetch`, `bomtree build` with `test_cmd`, and `bomtree run`).

### 4. Push and open the PR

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

## CI Presubmit

Pull requests against `main` run `.github/workflows/presubmit.yml`, which detects all packages with changed input hashes relative to the base commit and builds them (including `test_cmd`) on both Linux `x86_64` and `aarch64`.
