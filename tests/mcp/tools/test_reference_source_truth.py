"""G3/TC-887 (REQ-G3-013): reference answers say only what their source says.

Swept over all 32 baked pilots, loaded the way the server loads them, plus synthetic cases:

1. every statement served under a README-verbatim notice is in that pilot's pinned README (the sidecar's
   ``readme_document``); text of the generated documentation page follows its own lead-in or is quoted in
   the notice under that true source;
2. a statement taken from a negative label or list keeps the negation;
3. a contradiction is disclosed only where a limitation denies what a capability states - the confirmed
   set is pinned;
4. the round-2 findings left open for ``get_product_reference``.

Offline and deterministic; ``infra/demo-manifests`` is only read through a temporary copy.
"""

from __future__ import annotations

import dataclasses
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

import foss_mcp.mcp.tools.get_product_reference as gpr
from foss_mcp.extraction.github_release_reader import DriftRecord
from foss_mcp.extraction.repo_native_reader import DocumentPresent
from foss_mcp.indexing.gateway_embedding_provider import _API_KEY_ENV, _ENDPOINT_ENV
from foss_mcp.mcp.routing import DeploymentConfig
from foss_mcp.mcp.tools.get_product_reference import (
    ProductReferenceInputs,
    ReferenceContent,
    get_product_reference,
    read_known_symbols,
    reconcile_format_claims,
)
from foss_mcp.mcp.tools.readme_sections import (
    ReadmeSection,
    ReadmeSections,
    pinned_sections,
    read_readme_sections,
)
from tests.conformance.corpus import load_demo_manifests_corpus
from tests.mcp.tools.format_warnings import without_format_warnings

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "infra"))
import serve_http  # noqa: E402

DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
SECTIONS = ("install", "formats", "limitations", "compatibility", "agent_guidance")
ELLIPSIS = "…"
PAGE_LEAD = "Not README text - further statements from this server's documentation page for the product:"
HAZARD_LEAD = "Known hazard (verified by this project)"
README_INSTALL_LEAD = "The repository README's installation section"
NEGATION = re.compile(r"\b(?:not|no|cannot|never|unsupported)\b|n't|out of scope", re.IGNORECASE)
# The pilots whose index page holds text their README does not (measured 2026-11-25; G3/TC-910
# added cells/go, whose furnished page now carries page-only description text beyond its README).
PAGE_TEXT_PILOTS = frozenset(
    {"3d/java", "cells/go", "cells/rust", "pdf/go", "pdf/java", "pdf/net", "slides/python"}
)


@pytest.fixture(autouse=True)
def _no_embedding_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_ENDPOINT_ENV, raising=False)
    monkeypatch.delenv(_API_KEY_ENV, raising=False)


@dataclass(frozen=True)
class Pilot:
    name: str
    inputs: ProductReferenceInputs
    readme: str
    answers: dict[str, object]

    def content(self, section: str) -> ReferenceContent:
        result = self.answers[section]
        assert isinstance(result, ReferenceContent), (self.name, section, result)
        return result

    def lines(self) -> list[str]:
        """The keyword-selected lines of the formats answer."""
        return [line[2:] for line in self.content("formats").text.split("\n")[1:]]


@pytest.fixture(scope="module")
def pilots(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Pilot]:
    corpus = load_demo_manifests_corpus(tmp_path_factory.mktemp("tc887-source-truth"))
    loaded: dict[str, Pilot] = {}
    for key in sorted(corpus.pilots):
        scope = corpus.pilots[key].scope
        config = DeploymentConfig(family=scope.family, platform=scope.platform)
        inputs = serve_http._serving_product_reference_inputs(DEMO_MANIFESTS, config)
        assert inputs is not None and isinstance(inputs.readme_document, DocumentPresent), key
        sections = read_readme_sections(corpus.store, scope)
        known = read_known_symbols(corpus.store, scope)
        # G3/TC-906 (F03): what a formats answer claims is README text starts after its leading defect block.
        answers = {
            section: without_format_warnings(
                get_product_reference(inputs, section, readme=sections, known_symbols=known)  # type: ignore[arg-type]
            )
            for section in SECTIONS
        }
        name = f"{scope.family}/{scope.platform}"
        loaded[name] = Pilot(name, inputs, inputs.readme_document.content, answers)
    assert len(loaded) == 32
    return loaded


