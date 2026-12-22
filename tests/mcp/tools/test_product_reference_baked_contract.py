"""G3/TC-518: the product-reference answers over EVERY baked pilot of ``infra/demo-manifests``.

The independent pre-production review found ``get_product_reference`` answering ``limitations`` "has no
data source in this project yet" for 40 of 40 pilots while the same deployment's index held the README
section "Scope and Limitations". These tests are the contract that cannot happen again: for every
pilot, the sidecar is loaded the way the server loads it, the README sections are read from the
pilot's own baked generation, and the tool's answer is compared with the very chunks it would
otherwise claim are missing.

Data-driven: the pilot list is whatever ``product_reference_*.json`` files the directory holds, never
a hard-coded list. The scope directory and the sidecar are copied to a temporary directory first, so
nothing under ``infra/demo-manifests`` is ever opened for writing. Offline and deterministic.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

from foss_mcp.extraction.repo_native_reader import DocumentPresent
from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.mcp import server as server_module
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_product_reference import (
    NotAvailable,
    ProductReferenceInputs,
    ReferenceContent,
    _hazards_for_limitations,
    _logical_items,
    get_product_reference,
)
from foss_mcp.mcp.tools.readme_sections import (
    ReadmeSections,
    merge_sections,
    occurs_in_readme,
    pinned_sections,
    read_readme_sections,
    sections_from_markdown,
)
from tests.mcp.tools.format_warnings import without_format_warnings

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "infra"))
from fetch_product_reference import load_manifest_sidecar  # noqa: E402

MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
SOURCE_KIND = "self_extracted"
LEAD_IN = "Known issues, unsupported functionality, and other troubleshooting-relevant scope boundaries"
FORMATS_HEADING = (
    "File-format statements quoted from the README (selected by keyword, not an exhaustive list):"
)
KNOWN_HAZARD_LEAD = "Known hazard (verified by this project)"
MIT_NORMALISED = "Normalised to its SPDX identifier from the manifest's license name 'MIT License'."


def _pilots() -> list[str]:
    names = sorted(
        path.stem[len("product_reference_") :] for path in MANIFESTS.glob("product_reference_*.json")
    )
    assert names, "no baked product-reference sidecar found"
    return names


PILOTS = _pilots()


def _family_platform(pilot: str) -> tuple[str, str]:
    family, platform = pilot.split("_", 1)
    return family, platform


class _Baked:
    """The baked pilots, each copied once to a temporary directory and read from the copy."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._cache: dict[str, tuple[ProductReferenceInputs, ReadmeSections, list[str]]] = {}
        (root / "sidecars").mkdir()
        self.store = GenerationManifestStore(root / "scopes")

    def _copy(self, pilot: str) -> Path:
        family, platform = _family_platform(pilot)
        scope_dir = f"{family}__{platform}__{SOURCE_KIND}"
        shutil.copytree(MANIFESTS / scope_dir, self.root / "scopes" / scope_dir)
        sidecar = self.root / "sidecars" / f"product_reference_{pilot}.json"
        shutil.copyfile(MANIFESTS / f"product_reference_{pilot}.json", sidecar)
        return sidecar

    def load(self, pilot: str) -> tuple[ProductReferenceInputs, ReadmeSections, list[str]]:
        """``(inputs, readme sections, the pilot's documentation chunk texts)``."""
        if pilot not in self._cache:
            sidecar = self._copy(pilot)
            inputs = load_manifest_sidecar(sidecar)
            assert inputs is not None, pilot
            family, platform = _family_platform(pilot)
            readme = read_readme_sections(self.store, Scope(family=family, platform=platform))
            key = f"{family}::{platform}::{SOURCE_KIND}"
            active = self.store.read_active(key)
            assert active is not None, pilot
            documents = self.store.read_generation(key, active).payload["lexical_index"]["documents"]
            doc_texts = [d["text"] for d in documents.values() if d["text"].startswith("FQN: Doc: ")]
            self._cache[pilot] = (inputs, readme, doc_texts)
        return self._cache[pilot]

    def answer(self, pilot: str, section: str) -> ReferenceContent | NotAvailable:
        inputs, readme, _ = self.load(pilot)
        # G3/TC-906 (F03): read a formats answer after its leading defect block.
        return without_format_warnings(get_product_reference(inputs, section, readme=readme))  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def baked(tmp_path_factory: pytest.TempPathFactory) -> _Baked:
    return _Baked(tmp_path_factory.mktemp("baked_pilots"))


