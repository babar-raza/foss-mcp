"""G3/TC-904 (REQ-G3-010): the install answer carries what a caller needs to build what this server serves.

An independent run on 2026-11-26 followed the served recipes verbatim: every email/cpp and cells/cpp example failed
to compile, because the ingestion verifier adds compiler options no answer mentioned; the slides/cpp recipe compiled
a caller's ``assert`` calls out; and the 3d/typescript answer said the build writes ``dist/index.js``, which it does
not. Each expectation below was observed on 2026-11-26 by building the served answer at the pinned commit (C++: g++
13.3.0 and 14.2.0 with CMake 3.28.3; TypeScript: Node 22.23.3, TypeScript 5.9.3). These tests do not build anything: they
pin the served text, through the real sidecar loader and the server's own registry merge, to what was built.

The last tests cover the ingestion verifier's side: its consumer project is configured with
``-DCMAKE_BUILD_TYPE=Release`` (and slides/cpp's fetched miniz forces Release on its own), which put ``-DNDEBUG`` on
the candidate's compile line, so a run that exited 0 had checked none of the example's assertions. Observed on
2026-11-26 with g++ 14.2.0 at the pinned slides/cpp and cells/cpp commits: a candidate whose assert is false verified
without ``-UNDEBUG`` and does not verify with it, and every served example of both pilots verifies with it.

Offline and deterministic: no network, no compiler, no wall clock.
"""

from __future__ import annotations

import dataclasses
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from foss_mcp.indexing import example_verifier
from foss_mcp.indexing.example_verifier import cpp_compat_compile_options
from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.indexing.known_defects import load_known_defects
from foss_mcp.mcp.routing import DeploymentConfig, Scope
from foss_mcp.mcp.server import _wrap_get_product_reference
from foss_mcp.mcp.tools.get_product_reference import ProductReferenceInputs, ReferenceContent

REPO_ROOT = Path(__file__).resolve().parents[3]
MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
COMPOSE = REPO_ROOT / "docker-compose.yml"
README_LEAD = "The repository README's installation section"
GNU_GUARD = 'if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")'
KEEP_ASSERTS = "target_compile_options(foss_mcp_candidate PRIVATE -UNDEBUG)"

sys.path.insert(0, str(REPO_ROOT / "infra"))
from serve_http import _serving_product_reference_inputs  # noqa: E402

# family -> (the option line the pinned commit needs, the known-defect id that registers why).
NEEDED = {
    "cells": (
        'target_compile_options(aspose_cells_foss PRIVATE -Wno-error "SHELL:-include limits")',
        "CELLS-CPP-012",
    ),
    "email": ("target_compile_options(AsposeEmailFoss PUBLIC -Wno-changes-meaning)", "EMAIL-CPP-010"),
}
# Options the ingestion verifier passes that a caller's build was observed not to need: every served email/cpp
# example compiled and linked without "-include limits", and every served cells/cpp example without
# "-Wno-changes-meaning".
VERIFIER_OPTIONS_A_CALLER_DOES_NOT_NEED = {
    "cells": ("-Wno-changes-meaning",),
    "email": ("SHELL:-include limits",),
}


def _inputs(family: str, platform: str) -> ProductReferenceInputs:
    inputs = _serving_product_reference_inputs(MANIFESTS, DeploymentConfig(family=family, platform=platform))
    assert inputs is not None, (family, platform)
    return inputs


def _answer(inputs: ProductReferenceInputs, family: str, platform: str, section: str) -> ReferenceContent:
    tool = _wrap_get_product_reference(
        inputs, GenerationManifestStore(MANIFESTS), Scope(family=family, platform=platform)
    )
    result = tool(section=section)
    assert isinstance(result, ReferenceContent), (family, section, getattr(result, "reason", None))
    return result


def _install(family: str, platform: str = "cpp") -> ReferenceContent:
    return _answer(_inputs(family, platform), family, platform, "install")


def _generated(text: str) -> str:
    """The part of the answer this server wrote: everything before the quoted README section."""
    return text.split(README_LEAD)[0]


def _cmake_block(text: str) -> list[str]:
    blocks = re.findall(r"```cmake\n(.*?)```", _generated(text), re.DOTALL)
    assert len(blocks) == 1, blocks
    return blocks[0].splitlines()


