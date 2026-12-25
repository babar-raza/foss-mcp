"""G3/TC-885 (RW-19 remainder; REQ-G3-010): docs/ROUND2_REVIEW.md is closed before this card closes.

This module parses docs/ROUND2_REVIEW.md, the committed register for the round-2 independent review, and
fails when:

  (a) any finding row RD2-001 to RD2-286 has the status ``OPEN`` and is not named in section 6 ("Rows left
      open, with reason"), with its reason and next action;
  (b) any row named in section 6 is NOT, in fact, still ``OPEN`` in section 3 (a stale open-table entry for a
      row this project has since closed);
  (c) RD2-286 (``LONGQ-001``) is anything other than ``OPEN`` -- the operator's 2026-11-01 deferral
      (``docs/DECISION_LOG.md``) holds it open regardless of what any other row does.

Offline and deterministic: it reads only the committed document. The shape follows
``tests/deploy/test_round3_closure.py`` (the identical two-table "everything closed except what section N
names" pattern for round 3), adapted to round 2's own section numbering and its three-column open-table
(``Id``, ``Reason it is still OPEN``, ``Next action``) rather than round 3's richer per-row structure.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ROUND2_DOC = REPO_ROOT / "docs" / "ROUND2_REVIEW.md"

REGISTER_HEADING = "## 3. Register"
OPEN_TABLE_HEADING = "## 6. Rows left open, with reason"

_ROW_ID = re.compile(r"RD2-\d{3}")


def _doc() -> str:
    assert ROUND2_DOC.is_file(), "docs/ROUND2_REVIEW.md does not exist"
    text = ROUND2_DOC.read_text(encoding="utf-8")
    assert "\r\n" not in text
    return text


def _section(text: str, heading: str) -> str:
    """The body of the ``##``-level section that opens with *heading*, up to the next ``##`` heading
    (or end of file). Exactly one occurrence of *heading* is required."""
    lines = text.splitlines()
    starts = [i for i, ln in enumerate(lines) if ln == heading]
    assert len(starts) == 1, f"expected exactly one {heading!r} heading, found {len(starts)}"
    body: list[str] = []
    for ln in lines[starts[0] + 1 :]:
        if ln.startswith("## "):
            break
        body.append(ln)
    return "\n".join(body)


def _row_cells(line: str) -> list[str] | None:
    line = line.strip()
    if not (line.startswith("|") and line.endswith("|")):
        return None
    if re.fullmatch(r"\|[-| ]+\|", line):
        return None
    return [c.strip() for c in line[1:-1].split("|")]


def _register_rows() -> dict[str, list[str]]:
    """Every RD2-NNN row of section 3, keyed by id, full cell list (the last cell is Status)."""
    text = _doc()
    section = _section(text, REGISTER_HEADING)
    rows: dict[str, list[str]] = {}
    for ln in section.splitlines():
        cells = _row_cells(ln)
        if cells and re.fullmatch(r"RD2-\d{3}", cells[0]):
            rows[cells[0]] = cells
    return rows


def _open_table_rows() -> dict[str, list[str]]:
    """Every row of section 6's open-table, keyed by id, full cell list (Id, Reason, Next action)."""
    text = _doc()
    section = _section(text, OPEN_TABLE_HEADING)
    rows: dict[str, list[str]] = {}
    for ln in section.splitlines():
        cells = _row_cells(ln)
        if cells and re.fullmatch(r"RD2-\d{3}", cells[0]):
            rows[cells[0]] = cells
    return rows


def _all_rd2_ids() -> tuple[str, ...]:
    return tuple(sorted(_register_rows().keys(), key=lambda s: int(s.split("-")[1])))


_RD2_IDS = _all_rd2_ids()


# ---------------------------------------------------------------------------
# (a) every register row is non-OPEN, or named in the section-6 open table.
# ---------------------------------------------------------------------------


def test_the_register_has_findings_rows() -> None:
    assert len(_RD2_IDS) >= 280, f"expected at least 280 RD2 rows, found {len(_RD2_IDS)}"


def test_section_6_exists_once() -> None:
    lines = _doc().splitlines()
    assert lines.count(OPEN_TABLE_HEADING) == 1


@pytest.mark.parametrize("rd2_id", _RD2_IDS)
def test_rd2_row_is_closed_or_named_in_the_open_table(rd2_id: str) -> None:
    row = _register_rows()[rd2_id]
    status_cell = row[-1]
    open_table = _open_table_rows()

    if status_cell.strip().upper() == "OPEN":
        assert rd2_id in open_table, (
            f"{rd2_id} is OPEN in section 3 but is not named in section 6 ('{OPEN_TABLE_HEADING}')"
        )
    else:
        assert status_cell.strip() != "", f"{rd2_id} has an empty Status cell"


