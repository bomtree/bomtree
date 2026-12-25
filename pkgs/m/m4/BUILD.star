load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "m4",
    version = "1.4.19",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/m4/m4-1.4.19.tar.xz",
        hash = "sha256:63aede5c6d33b6d9b13511cd0be2cac046f2e70fd0a07aa9573a04a82783af96",
        strip_prefix = "m4-1.4.19",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
    build_cmd = "\n".join([
        'find . \\( -name aclocal.m4 -o -name configure -o -name config.h.in -o -name Makefile.in -o -name "*.info" -o -name "*.1" \\) -exec touch {} +',
        "./configure --prefix=/usr --disable-nls",
        'make -j"$(nproc)" MAKEINFO=true ACLOCAL=true AUTOCONF=true AUTOMAKE=true AUTOHEADER=true HELP2MAN=true',
        'make install DESTDIR="$OUT/out" MAKEINFO=true ACLOCAL=true AUTOCONF=true AUTOMAKE=true AUTOHEADER=true HELP2MAN=true',
        'rm -f "$OUT/out/usr/lib/"*.la',
    ]),
)
