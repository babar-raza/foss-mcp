"""G3/TC-871 (REQ-G3-010): the probe files under tests/audit/probes agree with the issue files and the ledger.

Checked here, without running any tool: every probe file has the probe shape (``scripts/audit/replay.py``'s own
validator, itself proven against bad entries below); every probe id exists in docs/round2/issues.json or
docs/round3/issues.json and belongs to the ledger row it names; its disposition equals that row's Status in
docs/ROUND2_REVIEW.md; ids and rows are unique across the files; every tool name is one the server describes; and
every ledger row with a non-OPEN disposition either has a probe or is listed with a reason in
``probes/_unprobed.yaml``. Offline: committed files only.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from foss_mcp.mcp.server import TOOL_DESCRIPTIONS
from tests.deploy.test_round2_ledger import REGISTER_ROWS

REPO_ROOT = Path(__file__).resolve().parents[2]
AUDIT_DIR = REPO_ROOT / "scripts" / "audit"
if str(AUDIT_DIR) not in sys.path:
    sys.path.insert(0, str(AUDIT_DIR))

import replay  # noqa: E402

PROBES_DIR = REPO_ROOT / "tests" / "audit" / "probes"
ISSUES = json.loads((REPO_ROOT / "docs" / "round2" / "issues.json").read_text(encoding="utf-8"))
ROUND3 = json.loads((REPO_ROOT / "docs" / "round3" / "issues.json").read_text(encoding="utf-8"))
ROUND3_IDS = frozenset(issue["id"] for pilot in ROUND3["pilots"] for issue in pilot["issues"])

LEDGER = {row["Id"]: row for row in REGISTER_ROWS}
# The register row i is issue i of docs/round2/issues.json; the one row after them (LONGQ-001, a reported
# sentence with no entry in either issue file) is pinned by tests/deploy/test_round2_ledger.py.
ROW_ISSUE = {f"RD2-{position:03d}": issue["id"] for position, issue in enumerate(ISSUES, start=1)}
LEDGER_ONLY = {"RD2-286": "LONGQ-001"}
ROW_ISSUE.update(LEDGER_ONLY)
KNOWN_IDS = frozenset(issue["id"] for issue in ISSUES) | ROUND3_IDS | frozenset(LEDGER_ONLY.values())
# A probe runs against the pilot of its row, except where the row is about another pilot's served answer.
OTHER_PILOT = {
    "SLIDES-JAVA-009": "slides/net"
}  # a slides/java row: slides/net lacked the limitations section

PROBES = replay.load_probes(PROBES_DIR)
UNPROBED: list[dict[str, Any]] = yaml.safe_load(
    (PROBES_DIR / replay.UNPROBED_NAME).read_text(encoding="utf-8")
)


def _ids(probe: replay.Probe) -> str:
    return probe.id


def test_every_committed_probe_file_is_read():
    """The loader reads every ``*.yaml`` but the underscore-named list, and no file contributes nothing."""
    files = {path.name for path in replay.probe_files(PROBES_DIR)}
    committed = {path.name for path in PROBES_DIR.glob("*.y*ml")}
    assert committed - files == {replay.UNPROBED_NAME}
    assert files == {probe.source for probe in PROBES}


@pytest.mark.parametrize("probe", PROBES, ids=_ids)
def test_probe_names_a_real_issue_on_its_own_ledger_row(probe: replay.Probe):
    assert probe.id in KNOWN_IDS, f"{probe.id} is in neither docs/round2/issues.json nor round3"
    assert probe.row in LEDGER, f"{probe.id}: no ledger row {probe.row}"
    assert ROW_ISSUE[probe.row] == probe.id, f"{probe.row} is the row of {ROW_ISSUE[probe.row]}"
    expected_pilot = OTHER_PILOT.get(probe.id, LEDGER[probe.row]["Pilot"])
    assert probe.pilot == expected_pilot, f"{probe.id}: pilot {probe.pilot}, expected {expected_pilot}"


@pytest.mark.parametrize("probe", PROBES, ids=_ids)
def test_probe_disposition_equals_the_ledger_status(probe: replay.Probe):
    status = LEDGER[probe.row]["Status"]
    assert probe.disposition == status, (
        f"{probe.id}: probe says {probe.disposition}, {probe.row} says {status}"
    )


@pytest.mark.parametrize("probe", PROBES, ids=_ids)
def test_probe_calls_a_tool_the_server_describes(probe: replay.Probe):
    assert probe.tool is None or probe.tool in TOOL_DESCRIPTIONS, f"{probe.id}: unknown tool {probe.tool}"


def test_probe_ids_and_rows_are_unique_across_files():
    for attribute in ("id", "row"):
        repeated = [value for value, n in Counter(getattr(p, attribute) for p in PROBES).items() if n > 1]
        assert not repeated, f"probe {attribute} used twice: {repeated}"


def test_unprobed_entries_are_real_rows_with_a_reason_and_no_probe():
    assert isinstance(UNPROBED, list) and UNPROBED
    probed = {probe.row for probe in PROBES}
    for entry in UNPROBED:
        assert set(entry) == {"row", "id", "closed_by", "reason"}, entry
        assert entry["row"] in LEDGER, f"no ledger row {entry['row']}"
        assert ROW_ISSUE[entry["row"]] == entry["id"], f"{entry['row']} is not the row of {entry['id']}"
        assert str(entry["closed_by"]).startswith("TC-"), entry
        assert isinstance(entry["reason"], str) and entry["reason"].strip(), entry
        assert entry["row"] not in probed, f"{entry['row']} has a probe: remove it from the unprobed list"
    repeated = [row for row, n in Counter(entry["row"] for entry in UNPROBED).items() if n > 1]
    assert not repeated, f"listed twice: {repeated}"
    assert replay.unprobed_count(PROBES_DIR) == len(UNPROBED)


def test_every_dispositioned_ledger_row_is_probed_or_listed_with_a_reason():
    covered = {probe.row for probe in PROBES} | {entry["row"] for entry in UNPROBED}
    missing = [
        f"{row_id} ({ROW_ISSUE[row_id]}, {row['Status']})"
        for row_id, row in LEDGER.items()
        if row["Status"] != replay.OPEN and row_id not in covered
    ]
    assert not missing, f"dispositioned rows with no probe and no entry in {replay.UNPROBED_NAME}: {missing}"


# ---------------------------------------------------------------------------
# The validator is not vacuous: each bad shape is refused and named.
# ---------------------------------------------------------------------------

GOOD: dict[str, Any] = {
    "id": "3D-NET-001",
    "row": "RD2-011",
    "pilot": "3d/net",
    "disposition": "FIXED",
    "probe": {"tool": "get_symbol", "args": {"fqn": "A.B"}},
    "expect": {"found": True},
    "evidence": "measured",
}
MANUAL = {
    **{key: value for key, value in GOOD.items() if key != "expect"},
    "probe": {"manual": True, "reason": "needs javap"},
}


@pytest.mark.parametrize("entry", [GOOD, MANUAL, {**GOOD, "probe": {"tool": "x", "args": {}}}])
def test_valid_entries_are_accepted(entry: dict[str, Any]):
    assert replay.validate_entry(entry) == []


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ("text", "must be a mapping"),
        ({**GOOD, "extra": 1}, "unknown key 'extra'"),
        ({**GOOD, "evidence": " "}, "evidence"),
        ({**GOOD, "row": "RD2-1"}, "row must look like"),
        ({**GOOD, "pilot": "3d_net"}, "pilot must look like"),
        ({**GOOD, "disposition": "DONE"}, "disposition"),
        ({**GOOD, "probe": None}, "probe must be a mapping"),
        ({**GOOD, "probe": {"tool": "get_symbol"}}, "probe.args"),
        ({**GOOD, "probe": {"args": {}}}, "probe.tool"),
        ({**GOOD, "probe": {"tool": "t", "args": {}, "note": 1}}, "probe is exactly"),
        ({**GOOD, "expect": {}}, "non-empty mapping"),
        ({**GOOD, "expect": {"contains": ["a"]}}, "unknown expect key"),
        ({**GOOD, "expect": {"found": "yes"}}, "expect.found"),
        ({**GOOD, "expect": {"match_quality": "good"}}, "expect.match_quality"),
        ({**GOOD, "expect": {"result_contains": "a"}}, "expect.result_contains"),
        ({**GOOD, "expect": {"result_contains": []}}, "expect.result_contains"),
        ({**GOOD, "expect": {"result_not_contains": [""]}}, "expect.result_not_contains"),
        ({**GOOD, "expect": {"min_results": True}}, "expect.min_results"),
        ({**GOOD, "expect": {"max_results": -1}}, "expect.max_results"),
        ({**MANUAL, "expect": {"found": True}}, "no expect"),
        ({**MANUAL, "probe": {"manual": True, "reason": ""}}, "non-empty reason"),
        ({**MANUAL, "probe": {"manual": True}}, "exactly {manual: true"),
    ],
)
def test_bad_entries_are_refused_and_named(entry: Any, message: str):
    problems = replay.validate_entry(entry)
    assert any(message in problem for problem in problems), problems


def test_the_loader_refuses_duplicate_ids_bad_files_and_an_empty_directory(tmp_path: Path):
    with pytest.raises(replay.Refused, match="no probe files"):
        replay.load_probes(tmp_path)
    (tmp_path / "a.yaml").write_text(yaml.safe_dump([GOOD]), encoding="utf-8")
    (tmp_path / "_ignored.yaml").write_text("not: a probe file", encoding="utf-8")
    assert [probe.id for probe in replay.load_probes(tmp_path)] == ["3D-NET-001"]
    (tmp_path / "b.yaml").write_text(yaml.safe_dump([GOOD]), encoding="utf-8")
    with pytest.raises(replay.Refused, match="id already used in a.yaml"):
        replay.load_probes(tmp_path)
    (tmp_path / "b.yaml").write_text("key: value\n", encoding="utf-8")
    with pytest.raises(replay.Refused, match="b.yaml: a probe file is a non-empty YAML list"):
        replay.load_probes(tmp_path)
    (tmp_path / "b.yaml").write_text("- [unclosed\n", encoding="utf-8")
    with pytest.raises(replay.Refused, match="b.yaml: unreadable"):
        replay.load_probes(tmp_path)
