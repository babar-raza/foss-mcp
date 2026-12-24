"""G3/TC-903 (REQ-G3-014): the per-pilot pins are complete, strict and independent.

Tests of the mechanism itself (``tests/conformance/pilot_pins.py`` and ``baseline.load_split_baseline``): a missing or
unknown pilot file fails, a malformed pin fails, a byte budget below or looser than the measurement fails, and the data
changes of two different pilots need no edit to a common file. The pins of the real committed data are checked by the
tests that read them (the deploy, conformance, retrieval and ingestion tests).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from tests.conformance import pilot_pins
from tests.conformance.baseline import (
    PILOT_FILE_PREFIX,
    SPLIT_BASELINES,
    Baseline,
    assert_no_new_failures,
    load_split_baseline,
)

FIXTURES = pilot_pins.REPO_ROOT / "tests" / "fixtures"
CONFORMANCE_FIXTURES = FIXTURES / "conformance"
KEYS = pilot_pins.chart_pilot_keys()


def _dump(path: Path, data: object) -> None:
    path.write_bytes((json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


# -- the committed files ----------------------------------------------------------------------------------------------


def test_there_is_exactly_one_pin_file_and_one_baseline_file_per_chart_pilot() -> None:
    assert len(KEYS) == len(set(KEYS)) == 32
    assert pilot_pins.directory_file_problems(pilot_pins.PINS_DIR, KEYS) == []
    assert pilot_pins.directory_file_problems(CONFORMANCE_FIXTURES, KEYS, PILOT_FILE_PREFIX) == []
    assert sorted(pilot_pins.load_pins()) == KEYS
    for name in SPLIT_BASELINES:
        header = CONFORMANCE_FIXTURES / f"baseline_{name}.json"
        assert "known_failures" not in _read(header), name
        load_split_baseline(header)


def test_the_strictness_of_every_split_baseline_is_the_one_it_had() -> None:
    """G3/TC-885 flips ``example_integrity`` to ``True``: every one of the 32 ``pilot_*.json`` files names zero
    ``known_failures`` for it, so the strict-only "stale entry" check can never fire and the flip is
    unconditionally safe (it changes today's pass/fail outcome for no pilot)."""
    strict = {
        name: load_split_baseline(CONFORMANCE_FIXTURES / f"baseline_{name}.json").strict
        for name in SPLIT_BASELINES
    }
    assert strict == {
        "example_integrity": True,
        "index_honesty": False,
        "precision_and_size_budget": False,
        "reference_content": True,
        "sentence_wrapped_retrieval": False,
        "symbol_self_retrieval": True,
    }


# -- a missing, unknown or malformed pin file fails -------------------------------------------------------------------


@pytest.fixture
def pins_copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(pilot_pins.PINS_DIR, tmp_path / "pilot_pins"))


def test_a_missing_pin_file_fails(pins_copy: Path) -> None:
    (pins_copy / "cells_cpp.json").unlink()
    with pytest.raises(AssertionError, match="the pilot file cells_cpp.json is missing"):
        pilot_pins.load_pins(pins_copy)


@pytest.mark.parametrize("name", ["cells_cobol.json", "notes.txt", "cells_cpp.json.orig"])
def test_an_unknown_file_among_the_pins_fails(pins_copy: Path, name: str) -> None:
    (pins_copy / name).write_text("{}", encoding="utf-8")
    with pytest.raises(AssertionError, match="unknown file"):
        pilot_pins.load_pins(pins_copy)