def _squash(text: str) -> str:
    return " ".join(text.split())


# --- 1. what is called README text is README text ---------------------------------------------------


# G3/TC-906 (F19): the one kind of edit that turns a verbatim install section into an announced edit - the
# server pins the README's own clone steps to a commit. Its other lines are still claimed as README text.
_CHECKOUT_EDIT = "a checkout of commit "


def _without_server_pins(text: str) -> str:
    """*text* with the announced checkout pins undone: added checkout lines and ``rev`` values dropped, and
    the removed "once the repository is live" condition put back."""
    lines = [
        re.sub(r', rev = "[0-9a-f]{40}"', "", line)
        for line in text.split("\n")
        if not re.fullmatch(r"\s*git (?:-C \S+ )?checkout [0-9a-f]{40}", line)
    ]
    return "\n".join(lines).replace(
        "). Add it as", "). Once the repository is live at its real GitHub location, add it as"
    )


def _claimed_readme_statements(section: str, answer: ReferenceContent) -> list[str]:
    """The pieces of *answer* its notice presents as verbatim README text ([] when it claims none)."""
    notice = answer.notice or ""
    if "each line is verbatim upstream text" in notice:
        pieces: list[str] = []
        for line in answer.text.split("\n")[1:]:
            body = line[2:]
            label, marker, clause = body.partition(": " + ELLIPSIS)
            parts = [label, clause] if marker else [body]
            for part in parts:
                part = part.strip(ELLIPSIS)
                # a table-fallback row joins its cells with " - "
                pieces += [part] if " - " not in part else part.split(" - ")
        return pieces
    pinned = section == "install" and "Edited by this server: " in notice and _CHECKOUT_EDIT in notice
    if "Verbatim README section" not in notice and not pinned:
        return []
    text = answer.text
    if section == "install" and README_INSTALL_LEAD in text:
        text = text.split(README_INSTALL_LEAD, 1)[1].split("\n", 1)[1]
    elif pinned:
        # the edited section follows the line that announces it
        text = text.split("The repository README's installation section, edited", 1)[1].split("\n", 1)[1]
    if pinned:
        text = _without_server_pins(text)
    text = text.split(PAGE_LEAD)[0].split(HAZARD_LEAD)[0]
    return [
        line
        for line in text.split("\n")
        if line.strip() and not line.startswith(("[truncated: showing", "WARNING: "))
    ]


def test_every_statement_under_a_readme_verbatim_notice_is_in_the_pinned_readme(
    pilots: dict[str, Pilot],
) -> None:
    offenders: list[tuple[str, str, str]] = []
    checked: dict[str, int] = {}
    for pilot in pilots.values():
        readme = _squash(pilot.readme)
        for section in ("install", "formats", "limitations", "compatibility"):
            answer = pilot.answers[section]
            if not isinstance(answer, ReferenceContent):
                continue
            for piece in _claimed_readme_statements(section, answer):
                checked[section] = checked.get(section, 0) + 1
                if _squash(piece) not in readme:
                    offenders.append((pilot.name, section, piece[:160]))

    assert offenders == []
    # not vacuous: the sweep really read hundreds of lines of each kind
    assert checked["formats"] >= 150 and checked["limitations"] >= 300 and checked["install"] >= 100, checked


def test_every_formats_answer_claims_a_readme_source(pilots: dict[str, Pilot]) -> None:
    unclaimed = [
        pilot.name
        for pilot in pilots.values()
        if not _claimed_readme_statements("formats", pilot.content("formats"))
    ]

    assert unclaimed == []


def test_page_text_is_served_only_under_its_own_source(pilots: dict[str, Pilot]) -> None:
    with_page_block = {
        pilot.name
        for pilot in pilots.values()
        if isinstance(answer := pilot.answers["limitations"], ReferenceContent) and PAGE_LEAD in answer.text
    }
    assert with_page_block == PAGE_TEXT_PILOTS
    for name in sorted(with_page_block):
        pilot = pilots[name]
        answer = pilot.content("limitations")
        assert "are not README text" in (answer.notice or ""), name
        block = answer.text.split(PAGE_LEAD, 1)[1].split(HAZARD_LEAD)[0]
        statements = [line[2:] for line in block.split("\n") if line.startswith("- ")]
        assert statements, name
        # none of them is a README quotation hiding under the page lead-in
        assert [s for s in statements if _squash(s) in _squash(pilot.readme)] == [], name
        assert not any("commercial edition" in s.lower() for s in statements), name


