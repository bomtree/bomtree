load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "zlib",
    version = "1.3.1",
    license = "Zlib",
    src = https_tarball(
        url = "https://zlib.net/zlib-1.3.1.tar.xz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000005",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "debug"],
)
