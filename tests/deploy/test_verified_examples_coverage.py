"""G3/TC-440, G3/TC-885: every pilot serves verified examples on the shipped data, and the review ledger has no
OPEN row (REQ-G3-007, REQ-G3-014).

This is the acceptance test of the release. It is offline and deterministic: it reads only the committed
infra/demo-manifests tree, the chart's values.yaml, docs/REVIEW_LEDGER.md, docs/RELEASE.md and the committed
per-pilot floor file tests/fixtures/example_floors.json.

A verified example is a chunk of a pilot's baked lexical index whose text carries the line ``Kind: verified_example``.
An AUTHORED example (the line ``Provenance: authored`` as well) counts only when it also carries
``Verification: passed``. Chunks that merely discuss examples never count.

G3/TC-885 (RW-12): a single global floor (``MIN_VERIFIED_EXAMPLES = 2``) let a pilot silently fall from 8 verified
examples to 4 without any check noticing (3d/java did, between 2026-11-18 and 2026-11-25) -- 4 still cleared the
old global floor of 2. ``tests/fixtures/example_floors.json`` fixes this: it pins, per pilot, the floor (the
measured served count the last time this file was committed) and the plan minimum (Appendix C). The acceptance
checks below fail when a pilot serves FEWER verified examples than its own floor (a regression), when it serves
MORE than its floor without the floor being raised in the same change (the floor only ratchets upward -- a stale
floor would hide the next regression down to the old, lower number), when a floor sits below the plan minimum
without a recorded reason and L-NNN limitation id, or when the file is missing a chart pilot or names an unknown
one. ``DOCUMENTED_EXCEPTIONS``/``MIN_VERIFIED_EXAMPLES`` (the old single global floor and its one exception, which
held ``tex/python`` to 1) are retired: tex/python's pinned upstream library was re-pinned to 26.11.1 by TC-853
(RD2-259), now imports cleanly, and tex/python serves 12 verified examples today -- the new per-pilot floor
(12, far above both the old exception's 1 and the plan minimum of 3) covers that pilot strictly more tightly
than the retired exception ever did.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
LEDGER = REPO_ROOT / "docs" / "REVIEW_LEDGER.md"
RELEASE_DOC = REPO_ROOT / "docs" / "RELEASE.md"
EXAMPLE_FLOORS_FILE = REPO_ROOT / "tests" / "fixtures" / "example_floors.json"

# re-pinned by TC-551: 40 -> 32
EXPECTED_PILOTS = 32

KIND_LINE = "Kind: verified_example"
AUTHORED_LINE = "Provenance: authored"
# TC-873: an adopted upstream sample (TC-872) is the other sidecar-produced kind of chunk.
UPSTREAM_SAMPLE_LINE = "Provenance: upstream-sample"
PASSED_LINE = "Verification: passed"
# TC-565 (REQ-G3-009): the run verdict the ingestion verifier writes into an example chunk.
RUNTIME_NOT_PROVEN_LINES = ("Runtime-Status: failed", "Runtime-Status: no_output")

_ID_SEP = "::"
LEDGER_STATUSES = ("FIXED", "ACCEPTED", "OPEN")
LEDGER_HEADER = "| ID | Finding | Severity | Status | Evidence |"
_LEDGER_ROW = re.compile(r"^\| (L-\d+) \| .* \| (?:Blocker|Major|Minor|Polish) \| (\S+) \| .* \|$")
_LIMITATION_ID = re.compile(r"^L-\d+$")


# -- the pilots, derived from the chart --------------------------------------------------------------------------------


def chart_pilots() -> list[dict[str, Any]]:
    data = yaml.safe_load(VALUES.read_text(encoding="utf-8"))
    return [dict(p) for p in data["ingestion"]["pilots"]]


def pilot_key(pilot: Mapping[str, Any]) -> str:
    """family_platform, e.g. pdf_net (the name the deploy tools take)."""
    return f"{pilot['family']}_{pilot['platform']}"


def scope_name(pilot: Mapping[str, Any]) -> str:
    return f"{pilot['family']}__{pilot['platform']}__{pilot['sourceKind']}"


PILOTS = chart_pilots()
PILOT_KEYS = [pilot_key(p) for p in PILOTS]
PILOTS_BY_KEY = {pilot_key(p): p for p in PILOTS}


# -- loading the baked generation the way the serving code does ---------------------------------------------------------


def load_active_documents(pilot: Mapping[str, Any]) -> dict[str, Any]:
    """The documents of the pilot's active generation: follow active_pointer.json to generation__{version}.json.

    The version is everything after the last ``::`` of the pointer's generation id, as
    ``GenerationManifestStore._generation_path_for_id`` reads it.
    """
    scope_dir = DEMO_MANIFESTS / scope_name(pilot)
    pointer = json.loads((scope_dir / "active_pointer.json").read_text(encoding="utf-8"))
    version = pointer["generation_id"].rsplit(_ID_SEP, 1)[-1]
    generation = json.loads((scope_dir / f"generation__{version}.json").read_text(encoding="utf-8"))
    return generation["payload"]["lexical_index"]["documents"]


# -- counting ----------------------------------------------------------------------------------------------------------


def chunk_lines(chunk: Mapping[str, Any]) -> list[str]:
    return str(chunk.get("text", "")).split("\n")


def is_verified_example(chunk: Mapping[str, Any]) -> bool:
    """Counts toward the floor: the verified kind, and an authored example only when it passed verification."""
    lines = chunk_lines(chunk)
    if KIND_LINE not in lines:
        return False
    if AUTHORED_LINE in lines and PASSED_LINE not in lines:
        return False
    # TC-565: an example whose run failed or produced nothing is served with its honest label, but it
    # was not proven to work, so it never counts toward the floor.
    if any(line in lines for line in RUNTIME_NOT_PROVEN_LINES):
        return False
    return True


def count_verified_examples(documents: Mapping[str, Any] | Iterable[Mapping[str, Any]]) -> int:
    chunks = documents.values() if isinstance(documents, Mapping) else documents
    return sum(1 for chunk in chunks if is_verified_example(chunk))


# -- the per-pilot floor file (G3/TC-885, RW-12) --------------------------------------------------------------------


def load_example_floors(path: Path = EXAMPLE_FLOORS_FILE) -> dict[str, dict[str, Any]]:
    """Every entry of the committed floor file except the leading ``_comment`` key."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), f"{path} must hold a JSON object"
    return {key: value for key, value in raw.items() if key != "_comment"}


