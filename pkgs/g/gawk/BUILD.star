load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "gawk",
    version = "5.3.1",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/gawk/gawk-5.3.1.tar.xz",
        hash = "sha256:694db764812a6236423d4ff40ceb7b6c4c441301b72ad502bb5c27e00cd56f78",
        strip_prefix = "gawk-5.3.1",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
    configure_flags = ["--prefix=/usr", "--disable-nls", "--without-mpfr", "--without-readline"],
)
