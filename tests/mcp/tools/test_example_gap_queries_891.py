"""G3/TC-891 (REQ-G3-014): the open example findings of the Python pilots are answered.

``docs/ROUND2_REVIEW.md`` rows RD2-032, RD2-088, RD2-167, RD2-211 and RD2-277 are closed by this card (FIXED),
RD2-047 and RD2-163 are DISCLOSED, and RD2-255 stays OPEN: ``chart`` (slides chart examples stay excluded) and
``hyperlink`` still miss. Checked here, offline from the committed files only and with no embedding gateway (the
standalone image's own state):

* every query of a claimed row answers through ``find_examples`` with the example that covers it, and the queries of
  RD2-255 that are now answered keep answering;
* every example this card adds is published as one verified chunk with its ``Verification-Level:``, its provenance
  and, for an upstream sample, its ``Sample-Source:`` line naming the upstream file and commit, with a 4096-dim
  vector point and a passing verification-cache verdict, and its own title finds it first;
* no Python pilot serves 50 examples or more;
* the disclosures reach the callers who meet them: the note/python sample files (RD2-163), the barcode/python helper
  misses (RD2-047) and the known defects of what an added example uses.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
from functools import cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools import find_examples as find_examples_module
from foss_mcp.mcp.tools.find_examples import ExampleMatch, NoExampleFound, find_examples
from foss_mcp.mcp.tools.vector_guard import _set_guard

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
FIXTURES = REPO_ROOT / "tests" / "fixtures"
RELEASE_DOC = REPO_ROOT / "docs" / "RELEASE.md"
if str(REPO_ROOT / "scripts" / "audit") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "audit"))

import replay  # noqa: E402

README = "README.md"

# pilot -> title of every example this card adds -> the upstream file it was adapted from (None: authored here).
ADDED: dict[str, dict[str, str | None]] = {
    "3d_python": {
        "Save a model to a file, then load or reimport it": "tests/test_scene_save_stl.py",
        "Move, rotate and scale nodes, then read world positions": README,
        "Add normals, UVs and vertex colors to a mesh": "tests/test_gltf_exporter.py",
        "Load a glTF model and list its meshes": "tests/test_gltf_importer.py",
        "Load a 3MF package and read its mesh": "tests/test_3mf_roundtrip.py",
        "Add an orthographic camera node to a scene": None,
    },
    "cells_python": {
        "Add a picture image to a worksheet and reload it": "examples/test_create_picture.py",
        "Write a date value to a cell with a date format": "examples/test_number_formats.py",
        "Load a workbook protected by encryption": "examples/test_encryption.py",
        "Calculate text and logic formulas with the built-in evaluator": None,
        "Freeze the header row and first column of a worksheet": None,
    },
    "email_python": {
        "Attach an email message inside an MSG, then read it": "tests/test_msg_formats.py",
    },
    "html_python": {
        "Select matching HTML with matches() and closest()": "tests/test_css/test_select.py",
        "Update the DOM from JavaScript and total values": "tests/test_js/test_quickjs_bridge.py",
        "Walk a DOM tree with TreeWalker and NodeIterator": "tests/test_dom/test_traversal.py",
        "Build an HTML table and pick select options": "tests/test_dom/html/test_html_elements.py",
        "Validate form inputs with check_validity and ValidityState": (
            "tests/test_dom/html/test_form_check_validity.py"
        ),
        "Edit stylesheet rules through the object model": "tests/test_cssom/test_rule_objects.py",
    },
    "note_python": {
        "Read bold, italic, font and size of OneNote text": "tests/test_aspose_note_richtext_formatting.py",
    },
    "page_python": {
        "Create a PS page, draw text on its PsCanvas, convert to PDF": "tests/ps/test_ps_creation_editing.py",
        "Render a PostScript file to PNG and TIFF images": README,
        "Convert an XPS document to PDF": "tests/xps/test_xps_integration.py",
        "Draw shapes on a new XPS page, then export PDF": "tests/xps/test_xps_creation_editing.py",
    },
    "pdf_python": {
        "Create a PDF, encrypt it with a password, then decrypt": "tests/test_encrypted_cos_writer.py",
        "Search a PDF, then replace or redact matching words": "tests/test_text_editing.py",
        "Rotate and crop a PDF page": "tests/test_page_rotation_cropbox.py",
        "Sign a PDF with a certificate and check the signature": "tests/test_document_signing.py",
        "Put a sticky note annotation on a PDF page": "tests/test_annotations.py",
        "Add an image to a PDF page, then replace it": "tests/test_image_placement_editing.py",
        "Extract the images from a PDF into PNG files": "tests/test_extractor_facade.py",
        "Split a PDF into page ranges or single pages": "tests/test_lowcode.py",
        "Flow justified paragraphs and numbered lists onto PDF pages": "tests/test_text_blocks.py",
        "Stamp headers and page numbers on every PDF page": "tests/test_stamps.py",
        "Insert, reorder and delete pages in a PDF": "tests/test_pages.py",
        "Add web links and internal page links to PDF": "tests/test_link_destinations.py",
        "Flatten filled form fields into PDF page content": "tests/test_form_creation.py",
        "Export PDF form data to XFDF and import it": "tests/test_form_data.py",
        "Embed file attachments in a PDF": "tests/test_attachments.py",
        "List and extract attachments from a PDF": README,
        "Check a PDF for PDF/A compliance problems": "tests/test_audit_issue_29_pdfa_heuristic.py",
        "Convert a PDF to PDF/A-2b for archiving": "tests/test_pdfa_conversion.py",
        "Auto-tag a PDF and read its structure tree": "tests/test_auto_tag.py",
        "Compress and optimize a PDF to reduce size": "tests/test_optimization_options.py",
    },
    "slides_python": {
        "Add speaker notes to a slide, save and reload": "tests/test_notes_slide.py",
        "Insert a picture image into a slide as a picture frame": "tests/test_images.py",
        "Export slide text to Markdown, with options and chosen slides": "tests/test_markdown_export.py",
        "Add, insert, hide and remove slides": "tests/test_slides.py",
        "Duplicate a slide with its shapes and text": "tests/test_slides.py",
        "Connect two shapes with an elbow connector": README,
        "Add fade and fly-in animations to slide shapes": "tests/test_animation.py",
        "Set solid and gradient slide backgrounds": "tests/test_background.py",
        "Change a presentation's theme colors and fonts": "tests/test_theme.py",
        "Format paragraphs with alignment, indent, spacing and numbering": "tests/test_text_formatting.py",
        "Format shape outline width, dash style and arrowheads": "tests/test_line_format.py",
        "Add drop shadow and glow effects to shapes": "tests/test_effect_format.py",
    },
    "tex_python": {
        "Typeset math, tables and footnotes with Plain TeX": "testdata/e2e/owner_table.tex",
        "Include another TeX file with \\input from a search folder": "tests/test_format_loader.py",
        "Collect TeX run messages and aspose_tex log records": "tests/test_io_primitives.py",
    },
    "words_python": {
        "Read and change a paragraph style, then save as DOCX": "ApiExamples/loading_markdown.py",
        "Write a DOCX with a header and footer, then read them": None,
        "Walk a DOCX file's sections, paragraphs, runs and tables": "ApiExamples/loading_markdown.py",
        "Create bulleted and numbered lists in a DOCX": "ApiExamples/loading_markdown.py",
        "Create clickable hyperlinks in DOCX and PDF output": "ApiExamples/loading_markdown.py",
    },
}
ADDED_COUNT = 63
CEILING_OF_SERVED_EXAMPLES = 50

PDF_ENCRYPT = "Create a PDF, encrypt it with a password, then decrypt"
PDF_SEARCH = "Search a PDF, then replace or redact matching words"
PDF_FORM = "Export PDF form data to XFDF and import it"
CELLS_PICTURE = "Add a picture image to a worksheet and reload it"
D3_LOAD = "Save a model to a file, then load or reimport it"
PAGE_CANVAS = "Create a PS page, draw text on its PsCanvas, convert to PDF"

# (ledger row, pilot) -> the queries of the finding and the example each one must reach (within the first five).
ANSWERS: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("RD2-032", "3d/python"): (
        ("OBJ", "Quick Start"),
        ("load", D3_LOAD),
        ("reimport", D3_LOAD),
        ("from_file", D3_LOAD),
        ("save and reload a scene", D3_LOAD),
        ("load a scene from a file", D3_LOAD),
    ),
    ("RD2-088", "cells/python"): (
        ("date", "Write a date value to a cell with a date format"),
        ("picture", CELLS_PICTURE),
        ("encryption", "Load a workbook protected by encryption"),
        ("shape", "Draw a filled rounded rectangle with centered text"),
        ("style", "Wrap, shrink, indent and rotate cell text"),
        ("font", "Draw a filled rounded rectangle with centered text"),
        ("load", "Load a workbook protected by encryption"),
    ),
    ("RD2-167", "page/python"): (
        ("PsCanvas", PAGE_CANVAS),
        ("canvas", PAGE_CANVAS),
        ("draw_text", PAGE_CANVAS),
        ("create", PAGE_CANVAS),
    ),
    ("RD2-211", "pdf/python"): (
        ("encrypt", PDF_ENCRYPT),
        ("decrypt", PDF_ENCRYPT),
        ("split", "Split a PDF into page ranges or single pages"),
        ("form", PDF_FORM),
        ("rotate", "Rotate and crop a PDF page"),
        ("crop", "Rotate and crop a PDF page"),
        ("search", PDF_SEARCH),
        ("replace", PDF_SEARCH),
        ("redact", PDF_SEARCH),
        ("annotation", "Put a sticky note annotation on a PDF page"),
        ("sign", "Sign a PDF with a certificate and check the signature"),
        ("compress", "Compress and optimize a PDF to reduce size"),
        ("attachment", "List and extract attachments from a PDF"),
        ("create", PDF_ENCRYPT),
    ),
    # RD2-255 stays OPEN (chart, hyperlink); these are the words of the finding that are answered now.
    ("RD2-255", "slides/python"): (
        ("image", "Insert a picture image into a slide as a picture frame"),
        ("picture", "Insert a picture image into a slide as a picture frame"),
        ("notes", "Add speaker notes to a slide, save and reload"),
        ("clone", "Duplicate a slide with its shapes and text"),
        ("markdown", "Export slide text to Markdown, with options and chosen slides"),
        ("connector", "Connect two shapes with an elbow connector"),
        ("animation", "Add fade and fly-in animations to slide shapes"),
        ("save", "Add speaker notes to a slide, save and reload"),
    ),
    ("RD2-277", "words/python"): (
        ("style", "Read and change a paragraph style, then save as DOCX"),
        ("header and footer", "Write a DOCX with a header and footer, then read them"),
        ("header", "Write a DOCX with a header and footer, then read them"),
        ("footer", "Write a DOCX with a header and footer, then read them"),
    ),
}
PASSING_LEVELS = {"ran-produced-output", "ran-exit0"}

QUERY_CASES = [
    pytest.param(row, pilot, query, title, id=f"{row}-{pilot}-{query}")
    for (row, pilot), pairs in ANSWERS.items()
    for query, title in pairs
]
ADDED_CASES = [
    pytest.param(pilot, title, path, id=f"{pilot}-{title[:40]}")
    for pilot, titles in ADDED.items()
    for title, path in titles.items()
]


class _NoGatewayEmbeddingProvider:
    """What the standalone image has when no embedding gateway is configured: embedding fails."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("no embedding gateway in this deployment")