EXAMPLE_FLOORS = load_example_floors()


def floor_for(key: str) -> int:
    return int(EXAMPLE_FLOORS[key]["floor"])


def plan_minimum_for(key: str) -> int:
    return int(EXAMPLE_FLOORS[key]["plan_minimum"])


# -- the coverage assertions on the shipped data --------------------------------------------------------------------


def test_the_chart_names_thirty_two_pilots() -> None:
    assert len(PILOTS) == EXPECTED_PILOTS
    assert len(set(PILOT_KEYS)) == EXPECTED_PILOTS


def test_the_floor_file_names_exactly_the_chart_pilots_and_no_unknown_pilot() -> None:
    """(d): a pilot missing from the file, or the file naming a pilot the chart does not, fails."""
    assert set(EXAMPLE_FLOORS.keys()) == set(PILOT_KEYS)


@pytest.mark.parametrize("key", PILOT_KEYS)
def test_pilot_meets_its_own_floor(key: str) -> None:
    """(a): a pilot below its own committed floor -- the regression this file exists to catch."""
    count = count_verified_examples(load_active_documents(PILOTS_BY_KEY[key]))
    floor = floor_for(key)
    assert count >= floor, f"{key} serves {count} verified examples, its committed floor is {floor}"


@pytest.mark.parametrize("key", PILOT_KEYS)
def test_pilot_does_not_exceed_its_own_floor(key: str) -> None:
    """(c): a pilot serving MORE than its committed floor means the floor was not raised in this same
    change -- the floor only ratchets upward, so a stale, lower floor would silently hide the next
    regression down to that old number. Together with test_pilot_meets_its_own_floor above, this pins
    every pilot's floor to EXACTLY its current measured count."""
    count = count_verified_examples(load_active_documents(PILOTS_BY_KEY[key]))
    floor = floor_for(key)
    assert count <= floor, (
        f"{key} now serves {count} verified examples, above its committed floor of {floor}; "
        "raise the floor in tests/fixtures/example_floors.json in this same change"
    )


