load("//lib/fetch.star", "https_tarball")

def _go(version, alias, hash, default = False):
    package(
        name = "go",
        version = version,
        aliases = {alias: version},
        default = default,
        kind = "binary",
        license = "BSD-3-Clause",
        purl = "pkg:bomtree/go@{v}".format(v = version),
        src = https_tarball(
            url = "https://go.dev/dl/go{v}.src.tar.gz".format(v = version),
            hash = hash,
        ),
        runtime_deps = ["//pkgs/g/glibc"],
        outputs = ["out", "doc"],
        build_cmd = 'cd src && ./make.bash && install -d "$OUT/out/usr/lib/go" && cp -a ../* "$OUT/out/usr/lib/go/"',
    )

_go("1.23.2", "1.23", "sha256:0000000000000000000000000000000000000000000000000000000000000010", default = False)
_go("1.24.3", "1.24", "sha256:0000000000000000000000000000000000000000000000000000000000000011", default = True)
