load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")
load("//lib/systemd.star", "systemd_service")

def _nginx_build_cmd(ctx):
    flags = [
        "--prefix=/usr",
        "--sbin-path=/usr/sbin/nginx",
        "--conf-path=/etc/nginx/nginx.conf",
        "--pid-path=/run/nginx.pid",
        "--http-log-path=/var/log/nginx/access.log",
        "--error-log-path=/var/log/nginx/error.log",
        "--with-http_ssl_module",
    ]
    if ctx.features.http3:
        flags.append("--with-http_v3_module")
    if ctx.features.geoip:
        flags.append("--with-http_geoip_module")
    if ctx.target.arch != ctx.host.arch:
        flags.append("--with-cc=" + ctx.target.cc)

    unit = systemd_service(
        name = "nginx",
        description = "nginx HTTP and reverse proxy server",
        exec_start = "/usr/sbin/nginx -g 'daemon off;'",
        after = ["network-online.target"],
    )

    return "\n".join([
        "./configure " + " ".join(flags),
        'make -j"$(nproc)"',
        'make install DESTDIR="$OUT/out"',
        'mkdir -p "$OUT/out/usr/share/factory/etc" "$OUT/out/usr/lib/systemd/system"',
        'if [ -d "$OUT/out/etc/nginx" ]; then mv "$OUT/out/etc/nginx" "$OUT/out/usr/share/factory/etc/nginx"; fi',
        'rm -rf "$OUT/out/etc" "$OUT/out/var" "$OUT/out/run"',
        'cat > "$OUT/out/usr/lib/systemd/system/nginx.service" <<\'BOMTREE_UNIT\'',
        unit.rstrip("\n"),
        "BOMTREE_UNIT",
    ])

c_package(
    name = "nginx",
    version = "1.27.3",
    aliases = {"1.27": "1.27.3"},
    default = True,
    license = "BSD-2-Clause",
    src = https_tarball(
        url = "https://nginx.org/download/nginx-1.27.3.tar.gz",
        hash = "sha256:ba23a9568f442036b61cd0e29bd66a47b90634efa91e0b2cf2d719057a9b7903",
        strip_prefix = "nginx-1.27.3",
    ),
    features = {
        "http3": feature(default = False, doc = "Enable HTTP/3 QUIC support"),
        "geoip": feature(default = False, doc = "Enable GeoIP2 module"),
    },
    build_deps = ["//pkgs/g/gcc", "//pkgs/m/make", "//pkgs/p/pkg-config"],
    runtime_deps = lambda ctx: [
        "//pkgs/g/glibc",
        "//pkgs/p/pcre2",
        "//pkgs/o/openssl:3",
        "//pkgs/z/zlib",
    ] + (["//pkgs/l/libmaxminddb"] if ctx.features.geoip else []),
    outputs = ["out", "doc", "debug"],
    build_cmd = _nginx_build_cmd,
)
