#!/usr/bin/env python3
"""Check Bomtree binary and source packages for newer upstream releases.

Supports rolling state persistence, strict outbound HTTP request budgeting,
per-provider rate-limit pauses, exponential error backoff, ETag/304 reuse,
and full-repo reconciliation against cached upstream versions.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

USER_AGENT = "bomtree-update-check/1.0 (+https://github.com/bomtree/bomtree)"

PSEUDO_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+-(?:0\.)?\d{14}-[0-9a-f]{12}(?:\+incompatible)?$")
PRERELEASE_RE = re.compile(
    r"(?:^|[-_.+])(?:alpha|beta|rc|pre|dev|snapshot|nightly|canary)(?:[-_.0-9]|$)"
    r"|(?:\d(?:alpha|beta|rc|pre|dev)\d*$)"
    r"|(?:\d[ab]\d+$)",
    re.I,
)
ARCHIVE_SUFFIX_RE = re.compile(r"\.(?:tar\.(?:gz|xz|bz2|zst|lz|lzma)|tgz|txz|tbz2|zip|pem)$", re.I)
VERSION_TOKEN_RE = re.compile(r"\d+|[a-zA-Z]+")
NUMERIC_VER_RE = re.compile(r"^\d+(?:[._-]\d+)*(?:[a-zA-Z][a-zA-Z0-9._-]*)?$")

HTML_INDEX_HOSTS = {
    "ftp.gnu.org",
    "ftpmirror.gnu.org",
    "download.savannah.gnu.org",
    "download.savannah.nongnu.org",
    "downloads.xiph.org",
    "xorg.freedesktop.org",
    "www.x.org",
    "gnupg.org",
    "cdn.kernel.org",
    "mirrors.kernel.org",
    "mirrors.edge.kernel.org",
    "www.kernel.org",
    "downloads.apache.org",
}

PRERELEASE_LABEL_RANK = {
    "dev": 0,
    "snapshot": 0,
    "nightly": 0,
    "canary": 0,
    "alpha": 1,
    "a": 1,
    "beta": 2,
    "b": 2,
    "pre": 3,
    "rc": 4,
}


class BudgetExhausted(Exception):
    """Raised when the per-run HTTP request budget has been reached."""


class ProviderRateLimited(Exception):
    """Raised when a provider returns a rate-limit response (429 / quota 403)."""


class UpstreamError(Exception):
    """Raised when querying an upstream provider fails."""


class _HrefParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() != "a":
            return
        for k, v in attrs:
            if k.lower() == "href" and v:
                self.hrefs.append(v)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def format_iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_pseudo_version(ver: str) -> bool:
    v = (ver or "").strip().lstrip("v")
    return bool(PSEUDO_VERSION_RE.match(v))


def is_prerelease(ver: str) -> bool:
    v = (ver or "").strip()
    if is_pseudo_version(v):
        return False
    # Do not treat stable patch suffixes like OpenSSH 10.6p2 or OpenSSL 1.1.1u as prerelease.
    return bool(PRERELEASE_RE.search(v))


def version_key(ver: str) -> tuple:
    """Return a deterministic sortable key for SemVer, CalVer, and patch-letter versions."""
    raw = (ver or "").strip()
    cleaned = re.sub(r"\+incompatible$", "", raw)
    cleaned = re.sub(r"^[vV](?=\d)", "", cleaned)
    # Normalize underscore-separated versions like 8_24_0 for comparison.
    if "_" in cleaned and "." not in cleaned:
        cleaned = cleaned.replace("_", ".")
    # Split off prerelease suffix when clearly labeled (including PEP 440 e.g. 3.0.0a1, 3.0.0b2).
    pre_match = re.search(
        r"(?:[-_.]?(alpha|beta|rc|pre|dev|snapshot|nightly|canary)[-_.]?(\d*)|(?<=\d)([ab])(\d+))$",
        cleaned,
        re.I,
    )
    is_pre = 0 if pre_match else 1
    pre_rank = (0, 0)
    core = cleaned
    if pre_match:
        label = (pre_match.group(1) or pre_match.group(3)).lower()
        num_s = pre_match.group(2) if pre_match.group(1) is not None else pre_match.group(4)
        num = int(num_s) if num_s else 0
        pre_rank = (PRERELEASE_LABEL_RANK.get(label, 0), num)
        core = cleaned[: pre_match.start()]
    tokens = VERSION_TOKEN_RE.findall(core)
    parts: list[tuple[int, int | str]] = []
    for tok in tokens:
        if tok.isdigit():
            parts.append((0, int(tok)))
        else:
            parts.append((1, tok.lower()))
    return (tuple(parts), is_pre, pre_rank, raw)


def infer_tag_pattern(current_tag: str, current_ver: str) -> dict:
    """Infer prefix, separator, and suffix from a package's current release tag and version."""
    tag = (current_tag or "").strip()
    ver = (current_ver or "").strip()
    if not tag or not ver:
        return {"prefix": "v", "sep": ".", "suffix": ""}

    # Exact match with dot separator.
    idx = tag.find(ver)
    if idx >= 0:
        return {
            "prefix": tag[:idx],
            "sep": ".",
            "suffix": tag[idx + len(ver) :],
        }

    # Try underscore or hyphen separator (e.g. curl-8_24_0, NSS_3_135_RTM).
    for sep in ("_", "-"):
        alt_ver = ver.replace(".", sep)
        idx = tag.find(alt_ver)
        if idx >= 0:
            return {
                "prefix": tag[:idx],
                "sep": sep,
                "suffix": tag[idx + len(alt_ver) :],
            }

    # Fall back to common leading non-digit prefix.
    m = re.match(r"^([^0-9]*)", tag)
    return {"prefix": m.group(1) if m else "", "sep": ".", "suffix": ""}


def extract_version_from_tag(tag: str, pattern: dict) -> str | None:
    """Extract normalized version string from an upstream tag matching the inferred pattern."""
    t = (tag or "").strip()
    if not t:
        return None
    prefix = pattern.get("prefix", "")
    suffix = pattern.get("suffix", "")
    sep = pattern.get("sep", ".")

    if prefix:
        if not t.startswith(prefix):
            # Allow plain tags without prefix only when current prefix is strictly 'v'/'V' and tag starts with digit.
            if prefix in ("v", "V") and t and t[0].isdigit():
                body = t
            else:
                return None
        else:
            body = t[len(prefix) :]
    else:
        body = t
        # Allow optional leading 'v' if no prefix was inferred.
        if re.match(r"^v\d", body):
            body = body[1:]

    if suffix:
        if not body.endswith(suffix):
            return None
        body = body[: -len(suffix)]

    if not body or not body[0].isdigit():
        return None
    if sep != ".":
        body = body.replace(sep, ".")
    if not NUMERIC_VER_RE.match(body):
        return None
    return body


def substitute_url_version(url: str, old_ver: str, new_ver: str, old_tag: str = "", new_tag: str = "") -> str:
    """Build a best-effort candidate download URL by substituting tag/version in the current URL."""
    out = url
    if old_tag and new_tag and old_tag in out:
        out = out.replace(old_tag, new_tag)
    if old_ver and new_ver:
        out = out.replace(old_ver, new_ver)
        old_nodot = old_ver.replace(".", "")
        new_nodot = new_ver.replace(".", "")
        if old_nodot != old_ver and old_nodot in out:
            out = out.replace(old_nodot, new_nodot)
    return out


