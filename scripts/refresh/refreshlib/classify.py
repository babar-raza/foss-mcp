"""The deterministic classification rules of config/discovery/rules.yaml. Pure functions of collected facts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

SERVED = "served"
LAUNCHABLE = "launchable"
NOT_YET = "not_yet"
UNSUPPORTED = "unsupported_platform"
NOT_A_PRODUCT = "not_a_product"
UNKNOWN = "unknown"
CLASSES = (SERVED, LAUNCHABLE, NOT_YET, UNSUPPORTED, NOT_A_PRODUCT, UNKNOWN)


def platform_of(name: str, language: str | None, rules: Mapping[str, Any]) -> str | None:
    for item in rules["platform_name_patterns"]:
        if re.search(item["pattern"], name):
            return str(item["platform"])
    return (rules.get("language_platforms") or {}).get(language or "")


def family_of(org: str) -> str | None:
    match = re.fullmatch(r"aspose-([a-z0-9]+(?:-[a-z0-9]+)*)-foss", org.casefold())
    return match.group(1).replace("-", "") if match else None


def excluded_by_name(name: str, rules: Mapping[str, Any]) -> str | None:
    section = rules.get("not_a_product") or {}
    if name in (section.get("names") or []):
        return f"{name} is an organisation profile repository"
    for pattern in section.get("name_patterns") or []:
        if re.search(pattern, name):
            return f"the name marks a wrapper server, not a library (rule {pattern!r})"
    return None


def source_files(paths: list[str], platform: str, rules: Mapping[str, Any]) -> list[str]:
    """Library source files of *platform*: test, example, vendored and build-output folders never count."""
    source = rules["source"]
    extensions = tuple((source.get("extensions") or {}).get(platform) or ())
    excluded = {d.casefold() for d in source.get("excluded_dirs") or []}
    patterns = [re.compile(p) for p in source.get("excluded_file_patterns") or []]
    found = []
    for path in paths:
        parts = path.split("/")
        if not extensions or not path.casefold().endswith(extensions):
            continue
        if any(part.casefold() in excluded for part in parts[:-1]):
            continue
        if any(p.search(path) for p in patterns):
            continue
        found.append(path)
    return found


def classify(facts: Mapping[str, Any], rules: Mapping[str, Any]) -> dict[str, Any]:
    """``{"class", "reasons", "warnings", "score"}`` for one repository's facts."""
    if facts.get("served"):
        served = facts["served"]
        pin = f" at {str(served.get('commit'))[:12]}" if served.get("commit") else ""
        return _verdict(SERVED, [f"served as {served['key']}{pin}"])
    reason = excluded_by_name(facts["name"], rules)
    if reason:
        return _verdict(NOT_A_PRODUCT, [reason])
    platform = facts.get("platform")
    tree = facts.get("tree")
    if platform and platform not in rules["supported_platforms"]:
        return _verdict(
            UNSUPPORTED,
            [f"platform {platform!r} is not served (served: {', '.join(rules['supported_platforms'])})"],
        )
    if tree is None:
        return _verdict(
            UNKNOWN,
            [
                "the repository could not be inspected: "
                + "; ".join(facts.get("errors") or ["no facts collected"])
            ],
        )
    if platform is None:
        return _verdict(NOT_A_PRODUCT, ["no platform: neither the name nor the primary language names one"])
    if tree.get("source_files", 0) == 0:
        return _verdict(NOT_A_PRODUCT, [f"no {platform} library source files"])

    failed: list[str] = []
    minimum = int(rules["source"]["minimum_files"])
    if tree["source_files"] < minimum:
        failed.append(f"only {tree['source_files']} library source files (at least {minimum} required)")
    licences = tree.get("licences") or []
    if not licences:
        failed.append("no licence file at the repository root or in License/")
    elif not any(item.get("kind") for item in licences):
        failed.append("the licence file is not a recognised permissive licence (MIT, Apache-2.0, BSD)")
    readme = tree.get("readme") or {}
    needed = int(rules["readme"]["minimum_bytes"])
    if not readme.get("path"):
        failed.append("no README")
    elif readme.get("bytes", 0) < needed:
        failed.append(f"the README is {readme.get('bytes', 0)} bytes (at least {needed} required)")
    registry = facts.get("registry") or {}
    if not tree.get("build_manifests") and registry.get("state") != "published":
        failed.append("no build manifest and no published package: there is nothing to build or install")
    if facts.get("archived"):
        failed.append("the repository is archived")
    if facts.get("fork"):
        failed.append("the repository is a fork")
    warnings = _warnings(facts, rules)
    if failed:
        return _verdict(NOT_YET, failed, warnings)
    reasons = [
        f"{tree['source_files']} {platform} source files",
        "licence " + ", ".join(sorted({i["kind"] for i in licences if i.get("kind")})),
        "README present",
    ]
    if registry.get("state") == "published":
        reasons.append(
            f"published as {registry['coordinate']} {registry.get('latest')} ({registry['ecosystem']})"
        )
    else:
        reasons.append(f"build manifest {tree['build_manifests'][0]}")
    return _verdict(LAUNCHABLE, reasons, warnings, _score(facts, rules, warnings))


