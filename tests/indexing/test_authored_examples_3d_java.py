"""Offline checks of the 3d/java sidecar and of its union with the built-in examples (TC-878, REQ-G3-014).

3d/java carries two authored STL examples in ``foss_mcp.indexing.authored_examples`` (TC-565) and, since TC-878,
a sidecar ``tests/fixtures/furnished/3d_java/authored_examples.yaml`` of six upstream samples adapted from the
repository's own tests (``src/test/java/com/aspose/threed/``) at the pinned commit. The build publishes both:
the two built-ins first, then the sidecar entries, validated as one document. Every adopted program was compiled
and run by its author with the product's own java verifier, against the pinned source and against the published
``org.aspose:aspose-3d-foss:26.5.0`` jar, and printed the same result on both. For that reason none of them relies
on STL export (the published jar discards the geometry, 3D-JAVA-002 and 3D-JAVA-003) or on a type the published
jar does not contain (3D-JAVA-001).

Whether the examples compile or run is decided by the ingestion verifier, never here: nothing in this file imports
the library, compiles, runs an example, or reaches a network.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pytest
import yaml

import infra.build_chunks as build_chunks
from foss_mcp.indexing.authored_examples import (
    FORBIDDEN_CODE_PATTERNS,
    KIND_UPSTREAM_SAMPLE,
    LANGUAGE_BY_PLATFORM,
    SIDECAR_NAME,
    AuthoredExamplesError,
    builtin_authored_document,
    load_authored_examples,
    load_authored_examples_with_builtin,
    validate_authored_examples,
)
from foss_mcp.indexing.example_candidates import (
    CandidateExample,
    extract_candidate_examples,
    normalised_code_sha256,
)
from foss_mcp.normalization.citation import qualified_symbol_index_from_api_surface

PILOT = "3d_java"
COMMIT = "3d2ed6be91f5abdd1c52ecbcfa192719883cb1b3"

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
SIDECAR = FIXTURES / "furnished" / PILOT / SIDECAR_NAME
PAGE = FIXTURES / "furnished" / PILOT / "pages" / "_index.md"
API_SURFACE = FIXTURES / PILOT / "api_surface.json"
CHART_VALUES = REPO_ROOT / "infra" / "helm" / "foss-mcp" / "values.yaml"
KNOWN_DEFECTS = REPO_ROOT / "config" / "known_defects" / "3d__java.yaml"
BUILD_CHUNKS_SOURCE = REPO_ROOT / "infra" / "build_chunks.py"

BUILTIN_TITLES = ("Save a box mesh as an STL file", "Save a sphere mesh as an ASCII STL file")
SAMPLE_TITLES = (
    "Build a scene from a primitive mesh and read it back",
    "Define a NURBS curve's control data and read it back",
    "Detect the STL format of a file stream and load its mesh",
    "Attach a named child node and set translation and scaling",
    "Assign Lambert and Phong materials to nodes and read properties back",
    "Add two vectors and compute dot and cross products",
)
SAMPLE_NUMBERS = list(range(len(SAMPLE_TITLES)))
_SOURCE_PATH = re.compile(r"src/test/java/com/aspose/threed/[A-Za-z0-9]+Tests?\.java")
_IMPORT_LINE_RE = re.compile(r"(?m)^import\s+([^;]+);")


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


def _sample(number: int) -> dict:
    return _document()["examples"][number]


def _rules() -> dict:
    return {
        "pilot": PILOT,
        "library_platform": "java",
        "library_commit": COMMIT,
        "api_types": _api_types(),
    }


def _union() -> tuple[CandidateExample, ...]:
    return load_authored_examples_with_builtin(SIDECAR, **_rules())


def _args(pilot_dir: Path, commit: str = COMMIT) -> argparse.Namespace:
    return argparse.Namespace(
        furnished_page=pilot_dir / "pages" / "_index.md",
        api_surface=API_SURFACE,
        library_platform="java",
        library_commit=commit,
    )


def _pilot_dir(root: Path, document: dict) -> Path:
    """A temporary pilot directory named like the real one, holding ``document`` as its sidecar."""
    pilot_dir = root / PILOT
    (pilot_dir / "pages").mkdir(parents=True)
    (pilot_dir / "pages" / "_index.md").write_text("---\ntitle: x\n---\n", encoding="utf-8")
    (pilot_dir / SIDECAR_NAME).write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
    return pilot_dir


def _authored(title: str, code: str) -> dict:
    return {
        "title": title,
        "description": "d",
        "symbols": ["Scene"],
        "code": code,
        "code_sha256": normalised_code_sha256(code),
    }


def _authored_code(number: int) -> str:
    return f"// Authored example: scene {number}\nScene scene{number} = new Scene();\n"


def test_the_sidecar_header_matches_the_chart_pin() -> None:
    library = _pilot_library()
    document = _document()
    assert document["schema_version"] == 1
    assert document["pilot"] == PILOT
    assert document["library_repository"] == library["repository"]
    assert document["library_commit"] == library["commit"] == COMMIT
    assert document["language"] == LANGUAGE_BY_PLATFORM[library["platform"]]


def test_the_sidecar_holds_exactly_the_six_adopted_upstream_samples() -> None:
    document = _document()
    assert [example["title"] for example in document["examples"]] == list(SAMPLE_TITLES)
    assert {example["kind"] for example in document["examples"]} == {KIND_UPSTREAM_SAMPLE}
    assert validate_authored_examples(document, **_rules()) == []
    candidates = load_authored_examples(SIDECAR, **_rules())
    assert [candidate.provenance for candidate in candidates] == [KIND_UPSTREAM_SAMPLE] * 6


def test_the_union_is_the_two_built_in_stl_examples_first_then_the_six_samples() -> None:
    candidates = _union()
    assert [candidate.title for candidate in candidates] == [*BUILTIN_TITLES, *SAMPLE_TITLES]
    assert [candidate.provenance for candidate in candidates] == ["authored"] * 2 + [KIND_UPSTREAM_SAMPLE] * 6
    assert len({candidate.code_sha256 for candidate in candidates}) == len(candidates)


def test_the_two_stl_examples_are_the_built_in_programs_unchanged() -> None:
    built_in = builtin_authored_document(PILOT)["examples"]
    assert [example["title"] for example in built_in] == list(BUILTIN_TITLES)
    for candidate, example in zip(_union(), built_in, strict=False):
        assert candidate.code == example["code"].strip()
        assert ".toMesh()" in candidate.code and ".stl" in candidate.code


def test_build_chunks_loads_the_union_for_the_committed_pilot_files() -> None:
    loaded = build_chunks._load_authored_candidates(_args(SIDECAR.parent))
    assert [candidate.title for candidate in loaded] == [*BUILTIN_TITLES, *SAMPLE_TITLES]


def test_the_production_entrypoint_calls_the_union_loader() -> None:
    """AGENTS.md (integration and liveness): the call site is in the real entrypoint, not only in a test."""
    source = BUILD_CHUNKS_SOURCE.read_text(encoding="utf-8")
    assert "return load_authored_examples_with_builtin(sidecar, pilot=pilot, **rules)" in source
    assert "authored = _load_authored_candidates(args)" in source
    assert "extract_candidate_supply(page, platform, authored=authored)" in source


def test_an_invalid_sidecar_keeps_the_built_in_examples_and_publishes_none_of_its_own(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = _document()
    document["examples"][0]["code_sha256"] = "0" * 64
    loaded = build_chunks._load_authored_candidates(_args(_pilot_dir(tmp_path, document)))
    assert [candidate.title for candidate in loaded] == list(BUILTIN_TITLES)
    assert "authored examples ignored: " in capsys.readouterr().out


def test_an_unreadable_sidecar_keeps_the_built_in_examples(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pilot_dir = _pilot_dir(tmp_path, _document())
    (pilot_dir / SIDECAR_NAME).write_text("examples: [", encoding="utf-8")
    loaded = build_chunks._load_authored_candidates(_args(pilot_dir))
    assert [candidate.title for candidate in loaded] == list(BUILTIN_TITLES)
    assert "is not valid YAML" in capsys.readouterr().out


def test_a_moved_commit_publishes_neither_the_built_ins_nor_the_samples(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert build_chunks._load_authored_candidates(_args(SIDECAR.parent, "e" * 40)) == ()
    assert "authored examples ignored: " in capsys.readouterr().out


def test_a_sidecar_title_that_repeats_a_built_in_title_is_rejected(tmp_path: Path) -> None:
    document = _document()
    document["examples"][0]["title"] = BUILTIN_TITLES[0]
    pilot_dir = _pilot_dir(tmp_path, document)
    assert validate_authored_examples(document, **_rules()) == []  # valid on its own
    with pytest.raises(AuthoredExamplesError, match="not unique"):
        load_authored_examples_with_builtin(pilot_dir / SIDECAR_NAME, **_rules())


@pytest.mark.parametrize("kind", [KIND_UPSTREAM_SAMPLE, "authored"])
def test_a_sidecar_program_that_repeats_a_built_in_program_is_rejected(tmp_path: Path, kind: str) -> None:
    built_in = builtin_authored_document(PILOT)["examples"][0]
    document = _document()
    if kind == "authored":
        document["examples"] = [dict(built_in, title="The same program under another title")]
    else:
        document["examples"][0].update(
            code=built_in["code"], code_sha256=built_in["code_sha256"], symbols=built_in["symbols"]
        )
    pilot_dir = _pilot_dir(tmp_path, document)
    assert validate_authored_examples(document, **_rules()) == []  # valid on its own
    with pytest.raises(AuthoredExamplesError, match="rule 9"):
        load_authored_examples_with_builtin(pilot_dir / SIDECAR_NAME, **_rules())


@pytest.mark.parametrize(("own", "accepted"), [(4, True), (5, False)])
def test_the_authored_cap_counts_the_built_ins_and_the_sidecar_together(
    tmp_path: Path, own: int, accepted: bool
) -> None:
    document = _document()
    document["examples"] = [_authored(f"Own example {n}", _authored_code(n)) for n in range(own)]
    pilot_dir = _pilot_dir(tmp_path, document)
    assert validate_authored_examples(document, **_rules()) == []  # valid on its own
    if accepted:
        loaded = load_authored_examples_with_builtin(pilot_dir / SIDECAR_NAME, **_rules())
        assert len(loaded) == 2 + own
    else:
        with pytest.raises(AuthoredExamplesError, match="at most 6 items|1 to 6 items"):
            load_authored_examples_with_builtin(pilot_dir / SIDECAR_NAME, **_rules())


def test_an_empty_sidecar_is_rejected_even_though_the_union_would_not_be_empty(tmp_path: Path) -> None:
    document = dict(_document(), examples=[])
    with pytest.raises(AuthoredExamplesError, match="1 to 6 items"):
        load_authored_examples_with_builtin(_pilot_dir(tmp_path, document) / SIDECAR_NAME, **_rules())


def test_a_pilot_without_built_in_examples_has_no_union() -> None:
    with pytest.raises(KeyError):
        load_authored_examples_with_builtin(SIDECAR, **dict(_rules(), pilot="slides_java"))


@pytest.mark.parametrize("number", SAMPLE_NUMBERS)
def test_every_sample_names_its_upstream_test_file_and_adaptation(number: int) -> None:
    source = _sample(number)["source"]
    assert set(source) == {"path", "commit", "license", "adaptation"}
    assert _SOURCE_PATH.fullmatch(source["path"]), source["path"]
    assert source["commit"] == COMMIT
    assert source["license"] == "MIT"
    assert source["adaptation"].strip()


@pytest.mark.parametrize("number", SAMPLE_NUMBERS)
def test_every_declared_symbol_resolves_and_appears_in_the_code(number: int) -> None:
    sample = _sample(number)
    index = qualified_symbol_index_from_api_surface(_api_types())
    for symbol in sample["symbols"]:
        assert index.declarations_for(symbol), f"{symbol} has no declaration in the api_surface"
        last_segment = symbol.rsplit(".", 1)[-1]
        assert re.search(rf"(?<![A-Za-z0-9_]){re.escape(last_segment)}(?![A-Za-z0-9_])", sample["code"]), (
            f"{symbol} is not used in the code"
        )


@pytest.mark.parametrize("number", SAMPLE_NUMBERS)
def test_every_sample_is_a_complete_program_that_prints_and_checks_its_result(number: int) -> None:
    sample = _sample(number)
    code = sample["code"]
    assert sample["code_sha256"] == normalised_code_sha256(code)
    assert re.search(r"public class \w+ \{", code)
    assert "public static void main(" in code
    assert "System.out.println(" in code
    assert "throw new AssertionError(" in code
    imports = [match.group(1).strip() for match in _IMPORT_LINE_RE.finditer(code)]
    assert any(name.startswith("com.aspose.threed.") for name in imports)
    for name in imports:
        assert name.startswith(("com.aspose.threed.", "java.")), name
    assert not [pattern.pattern for pattern in FORBIDDEN_CODE_PATTERNS if pattern.search(code)]
    for scaffolding in ("@Test", "assertEquals", "assertNotNull", "org.junit", "testdata"):
        assert scaffolding not in code, scaffolding


@pytest.mark.parametrize("number", SAMPLE_NUMBERS)
def test_no_sample_depends_on_what_the_published_jar_does_not_do(number: int) -> None:
    """STL export loses the geometry on the published jar and its rendering types are absent from it."""
    code = _sample(number)["code"]
    assert ".save(" not in code
    defects = yaml.safe_load(KNOWN_DEFECTS.read_text(encoding="utf-8"))["defects"]
    (absent,) = [defect for defect in defects if defect["id"] == "3D-JAVA-001"]
    for ref in absent["subject"]["refs"]:
        assert not re.search(rf"\b{re.escape(ref.rsplit('.', 1)[-1])}\b", code), ref


def test_no_title_repeats_a_readme_candidate_title() -> None:
    page = build_chunks._load_furnished_page(PAGE)
    titles = {candidate.title.lower() for candidate in extract_candidate_examples(page)}
    titles |= {candidate.title.lower() for candidate in extract_candidate_examples(page, platform="java")}
    assert titles
    for title in (*BUILTIN_TITLES, *SAMPLE_TITLES):
        assert title.lower() not in titles, title
        assert len(title.split()) <= 12, title
