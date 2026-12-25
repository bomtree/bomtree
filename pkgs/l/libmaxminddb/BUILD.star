load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "libmaxminddb",
    version = "1.11.0",
    license = "Apache-2.0",
    src = https_tarball(
        url = "https://github.com/maxmind/libmaxminddb/releases/download/1.11.0/libmaxminddb-1.11.0.tar.gz",
        hash = "sha256:b2eea79a96fed77ad4d6c39ec34fed83d45fcb75a31c58956813d58dcf30b19f",
        strip_prefix = "libmaxminddb-1.11.0",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc"],
    configure_flags = ["--prefix=/usr", "--libdir=/usr/lib", "--disable-static"],
)
