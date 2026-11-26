"""Offline checks of the pdf/cpp authored-example sidecar (TC-742, REQ-G3-014).

``tests/fixtures/furnished/pdf_cpp/authored_examples.yaml`` holds six minimal, labelled
examples written against the real public API of ``aspose_pdf_foss`` at the pinned commit
(``aspose-pdf-foss/Aspose.PDF-FOSS-for-Cpp``). The real upstream repository's own ``examples/``
directory carries roughly a dozen real programs that each open an *existing* input PDF by path
(none is bundled here), so every example below instead builds its own document from scratch,
saves it, reopens the saved file as a fresh ``Document``, and reads the result back through a
distinct part of the public surface: positioned text via ``TextFragmentAbsorber``, an AcroForm
``TextBoxField``/``CheckboxField`` pair via ``Form::Fields()``, a ``HighlightAnnotation`` via
``Page::Annotations()``, a bookmark via ``Document::Outlines()``, and AES-256 encryption via
``Document::Encrypt``/the password-taking ``Document`` constructor.

This file proves the six are well-formed, labelled, tied to the chart's pinned commit and use
only symbols that resolve in the pilot's extraction. Whether they compile or run is decided later
by the ingestion verifier, never here: nothing in this file imports the library, compiles a
translation unit, runs an example, or reaches a network.

TC-877 adds 3 ``kind: upstream-sample`` entries adapted from the ``examples/*.cpp`` programs of the pinned repository.
Their own test is tests/deploy/test_adopted_samples_877.py. They carry a ``source`` block instead of the
``Authored example`` header, so only the rules about that header and the authored save,
reload and ``assert`` style are scoped to the authored entries; every other rule here holds for all of them.

Every rule and constant is imported from ``foss_mcp.indexing.authored_examples`` rather than
retyped.
"""

from __future__ import annotations

import json
import re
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
    extract_candidate_examples,
    normalised_code_sha256,
)
from foss_mcp.normalization.citation import qualified_symbol_index_from_api_surface

PILOT = "pdf_cpp"

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
SIDECAR = FIXTURES / "furnished" / PILOT / SIDECAR_NAME
PAGE = FIXTURES / "furnished" / PILOT / "pages" / "_index.md"
API_SURFACE = FIXTURES / PILOT / "api_surface.json"
CHART_VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"

EXPECTED_AUTHORED_EXAMPLES = 6
EXPECTED_UPSTREAM_SAMPLES = 10  # TC-877 (3), TC-893 (7)
EXPECTED_EXAMPLES = EXPECTED_AUTHORED_EXAMPLES + EXPECTED_UPSTREAM_SAMPLES
EXAMPLE_INDEXES = list(range(EXPECTED_EXAMPLES))
AUTHORED_INDEXES = list(range(EXPECTED_AUTHORED_EXAMPLES))

_INCLUDE_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.MULTILINE)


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


def _load() -> tuple:
    library = _pilot_library()
    return load_authored_examples(
        SIDECAR,
        pilot=PILOT,
        library_platform=library["platform"],
        library_commit=library["commit"],
        api_types=_api_types(),
    )


def _readme_titles() -> set[str]:
    page = build_chunks._load_furnished_page(PAGE)
    library = _pilot_library()
    titles = {candidate.title for candidate in extract_candidate_examples(page)}
    titles |= {
        candidate.title for candidate in extract_candidate_examples(page, platform=library["platform"])
    }
    return titles


def test_the_sidecar_loads_as_the_authored_and_the_adopted_upstream_sample_candidates() -> None:
    candidates = _load()
    assert len(candidates) == EXPECTED_EXAMPLES
    # the authored entries come first, the adopted samples after them
    assert [candidate.provenance for candidate in candidates] == (
        ["authored"] * EXPECTED_AUTHORED_EXAMPLES + ["upstream-sample"] * EXPECTED_UPSTREAM_SAMPLES
    )
    assert {candidate.language for candidate in candidates} == {"cpp"}