@pytest.mark.parametrize("family", sorted(NEEDED))
def test_the_recipe_carries_the_option_between_fetching_and_linking(family: str) -> None:
    lines = _cmake_block(_install(family).text)
    option, _ = NEEDED[family]

    fetched = next(i for i, line in enumerate(lines) if line.startswith("FetchContent_MakeAvailable("))
    linked = next(i for i, line in enumerate(lines) if line.startswith("target_link_libraries(your_target"))
    assert lines[fetched + 1 : linked] == [GNU_GUARD, f"  {option}", "endif()"]


@pytest.mark.parametrize("family", sorted(NEEDED))
def test_one_sentence_after_the_recipe_says_why_and_names_the_registered_defect(family: str) -> None:
    generated = _generated(_install(family).text)
    after = generated.split("```cmake", 1)[1].split("```", 1)[1]
    sentence = next(line for line in after.splitlines() if line.startswith("Keep the GNU block"))
    _, defect_id = NEEDED[family]

    assert "upstream defect of this commit" in sentence
    assert "g++ 13.3 and 14.2" in sentence
    assert sentence.endswith(f"(known defect {defect_id}; see the limitations section).")


@pytest.mark.parametrize("family", sorted(NEEDED))
def test_the_named_defect_is_registered_at_the_served_commit_and_disclosed(family: str) -> None:
    inputs = _inputs(family, "cpp")
    _, defect_id = NEEDED[family]
    defect = {entry.id: entry for entry in load_known_defects(family, "cpp")}[defect_id]

    assert defect.subject.kind == "commit"
    assert defect.subject.refs == (inputs.source_ref,)
    assert defect.applies_to.package_versions == (inputs.source_ref,)
    assert defect.status == "open"
    limitations = _answer(inputs, family, "cpp", "limitations").text
    assert defect.summary in limitations
    assert NEEDED[family][0].split("(")[0] in defect.user_action


def _verifier_options() -> dict[str, tuple[str, ...]]:
    """family -> the compile options docker-compose.yml makes the ingestion verifier pass for each C++ pilot."""
    services = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]
    found: dict[str, tuple[str, ...]] = {}
    for family in ("cells", "email", "pdf", "slides"):
        tokens = shlex.split(services[f"ingest-{family}-cpp"]["command"][0])
        options: list[str] = []
        if "--library-cpp-compat" in tokens:
            names = tokens[tokens.index("--library-cpp-compat") + 1].split(",")
            options.extend(cpp_compat_compile_options(names))
        if (
            "--library-cpp-warnings" in tokens
            and tokens[tokens.index("--library-cpp-warnings") + 1] == "relaxed"
        ):
            options.append("-Wno-error")
        found[family] = tuple(options)
    return found


@pytest.mark.parametrize("family", ["cells", "email", "pdf", "slides"])
def test_no_compiler_option_of_the_verifier_is_left_out_of_a_recipe_that_needs_it(family: str) -> None:
    """A new verifier switch must reach the served recipe, or be recorded here as observed not to be needed."""
    generated = _generated(_install(family).text)
    missing = [
        option
        for option in _verifier_options()[family]
        if option not in generated and option not in VERIFIER_OPTIONS_A_CALLER_DOES_NOT_NEED.get(family, ())
    ]

    assert missing == [], (family, missing)


@pytest.mark.parametrize("family", sorted(NEEDED))
def test_the_option_is_not_claimed_for_another_commit(family: str) -> None:
    inputs = dataclasses.replace(_inputs(family, "cpp"), source_ref="0" * 40, drift=None)
    result = _answer(inputs, family, "cpp", "install")

    assert "FetchContent_MakeAvailable(" in result.text
    assert "target_compile_options(" not in _generated(result.text)
    assert "known defect" not in _generated(result.text)


def test_cells_short_fetchcontent_hint_points_at_the_options() -> None:
    inputs = _inputs("cells", "cpp")
    for section in ("install", "compatibility"):
        notice = _answer(inputs, "cells", "cpp", section).notice or ""
        assert "This commit also needs the compiler options the install section lists." in notice, section
    slides = _answer(_inputs("slides", "cpp"), "slides", "cpp", "install").notice or ""
    assert "FetchContent_Declare(<name>" in slides
    assert "also needs the compiler options" not in slides


def test_slides_recipe_says_asserts_are_compiled_out_and_how_to_keep_them() -> None:
    text = _install("slides").text
    note = next(
        line for line in _generated(text).splitlines() if line.startswith("What you get with this recipe")
    )

    assert "miniz" in note and "-O3 -DNDEBUG" in note and "assert() checks nothing" in note
    assert "target_compile_options(your_target PRIVATE -UNDEBUG)" in note
    assert "-DCMAKE_BUILD_TYPE=Debug" in note
    # The recipe itself changes nothing in the caller's build: it states what the caller gets.
    assert not any("target_compile_options" in line for line in _cmake_block(text))


