load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "pkg-config",
    version = "0.29.2",
    license = "GPL-2.0-or-later",
    src = https_tarball(
        url = "https://pkgconfig.freedesktop.org/releases/pkg-config-0.29.2.tar.gz",
        hash = "sha256:6fc69c01688c9458a57eb9a1664c9aba372ccda420a02bf4429fe610e7e7d591",
        strip_prefix = "pkg-config-0.29.2",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
    env = {"CFLAGS": "-O2 -Wno-int-conversion -Wno-incompatible-pointer-types"},
    configure_flags = ["--prefix=/usr", "--with-internal-glib", "--disable-host-tool"],
)
