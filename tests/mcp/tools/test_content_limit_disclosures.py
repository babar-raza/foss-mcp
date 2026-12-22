"""G3/TC-884 (REQ-G3-015): each limit of the indexed snapshot or of the upstream library that this card disclosed
reaches a caller, and each measured fact a limitation in docs/RELEASE.md section 8 states is what the server
still answers.

Every call goes through the real server (``infra/serve_stdio.build_stdio_server``) over the committed
``infra/demo-manifests``, with the embedding-gateway variables unset: the same path ``scripts/audit/replay.py``
uses. Offline and read-only. The upstream facts behind each entry were verified against the pinned sources and
the public packages when the entry was written (see each entry's ``evidence.repro``).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

from foss_mcp.indexing.known_defects import load_known_defects

REPO_ROOT = Path(__file__).resolve().parents[3]
for _directory in (REPO_ROOT / "scripts" / "audit", REPO_ROOT / "infra"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

import replay  # noqa: E402

LIMITATIONS = ("get_product_reference", {"section": "limitations"})
FRESHNESS = ("report_index_freshness", {})


def _ask(pilot: str, calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    probes = [
        replay.Probe(str(number), "RD2-062", pilot, "OPEN", tool, args, {}, "test", "test")
        for number, (tool, args) in enumerate(calls)
    ]
    with replay.no_embedding_gateway_env():
        _tools, answers = replay.in_process_ask()(pilot, probes)
    results = []
    for probe in probes:
        answer = answers[probe.id]
        assert not answer.failure and not answer.is_error, (pilot, probe.tool, answer.failure, answer.text)
        results.append(replay.result_of(answer))
    return results


def _entry(pilot: str, entry_id: str):
    family, platform = pilot.split("/")
    found = [defect for defect in load_known_defects(family, platform) if defect.id == entry_id]
    assert len(found) == 1, f"{entry_id} is not recorded for {pilot}"
    return found[0]


def _says(lines: list[str], entry) -> bool:
    return any(entry.summary in line and entry.user_action in line for line in lines)


# --------------------------------------------------------------------------- every new entry is reachable


@pytest.mark.parametrize(
    "pilot, entry_id, fqn",
    [
        ("pdf/python", "PDF-PYTHON-001", "aspose_pdf.facades.PdfFileSecurity"),
        ("cells/go", "CELLS-GO-014", "Workbook.ExportToCSV"),
        ("cells/go", "CELLS-GO-014", "Worksheet.ToCSV"),
        ("cells/net", "CELLS-NET-010", "Aspose.Cells_FOSS.Cell"),
        ("cells/net", "CELLS-NET-010", "Aspose.Cells_FOSS.Cell.Formula"),
        ("3d/net", "3D-NET-007", "Aspose.ThreeD.Formats.A3dwSaveOptions"),
        ("3d/net", "3D-NET-007", "Aspose.ThreeD.Render.Renderer"),
        ("3d/net", "3D-NET-007", "Aspose.ThreeD.Entities.TriMesh<T>"),
        ("3d/net", "3D-NET-016", "Aspose.ThreeD.Formats.ColladaSaveOptions"),
        ("3d/net", "3D-NET-016", "Aspose.ThreeD.Formats.ColladaTransformStyle"),
        ("3d/net", "3D-NET-017", "Aspose.ThreeD.Shading.PbrMaterial"),
    ],
)
def test_get_symbol_carries_the_entry(pilot: str, entry_id: str, fqn: str) -> None:
    (answer,) = _ask(pilot, [("get_symbol", {"fqn": fqn})])
    assert answer["found"] is True, answer
    assert _says(answer["known_defects"], _entry(pilot, entry_id)), answer["known_defects"]


@pytest.mark.parametrize(
    "pilot, entry_id",
    [
        ("pdf/python", "PDF-PYTHON-001"),
        ("cells/go", "CELLS-GO-002"),
        ("cells/go", "CELLS-GO-014"),
        ("cells/net", "CELLS-NET-010"),
        ("3d/net", "3D-NET-007"),
        ("3d/net", "3D-NET-016"),
        ("3d/net", "3D-NET-017"),
    ],
)
def test_report_index_freshness_lists_the_entry(pilot: str, entry_id: str) -> None:
    (freshness,) = _ask(pilot, [FRESHNESS])
    assert _says(freshness["known_defects"], _entry(pilot, entry_id)), freshness["known_defects"]


@pytest.mark.parametrize(
    "pilot, entry_id",
    [("pdf/python", "PDF-PYTHON-001"), ("cells/go", "CELLS-GO-002"), ("3d/net", "3D-NET-016")],
)
def test_the_limitations_answer_carries_the_library_level_entry(pilot: str, entry_id: str) -> None:
    entry = _entry(pilot, entry_id)
    (limitations,) = _ask(pilot, [LIMITATIONS])
    assert entry.summary in limitations["text"] and entry.user_action in limitations["text"]


# --------------------------------------------------------------------------- RD2-210, RD2-191


def test_pdf_python_permissions_is_still_a_miss_and_the_limitations_answer_says_a_miss_is_not_absence() -> (
    None
):
    miss, limitations = _ask(
        "pdf/python", [("get_symbol", {"fqn": "aspose_pdf.permissions.Permissions"}), LIMITATIONS]
    )
    assert miss["found"] is False
    assert "A miss here does not mean absent." in limitations["text"]
    assert "from aspose_pdf import Permissions" in limitations["text"]


def test_l145_pdf_go_ai_types_are_found_by_name_and_have_no_example() -> None:
    ai_type, examples = _ask(
        "pdf/go",
        [("get_symbol", {"fqn": "OcrCopilot"}), ("find_examples", {"query": "OcrCopilot", "top_k": 3})],
    )
    assert ai_type["found"] is True
    assert isinstance(examples, dict) and examples["found"] is False


def test_the_pdf_go_index_still_holds_no_example_that_uses_the_ai_package() -> None:
    scope = REPO_ROOT / "infra" / "demo-manifests" / "pdf__go__self_extracted"
    (generation,) = scope.glob("generation__*.json")
    documents = json.loads(generation.read_text(encoding="utf-8"))["payload"]["lexical_index"]["documents"]
    examples = [d["text"] for d in documents.values() if d["text"].startswith("FQN: Example:")]
    assert examples
    assert not [text for text in examples if re.search(r"aspose-pdf-foss-for-go/ai\b|\bai\.[A-Z]", text)]


# --------------------------------------------------------------------------- RD2-062, the CSV and .NET behaviours


def test_cells_go_agent_guidance_is_served_as_written() -> None:
    """G3/TC-910: cells/go's known-defects registry now has CELLS-GO-002 ("AGENTS.md lists
    nonexistent files") correctly marked fixed_upstream - the re-indexed AGENTS.md names real
    source files, so the old "guidance carries a bug the limitations answer corrects" scenario is
    obsolete. This instead confirms the guidance answer is served exactly as written, using
    markers genuinely present in the new, accurate AGENTS.md content."""
    (guidance,) = _ask("cells/go", [("get_product_reference", {"section": "agent_guidance"})])
    assert "xml_feature_loader.go" in guidance["text"] and "xml_feature_saver.go" in guidance["text"]


def test_the_csv_entry_follows_the_csv_export_example_and_not_a_styling_one() -> None:
    entry = _entry("cells/go", "CELLS-GO-014")
    csv, styling = _ask(
        "cells/go",
        [
            ("find_examples", {"query": "Export a sales report to a CSV file", "top_k": 1}),
            ("find_examples", {"query": "Styling", "top_k": 1}),
        ],
    )
    assert "CSV" in csv[0]["fqn"] and _says(csv[0]["known_defects"], entry)
    assert styling[0]["fqn"] == "Example: Styling" and not _says(styling[0]["known_defects"], entry)


def test_the_collada_entry_follows_no_example_that_does_not_export_collada() -> None:
    entry = _entry("3d/net", "3D-NET-016")
    scope = REPO_ROOT / "infra" / "demo-manifests" / "3d__net__self_extracted"
    (generation,) = scope.glob("generation__*.json")
    documents = json.loads(generation.read_text(encoding="utf-8"))["payload"]["lexical_index"]["documents"]
    examples = [d["text"] for d in documents.values() if d["text"].startswith("FQN: Example: ")]
    # None of the served examples exports COLLADA; when one does, this test must be revisited with the refs.
    assert len(examples) == 8 and not [t for t in examples if ".dae" in t.lower() or "Collada" in t]
    titles = [text.splitlines()[0].removeprefix("FQN: Example: ") for text in examples]
    answers = _ask("3d/net", [("find_examples", {"query": title, "top_k": 5}) for title in titles])
    served = [match for answer in answers if isinstance(answer, list) for match in answer]
    assert len({match["fqn"] for match in served}) >= 6
    assert not [m["fqn"] for m in served if _says(m["known_defects"], entry)]


def test_3d_net_absent_types_entry_names_only_absent_types_and_leaves_published_ones_alone() -> None:
    entry = _entry("3d/net", "3D-NET-007")
    assert len(entry.subject.refs) == 104
    assert "104 of the 297 types served here" in entry.summary
    for published in (
        "Aspose.ThreeD.Scene",
        "Aspose.ThreeD.Entities.TriMesh",
        "Aspose.ThreeD.Utilities.Vector3",
    ):
        assert published not in entry.subject.refs
    (scene,) = _ask("3d/net", [("get_symbol", {"fqn": "Aspose.ThreeD.Utilities.Vector3"})])
    assert not any("104 of the 297" in line for line in scene["known_defects"])


def test_pdf_net_borderless_table_entry_covers_the_indexed_version_and_the_outer_border_case() -> None:
    entry = _entry("pdf/net", "PDF-NET-003")
    assert entry.applies_to.package_versions == ("26.9.0", "26.10.0", "26.11.0")
    (absorber,) = _ask("pdf/net", [("get_symbol", {"fqn": "Aspose.Pdf.Text.TableAbsorber"})])
    joined = " ".join(absorber["known_defects"])
    assert "26.9.0 to 26.11.0" in joined and "reports 1 row" in joined and "DefaultCellBorder" in joined


# --------------------------------------------------------------------------- the facts the limitations state


def test_l147_pdf_cpp_troubleshooting_misses_the_aes_defect_that_get_symbol_serves() -> None:
    miss, document = _ask(
        "pdf/cpp",
        [
            ("search_docs", {"query": "AES-256", "content_type": "troubleshooting"}),
            ("get_symbol", {"fqn": "Aspose::Pdf::Document"}),
        ],
    )
    assert isinstance(miss, dict) and miss["content_type_counts"]["troubleshooting"] == 1
    assert any("AESx256" in line for line in document["known_defects"])


def test_l148_and_l149_pdf_typescript_documentation() -> None:
    miss, faq, install, limitations = _ask(
        "pdf/typescript",
        [
            ("search_docs", {"query": "installation", "content_type": "getting_started"}),
            ("search_docs", {"query": "how do I install", "content_type": "faq", "top_k": 2}),
            ("get_product_reference", {"section": "install"}),
            LIMITATIONS,
        ],
    )
    assert miss["content_type_counts"]["getting_started"] == 0
    assert miss["content_type_counts"]["troubleshooting"] == 0
    assert "See the install section above for the current install command." in faq[0]["text"]
    assert "Source-Commit: 155bfc7a33f0ba23fb4252b6ba201828b02a5b9d" in faq[0]["text"]
    page = REPO_ROOT / "tests" / "fixtures" / "furnished" / "pdf_typescript" / "pages" / "_index.md"
    assert "See the install section above for the current install command." in page.read_text(
        encoding="utf-8"
    )
    assert "README section 'Installation'" in install["notice"]
    assert "README section 'Scope and Limitations'" in limitations["notice"]


def test_l150_words_net_developer_guide_parts_share_one_title() -> None:
    (freshness, hits) = _ask(
        "words/net",
        [FRESHNESS, ("search_docs", {"query": "DocumentBuilder", "content_type": "developer_guide"})],
    )
    assert freshness["documentation_content_type_counts"]["developer_guide"] == 20
    assert hits[0]["text"].startswith("FQN: Doc: Key Capabilities and API Reference")
    scope = REPO_ROOT / "infra" / "demo-manifests" / "words__net__self_extracted"
    (generation,) = scope.glob("generation__*.json")
    documents = json.loads(generation.read_text(encoding="utf-8"))["payload"]["lexical_index"]["documents"]
    titles = [d["text"].splitlines()[0] for d in documents.values()]
    assert titles.count("FQN: Doc: Key Capabilities and API Reference") == 19


def test_l152_slides_cpp_transition_is_labelled_exact() -> None:
    (transition, hyperlink) = _ask(
        "slides/cpp",
        [("search_symbols", {"query": "transition"}), ("search_symbols", {"query": "hyperlink"})],
    )
    assert transition[0]["text"].startswith("FQN: Aspose::Slides::Foss::EffectFormat")
    assert transition[0]["match_quality"] == "exact"
    assert hyperlink[0]["text"].startswith("FQN: Aspose::Slides::Foss::IHyperlinkContainer")
    assert hyperlink[0]["match_quality"] == "exact"


def test_l153_pdf_typescript_member_only_hits_rank_above_the_signature_types() -> None:
    (hits,) = _ask("pdf/typescript", [("search_symbols", {"query": "Signature", "top_k": 10})])
    names = [hit["text"].splitlines()[0].removeprefix("FQN: ") for hit in hits]
    assert names.index("revocation.Crl") < names.index("signature.SignatureField")
    assert names.index("revocation.OcspResponse") < names.index("signature.SignatureField")