def test_pdf_recipe_needs_no_added_option() -> None:
    """pdf/cpp's standalone build, install and find_package route built every served example as written."""
    generated = _generated(_install("pdf").text)

    assert "find_package(aspose_pdf_foss 1.0 CONFIG REQUIRED)" in generated
    assert "target_compile_options(" not in generated
    assert "known defect" not in generated


def test_3d_typescript_states_where_the_build_writes_and_what_cannot_be_imported() -> None:
    text = _install("3d", "typescript").text
    generated = _generated(text)

    assert "The build writes the library to dist/aspose/threed/" in generated
    assert "does not write dist/index.js" in generated
    assert "require('@aspose/3d')" in generated and "fail" in generated
    assert "The build writes the package entry point" not in text
    assert "import from './dist/aspose/threed'" in generated
    assert "run npx tsc your-file.ts, then node your-file.js" in generated
    assert "'@aspose/3d/dist/aspose/threed'" in generated


def test_3d_typescript_examples_import_the_path_the_answer_gives() -> None:
    store = GenerationManifestStore(MANIFESTS)
    key = "3d::typescript::self_extracted"
    active = store.read_active(key)
    assert active is not None
    documents = store.read_generation(key, active).payload["lexical_index"]["documents"]
    imports = {
        target
        for document in documents.values()
        if "\nExample:\n" in document["text"]
        for target in re.findall(r"^import [^\n]*? from '([^']+)';", document["text"], re.MULTILINE)
    }

    imports -= {"fs"}  # Node's own module
    assert imports, "no served 3d/typescript example imports the library"
    assert all(target.startswith("./dist/aspose/threed") for target in imports), imports


def test_3d_typescript_correction_is_not_claimed_for_another_commit() -> None:
    inputs = dataclasses.replace(_inputs("3d", "typescript"), source_ref="0" * 40)
    text = _answer(inputs, "3d", "typescript", "install").text

    assert "dist/aspose/threed/ and does not write" not in text
    assert "The build writes the package entry point dist/index.js" in text


def test_another_typescript_package_keeps_the_manifest_derived_steps() -> None:
    """pdf/typescript really writes its declared entry point; its answer is not touched."""
    text = _install("pdf", "typescript").text

    assert "The build writes the package entry point dist/index.js (package.json main)" in text
    assert "does not write" not in text


@pytest.mark.parametrize(
    ("source_subdir", "target", "relax"),
    [
        ("Aspose.Cells.Foss.Cpp", "aspose_cells_foss", True),
        (None, "AsposeSlidesFoss", False),
        (None, "AsposeEmailFoss", False),
    ],
)
def test_the_prepared_verifier_project_undefines_ndebug_for_the_candidate_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, source_subdir: str | None, target: str, relax: bool
) -> None:
    def fake_clone(repository: str, commit: str, workdir: Path) -> None:
        (workdir / source_subdir if source_subdir else workdir).mkdir(parents=True, exist_ok=True)

    def fake_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(example_verifier.shutil, "which", lambda name, *args, **kwargs: f"/usr/bin/{name}")
    monkeypatch.setattr(example_verifier, "_clone_pinned_commit", fake_clone)
    monkeypatch.setattr(example_verifier.subprocess, "run", fake_run)

    example_verifier.prepare_cpp_library_linux(
        "o/r", "0" * 40, tmp_path, source_subdir=source_subdir, target=target, relax_warnings=relax
    )

    lines = (tmp_path / "_foss_mcp_consumer" / "CMakeLists.txt").read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if "NDEBUG" in line] == [KEEP_ASSERTS]
    assert lines.index(KEEP_ASSERTS) > lines.index("add_executable(foss_mcp_candidate candidate.cpp)")


def test_the_verifier_project_writer_adds_the_option_only_when_asked(tmp_path: Path) -> None:
    library = tmp_path / "lib"
    library.mkdir()

    example_verifier._write_cpp_consumer_project(tmp_path / "plain", library, "tgt", False)
    example_verifier._write_cpp_consumer_project(tmp_path / "kept", library, "tgt", False, keep_asserts=True)

    plain = (tmp_path / "plain" / "CMakeLists.txt").read_text(encoding="utf-8").splitlines()
    kept = (tmp_path / "kept" / "CMakeLists.txt").read_text(encoding="utf-8").splitlines()
    assert [line for line in kept if line not in plain] == [KEEP_ASSERTS]
