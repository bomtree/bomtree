load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "pcre2",
    version = "10.44",
    license = "BSD-3-Clause",
    src = https_tarball(
        url = "https://github.com/PCRE2Project/pcre2/releases/download/pcre2-10.44/pcre2-10.44.tar.bz2",
        hash = "sha256:d34f02e113cf7193a1ebf2770d3ac527088d485d4e047ed10e5d217c6ef5de96",
        strip_prefix = "pcre2-10.44",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc"],
    configure_flags = ["--prefix=/usr", "--libdir=/usr/lib", "--enable-pcre2-16", "--enable-pcre2-32", "--disable-static"],
)
