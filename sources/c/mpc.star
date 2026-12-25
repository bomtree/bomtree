load("//lib/fetch.star", "https_tarball")

package(
    name = "c/mpc",
    version = "1.3.1",
    kind = "source",
    license = "LGPL-3.0-or-later",
    purl = "pkg:gnu/mpc@1.3.1",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/mpc/mpc-1.3.1.tar.gz",
        hash = "sha256:ab642492f5cf882b74aa0cb730cd410a81edcdbec895183ce930e706c1c759b8",
        strip_prefix = "mpc-1.3.1",
    ),
)
