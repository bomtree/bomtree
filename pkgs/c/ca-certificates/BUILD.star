load("//lib/fetch.star", "https")

package(
    name = "ca-certificates",
    version = "20241126",
    kind = "binary",
    license = "MPL-2.0",
    purl = "pkg:bomtree/ca-certificates@20241126",
    src = https(
        url = "https://curl.se/ca/cacert-2024-11-26.pem",
        hash = "sha256:bb1782d281fe60d4a2dcf41bc229abe3e46c280212597d4abcc25bddf667739b",
    ),
    outputs = ["out"],
    build_cmd = "\n".join([
        'install -Dm644 cacert-2024-11-26.pem "$OUT/out/usr/share/factory/etc/ssl/certs/ca-certificates.crt"',
        'install -Dm644 cacert-2024-11-26.pem "$OUT/out/usr/etc/ssl/certs/ca-certificates.crt"',
    ]),
)