def test_the_sidecar_is_tied_to_the_charts_pinned_library() -> None:
    library = _pilot_library()
    document = _document()
    assert document["schema_version"] == 1
    assert document["pilot"] == PILOT
    assert document["library_repository"] == library["repository"]
    assert document["library_commit"] == library["commit"]
    assert document["language"] == LANGUAGE_BY_PLATFORM[library["platform"]]
    assert len(document["examples"]) == EXPECTED_EXAMPLES


def test_the_sidecar_has_no_validation_problem() -> None:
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


def test_titles_are_unique_and_differ_from_every_readme_title() -> None:
    titles = [example["title"] for example in _document()["examples"]]
    assert len(set(titles)) == EXPECTED_EXAMPLES
    readme_titles = _readme_titles()
    assert readme_titles, "the committed page must carry at least one README candidate"
    assert not set(titles) & readme_titles
    for title in titles:
        assert len(title.split()) <= 12, title


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_the_code_hash_matches(index: int) -> None:
    example = _document()["examples"][index]
    assert example["code_sha256"] == normalised_code_sha256(example["code"])


@pytest.mark.parametrize("index", AUTHORED_INDEXES)
def test_the_label_comment_is_the_first_non_blank_line(index: int) -> None:
    code = _document()["examples"][index]["code"]
    first = next(line.strip() for line in code.splitlines() if line.strip())
    assert first.startswith("//")
    assert "Authored example" in first


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_every_declared_symbol_resolves_and_appears_in_the_code(index: int) -> None:
    example = _document()["examples"][index]
    symbols = example["symbols"]
    assert len(symbols) >= 2
    symbol_index = qualified_symbol_index_from_api_surface(_api_types())
    for symbol in symbols:
        assert symbol_index.declarations_for(symbol), f"{symbol} has no declaration in the api_surface"
        last = symbol.rsplit(".", 1)[-1]
        assert re.search(rf"(?<![A-Za-z0-9_]){re.escape(last)}(?![A-Za-z0-9_])", example["code"]), symbol


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_no_forbidden_pattern_matches(index: int) -> None:
    code = _document()["examples"][index]["code"]
    matched = [pattern.pattern for pattern in FORBIDDEN_CODE_PATTERNS if pattern.search(code)]
    assert matched == []


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_the_program_has_main_and_includes_at_least_one_library_header(index: int) -> None:
    code = _document()["examples"][index]["code"]
    assert "int main(" in code
    includes = _INCLUDE_RE.findall(code)
    assert includes, "an example must include at least one header"
    library_includes = [path for _delimiter, path in includes if path.startswith("aspose/pdf/")]
    assert library_includes, f"no #include names a header under aspose/pdf/: {includes}"


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_every_example_prints_its_result(index: int) -> None:
    assert "std::cout" in _document()["examples"][index]["code"]


@pytest.mark.parametrize("index", AUTHORED_INDEXES)
def test_every_example_builds_its_own_document_from_scratch_and_saves_before_reloading(index: int) -> None:
    # None of the real upstream examples/*.cpp programs are self-contained (every one of them
    # takes an existing input PDF by path via argv, and no such fixture file is bundled here), so
    # every authored example instead builds its own `Document doc;` from scratch and must save it
    # before any later `Document ...(path` reload can possibly succeed.
    code = _document()["examples"][index]["code"]
    assert "Document doc;" in code
    assert "doc.Save(path)" in code
    save_index = code.index("doc.Save(path)")
    reload_match = re.search(r"Document\s+\w+\(path", code)
    assert reload_match, "every example reloads the file it just saved"
    assert reload_match.start() > save_index, "the reload must come after the save"


@pytest.mark.parametrize("index", AUTHORED_INDEXES)
def test_every_example_asserts_something_about_the_reloaded_state(index: int) -> None:
    # Every example is a save/reload round trip, so every one of them must assert on state read
    # back from the reloaded Document, not merely on state observed before Save() ran.
    code = _document()["examples"][index]["code"]
    assert code.count("assert(") >= 2


def test_every_symbol_across_all_examples_is_unique_within_its_own_example() -> None:
    for example in _document()["examples"]:
        symbols = example["symbols"]
        assert len(set(symbols)) == len(symbols), example["title"]
