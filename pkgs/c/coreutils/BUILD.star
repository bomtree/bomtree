load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "autotools_package")

autotools_package(
    name = "coreutils",
    version = "9.5",
    license = "GPL-3.0-or-later",
    src = https_tarball(
        url = "https://ftp.gnu.org/gnu/coreutils/coreutils-9.5.tar.xz",
        hash = "sha256:cd328edeac92f6a665de9f323c93b712af1858bc2e0d88f3f7100469470a1b8a",
        strip_prefix = "coreutils-9.5",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    runtime_deps = ["//pkgs/g/glibc"],
    outputs = ["out", "doc"],
    env = {"FORCE_UNSAFE_CONFIGURE": "1"},
    configure_flags = [
        "--prefix=/usr",
        "--disable-nls",
        "--without-libgmp",
        "--without-selinux",
        "--without-openssl",
        "--disable-acl",
        "--disable-xattr",
        "--disable-libcap",
    ],
)
