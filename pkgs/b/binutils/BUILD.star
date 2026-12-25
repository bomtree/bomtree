load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "binutils",
    version = "2.43.1",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/binutils/binutils-2.43.1.tar.xz",
        hash = "sha256:13f74202a3c4c51118b797a39ea4200d3f6cfbe224da6d1d95bb938480132dfd",
        strip_prefix = "binutils-2.43.1",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc", "//pkgs/z/zlib"],
    outputs = ["out", "dev", "doc"],
    build_cmd = "\n".join([
        'find . \\( -name aclocal.m4 -o -name configure -o -name config.h.in -o -name Makefile.in -o -name "*.info" \\) -exec touch {} +',
        'for s in $(find . -name "*.l" -o -name "*.y"); do b="${s%.*}"; for g in "$b.c" "$b.h"; do [ -e "$g" ] && touch "$g" || true; done; done',
        "mkdir -p build",
        "cd build",
        "../configure --prefix=/usr --libdir=/usr/lib --disable-nls --disable-werror --enable-gprofng=no --enable-deterministic-archives --without-zstd --without-debuginfod --with-system-zlib MAKEINFO=true",
        'make -j"$(nproc)" MAKEINFO=true',
        'make install DESTDIR="$OUT/out" MAKEINFO=true',
        'rm -f "$OUT/out/usr/lib/"*.la',
    ]),
)
