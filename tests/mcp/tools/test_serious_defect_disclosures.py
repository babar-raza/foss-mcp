"""TC-902 (G3, REQ-G3-015): the serious library defects that independent runs reported on 2026-11-26, disclosed where a
caller meets them.

Every entry below was reproduced on 2026-11-26 before it was recorded (its ``evidence.repro`` says how). Each one must
reach the affected symbols, the ``limitations`` and ``freshness`` answers, so that a caller who knows no symbol name
still sees it, and exactly the served examples listed here, asked through the real server of each pilot over the
committed demo manifests.

Four entries follow one or more examples that do not exercise them, because the code of the example that does names no
symbol that only it names (a registry entry binds to symbol names, not to example titles). Those examples are listed
apart, in ``_UNAVOIDABLE_EXTRA``, so that the list cannot grow unnoticed.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from foss_mcp.indexing.known_defects import KnownDefect, load_known_defects
from foss_mcp.mcp.tools.get_symbol import extract_fqn
from tests.conformance.corpus import ConformanceCorpus, load_demo_manifests_corpus

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _directory in (_REPO_ROOT / "scripts" / "audit", _REPO_ROOT / "infra"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

import replay  # noqa: E402

# (pilot, entry id) -> the served examples that exercise the described behaviour; every one of them carries the entry.
_EXERCISING: dict[tuple[str, str], tuple[str, ...]] = {
    ("cells__java", "CELLS-JAVA-005"): (
        "Load an existing workbook with options and inspect load diagnostics",
    ),
    # No served pdf/cpp example signs or verifies.
    ("pdf__cpp", "PDF-CPP-014"): (),
    ("pdf__cpp", "PDF-CPP-015"): (),
    ("3d__net", "3D-NET-008"): (
        "Save a Box Mesh as an STL File",
        "Save a Cylinder Mesh as STL and Reload Its Polygon Count",
    ),
    ("3d__net", "3D-NET-018"): ("Save a Scene as glTF and Count Its Nodes and Meshes",),
    ("3d__net", "3D-NET-019"): ("Round-Trip a Multi-Entity Scene Through Microsoft 3MF",),
    ("3d__net", "3D-NET-020"): (
        "Assign Lambert and Phong materials to scene objects",
        "Convert box, cylinder, sphere and torus primitives to meshes",
        "Round-Trip a Multi-Entity Scene Through Microsoft 3MF",
        "Save a Box Mesh as an STL File",
        "Save a Cylinder Mesh as STL and Reload Its Polygon Count",
        "Save a Scene as glTF and Count Its Nodes and Meshes",
    ),
    # It sets binaryMode, the option whose save throws, and presents it as a working configuration; it saves nothing.
    ("3d__typescript", "3D-TYPESCRIPT-011"): ("Configure OBJ load options and binary glTF save options",),
    # No served 3d/typescript example imports or exports a file or sets a rotation.
    ("3d__typescript", "3D-TYPESCRIPT-012"): (),
    ("3d__typescript", "3D-TYPESCRIPT-013"): (),
    ("3d__typescript", "3D-TYPESCRIPT-014"): (),
    ("3d__typescript", "3D-TYPESCRIPT-015"): (),
    ("3d__typescript", "3D-TYPESCRIPT-016"): (),
    ("page__python", "PAGE-PYTHON-012"): (
        "Attach and Remove a Print Ticket Scoped to One XPS Fixed Page",
        # TC-891: both new XPS examples build a new XPS document.
        "Convert an XPS document to PDF",
        "Draw shapes on a new XPS page, then export PDF",
        "Reorder XPS Fixed Pages by Inserting and Removing Them by Index",
    ),
    ("page__python", "PAGE-PYTHON-013"): ("Round-Trip an XMP Packet Through a Save and Reload",),
    ("email__net", "EML-NET-008"): (
        "Convert EML to MSG",
        "Create a message with recipients and attachments, then reload it from memory",
        "Create and Save an MSG Message",
        "Nest a mail item inside another and confirm it round-trips in memory",
        "Round-Trip an Arbitrary MAPI Property Beyond the Strongly-Typed Ones",
    ),
    ("email__cpp", "EMAIL-CPP-009"): (
        "Create a Message, Save It to Memory, and Reload It From Bytes",
        "Create a message and save it as both MSG and EML",
        "Dump the Low-Level MSG Storage Tree of a Saved Mail Item",
    ),
    ("slides__python", "SLIDES-PY-009"): ("Apply a Circle Slide Transition With a Timed Automatic Advance",),
    ("slides__python", "SLIDES-PY-010"): ("Create a Table, Merge Cells and Verify Round-Trip Persistence",),
}

# Examples that carry an entry without exercising it (see the module docstring).
_UNAVOIDABLE_EXTRA: dict[tuple[str, str], tuple[str, ...]] = {
    # Refs unchanged by this card: the box STL example names no STL type, so the entry stays on Scene.
    ("3d__net", "3D-NET-008"): (
        "Assign Lambert and Phong materials to scene objects",
        "Convert box, cylinder, sphere and torus primitives to meshes",
        "Recursively Count Every Descendant Node Across a Multi-Level Child Hierarchy",
        "Round-Trip a Multi-Entity Scene Through Microsoft 3MF",
        "Save a Scene as glTF and Count Its Nodes and Meshes",
    ),
    # The 3MF example names no 3MF type; Sphere is its rarest name.
    ("3d__net", "3D-NET-019"): (
        "Assign Lambert and Phong materials to scene objects",
        "Convert box, cylinder, sphere and torus primitives to meshes",
    ),
    # The XMP example names only PsDocument. TC-891: its two new PostScript examples name PsDocument too and call no
    # set_xmp.
    ("page__python", "PAGE-PYTHON-013"): (
        "Create a PS page, draw text on its PsCanvas, convert to PDF",
        "Insert and Remove Document Pages by Index While Tracking Page Size",
        "Render a PostScript file to PNG and TIFF images",
    ),
    # The EML-only example names MapiMessage, as every MSG example does.
    ("email__net", "EML-NET-008"): ("Round-trip a message through EML bytes entirely in memory",),
}

# (pilot, entry id, the name a caller asks get_symbol for)
_SYMBOL_QUERIES: tuple[tuple[str, str, str], ...] = (
    ("cells__java", "CELLS-JAVA-005", "org.aspose.cells_foss.LoadOptions"),
    ("cells__java", "CELLS-JAVA-005", "org.aspose.cells_foss.LoadDiagnostics.hasRepairs"),
    ("pdf__cpp", "PDF-CPP-014", "Aspose::Pdf::Forms::Signature.Verify"),
    ("pdf__cpp", "PDF-CPP-014", "Aspose::Pdf::Facades::PdfFileSignature.VerifySignature"),
    ("pdf__cpp", "PDF-CPP-014", "Aspose::Pdf::Forms::PKCS7"),
    ("pdf__cpp", "PDF-CPP-015", "Aspose::Pdf::Facades::PdfFileSignature.Sign"),
    ("pdf__cpp", "PDF-CPP-015", "Aspose::Pdf::Facades::PdfFileSignature.SetCertificate"),
    ("pdf__cpp", "PDF-CPP-015", "Aspose::Pdf::Forms::PKCS7Detached"),
    ("3d__net", "3D-NET-008", "Aspose.ThreeD.Scene"),
    ("3d__net", "3D-NET-018", "Aspose.ThreeD.Formats.GltfSaveOptions"),
    ("3d__net", "3D-NET-018", "Aspose.ThreeD.FileFormat"),
    ("3d__net", "3D-NET-019", "Aspose.ThreeD.Formats.Microsoft3MFSaveOptions"),
    ("3d__net", "3D-NET-020", "Aspose.ThreeD.Entities.Box"),
    ("3d__net", "3D-NET-020", "Aspose.ThreeD.Entities.Torus.ToMesh"),
    ("3d__typescript", "3D-TYPESCRIPT-011", "aspose.threed.formats.gltf.GltfSaveOptions.GltfSaveOptions"),
    ("3d__typescript", "3D-TYPESCRIPT-011", "GltfExporter"),
    ("3d__typescript", "3D-TYPESCRIPT-012", "FbxImporter"),
    ("3d__typescript", "3D-TYPESCRIPT-013", "StlImporter"),
    ("3d__typescript", "3D-TYPESCRIPT-014", "ThreeMfImporter"),
    ("3d__typescript", "3D-TYPESCRIPT-015", "ObjExporter"),
    ("3d__typescript", "3D-TYPESCRIPT-016", "Transform.setEulerAngles"),
    ("page__python", "PAGE-PYTHON-012", "aspose.page.xps.XpsDocument"),
    ("page__python", "PAGE-PYTHON-013", "aspose.page.ps.document.PsDocument.set_xmp"),
    ("email__net", "EML-NET-008", "Aspose.Email.Foss.Msg.MapiMessage.Save"),
    ("email__cpp", "EMAIL-CPP-009", "aspose::email::foss::msg::mapi_message"),
    ("slides__python", "SLIDES-PY-009", "aspose.slides_foss.slideshow.SlideShowTransition"),
    ("slides__python", "SLIDES-PY-010", "aspose.slides_foss.ShapeCollection.ShapeCollection.add_table"),
    ("slides__python", "SLIDES-PY-010", "aspose.slides_foss.Table"),
)

_PILOTS = sorted({pilot for pilot, _ in _EXERCISING})
_ENTRIES = sorted(_EXERCISING)


def _entry(pilot: str, defect_id: str) -> KnownDefect:
    family, platform = pilot.split("__")
    found = [defect for defect in load_known_defects(family, platform) if defect.id == defect_id]
    assert len(found) == 1, f"{defect_id} is not recorded for {pilot}"
    return found[0]


def _carries(lines: Any, entry: KnownDefect) -> bool:
    return any(entry.summary in line and entry.user_action in line for line in lines)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> ConformanceCorpus:
    return load_demo_manifests_corpus(tmp_path_factory.mktemp("tc902-corpus"))


def _examples(corpus: ConformanceCorpus, pilot: str) -> dict[str, str]:
    """Title (without the ``Example: `` prefix) -> code, for every served example of *pilot*."""
    examples = {}
    for chunk in corpus.pilots[pilot].documents:
        fqn = extract_fqn(chunk["text"]) or ""
        if fqn.startswith("Example: "):
            examples[fqn.removeprefix("Example: ")] = chunk["text"].split("\nExample:\n", 1)[1]
    return examples


def _ask(pilot: str, calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    probes = [
        replay.Probe(str(number), "TC-902", pilot.replace("__", "/"), "OPEN", tool, args, {}, "test", "test")
        for number, (tool, args) in enumerate(calls)
    ]
    with replay.no_embedding_gateway_env():
        _tools, answers = replay.in_process_ask()(pilot.replace("__", "/"), probes)
    results = []
    for probe in probes:
        answer = answers[probe.id]
        assert not answer.failure and not answer.is_error, (pilot, probe.tool, answer.failure, answer.text)
        results.append(replay.result_of(answer))
    return results


@pytest.fixture(scope="module")
def example_answers(corpus: ConformanceCorpus) -> Callable[[str], dict[str, tuple[str, ...]]]:
    """Title -> the ``known_defects`` lines ``find_examples`` serves for it, asked once per pilot."""
    cache: dict[str, dict[str, tuple[str, ...]]] = {}

    def of(pilot: str) -> dict[str, tuple[str, ...]]:
        if pilot not in cache:
            titles = sorted(_examples(corpus, pilot))
            assert titles, pilot
            answers = _ask(pilot, [("find_examples", {"query": f"Example: {title}"}) for title in titles])
            assert [answer[0]["fqn"] for answer in answers] == [f"Example: {title}" for title in titles]
            cache[pilot] = {
                title: tuple(answer[0]["known_defects"])
                for title, answer in zip(titles, answers, strict=True)
            }
        return cache[pilot]

    return of


@pytest.mark.parametrize("pilot, defect_id", _ENTRIES)
def test_entry_is_open_dated_and_its_refs_are_real_indexed_symbols(
    corpus: ConformanceCorpus, pilot: str, defect_id: str
) -> None:
    entry = _entry(pilot, defect_id)
    assert entry.status == "open"
    assert entry.evidence.verified_on.date == "2026-11-26"
    assert entry.subject.kind == "package"
    indexed = {extract_fqn(chunk["text"]) for chunk in corpus.pilots[pilot].symbol_chunks()}
    family_package_refs = {"Aspose.3D.FOSS"}
    assert set(entry.subject.refs) - family_package_refs <= indexed, set(entry.subject.refs) - indexed


@pytest.mark.parametrize("pilot", _PILOTS)
def test_every_entry_reaches_the_limitations_and_freshness_answers(pilot: str) -> None:
    """A caller who knows no symbol name meets every entry, the data-loss and security ones included."""
    limitations, freshness = _ask(
        pilot, [("get_product_reference", {"section": "limitations"}), ("report_index_freshness", {})]
    )
    for _, defect_id in (key for key in _ENTRIES if key[0] == pilot):
        entry = _entry(pilot, defect_id)
        assert entry.summary in limitations["text"] and entry.user_action in limitations["text"], defect_id
        assert _carries(freshness["known_defects"], entry), defect_id


@pytest.mark.parametrize("pilot", _PILOTS)
def test_every_entry_reaches_the_affected_symbols(pilot: str) -> None:
    queries = [(defect_id, name) for query_pilot, defect_id, name in _SYMBOL_QUERIES if query_pilot == pilot]
    assert {defect_id for defect_id, _ in queries} == {d for p, d in _ENTRIES if p == pilot}
    answers = _ask(pilot, [("get_symbol", {"fqn": name}) for _, name in queries])
    for (defect_id, name), answer in zip(queries, answers, strict=True):
        assert isinstance(answer, dict) and answer.get("found", True), (name, answer)
        assert _carries(answer["known_defects"], _entry(pilot, defect_id)), (defect_id, name)


@pytest.mark.parametrize("pilot, defect_id", _ENTRIES)
def test_search_symbols_carries_the_entry_on_its_refs(pilot: str, defect_id: str) -> None:
    entry = _entry(pilot, defect_id)
    refs = [ref for ref in entry.subject.refs if ref != "Aspose.3D.FOSS"]
    answers = _ask(pilot, [("search_symbols", {"query": ref}) for ref in refs])
    for ref, matches in zip(refs, answers, strict=True):
        assert any(_carries(match.get("known_defects", ()), entry) for match in matches), (defect_id, ref)


@pytest.mark.parametrize("pilot, defect_id", _ENTRIES)
def test_entry_follows_exactly_the_pinned_examples(
    example_answers: Callable[[str], dict[str, tuple[str, ...]]], pilot: str, defect_id: str
) -> None:
    entry = _entry(pilot, defect_id)
    answers = example_answers(pilot)
    exercising = set(_EXERCISING[(pilot, defect_id)])
    extra = set(_UNAVOIDABLE_EXTRA.get((pilot, defect_id), ()))
    assert not exercising & extra
    assert exercising | extra <= set(answers), (exercising | extra) - set(answers)
    carrying = {title for title, lines in answers.items() if _carries(lines, entry)}
    assert carrying == exercising | extra


# (pilot, entry id, a pattern over the served code that means "this example exercises the entry"). Derived from the code,
# not from titles, so a new served example that does the broken thing fails here if the entry cannot reach it.
_CODE_MARKS: tuple[tuple[str, str, str], ...] = (
    # a workbook loaded from a file the program did not write itself
    ("cells__java", "CELLS-JAVA-005", r'new Workbook\("[^"]*\.xlsx"'),
    ("pdf__cpp", "PDF-CPP-014", r"PdfFileSignature|PKCS[17]|Forms::Signature"),
    ("pdf__cpp", "PDF-CPP-015", r"PdfFileSignature|PKCS[17]|Forms::Signature"),
    ("3d__net", "3D-NET-008", r'\.stl"'),
    ("3d__net", "3D-NET-018", r"GLTF2|GltfSaveOptions\("),
    ("3d__net", "3D-NET-019", r'\.3mf"'),
    ("3d__net", "3D-NET-020", r"new (Box|Sphere|Torus|Cylinder|Pyramid)\("),
    ("3d__typescript", "3D-TYPESCRIPT-011", r"binaryMode|\.glb\b|\.gltf['\"]"),
    ("3d__typescript", "3D-TYPESCRIPT-012", r"FbxImporter|\.fbx\b"),
    ("3d__typescript", "3D-TYPESCRIPT-013", r"StlImporter|\.stl['\"]"),
    ("3d__typescript", "3D-TYPESCRIPT-014", r"ThreeMf|\.3mf\b"),
    ("3d__typescript", "3D-TYPESCRIPT-015", r"ObjExporter|\.save\([^)]*\.obj"),
    ("3d__typescript", "3D-TYPESCRIPT-016", r"setEulerAngles|fromEulerAngle"),
    ("page__python", "PAGE-PYTHON-012", r"XpsDocument\.create\("),
    ("page__python", "PAGE-PYTHON-013", r"\.set_xmp\("),
    ("email__net", "EML-NET-008", r"\bmessage\.Save\(|\bouter\.Save\("),
    ("email__cpp", "EMAIL-CPP-009", r"message\.save\("),
    ("slides__python", "SLIDES-PY-009", r"slide_show_transition"),
    ("slides__python", "SLIDES-PY-010", r"\.add_table\("),
)


@pytest.mark.parametrize("pilot, defect_id, pattern", _CODE_MARKS)
def test_every_example_whose_code_exercises_the_entry_carries_it(
    corpus: ConformanceCorpus,
    example_answers: Callable[[str], dict[str, tuple[str, ...]]],
    pilot: str,
    defect_id: str,
    pattern: str,
) -> None:
    marked = {title for title, code in _examples(corpus, pilot).items() if re.search(pattern, code)}
    assert marked == set(_EXERCISING[(pilot, defect_id)])
    entry = _entry(pilot, defect_id)
    answers = example_answers(pilot)
    assert all(_carries(answers[title], entry) for title in marked)


def test_the_code_marks_cover_every_entry() -> None:
    assert sorted((pilot, defect_id) for pilot, defect_id, _ in _CODE_MARKS) == _ENTRIES


# --------------------------------------------------------------------------------------------
# what each entry must say: the observed facts, and the limits of what was proven
# --------------------------------------------------------------------------------------------

_MUST_SAY: dict[tuple[str, str], tuple[str, ...]] = {
    ("cells__java", "CELLS-JAVA-005"): ("DATA LOSS", "absolute targets", "no cells and no error", "empty"),
    ("pdf__cpp", "PDF-CPP-014"): ("SECURITY", "always returns true", "altered inside the signed range"),
    ("pdf__cpp", "PDF-CPP-015"): ("SECURITY", "ignores the caller's certificate", "Test Signer", "published"),
    ("3d__net", "3D-NET-008"): ("written as doubles", "62 bytes, not 50"),
    ("3d__net", "3D-NET-018"): ("26.1.0", "GLTF2", "does not compile"),
    ("3d__net", "3D-NET-019"): ("declares utf-16 but holds UTF-8", "leading space"),
    ("3d__net", "3D-NET-020"): ("Box", "Cylinder", "Torus", "Sphere", "twice"),
    ("3d__typescript", "3D-TYPESCRIPT-011"): ("DATA LOSS", "corrupts index data", "RangeError"),
    ("3d__typescript", "3D-TYPESCRIPT-012"): ("throw", "empty mesh with no error"),
    ("3d__typescript", "3D-TYPESCRIPT-013"): ("normal as its first vertex",),
    ("3d__typescript", "3D-TYPESCRIPT-014"): ("rotation[0].eulerAngles is not a function", "no file"),
    ("3d__typescript", "3D-TYPESCRIPT-015"): ("DATA LOSS", "no file and no error"),
    ("3d__typescript", "3D-TYPESCRIPT-016"): ("rx turns about Y, ry about Z and rz about X",),
    ("page__python", "PAGE-PYTHON-012"): ("[Content_Types].xml", "strict"),
    ("page__python", "PAGE-PYTHON-013"): ("%%BeginXMP", "Ghostscript"),
    ("email__net", "EML-NET-008"): ("__nameid_version1.0", "strict reader rejects"),
    ("email__cpp", "EMAIL-CPP-009"): ("__nameid_version1.0", "strict reader rejects"),
    ("slides__python", "SLIDES-PY-009"): ("26.8.0", "schema-invalid", "4e63447b"),
    ("slides__python", "SLIDES-PY-010"): ("26.8.0", "schema-invalid", "4e63447b"),
}


@pytest.mark.parametrize("pilot, defect_id", _ENTRIES)
def test_entry_summary_states_what_was_observed(pilot: str, defect_id: str) -> None:
    summary = _entry(pilot, defect_id).summary
    for phrase in _MUST_SAY[(pilot, defect_id)]:
        assert phrase in summary, (defect_id, phrase)


def test_the_signing_entry_states_what_was_not_run() -> None:
    entry = _entry("pdf__cpp", "PDF-CPP-015")
    assert "Certify and the other architectures were not run" in entry.evidence.repro
    assert entry.applies_to.indexed_commit == "4b83c9fec1e37fd205156770161f6843bac00ceb"


def test_the_fbx_save_entry_says_that_no_file_is_written_for_a_child_node_mesh() -> None:
    """Corrected by this card: the library creates no file, not a 0-byte one."""
    entry = _entry("3d__typescript", "3D-TYPESCRIPT-FBX-001")
    assert "no file is written at all" in entry.summary
    assert "0-byte" not in entry.summary + entry.user_action + entry.evidence.repro


def test_the_3d_net_hazard_describes_binary_stl_as_it_was_verified() -> None:
    """The project's own limitations paragraph says what 3D-NET-008 now says, not only that the header disagrees."""
    (limitations,) = _ask("3d__net", [("get_product_reference", {"section": "limitations"})])
    text = " ".join(limitations["text"].split())
    assert (
        "Binary STL (3D-NET-008): normals are written as doubles, so each triangle record is 62 bytes, not 50, "
        "and the published package has no ASCII STL option." in text
    )
    assert "does not match the size of the written file" not in text
