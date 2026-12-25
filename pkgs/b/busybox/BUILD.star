load("//lib/fetch.star", "https_tarball")

_APPLETS = [
    "sh", "ash", "mount", "umount", "switch_root", "poweroff", "reboot",
    "findfs", "losetup", "insmod", "ls", "cat", "cp", "mv", "rm", "mkdir",
    "ln", "touch", "grep", "egrep", "fgrep", "sed", "awk", "head", "tail",
    "find", "uname", "hostname", "sleep", "sync", "df", "free", "ps", "ip",
    "vi", "id", "chmod", "chown", "chgrp", "readlink", "realpath", "dirname",
    "basename", "cut", "tr", "wc", "sort", "uniq", "dmesg", "clear", "env",
    "echo", "printf", "pwd", "test", "[", "true", "false", "seq", "setsid",
    "which", "xargs", "diff", "cmp", "expr", "install", "mktemp", "nproc",
    "od", "rmdir", "stat", "tee", "tar", "gzip", "gunzip", "zcat", "bzip2",
    "bunzip2", "bzcat", "xz", "unxz", "xzcat", "patch", "dd", "md5sum",
    "sha256sum", "cksum", "whoami", "groups", "split", "comm", "fold",
    "paste", "rev", "tac", "yes", "kill", "timeout", "date", "du", "nl",
    "truncate", "tsort", "tty", "expand", "unexpand", "mkfifo", "mknod",
]

package(
    name = "busybox",
    version = "1.36.1",
    kind = "binary",
    license = "GPL-2.0-only",
    purl = "pkg:bomtree/busybox@1.36.1",
    src = https_tarball(
        url = "https://busybox.net/downloads/busybox-1.36.1.tar.bz2",
        hash = "sha256:b8cc24c9574d809e7279c3be349795c5d5ceb6fdf19ca709f80cde50e47de314",
        strip_prefix = "busybox-1.36.1",
    ),
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make"],
    outputs = ["out"],
    env = {
        "KBUILD_BUILD_TIMESTAMP": "1970-01-01 00:00:00 UTC",
        "KBUILD_BUILD_USER": "bomtree",
        "KBUILD_BUILD_HOST": "bomtree-build",
    },
    build_cmd = "\n".join([
        "make defconfig",
        "sed -i 's/^# CONFIG_STATIC is not set/CONFIG_STATIC=y/' .config",
        "sed -i 's/^CONFIG_TC=y/# CONFIG_TC is not set/' .config",
        'make -j"$(nproc)"',
        'install -Dm755 busybox "$OUT/out/usr/bin/busybox"',
    ] + [
        'ln -sf busybox "$OUT/out/usr/bin/' + a + '"'
        for a in _APPLETS
    ]),
)