@pytest.fixture(scope="module")
def ask(tmp_path_factory: pytest.TempPathFactory):
    """``(pilot, query) -> matches`` (``[]`` for a miss) over a copy of the committed manifests."""
    root = tmp_path_factory.mktemp("gap-queries-891")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(find_examples_module, "GatewayEmbeddingProvider", _NoGatewayEmbeddingProvider)
        _set_guard(None)
        stores: dict[str, GenerationManifestStore] = {}

        def run(pilot: str, query: str) -> list[ExampleMatch]:
            directory = f"{pilot.replace('/', '__')}__self_extracted"
            if directory not in stores:
                shutil.copytree(DEMO_MANIFESTS / directory, root / directory)
                stores[directory] = GenerationManifestStore(root)
            family, platform = pilot.split("/")
            answer = find_examples(stores[directory], Scope(family=family, platform=platform), query, top_k=5)
            return [] if isinstance(answer, NoExampleFound) else answer

        yield run
        _set_guard(None)


@pytest.mark.parametrize(("row", "pilot", "query", "title"), QUERY_CASES)
def test_every_recorded_query_reaches_the_example(ask, row: str, pilot: str, query: str, title: str) -> None:
    titles = [match.fqn.removeprefix("Example: ") for match in ask(pilot, query)]
    assert title in titles, (row, pilot, query, titles)


