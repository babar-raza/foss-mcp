"""What changed upstream since each served library's indexed commit.

Commits and tags come from a cached bare blobless clone (no API request), releases from the repository's public
Atom feed, versions from the package registry the committed sidecar names. Commit messages, added changelog lines
and release notes are matched against config/discovery/update_signals.yaml - a heuristic whose limits are printed
in every report. The collection approach follows the drift audit's collector of 2026-11-27.
"""

from __future__ import annotations

import hashlib
import html
import re
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from refreshlib import registry
from refreshlib.common import (
    COMMIT_RE,
    DEMO_MANIFESTS,
    RefreshError,
    chart_pilots,
    clean_text,
    load_config,
    now_iso,
    pilot_key,
    read_json,
    split_repository,
)
from refreshlib.net import Git, HttpClient

WORKERS = 4
PRIORITIES = ("security", "data-loss", "new-release", "commits", "current", "unknown")
LIMITS = (
    "A match means a person should read it, never that a vulnerability or data loss is confirmed.",
    "A fix described without these words is not flagged; false negatives are certain.",
    "Code is not read: a security change with a neutral message is invisible.",
    "Unreleased fixes are only visible through commit messages and added changelog lines.",
    "Weak matches are common words and are often ordinary changes.",
)
_ENTRY_RE = re.compile(r"<entry>.*?</entry>", re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_HEADING_RE = re.compile(r"^#{1,6}\s")


class Signals:
    """The compiled heuristic."""

    def __init__(self, config: Mapping[str, Any]):
        self.changelog = re.compile(config["changelog_file_pattern"])
        self.max_lines = int(config["max_changelog_lines"])
        self.max_examples = int(config["max_examples_per_library"])
        self.categories = {
            name: {
                level: [re.compile(p) for p in levels.get(level) or []]
                for level in ("strong", "weak", "downgrade")
            }
            for name, levels in config["categories"].items()
        }

    def match(self, category: str, text: str) -> tuple[str, str] | None:
        """``(strength, matching line)`` of *text* for *category*, strong first. A strong match in a text
        that a ``downgrade`` pattern also matches (a new-feature commit) counts as weak."""
        for strength in ("strong", "weak"):
            for pattern in self.categories[category][strength]:
                found = pattern.search(text)
                if found:
                    start = text.rfind("\n", 0, found.start()) + 1
                    end = text.find("\n", found.end())
                    if strength == "strong" and any(
                        p.search(text) for p in self.categories[category]["downgrade"]
                    ):
                        strength = "weak"
                    return strength, text[start : end if end >= 0 else len(text)]
        return None

    def scan(self, source: str, ref: str, text: str) -> list[dict[str, str]]:
        found = []
        for category in self.categories:
            hit = self.match(category, text)
            if hit:
                found.append(
                    {
                        "category": category,
                        "strength": hit[0],
                        "source": source,
                        "ref": ref,
                        "excerpt": clean_text(hit[1]),
                    }
                )
        return found

    def scan_lines(self, source: str, ref: str, added: Iterable[str]) -> list[dict[str, str]]:
        """Changelog or release-note lines one by one; a heading that matches (``### Security``) marks the
        list lines below it, until the next heading."""
        found: list[dict[str, str]] = []
        section: dict[str, str] = {}
        for number, line in enumerate(added):
            if number >= self.max_lines:
                break
            if _HEADING_RE.match(line):
                section = {
                    c: "strong" for c in self.categories if (self.match(c, line) or ("", ""))[0] == "strong"
                }
                continue
            if not line.strip():
                continue
            hits = {h["category"]: h for h in self.scan(source, ref, line)}
            for category, strength in section.items():
                if (
                    line.lstrip().startswith(("-", "*"))
                    and (hits.get(category) or {}).get("strength") != "strong"
                ):
                    hits[category] = {
                        "category": category,
                        "strength": strength,
                        "source": source,
                        "ref": ref,
                        "excerpt": clean_text(line),
                    }
            found.extend(hits.values())
        return found


def parse_feed(text: str) -> list[dict[str, str]]:
    """The entries of a releases Atom feed: tag, updated and plain-text notes. Author fields are never read."""
    entries = []
    for entry in _ENTRY_RE.findall(text):

        def field(pattern: str, body: str = entry) -> str:
            match = re.search(pattern, body, re.DOTALL)
            return match.group(1) if match else ""

        link = field(r'<link[^>]*href="([^"]+)"')
        content = html.unescape(field(r"<content[^>]*>(.*?)</content>"))
        content = re.sub(r"(?i)</(?:p|li|h[1-6]|ul|div|pre)>|<br\s*/?>", "\n", content)
        entries.append(
            {
                "tag": clean_text(
                    link.rsplit("/tag/", 1)[-1] if "/tag/" in link else field(r"<title>(.*?)</title>"), 80
                ),
                "updated": field(r"<updated>(.*?)</updated>"),
                "notes": html.unescape(_TAG_RE.sub("", content))[:60000],
            }
        )
    return entries


def _instant(value: str) -> float:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (ValueError, AttributeError):
        return 0.0


def indexed_facts(repo: Path, pilot: Mapping[str, Any]) -> dict[str, Any]:
    """What the committed data says about one served library: pin, registry coordinate, served version."""
    key = pilot_key(pilot)
    root = Path(repo) / DEMO_MANIFESTS
    package = read_json(root / f"package_registry_{key}.json") or {}
    reference = read_json(root / f"product_reference_{key}.json") or {}
    defects = Path(repo) / "config" / "known_defects" / f"{pilot['family']}__{pilot['platform']}.yaml"
    entries = (
        len(re.findall(r"(?m)^\s*-\s+id:", defects.read_text(encoding="utf-8"))) if defects.is_file() else 0
    )
    library = pilot.get("library") or {}
    return {
        "pilot": key,
        "repository": library.get("repository"),
        "indexed_commit": library.get("commit"),
        "sidecar_commit": reference.get("source_ref"),
        "ecosystem": package.get("ecosystem"),
        "coordinate": package.get("coordinate"),
        "served_version": package.get("served_version") or reference.get("install_served_version"),
        "known_defect_entries": entries,
    }


def library_report(
    git: Git, http: HttpClient, facts: Mapping[str, Any], signals: Signals, cache: Path
) -> dict[str, Any]:
    report: dict[str, Any] = {
        **facts,
        "head": None,
        "indexed_date": None,
        "commits_ahead": None,
        "pin_on_default_branch": None,
        "files_changed": None,
        "newer_tags": [],
        "newer_releases": [],
        "registry": None,
        "signals": [],
        "errors": [],
    }
    signal_list: list[dict[str, str]] = []
    pin = str(facts.get("indexed_commit") or "")
    try:
        owner, name = split_repository(facts["repository"])
        if not COMMIT_RE.fullmatch(pin):
            raise RefreshError("the chart pin is not a full commit id")
        remote = git.ls_remote(facts["repository"])
        report["head"] = head = remote["head"]
        clone = git.history(facts["repository"], Path(cache) / f"{owner}__{name}.git")
        if git.run(["cat-file", "-e", f"{pin}^{{commit}}"], clone, check=False).returncode != 0:
            git.run(["fetch", "--quiet", "--filter=blob:none", git.url_for(facts["repository"]), pin], clone)
        pin_date = git.text(["show", "-s", "--format=%cI", pin], clone)
        report["indexed_date"] = pin_date
        report["pin_on_default_branch"] = (
            git.run(["merge-base", "--is-ancestor", pin, head], clone, check=False).returncode == 0
        )
        log = git.text(["log", "--format=%H%x1f%cI%x1f%B%x1e", f"{pin}..{head}"], clone)
        commits = [c.strip().split("\x1f", 2) for c in log.split("\x1e") if c.strip()]
        report["commits_ahead"] = len(commits)
        for commit, _date, message in commits:
            signal_list.extend(signals.scan("commit", commit[:12], message))
        changed = [
            p for p in git.text(["diff", "--no-renames", "--name-only", pin, head], clone).split("\n") if p
        ]
        report["files_changed"] = len(changed)
        for path in [p for p in changed if signals.changelog.search(p)][:4]:
            diff = git.text(["diff", "--no-renames", "--unified=0", pin, head, "--", path], clone)
            added = [
                line[1:] for line in diff.split("\n") if line.startswith("+") and not line.startswith("+++")
            ]
            signal_list.extend(signals.scan_lines("changelog", path, added))
        tags = git.text(
            [
                "for-each-ref",
                f"--no-merged={pin}",
                "--sort=creatordate",
                "--format=%(refname:short)%09%(creatordate:iso-strict)",
                "refs/tags",
            ],
            clone,
        )
        report["newer_tags"] = [
            line.split("\t")[0]
            for line in tags.split("\n")
            if line and _instant(line.split("\t")[-1]) > _instant(pin_date)
        ]
    except RefreshError as error:
        report["errors"].append(clean_text(str(error), 300))
    if report["head"]:
        feed = http.get(f"https://github.com/{facts['repository']}/releases.atom")
        if feed.ok:
            # A release counts when its tag is newer than the pin: a release page edited later is not new code.
            newer = [e for e in parse_feed(feed.text) if e["tag"] in set(report["newer_tags"])]
            report["newer_releases"] = [{"tag": e["tag"], "updated": e["updated"]} for e in newer]
            for entry in newer:
                signal_list.extend(signals.scan_lines("release", entry["tag"], entry["notes"].split("\n")))
        else:
            report["errors"].append(f"release feed: HTTP {feed.status}")
    if facts.get("ecosystem") and facts.get("coordinate"):
        found = registry.lookup(http, facts["ecosystem"], facts["coordinate"])
        served = facts.get("served_version")
        newer = sorted(
            (
                v
                for v in found["versions"]
                if served
                and not registry.is_prerelease(v)
                and registry.version_key(v) > registry.version_key(served)
            ),
            key=registry.version_key,
        )
        # Published after the indexed commit was made (only the versions whose date the registry gives).
        after = sorted(
            (
                v
                for v, when in found["versions"].items()
                if when and report["indexed_date"] and _instant(when) > _instant(report["indexed_date"])
            ),
            key=registry.version_key,
        )
        report["registry"] = {
            "state": found["state"],
            "latest": found["latest"],
            "latest_date": found["latest_date"],
            "newer_than_served": newer,
            "published_after_pin": after,
        }
        if found["state"] == "unknown":
            report["errors"].append("package registry did not answer")
    report["signals"] = _unique(facts["pilot"], signal_list)
    report["priority"] = priority(report)
    return report


def _unique(pilot: str, found: list[dict[str, str]]) -> list[dict[str, str]]:
    """One signal per category and excerpt, strong first, each with a stable id."""
    ordered = sorted(found, key=lambda s: (s["strength"] != "strong", s["category"] != "security"))
    seen: set[tuple[str, str]] = set()
    unique = []
    for signal in ordered:
        key = (signal["category"], re.sub(r"\W+", "", signal["excerpt"].casefold())[:120])
        if key in seen:
            continue
        seen.add(key)
        digest = hashlib.sha256("|".join((pilot, *key)).encode("utf-8")).hexdigest()[:12]
        unique.append({"id": f"{pilot}:{digest}", **signal})
    return unique


def priority(report: Mapping[str, Any]) -> str:
    strong = {s["category"] for s in report["signals"] if s["strength"] == "strong"}
    if "security" in strong:
        return "security"
    if "data_loss" in strong:
        return "data-loss"
    if (
        report["newer_tags"]
        or report["newer_releases"]
        or (report.get("registry") or {}).get("newer_than_served")
    ):
        return "new-release"
    if report["commits_ahead"]:
        return "commits"
    return "current" if report["commits_ahead"] == 0 else "unknown"


def run(
    repo: Path,
    http: HttpClient,
    git: Git,
    cache: Path,
    only: Iterable[str] | None = None,
    workers: int = WORKERS,
) -> dict[str, Any]:
    signals = Signals(load_config(repo, "update_signals"))
    pilots = chart_pilots(repo)
    if only:
        wanted = set(only)
        unknown = wanted - {pilot_key(p) for p in pilots}
        if unknown:
            raise RefreshError(f"not a served library: {', '.join(sorted(unknown))}")
        pilots = [p for p in pilots if pilot_key(p) in wanted]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        reports = list(
            pool.map(lambda p: library_report(git, http, indexed_facts(repo, p), signals, cache), pilots)
        )
    reports.sort(key=lambda r: (PRIORITIES.index(r["priority"]), r["pilot"]))
    return {
        "schema": 1,
        "generated_at": now_iso(),
        "complete": not any(r["errors"] for r in reports),
        "limits": list(LIMITS),
        "max_examples": signals.max_examples,
        "libraries": reports,
    }


def new_signals(previous_ids: Iterable[str], current: Mapping[str, Any]) -> list[dict[str, str]]:
    """Strong signals that an earlier run (or the baseline) did not have."""
    known = set(previous_ids)
    return [
        {
            "kind": f"new_{s['category']}_signal",
            "subject": r["pilot"],
            "detail": f"{s['source']} {s['ref']}: {s['excerpt']}",
            "id": s["id"],
        }
        for r in current["libraries"]
        for s in r["signals"]
        if s["strength"] == "strong" and s["id"] not in known
    ]


def signal_ids(report: Mapping[str, Any]) -> list[str]:
    return sorted(s["id"] for r in report["libraries"] for s in r["signals"] if s["strength"] == "strong")


def markdown(report: Mapping[str, Any]) -> str:
    lines = [
        "# Upstream changes of the served libraries",
        "",
        f"Run: {report['generated_at']}. Complete: {'yes' if report['complete'] else 'NO'}.",
        "",
        "Heuristic limits:",
        *[f"- {limit}" for limit in report["limits"]],
        "",
        "| library | priority | commits since pin | newer tags | served -> registry | "
        "registry versions dated after the pin | security strong/weak | data loss strong/weak |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for item in report["libraries"]:
        tally = {
            (c, s): sum(1 for x in item["signals"] if x["category"] == c and x["strength"] == s)
            for c in ("security", "data_loss")
            for s in ("strong", "weak")
        }
        found = item.get("registry") or {}
        version = f"{item.get('served_version') or '-'} -> {found.get('latest') or '-'}" if found else "-"
        ahead = "?" if item["commits_ahead"] is None else item["commits_ahead"]
        dated = ", ".join((found.get("published_after_pin") or [])[-3:]) or "-"
        lines.append(
            f"| {item['pilot']} | {item['priority']} | {ahead} | {len(item['newer_tags'])} | {version} | {dated} | "
            f"{tally['security', 'strong']}/{tally['security', 'weak']} | "
            f"{tally['data_loss', 'strong']}/{tally['data_loss', 'weak']} |"
        )
    for item in report["libraries"]:
        strong = [s for s in item["signals"] if s["strength"] == "strong"]
        notes = list(item["errors"])
        if item["pin_on_default_branch"] is False:
            notes.append("the indexed commit is not on the default branch")
        if item.get("sidecar_commit") and item["sidecar_commit"] != item["indexed_commit"]:
            notes.append("the product-reference sidecar names another commit than the chart")
        if not strong and not notes:
            continue
        lines += ["", f"## {item['pilot']} ({item['repository']})", ""]
        lines += [f"- note: {n}" for n in notes]
        if item["known_defect_entries"] and strong:
            lines.append(
                f"- {item['known_defect_entries']} disclosed defects must be re-verified on any re-pin"
            )
        for signal in strong[: report["max_examples"]]:
            lines.append(f"- {signal['category']} [{signal['source']} {signal['ref']}]: {signal['excerpt']}")
        if len(strong) > report["max_examples"]:
            lines.append(f"- ... {len(strong) - report['max_examples']} more strong matches (see the JSON)")
    return "\n".join(lines) + "\n"