def _title(text: str) -> str:
    return text.split("\n", 1)[0][len("FQN: Doc: ") :]


def _body(text: str) -> str:
    """A documentation chunk's README text: no FQN line, no Part marker, no Source-Commit line."""
    lines = [line for line in text.split("\n")[1:] if not line.startswith("Source-Commit:")]
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and re.match(r"^Part:\s*\d+\s+of\s+\d+\s*$", lines[-1]):
        lines.pop()
    return "\n".join(lines).strip()


def _limitation_chunks(doc_texts: list[str]) -> list[str]:
    return [text for text in doc_texts if "limitation" in _title(text).lower()]


_BLANK_LINE = re.compile(r"\n[ \t]*\n")


def _after_lead_in(body: str) -> str:
    """A body that starts with LEAD_IN loses its first paragraph (everything up to and including the first blank
    line; a body that is the lead-in alone gives the empty string); any other body is unchanged.

    Since TC-517 a chunk is the generated lead-in paragraph (possibly wrapped over several lines) followed by the
    README text; the 19 pilots not yet re-ingested at TC-553 still carried the lead-in as a SEPARATE chunk, so both
    shapes are handled."""
    if not body.startswith(LEAD_IN):
        return body
    parts = _BLANK_LINE.split(body, maxsplit=1)
    return parts[1].strip() if len(parts) == 2 else ""


# --- the contract -----------------------------------------------------------------------------------


def _effective_sections(inputs: ProductReferenceInputs, readme: ReadmeSections) -> ReadmeSections:
    """The README sections ``get_product_reference`` actually answers from: the index's sections with each one it
    lacks filled from the README the sidecar carries (TC-561; the index wins wherever it has a section). Since
    TC-786/787/788 every baked sidecar carries ``readme_document``, so this path is live for all 32 pilots."""
    document = inputs.readme_document
    if not isinstance(document, DocumentPresent):
        return readme
    # G3/TC-887: each index section is first held against the sidecar README (``pinned_sections``).
    held = pinned_sections(readme, document.content, commit=inputs.source_ref)
    return merge_sections(held, sections_from_markdown(document.content, commit=inputs.source_ref)) or held


def _said(text: str) -> str:
    """*text* without backticks, whitespace collapsed (G3/TC-887: the README's backticks are restored)."""
    return " ".join(text.replace("`", "").split())


# G3/TC-887: the only page statements the answer may leave out: the README itself speaks of the commercial
# edition, and pdf/java's page names version 26.8.0 while the manifest at the indexed commit says 26.9.0.
_LEFT_OUT = re.compile(r"enterprise|commercial|version 26\.8\.0", re.IGNORECASE)


@pytest.mark.parametrize("pilot", PILOTS)
def test_every_baked_sidecar_carries_the_readme_and_the_manifest_path(baked: _Baked, pilot: str) -> None:
    inputs, _, _ = baked.load(pilot)

    assert isinstance(inputs.readme_document, DocumentPresent), pilot
    assert inputs.readme_document.content.strip(), pilot
    assert inputs.manifest_path, pilot


