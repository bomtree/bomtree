load("//lib/fetch.star", "git")
load("//lib/go.star", "go_module_versions")

go_module_versions(
    name = "go-mod/github.com/quic-go/quic-go",
    license = "MIT",
    versions = {
        "0.47.0": git(
            url = "https://github.com/quic-go/quic-go",
            rev = "v0.47.0",
            hash = "sha256:0000000000000000000000000000000000000000000000000000000000000015",
        ),
    },
)
