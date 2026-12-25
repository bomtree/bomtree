load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "binutils",
    version = "2.43.1",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/binutils/binutils-2.43.1.tar.xz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000010",
    ),
    runtime_deps = ["//pkgs/g/glibc", "//pkgs/z/zlib"],
    outputs = ["out", "dev", "doc"],
)
