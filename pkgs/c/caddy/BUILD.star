load("//lib/fetch.star", "https_tarball")
load("//lib/go.star", "go_binary")

go_binary(
    name = "caddy",
    version = "2.8.4",
    license = "Apache-2.0",
    src = https_tarball(
        url = "https://github.com/caddyserver/caddy/archive/refs/tags/v2.8.4.tar.gz",
        hash = "sha256:4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a",
    ),
    go = "//pkgs/g/go:1.23",
    runtime_deps = [
        "//pkgs/g/glibc",
        "//pkgs/c/ca-certificates",
    ],
    go_deps = [
        "//sources/go-mod/golang.org/x/crypto:0.28.0",
        "//sources/go-mod/github.com/quic-go/quic-go:0.47.0",
    ],
    build_cmd = """
go build -trimpath -ldflags="-s -w" -o "$OUT/out/usr/bin/caddy" ./cmd/caddy
install -Dm644 dist/init/caddy.service "$OUT/out/usr/lib/systemd/system/caddy.service"
install -Dm644 dist/config/Caddyfile "$OUT/out/usr/share/factory/etc/caddy/Caddyfile"
""".strip(),
)
