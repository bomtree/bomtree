load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "glibc",
    version = "2.40",
    license = "LGPL-2.1-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/glibc/glibc-2.40.tar.xz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000001",
    ),
    outputs = ["out", "dev", "debug"],
)
