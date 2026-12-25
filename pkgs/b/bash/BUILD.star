load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "bash",
    version = "5.2.37",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/bash/bash-5.2.37.tar.gz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000011",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
)
