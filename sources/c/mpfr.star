load("//lib/fetch.star", "https_tarball")

package(
    name = "c/mpfr",
    version = "4.2.1",
    kind = "source",
    license = "LGPL-3.0-or-later",
    purl = "pkg:gnu/mpfr@4.2.1",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/mpfr/mpfr-4.2.1.tar.xz",
        hash = "sha256:277807353a6726978996945af13e52829e3abd7a9a5b7fb2793894e18f1fcbb2",
        strip_prefix = "mpfr-4.2.1",
    ),
)