def test_the_page_statements_the_readme_does_not_make_are_still_served(pilots: dict[str, Pilot]) -> None:
    for name, kept in (
        ("3d/java", "`Mesh.isManifold()` is also not yet implemented"),
        ("pdf/net", "`OcspSettings` is present but not active"),
        ("pdf/net", "which is Windows-only for certain image-interop members"),
        ("slides/python", "requires image bytes or a file-like object, not a file path"),
        ("slides/python", "resolved status, @-mentions, and reply chains"),
    ):
        text = pilots[name].content("limitations").text
        assert kept in text.split(PAGE_LEAD, 1)[1], (name, kept)
    for name, kept in (
        ("pdf/go", "SaveDocx writes the document as a Word (.docx) file."),
        ("pdf/go", "SaveEpub writes the document as an EPUB file."),
        ("pdf/go", "RenderTIFF renders the document to a single multi-page TIFF"),
        ("slides/python", "Embed images from `.png` files"),
    ):
        notice = pilots[name].content("formats").notice or ""
        assert kept in notice.split("Not README text:", 1)[1], (name, kept)


def test_rd2_200_pdf_java_names_no_version_its_manifest_does_not_declare(pilots: dict[str, Pilot]) -> None:
    for section in ("formats", "limitations", "install"):
        answer = pilots["pdf/java"].content(section)
        # a project hazard paragraph may date a past subsystem; the product's own text names no other version
        assert "26.8.0" not in answer.text.split(HAZARD_LEAD)[0] + (answer.notice or ""), section
    assert "26.9.0" in pilots["pdf/java"].content("install").text


def test_email_cpp_limitations_keep_the_readmes_backticks(pilots: dict[str, Pilot]) -> None:
    text = pilots["email/cpp"].content("limitations").text

    assert "`get_property_value()`/`set_property()`" in text


def test_an_edited_readme_section_is_not_called_verbatim(pilots: dict[str, Pilot]) -> None:
    for name in ("imaging/net", "pdf/cpp", "slides/cpp"):
        notice = pilots[name].content("install").notice or ""
        assert notice.startswith("README section '") and "Edited by this server:" in notice, name
        assert "Verbatim" not in notice, name
    assert "verbatim" not in pilots["imaging/net"].content("install").text


# --- 2. a negation stays with what it negates ------------------------------------------------------


