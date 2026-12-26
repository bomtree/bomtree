# Go binary and first-class Go module source package helpers.

def go_module_versions(name, license, versions):
    mod = name.removeprefix("go-mod/")
    for ver, src in versions.items():
        package(
            name = name,
            version = ver,
            kind = "source",
            license = license,
            purl = "pkg:golang/{m}@v{v}".format(m = mod, v = ver),
            src = src,
        )

def go_binary(
    name,
    version,
    license,
    src,
    go,
    aliases = None,
    default = False,
    runtime_deps = None,
    go_deps = None,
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
        build_deps = [go],
        runtime_deps = runtime_deps,
        source_deps = go_deps,
        build_cmd = build_cmd,
        env = env,
    )