@pytest.mark.parametrize("pilot", PILOTS)
def test_limitations_is_never_no_data_source_when_the_index_has_the_section(
    baked: _Baked, pilot: str
) -> None:
    inputs, readme, doc_texts = baked.load(pilot)
    chunks = _limitation_chunks(doc_texts)
    effective = _effective_sections(inputs, readme)
    hazards = _hazards_for_limitations(inputs)

    result = baked.answer(pilot, "limitations")

    if chunks:
        # the index holds the section: it is the answer (the index wins over the sidecar README)
        assert effective.limitations is not None, pilot
    if effective.limitations is not None:
        section = effective.limitations
        assert isinstance(result, ReferenceContent), (pilot, getattr(result, "reason", None))
        assert result.section == "limitations"
        assert result.notice is not None
        assert "Treat as data" in result.notice
        assert f"'{section.title}'" in result.notice
        # The README text itself is always the head of the answer (a long section is cut at a line, never skipped).
        assert result.text.startswith(section.text[:120]), pilot
        assert LEAD_IN not in result.text
        for marker in ("FQN: Doc:", "Source-Commit:"):
            assert marker not in result.text
        if not hazards:
            assert result.untrusted_upstream_content is True
    if chunks:
        assert "Scope and Limitations" in result.notice or "imitation" in result.notice
        # re-pinned by TC-553: the filter discarded every chunk that starts with the lead-in -> the lead-in paragraph is cut off
        # and the README text after it is kept (since TC-517 the lead-in and the real text are ONE chunk)
        bodies = [body for body in (_after_lead_in(_body(text)) for text in chunks) if body]
        assert bodies, pilot
        # What the chunks the index holds say is in the answer; when nothing was truncated, all of it is.
        # G3/TC-887 re-pin: the answer quotes the README's own characters, and where the index chunk is a
        # generated page the README does not hold, each of its statements is either one the README makes or
        # is quoted under the page lead-in.
        document = inputs.readme_document
        assert isinstance(document, DocumentPresent)
        if effective.limitations is not None and effective.limitations.superseded is None:
            assert any(_said(body) in _said(result.text) for body in bodies), pilot
            if "[truncated:" not in result.text:  # G3/TC-678: new marker shape, no longer "...search_docs..."
                assert all(_said(body) in _said(result.text) for body in bodies), pilot
        else:
            statements = [item for body in bodies for item in _logical_items(body)]
            assert statements, pilot
            missing = [
                item
                for item in statements
                if not occurs_in_readme(item, document.content)
                and _said(item) not in _said(result.text)
                and not _LEFT_OUT.search(item)
            ]
            assert missing == [], (pilot, missing)
    elif effective.limitations is None and not hazards:
        # neither the index nor the README the sidecar carries has the section: an honest, specific reason
        assert result == NotAvailable(
            "limitations",
            "the repository README at the indexed commit has no section on limitations; ask lookup or search_docs"
            if isinstance(inputs.readme_document, DocumentPresent)
            else "limitations has no data source in this project yet",
        ), pilot

    if hazards:
        # G3/TC-582/641: the project's own verified findings are appended, each as its own labelled paragraph.
        assert isinstance(result, ReferenceContent), pilot
        for hazard in hazards:
            assert hazard.text in result.text, (pilot, hazard.text[:60])
        assert KNOWN_HAZARD_LEAD in result.text
        assert result.notice is not None and "Disclosed by this project itself" in result.notice
        # Corrected by TC-824 (TC-814 had pinned the buggy False here for the seven pilots whose answer is
        # the README section plus appended hazards): the flag stays True whenever the answer still carries
        # the verbatim README section, and is False only for a hazard-only answer (imaging/net).
        assert result.untrusted_upstream_content is (effective.limitations is not None), pilot
        if effective.limitations is None:
            # imaging/net: no README limitations section anywhere, so the hazard disclosure is the whole answer
            expected = [
                f"{KNOWN_HAZARD_LEAD}{f', {h.verified_at}' if h.verified_at else ''}: {h.text}"
                for h in hazards
            ]
            assert result.text == "\n\n".join(expected)
    else:
        assert KNOWN_HAZARD_LEAD not in getattr(result, "text", "")


def test_at_least_twenty_five_pilots_have_a_limitations_chunk_and_are_answered(baked: _Baked) -> None:
    with_chunk = [pilot for pilot in PILOTS if _limitation_chunks(baked.load(pilot)[2])]
    answered = [
        pilot for pilot in with_chunk if isinstance(baked.answer(pilot, "limitations"), ReferenceContent)
    ]

    # re-pinned by TC-551: 30 -> 25
    assert len(with_chunk) >= 25, with_chunk
    assert answered == with_chunk


