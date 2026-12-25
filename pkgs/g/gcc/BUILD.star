load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "gcc",
    version = "14.2.0",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/gcc/gcc-14.2.0/gcc-14.2.0.tar.xz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000002",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc"],
)
