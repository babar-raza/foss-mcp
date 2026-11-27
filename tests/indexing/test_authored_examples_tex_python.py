"""Offline checks of the tex/python authored-example sidecar (G3/TC-891, REQ-G3-014).

``tests/fixtures/furnished/tex_python/authored_examples.yaml`` is new with TC-891 and holds three
``kind: upstream-sample`` entries adapted from files of the pinned ``aspose-tex-foss`` repository (MIT):
a Plain TeX document built from its ``testdata/e2e`` fixtures, an ``\\input`` program after
``tests/test_format_loader.py`` and a message-and-logging program after ``tests/test_io_primitives.py``.
This module proves they are well-formed, tied to the chart's pinned commit, use only symbols that resolve in
the pilot's extraction, write only files they name relative to their own run directory, and print and assert
what they did. Whether they run is decided by the ingestion verifier, never here: nothing in this file imports
``aspose_tex``, runs an example, or reaches a network.

Every rule and constant is imported from ``foss_mcp.indexing.authored_examples`` rather than retyped.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
import yaml

import infra.build_chunks as build_chunks
from foss_mcp.indexing.authored_examples import (
    FORBIDDEN_CODE_PATTERNS,
    LANGUAGE_BY_PLATFORM,
    SIDECAR_NAME,
    load_authored_examples,
    validate_authored_examples,
)
from foss_mcp.indexing.example_candidates import (
    CandidateExample,
    extract_candidate_examples,
    normalised_code_sha256,
)
from foss_mcp.normalization.citation import qualified_symbol_index_from_api_surface

PILOT = "tex_python"

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
SIDECAR = FIXTURES / "furnished" / PILOT / SIDECAR_NAME
PAGE = FIXTURES / "furnished" / PILOT / "pages" / "_index.md"
API_SURFACE = FIXTURES / PILOT / "api_surface.json"
CHART_VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"

EXPECTED_SOURCES = {
    "Typeset math, tables and footnotes with Plain TeX": "testdata/e2e/owner_table.tex",
    "Include another TeX file with \\input from a search folder": "tests/test_format_loader.py",
    "Collect TeX run messages and aspose_tex log records": "tests/test_io_primitives.py",
}
EXPECTED_EXAMPLES = len(EXPECTED_SOURCES)
EXAMPLE_INDEXES = list(range(EXPECTED_EXAMPLES))

_IMPORT_RE = re.compile(r"(?m)^[ \t]*(?:import\s+([^\s#]+)|from\s+([^\s#]+)\s+import\b)")


def _pilot_library() -> dict:
    values = yaml.safe_load(CHART_VALUES.read_text(encoding="utf-8"))
    for pilot in values["ingestion"]["pilots"]:
        if f"{pilot['family']}_{pilot['platform']}" == PILOT:
            return pilot["library"]
    raise AssertionError(f"{PILOT} is not a pilot in values.yaml")


def _api_types() -> list[dict]:
    return json.loads(API_SURFACE.read_text(encoding="utf-8"))["types"]


def _document() -> dict:
    return yaml.safe_load(SIDECAR.read_bytes().decode("utf-8"))


def _example(index: int) -> dict:
    return _document()["examples"][index]


def _candidates() -> tuple[CandidateExample, ...]:
    library = _pilot_library()
    return load_authored_examples(
        SIDECAR,
        pilot=PILOT,
        library_platform=library["platform"],
        library_commit=library["commit"],
        api_types=_api_types(),
    )


def test_the_sidecar_loads_and_yields_only_upstream_sample_candidates() -> None:
    candidates = _candidates()
    assert len(candidates) == EXPECTED_EXAMPLES
    assert {candidate.provenance for candidate in candidates} == {"upstream-sample"}
    assert {candidate.language for candidate in candidates} == {"python"}


def test_the_sidecar_header_matches_the_chart_pin() -> None:
    library = _pilot_library()
    document = _document()
    assert document["schema_version"] == 1
    assert document["pilot"] == PILOT
    assert document["library_repository"] == library["repository"]
    assert document["library_commit"] == library["commit"]
    assert document["language"] == LANGUAGE_BY_PLATFORM[library["platform"]]
    assert len(document["examples"]) == EXPECTED_EXAMPLES


def test_the_sidecar_has_no_validation_problems() -> None:
    library = _pilot_library()
    problems = validate_authored_examples(
        _document(),
        pilot=PILOT,
        library_platform=library["platform"],
        library_commit=library["commit"],
        api_types=_api_types(),
    )
    assert problems == []


def test_a_stale_commit_is_refused_by_the_validator() -> None:
    library = _pilot_library()
    document = _document()
    document["library_commit"] = "0" * 40
    problems = validate_authored_examples(
        document,
        pilot=PILOT,
        library_platform=library["platform"],
        library_commit=library["commit"],
        api_types=_api_types(),
    )
    assert any("rule 3" in problem for problem in problems), problems


def test_the_example_titles_are_unique_and_differ_from_every_readme_title() -> None:
    examples = _document()["examples"]
    titles = [example["title"] for example in examples]
    assert titles == list(EXPECTED_SOURCES)
    page = build_chunks._load_furnished_page(PAGE)
    readme_titles = {candidate.title for candidate in extract_candidate_examples(page)}
    readme_titles |= {
        candidate.title
        for candidate in extract_candidate_examples(page, platform=_pilot_library()["platform"])
    }
    assert readme_titles, "the committed page must carry at least one README candidate"
    assert not set(titles) & readme_titles
    for example in examples:
        assert len(example["symbols"]) >= 2, example["title"]
        assert len(example["title"].split()) <= 12, example["title"]


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_each_entry_names_its_upstream_file_at_the_pinned_commit(index: int) -> None:
    example = _example(index)
    assert example["kind"] == "upstream-sample"
    source = example["source"]
    assert source["path"] == EXPECTED_SOURCES[example["title"]]
    assert source["commit"] == _pilot_library()["commit"]
    assert source["license"] == "MIT"
    assert source["adaptation"].strip()


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_the_code_hash_matches(index: int) -> None:
    example = _example(index)
    assert example["code_sha256"] == normalised_code_sha256(example["code"])


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_every_declared_symbol_resolves_and_appears_in_the_code(index: int) -> None:
    example = _example(index)
    index_of_symbols = qualified_symbol_index_from_api_surface(_api_types())
    for symbol in example["symbols"]:
        assert index_of_symbols.declarations_for(symbol), f"{symbol} has no declaration in the api_surface"
        last_segment = symbol.rsplit(".", 1)[-1]
        assert re.search(rf"(?<![A-Za-z0-9_]){re.escape(last_segment)}(?![A-Za-z0-9_])", example["code"]), (
            f"{symbol} is not used in the code"
        )


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_no_forbidden_pattern_matches(index: int) -> None:
    code = _example(index)["code"]
    hits = [pattern.pattern for pattern in FORBIDDEN_CODE_PATTERNS if pattern.search(code)]
    assert hits == []


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_every_example_imports_only_the_library_and_the_standard_library(index: int) -> None:
    code = _example(index)["code"]
    modules = [module or package for module, package in _IMPORT_RE.findall(code)]
    assert any(module.startswith("aspose_tex") for module in modules), "imports nothing from aspose_tex"
    for module in modules:
        top_level = module.split(".", 1)[0]
        assert top_level == "aspose_tex" or top_level in sys.stdlib_module_names, (
            f"unexpected import: {module}"
        )


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_no_example_needs_a_test_harness_or_a_file_it_did_not_write(index: int) -> None:
    code = _example(index)["code"]
    for marker in ("unittest", "pytest", "tmp_path", "sys.path", "__file__", "testdata", "/home/", "C:\\\\"):
        assert marker not in code, marker


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_every_example_prints_and_asserts_real_output(index: int) -> None:
    code = _example(index)["code"]
    assert "print(" in code
    assert "assert " in code
