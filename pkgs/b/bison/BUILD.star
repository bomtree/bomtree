load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "bison",
    version = "3.8.2",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/bison/bison-3.8.2.tar.xz",
        hash = "sha256:9bba0214ccf7f1079c5d59210045227bcf619519840ebfa80cd3849cff5a5bf2",
        strip_prefix = "bison-3.8.2",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make", "//pkgs/m/m4"],
    runtime_deps = ["//pkgs/g/glibc", "//pkgs/m/m4"],
    outputs = ["out", "doc"],
    build_cmd = "\n".join([
        'find . \\( -name aclocal.m4 -o -name configure -o -name config.h.in -o -name Makefile.in -o -name "*.info" -o -name "*.1" \\) -exec touch {} +',
        'for s in $(find . -name "*.l" -o -name "*.y"); do b="${s%.*}"; for g in "$b.c" "$b.h"; do [ -e "$g" ] && touch "$g" || true; done; done',
        "./configure --prefix=/usr --disable-nls",
        'make -j"$(nproc)" MAKEINFO=true ACLOCAL=true AUTOCONF=true AUTOMAKE=true AUTOHEADER=true HELP2MAN=true',
        'make install DESTDIR="$OUT/out" MAKEINFO=true ACLOCAL=true AUTOCONF=true AUTOMAKE=true AUTOHEADER=true HELP2MAN=true',
        'rm -f "$OUT/out/usr/lib/"*.la',
    ]),
)