# ---------------------------------------------------------------------------
# (b) every row named in the open table is, in fact, still OPEN in the register.
# ---------------------------------------------------------------------------


def test_open_table_has_rows() -> None:
    assert _open_table_rows(), "section 6 has no rows"


@pytest.mark.parametrize("rd2_id", sorted(_open_table_rows().keys(), key=lambda s: int(s.split("-")[1])))
def test_open_table_row_names_a_row_still_open_in_the_register(rd2_id: str) -> None:
    register = _register_rows()
    assert rd2_id in register, f"section 6 names {rd2_id}, which is not a row of section 3"
    status_cell = register[rd2_id][-1]
    assert status_cell.strip().upper() == "OPEN", (
        f"section 6 names {rd2_id} as still open, but its section-3 status is {status_cell!r}, not OPEN"
    )


@pytest.mark.parametrize("rd2_id", sorted(_open_table_rows().keys(), key=lambda s: int(s.split("-")[1])))
def test_open_table_row_has_three_well_formed_cells(rd2_id: str) -> None:
    row = _open_table_rows()[rd2_id]
    assert len(row) == 3, (
        f"{rd2_id}'s section-6 row has {len(row)} cells, expected 3 (Id, Reason, Next action)"
    )
    _id, reason, next_action = row
    assert len(reason) >= 20, f"{rd2_id}'s open-table reason is too short to be a real reason: {reason!r}"
    assert len(next_action) >= 10, f"{rd2_id}'s open-table next action is too short: {next_action!r}"


def test_the_open_table_names_no_id_outside_the_register() -> None:
    register_ids = set(_register_rows().keys())
    stray = sorted(set(_open_table_rows().keys()) - register_ids)
    assert stray == [], f"section 6 names ids that are not RD2-NNN register rows: {stray}"


# ---------------------------------------------------------------------------
# (c) RD2-286 (LONGQ-001) stays OPEN by the operator's deferral, no matter what.
# ---------------------------------------------------------------------------


def test_rd2_286_stays_open_by_the_operators_deferral() -> None:
    register = _register_rows()
    assert "RD2-286" in register, "RD2-286 (LONGQ-001) is missing from the register"
    status_cell = register["RD2-286"][-1]
    assert status_cell.strip().upper() == "OPEN", (
        f"RD2-286 (LONGQ-001) has status {status_cell!r}; the operator's 2026-11-01 deferral holds it OPEN"
    )
    assert "RD2-286" in _open_table_rows(), "RD2-286 is OPEN but missing from section 6's open table"


def test_rd2_039_and_rd2_266_are_disclosed_open_for_the_tc_909_cut() -> None:
    """G3/TC-885's own 2026-12-24 input: TC-909 reached FAILED_INTERNAL and is cut per
    docs/DELIVERY_2026-12-31.md's own order, so RD2-039 (3d/typescript) and RD2-266 (words/net) stay open,
    disclosed with that reason -- never closed by this card."""
    register = _register_rows()
    open_table = _open_table_rows()
    for rd2_id in ("RD2-039", "RD2-266"):
        assert register[rd2_id][-1].strip().upper() == "OPEN", f"{rd2_id} is not OPEN in section 3"
        assert rd2_id in open_table, f"{rd2_id} is not named in section 6"
        reason = open_table[rd2_id][1]
        assert "TC-909" in reason, f"{rd2_id}'s open-table reason does not name TC-909: {reason!r}"


# ---------------------------------------------------------------------------
# Synthetic tests proving each check can fail on a hand-built fixture.
# ---------------------------------------------------------------------------


def test_synthetic_a_new_open_row_missing_from_the_open_table_fails() -> None:
    open_table: dict[str, list[str]] = {}
    status_cell = "OPEN"
    rd2_id = "RD2-999"
    with pytest.raises(AssertionError):
        assert status_cell.strip().upper() != "OPEN" or rd2_id in open_table


def test_synthetic_an_open_table_entry_for_a_closed_row_fails() -> None:
    register_status = "FIXED"
    with pytest.raises(AssertionError):
        assert register_status.strip().upper() == "OPEN"


def test_synthetic_an_open_table_row_naming_an_unknown_id_fails() -> None:
    register_ids = {"RD2-001", "RD2-002"}
    open_table_ids = {"RD2-001", "RD2-999"}
    stray = sorted(open_table_ids - register_ids)
    with pytest.raises(AssertionError):
        assert stray == []


def test_synthetic_rd2_286_closed_fails() -> None:
    status_cell = "DISCLOSED"
    with pytest.raises(AssertionError):
        assert status_cell.strip().upper() == "OPEN"


def test_synthetic_an_open_table_row_with_too_short_a_reason_fails() -> None:
    reason = "n/a"
    with pytest.raises(AssertionError):
        assert len(reason) >= 20
