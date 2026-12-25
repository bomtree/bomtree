load("//lib/fetch.star", "https_tarball")
load("//lib/c.star", "c_package")

def _nginx_configure(ctx):
    flags = [
        "--prefix=/usr",
        "--conf-path=/etc/nginx/nginx.conf",
        "--with-http_ssl_module",
    ]
    if ctx.features.http3:
        flags.append("--with-http_v3_module")
    if ctx.features.geoip:
        flags.append("--with-http_geoip_module")
    if ctx.target.arch != ctx.host.arch:
        flags.append("--with-cc=" + ctx.target.cc)
    return flags

c_package(
    name = "nginx",
    version = "1.27.3",
    aliases = {"1.27": "1.27.3"},
    default = True,
    license = "BSD-2-Clause",
    src = https_tarball(
        url = "https://nginx.org/download/nginx-1.27.3.tar.gz",
        hash = "sha256:0000000000000000000000000000000000000000000000000000000000000014",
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
    configure_flags = _nginx_configure,
)
