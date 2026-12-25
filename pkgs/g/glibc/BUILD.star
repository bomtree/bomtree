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
    outputs = ["out", "dev", "debug"],
    build_cmd = "\n".join([
        'find . \\( -name aclocal.m4 -o -name configure -o -name config.h.in -o -name Makefile.in -o -name "*.info" \\) -exec touch {} +',
        "mkdir -p build",
        "cd build",
        "../configure --prefix=/usr --libdir=/usr/lib --disable-werror --enable-kernel=5.4 --without-selinux MAKEINFO=true",
        'make -j"$(nproc)" MAKEINFO=true',
        'make install DESTDIR="$OUT/out" MAKEINFO=true',
    ]),
)
