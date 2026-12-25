load("//lib/fetch.star", "https_tarball")

package(
    name = "ca-certificates",
    version = "20240924",
    kind = "binary",
    license = "MPL-2.0",
    purl = "pkg:bomtree/ca-certificates@20240924",
    src = https_tarball(
        url = "https://example.invalid/ca-certificates-20240924.tar.gz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000007",
    ),
    outputs = ["out"],
    build_cmd = 'install -Dm644 ca-bundle.crt "$OUT/out/usr/share/factory/etc/ssl/certs/ca-certificates.crt"',
)
