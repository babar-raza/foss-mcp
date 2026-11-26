"""G3/TC-903 (REQ-G3-014): the per-pilot pins - every value a change of ONE pilot's data has to edit.

``tests/fixtures/pilot_pins/<family>_<platform>.json`` holds, for exactly one pilot, the measured values that used
to be hand-entered totals and per-pilot tables inside shared test files (byte budgets, example and generic-title
counts, adopted-sample additions, required example titles, conformance sub-case counts, ...). The known failures of
the conformance baselines live beside the baseline headers, one file per pilot, in
``tests/fixtures/conformance/pilot_<family>_<platform>.json`` (read by ``tests/conformance/baseline.py``). A data
card for one pilot therefore edits files that carry that pilot's name only, so cards of different pilots never
collide.

Strictness (nothing here may be looser than what it replaced):

* there is exactly one pin file per chart pilot: a missing file or an unknown file fails every reader;
* an unknown key or a value of the wrong type fails, so a misspelt pin cannot silently pin nothing;
* a count pin is compared for equality with the measurement;
* a byte budget must cover the measurement and be less than ``BYTES_ROUNDING`` above it, so the 32 budgets together
  are never looser than the single total budget they replace (which was re-pinned to the next 10_000);
* an optional key a test needs is read by direct indexing, and an absent optional exemption (``later_samples``,
  ``unpublished_samples``, ``measured_shortfall``, ``sample_source_extra``) means the strict default.

A re-pin is written into the pilot's own file with the measured value; the card that makes it says why.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from foss_mcp.mcp.tools.get_symbol import extract_fqn
from foss_mcp.mcp.tools.relevance import (
    EXAMPLE,
    LEAD_IN_MAX_WORDS,
    chunk_kind,
    example_lead_in,
    is_generic_example_title,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
PINS_DIR = REPO_ROOT / "tests" / "fixtures" / "pilot_pins"

if str(REPO_ROOT / "scripts" / "release") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "release"))

import snapshot_demo_from_cluster as snapshot  # noqa: E402

# A byte budget is the measurement rounded up to the next multiple of this (or any value below measurement + this).
# 32 pilots x 199 bytes = 6_368 bytes of slack at the very most, less than the one 10_000-byte step the single
# tree total was rounded up to.
BYTES_ROUNDING = 200

_EXAMPLE_PREFIX = "Example: "

REQUIRED_KEYS: dict[str, type] = {
    "pilot": str,
    "bytes_budget": int,
    "generation_bytes_budget": int,
    "examples": dict,
    "symbol_self_retrieval_known_failures": dict,
    "duplicate_bodies": dict,
    "has_sidecar": bool,
}
OPTIONAL_KEYS: dict[str, type] = {
    "later_samples": dict,
    "retitled_examples": dict,
    "unpublished_samples": dict,
    "measured_shortfall": dict,
    "sample_source_extra": list,
    "required_examples": dict,
    "served_titles": list,
    "published_sidecar_entries": int,
    "max_types": int,
    "library_commit": str,
    "duplicate_bodies_exact": dict,
    "install_recipe_routes": int,
    "interface_optional_members": int,
    "symbol_chunks": int,
    "documentation_chunks": int,
    "lexical_documents": int,
    "vector_points": int,
    "fixture_symbol_counts": dict,
    "document_frequencies": dict,
    "api_coverage_line": str,
    "python_source_files": int,
}
EXAMPLE_CENSUS_KEYS = ("served", "generic_titled", "generic_without_lead_in", "generic_short_lead_in")
DUPLICATE_BODY_KEYS = ("within_threshold", "no_groups")


def chart_pilot_keys(values: Path = VALUES) -> list[str]:
    """``<family>_<platform>`` of every pilot the chart names, sorted."""
    data = yaml.safe_load(values.read_text(encoding="utf-8"))
    return sorted(f"{pilot['family']}_{pilot['platform']}" for pilot in data["ingestion"]["pilots"])


def pilot_name(key: str) -> str:
    """The ``family__platform`` spelling the conformance corpus and its baselines use for the pilot *key*."""
    return key.replace("_", "__", 1)


def directory_file_problems(directory: Path, keys: Iterable[str], prefix: str = "") -> list[str]:
    """The files of *directory* whose name starts with *prefix* (every entry when it is empty) are exactly
    ``<prefix><key>.json`` for every key: a missing or an unknown file is a problem."""
    expected = {f"{prefix}{key}.json" for key in keys}
    found = {path.name for path in directory.glob(f"{prefix}*")} if directory.is_dir() else set()
    problems = [f"{directory.name}: the pilot file {name} is missing" for name in sorted(expected - found)]
    problems += [f"{directory.name}: unknown file {name}" for name in sorted(found - expected)]
    return problems


def _is_a(value: object, kind: type) -> bool:
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0
    return isinstance(value, kind)


def schema_problems(key: str, data: Mapping[str, Any]) -> list[str]:
    """What is wrong with the shape of one pin file's content."""
    problems = [f"{key}: the required key {name!r} is missing" for name in REQUIRED_KEYS if name not in data]
    kinds = {**REQUIRED_KEYS, **OPTIONAL_KEYS}
    for name, value in data.items():
        if name not in kinds:
            problems.append(f"{key}: unknown key {name!r}")
        elif not _is_a(value, kinds[name]):
            problems.append(f"{key}: {name!r} must be a {kinds[name].__name__}, got {value!r}")
    if problems:
        return problems
    if data["pilot"] != key:
        problems.append(f"{key}: the file names the pilot {data['pilot']!r}")
    for name, wanted, kind in (
        ("examples", EXAMPLE_CENSUS_KEYS, int),
        ("duplicate_bodies", DUPLICATE_BODY_KEYS, bool),
    ):
        section = data[name]
        if set(section) != set(wanted) or not all(_is_a(section[item], kind) for item in section):
            problems.append(f"{key}: {name!r} must hold exactly {list(wanted)} as {kind.__name__}")
    failures = data["symbol_self_retrieval_known_failures"]
    if not all(_is_a(count, int) and count > 0 for count in failures.values()):
        problems.append(f"{key}: every known-failure count must be a positive integer")
    return problems


