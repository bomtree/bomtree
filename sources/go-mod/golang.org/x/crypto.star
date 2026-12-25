load("//lib/fetch.star", "git")
load("//lib/go.star", "go_module_versions")

go_module_versions(
    name = "go-mod/golang.org/x/crypto",
    license = "BSD-3-Clause",
    versions = {
        "0.28.0": git(
            url = "https://go.googlesource.com/crypto",
            rev = "v0.28.0",
            hash = "sha256:9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        ),
        "0.31.0": git(
            url = "https://go.googlesource.com/crypto",
            rev = "v0.31.0",
            hash = "sha256:3a7bd3e2360a3d29eea436fcfb7e44c735d117c42d1c1835420b6b9942dd4f1b",
        ),
    },
)