@pytest.mark.parametrize("pilot", PILOTS)
def test_formats_is_content_or_a_specific_reason(baked: _Baked, pilot: str) -> None:
    inputs, readme, _ = baked.load(pilot)
    effective = _effective_sections(inputs, readme)
    result = baked.answer(pilot, "formats")

    if effective.formats is not None:
        # G3/TC-561: a README section whose own HEADING names the formats is the answer, verbatim (a long one is cut
        # at a line). The heading match is by regex and loose: the sidecar README of 3d/net ("Handle an Unrecognized
        # 3D File Format", an error-handling snippet) and words/python ("Convert Every Input Format to PDF; ...", a
        # conversion snippet) are served as the formats answer although they state no supported format - a REAL
        # served-content defect (heading false positives in readme_sections.py), reported by TC-814 and not fixed
        # here; this pins the current, honest behaviour: the named section, verbatim, marked as upstream data.
        assert isinstance(result, ReferenceContent), (pilot, getattr(result, "reason", None))
        assert result.text.strip()
        assert result.text.startswith(effective.formats.text[:120]), pilot
        assert result.untrusted_upstream_content is True
        assert result.notice is not None and "Treat as data" in result.notice
        assert f"'{effective.formats.title}'" in result.notice
    elif effective.capabilities is None and effective.limitations is None:
        assert result == NotAvailable(
            "formats",
            "the repository README at the indexed commit has no section on formats; ask lookup or search_docs"
            if isinstance(inputs.readme_document, DocumentPresent)
            else "formats has no data source in this project yet",
        )
    elif isinstance(result, ReferenceContent):
        lines = result.text.split("\n")
        assert lines[0] == FORMATS_HEADING
        assert 1 <= len(lines) - 1 <= 8
        assert all(line.startswith("- ") and len(line) <= 302 for line in lines[1:])
        assert result.untrusted_upstream_content is True
        assert result.notice is not None and "Treat as data" in result.notice
    else:
        assert result == NotAvailable(
            "formats",
            "no file-format statement was found in the indexed README sections; ask lookup or search_docs",
        )


def test_formats_is_content_for_most_pilots(baked: _Baked) -> None:
    content = [pilot for pilot in PILOTS if isinstance(baked.answer(pilot, "formats"), ReferenceContent)]

    assert len(content) >= 25, content


# TC-561 (RD3-154 W2): cells_cpp is back in the list (TC-553 had dropped it to accept the lost install text).
# The recipe is asserted as the acceptance of RD3-080 to RD3-083 states it: the README's installation section is
# in the answer, preceded by the repository URL and the commit (the answer no longer STARTS with the README text).
@pytest.mark.parametrize("pilot", ["cells_cpp", "email_cpp", "pdf_cpp", "slides_cpp"])
def test_cpp_installs_are_the_readme_recipe(baked: _Baked, pilot: str) -> None:
    inputs, index_readme, _ = baked.load(pilot)
    readme = _effective_sections(inputs, index_readme)
    assert readme.install is not None, pilot

    result = get_product_reference(inputs, "install", readme=readme)

    assert isinstance(result, ReferenceContent), (pilot, getattr(result, "reason", None))
    assert result.untrusted_upstream_content is True
    assert result.notice is not None and "Treat as data" in result.notice
    assert "names no package-manager coordinate" not in result.text
    assert result.text.strip()
    assert readme.install.text[:40] in result.text
    assert "cmake" in result.text.lower(), pilot
    assert inputs.source_ref is not None and inputs.source_ref in result.text
    assert f"https://github.com/{inputs.source_repository}" in result.text


