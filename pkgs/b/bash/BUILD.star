load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "bash",
    version = "5.2.37",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/bash/bash-5.2.37.tar.gz",
        hash = "sha256:9599b22ecd1d5787ad7d3b7bf0c59f312b3396d1e281175dd1f8a4014da621ff",
        strip_prefix = "bash-5.2.37",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
    env = {
        "bash_cv_termcap_lib": "gnutermcap",
        "CFLAGS": "-O2 -Wno-implicit-function-declaration",
    },
    configure_flags = ["--prefix=/usr", "--without-bash-malloc", "--without-curses", "--disable-nls"],
)
