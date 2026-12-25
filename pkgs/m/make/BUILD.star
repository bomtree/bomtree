load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "make",
    version = "4.4.1",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/make/make-4.4.1.tar.gz",
        hash = "sha256:dd16fb1d67bfab79a72f5e8390735c49e3e8e70b4945a15ab1f81ddb78658fb3",
        strip_prefix = "make-4.4.1",
    ),
    build_deps = ["//pkgs/g/gcc"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
    configure_flags = ["--prefix=/usr", "--disable-nls", "--without-guile"],
)
