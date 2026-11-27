"""Offline checks of the html/python authored-example sidecar (TC-765, REQ-G3-014).

``tests/fixtures/furnished/html_python/authored_examples.yaml`` holds five minimal, labelled
examples written against the real public API of ``aspose-html-foss`` at the pinned commit. The
pinned repository ships an ``examples/`` directory (``parse_and_update.py``,
``url_search_params.py``), but both scripts are already served, essentially verbatim, as the
furnished page's own "Quick Start" and "Work With URLs and Search Parameters" README candidates,
so this sidecar carries new examples derived from the library's public API surface instead of
repeating them: live DOM mutation tracking, token-list membership, a form-data snapshot, custom
event dispatch, and a dataset key round trip. Every example builds its DOM in memory only, with no
file, environment, process, network, or interactive-input access.

Each example was run against the pinned package by the ingestion verifier before it was
committed. Whether they run is decided again at build time by that same verifier, never here:
nothing in this file imports the library, runs an example, or reaches a network.

Every rule and constant is imported from ``foss_mcp.indexing.authored_examples`` rather than
retyped.

G3/TC-891 appends 6 entries (6 kind: upstream-sample) after the 5 described above. The rules
that fit only the earlier entries (their import list, temporary-file handling and the like) stay scoped to
``EXAMPLE_INDEXES``; the added entries have their own rules at the end of this module.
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

PILOT = "html_python"

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
FURNISHED = FIXTURES / "furnished"
SIDECAR = FURNISHED / PILOT / SIDECAR_NAME
PAGE = FURNISHED / PILOT / "pages" / "_index.md"
API_SURFACE = FIXTURES / "html_python" / "api_surface.json"
CHART_VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"

EXPECTED_AUTHORED_EXAMPLES = 5
EXPECTED_UPSTREAM_SAMPLES = 6  # TC-891
EXPECTED_EXAMPLES = EXPECTED_AUTHORED_EXAMPLES + EXPECTED_UPSTREAM_SAMPLES
# The entries that were there before TC-891 keep every rule below; the ones TC-891 added follow them.
EXAMPLE_INDEXES = list(range(5))
NEW_INDEXES = list(range(len(EXAMPLE_INDEXES), EXPECTED_EXAMPLES))
ALL_INDEXES = list(range(EXPECTED_EXAMPLES))
AUTHORED_INDEXES = [0, 1, 2, 3, 4]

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


def _readme_titles() -> set[str]:
    page = build_chunks._load_furnished_page(PAGE)
    platform = _pilot_library()["platform"]
    titles = {candidate.title for candidate in extract_candidate_examples(page)}
    titles |= {candidate.title for candidate in extract_candidate_examples(page, platform=platform)}
    return titles


def test_the_sidecar_loads_and_yields_the_authored_and_the_upstream_sample_candidates() -> None:
    candidates = _candidates()
    assert len(candidates) == EXPECTED_EXAMPLES
    provenances = [candidate.provenance for candidate in candidates]
    assert provenances.count("authored") == EXPECTED_AUTHORED_EXAMPLES
    assert provenances.count("upstream-sample") == EXPECTED_UPSTREAM_SAMPLES
    assert [i for i, kind in enumerate(provenances) if kind == "authored"] == AUTHORED_INDEXES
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
    assert len(set(titles)) == len(titles)
    readme_titles = _readme_titles()
    assert readme_titles, "the committed page must carry at least one README candidate"
    assert not set(titles) & readme_titles
    for example in examples:
        assert len(example["symbols"]) >= 2, example["title"]


# TC-765: this session closed a real, severe fleet-wide find_examples wrong-confident regression
# (docs/DECISION_LOG.md, 2026-11-10 through 2026-11-12 entries) caused by earlier authored-example
# titles sharing a common, generic domain noun with a real task query FOR THE SAME PILOT via
# title_anchored (relevance.py). html/python's own real task queries
# (tests/mcp/tools/test_round3_retrieval_corpus.py's h01-h09/h-h01/h-h02) use the words below as
# their distinctive terms (family "html" and platform "python" excluded, generic words excluded).
# None of these words may appear, as a whole word, in any authored title here - confirmed directly
# against the real ``distinctive_terms``/``title_anchored`` functions by this card's own worker,
# not merely asserted; see this card's own worker report for the full before/after
# ``find_examples`` simulation against a real baked-corpus copy.
_HTML_QUERY_COLLISION_WORDS = frozenset(
    {
        "parse",
        "page",
        "find",
        "element",
        "id",
        "css",
        "selector",
        "get",
        "text",
        "change",
        "attribute",
        "append",
        "new",
        "iterate",
        "child",
        "node",
        "read",
        "query",
        "string",
        "parameter",
        "url",
        "add",
        "remove",
        "class",
        "serialize",
        "document",
        "back",
        "paragraph",
        "tag",
        "parent",
    }
)
_TITLE_WORD_RE = re.compile(r"[A-Za-z0-9']+")


def test_no_title_shares_a_real_html_python_query_collision_word() -> None:
    examples = _document()["examples"]
    for example in examples:
        title_words = {word.lower() for word in _TITLE_WORD_RE.findall(example["title"])}
        hit = title_words & _HTML_QUERY_COLLISION_WORDS
        assert not hit, (
            f"{example['title']!r} shares collision word(s) {sorted(hit)} with a real html/python query"
        )


@pytest.mark.parametrize("index", ALL_INDEXES)
def test_the_code_hash_matches(index: int) -> None:
    example = _example(index)
    assert example["code_sha256"] == normalised_code_sha256(example["code"])


@pytest.mark.parametrize("index", AUTHORED_INDEXES)
def test_the_label_comment_is_the_first_non_blank_line(index: int) -> None:
    code = _example(index)["code"]
    first = next(line.strip() for line in code.splitlines() if line.strip())
    assert first.startswith("#")
    assert "Authored example" in first


@pytest.mark.parametrize("index", ALL_INDEXES)
def test_every_declared_symbol_resolves_and_appears_in_the_code(index: int) -> None:
    example = _example(index)
    index_of_symbols = qualified_symbol_index_from_api_surface(_api_types())
    for symbol in example["symbols"]:
        assert index_of_symbols.declarations_for(symbol), f"{symbol} has no declaration in the api_surface"
        last_segment = symbol.rsplit(".", 1)[-1]
        assert re.search(rf"(?<![A-Za-z0-9_]){re.escape(last_segment)}(?![A-Za-z0-9_])", example["code"]), (
            f"{symbol} is not used in the code"
        )


@pytest.mark.parametrize("index", ALL_INDEXES)
def test_no_forbidden_pattern_matches(index: int) -> None:
    code = _example(index)["code"]
    hits = [pattern.pattern for pattern in FORBIDDEN_CODE_PATTERNS if pattern.search(code)]
    assert hits == []


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_every_example_imports_from_the_pilots_own_package(index: int) -> None:
    code = _example(index)["code"]
    modules = [module or package for module, package in _IMPORT_RE.findall(code)]
    assert modules, "the example imports nothing"
    library_imports = [module for module in modules if module.startswith("aspose_html")]
    assert library_imports, "the example imports nothing from aspose_html"
    # Every other import is standard library; a third-party package would not resolve in the verifier's project.
    stdlib_modules: set[str] = set()
    for module in modules:
        top_level = module.split(".", 1)[0]
        assert module.startswith("aspose_html") or top_level in stdlib_modules, f"unexpected import: {module}"


@pytest.mark.parametrize("index", ALL_INDEXES)
def test_no_example_carries_unittest_or_sys_path_scaffolding(index: int) -> None:
    code = _example(index)["code"]
    assert "unittest" not in code
    assert "sys.path" not in code
    assert "self.assert" not in code
    assert "pytest" not in code
    assert "tmp_path" not in code


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_no_example_depends_on_a_file_that_does_not_exist(index: int) -> None:
    code = _example(index)["code"]
    # Every example builds its DOM in memory only - none of them saves to or reads from a file.
    assert ".save(" not in code
    assert "open(" not in code


@pytest.mark.parametrize("index", EXAMPLE_INDEXES)
def test_no_example_reaches_the_network(index: int) -> None:
    # html/python examples that fetch a live URL must not do so - a local/embedded HTML string or
    # fixture file only. None of these examples parses HTML or touches a URL at all; this pins that
    # choice directly rather than only relying on the shared FORBIDDEN_CODE_PATTERNS network checks.
    code = _example(index)["code"]
    assert "http://" not in code
    assert "https://" not in code


@pytest.mark.parametrize("index", EXAMPLE_INDEXES + NEW_INDEXES)
def test_every_example_prints_and_asserts_real_output(index: int) -> None:
    # Every example must observe (print) and check (assert) real output, not merely construct an
    # object and discard it.
    code = _example(index)["code"]
    assert "print(" in code
    assert "assert " in code


# --------------------------------------------------------------------------- the entries G3/TC-891 added

LIBRARY_PACKAGE = "aspose_html"
# Third-party packages an added example may import: only ones the library itself declares as a dependency.
DECLARED_EXTRAS: frozenset[str] = frozenset(())


@pytest.mark.parametrize("index", NEW_INDEXES)
def test_an_added_entry_is_a_pinned_upstream_sample_or_a_labelled_authored_example(index: int) -> None:
    example = _example(index)
    if example.get("kind") == "upstream-sample":
        source = example["source"]
        assert source["commit"] == _pilot_library()["commit"]
        assert source["license"] == "MIT"
        assert source["path"] and source["adaptation"].strip()
    else:
        assert "source" not in example
        assert index in AUTHORED_INDEXES


@pytest.mark.parametrize("index", NEW_INDEXES)
def test_an_added_example_imports_only_the_library_the_stdlib_and_declared_extras(index: int) -> None:
    code = _example(index)["code"]
    modules = [module or package for module, package in _IMPORT_RE.findall(code)]
    assert any(module.startswith(LIBRARY_PACKAGE) for module in modules), "imports nothing from the library"
    for module in modules:
        top_level = module.split(".", 1)[0]
        assert (
            module.startswith(LIBRARY_PACKAGE)
            or top_level in sys.stdlib_module_names
            or top_level in DECLARED_EXTRAS
        ), f"unexpected import: {module}"


@pytest.mark.parametrize("index", NEW_INDEXES)
def test_an_added_example_needs_no_test_harness_and_names_no_machine_path(index: int) -> None:
    code = _example(index)["code"]
    for marker in ("MY_DIR", "ARTIFACTS_DIR", "conftest", "__file__", "pytest", "tmp_path", "/home/", "C:\\"):
        assert marker not in code, marker
