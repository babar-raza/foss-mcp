"""What discovery and preparation need to know about one upstream repository.

Read from git (``ls-remote`` plus a blobless depth-1 clone whose file list is local and whose few needed files are
fetched on demand), from the package registry and from products.aspose.org. Everything read is data: file
contents are only parsed, never executed, and names taken from them are validated before use.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from refreshlib import classify, registry
from refreshlib.common import SAFE_PACKAGE_RE, RefreshError
from refreshlib.net import Git, HttpClient, remove_tree

FACTS_SCHEMA = 1
_EXAMPLE_DIRS = {"example", "examples", "_examples", "sample", "samples", "apiexamples"}
_TEST_DIRS = {"test", "tests", "testing"}
_FONT_OR_LIB = re.compile(r"(?i)\.(?:ttf|ttc|otf|dll|so|dylib|exe|jar)$")


def _segments(path: str) -> set[str]:
    return {part.casefold() for part in path.split("/")[:-1]}


def licence_kind(text: str, rules: Mapping[str, Any]) -> str | None:
    for kind, marker in (rules["licence"]["permissive_markers"]).items():
        if re.search(marker, text):
            return str(kind)
    return None


def _root_first(paths: list[str]) -> list[str]:
    return sorted(paths, key=lambda p: (p.count("/"), len(p), p))


def manifest_candidates(paths: list[str], platform: str, rules: Mapping[str, Any]) -> list[str]:
    excluded = {d.casefold() for d in rules["source"]["excluded_dirs"]}
    patterns = [re.compile(p) for p in rules["build_manifests"].get(platform) or []]
    found = [p for p in paths if not _segments(p) & excluded and any(x.search(p) for x in patterns)]
    # The rule list is a preference order: a declarative manifest (pyproject.toml) before a script (setup.py).
    ordered = sorted(_root_first(found), key=lambda p: next(i for i, x in enumerate(patterns) if x.search(p)))
    if platform == "net":
        # The library project, not a tool or a test project: prefer one whose name carries FOSS.
        ordered.sort(key=lambda p: (0 if re.search(r"(?i)foss", p.rsplit("/", 1)[-1]) else 1, p.count("/")))
    return ordered


def parse_manifest(platform: str, path: str, text: str) -> dict[str, str | None]:
    """``{"package", "version"}`` as the build manifest declares them (either may be None)."""
    package: str | None = None
    version: str | None = None
    name = path.rsplit("/", 1)[-1].casefold()

    def first(pattern: str) -> str | None:
        match = re.search(pattern, text, re.MULTILINE)
        return match.group(1).strip() if match else None

    try:
        if name in ("pyproject.toml", "cargo.toml"):
            data = tomllib.loads(text)
            table = data.get("project") or data.get("package") or (data.get("tool") or {}).get("poetry") or {}
            package, version = table.get("name"), table.get("version")
        elif name == "setup.py":
            package = first(r"\bname\s*=\s*['\"]([^'\"]+)['\"]")
            version = first(r"\bversion\s*=\s*['\"]([^'\"]+)['\"]")
        elif name.endswith(".csproj"):
            package = first(r"<PackageId>([^<]+)</PackageId>") or first(
                r"<AssemblyName>([^<$]+)</AssemblyName>"
            )
            package = package or path.rsplit("/", 1)[-1][: -len(".csproj")]
            version = first(r"<(?:Package)?Version>([^<$]+)</(?:Package)?Version>")
        elif name == "pom.xml":
            head = re.sub(
                r"(?s)<(parent|dependencies|dependencyManagement|build|profiles)>.*?</\1>", "", text
            )
            group = re.search(r"<groupId>([^<$]+)</groupId>", head) or re.search(
                r"<groupId>([^<$]+)</groupId>", text
            )
            artifact = re.search(r"<artifactId>([^<$]+)</artifactId>", head)
            if group and artifact:
                package = f"{group.group(1).strip()}:{artifact.group(1).strip()}"
            version = (re.search(r"<version>([^<$]+)</version>", head) or [None, None])[1]
        elif name == "package.json":
            data = json.loads(text)
            package, version = data.get("name"), data.get("version")
        elif name == "go.mod":
            package = first(r"^module\s+(\S+)")
        elif name == "cmakelists.txt":
            version = first(r"(?is)\bproject\s*\([^)]*?\bVERSION\s+([0-9][0-9.]*)")
    except (ValueError, TypeError, AttributeError):
        return {"package": None, "version": None}
    package = package if isinstance(package, str) and SAFE_PACKAGE_RE.fullmatch(package) else None
    version = str(version)[:40] if isinstance(version, str) else None
    return {"package": package, "version": version}


def inspect_tree(git: Git, repo_dir: Path, platform: str | None, rules: Mapping[str, Any]) -> dict[str, Any]:
    paths = git.files(repo_dir)
    excluded = {d.casefold() for d in rules["source"]["excluded_dirs"]}
    warnings = rules.get("warnings") or {}

    def text_of(path: str) -> str:
        data = git.blob(repo_dir, path)
        return "" if data is None else data.decode("utf-8", "replace")

    licence_pattern = re.compile(rules["licence"]["file_pattern"])
    licences = [
        {"path": p, "kind": licence_kind(text_of(p), rules)}
        for p in _root_first([p for p in paths if licence_pattern.search(p)])[:4]
    ]
    restrictive = re.compile(rules["licence"]["restrictive_name_pattern"])
    readme_paths = _root_first([p for p in paths if re.fullmatch(r"(?i)readme(\.(md|rst|txt))?", p)])
    readme: dict[str, Any] = {"path": None, "bytes": 0}
    if readme_paths:
        data = git.blob(repo_dir, readme_paths[0])
        readme = {"path": readme_paths[0], "bytes": len(data or b"")}
    manifests = manifest_candidates(paths, platform, rules) if platform else []
    declared: dict[str, str | None] = {"package": None, "version": None}
    for path in manifests[:3]:
        parsed = parse_manifest(platform or "", path, text_of(path))
        declared = {k: declared[k] or parsed[k] for k in declared}
        if declared["package"] and declared["version"]:
            break
    suspect = re.compile(warnings.get("suspect_asset_pattern") or r"(?!)")
    commercial = re.compile(warnings.get("commercial_reference_pattern") or r"(?!)")
    example_files = [p for p in paths if _segments(p) & _EXAMPLE_DIRS]
    example_projects = [p for p in example_files if p.casefold().endswith(".csproj")][:12]
    attributes = text_of(".gitattributes") if ".gitattributes" in paths else ""
    return {
        "files": len(paths),
        "source_files": len(classify.source_files(paths, platform, rules)) if platform else 0,
        "licences": licences,
        "restrictive_licence_files": [
            p
            for p in paths
            if restrictive.search(p.rsplit("/", 1)[-1])
            and not _segments(p) & excluded
            and re.search(r"(?i)licen[sc]e|copying|eula", p.rsplit("/", 1)[-1])
        ][:10],
        "readme": readme,
        "build_manifests": manifests[:10],
        "manifest_package": declared["package"],
        "manifest_version": declared["version"],
        "example_files": len(example_files),
        "test_files": len([p for p in paths if _segments(p) & _TEST_DIRS and not _FONT_OR_LIB.search(p)]),
        "suspect_assets": [p for p in paths if suspect.search(p)][:20],
        "commercial_references": [p for p in example_projects if commercial.search(text_of(p))],
        "uses_lfs": "filter=lfs" in attributes,
    }


def registry_facts(
    http: HttpClient,
    platform: str,
    family: str,
    display: str,
    tree: Mapping[str, Any],
    rules: Mapping[str, Any],
) -> dict[str, Any]:
    """The package the manifest declares, else the committed name patterns, looked up in the platform's
    registry. The first published candidate wins."""
    settings = rules["registry"]
    ecosystem = settings["ecosystems"].get(platform)
    if ecosystem is None:
        return {"state": "unknown", "ecosystem": None, "tried": []}
    candidates: list[tuple[str, str]] = []
    declared = tree.get("manifest_package")
    if declared and platform != "cpp":
        candidates.append((declared, "manifest"))
    for pattern in settings["guesses"].get(platform) or []:
        name = pattern.format(family=family, Family=display)
        if name not in [c for c, _ in candidates]:
            candidates.append((name, "guess"))
    tried: list[str] = []
    unanswered = False
    for coordinate, source in candidates:
        found = registry.lookup(http, ecosystem, coordinate)
        tried.append(coordinate)
        if found["state"] == "published":
            return {
                "state": "published",
                "ecosystem": ecosystem,
                "coordinate": coordinate,
                "coordinate_source": source,
                "latest": found["latest"],
                "latest_date": found["latest_date"],
                "tried": tried,
            }
        unanswered = unanswered or found["state"] == "unknown"
    state = "unknown" if unanswered or not tried else "not_found"
    return {"state": state, "ecosystem": ecosystem, "tried": tried}


def aspose_org_listed(http: HttpClient, family: str, platform: str) -> bool | None:
    response = http.head(f"https://products.aspose.org/{family}/{platform}/")
    return True if response.status == 200 else False if response.status == 404 else None


def collect(
    git: Git,
    http: HttpClient,
    org: str,
    entry: Mapping[str, Any],
    served: Mapping[str, Any] | None,
    rules: Mapping[str, Any],
    family_display: Mapping[str, str],
    scratch: Path,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Facts of one repository. The file inspection of *previous* is reused while the head commit is unchanged;
    the registry is asked again every time (publication happens without a commit)."""
    name = str(entry["name"])
    full_name = f"{org}/{name}"
    platform = classify.platform_of(name, entry.get("language"), rules)
    family = classify.family_of(org)
    facts: dict[str, Any] = {
        "schema": FACTS_SCHEMA,
        "repository": full_name,
        "organisation": org,
        "name": name,
        "family": family,
        "platform": platform,
        "library": f"{family}_{platform}" if family and platform else None,
        "language": entry.get("language"),
        "archived": entry.get("archived", False),
        "fork": entry.get("fork", False),
        "licence_label": entry.get("licence_label"),
        "updated": entry.get("updated"),
        "served": dict(served) if served else None,
        "head": None,
        "default_branch": None,
        "tags": [],
        "tree": None,
        "registry": None,
        "aspose_org_listed": None,
        "errors": [],
    }
    try:
        remote = git.ls_remote(full_name)
    except RefreshError as error:
        facts["errors"].append(str(error))
        return facts
    facts["head"] = remote["head"]
    facts["default_branch"] = remote["default_branch"]
    facts["tags"] = sorted(remote["tags"], key=registry.version_key)
    if (
        served
        or classify.excluded_by_name(name, rules)
        or (platform and platform not in rules["supported_platforms"])
    ):
        return facts
    if not facts["head"]:
        facts["tree"] = {"files": 0, "source_files": 0}
        return facts
    unchanged = bool(previous) and previous.get("head") == facts["head"] and previous.get("tree")
    if unchanged and previous.get("platform") == platform:
        facts["tree"] = previous["tree"]
    else:
        checkout = Path(scratch) / f"{org}__{name}"
        try:
            git.snapshot_tree(full_name, checkout)
            facts["tree"] = inspect_tree(git, checkout, platform, rules)
        except RefreshError as error:
            facts["errors"].append(str(error))
            return facts
        finally:
            if checkout.exists():
                remove_tree(checkout)
    if platform and family:
        display = family_display.get(family, family.title())
        facts["registry"] = registry_facts(http, platform, family, display, facts["tree"], rules)
        facts["aspose_org_listed"] = aspose_org_listed(http, family, platform)
    return facts
