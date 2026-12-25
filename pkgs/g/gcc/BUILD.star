load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "gcc",
    version = "14.2.0",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/gcc/gcc-14.2.0/gcc-14.2.0.tar.xz",
        hash = "sha256:a7b39bc69cbf9e25826c5a60ab26477001f7c08d85cec04bc0e29cabed6f3cc9",
        strip_prefix = "gcc-14.2.0",
    ),
    build_deps = ["//pkgs/l/linux-headers"],
    runtime_deps = ["//pkgs/g/glibc"],
    source_deps = [
        "//sources/c/gmp:6.3.0",
        "//sources/c/mpfr:4.2.1",
        "//sources/c/mpc:1.3.1",
    ],
    outputs = ["out", "dev", "doc"],
    env = {
        "CFLAGS": "-O2 -g0",
        "CXXFLAGS": "-O2 -g0",
        "CFLAGS_FOR_TARGET": "-O2 -g0",
        "CXXFLAGS_FOR_TARGET": "-O2 -g0",
    },
    build_cmd = "\n".join([
        'cp -a /src/deps/c/gmp@6.3.0 gmp',
        'cp -a /src/deps/c/mpfr@4.2.1 mpfr',
        'cp -a /src/deps/c/mpc@1.3.1 mpc',
        "sed -i -e '/m64=/s/lib64/lib/' gcc/config/i386/t-linux64",
        'find . \\( -name aclocal.m4 -o -name configure -o -name config.h.in -o -name Makefile.in -o -name "*.info" -o -name "*.gmo" \\) -exec touch {} +',
        'for s in $(find . -name "*.l" -o -name "*.y"); do b="${s%.*}"; for g in "$b.c" "$b.cc" "$b.h" "$b.hh"; do [ -e "$g" ] && touch "$g" || true; done; done',
        "mkdir -p build",
        "cd build",
        "../configure --prefix=/usr --libdir=/usr/lib --libexecdir=/usr/libexec --enable-languages=c,c++ --disable-multilib --disable-bootstrap --disable-nls --disable-lto --disable-libstdcxx-pch --disable-libcc1 --disable-libsanitizer --disable-libvtv --disable-libquadmath --disable-libitm --disable-libssp --disable-libgomp --disable-plugin --without-zstd --without-isl --enable-default-pie --enable-default-ssp MAKEINFO=true",
        'make -j"$(nproc)" MAKEINFO=true',
        'make install DESTDIR="$OUT/out" MAKEINFO=true',
        'ln -sf gcc "$OUT/out/usr/bin/cc"',
        'ln -sf g++ "$OUT/out/usr/bin/c++"',
        'if [ -d "$OUT/out/usr/lib64" ] && [ ! -L "$OUT/out/usr/lib64" ]; then mkdir -p "$OUT/out/usr/lib"; cp -a "$OUT/out/usr/lib64/." "$OUT/out/usr/lib/"; rm -rf "$OUT/out/usr/lib64"; fi',
        'rm -f "$OUT/out/usr/lib/"*.la',
    ]),
)
