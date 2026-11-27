"""Anonymous package-registry lookups (PyPI, NuGet, Maven Central, npm, crates.io, the Go module proxy).

The per-ecosystem endpoints follow the drift audit's collector of 2026-11-27. Every lookup returns
``{"ecosystem", "coordinate", "state", "latest", "latest_date", "versions", "repository"}`` where ``state`` is
``published``, ``not_found`` or ``unknown`` (the registry did not answer: never read as "not published").
"""

from __future__ import annotations

import re
import urllib.parse
from email.utils import parsedate_to_datetime
from typing import Any

from refreshlib.common import SAFE_PACKAGE_RE
from refreshlib.net import HttpClient

_PRERELEASE_RE = re.compile(r"(?i)(?:-|\.)?(?:alpha|beta|rc|dev|preview|snapshot)")


def version_key(version: str) -> tuple[int, ...]:
    """Numeric ordering of dotted versions (``26.9.0`` < ``26.11.0``); a leading ``v`` is ignored."""
    return tuple(int(n) for n in re.findall(r"\d+", str(version).lstrip("vV").split("+")[0].split("-")[0]))


def is_prerelease(version: str) -> bool:
    return bool(_PRERELEASE_RE.search(str(version)))


def latest_of(versions: list[str]) -> str | None:
    stable = [v for v in versions if not is_prerelease(v)] or versions
    return max(stable, key=version_key) if stable else None


def _result(
    ecosystem: str,
    coordinate: str,
    state: str,
    versions: dict[str, str | None] | None = None,
    latest: str | None = None,
    repository: str | None = None,
) -> dict[str, Any]:
    versions = versions or {}
    latest = latest or latest_of(list(versions))
    return {
        "ecosystem": ecosystem,
        "coordinate": coordinate,
        "state": state,
        "latest": latest,
        "latest_date": (versions.get(latest) or None) if latest else None,
        "versions": versions,
        "repository": repository,
    }


def lookup(http: HttpClient, ecosystem: str, coordinate: str) -> dict[str, Any]:
    if not SAFE_PACKAGE_RE.fullmatch(coordinate or "") or ".." in coordinate:
        return _result(ecosystem, str(coordinate)[:100], "unknown")
    handler = _HANDLERS.get(ecosystem)
    if handler is None:
        return _result(ecosystem, coordinate, "unknown")
    try:
        return handler(http, coordinate)
    except (ValueError, KeyError, TypeError, AttributeError):
        return _result(ecosystem, coordinate, "unknown")


def _missing(ecosystem: str, coordinate: str, status: int) -> dict[str, Any]:
    return _result(ecosystem, coordinate, "not_found" if status in (404, 410) else "unknown")


def _pypi(http: HttpClient, name: str) -> dict[str, Any]:
    response = http.get(f"https://pypi.org/pypi/{name}/json")
    if not response.ok:
        return _missing("pypi", name, response.status)
    data = response.json()
    versions = {
        v: min((f.get("upload_time_iso_8601") for f in files if f.get("upload_time_iso_8601")), default=None)
        for v, files in data["releases"].items()
        if files and not all(f.get("yanked") for f in files)
    }
    info = data["info"]
    urls = list((info.get("project_urls") or {}).values()) + [info.get("home_page") or ""]
    repository = next((u for u in urls if u and "github.com" in u), None)
    return _result("pypi", name, "published", versions, info.get("version"), repository)


def _nuget(http: HttpClient, name: str) -> dict[str, Any]:
    response = http.get(f"https://api.nuget.org/v3/registration5-gz-semver2/{name.lower()}/index.json")
    if not response.ok:
        return _missing("nuget", name, response.status)
    versions: dict[str, str | None] = {}
    repository = None
    for page in response.json()["items"]:
        items = page.get("items")
        if items is None:
            sub = http.get(page["@id"])
            if not sub.ok:
                return _result("nuget", name, "unknown")
            items = sub.json()["items"]
        for item in items:
            entry = item["catalogEntry"]
            if entry.get("listed", True):
                versions[entry["version"]] = entry.get("published")
                repository = entry.get("projectUrl") or repository
    return _result("nuget", name, "published" if versions else "not_found", versions, repository=repository)


def _maven(http: HttpClient, coordinate: str) -> dict[str, Any]:
    group, _, artifact = coordinate.partition(":")
    if not artifact:
        return _result("maven", coordinate, "unknown")
    base = f"https://repo1.maven.org/maven2/{group.replace('.', '/')}/{artifact}"
    response = http.get(base + "/maven-metadata.xml")
    if not response.ok:
        return _missing("maven", coordinate, response.status)
    names = re.findall(r"<version>([^<]{1,80})</version>", response.text)
    release = re.findall(r"<release>([^<]{1,80})</release>", response.text)
    versions: dict[str, str | None] = dict.fromkeys(names)
    latest = release[0] if release else latest_of(names)
    if latest:
        head = http.head(f"{base}/{latest}/{artifact}-{latest}.pom")
        stamp = head.headers.get("last-modified") if head.ok else None
        versions[latest] = parsedate_to_datetime(stamp).isoformat() if stamp else None
    return _result("maven", coordinate, "published", versions, latest)


def _npm(http: HttpClient, name: str) -> dict[str, Any]:
    response = http.get(f"https://registry.npmjs.org/{urllib.parse.quote(name, safe='@')}")
    if not response.ok:
        return _missing("npm", name, response.status)
    data = response.json()
    times = data.get("time") or {}
    versions = {v: times.get(v) for v in data.get("versions") or {}}
    repository = data.get("repository")
    repository = repository.get("url") if isinstance(repository, dict) else repository
    latest = (data.get("dist-tags") or {}).get("latest")
    return _result("npm", name, "published", versions, latest, repository)


def _cargo(http: HttpClient, name: str) -> dict[str, Any]:
    response = http.get(f"https://crates.io/api/v1/crates/{name}")
    if not response.ok:
        return _missing("cargo", name, response.status)
    data = response.json()
    versions = {v["num"]: v.get("created_at") for v in data.get("versions") or [] if not v.get("yanked")}
    crate = data["crate"]
    return _result(
        "cargo",
        name,
        "published",
        versions,
        crate.get("max_stable_version") or crate.get("max_version"),
        crate.get("repository"),
    )


def _go(http: HttpClient, module: str) -> dict[str, Any]:
    encoded = re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), module)
    response = http.get(f"https://proxy.golang.org/{encoded}/@v/list")
    if not response.ok:
        return _missing("go", module, response.status)
    names = response.text.split()
    if not names:
        return _result("go", module, "not_found")
    latest = latest_of(names)
    versions: dict[str, str | None] = dict.fromkeys(names)
    info = http.get(f"https://proxy.golang.org/{encoded}/@v/{latest}.info")
    if info.ok:
        versions[latest] = info.json().get("Time")
    return _result("go", module, "published", versions, latest, f"https://{module}")


_HANDLERS = {"pypi": _pypi, "nuget": _nuget, "maven": _maven, "npm": _npm, "cargo": _cargo, "go": _go}
