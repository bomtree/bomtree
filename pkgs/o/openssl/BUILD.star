load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "openssl",
    version = "3.3.2",
    aliases = {"3": "3.3.2"},
    default = True,
    license = "Apache-2.0",
    src = https_tarball(
        url = "https://www.openssl.org/source/openssl-3.3.2.tar.gz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000009",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc", "debug"],
)
