load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "bison",
    version = "3.8.2",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/bison/bison-3.8.2.tar.xz",
        hash = "sha256:9bba0214ccf7f1079c5d59210045227bcf619519840ebfa80cd3849cff5a5bf2",
        strip_prefix = "bison-3.8.2",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make", "//pkgs/m/m4"],
    runtime_deps = ["//pkgs/g/glibc", "//pkgs/m/m4"],
    outputs = ["out", "doc"],
    configure_flags = ["--prefix=/usr", "--disable-nls"],
)
