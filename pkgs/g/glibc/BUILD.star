load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "glibc",
    version = "2.40",
    license = "LGPL-2.1-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/glibc/glibc-2.40.tar.xz",
        hash = "sha256:19a890175e9263d748f627993de6f4b1af9cd21e03f080e4bfb3a1fac10205a2",
        strip_prefix = "glibc-2.40",
    ),
    build_deps = ["//pkgs/l/linux-headers"],
    outputs = ["out", "dev", "debug"],
    env = {
        "CFLAGS": "-O2 -g0 -U_FORTIFY_SOURCE",
        "CPPFLAGS": "-U_FORTIFY_SOURCE",
    },
    build_cmd = "\n".join([
        'find . \\( -name aclocal.m4 -o -name configure -o -name config.h.in -o -name Makefile.in -o -name "*.info" \\) -exec touch {} +',
        "mkdir -p build",
        "cd build",
        "../configure --prefix=/usr --libdir=/usr/lib --disable-werror --enable-kernel=5.4 --without-selinux --disable-nscd --disable-profile libc_cv_slibdir=/usr/lib libc_cv_rtlddir=/usr/lib64 MAKEINFO=true",
        'make -j"$(nproc)" MAKEINFO=true',
        'make install DESTDIR="$OUT/out" MAKEINFO=true',
        # Normalize any non-usr/ directories installed by glibc into merged-/usr layout.
        'for d in lib64 lib sbin bin; do if [ -d "$OUT/out/$d" ] && [ ! -L "$OUT/out/$d" ]; then mkdir -p "$OUT/out/usr/$d"; cp -a "$OUT/out/$d/." "$OUT/out/usr/$d/"; rm -rf "$OUT/out/$d"; fi; done',
        'if [ -d "$OUT/out/etc" ]; then mkdir -p "$OUT/out/usr/share/factory/etc"; cp -a "$OUT/out/etc/." "$OUT/out/usr/share/factory/etc/"; rm -rf "$OUT/out/etc"; fi',
        # Guarantee /usr/lib64/ld-linux-x86-64.so.2 exists for x86_64 PT_INTERP.
        'if [ "$(uname -m)" = "x86_64" ] && [ ! -e "$OUT/out/usr/lib64/ld-linux-x86-64.so.2" ] && [ -e "$OUT/out/usr/lib/ld-linux-x86-64.so.2" ]; then mkdir -p "$OUT/out/usr/lib64"; ln -sf ../lib/ld-linux-x86-64.so.2 "$OUT/out/usr/lib64/ld-linux-x86-64.so.2"; fi',
        # Verify core runtime & linker script exist.
        'test -e "$OUT/out/usr/lib/libc.so.6"',
        'test -e "$OUT/out/usr/lib/libc.so"',
        'test -e "$OUT/out/usr/lib64/ld-linux-x86-64.so.2" || [ "$(uname -m)" != "x86_64" ]',
    ]),
)
