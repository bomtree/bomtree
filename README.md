# bomtree

Unified Starlark package repository for **Bomtree Linux** — all binary packages and first-class source dependencies live in one repo and are built strictly from source in 2-phase hermetic sandboxes.

The CLI, daemon, sandbox, bootstrap orchestrator, and OS image scripts live in the companion repository [`bomtree/bomtree-system`](https://github.com/bomtree/bomtree-system).

## Repository Layout

```text
bomtree/
├── REPO.bt                      # Repository metadata (schema_version, supported_platforms)
├── lib/
│   ├── fetch.bt                 # Phase 1 fetch constructors: https, https_tarball, git, oci
│   ├── c.bt                     # c_package / autotools_package helpers
│   ├── go.bt                    # go_binary / go_module_versions helpers
│   ├── rust.bt                  # cargo_binary / crate_versions helpers
│   └── systemd.bt               # systemd_service / factory_config helpers
├── pkgs/
│   └── <first-letter>/<pkg>/
│       └── BUILD.bt             # Binary package recipe(s)
└── sources/
    ├── c/                         # First-class C source deps (gmp, mpfr, mpc, ...)
    ├── go-mod/                    # Imported Go module source deps (via bomtree import)
    └── cargo/                     # Imported Rust crate source deps (via bomtree import)
```

Supported target architectures in `REPO.bt` are `x86_64` and `aarch64`.

## Package Reference & Pinning Syntax

External references follow:

```text
<repo>[@<rev>[@<commit-prefix>]]#<package>[:<version>][[feat1,-feat2,...]]
```

Examples:

- `bomtree#nginx` — default version from the `bomtree` repo alias
- `bomtree#python:3.13` — select by alias (`aliases = {"3.13": "3.13.0"}`)
- `bomtree#nginx[http3,-geoip]` — toggle feature flags
- `bomtree@v2026.12@abc1234#nginx` — pin tag `v2026.12` and verify its commit SHA starts with `abc1234` (4–40 lowercase hex chars)

Inside this repository's `.bt` files, reference other packages with intra-repo labels:

- `//pkgs/g/glibc`
- `//pkgs/o/openssl:3`
- `//pkgs/l/libmaxminddb`
- `//sources/go-mod/golang.org/x/crypto:0.28.0`
- `//sources/c/gmp:6.3.0`

## Creating a Package

### 1. Place the file and compute the upstream SHA-256

Create `pkgs/<first-letter>/<name>/BUILD.bt` (for example, `pkgs/n/nginx/BUILD.bt`). Compute the real archive hash — Bomtree never accepts unverified downloads in Phase 1:

```bash
curl -fsSL https://example.org/foo-1.2.3.tar.xz | sha256sum
```

Prefix the hex digest with `sha256:`.

### 2. C / Autotools package (`//lib/c.bt`)

`c_package` (and its alias `autotools_package`) wraps `package()` with sensible defaults (`kind = "binary"`, `outputs = ["out", "dev"]`, `purl = "pkg:bomtree/<name>@<version>"`).

```starlark
load("//lib/fetch.bt", "https_tarball")
load("//lib/c.bt", "autotools_package")

autotools_package(
    name = "pcre2",
    version = "10.44",
    license = "BSD-3-Clause",
    homepage = "https://www.pcre.org/",
    src = https_tarball(
        url = "https://github.com/PCRE2Project/pcre2/releases/download/pcre2-10.44/pcre2-10.44.tar.bz2",
        hash = "sha256:d34f02e113cf7193a1ebf2770d3ac527088d485d4e047ed10e5d217c6ef5de96",
        strip_prefix = "pcre2-10.44",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc"],
    configure_flags = [
        "--prefix=/usr",
        "--libdir=/usr/lib",
        "--enable-pcre2-16",
        "--enable-pcre2-32",
        "--disable-static",
    ],
)
```

For conditional dependencies, feature flags, or cross-compilation (`ctx.host` / `ctx.target`), pass a `lambda ctx:` (or function) to `build_deps`, `runtime_deps`, `source_deps`, `configure_flags`, `build_cmd`, or `env`:

```starlark
features = {
    "http3": feature(default = False, doc = "Enable HTTP/3 QUIC support"),
    "geoip": feature(default = False, doc = "Enable GeoIP2 module"),
},
runtime_deps = lambda ctx: [
    "//pkgs/g/glibc",
    "//pkgs/p/pcre2",
    "//pkgs/o/openssl:3",
    "//pkgs/z/zlib",
] + (["//pkgs/l/libmaxminddb"] if ctx.features.geoip else []),
```

See [pkgs/n/nginx/BUILD.bt](pkgs/n/nginx/BUILD.bt) for a full example.

### Post-build smoke tests (`test_cmd`)

Binary packages can specify an optional `test_cmd` (a shell string or `lambda ctx: ...`). Bomtree runs it after finalization (library relocation, `DT_RUNPATH` / Mach-O fixups) inside a network-isolated sandbox containing only the installed package output and its declared `runtime_deps`, with `PKG_NAME` and `PKG_VERSION` set in the environment. If `test_cmd` exits non-zero, the build fails without committing the package to the store (pass `--no-test` to `bomtree build` to skip).

```starlark
test_cmd = 'mytool --version | grep -q "$PKG_VERSION"'
```

### 3. Services & Factory Configs (`//lib/systemd.bt`)

Packages must **never** ship mutable files directly in `/etc`. Place defaults under `/usr/share/factory/etc/` and systemd unit files under `/usr/lib/systemd/system/`. On `bomtree apply`, Bomtree syncs factory configs into `/etc` with 3-way merge tracking.

```starlark
load("//lib/systemd.bt", "systemd_service", "factory_config")

unit = systemd_service(
    name = "myapp",
    description = "My application service",
    exec_start = "/usr/bin/myapp",
    after = ["network-online.target"],
)
```

Write `unit` to `"$OUT/out/usr/lib/systemd/system/myapp.service"`, and use `factory_config("myapp/myapp.conf", content)` to emit a shell snippet that writes `"$OUT/out/usr/share/factory/etc/myapp/myapp.conf"`.

### 4. Go & Rust packages (`//lib/go.bt`, `//lib/rust.bt`) and `source_deps`

Go modules, Rust crates, and bundled C source archives are modeled as first-class `kind = "source"` packages under `sources/`. This gives Bomtree offline Phase 2 builds and exact SPDX 3.0 / CycloneDX 1.6 SBOMs.

Import lockfiles directly into `sources/` using `bomtree import`:

```bash
# Imports into sources/go-mod/...
bomtree import --repo-dir . path/to/go.sum

# Imports into sources/cargo/...
bomtree import --repo-dir . path/to/Cargo.lock
```

Pass `--verify` when importing `Cargo.lock` to download and verify crate checksums during import.

Then reference the imported modules/crates in `go_binary` (via `go_deps`) or `cargo_binary` (via `crate_deps`):

```starlark
load("//lib/fetch.bt", "https_tarball")
load("//lib/go.bt", "go_binary")

go_binary(
    name = "caddy",
    version = "2.8.4",
    license = "Apache-2.0",
    src = https_tarball(
        url = "https://github.com/caddyserver/caddy/archive/refs/tags/v2.8.4.tar.gz",
        hash = "sha256:...",
    ),
    go = "//pkgs/g/go:1.23",
    runtime_deps = ["//pkgs/g/glibc", "//pkgs/c/ca-certificates"],
    go_deps = [
        "//sources/go-mod/golang.org/x/crypto:0.28.0",
        "//sources/go-mod/github.com/quic-go/quic-go:0.47.0",
    ],
    build_cmd = 'go build -trimpath -ldflags="-s -w" -o "$OUT/out/usr/bin/caddy" ./cmd/caddy',
)
```

During Phase 2, Bomtree exposes `source_deps` read-only at `/src/deps/<name>@<ver>` and automatically synthesizes offline registries at `/src/bridges/goproxy` (`GOPROXY=file:///src/bridges/goproxy`, `GOSUMDB=off`, `GOFLAGS=-mod=mod`) and `/src/bridges/cargo-vendor` (`CARGO_NET_OFFLINE=true`).

#### Patching & Bumping Go Modules and Rust Crates

When fixing a vulnerability or upgrading a single Go module or Rust crate, pick the lightest variant that matches the change:

| Scenario | Recommended approach |
| :--- | :--- |
| Fix a CVE across **all** consumers without editing `pkgs/` recipes | In-place `patches` on `sources/go-mod/` or `sources/cargo/` |
| Bump a clean patch release with **no** transitive dependency changes | `bomtree bump-dep --no-patch` (or bump the single ref in `BUILD.bt`) |
| Bump a release that **adds or upgrades** transitive dependencies | `bomtree bump-dep` (generates verified lockfile `.patch` + delta-imports `sources/`) |

**1. In-place patching on `sources/` (zero changes to dependent `BUILD.bt` files)**

Place the unified diff `.patch` file beside the `.bt` file and pass a per-version `patches` dict to `go_module_versions` or `crate_versions` (every key in `patches` must exist in `versions`):

```starlark
# sources/go-mod/golang.org/x/crypto.bt
go_module_versions(
    name = "go-mod/golang.org/x/crypto",
    license = "BSD-3-Clause",
    homepage = "https://pkg.go.dev/golang.org/x/crypto",
    versions = {
        "0.57.0": https(
            url = "https://proxy.golang.org/golang.org/x/crypto/@v/v0.57.0.zip",
            hash = "sha256:...",
        ),
    },
    patches = {
        "0.57.0": [
            patch("crypto-cve-2026-1234.patch", fixes = ["CVE-2026-1234"]),
        ],
    },
)
```

```starlark
# sources/cargo/a/ah/aho-corasick.bt
crate_versions(
    name = "cargo/aho-corasick",
    license = "MIT OR Unlicense",
    versions = {
        "1.1.5": https_tarball(
            url = "https://static.crates.io/crates/aho-corasick/aho-corasick-1.1.5.crate",
            hash = "sha256:...",
            strip_prefix = "aho-corasick-1.1.5",
        ),
    },
    patches = {
        "1.1.5": [
            patch("aho-corasick-cve-2026-5678.patch", fixes = ["CVE-2026-5678"]),
        ],
    },
)
```

At build time, Bomtree automatically:
- **Go**: unzips the module `.zip`, applies the patch, deterministically re-zips it into `/src/bridges/goproxy`, and rewrites the consumer's `go.sum` `h1:` hashes (works even with `-mod=readonly`).
- **Rust**: re-hashes patched files into `.cargo-checksum.json`'s `"files"` map while keeping `"package"` equal to the original `.crate` SHA-256, so `cargo build --locked --offline` passes with an untouched `Cargo.lock`.
- `bomtree import` preserves existing `homepage`, `maintainer`, `description`, and per-version `patches` across re-imports.

**2. Simple 1-to-1 version bumps (no lockfile `.patch`)**

When a patch release does not change transitive dependencies, update the single version ref in `go_deps` / `crate_deps` (after importing the new version into `sources/`), or run `bomtree bump-dep --no-patch`:

```bash
bomtree bump-dep --repo-dir . --no-patch caddy golang.org/x/crypto@0.58.0
bomtree bump-dep --repo-dir . --no-patch ripgrep regex@1.13.3
```

During Phase 2, Bomtree aligns `go.mod` + `go.sum` (including transitive requires from staged `.mod` files while skipping local-path `replace` targets) or updates `Cargo.lock` (`version`, `checksum`, and versioned `dependencies` entries) inside the staged build directory whenever a single unambiguous replacement version is provided.

**3. Full version bumps with transitive changes (`bomtree bump-dep`)**

When upgrading a dependency adds or bumps transitive dependencies (or when you want an explicit, reviewed lockfile `.patch` in the package directory):

```bash
# Go
bomtree bump-dep \
  --repo-dir . \
  --fixes CVE-2026-1234 \
  caddy golang.org/x/crypto@0.58.0

# Rust (custom patch filename and crate hash verification)
bomtree bump-dep \
  --repo-dir . \
  --patch-name cve-2026-5678.patch \
  --fixes CVE-2026-5678 \
  --verify \
  ripgrep regex@1.13.3

# Multi-version package (select a specific version in BUILD.bt)
bomtree bump-dep \
  --repo-dir . \
  --pkg-version 2.11.9 \
  caddy golang.org/x/net@0.61.0
```

`bomtree bump-dep` unpacks the package's source (plus existing `patches`), runs `go get <mod>@v<ver>` or `cargo update -p <crate>@<old> --precise <new>`, generates the lockfile unified diff and verifies it with Bomtree's strict patch applier, delta-imports only newly added versions into `sources/`, and updates `go_deps`/`crate_deps` and `patches` in `BUILD.bt`.

For C packages that bundle source tarballs (such as GCC building in-tree GMP, MPFR, and MPC), pass `source_deps` to `c_package(...)` and copy them from `/src/deps/...` inside `build_cmd` — see [pkgs/g/gcc/BUILD.bt](pkgs/g/gcc/BUILD.bt) and `sources/c/{gmp,mpfr,mpc}.bt`.

### 5. Multiple versions and aliases

A single `BUILD.bt` can declare multiple versions of the same package using `aliases` and `default = True` (see [pkgs/p/python/BUILD.bt](pkgs/p/python/BUILD.bt)):

```starlark
_python("3.12.7", "3.12", "sha256:...", default = False)
_python("3.13.0", "3.13", "sha256:...", default = True)
```

### 6. Phase 1 Fetch Handlers (`//lib/fetch.bt`)

| Constructor | Fields | Purpose |
| :--- | :--- | :--- |
| `https(url, hash)` | `url`, `hash` | Single file download |
| `https_tarball(url, hash, strip_prefix = "")` | `url`, `hash`, `strip_prefix` | Tarball extraction (`.tar.gz`, `.tar.bz2`, `.tar.xz`, etc.) |
| `git(url, rev, hash)` | `url`, `rev`, `hash` | Git repository checkout at a fixed ref/commit |
| `oci(url, hash)` | `url`, `hash` | OCI Distribution v2 image/layer fetch |

## Build Sandbox & Reproducibility Rules

Phase 2 builds run inside isolated Linux namespaces (`user`, `mount`, `net`, `pid`, `ipc`, `uts`) with `pivot_root`, a seccomp anti-escape filter, and **no network access (`CLONE_NEWNET`)**.

- **Paths inside the sandbox**:
  - `$SRC` (`/src/main`): read-only verified source tree
  - `/src/deps/<name>@<ver>`: read-only `source_deps`
  - `/src/bridges`: read-only offline Go/Cargo registries (when present)
  - `/build`: writable copy of `$SRC` (initial working directory)
  - `$OUT/out`, `$OUT/dev`, `$OUT/doc`, `$OUT/debug`: writable split output directories
- **Normalized environment**: `SOURCE_DATE_EPOCH=0`, `TZ=UTC`, `LC_ALL=C.UTF-8`, `HOME=/build`, `TMPDIR=/tmp`, hostname `bomtree-build`, `PATH=/usr/lib/bomtree-wrappers/bin:/usr/bin:/bin`.
- **Merged-`/usr` layout**: install binaries into `$OUT/out/usr/bin` (or `usr/sbin`), libraries into `usr/lib`, and headers into `usr/include`. Avoid leaving top-level `/etc`, `/var`, `/run`, `/lib`, `/lib64`, or `/sbin` directories in `$OUT/out`.
- **Private RPATH isolation**: after Phase 2 finishes, Bomtree relocates shared libraries (`*.so`, `*.so.*`) from `usr/lib` into `/usr/lib/bomtree/<pkg>-<hash>/`, moves headers/`pkgconfig`/`*.a`/unversioned `*.so` symlinks into `dev`, and automatically injects `-L` and `DT_RUNPATH` for every declared direct `runtime_deps` package via compiler/linker wrappers. (`glibc` and `gcc` keep their base runtime libraries in `/usr/lib`.)
- **Common pitfalls**:
  - **Equal normalized mtimes**: Bomtree normalizes source file mtimes, which can make `make` try to regenerate pre-built autotools, `*.info`, `*.1` manpages, or flex/bison outputs (`*.c`/`*.cc`/`*.h`/`*.hh`). `lib/c.bt` touches standard autotools and `*.info` files and passes `MAKEINFO=true ACLOCAL=true AUTOCONF=true AUTOMAKE=true AUTOHEADER=true`. For packages with pre-generated lex/yacc or manpage files, touch them explicitly (see `pkgs/b/binutils/BUILD.bt`, `pkgs/b/bison/BUILD.bt`, `pkgs/g/gcc/BUILD.bt`, `pkgs/m/m4/BUILD.bt`).
  - **Implicit host-library detection**: explicitly disable optional host libraries (e.g., `--without-libgmp`, `--without-zstd`, `--without-debuginfod`, `--without-curses`, `--without-guile`, `--disable-nls`) so Stage 0 builds do not leak host distro libraries.
  - **Perl truthiness with `SOURCE_DATE_EPOCH=0`**: scripts using `$ENV{'SOURCE_DATE_EPOCH'} || time()` treat `"0"` as falsy (see `pkgs/o/openssl/BUILD.bt` for patching `||` to `//`).

### Output Splits & Remote Cache Pulling

Packages can produce multiple output splits (`out`, `dev`, `doc`, `debug`). When pulling prebuilt artifacts from the remote binary cache, Bomtree downloads only the splits needed for the requested operation:

| Scenario | Splits pulled |
| :--- | :--- |
| Root targets and their transitive `runtime_deps` (default `bomtree build`, `run`, `shell`, `apply`) | `out` only |
| `build_deps` and their transitive `runtime_deps` | `out`, `dev` |
| Explicitly requested splits (e.g., `bomtree oci --outputs out,doc`) | Requested splits for roots and their transitive `runtime_deps` (plus `out` and `dev` for `build_deps`) |
| `bomtree bootstrap` | `out`, `dev` for bootstrap graph packages |
| Phase 2 cache miss (lazy on-demand pull) | Missing `dev` splits for staged `build_deps` and `runtime_deps` (and their transitive `runtime_deps`) when the dependency defines a `dev` split |

- **On-demand (lazy) pull during Phase 2 builds**: When a package misses the cache and builds from source, staging its `build_deps` and `runtime_deps` (recursively across transitive `runtime_deps`) needs both `out` and `dev` (if present). If a dependency was previously substituted or cached locally with only `out` (for example, a library referenced solely via `runtime_deps`), Bomtree lazily pulls its missing `dev` split from the remote cache on demand.
- **Unrequested splits**: `doc`, `debug`, and `dev` on cache-hit roots or runtime-only closures are skipped and not downloaded unless explicitly requested or required by a downstream Phase 2 build.

## Testing & Verifying a Package

Commit your changes locally (Bomtree evaluates Git commits, not uncommitted working trees), create a temporary `bomtree.bt` pointing to your local checkout:

```starlark
repos = {
    "bomtree": repo(
        url = "file:///path/to/bomtree",
        rev = "<commit-sha-or-branch>",
    ),
}
```

Then evaluate, build, run, and inspect the SBOM:

```bash
# Inspect the evaluated dependency DAG without fetching or building
bomtree eval -f bomtree.bt --tree bomtree#mypkg

# Build with host /usr layered underneath (dev / Stage-0 mode)
bomtree build --store /tmp/bt-store -f bomtree.bt --host-toolchain bomtree#mypkg

# Build against a native Bomtree /usr (zero host /usr)
bomtree build --store /tmp/bt-store -f bomtree.bt --extra-usr /path/to/stage-usr bomtree#mypkg

# Run a command inside the package's isolated namespace
bomtree run --store /tmp/bt-store -f bomtree.bt bomtree#mypkg -- mypkg --version

# Emit SPDX 3.0 or CycloneDX 1.6 SBOM JSON
bomtree sbom --store /tmp/bt-store -f bomtree.bt --format spdx bomtree#mypkg
```

## License

The `.bt` package recipes and helpers in this repository are licensed under the Apache License, Version 2.0. See [LICENSE](LICENSE) for details. Upstream software built by these recipes remains under each package's own declared `license`.
