load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "coreutils",
    version = "9.5",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/coreutils/coreutils-9.5.tar.xz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000012",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
)
