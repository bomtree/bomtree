# Rust binary and first-class crate source package helpers.

def crate_versions(name, license, versions):
    crate = name.removeprefix("cargo/")
    for ver, src in versions.items():
        package(
            name = name,
            version = ver,
            kind = "source",
            license = license,
            purl = "pkg:cargo/{c}@{v}".format(c = crate, v = ver),
            src = src,
        )

def cargo_binary(
    name,
    version,
    license,
    src,
    rustc,
    aliases = None,
    default = False,
    runtime_deps = None,
    crate_deps = None,
    outputs = None,
    build_cmd = "",
    env = None,
):
    package(
        name = name,
        version = version,
        kind = "binary",
        license = license,
        purl = "pkg:bomtree/{n}@{v}".format(n = name, v = version),
        src = src,
        aliases = aliases,
        default = default,
        outputs = outputs or ["out"],
        build_deps = [rustc],
        runtime_deps = runtime_deps,
        source_deps = crate_deps,
        build_cmd = build_cmd,
        env = env,
    )
