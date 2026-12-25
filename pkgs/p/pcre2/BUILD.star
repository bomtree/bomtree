load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "pcre2",
    version = "10.44",
    license = "BSD-3-Clause",
    src = https_tarball(
        url = "https://github.com/PCRE2Project/pcre2/releases/download/pcre2-10.44/pcre2-10.44.tar.bz2",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000006",
    ),
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc"],
)