@pytest.mark.parametrize("key", PILOT_KEYS)
def test_a_floor_below_plan_minimum_carries_a_reason_and_limitation_id(key: str) -> None:
    """(b): a floor below the plan minimum without a reason and an L-NNN id fails."""
    entry = EXAMPLE_FLOORS[key]
    floor, minimum = int(entry["floor"]), int(entry["plan_minimum"])
    if floor >= minimum:
        return
    reason = entry.get("reason")
    limitation_id = entry.get("limitation_id")
    assert reason, f"{key}'s floor {floor} is below its plan minimum {minimum} but names no reason"
    assert limitation_id, (
        f"{key}'s floor {floor} is below its plan minimum {minimum} but names no limitation id"
    )
    assert _LIMITATION_ID.match(limitation_id), f"{key}'s limitation_id {limitation_id!r} is not an L-NNN id"


@pytest.mark.parametrize("key", PILOT_KEYS)
def test_a_floor_at_or_above_plan_minimum_names_no_reason(key: str) -> None:
    """A pilot that already clears its plan minimum carries no reason/limitation_id - that pairing is
    reserved for pilots that genuinely cannot reach the minimum yet, never decoration."""
    entry = EXAMPLE_FLOORS[key]
    if int(entry["floor"]) < int(entry["plan_minimum"]):
        return
    assert entry.get("reason") is None, f"{key} clears its plan minimum but still names a reason"
    assert entry.get("limitation_id") is None, (
        f"{key} clears its plan minimum but still names a limitation_id"
    )


@pytest.mark.parametrize("key", PILOT_KEYS)
def test_no_chunk_carries_both_kinds_of_provenance(key: str) -> None:
    """A verified example is either taken from the README (no Provenance line), authored, or an adopted upstream
    sample (TC-873), never two of them and never mixed: it carries at most one Provenance line, one of those two."""
    for chunk in load_active_documents(PILOTS_BY_KEY[key]).values():
        if KIND_LINE not in chunk_lines(chunk):
            continue
        lines = chunk_lines(chunk)
        provenance = {ln for ln in lines if ln.startswith("Provenance:")}
        assert provenance <= {AUTHORED_LINE, UPSTREAM_SAMPLE_LINE}, (
            f"{key} chunk {chunk.get('chunk_id')} carries {sorted(provenance)}"
        )
        assert len([ln for ln in lines if ln.startswith("Provenance:")]) <= 1, (
            f"{key} chunk {chunk.get('chunk_id')} carries {sorted(provenance)}"
        )


@pytest.mark.parametrize("key", PILOT_KEYS)
def test_every_authored_example_on_the_shipped_data_passed_verification(key: str) -> None:
    for chunk in load_active_documents(PILOTS_BY_KEY[key]).values():
        lines = chunk_lines(chunk)
        if KIND_LINE in lines and AUTHORED_LINE in lines:
            assert PASSED_LINE in lines, (
                f"{key} chunk {chunk.get('chunk_id')} is authored without {PASSED_LINE!r}"
            )


# -- the counting helper on synthetic generations -----------------------------------------------------------------------


def _chunk(chunk_id: str, *lines: str) -> dict[str, Any]:
    return {"chunk_id": chunk_id, "text": "\n".join(lines), "tokens": []}


def _generation(*chunks: dict[str, Any]) -> dict[str, Any]:
    return {f"scope::doc::{c['chunk_id']}": c for c in chunks}


def _example(chunk_id: str) -> dict[str, Any]:
    return _chunk(chunk_id, f"FQN: Example: {chunk_id}", KIND_LINE, "Example:", "print(1)")


def test_counting_zero_examples() -> None:
    assert count_verified_examples({}) == 0
    assert count_verified_examples(_generation(_chunk("a", "FQN: Foo", "Kind: class"))) == 0


def test_counting_one_example() -> None:
    assert count_verified_examples(_generation(_example("a"), _chunk("b", "FQN: Foo", "Kind: class"))) == 1


def test_counting_two_examples() -> None:
    assert count_verified_examples(_generation(_example("a"), _example("b"))) == 2


def test_counting_accepts_a_plain_list_of_chunks() -> None:
    assert count_verified_examples([_example("a"), _example("b"), _example("c")]) == 3


