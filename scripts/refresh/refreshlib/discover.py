"""One discovery run, the changes since an earlier run, and the report."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from refreshlib import classify, facts, listing
from refreshlib.common import load_config, now_iso, served_index
from refreshlib.net import Git, HttpClient

SNAPSHOT_SCHEMA = 1
WORKERS = 6
# Change kinds a scheduled run may be told to fail on.
CHANGE_KINDS = (
    "incomplete",
    "new_organisation",
    "organisation_removed",
    "new_repository",
    "removed_repository",
    "new_launchable",
    "classification_changed",
    "served_missing",
    "new_commits",
    "new_tags",
    "registry_changed",
)


def run(
    repo: Path,
    http: HttpClient,
    git: Git,
    scratch: Path,
    previous: Mapping[str, Any] | None = None,
    workers: int = WORKERS,
) -> dict[str, Any]:
    """List every committed (and newly found) organisation and classify every repository."""
    organisations_config = load_config(repo, "organisations")
    rules = load_config(repo, "rules")
    display = {str(k): str(v) for k, v in load_config(repo, "onboarding")["family_display"].items()}
    served = served_index(repo)
    previous_repositories = (previous or {}).get("repositories") or {}
    errors: list[str] = []

    found = listing.find_organisations(http, organisations_config)
    errors.extend(found["errors"])
    organisations: dict[str, Any] = {}
    names = {str(o).casefold(): [] for o in organisations_config["organisations"]}
    names.update(found["new"])
    with ThreadPoolExecutor(max_workers=workers) as pool:
        listed = dict(zip(names, pool.map(lambda o: listing.list_organisation(http, o), names), strict=True))

    jobs: list[tuple[str, dict[str, Any]]] = []
    for org, result in sorted(listed.items()):
        committed = org not in found["new"]
        organisations[org] = {
            "committed": committed,
            "found_by": names[org],
            "status": result["status"],
            "source": result["source"],
            "repository_count": len(result["repositories"]),
        }
        if result["status"] != "listed":
            errors.extend(f"{org}: {e}" for e in result["errors"])
        jobs.extend((org, entry) for entry in result["repositories"])

    def inspect(job: tuple[str, dict[str, Any]]) -> dict[str, Any]:
        org, entry = job
        full_name = f"{org}/{entry['name']}"
        match = served.get(full_name.casefold())
        before = previous_repositories.get(full_name)
        record = facts.collect(git, http, org, entry, match, rules, display, scratch, before)
        record["classification"] = classify.classify(record, rules)
        return record

    with ThreadPoolExecutor(max_workers=workers) as pool:
        records = list(pool.map(inspect, jobs))
    repositories = {r["repository"]: r for r in records}
    for record in records:
        errors.extend(f"{record['repository']}: {e}" for e in record["errors"])

    # An organisation that could not be listed keeps what the previous run saw, marked stale.
    for full_name, record in previous_repositories.items():
        org = full_name.split("/", 1)[0].casefold()
        if full_name not in repositories and (organisations.get(org) or {}).get("status") == "failed":
            repositories[full_name] = {**record, "stale": True}

    seen = {name.casefold() for name in repositories}
    missing = [
        item
        for key, item in sorted(served.items())
        if key not in seen and (organisations.get(key.split("/", 1)[0]) or {}).get("status") != "failed"
    ]
    complete = not any(o["status"] == "failed" for o in organisations.values()) and not any(
        r["classification"]["class"] == classify.UNKNOWN for r in repositories.values()
    )
    return {
        "schema": SNAPSHOT_SCHEMA,
        "generated_at": now_iso(),
        "complete": complete and not found["errors"],
        "errors": sorted(set(errors)),
        "organisations": organisations,
        "other_organisations": found["other_candidates"],
        "served_missing": [m["repository"] for m in missing],
        "repositories": dict(sorted(repositories.items(), key=lambda kv: kv[0].casefold())),
    }


def counts(snapshot: Mapping[str, Any]) -> dict[str, int]:
    totals = dict.fromkeys(classify.CLASSES, 0)
    for record in snapshot["repositories"].values():
        totals[record["classification"]["class"]] += 1
    return totals


def launchable(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Launchable repositories, most ready first."""
    found = [
        r for r in snapshot["repositories"].values() if r["classification"]["class"] == classify.LAUNCHABLE
    ]
    return sorted(found, key=lambda r: (-(r["classification"]["score"] or 0), r["repository"].casefold()))


