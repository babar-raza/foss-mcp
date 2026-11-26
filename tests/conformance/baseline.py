"""G3/TC-598 (REQ-G3-010): the committed-baseline contract.

A baseline file is a small JSON document shaped::

    {"strict": bool, "known_failures": [{"pilot": str, "case_id": str, "reason": str}, ...]}

``load_baseline`` reads one; ``assert_no_new_failures`` is the one assertion every F4-F9 invariant test
(and every later program's closure card: Q17, I14, O10, C11, XA19, KD11, RT5, R7) calls against its own
measured failures. A failure outside the baseline always fails the check. Once a baseline's ``"strict"``
is flipped to ``True`` (by the program's own closure card, never by this one), a baseline entry that no
longer reproduces also fails the check - baselines may only shrink, never go stale. This module is pure
and has no pytest dependency of its own; it is exercised by ``test_conformance_core.py``.

G3/TC-903 (REQ-G3-014): the committed baselines are split, so that data cards of different pilots edit no common
file. ``baseline_<name>.json`` keeps the baseline's ``"strict"`` flag (and its history) and no entry at all; the
entries of one pilot live in ``pilot_<family>_<platform>.json`` beside it, shaped::

    {"pilot": "<family>__<platform>",
     "known_failures": {"<name>": [{"case_id": str, "reason": str}, ...], ...every split baseline...},
     "rationale": {...optional: why a card re-recorded this pilot's entries...}}

``load_split_baseline`` joins them into the same ``Baseline``.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.conformance.pilot_pins import chart_pilot_keys, directory_file_problems, pilot_name

# The baselines whose entries are kept per pilot; every pilot file names each of them, if only with an empty list.
SPLIT_BASELINES = (
    "example_integrity",
    "index_honesty",
    "precision_and_size_budget",
    "reference_content",
    "sentence_wrapped_retrieval",
    "symbol_self_retrieval",
)
PILOT_FILE_PREFIX = "pilot_"


@dataclass(frozen=True)
class KnownFailure:
    """One already-known, already-explained failure a baseline carries forward."""

    pilot: str
    case_id: str
    reason: str


@dataclass(frozen=True)
class Baseline:
    """A loaded baseline: whether it is strict, and the failures it already knows about."""

    strict: bool
    known_failures: tuple[KnownFailure, ...]

    def known_keys(self) -> frozenset[tuple[str, str]]:
        return frozenset((failure.pilot, failure.case_id) for failure in self.known_failures)


def load_baseline(path: Path) -> Baseline:
    """Load a ``Baseline`` from the JSON file at *path*, shaped as this module's own docstring
    describes. ``"strict"`` defaults to ``False`` and ``"known_failures"`` defaults to empty if either
    key is absent, so a minimal ``{}`` file is a valid, permissive baseline."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    known_failures = tuple(
        KnownFailure(pilot=str(entry["pilot"]), case_id=str(entry["case_id"]), reason=str(entry["reason"]))
        for entry in payload.get("known_failures", [])
    )
    return Baseline(strict=bool(payload.get("strict", False)), known_failures=known_failures)


def load_split_baseline(
    header_path: Path, pilots_dir: Path | None = None, keys: Iterable[str] | None = None
) -> Baseline:
    """The ``Baseline`` made of the header *header_path* (``baseline_<name>.json``: ``strict``, no entries) and the
    ``<name>`` entries of every ``pilot_*.json`` file in *pilots_dir* (beside the header by default), which must be
    exactly one file per chart pilot (or per key of *keys*). A missing or unknown pilot file, entries in the header, a
    pilot file naming another pilot, a malformed or a repeated entry all raise ``AssertionError``."""
    name = header_path.stem.removeprefix("baseline_")
    assert name in SPLIT_BASELINES, f"{header_path.name} is not a split baseline"
    header = json.loads(header_path.read_text(encoding="utf-8"))
    assert "known_failures" not in header, f"{header_path.name}: entries belong in the per-pilot files"
    assert isinstance(header.get("strict"), bool), f"{header_path.name}: 'strict' must be stated"
    directory = pilots_dir if pilots_dir is not None else header_path.parent
    wanted = sorted(keys) if keys is not None else chart_pilot_keys()
    problems = directory_file_problems(directory, wanted, PILOT_FILE_PREFIX)
    assert not problems, problems

    entries: list[KnownFailure] = []
    for key in wanted:
        payload = json.loads((directory / f"{PILOT_FILE_PREFIX}{key}.json").read_text(encoding="utf-8"))
        assert {"pilot", "known_failures"} <= set(payload) <= {"pilot", "known_failures", "rationale"}, (
            key,
            sorted(payload),
        )
        pilot = pilot_name(key)
        assert payload["pilot"] == pilot, (key, payload["pilot"])
        assert set(payload["known_failures"]) == set(SPLIT_BASELINES), (
            key,
            sorted(payload["known_failures"]),
        )
        own = payload["known_failures"][name]
        assert all(set(entry) == {"case_id", "reason"} for entry in own), (key, name)
        case_ids = [str(entry["case_id"]) for entry in own]
        assert len(set(case_ids)) == len(case_ids), (key, name, "a case is listed twice")
        entries.extend(
            KnownFailure(pilot=pilot, case_id=str(entry["case_id"]), reason=str(entry["reason"]))
            for entry in own
        )
    return Baseline(strict=header["strict"], known_failures=tuple(entries))


def _observed_key(failure: Any) -> tuple[str, str]:
    """A ``(pilot, case_id)`` key from one observed-failure record, accepted in any of the shapes a
    caller is likely to already have on hand: a mapping with ``"pilot"``/``"case_id"`` keys, a 2-item
    sequence of ``(pilot, case_id)``, or any object exposing ``.pilot``/``.case_id`` attributes (a
    ``KnownFailure`` itself, for instance)."""
    if isinstance(failure, Mapping):
        return (str(failure["pilot"]), str(failure["case_id"]))
    if isinstance(failure, (tuple, list)) and len(failure) == 2:
        return (str(failure[0]), str(failure[1]))
    return (str(failure.pilot), str(failure.case_id))


def assert_no_new_failures(baseline: Baseline, observed_failures: Iterable[Any]) -> None:
    """Raise ``AssertionError`` if *observed_failures* contains a ``(pilot, case_id)`` the baseline does
    not already know about, naming exactly which case(s) are new. When ``baseline.strict`` is ``True``,
    also raise if a baseline entry is NOT present in *observed_failures* (i.e. it now passes and the
    baseline must be tightened); when ``baseline.strict`` is ``False`` (the default), that same absence
    never fails - a baseline may always be ahead of what is currently observed."""
    observed_keys = frozenset(_observed_key(failure) for failure in observed_failures)
    known_keys = baseline.known_keys()

    new_failures = observed_keys - known_keys
    if new_failures:
        named = ", ".join(f"{pilot}:{case_id}" for pilot, case_id in sorted(new_failures))
        raise AssertionError(f"new failure(s) not present in the baseline: {named}")

    if baseline.strict:
        stale = known_keys - observed_keys
        if stale:
            named = ", ".join(f"{pilot}:{case_id}" for pilot, case_id in sorted(stale))
            raise AssertionError(
                f"baseline entry/entries no longer fail and the strict baseline must be tightened: {named}"
            )