# --------------------------------------------------------------------------- every added example


@cache
def _generation(pilot: str) -> dict[str, Any]:
    directory = DEMO_MANIFESTS / f"{pilot.replace('_', '__', 1)}__self_extracted"
    pointer = json.loads((directory / "active_pointer.json").read_text(encoding="utf-8"))
    version = pointer["generation_id"].rsplit("::", 1)[-1]
    return json.loads((directory / f"generation__{version}.json").read_text(encoding="utf-8"))["payload"]


def _example_chunks(pilot: str) -> dict[str, str]:
    """title -> text of every example chunk of the pilot's active generation."""
    chunks: dict[str, str] = {}
    for document in _generation(pilot)["lexical_index"]["documents"].values():
        text = str(document["text"])
        first = text.split("\n", 1)[0]
        if first.startswith("FQN: Example: "):
            chunks[first.removeprefix("FQN: Example: ")] = text
    return chunks


@cache
def _sidecar(pilot: str) -> dict[str, Any]:
    path = FIXTURES / "furnished" / pilot / "authored_examples.yaml"
    return yaml.safe_load(path.read_bytes().decode("utf-8"))


def test_the_card_adds_the_listed_examples_and_each_is_a_sidecar_entry() -> None:
    assert sum(len(titles) for titles in ADDED.values()) == ADDED_COUNT
    for pilot, titles in ADDED.items():
        entries = {entry["title"]: entry for entry in _sidecar(pilot)["examples"]}
        for title, path in titles.items():
            entry = entries[title]
            assert (entry.get("source", {}).get("path")) == path, (pilot, title)
            assert entry.get("kind", "authored") == ("authored" if path is None else "upstream-sample")


