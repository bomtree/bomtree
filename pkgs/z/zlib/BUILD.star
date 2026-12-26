load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "zlib",
    version = "1.3.1",
    license = "Zlib",
    src = https_tarball(
        url = "https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz",
        hash = "sha256:9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23",
        strip_prefix = "zlib-1.3.1",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "debug"],
    build_cmd = "\n".join([
        "./configure --prefix=/usr --libdir=/usr/lib",
        'make -j"$(nproc)"',
        'make install DESTDIR="$OUT/out"',
    ]),
)
