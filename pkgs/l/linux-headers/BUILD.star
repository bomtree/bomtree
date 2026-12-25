load("//lib/fetch.star", "https_tarball")

package(
    name = "linux-headers",
    version = "6.8.12",
    kind = "binary",
    license = "GPL-2.0-only",
    purl = "pkg:bomtree/linux-headers@6.8.12",
    src = https_tarball(
        url = "https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.8.12.tar.xz",
        hash = "sha256:19b31956d229b5b9ca5671fa1c74320179682a3d8d00fc86794114b21da86039",
        strip_prefix = "linux-6.8.12",
    ),
    outputs = ["out"],
    build_cmd = "\n".join([
        "make mrproper",
        "make headers",
        "find usr/include -type f ! -name '*.h' -delete",
        'mkdir -p "$OUT/out/usr"',
        'cp -r usr/include "$OUT/out/usr/"',
    ]),
)
