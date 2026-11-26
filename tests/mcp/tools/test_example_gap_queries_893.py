"""G3/TC-893 (REQ-G3-014): the open example findings of the TypeScript, Rust, Go and C++ pilots are answered.

``docs/ROUND2_REVIEW.md`` rows RD2-054, RD2-095, RD2-097, RD2-106, RD2-177, RD2-183, RD2-189 and RD2-223 are closed
by this card; RD2-039 stays OPEN (FBX, STL and 3MF are broken or invalid in the library) and gained one Collada
export example. Checked here, offline from the committed files only and with no embedding gateway (the standalone
image's own state):

* every recorded query of a claimed row answers through ``find_examples`` with the example this card adopted (or the
  one it retitled so the query reaches it);
* every adopted example is published as one verified chunk naming its upstream file and commit, with a 4096-dim
  vector point and a passing verification-cache verdict;
* the known-defect disclosures reach the callers who meet the defects, including the limits that keep RD2-106 partly
  unanswered (protection, merge, number format);
* the three doubts about the drafted examples stay resolved: no 3d example writes a 3MF package (the library omits the
  mandatory OPC parts), no Rust example presents load repair options or diagnostics (the library ignores the options
  and records nothing), and the cells/typescript validation example says its rule stays in memory.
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
if str(REPO_ROOT / "scripts" / "audit") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts" / "audit"))

import replay  # noqa: E402

# Titles of the examples this card adopted or retitled, by query-facing constant.
CPP_CONDITIONAL = "Highlight cells in a range with a conditional formatting rule"
CPP_VALIDATION = "Restrict cell input with a whole number data validation rule"
CPP_PAGE_SETUP = "Configure page setup for landscape A4 printing"
CPP_NAMED_RANGE = "Define a named range and read it back after reload"
CPP_FORMULA = "Set a SUM formula on a cell and read it back"
CPP_BOLD = "Bold Header and Number Format on Cells"
RUST_LOAD = "Loading XLSX workbooks: load a file path, bytes or stream"
RUST_STYLE = "Style cells with fonts, solid fill, borders and alignment"
RUST_PAGE_SETUP = "Configure print layout and PageSetup: orientation, paper, area, breaks"
TS_VALIDATION = "Define a drop-down list data validation rule, in memory only"
TS_CSV = "Export the first worksheet as CSV text with toCsv"
PCPP_TEXT = "Text extraction: read all text from a PDF document"
PCPP_TIFF = "Render PDF pages with devices to multi-page or indexed TIFF"
PCPP_STANDARD14 = "Render a Standard14 font page to PNG without embedded fonts"
PCPP_WATERMARK = "Add a diagonal text watermark to a PDF page"
PCPP_IMAGE = "Add a PNG image to a PDF page and verify it"
PCPP_MERGE = "Merge two PDF files and split the result into pages"
PCPP_TABLE = "Draw a table with rows and cells on a PDF page"
PCPP_METADATA = "Update a document's metadata: title, author and subject, then read back"
GO_CREATE = "Create a new PDF document and add text to it"
GO_ROTATE = "Rotate selected pages of a PDF document clockwise"
GO_CROP = "Crop a PDF page by setting its crop box"
GO_ANNOTATE = "Annotate a page: add highlight and sticky note annotations"
GO_SIGN = "Digitally sign a PDF and verify the signature"
GO_REDACT = "Redact sensitive text from a PDF page"
GO_SEARCH = "Locate a phrase: search text across an entire document"
PTS_WATERMARK = "Add a diagonal text watermark to every page"
PTS_SIGN = "Signing a PDF: add a digital signature and verify it"
PTS_PDFA = "Validate PDF/A (PDFA) compliance and convert a document toward PDF/A"
PTS_MERGE = "Merge PDF documents and split them into pages again"
PTS_TABLE = "Build a table with rows and cells on a page"
PTS_ROTATE = "Rotate PDF pages and keep the rotation after saving"
PTS_FLOW = "Flow layout: headings and paragraphs in two columns"
PTS_CONVERT = "Convert a PDF to HTML, Markdown and DOCX, even encrypted and password-protected"
TS3D_COLLADA = "Export a cube mesh to Collada DAE"

# (ledger row, pilot) -> the recorded queries and the example each one must reach (within the first five answers).
ANSWERS: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("RD2-054", "cells/cpp"): (
        ("formula", CPP_FORMULA),
        ("named range", CPP_NAMED_RANGE),
        ("conditional formatting", CPP_CONDITIONAL),
        ("conditional", CPP_CONDITIONAL),
        ("validation", CPP_VALIDATION),
        ("data validation", CPP_VALIDATION),
        ("page setup", CPP_PAGE_SETUP),
        ("style", CPP_BOLD),
    ),
    ("RD2-095", "cells/rust"): (
        ("style", RUST_STYLE),
        ("font", RUST_STYLE),
        ("loading", RUST_LOAD),
        ("page setup", RUST_PAGE_SETUP),
        ("pagesetup", RUST_PAGE_SETUP),
    ),
    ("RD2-097", "cells/rust"): (
        ("load", RUST_LOAD),
        ("formula", "Restrict cell input with a custom formula validation rule"),
        ("load a workbook", RUST_LOAD),
        ("save", "Create, Save, and Reload a Workbook"),
    ),
    ("RD2-106", "cells/typescript"): (
        ("data validation", TS_VALIDATION),
        ("validation", TS_VALIDATION),
        ("addDataValidation", TS_VALIDATION),
        ("csv", TS_CSV),
        ("toCsv", TS_CSV),
    ),
    ("RD2-177", "pdf/cpp"): (
        ("tiff", PCPP_TIFF),
        ("devices", PCPP_TIFF),
        ("indexed", PCPP_TIFF),
        ("standard14", PCPP_STANDARD14),
        ("font", PCPP_STANDARD14),
        ("extraction", PCPP_TEXT),
        ("text extraction", PCPP_TEXT),
        ("text", PCPP_TEXT),
        ("image", PCPP_IMAGE),
        ("split", PCPP_MERGE),
        ("merge", PCPP_MERGE),
        ("table", PCPP_TABLE),
        ("metadata", PCPP_METADATA),
    ),
    ("RD2-183", "pdf/cpp"): (("watermark", PCPP_WATERMARK),),
    ("RD2-189", "pdf/go"): (
        ("text", GO_CREATE),
        ("create", GO_CREATE),
        ("create document", GO_CREATE),
        ("rotate", GO_ROTATE),
        ("crop", GO_CROP),
        ("annotate", GO_ANNOTATE),
        ("annotation", GO_ANNOTATE),
        ("search", GO_SEARCH),
        ("sign", GO_SIGN),
        ("signature", GO_SIGN),
        ("redact", GO_REDACT),
    ),
    ("RD2-223", "pdf/typescript"): (
        ("watermark", PTS_WATERMARK),
        ("table", PTS_TABLE),
        ("merge", PTS_MERGE),
        ("split", PTS_MERGE),
        ("rotate", PTS_ROTATE),
        ("pdfa", PTS_PDFA),
        ("convert to PDF/A", PTS_PDFA),
        ("flow", PTS_FLOW),
        ("signature", PTS_SIGN),
        ("encrypt", PTS_CONVERT),
        ("password", PTS_CONVERT),
    ),
    # RD2-039 stays OPEN; this query is the one its new example answers.
    ("RD2-039", "3d/typescript"): (("collada", TS3D_COLLADA),),
}

# pilot -> title -> the upstream file the adopted example names in its source block.
ADOPTED: dict[str, dict[str, str]] = {
    "3d_typescript": {TS3D_COLLADA: "tests/test_collada_exporter.test.ts"},
    "cells_cpp": {
        CPP_CONDITIONAL: "README.md",
        CPP_VALIDATION: "README.md",
        CPP_PAGE_SETUP: "README.md",
        CPP_NAMED_RANGE: "README.md",
        CPP_FORMULA: "README.md",
    },
    "cells_rust": {RUST_LOAD: "samples/loading.rs", RUST_STYLE: "samples/styles.rs"},
    "cells_typescript": {TS_VALIDATION: "examples/data_validation.ts", TS_CSV: "README.md"},
    "pdf_cpp": {
        PCPP_TEXT: "examples/04_text_extraction.cpp",
        PCPP_TIFF: "examples/08_render_tiff.cpp",
        PCPP_STANDARD14: "examples/11_render_standard14.cpp",
        PCPP_WATERMARK: "tests/watermark_artifact_smoke_test.cpp",
        PCPP_IMAGE: "tests/page_add_image_stream_smoke_test.cpp",
        PCPP_MERGE: "tests/facades_pdf_file_editor_ops_smoke_test.cpp",
        PCPP_TABLE: "tests/table_render_smoke_test.cpp",
    },
    "pdf_go": {
        GO_CREATE: "README.md",
        GO_ROTATE: "document_test.go",
        GO_CROP: "page_boxes_test.go",
        GO_ANNOTATE: "_examples/feature_showcase/main.go",
        GO_SIGN: "README.md",
        GO_REDACT: "redact_apply_test.go",
    },
    "pdf_typescript": {
        PTS_WATERMARK: "examples/feature-showcase/furniture.ts",
        PTS_SIGN: "examples/feature-showcase/signing.ts",
        PTS_PDFA: "examples/feature-showcase/compliance.ts",
        PTS_MERGE: "README.md",
        PTS_TABLE: "README.md",
        PTS_ROTATE: "README.md",
        PTS_FLOW: "README.md",
    },
}
PASSING_LEVELS = {"ran-produced-output", "ran-exit0"}

QUERY_CASES = [
    pytest.param(row, pilot, query, title, id=f"{row}-{pilot}-{query}")
    for (row, pilot), pairs in ANSWERS.items()
    for query, title in pairs
]
ADOPTED_CASES = [
    pytest.param(pilot, title, path, id=f"{pilot}-{title[:40]}")
    for pilot, titles in ADOPTED.items()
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
    root = tmp_path_factory.mktemp("gap-queries-893")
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


# --------------------------------------------------------------------------- the adopted examples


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


@pytest.mark.parametrize(("pilot", "title", "source_path"), ADOPTED_CASES)
def test_each_adopted_example_is_published_verified_with_its_source(
    pilot: str, title: str, source_path: str
) -> None:
    (entry,) = [example for example in _sidecar(pilot)["examples"] if example["title"] == title]
    commit = _sidecar(pilot)["library_commit"]
    assert entry["kind"] == "upstream-sample"
    assert entry["source"]["path"] == source_path
    assert entry["source"]["commit"] == commit
    assert entry["source"]["license"] == "MIT"
    assert len(title.split()) <= 12

    text = _example_chunks(pilot).get(title)
    assert text is not None, f"{pilot}: {title!r} is not served"
    assert re.search(r"^Provenance: upstream-sample$", text, re.MULTILINE)
    assert re.search(r"^Verification: passed$", text, re.MULTILINE)
    level = re.search(r"^Verification-Level: (\S+)$", text, re.MULTILINE)
    assert level is not None and level.group(1) in PASSING_LEVELS, text[:600]
    assert re.search(r"^Verified-With: \S", text, re.MULTILINE)
    assert f"Sample-Source: {source_path}@{commit[:7]}\n" in text
    assert f"Source-Commit: {commit}" in text

    points = [point for point in _generation(pilot)["vector_index"]["points"] if point["text"] == text]
    assert len(points) == 1 and len(points[0]["vector"]) == 4096

    cache_path = FIXTURES / "verified_examples" / f"{pilot}.json"
    entries = json.loads(cache_path.read_text(encoding="utf-8"))["entries"]
    assert any(
        item["library_commit"] == commit
        and item["provenance"] == "upstream-sample"
        and item["verified"] is True
        and item["verification_level"] == level.group(1)
        and item["title"] == title
        for item in entries
    ), f"{pilot}: no passing verification-cache verdict for {title!r}"


@pytest.mark.parametrize("pilot", sorted(ADOPTED))
def test_the_served_examples_are_exactly_the_sidecar_titles_it_adopted(pilot: str) -> None:
    sidecar_titles = [example["title"] for example in _sidecar(pilot)["examples"]]
    assert len(set(sidecar_titles)) == len(sidecar_titles)
    served = _example_chunks(pilot)
    missing = [title for title in sidecar_titles if title not in served]
    assert not missing, f"{pilot}: sidecar examples not served: {missing}"


# --------------------------------------------------------------------------- disclosures

DISCLOSED = (
    ("cells/typescript", "data validation", TS_VALIDATION, "have zero effect on the saved file"),
    ("cells/typescript", "csv", TS_CSV, "export only the first worksheet"),
    ("cells/cpp", "formula", CPP_FORMULA, "never calculate or cache a formula result"),
    ("3d/typescript", "collada", TS3D_COLLADA, "falls through to the OBJ exporter"),
)


@pytest.mark.parametrize(("pilot", "query", "title", "phrase"), DISCLOSED)
def test_the_known_defect_of_what_an_example_uses_comes_with_it(
    ask, pilot: str, query: str, title: str, phrase: str
) -> None:
    (match,) = [m for m in ask(pilot, query) if m.fqn == f"Example: {title}"]
    assert any(phrase in line for line in match.known_defects), match.known_defects


def _probe(number: int, tool: str, args: dict[str, Any], phrase: str) -> replay.Probe:
    return replay.probe_from_entry(
        {
            "id": f"LIMIT-{number}",
            "row": "RD2-106",
            "pilot": "cells/typescript",
            "disposition": "DISCLOSED",
            "probe": {"tool": tool, "args": args},
            "expect": {"result_contains": [phrase]},
            "evidence": "TC-893",
        },
        "test_example_gap_queries_893",
    )


def test_what_still_misses_on_cells_typescript_is_disclosed_where_callers_look() -> None:
    probes = [
        _probe(1, "get_product_reference", {"section": "limitations"}, "writes no protection"),
        _probe(
            2,
            "get_symbol",
            {"fqn": "aspose_cells.worksheet.Worksheet"},
            "mergeCells() in excel-cells 1.0.0 has zero effect",
        ),
        _probe(
            3,
            "get_symbol",
            {"fqn": "aspose_cells.style.Style"},
            "setNumberFormat() in excel-cells 1.0.0 silently drops",
        ),
    ]
    result = replay.run_in_process(probes, DEMO_MANIFESTS)
    assert [(item.id, item.status, item.failures) for item in result.results] == [
        (probe.id, replay.MATCH, ()) for probe in probes
    ]


# --------------------------------------------------------------------------- the drafted examples' three doubts


def test_no_3d_typescript_example_writes_a_3mf_package() -> None:
    """The 3MF exporter writes only ``3D/3dmodel.model`` (no ``[Content_Types].xml``, no ``_rels/.rels``), so the
    package it produces cannot be opened by an independent 3MF reader."""
    for title, text in _example_chunks("3d_typescript").items():
        assert "ThreeMfSaveOptions" not in text and ".3mf'" not in text, title


def test_no_rust_example_presents_load_repair_options_or_diagnostics() -> None:
    """``Workbook::load_xlsx_with_options`` never reads the repair flags and nothing records a load diagnostic."""
    for title, text in _example_chunks("cells_rust").items():
        for word in ("try_repair_package", "try_repair_xml", "get_load_diagnostics", "load_diagnostics"):
            assert word not in text, (title, word)


def test_the_cells_typescript_validation_example_says_the_rule_stays_in_memory() -> None:
    assert "in memory only" in TS_VALIDATION
    text = _example_chunks("cells_typescript")[TS_VALIDATION]
    assert "never writes data validation to .xlsx" in text