MALFORMED: dict[str, tuple[Callable[[dict[str, Any]], object], str]] = {
    "missing-required-key": (lambda pin: pin.pop("bytes_budget"), "required key 'bytes_budget' is missing"),
    "unknown-key": (lambda pin: pin.update(byte_budget=1), "unknown key 'byte_budget'"),
    "wrong-type": (lambda pin: pin.update(bytes_budget="1"), "'bytes_budget' must be a int"),
    "a-bool-is-not-a-count": (lambda pin: pin.update(bytes_budget=True), "'bytes_budget' must be a int"),
    "negative-count": (lambda pin: pin["examples"].update(served=-1), "'examples' must hold exactly"),
    "census-key-missing": (lambda pin: pin["examples"].pop("served"), "'examples' must hold exactly"),
    "duplicate-flag-not-bool": (
        lambda pin: pin["duplicate_bodies"].update(no_groups=0),
        "'duplicate_bodies' must hold exactly",
    ),
    "zero-failure-count": (
        lambda pin: pin["symbol_self_retrieval_known_failures"].update({"prefix3-findable": 0}),
        "positive integer",
    ),
    "another-pilot": (lambda pin: pin.update(pilot="pdf_cpp"), "names the pilot 'pdf_cpp'"),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_a_malformed_pin_fails(pins_copy: Path, case: str) -> None:
    change, message = MALFORMED[case]
    path = pins_copy / "cells_cpp.json"
    pin = _read(path)
    change(pin)
    _dump(path, pin)
    with pytest.raises(AssertionError, match=message):
        pilot_pins.load_pins(pins_copy)


# -- byte budgets -----------------------------------------------------------------------------------------------------


def _synthetic_tree(root: Path) -> tuple[Path, int, int]:
    """One pilot's files under *root*; returns (the generation file, all bytes, the generation's bytes)."""
    scope = root / "cells__cpp__self_extracted"
    scope.mkdir(parents=True)
    generation = scope / "generation__x.json"
    generation.write_bytes(b"g" * 1000)
    (scope / "active_pointer.json").write_bytes(b"p" * 10)
    (root / "product_reference_cells_cpp.json").write_bytes(b"r" * 100)
    (root / "recent_releases_cells_cpp.json").write_bytes(b"[]")
    return generation, 1112, 1000


def _budgets(total: int, generation: int) -> dict[str, dict[str, int]]:
    return {"cells_cpp": {"bytes_budget": total, "generation_bytes_budget": generation}}


def test_a_byte_budget_covers_the_measurement_and_is_not_looser_than_the_rounding(tmp_path: Path) -> None:
    _, total, generation = _synthetic_tree(tmp_path)
    slack = pilot_pins.BYTES_ROUNDING
    assert slack == 200 and slack * 32 < 10_000
    assert pilot_pins.byte_budget_problems(tmp_path, _budgets(total, generation)) == []
    assert (
        pilot_pins.byte_budget_problems(tmp_path, _budgets(total + slack - 1, generation + slack - 1)) == []
    )
    for budgets, name, word in (
        (_budgets(total - 1, generation), "bytes_budget", "exceeded"),
        (_budgets(total, generation - 1), "generation_bytes_budget", "exceeded"),
        (_budgets(total + slack, generation), "bytes_budget", "looser"),
        (_budgets(total, generation + slack), "generation_bytes_budget", "looser"),
        (_budgets(1, generation), "bytes_budget", "exceeded"),
    ):
        (problem,) = pilot_pins.byte_budget_problems(tmp_path, budgets)
        assert problem.startswith(f"cells_cpp: {name} is {word}"), problem


def test_a_second_generation_or_a_file_no_pilot_owns_is_reported(tmp_path: Path) -> None:
    generation, total, size = _synthetic_tree(tmp_path)
    assert pilot_pins.unattributed_files(tmp_path, ["cells_cpp"]) == []
    (tmp_path / "package_registry_pdf_cpp.json").write_bytes(b"{}")
    assert pilot_pins.unattributed_files(tmp_path, ["cells_cpp"]) == ["package_registry_pdf_cpp.json"]
    generation.with_name("generation__y.json").write_bytes(b"g")
    (problem,) = pilot_pins.byte_budget_problems(tmp_path, _budgets(total, size))
    assert "expected one generation file" in problem


# -- example census ---------------------------------------------------------------------------------------------------


def _example(title: str, lead_in: str = "") -> str:
    description = f"\n{lead_in}\n" if lead_in else ""
    return f"FQN: Example: {title}\nKind: verified_example\n{description}\nExample:\nprint(1)\n"


def test_the_example_census_pin_is_exact() -> None:
    texts = [
        _example("Quick Start", "Open a file."),
        _example("Quick Start (2)"),
        _example("Merge Two Files", "Merge them."),
        "FQN: Doc: Notes\nKind: documentation\nprose",
    ]
    census = {"served": 3, "generic_titled": 2, "generic_without_lead_in": 1, "generic_short_lead_in": 1}
    assert pilot_pins.example_census(texts) == census
    assert pilot_pins.example_census_problems("cells_cpp", texts, {"examples": census}) == []
    for name in census:
        wrong = {**census, name: census[name] + 1}
        assert pilot_pins.example_census_problems("cells_cpp", texts, {"examples": wrong}), name


def test_a_pin_cannot_raise_the_limit_of_fifty_examples_per_pilot(pins_copy: Path) -> None:
    """Every pilot serves fewer than 50 examples (``test_example_integrity``); a pin file that tries to lift that
    limit for its pilot is rejected."""
    _edit(pins_copy / "cells_cpp.json", lambda pin: pin.update(example_sweep_limit=60))
    with pytest.raises(AssertionError, match="cells_cpp: unknown key 'example_sweep_limit'"):
        pilot_pins.load_pins(pins_copy)


# -- split baselines --------------------------------------------------------------------------------------------------


@pytest.fixture
def baselines_copy(tmp_path: Path) -> Path:
    return Path(shutil.copytree(CONFORMANCE_FIXTURES, tmp_path / "conformance"))


def _edit(path: Path, change: Callable[[dict[str, Any]], object]) -> None:
    data = _read(path)
    change(data)
    _dump(path, data)


@pytest.mark.parametrize("operation", ["missing", "unknown"])
def test_a_missing_or_unknown_baseline_pilot_file_fails(baselines_copy: Path, operation: str) -> None:
    if operation == "missing":
        (baselines_copy / "pilot_cells_cpp.json").unlink()
    else:
        (baselines_copy / "pilot_cells_cobol.json").write_text("{}", encoding="utf-8")
    with pytest.raises(AssertionError, match=operation):
        load_split_baseline(baselines_copy / "baseline_symbol_self_retrieval.json")


def _repeat_an_entry(data: dict[str, Any]) -> None:
    entry = {"case_id": "same", "reason": "r"}
    data["known_failures"]["symbol_self_retrieval"] = [entry, entry]


BAD_BASELINE_FILES: dict[str, Callable[[dict[str, Any]], object]] = {
    "another-pilot": lambda data: data.update(pilot="pdf__cpp"),
    "unknown-key": lambda data: data.update(extra=1),
    "baseline-missing": lambda data: data["known_failures"].pop("example_integrity"),
    "baseline-unknown": lambda data: data["known_failures"].update(symbol_self=[]),
    "entry-with-a-pilot": lambda data: data["known_failures"].update(
        symbol_self_retrieval=[{"pilot": "pdf__cpp", "case_id": "c", "reason": "r"}]
    ),
    "entry-without-a-reason": lambda data: data["known_failures"].update(
        symbol_self_retrieval=[{"case_id": "c"}]
    ),
    "repeated-entry": _repeat_an_entry,
}


@pytest.mark.parametrize("case", sorted(BAD_BASELINE_FILES))
def test_a_malformed_baseline_pilot_file_fails(baselines_copy: Path, case: str) -> None:
    _edit(baselines_copy / "pilot_cells_cpp.json", BAD_BASELINE_FILES[case])
    with pytest.raises(AssertionError):
        load_split_baseline(baselines_copy / "baseline_symbol_self_retrieval.json")


@pytest.mark.parametrize(
    "change",
    [lambda data: data.update(known_failures=[]), lambda data: data.pop("strict")],
    ids=["entries-in-the-header", "strict-not-stated"],
)
def test_a_malformed_baseline_header_fails(
    baselines_copy: Path, change: Callable[[dict[str, Any]], object]
) -> None:
    header = baselines_copy / "baseline_symbol_self_retrieval.json"
    _edit(header, change)
    with pytest.raises(AssertionError):
        load_split_baseline(header)


# -- independence: two pilots' data changes need no edit to a common file ---------------------------------------------

_BASELINE = "symbol_self_retrieval"
_SUBCASE = "prefix3-findable"


def _generation_file(manifests: Path, key: str) -> Path:
    (path,) = (manifests / f"{pilot_pins.pilot_name(key)}__self_extracted").glob("generation__*.json")
    return path


def _documents(manifests: Path, key: str) -> dict[str, Any]:
    return _read(_generation_file(manifests, key))["payload"]["lexical_index"]["documents"]


def _change_data(manifests: Path, key: str) -> tuple[str, str]:
    """A data card's change to one pilot: one more served example, and one more known conformance failure to
    observe (returned as the observed ``(pilot, case_id)``)."""
    path = _generation_file(manifests, key)
    generation = _read(path)
    title = f"Adopted sample of {key.replace('_', ' ')}"
    generation["payload"]["lexical_index"]["documents"]["added"] = {
        "chunk_id": "added",
        "text": _example(title, "x" * 600),
    }
    path.write_bytes((json.dumps(generation, separators=(",", ":"), sort_keys=True) + "\n").encode("utf-8"))
    return pilot_pins.pilot_name(key), f"{_SUBCASE}:{key}.AddedType"


def _problems(manifests: Path, tests_root: Path, changed: list[tuple[str, str]]) -> dict[str, list[str]]:
    """pilot key -> what the real checks (budgets, census, the strict baseline and its per-pilot counts) report when
    the measured conformance failures are the committed ones plus *changed*."""
    pins = pilot_pins.load_pins(tests_root / "pilot_pins")
    baseline = load_split_baseline(tests_root / "conformance" / f"baseline_{_BASELINE}.json")
    committed = load_split_baseline(CONFORMANCE_FIXTURES / f"baseline_{_BASELINE}.json").known_keys()
    measured = committed | set(changed)
    found: dict[str, list[str]] = {}
    for key, data in pins.items():
        name = pilot_pins.pilot_name(key)
        problems = pilot_pins.byte_budget_problems(manifests, {key: data})
        texts = [document["text"] for document in _documents(manifests, key).values()]
        problems += pilot_pins.example_census_problems(key, texts, data)
        own = tuple(failure for failure in baseline.known_failures if failure.pilot == name)
        count = sum(1 for failure in own if failure.case_id.startswith(f"{_SUBCASE}:"))
        if count != data["symbol_self_retrieval_known_failures"].get(_SUBCASE, 0):
            problems.append(f"{key}: the baselined {_SUBCASE} count differs from the pin")
        try:
            assert_no_new_failures(
                Baseline(strict=baseline.strict, known_failures=own),
                [case for case in measured if case[0] == name],
            )
        except AssertionError as error:
            problems.append(f"{key}: {error}")
        if problems:
            found[key] = problems
    return found


def _repin(manifests: Path, tests_root: Path, key: str, observed: tuple[str, str]) -> list[Path]:
    """What the data card of *key* does: re-pin the pilot from its measurement. Returns the files it edited."""
    pin_path = tests_root / "pilot_pins" / f"{key}.json"
    files = pilot_pins.pilot_files(manifests, key)
    rounding = pilot_pins.BYTES_ROUNDING

    def rounded(size: int) -> int:
        return -(-size // rounding) * rounding

    def repin(pin: dict[str, Any]) -> None:
        pin["bytes_budget"] = rounded(sum(path.stat().st_size for path in files))
        pin["generation_bytes_budget"] = rounded(_generation_file(manifests, key).stat().st_size)
        pin["examples"] = pilot_pins.example_census(d["text"] for d in _documents(manifests, key).values())
        counts = pin["symbol_self_retrieval_known_failures"]
        counts[_SUBCASE] = counts.get(_SUBCASE, 0) + 1

    _edit(pin_path, repin)
    baseline_path = tests_root / "conformance" / f"{PILOT_FILE_PREFIX}{key}.json"
    _edit(
        baseline_path,
        lambda data: data["known_failures"][_BASELINE].append(
            {"case_id": observed[1], "reason": "measured on the changed data"}
        ),
    )
    return [pin_path, baseline_path]


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()
    }


def test_two_pilots_data_changes_need_no_edit_to_a_common_file(tmp_path: Path) -> None:
    """Two data cards start from the same committed state, each changes one pilot's data and re-pins it. Each edits
    only files that carry its pilot's name, the two sets are disjoint, and applying both card's edits to the common
    start satisfies every check - so they need no shared file and cannot conflict."""
    manifests = tmp_path / "demo-manifests"
    shutil.copytree(pilot_pins.DEMO_MANIFESTS, manifests)
    start = tmp_path / "start"
    shutil.copytree(pilot_pins.PINS_DIR, start / "pilot_pins")
    shutil.copytree(CONFORMANCE_FIXTURES, start / "conformance")
    assert _problems(manifests, start, []) == {}, "the committed state must satisfy the checks"

    first, second = "cells_cpp", "pdf_go"
    observed = {key: _change_data(manifests, key) for key in (first, second)}
    reported = _problems(manifests, start, list(observed.values()))
    assert sorted(reported) == [first, second], reported
    for key in (first, second):
        text = "\n".join(reported[key])
        for word in (
            "bytes_budget is exceeded",
            "generation_bytes_budget is exceeded",
            "census",
            "new failure(s)",
        ):
            assert word in text, (key, word, text)

    edits: dict[str, dict[str, bytes]] = {}
    for key in (first, second):
        card = tmp_path / f"card-{key}"
        shutil.copytree(start, card)
        written = _repin(manifests, card, key, observed[key])
        before, after = _snapshot(start), _snapshot(card)
        edits[key] = {name: data for name, data in after.items() if before.get(name) != data}
        assert sorted(edits[key]) == sorted(path.relative_to(card).as_posix() for path in written)
        own_names = {f"{key}.json", f"{PILOT_FILE_PREFIX}{key}.json"}
        assert {Path(name).name for name in edits[key]} == own_names, sorted(edits[key])
        # a card's own edits clear its own pilot and nothing else
        assert sorted(_problems(manifests, card, list(observed.values()))) == [
            other for other in (first, second) if other != key
        ]

    assert not set(edits[first]) & set(edits[second]), "the two cards edit a common file"
    merged = tmp_path / "merged"
    shutil.copytree(start, merged)
    for changed in edits.values():
        for name, data in changed.items():
            (merged / name).write_bytes(data)
    assert _problems(manifests, merged, list(observed.values())) == {}
