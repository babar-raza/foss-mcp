"""G3/TC-884 (REQ-G3-015, round-2 rows RD2-091 and RD2-206, and the pdf/java registry lag): the three indexes
that are older than what their registry serves say so where a caller meets them.

Every call goes through the real server (``infra/serve_stdio.build_stdio_server``) over the committed
``infra/demo-manifests``, with the embedding-gateway variables unset: the same path ``scripts/audit/replay.py``
uses. Offline and read-only.
"""

from __future__ import annotations

import json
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

#: pilot, entry id, indexed commit, newer version the registry serves, a phrase of the entry
LAGS = (
    ("cells/python", "CELLS-PY-009", "4f6768a7b349a1309644f456eb43bc35f70c16d7", "26.10.0", "pip install"),
    ("pdf/java", "PDF-JAVA-009", "736cedaa2922e4952f429364bdb9a4bbb1d97863", "26.11.0", "Maven Central"),
    ("pdf/net", "PDF-NET-005", "b7172877651413cff57a8bfe41fb8a8befb2406b", "26.11.0", "NuGet serves"),
)


def _ask(pilot: str, calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    probes = [
        replay.Probe(str(number), "RD2-091", pilot, "OPEN", tool, args, {}, "test", "test")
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


def _example_titles(pilot: str) -> list[str]:
    scope = REPO_ROOT / "infra" / "demo-manifests" / f"{pilot.replace('/', '__')}__self_extracted"
    (generation,) = scope.glob("generation__*.json")
    documents = json.loads(generation.read_text(encoding="utf-8"))["payload"]["lexical_index"]["documents"]
    firsts = [document["text"].splitlines()[0] for document in documents.values()]
    return sorted(
        first.removeprefix("FQN: Example: ") for first in firsts if first.startswith("FQN: Example: ")
    )


@pytest.mark.parametrize("pilot, entry_id, commit, newer, phrase", LAGS)
def test_report_index_freshness_lists_the_lag_of_the_index_it_serves(
    pilot: str, entry_id: str, commit: str, newer: str, phrase: str
) -> None:
    entry = _entry(pilot, entry_id)
    (freshness,) = _ask(pilot, [("report_index_freshness", {})])
    # The entry describes this generation; a re-pin card re-verifies and removes it.
    assert freshness["indexed_source_commit"] == commit
    assert entry.applies_to.package_versions == (newer,)
    assert newer in entry.summary and phrase in entry.summary
    line = f"Known defect: {entry.summary}"
    assert any(served.startswith(line) for served in freshness["known_defects"]), freshness["known_defects"]


@pytest.mark.parametrize("pilot, entry_id", [(pilot, entry_id) for pilot, entry_id, *_rest in LAGS])
def test_the_limitations_answer_states_the_lag(pilot: str, entry_id: str) -> None:
    entry = _entry(pilot, entry_id)
    (limitations,) = _ask(pilot, [("get_product_reference", {"section": "limitations"})])
    assert entry.summary in limitations["text"]
    assert entry.user_action in limitations["text"]


def test_pdf_java_says_which_version_the_stale_registry_check_still_reports() -> None:
    entry = _entry("pdf/java", "PDF-JAVA-009")
    install, freshness = _ask(
        "pdf/java", [("get_product_reference", {"section": "install"}), ("report_index_freshness", {})]
    )
    # G3/TC-920 (2026-12-24): re-verified live - TC-918's live registry re-fetch now reports
    # 26.12.0, not the 26.9.0 this test originally pinned. If a further sidecar refresh changes
    # this again, re-verify the entry live before re-pinning it.
    assert "Maven Central serves version 26.12.0." in install["text"]
    assert freshness["published_version"] == "26.12.0"
    assert "26.12.0, as last checked 2026-12-23" in entry.summary


#: Types that gained members but are no subject of the entry: pdf/net examples that rely on no missing member name
#: them (or read a member of that name), so naming them would attach the lag note there (docs/RELEASE.md L-151).
LEFT_OUT_FOR_EXAMPLES = (
    "Aspose.Pdf.Document",
    "Aspose.Pdf.Table",
    "Aspose.Pdf.Text.TextFragment",
    "Aspose.Pdf.Text.TextState",
)


def test_get_symbol_on_a_pdf_net_type_that_gained_members_says_so() -> None:
    entry = _entry("pdf/net", "PDF-NET-005")
    assert entry.subject.refs[0] == "Aspose.PDF.FOSS"
    types = list(entry.subject.refs[1:])
    # 36 indexed types gained public members: 32 are subjects of the entry, four are left out.
    assert len(types) == 32
    for named in ("Aspose.Pdf.Page", "Aspose.Pdf.Content.ContentStreamBuilder", "Aspose.Pdf.Image"):
        assert named in types
    assert not set(LEFT_OUT_FOR_EXAMPLES) & set(types)
    answers = _ask("pdf/net", [("get_symbol", {"fqn": ref}) for ref in types])
    for ref, answer in zip(types, answers, strict=True):
        assert answer["found"] is True, ref
        assert any(entry.summary in line for line in answer["known_defects"]), ref


def test_page_says_that_the_newer_package_adds_members_in_every_answer_about_it() -> None:
    entry = _entry("pdf/net", "PDF-NET-005")
    page, members, limitations, freshness = _ask(
        "pdf/net",
        [
            ("get_symbol", {"fqn": "Aspose.Pdf.Page"}),
            ("list_members", {"fqn": "Aspose.Pdf.Page"}),
            ("get_product_reference", {"section": "limitations"}),
            ("report_index_freshness", {}),
        ],
    )
    indexed = " ".join((*page["methods"], *page["properties"]))
    for member in ("AddShading", "AddLuminositySoftMask"):
        assert member not in indexed
        assert f"Page.{member}" in entry.summary
        assert any(f"Page.{member}" in line for line in page["known_defects"])
        assert any(f"Page.{member}" in line for line in members)
        assert f"Page.{member}" in limitations["text"]
        assert any(f"Page.{member}" in line for line in freshness["known_defects"])


def test_a_left_out_pdf_net_type_carries_no_lag_line_on_get_symbol() -> None:
    entry = _entry("pdf/net", "PDF-NET-005")
    answers = _ask("pdf/net", [("get_symbol", {"fqn": fqn}) for fqn in LEFT_OUT_FOR_EXAMPLES])
    for fqn, answer in zip(LEFT_OUT_FOR_EXAMPLES, answers, strict=True):
        assert answer["found"] is True, fqn
        assert not any(entry.summary in line for line in answer["known_defects"]), fqn


def test_no_pdf_net_example_carries_the_lag_note() -> None:
    entry = _entry("pdf/net", "PDF-NET-005")
    titles = _example_titles("pdf/net")
    assert len(titles) == 15
    answers = _ask("pdf/net", [("find_examples", {"query": title, "top_k": 5}) for title in titles])
    served = [match for answer in answers if isinstance(answer, list) for match in answer]
    assert len({match["fqn"] for match in served}) >= 10
    assert not [m["fqn"] for m in served if any(entry.summary in line for line in m["known_defects"])]


def test_a_pdf_net_type_that_gained_nothing_carries_no_lag_line() -> None:
    (answer,) = _ask("pdf/net", [("get_symbol", {"fqn": "Aspose.Pdf.Text.TableAbsorber"})])
    assert answer["found"] is True
    assert not any("NuGet serves" in line for line in answer["known_defects"])


@pytest.mark.parametrize("fqn", ["aspose.cells_foss.SaveFormat", "aspose.cells_foss.workbook.SaveFormat"])
def test_cells_python_save_format_says_the_newer_package_has_pdf(fqn: str) -> None:
    (answer,) = _ask("cells/python", [("get_symbol", {"fqn": fqn})])
    assert answer["found"] is True
    assert "PDF" not in " ".join(answer["members"])
    joined = " ".join(answer["known_defects"])
    assert "SaveFormat.PDF" in joined and "26.10.0" in joined and "skia-python" in joined