def _readme_blocks(readme: str) -> list[str]:
    """The README's bullets and paragraphs, each on one line (written independently of the production code)."""
    blocks: list[list[str]] = [[]]
    for line in readme.split("\n"):
        if not line.strip() or line.startswith("#"):
            blocks.append([])
            continue
        if re.match(r"\s*(?:[-*+]|\d+\.)\s", line):
            blocks.append([])
        blocks[-1].append(re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", line))
    return [_squash(" ".join(block)) for block in blocks if block]


def test_no_pilot_serves_a_statement_cut_from_its_negation(pilots: dict[str, Pilot]) -> None:
    offenders: list[tuple[str, str]] = []
    from_negative_labels = 0
    for pilot in pilots.values():
        if "each line is verbatim upstream text" not in (pilot.content("formats").notice or ""):
            continue
        blocks = _readme_blocks(pilot.readme)
        for line in pilot.lines():
            fragment = line.partition(": " + ELLIPSIS)[2] or line
            fragment = fragment.strip(ELLIPSIS)
            for block in blocks:
                at = block.find(fragment)
                if at < 0:
                    continue
                label = re.match(r"\*\*([^*]+)\*\*", block)
                negative_label = label is not None and NEGATION.search(label.group(1)) is not None
                from_negative_labels += negative_label
                same_sentence = re.split(r"(?<=[.!?])\s+(?=[A-Z*`(])", block[:at])[-1]
                cut_after_a_negation = line.startswith(ELLIPSIS) and NEGATION.search(same_sentence)
                if (negative_label or cut_after_a_negation) and not NEGATION.search(line):
                    offenders.append((pilot.name, line[:200]))
                break

    assert offenders == []
    assert from_negative_labels >= 3


def test_the_two_slides_lists_keep_their_not_in_the_public_api_label(pilots: dict[str, Pilot]) -> None:
    assert (
        "**Not in the public API**: …and export to non-PPTX-family formats (PDF, HTML, SVG, images), "
        "VBA macros, and digital signatures"
    ) in pilots["slides/cpp"].lines()
    assert (
        "**Not in the public API**: …and rendering or conversion of any kind (no PDF, HTML, SVG, image, "
        "or text export)"
    ) in pilots["slides/java"].lines()


def _formats(capabilities: str = "", limitations: str = "") -> ReferenceContent:
    def section(title: str, text: str) -> ReadmeSection | None:
        return ReadmeSection(title, text, None, True, 1) if text else None

    readme = ReadmeSections(
        capabilities=section("Key Capabilities", capabilities),
        limitations=section("Scope and Limitations", limitations),
    )
    result = get_product_reference(ProductReferenceInputs(), "formats", readme=readme)
    assert isinstance(result, ReferenceContent), result
    return result


def test_a_bare_item_of_a_negative_list_is_served_with_its_lead_in() -> None:
    result = _formats(limitations="These are not supported:\n\n- Export to PDF\n- Loading legacy XLS files\n")

    assert result.text.split("\n")[1:] == [
        "- These are not supported: Export to PDF",
        "- These are not supported: Loading legacy XLS files",
    ]


def test_a_sentence_in_a_negative_list_is_not_rewritten_as_an_item() -> None:
    sentence = "The file name and the format passed to save() are independent of the PPTX package."

    result = _formats(limitations=f"The following are not implemented:\n\n- {sentence}\n")

    assert result.text.split("\n")[1:] == [f"- {sentence}"]


def test_a_later_sentence_of_a_negative_label_keeps_the_label() -> None:
    result = _formats(limitations="- **Not supported**: loading DOCX files. Rendering to PDF.\n")

    assert result.text.split("\n")[1:] == [
        "- **Not supported**: loading DOCX files",
        "- **Not supported**: …Rendering to PDF.",
    ]


def test_a_clause_only_the_skipped_text_negates_is_never_served_alone() -> None:
    padding = ", ".join(f"feature number {index}" for index in range(20))
    statement = f"The library does not offer {padding}; export of PDF files, or the printing of them"
    assert len(statement) > gpr._FORMATS_LINE_CAP

    (line,) = _formats(limitations=f"- {statement}\n").text.split("\n")[1:]

    assert line.startswith("- The library does not offer")


# --- 3. only real contradictions -------------------------------------------------------------------

_CONTRADICTION = re.compile(
    r"Contradiction disclosed, not resolved, for (\w+): the (?:capabilities/formats section|README introduction) "
    r'says "(.*?)" while the limitations section says "(.*?)"\. Both statements',
    re.DOTALL,
)


def test_the_confirmed_contradictions_are_the_only_ones_disclosed(pilots: dict[str, Pilot]) -> None:
    found = {
        (pilot.name, match[0]): (match[1], match[2])
        for pilot in pilots.values()
        for match in _CONTRADICTION.findall(pilot.content("formats").notice or "")
    }

    # G3/TC-895 added tex/python (a claim of the README introduction); every disclosure must be one of these,
    # whatever source it names.
    assert sorted(found) == [("3d/java", "OBJ"), ("tex/python", "LATEX")]
    disclosed = sum(
        (p.content("formats").notice or "").count("Contradiction disclosed") for p in pilots.values()
    )
    assert disclosed == len(found)
    capability, limitation = found[("3d/java", "OBJ")]
    assert capability == "`ObjLoadOptions` — options for importing Wavefront OBJ geometry."
    assert "still ships a stub there — do not rely on OBJ import from the published package" in limitation
    claim, denial = found[("tex/python", "LATEX")]
    assert claim.startswith("It parses real TeX/LaTeX source through its own from-scratch interpreter")
    assert denial == "LaTeX and the e-TeX and pdfTeX extensions are not implemented yet"
    for name, quoted in (
        ("3d/java", capability),
        ("3d/java", limitation),
        ("tex/python", claim),
        ("tex/python", denial),
    ):
        assert _squash(quoted) in _squash(pilots[name].readme)
        assert name != "tex/python" or any(quoted in line for line in pilots[name].lines())


@pytest.mark.parametrize(
    "capability,limitation,word",
    [
        ("Exports pages to HTML.", "**No image or HTML export.** PDF export is supported.", "HTML"),
        ("Loads PDF documents.", "It does not read existing PDF files.", "PDF"),
        ("Writes FBX scenes.", "`FbxExporter.save()` raises, so FBX is import-only at best.", "FBX"),
        (
            "Imports SVG drawings.",
            "Conversion from other formats — EPS and SVG as input are not supported.",
            "SVG",
        ),
        (
            "Saves DOCX files.",
            "Conversion to other formats — DOCX, EPUB, and similar are not supported.",
            "DOCX",
        ),
        ("Loads CSV files.", "`.csv` is not supported for load or save in v0.1.", "CSV"),
        (
            "Exports COLLADA and DAE scenes.",
            "No file format registers an exporter for DAE in this build.",
            "DAE",
        ),
        ("Reads PLY meshes.", "PLY and Draco import/export are genuinely not functional.", "PLY"),
    ],
)
def test_a_denied_operation_a_capability_states_is_disclosed(
    capability: str, limitation: str, word: str
) -> None:
    (disclosure,) = reconcile_format_claims([(capability, False), (limitation, True)])

    assert disclosure.startswith(f"Contradiction disclosed, not resolved, for {word}:")


@pytest.mark.parametrize(
    "capability,limitation",
    [
        ("Write PDF 1.4 output.", "This library does not read existing PDF files."),
        (
            "Save existing PDF documents.",
            "`Permissions` of a PDF are enforced by the viewer, not by this library.",
        ),
        (
            "For a facsimile, export SVG instead.",
            "(SVG is no longer among them — those exports are implemented.)",
        ),
        (
            "Open any `.docx` file.",
            "Saving with an unsupported target raises (PDF and DOCX are implemented).",
        ),
        (
            "Save and load `.msg` files.",
            "No PST archive support — only single MSG-format messages are supported.",
        ),
        ("Export data as CSV.", "Only `.xlsx` is native; CSV is an additional export target, not a format."),
        ("Read and write 3MF.", "Build metadata is not implemented — core 3MF geometry import/export works."),
        (
            "Create a PDF and sign it with `doc.Sign`.",
            "PDF/A conversion is best-effort: it cannot embed a font.",
        ),
        ("Read OBJ scenes.", "OBJ import does not currently assign per-face materials."),
        ("Save to `.xlsx` or `.pdf`.", "**No image or HTML export.** PDF export is supported."),
    ],
)
def test_statements_that_agree_are_not_called_a_contradiction(capability: str, limitation: str) -> None:
    assert reconcile_format_claims([(capability, False), (limitation, True)]) == ()


# --- 4. the findings left open for this tool --------------------------------------------------------


def test_rd2_056_every_cmake_fetchcontent_recipe_can_work(pilots: dict[str, Pilot]) -> None:
    subdirectory = "SOURCE_SUBDIR Aspose.Cells.Foss.Cpp"
    for section in ("install", "compatibility"):
        notice = pilots["cells/cpp"].content(section).notice or ""
        recipes = re.findall(r"FetchContent_Declare\(<name>[^)]*\)", notice)
        assert recipes and all(subdirectory in recipe for recipe in recipes), (section, recipes)
        # pdf/cpp cannot be embedded at the indexed commit: no recipe is offered for it
        assert "FetchContent_Declare(" not in (pilots["pdf/cpp"].content(section).notice or ""), section
    for name in ("email/cpp", "slides/cpp"):  # a root CMakeLists.txt needs no subdirectory
        assert "SOURCE_SUBDIR" not in pilots[name].content("install").text, name


@pytest.mark.parametrize(
    "name,said",
    [
        (
            "cells/go",
            "library for creating, reading, and writing Excel workbooks — ECMA-376 Office Open XML `.xlsx`",
        ),
        ("cells/typescript", "additionally reads and writes HTML, and exports to CSV, JSON, and Markdown"),
        ("pdf/cpp", "`PngDevice`, `JpegDevice`, `BmpDevice`, `TiffDevice`"),
        ("pdf/python", "`Document.to_html()` and `to_markdown()` convert a document"),
        ("pdf/python", "For a facsimile, export SVG instead."),
        ("tex/python", "produces PDF, DVI, and SVG output"),
    ],
)
def test_the_formats_answer_says_what_the_readme_says(pilots: dict[str, Pilot], name: str, said: str) -> None:
    assert any(said in line for line in pilots[name].lines()), pilots[name].lines()


def test_a_back_reference_and_a_self_reference(pilots: dict[str, Pilot]) -> None:
    assert "- For a facsimile, export SVG instead." not in pilots["pdf/python"].content("formats").text
    assert "Everything below was exercised" not in pilots["slides/java"].content("formats").text
    assert any(
        line.startswith("**Save formats**: `SaveFormat` declares 25")
        for line in pilots["slides/java"].lines()
    )


def test_rd2_015_and_021_3d_net_guidance_names_its_conflicts_and_hides_nothing(
    pilots: dict[str, Pilot],
) -> None:
    flagged = {
        pilot.name
        for pilot in pilots.values()
        if isinstance(answer := pilot.answers["agent_guidance"], ReferenceContent)
        and "Note from this server about the file above" in (answer.notice or "")
    }
    assert flagged == {"3d/net"}
    pilot = pilots["3d/net"]
    answer = pilot.content("agent_guidance")
    guidance = pilot.inputs.agent_guidance
    assert isinstance(guidance, DocumentPresent)
    assert answer.text == gpr._strip_agent_imperative_lines(guidance.content)
    notice = answer.notice or ""
    for named in (
        "the section 'ArrayList<T> Interface Fix (Added 2026-06-12)' appears more than once",
        "it contradicts itself on FbxWriter",
        "FbxWriter - complete)",
        "| Scene.Save() for FBX | Stub (throws exception) | FBX export (FbxWriter) |",
        'it lists 3MF under a stub heading ("- Proprietary formats (A3DW, PDF, USD, JT, 3MF)")',
        "core 3MF geometry import/export",
        'one table row joins two rows with "||"',
    ):
        assert named in notice, named


# --- the pin itself ---------------------------------------------------------------------------------

_README = (
    "# Library\n\nReads files.\n\n## Scope and Limitations\n\n- `Foo.save()` does not write PDF.\n"
    "- Nothing else is missing.\n"
)
_COMMIT = "a" * 40


def _inputs(**changes: object) -> ProductReferenceInputs:
    document = DocumentPresent(path="README.md", sha="1" * 40, size=len(_README), content=_README)
    inputs = ProductReferenceInputs(readme_document=document, source_ref=_COMMIT)
    return dataclasses.replace(inputs, **changes)  # type: ignore[arg-type]


def _index(text: str, title: str = "Scope and Limitations") -> ReadmeSections:
    return ReadmeSections(limitations=ReadmeSection(title, text, _COMMIT, True, 1))


def _limitations(inputs: ProductReferenceInputs, index: ReadmeSections) -> ReferenceContent:
    result = get_product_reference(inputs, "limitations", readme=index)
    assert isinstance(result, ReferenceContent), result
    return result


def test_an_index_section_that_lost_its_backticks_is_served_in_the_readmes_characters() -> None:
    result = _limitations(_inputs(), _index("- Foo.save() does not write PDF."))

    assert result.text == "- `Foo.save()` does not write PDF."
    assert (result.notice or "").startswith("Verbatim README section 'Scope and Limitations' as indexed")


def test_a_rewritten_index_section_yields_to_the_readme_and_keeps_its_own_statements() -> None:
    result = _limitations(_inputs(), _index("- Saving never writes a PDF file."))

    readme_part, page_part = result.text.split(PAGE_LEAD)
    assert "- Nothing else is missing." in readme_part
    assert page_part.strip() == "- Saving never writes a PDF file."
    assert "of the repository README" in (result.notice or "")


def test_a_section_the_readme_lacks_is_never_called_readme_text() -> None:
    index = ReadmeSections(
        capabilities=ReadmeSection("Key Capabilities", "- Writes PDF files.", _COMMIT, True, 1)
    )
    pinned = pinned_sections(index, "# Library\n\nReads files.\n", commit=_COMMIT)

    assert pinned.capabilities is not None and pinned.capabilities.unpinned
    result = get_product_reference(_inputs(readme_document=None), "formats", readme=pinned)
    assert isinstance(result, ReferenceContent)
    assert "documentation-page text, not README text" in (result.notice or "")


def test_after_a_rollback_the_index_is_served_as_it_is() -> None:
    drift = DriftRecord(indexed_commit="b" * 40, tag="v1.0.0")

    result = _limitations(_inputs(drift=drift), _index("- Saving never writes a PDF file."))

    assert result.text == "- Saving never writes a PDF file."