def _warnings(facts: Mapping[str, Any], rules: Mapping[str, Any]) -> list[str]:
    tree = facts.get("tree") or {}
    registry = facts.get("registry") or {}
    config = rules.get("warnings") or {}
    warnings: list[str] = []
    state = registry.get("state")
    if state == "not_found":
        warnings.append(
            f"not published ({registry.get('ecosystem')}: tried {', '.join(registry.get('tried') or [])})"
        )
    elif state != "published":
        warnings.append("publication could not be checked")
    elif registry.get("coordinate_source") == "guess":
        warnings.append(
            f"package {registry.get('coordinate')} was found by name pattern, not declared by a "
            "manifest: confirm it is this library"
        )
    if not facts.get("tags"):
        warnings.append("no tag or release")
    if not tree.get("build_manifests"):
        warnings.append("no build manifest in the repository (it cannot be built from source as published)")
    if not tree.get("example_files"):
        warnings.append("no examples or samples folder")
    if not tree.get("test_files"):
        warnings.append("no tests")
    version = str(tree.get("manifest_version") or "")
    if version and re.search(str(config.get("pre_release_version_pattern") or r"(?!)"), version):
        warnings.append(f"the manifest declares a pre-release version ({version})")
    if tree.get("restrictive_licence_files"):
        warnings.append(
            "other licence files need a person's check: " + ", ".join(tree["restrictive_licence_files"][:5])
        )
    if tree.get("suspect_assets"):
        warnings.append(
            f"{len(tree['suspect_assets'])} font files named after proprietary system fonts "
            f"(for example {tree['suspect_assets'][0]}): licence unchecked"
        )
    if tree.get("commercial_references"):
        warnings.append(
            "example projects reference a commercial package and must be excluded: "
            + ", ".join(tree["commercial_references"][:3])
        )
    if tree.get("uses_lfs"):
        warnings.append("the repository uses Git LFS")
    if tree.get("files", 0) > int(config.get("large_file_count") or 10**9):
        warnings.append(
            f"large repository ({tree['files']} files): ingestion memory and image size unmeasured"
        )
    return warnings


def _score(facts: Mapping[str, Any], rules: Mapping[str, Any], warnings: list[str]) -> int:
    points = rules.get("readiness_points") or {}
    tree = facts.get("tree") or {}
    score = 0
    if (facts.get("registry") or {}).get("state") == "published":
        score += points.get("published", 0)
    if facts.get("tags"):
        score += points.get("tagged", 0)
    if tree.get("example_files"):
        score += points.get("examples", 0)
    if tree.get("test_files"):
        score += points.get("tests", 0)
    if facts.get("aspose_org_listed"):
        score += points.get("aspose_org_listed", 0)
    return int(score + points.get("per_warning", 0) * len(warnings))


def _verdict(
    name: str, reasons: list[str], warnings: list[str] | None = None, score: int | None = None
) -> dict[str, Any]:
    return {"class": name, "reasons": reasons, "warnings": warnings or [], "score": score}