class BudgetHTTPClient:
    """HTTP GET client enforcing a strict total request budget and per-provider rate-limit pauses."""

    def __init__(
        self,
        max_requests: int,
        github_token: str = "",
        timeout: int = 15,
        base_overrides: dict[str, str] | None = None,
    ) -> None:
        self.max_requests = max(0, int(max_requests))
        self.requests_made = 0
        self.github_token = github_token.strip()
        self.timeout = timeout
        self.rate_limited_providers: set[str] = set()
        self.base_overrides = dict(base_overrides or {})

    def rewrite_url(self, provider: str, url: str) -> str:
        override = self.base_overrides.get(provider)
        if not override:
            return url
        u = urllib.parse.urlparse(url)
        o = override.rstrip("/")
        path = u.path
        if u.query:
            path += "?" + u.query
        return o + path

    def get(
        self,
        provider: str,
        url: str,
        *,
        etag: str | None = None,
        accept: str | None = None,
    ) -> tuple[int, bytes | None, dict[str, str]]:
        if provider in self.rate_limited_providers:
            raise ProviderRateLimited(f"provider {provider} is paused due to rate limit")
        if self.requests_made >= self.max_requests:
            raise BudgetExhausted(f"reached max requests budget ({self.max_requests})")

        target_url = self.rewrite_url(provider, url)
        headers: dict[str, str] = {"User-Agent": USER_AGENT}
        if accept:
            headers["Accept"] = accept
        if etag:
            headers["If-None-Match"] = etag
        if provider == "github" and self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"

        self.requests_made += 1
        req = urllib.request.Request(target_url, method="GET", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return resp.status, body, resp_headers
        except urllib.error.HTTPError as exc:
            resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            if exc.code == 304:
                return 304, None, resp_headers
            raw_err = b""
            try:
                raw_err = exc.read(4096)
            except Exception:  # noqa: BLE001
                pass
            err_text = raw_err.decode("utf-8", "replace")
            if exc.code == 429 or (
                exc.code == 403
                and (
                    resp_headers.get("x-ratelimit-remaining") == "0"
                    or "rate limit" in err_text.lower()
                )
            ):
                self.rate_limited_providers.add(provider)
                raise ProviderRateLimited(f"{provider} HTTP {exc.code} on {url}") from exc
            if exc.code == 404:
                return 404, raw_err, resp_headers
            raise UpstreamError(f"HTTP {exc.code} on {url}") from exc
        except Exception as exc:  # noqa: BLE001
            raise UpstreamError(f"{type(exc).__name__}: {exc} on {url}") from exc


def parse_github_source(url: str, override_repo: str = "") -> dict | None:
    if override_repo:
        parts = [p for p in override_repo.strip("/").split("/") if p]
        if len(parts) >= 2:
            return {
                "owner": parts[0],
                "repo": parts[1].removesuffix(".git"),
                "current_tag": "",
                "prefer_tags": False,
            }
    u = urllib.parse.urlparse(url)
    if u.netloc.lower() != "github.com":
        return None
    parts = [p for p in u.path.split("/") if p]
    if len(parts) < 4:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if parts[2] == "releases" and parts[3] == "download" and len(parts) >= 6:
        return {
            "owner": owner,
            "repo": repo,
            "current_tag": urllib.parse.unquote(parts[4]),
            "prefer_tags": False,
        }
    if parts[2] == "archive":
        if parts[3] == "refs" and len(parts) >= 6 and parts[4] == "tags":
            tag_file = urllib.parse.unquote("/".join(parts[5:]))
        else:
            tag_file = urllib.parse.unquote("/".join(parts[3:]))
        tag = ARCHIVE_SUFFIX_RE.sub("", tag_file)
        return {
            "owner": owner,
            "repo": repo,
            "current_tag": tag,
            "prefer_tags": True,
        }
    return None


def parse_go_proxy_source(url: str) -> dict | None:
    u = urllib.parse.urlparse(url)
    if u.netloc.lower() != "proxy.golang.org":
        return None
    if "/@v/" not in u.path:
        return None
    escaped_mod = u.path.split("/@v/", 1)[0].lstrip("/")
    if not escaped_mod:
        return None
    return {"escaped_mod": escaped_mod}


def parse_gitlab_source(url: str, override_repo: str = "") -> dict | None:
    u = urllib.parse.urlparse(url)
    host = u.netloc.lower()
    if "gitlab" not in host and not override_repo:
        return None
    scheme = u.scheme or "https"
    if not host:
        host = "gitlab.com"
    if override_repo:
        return {
            "host": host,
            "scheme": scheme,
            "project_id": urllib.parse.quote(override_repo.strip("/"), safe=""),
            "current_tag": "",
            "prefer_tags": False,
            "web_path": override_repo.strip("/"),
        }
    m_api = re.match(r"^/api/v4/projects/([^/]+)/packages/generic/([^/]+)/([^/]+)/", u.path)
    if m_api:
        return {
            "host": host,
            "scheme": scheme,
            "project_id": m_api.group(1),
            "current_tag": urllib.parse.unquote(m_api.group(3)),
            "prefer_tags": False,
            "web_path": "",
        }
    m_rel = re.match(r"^/(.+?)/-/releases/([^/]+)/", u.path)
    if m_rel:
        proj_path = m_rel.group(1)
        return {
            "host": host,
            "scheme": scheme,
            "project_id": urllib.parse.quote(proj_path, safe=""),
            "current_tag": urllib.parse.unquote(m_rel.group(2)),
            "prefer_tags": False,
            "web_path": proj_path,
        }
    m_arch = re.match(r"^/(.+?)/-/archive/([^/]+)/", u.path)
    if m_arch:
        proj_path = m_arch.group(1)
        return {
            "host": host,
            "scheme": scheme,
            "project_id": urllib.parse.quote(proj_path, safe=""),
            "current_tag": urllib.parse.unquote(m_arch.group(2)),
            "prefer_tags": True,
            "web_path": proj_path,
        }
    return None


def parse_gnome_source(url: str) -> dict | None:
    u = urllib.parse.urlparse(url)
    if u.netloc.lower() != "download.gnome.org":
        return None
    m = re.match(r"^/sources/([^/]+)/", u.path)
    if not m:
        return None
    return {"module": urllib.parse.unquote(m.group(1))}


def parse_sourceforge_source(url: str) -> dict | None:
    u = urllib.parse.urlparse(url)
    if u.netloc.lower() != "downloads.sourceforge.net":
        return None
    m = re.match(r"^/project/([^/]+)/(.+)$", u.path)
    if not m:
        return None
    return {"project": m.group(1), "rel_path": m.group(2)}


def parse_codeberg_source(url: str, override_repo: str = "") -> dict | None:
    if override_repo:
        parts = [p for p in override_repo.strip("/").split("/") if p]
        if len(parts) >= 2:
            return {
                "owner": parts[0],
                "repo": parts[1].removesuffix(".git"),
                "current_tag": "",
                "prefer_tags": False,
            }
    u = urllib.parse.urlparse(url)
    if u.netloc.lower() != "codeberg.org":
        return None
    parts = [p for p in u.path.split("/") if p]
    if len(parts) < 4:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if parts[2] == "releases" and parts[3] == "download" and len(parts) >= 6:
        return {
            "owner": owner,
            "repo": repo,
            "current_tag": urllib.parse.unquote(parts[4]),
            "prefer_tags": False,
        }
    if parts[2] == "archive":
        tag = ARCHIVE_SUFFIX_RE.sub("", urllib.parse.unquote("/".join(parts[3:])))
        return {
            "owner": owner,
            "repo": repo,
            "current_tag": tag,
            "prefer_tags": True,
        }
    return None


def parse_crates_source(url: str) -> dict | None:
    u = urllib.parse.urlparse(url)
    host = u.netloc.lower()
    if host == "static.crates.io":
        m = re.match(r"^/crates/([^/]+)/", u.path)
        if m:
            return {"crate": m.group(1)}
    if host == "crates.io":
        m = re.match(r"^/api/v1/crates/([^/]+)/", u.path)
        if m:
            return {"crate": m.group(1)}
    return None


def parse_pypi_source(url: str, pkg_name: str) -> dict | None:
    u = urllib.parse.urlparse(url)
    host = u.netloc.lower()
    if host in ("files.pythonhosted.org", "pypi.org"):
        return {"package": pkg_name}
    return None


def parse_html_index_source(url: str) -> dict | None:
    u = urllib.parse.urlparse(url)
    host = u.netloc.lower()
    if host not in HTML_INDEX_HOSTS:
        return None
    # Rewrite ftpmirror.gnu.org -> ftp.gnu.org for reliable directory listings.
    scheme = u.scheme or "https"
    if host == "ftpmirror.gnu.org":
        host = "ftp.gnu.org"
        scheme = "https"
    return {
        "scheme": scheme,
        "host": host,
        "path": u.path,
    }


def detect_provider(pkg: dict, override: dict) -> tuple[str, dict]:
    """Identify the update-check provider and parsed metadata for a package."""
    url = (override.get("url") or pkg.get("source_url") or "").strip()
    forced = (override.get("provider") or "").strip().lower()
    override_repo = (override.get("repo") or "").strip()

    if forced == "github":
        info = parse_github_source(url, override_repo=override_repo)
        if info:
            return "github", info
    elif forced == "go-proxy":
        info = parse_go_proxy_source(url)
        if info:
            return "go-proxy", info
    elif forced == "gitlab":
        info = parse_gitlab_source(url, override_repo=override_repo)
        if info:
            return "gitlab", info
    elif forced == "gnome":
        info = parse_gnome_source(url)
        if info:
            return "gnome", info
    elif forced == "sourceforge":
        info = parse_sourceforge_source(url)
        if info:
            return "sourceforge", info
    elif forced == "codeberg":
        info = parse_codeberg_source(url, override_repo=override_repo)
        if info:
            return "codeberg", info
    elif forced == "crates":
        info = parse_crates_source(url) or ({"crate": override_repo or pkg["name"]})
        return "crates", info
    elif forced == "pypi":
        return "pypi", {"package": override_repo or pkg["name"]}
    elif forced == "html-index":
        u = urllib.parse.urlparse(url)
        if u.netloc and u.path:
            return "html-index", {"scheme": u.scheme or "https", "host": u.netloc, "path": u.path}

    if not url:
        return "unsupported", {"reason": "missing source URL"}

    checks = [
        ("github", parse_github_source(url)),
        ("go-proxy", parse_go_proxy_source(url)),
        ("gitlab", parse_gitlab_source(url)),
        ("gnome", parse_gnome_source(url)),
        ("sourceforge", parse_sourceforge_source(url)),
        ("codeberg", parse_codeberg_source(url)),
        ("crates", parse_crates_source(url)),
        ("pypi", parse_pypi_source(url, pkg["name"])),
        ("html-index", parse_html_index_source(url)),
    ]
    for prov, info in checks:
        if info is not None:
            return prov, info
    host = urllib.parse.urlparse(url).netloc.lower() or "unknown"
    return "unsupported", {"reason": f"unsupported host: {host}"}


def _pick_best_candidate(
    candidates: list[dict],
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict | None:
    filtered: list[dict] = []
    for c in candidates:
        ver = c["version"]
        if pin_prefix and not ver.startswith(pin_prefix):
            continue
        if not allow_prerelease and is_prerelease(ver):
            continue
        filtered.append(c)
    if not filtered:
        return None
    filtered.sort(key=lambda c: version_key(c["version"]))
    return filtered[-1]


def check_github(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    owner, repo = info["owner"], info["repo"]
    current_tag = info["current_tag"] or pkg["current_latest"]
    pattern = infer_tag_pattern(current_tag, pkg["current_latest"])
    hint = dict(state_entry.get("provider_hint") or {})
    use_tags = bool(info.get("prefer_tags") or hint.get("github_mode") == "tags" or pin_prefix)

    if not use_tags:
        rel_url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
        status, body, headers = client.get(
            "github",
            rel_url,
            etag=state_entry.get("etag"),
            accept="application/vnd.github+json",
        )
        if status == 304:
            return {"status": "not_modified", "provider_hint": hint, "etag": headers.get("etag") or state_entry.get("etag", "")}
        if status == 404:
            hint["github_mode"] = "tags"
            use_tags = True
        else:
            data = json.loads((body or b"{}").decode("utf-8"))
            if data.get("draft") or (data.get("prerelease") and not allow_prerelease):
                hint["github_mode"] = "tags"
                use_tags = True
            else:
                tag = data.get("tag_name", "")
                ver = extract_version_from_tag(tag, pattern)
                if ver and (not pin_prefix or ver.startswith(pin_prefix)) and (allow_prerelease or not is_prerelease(ver)):
                    cand_url = substitute_url_version(
                        pkg["source_url"], pkg["current_latest"], ver, current_tag, tag
                    )
                    cur_ext = ARCHIVE_SUFFIX_RE.search(pkg["source_url"])
                    if cur_ext and isinstance(data.get("assets"), list):
                        for asset in data["assets"]:
                            a_url = asset.get("browser_download_url", "")
                            if a_url and a_url.lower().endswith(cur_ext.group(0).lower()):
                                cand_url = a_url
                                break
                    return {
                        "status": "ok",
                        "latest_version": ver,
                        "latest_tag": tag,
                        "release_url": data.get("html_url") or f"https://github.com/{owner}/{repo}/releases/tag/{tag}",
                        "candidate_download_url": cand_url,
                        "etag": headers.get("etag", ""),
                        "provider_hint": hint,
                    }
                # Tag format didn't match or pinned series not matched — fall back to tags.
                use_tags = True

    if use_tags:
        tags_url = f"https://api.github.com/repos/{owner}/{repo}/tags?per_page=30"
        etag = state_entry.get("etag") if hint.get("github_mode") == "tags" else None
        status, body, headers = client.get(
            "github",
            tags_url,
            etag=etag,
            accept="application/vnd.github+json",
        )
        if status == 304:
            return {"status": "not_modified", "provider_hint": hint, "etag": headers.get("etag") or state_entry.get("etag", "")}
        if status == 404:
            raise UpstreamError(f"GitHub repo {owner}/{repo} tags returned 404")
        items = json.loads((body or b"[]").decode("utf-8"))
        cands: list[dict] = []
        for it in items:
            tag = it.get("name", "")
            ver = extract_version_from_tag(tag, pattern)
            if not ver:
                continue
            cand_url = substitute_url_version(
                pkg["source_url"], pkg["current_latest"], ver, current_tag, tag
            )
            cands.append(
                {
                    "version": ver,
                    "tag": tag,
                    "release_url": f"https://github.com/{owner}/{repo}/releases/tag/{urllib.parse.quote(tag, safe='')}",
                    "candidate_download_url": cand_url,
                }
            )
        best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
        if not best:
            return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", ""), "provider_hint": hint}
        return {
            "status": "ok",
            "latest_version": best["version"],
            "latest_tag": best["tag"],
            "release_url": best["release_url"],
            "candidate_download_url": best["candidate_download_url"],
            "etag": headers.get("etag", ""),
            "provider_hint": hint,
        }
    return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": "", "provider_hint": hint}


def check_go_proxy(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    mod = info["escaped_mod"]
    url = f"https://proxy.golang.org/{mod}/@latest"
    status, body, headers = client.get("go-proxy", url, etag=state_entry.get("etag"))
    if status == 304:
        return {"status": "not_modified", "etag": headers.get("etag") or state_entry.get("etag", "")}
    if status == 404:
        raise UpstreamError(f"go-proxy @latest returned 404 for {mod}")
    data = json.loads((body or b"{}").decode("utf-8"))
    raw_ver = (data.get("Version") or "").strip()
    ver = raw_ver.lstrip("v")
    if not ver:
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    # Avoid per-commit churn: if current is pseudo-version and upstream @latest is also pseudo-version, ignore.
    if is_pseudo_version(pkg["current_latest"]) and is_pseudo_version(ver):
        return {
            "status": "ok",
            "latest_version": pkg["current_latest"],
            "latest_tag": f"v{pkg['current_latest']}",
            "release_url": "",
            "candidate_download_url": pkg["source_url"],
            "etag": headers.get("etag", ""),
        }
    if pin_prefix and not ver.startswith(pin_prefix):
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    if not allow_prerelease and is_prerelease(ver):
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    return {
        "status": "ok",
        "latest_version": ver,
        "latest_tag": raw_ver,
        "release_url": f"https://proxy.golang.org/{mod}/@v/{raw_ver}.info",
        "candidate_download_url": f"https://proxy.golang.org/{mod}/@v/{raw_ver}.zip",
        "etag": headers.get("etag", ""),
    }


def check_gitlab(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    scheme, host, pid = info["scheme"], info["host"], info["project_id"]
    current_tag = info["current_tag"] or pkg["current_latest"]
    pattern = infer_tag_pattern(current_tag, pkg["current_latest"])
    hint = dict(state_entry.get("provider_hint") or {})
    use_tags = bool(info.get("prefer_tags") or hint.get("gitlab_mode") == "tags")
    cands: list[dict] = []
    etag_out = ""

    if not use_tags:
        url = f"{scheme}://{host}/api/v4/projects/{pid}/releases?per_page=20"
        status, body, headers = client.get("gitlab", url, etag=state_entry.get("etag"))
        if status == 304:
            return {"status": "not_modified", "provider_hint": hint, "etag": headers.get("etag") or state_entry.get("etag", "")}
        if status == 404:
            hint["gitlab_mode"] = "tags"
            use_tags = True
        else:
            etag_out = headers.get("etag", "")
            items = json.loads((body or b"[]").decode("utf-8"))
            for it in items:
                tag = it.get("tag_name", "")
                ver = extract_version_from_tag(tag, pattern)
                if not ver:
                    continue
                rel_link = (it.get("_links") or {}).get("self") or ""
                cand_url = substitute_url_version(
                    pkg["source_url"], pkg["current_latest"], ver, current_tag, tag
                )
                cands.append(
                    {
                        "version": ver,
                        "tag": tag,
                        "release_url": rel_link,
                        "candidate_download_url": cand_url,
                    }
                )
            if not cands:
                use_tags = True

    if use_tags:
        url = f"{scheme}://{host}/api/v4/projects/{pid}/repository/tags?per_page=20"
        etag = state_entry.get("etag") if hint.get("gitlab_mode") == "tags" else None
        status, body, headers = client.get("gitlab", url, etag=etag)
        if status == 304:
            return {"status": "not_modified", "provider_hint": hint, "etag": headers.get("etag") or state_entry.get("etag", "")}
        if status == 404:
            raise UpstreamError(f"GitLab project {pid} tags returned 404")
        etag_out = headers.get("etag", "")
        items = json.loads((body or b"[]").decode("utf-8"))
        for it in items:
            tag = it.get("name", "")
            ver = extract_version_from_tag(tag, pattern)
            if not ver:
                continue
            cand_url = substitute_url_version(
                pkg["source_url"], pkg["current_latest"], ver, current_tag, tag
            )
            web_path = info.get("web_path") or ""
            rel_link = f"{scheme}://{host}/{web_path}/-/tags/{urllib.parse.quote(tag, safe='')}" if web_path else ""
            cands.append(
                {
                    "version": ver,
                    "tag": tag,
                    "release_url": rel_link,
                    "candidate_download_url": cand_url,
                }
            )

    best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
    if not best:
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": etag_out, "provider_hint": hint}
    return {
        "status": "ok",
        "latest_version": best["version"],
        "latest_tag": best["tag"],
        "release_url": best["release_url"],
        "candidate_download_url": best["candidate_download_url"],
        "etag": etag_out,
        "provider_hint": hint,
    }


def check_gnome(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    mod = info["module"]
    url = f"https://download.gnome.org/sources/{urllib.parse.quote(mod, safe='')}/cache.json"
    status, body, headers = client.get("gnome", url, etag=state_entry.get("etag"))
    if status == 304:
        return {"status": "not_modified", "etag": headers.get("etag") or state_entry.get("etag", "")}
    if status == 404:
        raise UpstreamError(f"GNOME cache.json returned 404 for {mod}")
    data = json.loads((body or b"[]").decode("utf-8"))
    # GNOME cache.json format: [4, {mod: {ver: {tar.xz: "...", ...}}}, {mod: [versions...]}, ...]
    cands: list[dict] = []
    files_map = data[1].get(mod, {}) if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], dict) else {}
    versions = data[2].get(mod, []) if isinstance(data, list) and len(data) >= 3 and isinstance(data[2], dict) else list(files_map.keys())
    for ver in versions:
        if not isinstance(ver, str) or not ver or not ver[0].isdigit():
            continue
        ver_files = files_map.get(ver) or {}
        rel_file = ""
        for ext in ("tar.xz", "tar.gz", "tar.bz2"):
            if ext in ver_files:
                rel_file = ver_files[ext]
                break
        cand_url = (
            f"https://download.gnome.org/sources/{mod}/{rel_file}"
            if rel_file
            else substitute_url_version(pkg["source_url"], pkg["current_latest"], ver)
        )
        cands.append(
            {
                "version": ver,
                "tag": ver,
                "release_url": f"https://download.gnome.org/sources/{mod}/",
                "candidate_download_url": cand_url,
            }
        )
    best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
    if not best:
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    return {
        "status": "ok",
        "latest_version": best["version"],
        "latest_tag": best["tag"],
        "release_url": best["release_url"],
        "candidate_download_url": best["candidate_download_url"],
        "etag": headers.get("etag", ""),
    }


def _extract_stem_and_ext(filename: str, current_ver: str) -> tuple[str, str]:
    """Extract (prefix_before_version, archive_ext) from a tarball filename."""
    m = ARCHIVE_SUFFIX_RE.search(filename)
    ext = m.group(0) if m else ""
    base = filename[: -len(ext)] if ext else filename
    for sep_ver in (current_ver, current_ver.replace(".", "_"), current_ver.replace(".", "-")):
        idx = base.rfind(sep_ver)
        if idx >= 0:
            return base[:idx], ext
    return "", ext


def check_sourceforge(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    proj = info["project"]
    cur_file = os.path.basename(info["rel_path"])
    stem, ext = _extract_stem_and_ext(cur_file, pkg["current_latest"])
    rss_url = f"https://sourceforge.net/projects/{urllib.parse.quote(proj, safe='')}/rss?limit=50"
    status, body, headers = client.get("sourceforge", rss_url, etag=state_entry.get("etag"))
    if status == 304:
        return {"status": "not_modified", "etag": headers.get("etag") or state_entry.get("etag", "")}
    if status == 404:
        raise UpstreamError(f"SourceForge RSS returned 404 for {proj}")
    root = ET.fromstring((body or b"").decode("utf-8", "replace"))
    cands: list[dict] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        fname = os.path.basename(title)
        if not fname or not ARCHIVE_SUFFIX_RE.search(fname):
            continue
        if stem and not fname.startswith(stem):
            continue
        ver_part = ARCHIVE_SUFFIX_RE.sub("", fname)
        if stem:
            ver_part = ver_part[len(stem) :]
        ver_part = ver_part.lstrip("-_.")
        if not ver_part or not ver_part[0].isdigit():
            continue
        if not NUMERIC_VER_RE.match(ver_part):
            continue
        dl_url = f"https://downloads.sourceforge.net/project/{proj}/{title.lstrip('/')}" if title else link
        if ext and not dl_url.lower().endswith(ext.lower()):
            continue
        cands.append(
            {
                "version": ver_part,
                "tag": ver_part,
                "release_url": link or f"https://sourceforge.net/projects/{proj}/files/",
                "candidate_download_url": dl_url,
            }
        )
    best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
    if not best:
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    return {
        "status": "ok",
        "latest_version": best["version"],
        "latest_tag": best["tag"],
        "release_url": best["release_url"],
        "candidate_download_url": best["candidate_download_url"],
        "etag": headers.get("etag", ""),
    }


def check_codeberg(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    owner, repo = info["owner"], info["repo"]
    current_tag = info["current_tag"] or pkg["current_latest"]
    pattern = infer_tag_pattern(current_tag, pkg["current_latest"])
    hint = dict(state_entry.get("provider_hint") or {})
    use_tags = bool(info.get("prefer_tags") or hint.get("codeberg_mode") == "tags" or pin_prefix)

    if not use_tags:
        url = f"https://codeberg.org/api/v1/repos/{owner}/{repo}/releases/latest"
        status, body, headers = client.get("codeberg", url, etag=state_entry.get("etag"))
        if status == 304:
            return {"status": "not_modified", "provider_hint": hint, "etag": headers.get("etag") or state_entry.get("etag", "")}
        if status == 404:
            hint["codeberg_mode"] = "tags"
            use_tags = True
        else:
            data = json.loads((body or b"{}").decode("utf-8"))
            if data.get("draft") or (data.get("prerelease") and not allow_prerelease):
                use_tags = True
            else:
                tag = data.get("tag_name", "")
                ver = extract_version_from_tag(tag, pattern)
                if ver and (not pin_prefix or ver.startswith(pin_prefix)) and (allow_prerelease or not is_prerelease(ver)):
                    return {
                        "status": "ok",
                        "latest_version": ver,
                        "latest_tag": tag,
                        "release_url": data.get("html_url") or f"https://codeberg.org/{owner}/{repo}/releases/tag/{tag}",
                        "candidate_download_url": substitute_url_version(
                            pkg["source_url"], pkg["current_latest"], ver, current_tag, tag
                        ),
                        "etag": headers.get("etag", ""),
                        "provider_hint": hint,
                    }
                use_tags = True

    if use_tags:
        url = f"https://codeberg.org/api/v1/repos/{owner}/{repo}/tags?limit=30"
        status, body, headers = client.get("codeberg", url)
        if status == 404:
            raise UpstreamError(f"Codeberg tags returned 404 for {owner}/{repo}")
        items = json.loads((body or b"[]").decode("utf-8"))
        cands: list[dict] = []
        for it in items:
            tag = it.get("name", "")
            ver = extract_version_from_tag(tag, pattern)
            if not ver:
                continue
            cands.append(
                {
                    "version": ver,
                    "tag": tag,
                    "release_url": f"https://codeberg.org/{owner}/{repo}/releases/tag/{urllib.parse.quote(tag, safe='')}",
                    "candidate_download_url": substitute_url_version(
                        pkg["source_url"], pkg["current_latest"], ver, current_tag, tag
                    ),
                }
            )
        best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
        if not best:
            return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", ""), "provider_hint": hint}
        return {
            "status": "ok",
            "latest_version": best["version"],
            "latest_tag": best["tag"],
            "release_url": best["release_url"],
            "candidate_download_url": best["candidate_download_url"],
            "etag": headers.get("etag", ""),
            "provider_hint": hint,
        }
    return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": "", "provider_hint": hint}


def check_crates(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    crate = info["crate"]
    url = f"https://crates.io/api/v1/crates/{urllib.parse.quote(crate, safe='')}"
    status, body, headers = client.get("crates", url, etag=state_entry.get("etag"))
    if status == 304:
        return {"status": "not_modified", "etag": headers.get("etag") or state_entry.get("etag", "")}
    if status == 404:
        raise UpstreamError(f"crates.io returned 404 for {crate}")
    data = json.loads((body or b"{}").decode("utf-8"))
    crate_info = data.get("crate") or {}
    cands: list[dict] = []
    if not pin_prefix:
        ver = (crate_info.get("max_version") if allow_prerelease else crate_info.get("max_stable_version")) or ""
        if ver:
            cands.append({"version": ver, "tag": ver})
    for v in data.get("versions") or []:
        if v.get("yanked"):
            continue
        num = v.get("num", "")
        if num:
            cands.append({"version": num, "tag": num})
    best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
    if not best:
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    ver = best["version"]
    return {
        "status": "ok",
        "latest_version": ver,
        "latest_tag": ver,
        "release_url": f"https://crates.io/crates/{crate}/{ver}",
        "candidate_download_url": f"https://static.crates.io/crates/{crate}/{crate}-{ver}.crate",
        "etag": headers.get("etag", ""),
    }


def check_pypi(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    name = info["package"]
    url = f"https://pypi.org/pypi/{urllib.parse.quote(name, safe='')}/json"
    status, body, headers = client.get("pypi", url, etag=state_entry.get("etag"))
    if status == 304:
        return {"status": "not_modified", "etag": headers.get("etag") or state_entry.get("etag", "")}
    if status == 404:
        raise UpstreamError(f"PyPI returned 404 for {name}")
    data = json.loads((body or b"{}").decode("utf-8"))
    releases = data.get("releases") or {}
    cands: list[dict] = []
    for ver, files in releases.items():
        if not files or not ver or not ver[0].isdigit():
            continue
        sdist_url = ""
        for f in files:
            if f.get("packagetype") == "sdist" and f.get("url"):
                sdist_url = f["url"]
                break
        cands.append(
            {
                "version": ver,
                "tag": ver,
                "release_url": f"https://pypi.org/project/{name}/{ver}/",
                "candidate_download_url": sdist_url,
            }
        )
    best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
    if not best:
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    return {
        "status": "ok",
        "latest_version": best["version"],
        "latest_tag": best["tag"],
        "release_url": best["release_url"],
        "candidate_download_url": best["candidate_download_url"],
        "etag": headers.get("etag", ""),
    }


def check_html_index(
    client: BudgetHTTPClient,
    pkg: dict,
    info: dict,
    state_entry: dict,
    allow_prerelease: bool,
    pin_prefix: str,
) -> dict:
    scheme, host, path = info["scheme"], info["host"], info["path"]
    cur_ver = pkg["current_latest"]
    parent_path, filename = os.path.split(path)
    stem, ext = _extract_stem_and_ext(filename, cur_ver)
    parent_base = os.path.basename(parent_path.rstrip("/"))
    # Detect versioned subdirectory like .../v1.47.4/e2fsprogs-1.47.4.tar.xz or .../1.6.0/libdvdcss-1.6.0.tar.xz
    parent_is_versioned = bool(parent_base and (cur_ver in parent_base))

    if parent_is_versioned:
        grandparent = os.path.dirname(parent_path.rstrip("/")).rstrip("/") + "/"
        index_url = f"{scheme}://{host}{grandparent}"
        dir_pattern = infer_tag_pattern(parent_base, cur_ver)
    else:
        index_dir = parent_path.rstrip("/") + "/"
        index_url = f"{scheme}://{host}{index_dir}"
        dir_pattern = {}

    status, body, headers = client.get("html-index", index_url, etag=state_entry.get("etag"))
    if status == 304:
        return {"status": "not_modified", "etag": headers.get("etag") or state_entry.get("etag", "")}
    if status == 404:
        raise UpstreamError(f"HTML index returned 404 for {index_url}")

    parser = _HrefParser()
    parser.feed((body or b"").decode("utf-8", "replace"))
    cands: list[dict] = []

    if parent_is_versioned:
        for href in parser.hrefs:
            name = os.path.basename(urllib.parse.unquote(href.split("?", 1)[0]).rstrip("/"))
            if not name or name in (".", ".."):
                continue
            ver = extract_version_from_tag(name, dir_pattern)
            if not ver:
                continue
            cand_url = substitute_url_version(pkg["source_url"], cur_ver, ver, parent_base, name)
            cands.append(
                {
                    "version": ver,
                    "tag": name,
                    "release_url": f"{index_url}{name}/",
                    "candidate_download_url": cand_url,
                }
            )
    else:
        for href in parser.hrefs:
            raw_href = urllib.parse.unquote(href.split("?", 1)[0])
            fname = os.path.basename(raw_href)
            if not fname or fname.endswith(".sig") or fname.endswith(".asc"):
                continue
            if not ARCHIVE_SUFFIX_RE.search(fname):
                continue
            if ext and not fname.lower().endswith(ext.lower()):
                continue
            if stem:
                if not fname.startswith(stem):
                    continue
                ver_body = ARCHIVE_SUFFIX_RE.sub("", fname)[len(stem) :]
            else:
                continue
            ver_body = ver_body.lstrip("-_.")
            if not ver_body or not ver_body[0].isdigit() or not NUMERIC_VER_RE.match(ver_body):
                continue
            cand_url = urllib.parse.urljoin(index_url, href)
            cands.append(
                {
                    "version": ver_body,
                    "tag": ver_body,
                    "release_url": index_url,
                    "candidate_download_url": cand_url,
                }
            )

    best = _pick_best_candidate(cands, allow_prerelease=allow_prerelease, pin_prefix=pin_prefix)
    if not best:
        return {"status": "ok", "latest_version": "", "latest_tag": "", "etag": headers.get("etag", "")}
    return {
        "status": "ok",
        "latest_version": best["version"],
        "latest_tag": best["tag"],
        "release_url": best["release_url"],
        "candidate_download_url": best["candidate_download_url"],
        "etag": headers.get("etag", ""),
    }


PROVIDER_HANDLERS = {
    "github": check_github,
    "go-proxy": check_go_proxy,
    "gitlab": check_gitlab,
    "gnome": check_gnome,
    "sourceforge": check_sourceforge,
    "codeberg": check_codeberg,
    "crates": check_crates,
    "pypi": check_pypi,
    "html-index": check_html_index,
}


def load_packages(bomtree_bin: str, repo_dir: str, kind_filter: str, pkg_filter: set[str]) -> list[dict]:
    cmd = [bomtree_bin, "cve-check", "--list-packages", "--json", "--repo-dir", repo_dir]
    res = subprocess.run(cmd, text=True, capture_output=True)
    if res.returncode != 0:
        sys.stderr.write(f"error: bomtree cve-check --list-packages failed ({res.returncode}):\n{res.stderr}\n")
        sys.exit(res.returncode or 1)
    raw_entries = json.loads(res.stdout) or []
    grouped: dict[tuple[str, str], list[dict]] = {}
    for entry in raw_entries:
        kind = (entry.get("kind") or "binary").strip()
        if kind == "meta":
            continue
        name = (entry.get("name") or "").strip()
        if not name:
            continue
        if kind_filter != "all" and kind != kind_filter:
            continue
        key = f"{kind}:{name}"
        if pkg_filter and name not in pkg_filter and key not in pkg_filter:
            continue
        grouped.setdefault((kind, name), []).append(entry)

    packages: list[dict] = []
    for (kind, name), entries in sorted(grouped.items()):
        entries.sort(key=lambda e: version_key(e.get("version", "")))
        latest = entries[-1]
        versions = sorted({e.get("version", "") for e in entries if e.get("version")}, key=version_key)
        src = latest.get("source") or {}
        packages.append(
            {
                "key": f"{kind}:{name}",
                "kind": kind,
                "name": name,
                "versions": versions,
                "current_latest": latest.get("version", ""),
                "file_path": latest.get("file_path", ""),
                "source_url": src.get("url", ""),
                "license": latest.get("license", ""),
                "homepage": latest.get("homepage", ""),
                "maintainer": latest.get("maintainer", ""),
            }
        )
    return packages


def load_config(path: str | None) -> dict:
    if not path or not os.path.isfile(path):
        return {}
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return data.get("packages") or {}


def load_state(path: str, reset: bool) -> dict:
    if reset or not os.path.isfile(path):
        return {"version": 1, "packages": {}}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"warning: failed to load state {path}: {exc}; starting fresh\n")
        return {"version": 1, "packages": {}}
    if not isinstance(data, dict) or not isinstance(data.get("packages"), dict):
        return {"version": 1, "packages": {}}
    return data


def save_state_atomic(path: str, state: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, p)


def error_backoff_delta(consecutive_errors: int) -> timedelta:
    if consecutive_errors <= 0:
        return timedelta(0)
    hours = min(24 * (2 ** (consecutive_errors - 1)), 24 * 7)
    return timedelta(hours=hours)


def is_eligible(
    entry: dict,
    now_dt: datetime,
    min_recheck_hours: float,
    force_check: bool,
) -> bool:
    if force_check:
        return True
    last_dt = parse_iso(entry.get("last_checked_at"))
    if last_dt is None:
        return True
    errs = int(entry.get("consecutive_errors") or 0)
    if errs > 0:
        return now_dt >= last_dt + error_backoff_delta(errs)
    if min_recheck_hours > 0:
        return now_dt >= last_dt + timedelta(hours=min_recheck_hours)
    return True


def format_markdown(report: dict, concise: bool = False) -> str:
    meta = report["meta"]
    updates = report["updates"]
    errors = report["errors"]
    unsupported = report["unsupported"]

    lines = [
        "## Package Update Check",
        "",
        f"- **Commit:** `{meta['commit_sha'][:12] or 'unknown'}`",
        f"- **Requests used:** {meta['requests_made']} / {meta['max_requests']}",
        f"- **Checked this run:** {meta['checked_this_run']}",
        f"- **Total packages:** {meta['total_packages']} ({meta['supported_packages']} supported, {meta['unsupported_count']} unsupported)",
        f"- **Updates available:** {meta['updates_count']}",
        f"- **Packages with errors:** {meta['errors_count']}",
    ]
    if meta["rate_limited_providers"]:
        lines.append(f"- **Rate-limited providers:** {', '.join(f'`{p}`' for p in meta['rate_limited_providers'])}")
    lines.append("")

    for heading, kind in (("Binary packages (`pkgs/`)", "binary"), ("Source packages (`sources/`)", "source")):
        sub = [u for u in updates if u["kind"] == kind]
        if not sub:
            continue
        shown = sub[:25] if concise else sub
        lines.append(f"### {heading} ({len(sub)})")
        lines.append("")
        lines.append("| Package | Current | Upstream | Provider | Release |")
        lines.append("| --- | --- | --- | --- | --- |")
        for u in shown:
            rel = f"[link]({u['release_url']})" if u.get("release_url") else "-"
            lines.append(
                f"| `{u['name']}` | `{u['current_latest']}` | `{u['upstream_latest']}` | `{u['provider']}` | {rel} |"
            )
        if concise and len(sub) > len(shown):
            lines.append(f"\n_...and {len(sub) - len(shown)} more in `updates.json` / `updates.md`._")
        lines.append("")

    if not updates:
        lines.append("No outdated packages detected in cached/checked state.")
        lines.append("")

    if errors:
        shown_err = errors[:15] if concise else errors
        lines.append(f"### Errors ({len(errors)})")
        lines.append("")
        lines.append("| Package | Provider | Consecutive | Error |")
        lines.append("| --- | --- | ---: | --- |")
        for e in shown_err:
            msg = str(e.get("last_error", "")).replace("|", "\\|")
            lines.append(
                f"| `{e['kind']}:{e['name']}` | `{e['provider']}` | {e.get('consecutive_errors', 0)} | {msg} |"
            )
        if concise and len(errors) > len(shown_err):
            lines.append(f"\n_...and {len(errors) - len(shown_err)} more in `updates.json` / `updates.md`._")
        lines.append("")

    if not concise and unsupported:
        lines.append(f"### Unsupported Hosts ({len(unsupported)})")
        lines.append("")
        lines.append("| Package | Source URL | Reason |")
        lines.append("| --- | --- | --- |")
        for u in unsupported:
            lines.append(f"| `{u['kind']}:{u['name']}` | {u.get('source_url', '')} | {u.get('reason', '')} |")
        lines.append("")

    return "\n".join(lines) + "\n"


def get_commit_sha(repo_dir: str) -> str:
    res = subprocess.run(["git", "-C", repo_dir, "rev-parse", "HEAD"], text=True, capture_output=True)
    return res.stdout.strip() if res.returncode == 0 else ""


def run_check(args: argparse.Namespace) -> int:
    repo_dir = os.path.abspath(args.repo)
    bomtree_bin = os.path.abspath(args.bomtree)
    now_dt = parse_iso(args.now) if args.now else utc_now()
    now_iso = format_iso(now_dt)

    pkg_filter = {tok.strip() for tok in re.split(r"[\s,]+", (args.packages or "").strip()) if tok.strip()}
    packages = load_packages(bomtree_bin, repo_dir, args.kind, pkg_filter)
    cfg_map = load_config(args.config)
    state = load_state(args.state, args.reset_state)
    state_pkgs: dict[str, dict] = state["packages"]

    # Prune packages removed from the repository (only when scanning the full unfiltered repo).
    active_keys = {p["key"] for p in packages}
    if args.kind == "all" and not pkg_filter:
        for old_key in list(state_pkgs.keys()):
            if old_key not in active_keys:
                del state_pkgs[old_key]

    base_overrides: dict[str, str] = {}
    if getattr(args, "provider_base_override", None):
        for pair in args.provider_base_override:
            if "=" in pair:
                k, v = pair.split("=", 1)
                base_overrides[k.strip()] = v.strip()

    github_token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    client = BudgetHTTPClient(
        max_requests=args.max_requests,
        github_token=github_token,
        timeout=args.timeout,
        base_overrides=base_overrides,
    )

    unsupported_list: list[dict] = []
    supported_pkgs: list[tuple[dict, dict, str, dict]] = []

    for pkg in packages:
        override = cfg_map.get(pkg["key"]) or {}
        if override.get("skip"):
            continue
        provider, info = detect_provider(pkg, override)
        if provider == "unsupported":
            unsupported_list.append(
                {
                    "kind": pkg["kind"],
                    "name": pkg["name"],
                    "file_path": pkg["file_path"],
                    "current_latest": pkg["current_latest"],
                    "source_url": pkg["source_url"],
                    "reason": info.get("reason", "unsupported"),
                }
            )
            continue
        supported_pkgs.append((pkg, override, provider, info))

    # Strict oldest-checked-first ordering across binary and source packages equally.
    force_check = bool(pkg_filter)
    never_checked: list[tuple[dict, dict, str, dict]] = []
    recheck_queue: list[tuple[datetime, str, tuple[dict, dict, str, dict]]] = []

    for item in supported_pkgs:
        pkg = item[0]
        entry = state_pkgs.get(pkg["key"]) or {}
        if not entry.get("last_checked_at"):
            never_checked.append(item)
        elif is_eligible(entry, now_dt, args.min_recheck_hours, force_check):
            dt = parse_iso(entry.get("last_checked_at")) or datetime.fromtimestamp(0, tz=timezone.utc)
            recheck_queue.append((dt, pkg["key"], item))

    never_checked.sort(key=lambda x: x[0]["key"])
    recheck_queue.sort(key=lambda x: (x[0], x[1]))
    queue = never_checked + [x[2] for x in recheck_queue]

    checked_this_run = 0
    try:
        for pkg, override, provider, info in queue:
            if client.requests_made >= client.max_requests:
                break
            if provider in client.rate_limited_providers:
                continue
            entry = dict(state_pkgs.get(pkg["key"]) or {})
            entry["provider"] = provider
            allow_pre = bool(override.get("allow_prerelease") or is_prerelease(pkg["current_latest"]))
            pin_prefix = (override.get("pin_prefix") or "").strip()
            handler = PROVIDER_HANDLERS[provider]

            try:
                res = handler(client, pkg, info, entry, allow_pre, pin_prefix)
                checked_this_run += 1
                entry["last_checked_at"] = now_iso
                entry["consecutive_errors"] = 0
                entry["last_error"] = ""
                if res.get("etag") is not None:
                    entry["etag"] = res["etag"]
                if res.get("provider_hint") is not None:
                    entry["provider_hint"] = res["provider_hint"]
                if res["status"] == "ok":
                    entry["latest_version"] = res.get("latest_version", "")
                    entry["latest_tag"] = res.get("latest_tag", "")
                    entry["release_url"] = res.get("release_url", "")
                    entry["candidate_download_url"] = res.get("candidate_download_url", "")
                    entry["status"] = "ok"
                elif res["status"] == "not_modified":
                    entry["status"] = "ok"
                state_pkgs[pkg["key"]] = entry
            except ProviderRateLimited as exc:
                sys.stderr.write(f"warning: {exc}; pausing provider '{provider}' for rest of run\n")
                continue
            except BudgetExhausted:
                break
            except UpstreamError as exc:
                checked_this_run += 1
                entry["last_checked_at"] = now_iso
                entry["consecutive_errors"] = int(entry.get("consecutive_errors") or 0) + 1
                entry["last_error"] = str(exc)
                entry["status"] = "error"
                state_pkgs[pkg["key"]] = entry
    finally:
        save_state_atomic(args.state, state)

    # Full-repo reconciliation against cached upstream versions.
    updates: list[dict] = []
    errors: list[dict] = []
    for pkg, override, provider, _ in supported_pkgs:
        entry = state_pkgs.get(pkg["key"]) or {}
        if int(entry.get("consecutive_errors") or 0) > 0:
            errors.append(
                {
                    "kind": pkg["kind"],
                    "name": pkg["name"],
                    "file_path": pkg["file_path"],
                    "provider": entry.get("provider") or provider,
                    "source_url": pkg["source_url"],
                    "consecutive_errors": int(entry.get("consecutive_errors") or 0),
                    "last_checked_at": entry.get("last_checked_at", ""),
                    "last_error": entry.get("last_error", ""),
                }
            )
        latest = (entry.get("latest_version") or "").strip()
        if not latest:
            continue
        pin_prefix = (override.get("pin_prefix") or "").strip()
        if pin_prefix and not latest.startswith(pin_prefix):
            continue
        if latest in pkg["versions"]:
            continue
        if version_key(latest) <= version_key(pkg["current_latest"]):
            continue
        updates.append(
            {
                "kind": pkg["kind"],
                "name": pkg["name"],
                "file_path": pkg["file_path"],
                "current_versions": pkg["versions"],
                "current_latest": pkg["current_latest"],
                "upstream_latest": latest,
                "upstream_tag": entry.get("latest_tag", ""),
                "provider": entry.get("provider") or provider,
                "current_source_url": pkg["source_url"],
                "candidate_download_url": entry.get("candidate_download_url", ""),
                "release_url": entry.get("release_url", ""),
                "license": pkg["license"],
                "homepage": pkg["homepage"],
                "maintainer": pkg["maintainer"],
                "last_checked_at": entry.get("last_checked_at", ""),
            }
        )

    updates.sort(key=lambda u: (u["kind"], u["name"]))
    errors.sort(key=lambda e: (e["kind"], e["name"]))
    unsupported_list.sort(key=lambda u: (u["kind"], u["name"]))

    report = {
        "meta": {
            "generated_at": now_iso,
            "commit_sha": get_commit_sha(repo_dir),
            "requests_made": client.requests_made,
            "max_requests": client.max_requests,
            "checked_this_run": checked_this_run,
            "rate_limited_providers": sorted(client.rate_limited_providers),
            "total_packages": len(packages),
            "supported_packages": len(supported_pkgs),
            "updates_count": len(updates),
            "errors_count": len(errors),
            "unsupported_count": len(unsupported_list),
        },
        "updates": updates,
        "errors": errors,
        "unsupported": unsupported_list,
    }

    if args.out_json:
        p = Path(args.out_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.out_md:
        p = Path(args.out_md)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(format_markdown(report, concise=False), encoding="utf-8")
    if args.summary:
        p = Path(args.summary)
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as fh:
            fh.write(format_markdown(report, concise=True))

    print(
        f"update-check done: requests={client.requests_made}/{client.max_requests} "
        f"checked={checked_this_run} updates={len(updates)} errors={len(errors)} "
        f"unsupported={len(unsupported_list)}"
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", default=".", help="path to bomtree git repository")
    p.add_argument("--bomtree", required=True, help="path to bomtree binary")
    p.add_argument("--config", default=".github/update-check-config.json", help="optional overrides JSON file")
    p.add_argument("--state", required=True, help="path to rolling state JSON file")
    p.add_argument("--reset-state", action="store_true", help="ignore existing state file")
    p.add_argument("--max-requests", type=int, default=100, help="strict outbound HTTP request cap")
    p.add_argument("--min-recheck-hours", type=float, default=12.0, help="skip packages checked more recently than this")
    p.add_argument("--kind", choices=["all", "binary", "source"], default="all", help="filter package kind")
    p.add_argument("--packages", default="", help="optional comma/space-separated package filter (bypasses recheck/backoff)")
    p.add_argument("--timeout", type=int, default=15, help="per-request HTTP timeout in seconds")
    p.add_argument("--now", default="", help="optional ISO-8601 UTC timestamp override")
    p.add_argument("--provider-base-override", action="append", default=[], help=argparse.SUPPRESS)
    p.add_argument("--out-json", required=True, help="path to write updates.json")
    p.add_argument("--out-md", help="optional path to write updates.md")
    p.add_argument("--summary", help="optional path to append Markdown summary")
    return p


def main() -> int:
    args = build_parser().parse_args()
    return run_check(args)


if __name__ == "__main__":
    raise SystemExit(main())
