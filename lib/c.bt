# C / Autotools package helpers.

def c_package(
    name,
    version,
    src,
    license,
    aliases = None,
    default = False,
    features = None,
    outputs = None,
    build_deps = None,
    runtime_deps = None,
    source_deps = None,
    configure_flags = None,
    build_cmd = None,
    env = None,
):
    def _default_cmd(ctx):
        if type(configure_flags) == "function":
            flags = configure_flags(ctx)
        else:
            flags = configure_flags or ["--prefix=/usr"]
        return "\n".join([
            'find . \\( -name aclocal.m4 -o -name configure -o -name config.h.in -o -name Makefile.in -o -name "*.info" \\) -exec touch {} +',
            "./configure " + " ".join(flags),
            'make -j"$(nproc)" MAKEINFO=true ACLOCAL=true AUTOCONF=true AUTOMAKE=true AUTOHEADER=true',
            'make install DESTDIR="$OUT/out" MAKEINFO=true ACLOCAL=true AUTOCONF=true AUTOMAKE=true AUTOHEADER=true',
            'rm -f "$OUT/out/usr/lib/"*.la',
        ])

    package(
        name = name,
        version = version,
        kind = "binary",
        license = license,
        purl = "pkg:bomtree/{n}@{v}".format(n = name, v = version),
        src = src,
        aliases = aliases,
        default = default,
        features = features,
        outputs = outputs or ["out", "dev"],
        build_deps = build_deps,
        runtime_deps = runtime_deps,
        source_deps = source_deps,
        build_cmd = build_cmd if build_cmd != None else _default_cmd,
        env = env,
    )

def autotools_package(**kwargs):
    c_package(**kwargs)
