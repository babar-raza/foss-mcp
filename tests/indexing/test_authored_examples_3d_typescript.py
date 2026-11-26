"""Offline checks of the 3d/typescript authored-example sidecar (TC-756, REQ-G3-014).

``tests/fixtures/furnished/3d_typescript/authored_examples.yaml`` holds five minimal, labelled
examples written against the real public API of ``aspose-3d-foss/Aspose.3D-FOSS-for-TypeScript`` at
its pinned commit. The upstream repository ships no ``examples/`` directory, and its package
``main`` (``dist/index.js``) is never produced by the real build, so these examples import the built
output by its relative path ``./dist/aspose/threed`` exactly as the upstream README does. Each example
was compiled with the library's own TypeScript compiler and run with ``node`` against that pinned
build before being committed here (scene graph, UV layers, materials, transforms, triangulation,
light and camera entities). Every example deliberately avoids the export paths the upstream README
or this pilot's known-defect registry document as broken, and the barrel-unreachable classes listed in
``config/products/3d/typescript.yaml``.

TC-893 adds one ``kind: upstream-sample`` entry after the authored ones: a Collada export adapted from the
upstream ``tests/test_collada_exporter.test.ts`` (its output was read by an independent Collada reader). Collada
export is the only save path any example may take; the authored-only checks stay on the authored entries.

This file proves the sidecar is well-formed, labelled, tied to the pin's commit, and uses only
symbols that resolve in the pilot's own extraction. Whether an example compiles or runs is decided
later by the ingestion verifier, never here: nothing in this file imports the library, compiles or
runs an example, or reaches a network.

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
    CandidateExample,
    extract_candidate_examples,
    normalised_code_sha256,
)
from foss_mcp.normalization.citation import qualified_symbol_index_from_api_surface

PILOT = "3d_typescript"

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
FURNISHED = FIXTURES / "furnished" / PILOT
SIDECAR = FURNISHED / SIDECAR_NAME
PAGE = FURNISHED / "pages" / "_index.md"
API_SURFACE = FIXTURES / PILOT / "api_surface.json"
CHART_VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"

# TC-851: a sixth example restores an answer the TC-802 verifier rule removed (a README example that cannot run as written).
EXPECTED_AUTHORED_EXAMPLES = 6
EXPECTED_UPSTREAM_SAMPLES = 1  # TC-893
EXPECTED_EXAMPLES = EXPECTED_AUTHORED_EXAMPLES + EXPECTED_UPSTREAM_SAMPLES
EXAMPLE_NUMBERS = list(range(1, EXPECTED_EXAMPLES + 1))
AUTHORED_NUMBERS = list(range(1, EXPECTED_AUTHORED_EXAMPLES + 1))
UPSTREAM_NUMBERS = EXAMPLE_NUMBERS[EXPECTED_AUTHORED_EXAMPLES:]

# The barrel-unreachable classes named by config/products/3d/typescript.yaml's known_hazards.
UNREACHABLE_FROM_BARREL = ("Axis", "FbxElement", "FbxProperty")

_STATIC_MODULE_DECLARATION_RE = re.compile(
    r"""(?:^|(?<=;))[ \t\r\n]*(?P<kw>import|export)\b(?:[^'"`;]*?\bfrom)?\s*(?P<q>['"])(?P<spec>[^'"\n]+)(?P=q)[ \t]*;?""",
    re.MULTILINE,
)


def _pilot_library() -> dict:
    values = yaml.safe_load(CHART_VALUES.read_text(encoding="utf-8"))
    for pilot in values["ingestion"]["pilots"]:
        if f"{pilot['family']}_{pilot['platform']}" == PILOT:
            return pilot["library"]
    raise AssertionError(f"{PILOT} is not a pilot in values.yaml")


def _api_types() -> list[dict]:
    return json.loads(API_SURFACE.read_text(encoding="utf-8"))["types"]


def _document() -> dict:
    return yaml.safe_load(SIDECAR.read_text(encoding="utf-8"))


def _example(number: int) -> dict:
    return _document()["examples"][number - 1]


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


def test_the_sidecar_loads_and_yields_the_authored_and_the_adopted_upstream_sample_candidates() -> None:
    candidates = _candidates()
    assert len(candidates) == EXPECTED_EXAMPLES
    # the six authored entries come first, the adopted sample after them
    assert [candidate.provenance for candidate in candidates] == (
        ["authored"] * EXPECTED_AUTHORED_EXAMPLES + ["upstream-sample"] * EXPECTED_UPSTREAM_SAMPLES
    )
    assert {candidate.language for candidate in candidates} == {"typescript"}


def test_the_sidecar_header_matches_the_chart_pin() -> None:
    library = _pilot_library()
    document = _document()
    assert document["schema_version"] == 1
    assert document["pilot"] == PILOT
    assert document["library_repository"] == library["repository"]
    assert document["library_commit"] == library["commit"]
    assert re.fullmatch(r"[0-9a-f]{40}", document["library_commit"])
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


def test_the_example_titles_are_unique_and_each_has_at_least_two_symbols() -> None:
    examples = _document()["examples"]
    titles = [example["title"] for example in examples]
    assert len(set(titles)) == len(titles)
    for example in examples:
        assert len(example["symbols"]) >= 2, example["title"]


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_the_code_hash_matches(number: int) -> None:
    example = _example(number)
    assert example["code_sha256"] == normalised_code_sha256(example["code"])


@pytest.mark.parametrize("number", AUTHORED_NUMBERS)
def test_the_label_comment_is_the_first_non_blank_line(number: int) -> None:
    code = _example(number)["code"]
    first = next(line.strip() for line in code.splitlines() if line.strip())
    assert first.startswith("//")
    assert "Authored example" in first


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_every_declared_symbol_resolves_and_appears_in_the_code(number: int) -> None:
    example = _example(number)
    index = qualified_symbol_index_from_api_surface(_api_types())
    for symbol in example["symbols"]:
        assert index.declarations_for(symbol), f"{symbol} has no declaration in the api_surface"
        last_segment = symbol.rsplit(".", 1)[-1]
        assert re.search(rf"(?<![A-Za-z0-9_]){re.escape(last_segment)}(?![A-Za-z0-9_])", example["code"]), (
            f"{symbol} is not used in the code"
        )


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_no_forbidden_pattern_matches(number: int) -> None:
    code = _example(number)["code"]
    hits = [pattern.pattern for pattern in FORBIDDEN_CODE_PATTERNS if pattern.search(code)]
    assert hits == []


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_no_url_literal_has_a_non_reserved_host(number: int) -> None:
    # Every URL literal in these examples must point at a reserved placeholder host
    # (example.com/.org/.net or a .example/.test/.invalid suffix), never a real site.
    code = _example(number)["code"]
    for match in re.finditer(r"https?://([^\s/?#\"'<>`\\]*)", code):
        host = match.group(1).split(":", 1)[0].rstrip(".").lower()
        assert host.endswith((".example.com", "example.com", "example.org", "example.net")) or any(
            host.endswith(suffix) for suffix in (".example", ".test", ".invalid")
        ), f"non-reserved host in URL literal: {match.group(0)!r}"


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_the_title_differs_from_every_readme_candidate_title(number: int) -> None:
    assert _example(number)["title"] not in _readme_titles()


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_every_example_is_a_complete_program_that_calls_main(number: int) -> None:
    code = _example(number)["code"]
    assert re.search(r"\bfunction\s+main\s*\(", code), "no `main` function declared"
    assert re.search(r"(?<![.\w])main\s*\(\s*\)\s*;", code), "`main()` is never called"


@pytest.mark.parametrize("number", AUTHORED_NUMBERS)
def test_every_static_module_specifier_is_the_built_library_entry_path(number: int) -> None:
    # 3d/typescript's declared package entry (`dist/index.js`) is never produced by the real build, so
    # a package-name import cannot resolve. Every example imports the built output by the relative
    # path the upstream README uses, which the ingestion verifier's repository-root mode type-checks.
    code = _example(number)["code"]
    specifiers = [match.group("spec") for match in _STATIC_MODULE_DECLARATION_RE.finditer(code)]
    assert specifiers, "the example imports nothing"
    assert any(spec == "./dist/aspose/threed" for spec in specifiers)
    for spec in specifiers:
        assert spec.startswith("./dist/aspose/threed"), f"unexpected import specifier: {spec!r}"


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_no_example_imports_a_barrel_unreachable_class(number: int) -> None:
    code = _example(number)["code"]
    for name in UNREACHABLE_FROM_BARREL:
        assert not re.search(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])", code), name


@pytest.mark.parametrize("number", AUTHORED_NUMBERS)
def test_no_example_uses_an_export_or_file_round_trip_path(number: int) -> None:
    # The FOSS build's export paths are documented or observed as broken (STL writes vertex indices
    # rather than positions, OBJ and binary GLB export drop or fail, FBX save does not write), so no
    # example saves a scene or reopens a file. Each example works on the in-memory scene graph only.
    code = _example(number)["code"]
    assert not re.search(r"\.(?:save|saveToBuffer|open|openFromBuffer)\s*\(", code)


@pytest.mark.parametrize("number", UPSTREAM_NUMBERS)
def test_an_adopted_sample_imports_the_built_library_and_saves_only_collada(number: int) -> None:
    # Besides the built library it may import Node's ``fs`` to look at what it wrote; the only save path it takes is
    # Collada (STL, FBX, glTF and 3MF export are broken or invalid in this build) and it reopens nothing.
    code = _example(number)["code"]
    specifiers = [match.group("spec") for match in _STATIC_MODULE_DECLARATION_RE.finditer(code)]
    assert "./dist/aspose/threed" in specifiers
    for spec in specifiers:
        assert spec == "fs" or spec.startswith("./dist/aspose/threed"), f"unexpected import: {spec!r}"
    assert not re.search(r"\.(?:saveToBuffer|open|openFromBuffer)\s*\(", code)
    saves = re.findall(r"\.save\s*\(([^;]*)\);", code)
    assert saves, "the adopted export sample saves nothing"
    for arguments in saves:
        assert "ColladaFormat.getInstance()" in arguments and ".dae'" in arguments, arguments


@pytest.mark.parametrize("number", EXAMPLE_NUMBERS)
def test_every_example_throws_on_an_unexpected_value_rather_than_only_logging(number: int) -> None:
    # Every example must actually check what it claims, not merely console.log it: each one was
    # compiled and run against the pinned build, and every assertion passed, before committing this.
    code = _example(number)["code"]
    assert "throw new Error(" in code
    assert "console.log(" in code
