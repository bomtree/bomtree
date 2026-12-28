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

## Patches

Use `patches = [...]` on `package()`, `c_package()`, `autotools_package()`, `go_binary()`, or `cargo_binary()` for compatibility fixes and security backports applied to the source tree before `build_cmd` runs.

- Place unified diff `.patch` files in the package directory alongside `BUILD.bt`.
- Name each patch file after the reason it exists (e.g., `openssl4-compat.patch` or `cve-2026-1234.patch`).
- Use plain strings for non-CVE patches, and `patch("<file>", fixes = ["CVE-..."])` for security patches:

  ```starlark
  patches = [
      "openssl4-compat.patch",
      patch("cve-2026-1234.patch", fixes = ["CVE-2026-1234", "CVE-2026-1235"]),
  ]
  ```

- Only CVEs explicitly listed in `fixes = [...]` suppress findings in `bomtree cve-check` and the CVE presubmit (filenames alone do not suppress CVEs).
- `fixes` is metadata-only and excluded from `input_hash`, so tagging a late-assigned CVE ID on an existing patch does not trigger a rebuild.
- Patches are applied in declaration order, their file contents are included in `input_hash`, and both patch hashes and `fixes` are recorded in generated SBOMs.

## Recipe Conventions

- Use the appropriate helper from `//lib/c.bt`, `//lib/go.bt`, `//lib/rust.bt`, and `//lib/fetch.bt`.
- Set accurate `description` (short 1-line description), `license`, `homepage`, and real verified `sha256:` hashes (never placeholders).
- Add a `test_cmd` whenever practical (e.g., verifying `<bin> --version` or a quick smoke check against the installed binary). `bomtree build` runs `test_cmd` automatically after building in a fresh sandbox where the package's `out/usr` output and its `runtime_deps` are staged at `/usr` — **not** at `$OUT/out/usr`. Always invoke binaries via `PATH` or `/usr/...` (never `$OUT/out/usr/...`).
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

## Skills

Task-specific runbooks live under `.agents/skills/`:

- **Update Outdated** (`.agents/skills/update-outdated/SKILL.md`) — fetch the latest `Update Check` outdated package list, check for existing branches/PRs, and open one tested PR per package.
- **Fix CVEs** (`.agents/skills/fix-cves/SKILL.md`) — remediate CVEs from the `Daily CVE Check` workflow or failing PR CVE presubmits by upgrading to a fixed upstream version when compatible or backporting upstream patches with `patch(..., fixes = [...])`.

## CI Presubmit

Pull requests against `main` (and `prepare`) run `.github/workflows/presubmit.yml`, which detects all packages with changed input hashes relative to the base commit and builds them (including `test_cmd`) on both Linux `x86_64` and `aarch64`.

### Large Rebuilds and the `prepare` Branch

`.github/workflows/presubmit-hash-limit.yml` blocks PRs into `main` that change more than 100 binary package input hashes on any architecture (override with the `BOMTREE_MAX_CHANGED_HASHES` repository variable).

- Target mass-rebuild changes (toolchain, glibc, widely used libraries, etc.) at the `prepare` branch instead. PRs into `prepare` have no limit.
- Pushes to `prepare` run the `Postsubmit Binary Cache` and `Bootstrap Binary Cache` workflows, so the binary cache gets populated before the change reaches `main`.
- Once the cache is warm, open a PR from `prepare` into `main`. This PR is exempt from the limit. Use a merge commit (not squash) so `prepare` and `main` histories stay in sync.
