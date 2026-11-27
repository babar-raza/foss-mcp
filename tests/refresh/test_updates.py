"""Upstream drift and the security / data-loss heuristic, offline."""

from __future__ import annotations

import json
from pathlib import Path

from refreshlib import updates
from refreshlib.common import clean_text, load_config
from refreshlib.net import ReplayClient, Response

from tests.refresh import support

SIGNALS = updates.Signals(load_config(support.REPO_ROOT, "update_signals"))
REPOSITORY = "aspose-pdf-foss/Aspose-PDF-FOSS-for-Go"


def categories(text: str, source: str = "commit") -> set[tuple[str, str]]:
    return {(s["category"], s["strength"]) for s in SIGNALS.scan(source, "x", text)}


def test_explicit_terms_are_strong_and_related_terms_weak() -> None:
    assert ("security", "strong") in categories(
        "fix: crafted files no longer hang Open (GHSA-rfwg-hxcj-7pp5)"
    )
    assert ("security", "strong") in categories("Fix CVE-2026-12345")
    assert ("security", "strong") in categories("`Signature::Verify()` no longer always returns `true`")
    assert ("data_loss", "strong") in categories("annotation flags were silently lost on save")
    assert ("data_loss", "strong") in categories("**Flatten erased forms.** nothing was baked")
    assert categories("round-trip tests for headers") == {("data_loss", "weak")}
    assert categories("chore: bump version") == set()


def test_a_new_feature_that_uses_a_security_word_is_only_weak() -> None:
    assert categories("feat(security): add permission names") == {("security", "weak")}


def test_a_security_heading_marks_the_list_below_it() -> None:
    found = SIGNALS.scan_lines(
        "changelog",
        "CHANGELOG.md",
        ["### Security", "- Names are now escaped.", "### Added", "- A new reader."],
    )
    assert [(s["category"], s["strength"], s["excerpt"]) for s in found] == [
        ("security", "strong", "- Names are now escaped.")
    ]


def test_upstream_text_is_stored_without_personal_details() -> None:
    text = "Fix data loss, reported by someone@example.org\nCo-authored-by: A Person <a.person@example.org>"
    assert "@" not in clean_text(text) and "Person" not in clean_text(text)
    excerpt = SIGNALS.scan("commit", "x", text)[0]["excerpt"]
    assert "example.org" not in excerpt


def test_the_release_feed_gives_tags_dates_and_plain_notes() -> None:
    entries = updates.parse_feed((support.REPLAY / "atom_pdf_go.xml").read_text(encoding="utf-8"))
    assert [e["tag"] for e in entries] == ["v0.18.0", "v0.15.1", "v0.9.0"]
    assert "two security issues" in entries[0]["notes"] and "<p>" not in entries[0]["notes"]


def upstream_with_history(tmp_path: Path) -> tuple[Path, str]:
    upstream = tmp_path / "upstream"
    repo = upstream / REPOSITORY
    support.make_repo(
        repo, {"CHANGELOG.md": "# Changelog\n", "a.go": "package a\n"}, date="2026-08-01T00:00:00Z"
    )
    support.git(repo, "tag", "v0.9.0")
    pin = support.commit(repo, {"b.go": "package a\n"}, "indexed", date="2026-09-30T00:00:00Z")
    support.commit(
        repo,
        {"CHANGELOG.md": "# Changelog\n\n## 0.18.0\n\n### Security\n\n- Parser depth is limited.\n"},
        "docs: changelog",
        date="2026-11-20T00:00:00Z",
    )
    support.commit(
        repo,
        {"c.go": "package a\n"},
        "fix: Merge no longer drops annotations on save\n\nSigned-off-by: Someone <someone@example.org>",
        date="2026-11-21T00:00:00Z",
    )
    support.git(repo, "tag", "v0.18.0", date="2026-11-21T00:00:00Z")
    return upstream, pin


def library(pin: str) -> dict:
    return {
        "pilot": "pdf_go",
        "repository": REPOSITORY,
        "indexed_commit": pin,
        "sidecar_commit": pin,
        "ecosystem": "go",
        "coordinate": "github.com/aspose-pdf-foss/aspose-pdf-foss-for-go",
        "served_version": "v0.16.0",
        "known_defect_entries": 3,
    }


class Feed(ReplayClient):
    def __init__(self):
        super().__init__(support.REPLAY)

    def request(self, url, method="GET", accept=None):
        if url == f"https://github.com/{REPOSITORY}/releases.atom":
            return Response(200, (support.REPLAY / "atom_pdf_go.xml").read_bytes())
        return super().request(url, method, accept)


def test_a_library_report_counts_commits_tags_releases_versions_and_flags(tmp_path: Path) -> None:
    upstream, pin = upstream_with_history(tmp_path)
    report = updates.library_report(
        support.local_git(upstream), Feed(), library(pin), SIGNALS, tmp_path / "cache"
    )
    assert report["errors"] == []
    assert report["commits_ahead"] == 2 and report["pin_on_default_branch"] is True
    assert report["newer_tags"] == ["v0.18.0"]
    # v0.15.1 is not a tag of this repository and v0.9.0 is inside the pin: only v0.18.0 counts.
    assert [r["tag"] for r in report["newer_releases"]] == ["v0.18.0"]
    assert report["registry"]["newer_than_served"] == ["v0.17.0", "v0.18.0"]
    assert report["registry"]["published_after_pin"] == []  # the recorded proxy answers give no dates
    found = {(s["category"], s["strength"], s["source"]) for s in report["signals"]}
    assert ("security", "strong", "changelog") in found
    assert ("security", "strong", "release") in found
    assert ("data_loss", "strong", "commit") in found
    assert report["priority"] == "security"
    assert "example.org" not in json.dumps(report)

    full = {
        "schema": 1,
        "generated_at": "now",
        "complete": True,
        "limits": list(updates.LIMITS),
        "max_examples": 5,
        "libraries": [report],
    }
    ids = updates.signal_ids(full)
    assert ids and updates.new_signals(ids, full) == []
    assert {c["subject"] for c in updates.new_signals([], full)} == {"pdf_go"}
    assert "| pdf_go | security | 2 |" in updates.markdown(full)


def test_an_unreadable_repository_is_an_error_and_never_current(tmp_path: Path) -> None:
    report = updates.library_report(
        support.local_git(tmp_path),
        ReplayClient(support.REPLAY),
        library("a" * 40),
        SIGNALS,
        tmp_path / "cache",
    )
    assert report["errors"] and report["priority"] != "current"


def test_the_committed_data_of_every_served_library_can_be_read() -> None:
    from refreshlib.common import chart_pilots

    for pilot in chart_pilots(support.REPO_ROOT):
        facts = updates.indexed_facts(support.REPO_ROOT, pilot)
        assert len(facts["indexed_commit"]) == 40, facts["pilot"]
