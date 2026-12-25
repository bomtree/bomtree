load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "make",
    version = "4.4.1",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/make/make-4.4.1.tar.gz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000003",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
)