@pytest.mark.parametrize(("pilot", "title", "source_path"), ADDED_CASES)
def test_each_added_example_is_published_verified_with_its_provenance_and_source(
    pilot: str, title: str, source_path: str | None
) -> None:
    commit = _sidecar(pilot)["library_commit"]
    kind = "authored" if source_path is None else "upstream-sample"
    assert len(title.split()) <= 12

    text = _example_chunks(pilot).get(title)
    assert text is not None, f"{pilot}: {title!r} is not served"
    assert re.search(r"^Kind: verified_example$", text, re.MULTILINE)
    assert re.search(rf"^Provenance: {kind}$", text, re.MULTILINE)
    assert re.search(r"^Verification: passed$", text, re.MULTILINE)
    level = re.search(r"^Verification-Level: (\S+)$", text, re.MULTILINE)
    assert level is not None and level.group(1) in PASSING_LEVELS, text[:600]
    assert re.search(r"^Verified-With: \S", text, re.MULTILINE)
    if source_path is None:
        assert "Sample-Source:" not in text
        assert re.search(r"^Authored example: written for foss-mcp", text, re.MULTILINE)
    else:
        assert f"Sample-Source: {source_path}@{commit[:7]}\n" in text
    assert f"Source-Commit: {commit}" in text

    # the published program is the sidecar program
    (entry,) = [example for example in _sidecar(pilot)["examples"] if example["title"] == title]
    assert f"\nExample:\n{entry['code'].strip()}\nSource-Commit: " in text

    points = [point for point in _generation(pilot)["vector_index"]["points"] if point["text"] == text]
    assert len(points) == 1 and len(points[0]["vector"]) == 4096

    cache_path = FIXTURES / "verified_examples" / f"{pilot}.json"
    entries = json.loads(cache_path.read_text(encoding="utf-8"))["entries"]
    assert any(
        item["library_commit"] == commit
        and item["provenance"] == kind
        and item["verified"] is True
        and item["verification_level"] == level.group(1)
        and item["title"] == title
        for item in entries
    ), f"{pilot}: no passing verification-cache verdict for {title!r}"


@pytest.mark.parametrize(("pilot", "title", "source_path"), ADDED_CASES)
def test_each_added_example_is_found_first_by_its_own_title(
    ask, pilot: str, title: str, source_path: str | None
) -> None:
    matches = ask(pilot.replace("_", "/", 1), f"Example: {title}")
    assert matches and matches[0].fqn == f"Example: {title}", [match.fqn for match in matches]


@pytest.mark.parametrize("pilot", sorted(ADDED))
def test_every_sidecar_example_is_served_and_the_pilot_stays_below_the_ceiling(pilot: str) -> None:
    served = _example_chunks(pilot)
    missing = [entry["title"] for entry in _sidecar(pilot)["examples"] if entry["title"] not in served]
    assert not missing, f"{pilot}: sidecar examples not served: {missing}"
    assert len(served) < CEILING_OF_SERVED_EXAMPLES, (pilot, len(served))