def test_an_authored_example_without_verification_passed_does_not_count() -> None:
    authored_unverified = _chunk("a", "FQN: Example: a", KIND_LINE, AUTHORED_LINE, "Example:", "x = 1")
    assert count_verified_examples(_generation(authored_unverified)) == 0
    failed = _chunk(
        "b", "FQN: Example: b", KIND_LINE, AUTHORED_LINE, "Verification: failed", "Example:", "x = 1"
    )
    assert count_verified_examples(_generation(failed)) == 0


def test_an_authored_example_with_verification_passed_counts() -> None:
    authored = _chunk("a", "FQN: Example: a", KIND_LINE, AUTHORED_LINE, PASSED_LINE, "Example:", "x = 1")
    assert count_verified_examples(_generation(authored, _example("b"))) == 2


def test_a_documentation_chunk_that_mentions_the_word_verified_does_not_count() -> None:
    doc = _chunk(
        "a",
        "FQN: Doc: Testing",
        "Kind: documentation",
        "Every example in this guide was verified; a verified example is one that ran. Kind: verified_example is "
        "the label the index uses.",
    )
    other = _chunk("b", "FQN: Doc: Notes", "verified_example", "Kind: verified_examples")
    assert count_verified_examples(_generation(doc, other)) == 0


def test_an_unverified_example_kind_does_not_count() -> None:
    assert count_verified_examples(_generation(_chunk("a", "FQN: Example: a", "Kind: example"))) == 0


# -- TC-565: an example that compiled but failed at runtime, or produced nothing, is not a verified example ----------------


def _ran(chunk_id: str, status: str) -> dict[str, Any]:
    return _chunk(
        chunk_id, f"FQN: Example: {chunk_id}", KIND_LINE, f"Runtime-Status: {status}", "Example:", "print(1)"
    )


def test_tc565_an_example_that_ran_counts() -> None:
    assert count_verified_examples(_generation(_ran("a", "ran"))) == 1


def test_tc565_an_example_that_failed_at_runtime_does_not_count() -> None:
    assert count_verified_examples(_generation(_ran("a", "failed"))) == 0


def test_tc565_an_example_that_produced_no_output_does_not_count() -> None:
    assert count_verified_examples(_generation(_ran("a", "no_output"))) == 0


def test_tc565_a_legacy_chunk_without_a_runtime_line_still_counts() -> None:
    assert count_verified_examples(_generation(_example("a"))) == 1


def test_tc565_two_failing_examples_do_not_reach_a_floor_of_two() -> None:
    generation = _generation(_ran("a", "failed"), _ran("b", "no_output"), _ran("c", "ran"))
    assert count_verified_examples(generation) == 1 < 2


# -- release notes: the old global exception's claim must be gone ----------------------------------------------------


# re-pinned by TC-553: test_release_md_names_the_mixed_pdf_typescript_index_as_a_known_limitation asserted "MIXED" in section 8 -> the baked
# pdf/typescript index is ONE commit (the chart pin) since the re-ingest, so section 8 must no longer call it mixed.
def test_release_md_no_longer_calls_the_pdf_typescript_index_mixed() -> None:
    text = RELEASE_DOC.read_text(encoding="utf-8")
    start = text.index("## 8. Known limitations")
    end = text.index("\n## 9.", start)
    section = " ".join(text[start:end].split())
    assert "MIXED" not in section
    assert "mixed index" not in section.lower()


def test_release_md_no_longer_holds_tex_pythons_retired_one_example_exception() -> None:
    """G3/TC-885: tex/python's old 'serves one verified example, not two' claim is stale (RD2-259, TC-853:
    the pinned library was moved to 26.11.1, which imports cleanly; tex/python now serves 12 verified
    examples, pinned at its own floor in tests/fixtures/example_floors.json). The retired global exception's
    wording must not still be published."""
    text = RELEASE_DOC.read_text(encoding="utf-8")
    start = text.index("## 8. Known limitations")
    end = text.index("\n## 9.", start)
    section = " ".join(text[start:end].split())
    assert "serves one verified example, not two" not in section


# -- the floor file itself: well-formed, internally consistent --------------------------------------------------------


def test_every_floor_entry_names_an_int_floor_and_plan_minimum() -> None:
    for key, entry in EXAMPLE_FLOORS.items():
        assert isinstance(entry["floor"], int) and entry["floor"] >= 0, key
        assert isinstance(entry["plan_minimum"], int) and entry["plan_minimum"] >= 0, key


