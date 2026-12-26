load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

c_package(
    name = "openssl",
    version = "3.3.2",
    aliases = {"3": "3.3.2"},
    default = True,
    license = "Apache-2.0",
    src = https_tarball(
        url = "https://github.com/openssl/openssl/releases/download/openssl-3.3.2/openssl-3.3.2.tar.gz",
        hash = "sha256:2e8a40b01979afe8be0bbfb3de5dc1c6709fedb46d6c89c10da114ab5fc3d281",
        strip_prefix = "openssl-3.3.2",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make", "//pkgs/p/perl"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "dev", "doc", "debug"],
    build_cmd = "\n".join([
        'sed -i "s/|| time()/\\/\\/ time()/" util/mkbuildinf.pl',
        "./Configure linux-x86_64 --prefix=/usr --libdir=lib --openssldir=/etc/ssl shared no-tests",
        'make -j"$(nproc)"',
        'make install_sw DESTDIR="$OUT/out"',
    ]),
)