def project(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """The part of a snapshot (or of an already projected baseline) that change detection compares."""
    repositories = {}
    for name, record in (snapshot.get("repositories") or {}).items():
        if "class" in record:
            repositories[name] = dict(record)
            continue
        registry = record.get("registry") or {}
        repositories[name] = {
            "class": record["classification"]["class"],
            "head": record.get("head"),
            "tags": list(record.get("tags") or []),
            "registry_latest": registry.get("latest"),
        }
    organisations = {
        name: (value["status"] if isinstance(value, Mapping) else value)
        for name, value in (snapshot.get("organisations") or {}).items()
    }
    return {
        "organisations": organisations,
        "repositories": repositories,
        "served_missing": list(snapshot.get("served_missing") or []),
    }


def _change(kind: str, subject: str, detail: str) -> dict[str, str]:
    return {"kind": kind, "subject": subject, "detail": detail}


def changes(previous: Mapping[str, Any] | None, current: Mapping[str, Any]) -> list[dict[str, str]]:
    """What differs since *previous*. With no earlier run, only the conditions that are findings on their own
    (an incomplete run, a served repository gone, an organisation not in the committed list) are reported."""
    found: list[dict[str, str]] = []
    if not current.get("complete", True):
        found.append(
            _change(
                "incomplete",
                "run",
                f"{len(current.get('errors') or [])} source errors; "
                "unlisted organisations keep their earlier entries",
            )
        )
    after = project(current)
    for name in after["served_missing"]:
        found.append(_change("served_missing", name, "a served repository is no longer listed upstream"))
    if previous is None:
        for org, value in current["organisations"].items():
            if isinstance(value, Mapping) and not value["committed"]:
                found.append(_change("new_organisation", org, "not in config/discovery/organisations.yaml"))
        return found
    before = project(previous)
    for org, status in after["organisations"].items():
        if org not in before["organisations"]:
            found.append(_change("new_organisation", org, f"first seen ({status})"))
        elif status == "not_found" and before["organisations"][org] != "not_found":
            found.append(_change("organisation_removed", org, "the organisation answers HTTP 404"))
    for name, record in after["repositories"].items():
        old = before["repositories"].get(name)
        if old is None:
            found.append(_change("new_repository", name, record["class"]))
            if record["class"] == classify.LAUNCHABLE:
                found.append(_change("new_launchable", name, "a new repository that is launchable"))
            continue
        if record["class"] != old["class"]:
            found.append(_change("classification_changed", name, f"{old['class']} -> {record['class']}"))
            if record["class"] == classify.LAUNCHABLE:
                found.append(_change("new_launchable", name, f"was {old['class']}"))
        if record["head"] and old.get("head") and record["head"] != old["head"]:
            found.append(_change("new_commits", name, f"{old['head'][:12]} -> {record['head'][:12]}"))
        added = [t for t in record["tags"] if t not in set(old.get("tags") or [])]
        if added:
            found.append(_change("new_tags", name, ", ".join(added[-5:])))
        if record.get("registry_latest") and record.get("registry_latest") != old.get("registry_latest"):
            found.append(
                _change(
                    "registry_changed",
                    name,
                    f"{old.get('registry_latest') or 'unpublished'} -> {record['registry_latest']}",
                )
            )
    for name, old in before["repositories"].items():
        org = name.split("/", 1)[0].casefold()
        if name not in after["repositories"] and after["organisations"].get(org) != "failed":
            found.append(_change("removed_repository", name, f"was {old['class']}"))
    return found


def report(snapshot: Mapping[str, Any], found: list[dict[str, str]], compared_with: str) -> str:
    totals = counts(snapshot)
    organisations = snapshot["organisations"]
    lines = [
        "# Product discovery",
        "",
        f"Run: {snapshot['generated_at']}. Complete: {'yes' if snapshot['complete'] else 'NO'}.",
        f"Organisations: {len(organisations)} "
        f"({sum(1 for o in organisations.values() if not o['committed'])} not in the committed list). "
        f"Repositories: {len(snapshot['repositories'])}.",
        "Classes: " + ", ".join(f"{k} {v}" for k, v in totals.items() if v) + ".",
        "",
        f"## Changes since {compared_with}",
        "",
    ]
    lines += [f"- {c['kind']}: {c['subject']} - {c['detail']}" for c in found] or ["None."]
    lines += ["", "## Launchable, most ready first", ""]
    for record in launchable(snapshot):
        verdict = record["classification"]
        lines.append(
            f"- {record['library']} `{record['repository']}` (score {verdict['score']}): "
            + "; ".join(verdict["reasons"])
        )
        lines += [f"  - warning: {w}" for w in verdict["warnings"]]
    if not launchable(snapshot):
        lines.append("None.")
    for title, name in (
        ("Not yet", classify.NOT_YET),
        ("Unsupported platform", classify.UNSUPPORTED),
        ("Not a product", classify.NOT_A_PRODUCT),
        ("Could not be inspected", classify.UNKNOWN),
    ):
        entries = [r for r in snapshot["repositories"].values() if r["classification"]["class"] == name]
        if entries:
            lines += ["", f"## {title}", ""]
            lines += [f"- `{r['repository']}`: " + "; ".join(r["classification"]["reasons"]) for r in entries]
    served = [r for r in snapshot["repositories"].values() if r["classification"]["class"] == classify.SERVED]
    moved = [
        r
        for r in served
        if r.get("head") and (r["served"] or {}).get("commit") and r["head"] != r["served"]["commit"]
    ]
    lines += [
        "",
        "## Served",
        "",
        f"{len(served)} served repositories; {len(moved)} have commits after the "
        "indexed pin (see check-updates for what they contain).",
    ]
    if snapshot["other_organisations"]:
        lines += [
            "",
            "## Other search hits (name does not match the organisation pattern)",
            "",
            ", ".join(snapshot["other_organisations"]),
        ]
    if snapshot["errors"]:
        lines += ["", "## Source errors", ""] + [f"- {e}" for e in snapshot["errors"][:50]]
    return "\n".join(lines) + "\n"