# --------------------------------------------------------------------------- disclosures

# (pilot, query, the added example it reaches, a phrase of the known defect that must come with it)
DEFECTS_THAT_FOLLOW = (
    ("page/python", "convert xps to pdf", "Convert an XPS document to PDF", "[Content_Types].xml"),
    (
        "page/python",
        "draw shapes on a new XPS page",
        "Draw shapes on a new XPS page, then export PDF",
        "[Content_Types].xml",
    ),
    ("3d/python", "load 3mf", "Load a 3MF package and read its mesh", "3MF export"),
    ("3d/python", "reimport", D3_LOAD, "Reloading a multi-node scene exported to STL"),
    (
        "cells/python",
        "calculate",
        "Calculate text and logic formulas with the built-in evaluator",
        "silently returns None",
    ),
    ("cells/python", "date", "Write a date value to a cell with a date format", "loses its date-ness"),
    ("slides/python", "clone", "Duplicate a slide with its shapes and text", "RecursionError"),
)


@pytest.mark.parametrize(("pilot", "query", "title", "phrase"), DEFECTS_THAT_FOLLOW)
def test_the_known_defect_of_what_an_added_example_uses_comes_with_it(
    ask, pilot: str, query: str, title: str, phrase: str
) -> None:
    found = [match for match in ask(pilot, query) if match.fqn == f"Example: {title}"]
    assert found, [match.fqn for match in ask(pilot, query)]
    assert any(phrase in line for line in found[0].known_defects), found[0].known_defects


def _probe(
    row: str, pilot: str, number: int, tool: str, args: dict[str, Any], phrases: list[str]
) -> replay.Probe:
    return replay.probe_from_entry(
        {
            "id": f"LIMIT-891-{number}",
            "row": row,
            "pilot": pilot,
            "disposition": "DISCLOSED",
            "probe": {"tool": tool, "args": args},
            "expect": {"result_contains": phrases},
            "evidence": "TC-891",
        },
        "test_example_gap_queries_891",
    )


def test_the_note_python_limitations_say_where_the_sample_files_are() -> None:
    """RD2-163: the examples open named .one files; the limitations answer says they are in testfiles/."""
    probes = [
        _probe(
            "RD2-163",
            "note/python",
            1,
            "get_product_reference",
            {"section": "limitations"},
            ["testfiles/", "0014dbee", "not part of the installed package", "SimpleTable.one"],
        )
    ]
    result = replay.run_in_process(probes, DEMO_MANIFESTS)
    assert [(item.status, item.failures) for item in result.results] == [(replay.MATCH, ())]
    # The files it names are the ones the served examples open.
    named = set()
    for text in _example_chunks("note_python").values():
        named |= set(re.findall(r"[\"']([A-Za-z0-9_]+\.one)[\"']", text))
    assert "FormattedRichText.one" in named


def test_the_barcode_helper_misses_are_disclosed_with_a_limitation_id() -> None:
    """RD2-047: the symbol miss still names nothing, so L-156 says so and says where the answer is."""
    release = RELEASE_DOC.read_text(encoding="utf-8")
    bullet = release[release.index("- **L-156**") :].split("\n- **", 1)[0]
    for phrase in (
        "barcode/python",
        "EciHelper",
        "Gs1Helper",
        "get_product_reference(limitations)",
        "RD2-047",
    ):
        assert phrase in bullet, phrase
    probes = [
        _probe("RD2-047", "barcode/python", number, tool, args, phrases)
        for number, (tool, args, phrases) in enumerate(
            (
                ("search_symbols", {"query": "EciHelper"}, ["no symbol matches 'EciHelper'"]),
                ("search_symbols", {"query": "Gs1Helper"}, ["no symbol matches 'Gs1Helper'"]),
                ("get_product_reference", {"section": "limitations"}, ["EciHelper", "Gs1Helper"]),
                ("search_docs", {"query": "Gs1Helper"}, ["Gs1Helper", "not implemented"]),
                ("lookup", {"query": "EciHelper"}, ["EciHelper", "not implemented"]),
            ),
            start=2,
        )
    ]
    result = replay.run_in_process(probes, DEMO_MANIFESTS)
    assert [(item.id, item.status, item.failures) for item in result.results] == [
        (probe.id, replay.MATCH, ()) for probe in probes
    ]
