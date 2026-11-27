"""List an organisation's public repositories and find new upstream organisations, anonymously.

The organisation page (``github.com/orgs/<org>/repositories``) carries its repository list as embedded JSON and
costs nothing from the 60-requests-an-hour anonymous API budget, so it is read first; the REST API is the fallback
when the page cannot be read or its shape has changed. An organisation neither source can list is reported as
failed: it is never mistaken for an empty or removed one.
"""

from __future__ import annotations

import json
import re
from typing import Any

from refreshlib.common import SAFE_NAME_RE, RefreshError
from refreshlib.net import HttpClient

_EMBEDDED_RE = re.compile(
    r'<script type="application/json" data-target="react-app\.embeddedData">(.*?)</script>', re.DOTALL
)
MAX_PAGES = 20
API_ACCEPT = "application/vnd.github+json"


class ListingError(RefreshError):
    """One source could not list the organisation."""


def _entry(
    name: str, language: str | None, fork: bool, archived: bool, licence: str | None, updated: str | None
) -> dict[str, Any]:
    return {
        "name": name,
        "language": language,
        "fork": bool(fork),
        "archived": bool(archived),
        "licence_label": licence,
        "updated": updated,
    }


def parse_org_page(html: str, org: str) -> tuple[list[dict[str, Any]], int, int]:
    """``(repositories, page_count, repository_count)`` from one organisation repositories page."""
    for blob in _EMBEDDED_RE.findall(html):
        try:
            data = json.loads(blob)
            route = data["payload"]["orgReposPageRoute"]
            repositories = route["repositories"]
            page_count, total = int(route["pageCount"]), int(route["repositoryCount"])
        except (ValueError, KeyError, TypeError):
            continue
        found = []
        for item in repositories:
            name = item.get("name")
            if str(item.get("owner", "")).casefold() != org.casefold() or not SAFE_NAME_RE.fullmatch(
                str(name)
            ):
                raise ListingError(f"{org}: unexpected repository entry on the organisation page")
            language = (item.get("primaryLanguage") or {}).get("name")
            updated = (item.get("lastUpdated") or {}).get("timestamp")
            archived = "archive" in str(item.get("type", "")).casefold()
            found.append(
                _entry(name, language, item.get("isFork", False), archived, item.get("license"), updated)
            )
        return found, page_count, total
    raise ListingError(f"{org}: the organisation page holds no repository data (its layout may have changed)")


def list_by_page(http: HttpClient, org: str) -> list[dict[str, Any]]:
    repositories: list[dict[str, Any]] = []
    page, pages, total = 1, 1, 0
    while page <= pages:
        url = f"https://github.com/orgs/{org}/repositories?type=all" + (f"&page={page}" if page > 1 else "")
        response = http.get(url)
        if response.status == 404:
            raise ListingError(f"{org}: not found (HTTP 404)")
        if not response.ok:
            raise ListingError(f"{org}: organisation page answered HTTP {response.status}")
        found, pages, total = parse_org_page(response.text, org)
        if pages > MAX_PAGES:
            raise ListingError(f"{org}: {pages} pages of repositories is above the limit of {MAX_PAGES}")
        repositories.extend(found)
        page += 1
    if len({r["name"] for r in repositories}) != total:
        raise ListingError(f"{org}: the page lists {len(repositories)} repositories but states {total}")
    return repositories


def list_by_api(http: HttpClient, org: str) -> list[dict[str, Any]]:
    repositories: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        url = f"https://api.github.com/orgs/{org}/repos?per_page=100&type=public&page={page}"
        response = http.get(url, accept=API_ACCEPT)
        if response.rate_limited:
            raise ListingError(f"{org}: the anonymous API rate limit is used up")
        if response.status == 404:
            raise ListingError(f"{org}: not found (HTTP 404)")
        if not response.ok:
            raise ListingError(f"{org}: API answered HTTP {response.status}")
        try:
            batch = response.json()
        except ValueError as error:
            raise ListingError(f"{org}: the API answer is not JSON") from error
        if not isinstance(batch, list):
            raise ListingError(f"{org}: unexpected API answer")
        for item in batch:
            name = item.get("name")
            if not SAFE_NAME_RE.fullmatch(str(name)):
                raise ListingError(f"{org}: unexpected repository name")
            licence = (item.get("license") or {}).get("name")
            repositories.append(
                _entry(
                    name,
                    item.get("language"),
                    item.get("fork", False),
                    item.get("archived", False),
                    licence,
                    item.get("pushed_at"),
                )
            )
        if len(batch) < 100:
            return repositories
    raise ListingError(f"{org}: more than {MAX_PAGES * 100} repositories")


def list_organisation(http: HttpClient, org: str) -> dict[str, Any]:
    """``{"status": "listed"|"not_found"|"failed", "source", "repositories", "errors"}``."""
    errors: list[str] = []
    for source, lister in (("page", list_by_page), ("api", list_by_api)):
        try:
            found = lister(http, org)
        except ListingError as error:
            errors.append(f"{source}: {error}")
            continue
        found.sort(key=lambda r: r["name"].casefold())
        return {"status": "listed", "source": source, "repositories": found, "errors": errors}
    missing = all("not found (HTTP 404)" in e for e in errors)
    return {
        "status": "not_found" if missing else "failed",
        "source": None,
        "repositories": [],
        "errors": errors,
    }


def find_organisations(http: HttpClient, config: dict[str, Any]) -> dict[str, Any]:
    """Organisations matching the committed pattern that the search or the probes see, plus other search hits.

    ``errors`` names every source that could not answer, so a quiet run is distinguishable from a blind one.
    """
    pattern = re.compile(config["org_pattern"])
    detection = config.get("new_organisation_detection") or {}
    committed = {o.casefold() for o in config["organisations"]}
    found: dict[str, list[str]] = {}
    other: set[str] = set()
    errors: list[str] = []
    for query in detection.get("search_queries") or []:
        url = f"https://api.github.com/search/users?q={query}&per_page=100"
        response = http.get(url, accept=API_ACCEPT)
        if not response.ok:
            why = "rate limited" if response.rate_limited else f"HTTP {response.status}"
            errors.append(f"organisation search {query!r}: {why}")
            continue
        try:
            payload = response.json()
            items = list(payload["items"])
        except (ValueError, KeyError, TypeError):
            errors.append(f"organisation search {query!r}: the answer holds no result list")
            continue
        if int(payload.get("total_count") or 0) > len(items):
            errors.append(f"organisation search {query!r}: more results than one page; narrow the query")
        for item in items:
            login = str(item.get("login", "")).casefold()
            if not SAFE_NAME_RE.fullmatch(login):
                continue
            if pattern.fullmatch(login):
                found.setdefault(login, []).append("search")
            else:
                other.add(login)
    for family in detection.get("probe_families") or []:
        login = f"aspose-{family}-foss"
        if login in committed or not pattern.fullmatch(login):
            continue
        response = http.head(f"https://github.com/{login}")
        if response.ok:
            found.setdefault(login, []).append("probe")
        elif response.status != 404:
            errors.append(f"probe {login}: HTTP {response.status}")
    return {
        "new": {login: sorted(set(how)) for login, how in sorted(found.items()) if login not in committed},
        "other_candidates": sorted(other),
        "errors": errors,
    }
