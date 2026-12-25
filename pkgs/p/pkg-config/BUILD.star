load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "pkg-config",
    version = "0.29.2",
    license = "GPL-2.0-or-later",
    src = https_tarball(
        url = "https://pkgconfig.freedesktop.org/releases/pkg-config-0.29.2.tar.gz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000004",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
)