def load_pins(pins_dir: Path = PINS_DIR, keys: Iterable[str] | None = None) -> dict[str, dict[str, Any]]:
    """key -> the pin file's content, for exactly the chart's pilots (or *keys*). Raises ``AssertionError`` on a
    missing or unknown file or a malformed one."""
    wanted = sorted(keys) if keys is not None else chart_pilot_keys()
    problems = directory_file_problems(pins_dir, wanted)
    pins: dict[str, dict[str, Any]] = {}
    for key in wanted:
        path = pins_dir / f"{key}.json"
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        problems += schema_problems(key, data)
        pins[key] = data
    if problems:
        raise AssertionError("pilot pins:\n  " + "\n  ".join(problems))
    return pins


@cache
def _committed_pins() -> dict[str, dict[str, Any]]:
    return load_pins()


def pin(key: str) -> dict[str, Any]:
    """The committed pin of the pilot *key* (``<family>_<platform>``); the whole directory is validated once."""
    return _committed_pins()[key]


def all_pins() -> dict[str, dict[str, Any]]:
    """Every committed pin, by key."""
    return _committed_pins()


# -- bytes ------------------------------------------------------------------------------------------------------------


def pilot_files(manifests: Path, key: str) -> list[Path]:
    """Every file of the baked tree that belongs to the pilot: its scope directory and its root sidecars."""
    family, platform = key.split("_", 1)
    scope = manifests / f"{family}__{platform}__self_extracted"
    files = sorted(path for path in scope.rglob("*") if path.is_file())
    sidecars = (manifests / name for name in snapshot.sidecar_names(family, platform).values())
    return files + sorted(path for path in sidecars if path.is_file())


def unattributed_files(manifests: Path, keys: Iterable[str]) -> list[str]:
    """The files of the baked tree that no pilot's budget covers."""
    owned = {path for key in keys for path in pilot_files(manifests, key)}
    return sorted(
        path.relative_to(manifests).as_posix()
        for path in manifests.rglob("*")
        if path.is_file() and path not in owned
    )


def _budget_problems(key: str, name: str, measured: int, budget: int) -> list[str]:
    if measured > budget:
        return [f"{key}: {name} is exceeded: measured {measured}, budget {budget}"]
    if budget - measured >= BYTES_ROUNDING:
        return [
            f"{key}: {name} is looser than the rounding: measured {measured}, budget {budget} "
            f"(at most the next multiple of {BYTES_ROUNDING})"
        ]
    return []


def byte_budget_problems(manifests: Path, pins: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Per pinned pilot: all its files fit ``bytes_budget`` and its one generation file ``generation_bytes_budget``,
    and neither budget is looser than the rounding."""
    problems: list[str] = []
    for key, data in sorted(pins.items()):
        files = pilot_files(manifests, key)
        generations = [path for path in files if path.name.startswith("generation__")]
        if len(generations) != 1:
            problems.append(f"{key}: expected one generation file, found {[p.name for p in generations]}")
            continue
        total = sum(path.stat().st_size for path in files)
        problems += _budget_problems(key, "bytes_budget", total, data["bytes_budget"])
        problems += _budget_problems(
            key, "generation_bytes_budget", generations[0].stat().st_size, data["generation_bytes_budget"]
        )
    return problems


def budget_total(pins: Mapping[str, Mapping[str, Any]]) -> int:
    """The sum of the per-pilot byte budgets: what the baked tree as a whole may weigh."""
    return sum(data["bytes_budget"] for data in pins.values())


# -- examples ---------------------------------------------------------------------------------------------------------


def example_census(texts: Iterable[str]) -> dict[str, int]:
    """Of one pilot's chunk texts: the example chunks, the generic-titled ones (``relevance``'s own rule), those
    without a lead-in sentence and those whose lead-in is short enough to stand in for a title."""
    examples = [text for text in texts if chunk_kind(text) == EXAMPLE]
    generic = [
        text
        for text in examples
        if is_generic_example_title((extract_fqn(text) or "")[len(_EXAMPLE_PREFIX) :])
    ]
    return {
        "served": len(examples),
        "generic_titled": len(generic),
        "generic_without_lead_in": sum(1 for text in generic if not example_lead_in(text)),
        "generic_short_lead_in": sum(
            1 for text in generic if 0 < len(example_lead_in(text).split()) <= LEAD_IN_MAX_WORDS
        ),
    }


def example_census_problems(key: str, texts: Iterable[str], data: Mapping[str, Any]) -> list[str]:
    """The pilot's measured example census is exactly its pin's."""
    measured = example_census(texts)
    if measured == data["examples"]:
        return []
    return [f"{key}: the example census is {measured}, the pin says {data['examples']}"]