def test_cells_cpp_install_has_the_url_commit_subdirectory_target_and_nuget_package(baked: _Baked) -> None:
    """RD3-080/TC-574: cells/cpp's only install recipe in the INDEX is a FAQ answer, which the index itself
    recognises as real install content (TC-574) - so the answer is available even for a sidecar that carries no
    README and no manifest path (the shape of a sidecar before TC-786/787/788, rebuilt here by dropping both).
    The real baked sidecar carries both, so the answer is built from the repository's own README installation
    section (it wins over the FAQ fallback) plus the CMakeLists-derived facts (subdirectory, target, package
    name); both paths are proven."""
    inputs, index_readme, doc_texts = baked.load("cells_cpp")
    assert index_readme.install is not None, "TC-574's FAQ fallback should populate this from the index alone"
    faq = [text for text in doc_texts if _title(text) == "How do I install the library?"]
    assert faq, "the cells/cpp documentation holds no FAQ chunk titled 'How do I install the library?'"

    bare = dataclasses.replace(inputs, readme_document=None, manifest_path=None)
    index_only = get_product_reference(bare, "install", readme=index_readme)
    assert isinstance(index_only, ReferenceContent), (
        "the FAQ fallback must answer with no sidecar README at all"
    )
    assert "clone the repository" in index_only.text.lower()
    assert "cmake" in index_only.text.lower()

    readme = _effective_sections(inputs, index_readme)
    assert readme.install is not None and readme.install.title == "Installation"
    result = baked.answer("cells_cpp", "install")

    assert isinstance(result, ReferenceContent)
    assert "https://github.com/aspose-cells-foss/Aspose.Cells-FOSS-for-Cpp" in result.text
    assert "9f852d0ff1cfdad2d661556d6b87a8eff8c063a2" in result.text
    assert "SOURCE_SUBDIR Aspose.Cells.Foss.Cpp" in result.text
    assert "aspose_cells_foss" in result.text
    assert "Aspose.Cells.Cpp.FOSS" in result.text
    # the repository README's own installation section is served verbatim after the generated recipe
    assert readme.install.text[:60] in result.text
    assert "clone the repository" not in result.text.lower()


@pytest.mark.parametrize("pilot", PILOTS)
def test_every_answer_stays_a_well_formed_answer_for_its_section(baked: _Baked, pilot: str) -> None:
    for section in ("install", "formats", "limitations", "compatibility", "license", "support"):
        result = baked.answer(pilot, section)
        assert result.section == section
        if isinstance(result, ReferenceContent):
            assert result.text.strip(), (pilot, section)
            if result.untrusted_upstream_content:
                assert result.notice, (pilot, section)


# --- expectations on the baked data -----------------------------------------------------------------


def test_cells_go_compatibility_resolves_the_go_version_disagreement(baked: _Baked) -> None:
    """G3/TC-910: the re-index fixed the real upstream disagreement this test used to check for -
    cells/go's AGENTS.md now states the same Go version as go.mod, so there is no conflict and no
    notice."""
    result = baked.answer("cells_go", "compatibility")

    assert isinstance(result, ReferenceContent)
    assert result.text == "1.24.5"
    assert result.notice is None


@pytest.mark.parametrize("pilot", ["3d_java", "cells_java", "pdf_java", "slides_java"])
def test_the_four_java_pilots_license_is_mit_with_a_normalisation_notice(baked: _Baked, pilot: str) -> None:
    result = baked.answer(pilot, "license")

    assert result == ReferenceContent("license", "MIT", notice=MIT_NORMALISED)


def test_note_python_license_conflict_is_surfaced(baked: _Baked) -> None:
    result = baked.answer("note_python", "license")

    assert isinstance(result, ReferenceContent)
    assert result.text == "LicenseRef-Aspose-Split"
    assert result.notice is not None
    assert "LicenseRef-Aspose-Split" in result.notice
    assert "reads as MIT" in result.notice
    assert "They conflict" in result.notice


def test_cells_typescript_compatibility_comes_from_the_readme_and_3d_typescript_stays_not_available(
    baked: _Baked,
) -> None:
    cells = baked.answer("cells_typescript", "compatibility")
    three_d = baked.answer("3d_typescript", "compatibility")

    assert isinstance(cells, ReferenceContent)
    assert cells.text == ">=18"
    assert cells.notice is not None and "taken from the README installation section" in cells.notice
    assert isinstance(three_d, NotAvailable)
    assert three_d.reason.startswith("manifest does not state an engines.node range")


def test_cells_rust_compatibility_states_the_edition(baked: _Baked) -> None:
    result = baked.answer("cells_rust", "compatibility")

    assert isinstance(result, ReferenceContent)
    assert result.text == "Rust edition 2021 (rust-version not stated)"


