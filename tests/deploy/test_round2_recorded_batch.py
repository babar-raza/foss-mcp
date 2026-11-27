"""G3/TC-894 (REQ-G3-010): the batch of round-2 rows recorded after the cards that changed their behaviour.

TC-879, TC-884, TC-887 and TC-889 fixed or disclosed these findings without editing docs/ROUND2_REVIEW.md.
G3/TC-895 closes RD2-214, adds RD2-078, RD2-121 and RD2-191 (TC-890's matching and the pdf/go hazard), and
records RD2-043, RD2-047 and RD2-208 after TC-883. G3/TC-893 adds the example findings it dispositions: RD2-039,
RD2-054, RD2-095, RD2-097, RD2-106, RD2-177, RD2-183, RD2-189 and RD2-223. G3/TC-891 adds the Python rows it
dispositions: RD2-032, RD2-088, RD2-163, RD2-167, RD2-211, RD2-255 and RD2-277 (RD2-047 was already listed).
``tests/fixtures/round2_recorded_batch.json`` holds, for each of them, the row id, the Status recorded from a
live observation and the id of the replay probe that observation rests on. This module fails when a listed
row's ledger status or probe disposition differs from the list, or when a listed row that is not OPEN has no
replayable probe. Whether each probe still matches what the server answers is checked by
``tests/audit/test_replay_inprocess.py``. Offline: committed files only.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from tests.deploy.test_round2_ledger import REGISTER_ROWS, VALID_STATUSES

REPO_ROOT = Path(__file__).resolve().parents[2]
BATCH_PATH = REPO_ROOT / "tests" / "fixtures" / "round2_recorded_batch.json"
if str(REPO_ROOT / "scripts" / "audit") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "audit"))

import replay  # noqa: E402

# The rows the cards name. Kept here as well, so that a row cannot leave the batch by leaving the list.
BATCH_ROWS = tuple(
    f"RD2-{number}"
    for number in (
        "015 017 021 028 032 039 043 047 054 056 062 068 078 084 088 091 095 097 106 111 116 121 163 167 168 "
        "177 182 183 185 189 191 200 206 208 210 211 214 222 223 224 230 232 240 255 263 271 277"
    ).split()
)

BATCH: list[dict[str, str]] = json.loads(BATCH_PATH.read_text(encoding="utf-8"))
LEDGER = {row["Id"]: row for row in REGISTER_ROWS}
PROBES = replay.load_probes(replay.DEFAULT_PROBES)


def batch_problems(
    entry: Mapping[str, str], ledger: Mapping[str, Mapping[str, Any]], probes: Sequence[replay.Probe]
) -> list[str]:
    """Everything about one listed row that no longer agrees with the ledger or the probe files."""
    row, status = entry["row"], entry["status"]
    problems: list[str] = []
    if row not in ledger:
        return [f"{row}: no such ledger row"]
    if ledger[row]["Status"] != status:
        problems.append(f"{row}: the ledger says {ledger[row]['Status']}, the batch list says {status}")
    mine = [probe for probe in probes if probe.row == row]
    listed = [probe for probe in mine if probe.id == entry["probe"]]
    if status != replay.OPEN and not any(probe.tool is not None and probe.expect for probe in mine):
        problems.append(f"{row}: {status} but no replayable probe")
    if not listed:
        problems.append(f"{row}: no probe {entry['probe']}")
    problems += [
        f"{row}: probe {probe.id} says {probe.disposition}, the batch list says {status}"
        for probe in mine
        if probe.disposition != status
    ]
    return problems


def test_the_batch_list_names_exactly_the_cards_rows_once_each():
    assert [entry["row"] for entry in BATCH] == list(BATCH_ROWS)


@pytest.mark.parametrize("entry", BATCH, ids=lambda entry: entry["row"])
def test_batch_entry_is_well_formed(entry: dict[str, str]):
    assert set(entry) == {"row", "status", "probe"}
    assert entry["status"] in VALID_STATUSES
    assert entry["probe"].strip()


@pytest.mark.parametrize("entry", BATCH, ids=lambda entry: entry["row"])
def test_listed_row_agrees_with_the_ledger_and_its_probe(entry: dict[str, str]):
    assert batch_problems(entry, LEDGER, PROBES) == []


# --------------------------------------------------------------------------- the check is not vacuous

CLOSED = next(entry for entry in BATCH if entry["status"] != replay.OPEN)


def test_a_different_ledger_status_is_reported():
    changed = {**LEDGER, CLOSED["row"]: {**LEDGER[CLOSED["row"]], "Status": replay.OPEN}}
    assert any("the ledger says OPEN" in problem for problem in batch_problems(CLOSED, changed, PROBES))


def test_a_closed_row_without_a_probe_is_reported():
    others = [probe for probe in PROBES if probe.row != CLOSED["row"]]
    problems = batch_problems(CLOSED, LEDGER, others)
    assert any("no replayable probe" in problem for problem in problems)


def test_a_different_probe_disposition_is_reported():
    claimed = {**CLOSED, "status": replay.OPEN}
    assert any(
        "probe" in problem and "says" in problem for problem in batch_problems(claimed, LEDGER, PROBES)
    )