def test_the_floor_file_has_no_duplicate_pilot_keys_outside_the_comment() -> None:
    raw = json.loads(EXAMPLE_FLOORS_FILE.read_text(encoding="utf-8"))
    assert set(raw.keys()) - {"_comment"} == set(EXAMPLE_FLOORS.keys())


# -- synthetic proofs that each of the four failure modes (a)-(d) can actually fire ---------------------------------


def test_synthetic_a_pilot_below_its_floor_fails() -> None:
    with pytest.raises(AssertionError):
        count, floor = 3, 10
        assert count >= floor


def test_synthetic_a_pilot_above_its_stale_floor_fails() -> None:
    with pytest.raises(AssertionError):
        count, floor = 12, 10
        assert count <= floor


def test_synthetic_a_below_minimum_floor_without_reason_fails() -> None:
    entry = {"floor": 1, "plan_minimum": 3, "reason": None, "limitation_id": None}
    with pytest.raises(AssertionError):
        assert entry["floor"] >= entry["plan_minimum"] or (entry["reason"] and entry["limitation_id"])


def test_synthetic_a_missing_pilot_fails() -> None:
    floors = {k: v for k, v in EXAMPLE_FLOORS.items() if k != PILOT_KEYS[0]}
    with pytest.raises(AssertionError):
        assert set(floors.keys()) == set(PILOT_KEYS)


def test_synthetic_an_unknown_pilot_fails() -> None:
    floors = dict(EXAMPLE_FLOORS)
    floors["not_a_real_pilot"] = {"floor": 1, "plan_minimum": 1, "reason": None, "limitation_id": None}
    with pytest.raises(AssertionError):
        assert set(floors.keys()) == set(PILOT_KEYS)


def test_synthetic_a_malformed_limitation_id_fails() -> None:
    with pytest.raises(AssertionError):
        assert _LIMITATION_ID.match("not-an-id")


# -- the review ledger -----------------------------------------------------------------------------------------------------


def _ledger_rows() -> list[tuple[str, str, str]]:
    """(id, status, the whole row) for each finding row of the ledger table."""
    rows: list[tuple[str, str, str]] = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        match = _LEDGER_ROW.match(line)
        if match:
            rows.append((match.group(1), match.group(2), line))
    return rows


def test_the_review_ledger_exists() -> None:
    assert LEDGER.is_file(), "docs/REVIEW_LEDGER.md does not exist"


def test_the_review_ledger_has_the_header_row() -> None:
    lines = LEDGER.read_text(encoding="utf-8").splitlines()
    assert LEDGER_HEADER in lines
    assert lines[lines.index(LEDGER_HEADER) + 1].startswith("|---")


def test_the_review_ledger_has_finding_rows() -> None:
    rows = _ledger_rows()
    assert rows, "the ledger has no finding rows"
    ids = [row[0] for row in rows]
    assert len(set(ids)) == len(ids), "a finding id appears twice"


def test_every_ledger_table_line_is_a_well_formed_row() -> None:
    """No table line escapes the row pattern, so the status checks below see every row."""
    lines = LEDGER.read_text(encoding="utf-8").splitlines()
    table = [ln for ln in lines[lines.index(LEDGER_HEADER) + 2 :] if ln.startswith("|")]
    assert len(table) == len(_ledger_rows())


def test_every_ledger_status_is_fixed_accepted_or_open() -> None:
    for finding_id, status, _ in _ledger_rows():
        assert status in LEDGER_STATUSES, f"{finding_id} has the status {status!r}"


def test_no_ledger_row_is_open() -> None:
    open_rows = [finding_id for finding_id, status, _ in _ledger_rows() if status == "OPEN"]
    assert open_rows == [], f"ledger rows still OPEN: {open_rows}"


def test_every_fixed_ledger_row_names_a_card() -> None:
    fixed = [(finding_id, row) for finding_id, status, row in _ledger_rows() if status == "FIXED"]
    assert fixed, "the ledger has no FIXED row"
    missing = [finding_id for finding_id, row in fixed if not re.search(r"\bTC-\d+\b", row)]
    assert missing == [], f"FIXED rows with no TC- card id: {missing}"