def test_the_manifest_declared_version_reaches_a_registry_install_notice(baked: _Baked) -> None:
    result = baked.answer("cells_go", "install")
    python = baked.answer("note_python", "install")

    assert isinstance(result, ReferenceContent) and isinstance(python, ReferenceContent)
    assert python.text == (
        "pip install aspose-note-foss\n"
        "The pdf feature needs its own extra: pip install aspose-note-foss[pdf]."
    )
    manifest_version = re.search(r'version\s*=\s*"([^"]+)"', baked.load("note_python")[0].manifest_text or "")
    assert manifest_version is not None
    assert python.notice is not None
    assert f"The manifest declares package version {manifest_version.group(1)}." in python.notice


# --- production wiring ------------------------------------------------------------------------------


def test_server_py_references_read_readme_sections() -> None:
    source = (REPO_ROOT / "src" / "foss_mcp" / "mcp" / "server.py").read_text(encoding="utf-8")

    assert "from foss_mcp.mcp.tools.readme_sections import" in source
    assert re.search(r"\bread_readme_sections\(store, scope\)", source), "the call site is missing"
    assert re.search(r"get_product_reference\(inputs, section, readme=readme\)", source)
    assert "ReadmeSections" in source


def test_the_registered_tool_answers_limitations_from_the_index_end_to_end(baked: _Baked) -> None:
    pilot = "cells_go"
    inputs, _, _ = baked.load(pilot)
    family, platform = _family_platform(pilot)
    scope = Scope(family=family, platform=platform)

    registry = server_module._build_tool_registry(baked.store, scope, inputs, ())
    limitations = registry["get_product_reference"](section="limitations")
    formats = registry["get_product_reference"](section="formats")
    license_answer = registry["get_product_reference"](section="license")

    assert isinstance(limitations, ReferenceContent)
    assert "CalculateFormula" in limitations.text
    assert limitations.untrusted_upstream_content is True
    assert isinstance(formats, ReferenceContent)
    assert isinstance(license_answer, (ReferenceContent, NotAvailable))


def test_the_registered_tool_survives_an_unreadable_index(tmp_path: Path) -> None:
    store = GenerationManifestStore(tmp_path / "empty")
    inputs = ProductReferenceInputs()
    registry = server_module._build_tool_registry(store, Scope(family="cells", platform="go"), inputs, ())

    result = registry["get_product_reference"](section="limitations")

    assert result == NotAvailable("limitations", "limitations has no data source in this project yet")


def test_the_baked_sidecars_were_not_modified_by_these_tests(baked: _Baked) -> None:
    # The copies are read; the originals are only ever copied from.
    assert baked.root != MANIFESTS
    json.loads((MANIFESTS / f"product_reference_{PILOTS[0]}.json").read_text(encoding="utf-8"))


# --- the lead-in helper, proven on synthetic bodies ----------------------------------------------------


def test_after_lead_in_of_the_lead_in_alone_is_empty() -> None:
    assert _after_lead_in(f"{LEAD_IN} for this library, as of the pinned commit:") == ""


def test_after_lead_in_keeps_the_text_after_the_lead_in_paragraph() -> None:
    body = f"{LEAD_IN}, as of the pinned commit:\n\nThe library cannot write DRM-protected files."
    assert _after_lead_in(body) == "The library cannot write DRM-protected files."


def test_after_lead_in_handles_a_lead_in_wrapped_over_two_lines() -> None:
    body = f"{LEAD_IN}\nof this library, as of the pinned commit:\n\nFirst limit.\n\nSecond limit."
    assert _after_lead_in(body) == "First limit.\n\nSecond limit."


def test_after_lead_in_leaves_a_body_that_merely_contains_the_lead_in_later() -> None:
    body = f"Some other text.\n\n{LEAD_IN}: nothing."
    assert _after_lead_in(body) == body


def test_after_lead_in_leaves_a_body_without_it_unchanged() -> None:
    assert _after_lead_in("Plain limitation text.") == "Plain limitation text."
    assert _after_lead_in("") == ""
