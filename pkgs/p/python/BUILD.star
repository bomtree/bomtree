load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

def _python(version, alias, hash, default = False):
    autotools_package(
        name = "python",
        version = version,
        aliases = {alias: version},
        default = default,
        license = "PSF-2.0",
        src = https_tarball(
            url = "https://www.python.org/ftp/python/{v}/Python-{v}.tar.xz".format(v = version),
            hash = hash,
            strip_prefix = "Python-{v}".format(v = version),
        ),
        build_deps = ["//pkgs/g/gcc", "//pkgs/m/make", "//pkgs/p/pkg-config"],
        runtime_deps = ["//pkgs/g/glibc", "//pkgs/o/openssl:3", "//pkgs/z/zlib"],
        outputs = ["out", "dev", "doc", "debug"],
        env = {"PYTHONHASHSEED": "0"},
        configure_flags = ["--prefix=/usr", "--libdir=/usr/lib", "--with-ensurepip=no", "--disable-test-modules"],
    )

_python("3.12.7", "3.12", "sha256:0000000000000000000000000000000000000000000000000000000000000012", default = False)
_python("3.13.0", "3.13", "sha256:086de5882e3cb310d4dca48457522e2e48018ecd43da9cdf827f6a0759efb07d", default = True)
