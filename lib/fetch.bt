# Audited Phase 1 fetch handler constructors.

def https(url, hash):
    return source_spec(
        handler = "https",
        url = url,
        hash = hash,
    )

def https_tarball(url, hash, strip_prefix = ""):
    return source_spec(
        handler = "https_tarball",
        url = url,
        hash = hash,
        strip_prefix = strip_prefix,
    )

def git(url, rev, hash):
    return source_spec(
        handler = "git",
        url = url,
        rev = rev,
        hash = hash,
    )

def oci(url, hash):
    return source_spec(
        handler = "oci",
        url = url,
        hash = hash,
    )
