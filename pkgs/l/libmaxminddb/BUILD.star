load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "libmaxminddb",
    version = "1.11.0",
    license = "Apache-2.0",
    src = https_tarball(
        url = "https://github.com/maxmind/libmaxminddb/releases/download/1.11.0/libmaxminddb-1.11.0.tar.gz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000008",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc"],
)
