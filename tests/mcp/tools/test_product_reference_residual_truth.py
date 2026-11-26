"""G3/TC-895 (REQ-G3-010): reference answers that still misled after TC-894 now say what their sources say.

1. A ``formats`` statement that refers to a neighbouring one ("... do the same for the print-exchange
   standards") is served after the statement it refers to, or not at all (RD2-214, pdf/python).
2. The 3d/net known hazard presents no export format as safe, names the registered defects a caller should
   check and says where the FBX one is.
3. tex/python's ``formats`` answer claims to parse LaTeX and says LaTeX is not implemented: the contradiction
   is disclosed, and both statements stay.
4. pdf/go's ``limitations`` answer states what the ``ai`` package needs (RD2-191).

The answers are asked of the real server of each pilot over an in-memory MCP client, on the committed
``infra/demo-manifests``. Offline and deterministic: no gateway, no network, no clock, no skip.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import anyio
import pytest
import yaml
from mcp import Client

from foss_mcp.indexing.gateway_embedding_provider import _API_KEY_ENV, _ENDPOINT_ENV
from foss_mcp.indexing.known_defects import load_known_defects
from foss_mcp.mcp.routing import DeploymentConfig
from foss_mcp.mcp.tools.get_product_reference import (
    ProductReferenceInputs,
    ReferenceContent,
    get_product_reference,
)
from foss_mcp.mcp.tools.readme_sections import ReadmeSection, ReadmeSections

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "infra"))
import serve_stdio  # noqa: E402

DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
CONFIG_PRODUCTS = REPO_ROOT / "config" / "products"
HEADING = "File-format statements quoted from the README (selected by keyword, not an exhaustive list):"
HAZARD_LEAD = "Known hazard (verified by this project)"
PILOTS = sorted(f"{path.parent.name}/{path.stem}" for path in CONFIG_PRODUCTS.glob("*/*.yaml"))

PDF_A = (
    "- `Document.validate_pdfa()`, `Document.convert_to_pdfa()`, `Document.validate_pdfua()`, and "
    "`Document.auto_tag()` run heuristic PDF/A and PDF/UA compliance checks and generate a structure tree "
    "for existing content."
)
PDF_X = "- `Document.validate_pdfx()` and `Document.convert_to_pdfx()` do the same for the print-exchange"
TEX_CLAIM = (
    "It parses real TeX/LaTeX source through its own from-scratch interpreter and produces PDF, DVI, and SVG "
    "output, with no external TeX installation required — Computer Modern fonts ship bundled inside the "
    "package."
)
TEX_DENIAL = "LaTeX and the e-TeX and pdfTeX extensions are not implemented yet"


def _ask(pilot: str, calls: Iterable[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
    """The ``result`` of each tool call, from the pilot's real server."""
    family, platform = pilot.split("/")
    server = serve_stdio.build_stdio_server(
        DeploymentConfig(family=family, platform=platform), manifests_dir=DEMO_MANIFESTS
    )
    asked = list(calls)

    async def run() -> list[dict[str, Any]]:
        async with Client(server) as client:
            answers = []
            for tool, arguments in asked:
                reply = await client.call_tool(tool, arguments)
                assert not reply.is_error, (pilot, tool, reply.structured_content)
                answers.append(reply.structured_content["result"])
            return answers

    return anyio.run(run)


@pytest.fixture(scope="module")
def references() -> dict[str, dict[str, dict[str, Any]]]:
    """Every pilot's ``formats`` and ``limitations`` answer."""
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv(_ENDPOINT_ENV, raising=False)
        patch.delenv(_API_KEY_ENV, raising=False)
        sections = ("formats", "limitations")
        return {
            pilot: dict(
                zip(
                    sections,
                    _ask(pilot, [("get_product_reference", {"section": s}) for s in sections]),
                    strict=True,
                )
            )
            for pilot in PILOTS
        }


def _hazard(family: str, platform: str) -> str:
    manifest = yaml.safe_load((CONFIG_PRODUCTS / family / f"{platform}.yaml").read_text(encoding="utf-8"))
    (entry,) = manifest["known_hazards"]
    return " ".join(entry["text"].split())


def test_all_32_pilots_are_asked(references: dict[str, dict[str, dict[str, Any]]]) -> None:
    assert len(references) == 32


# --- 1. a referring statement comes with what it refers to ------------------------------------------


def test_pdf_python_formats_serves_the_pdf_a_statement_right_before_the_one_that_refers_to_it(
    references: dict[str, dict[str, dict[str, Any]]],
) -> None:
    lines = references["pdf/python"]["formats"]["text"].split("\n")

    assert PDF_A in lines, lines
    assert lines[lines.index(PDF_A) + 1].startswith(PDF_X), lines
    assert lines[0] == HEADING and len(lines) <= 9
    # verbatim: the served statement is the README's own bullet, its hard wraps joined
    sidecar = (DEMO_MANIFESTS / "product_reference_pdf_python.json").read_text(encoding="utf-8")
    assert "run heuristic PDF/A and PDF/UA compliance checks and generate a structure" in sidecar


def test_no_pilot_serves_a_do_the_same_statement_without_a_line_before_it(
    references: dict[str, dict[str, dict[str, Any]]],
) -> None:
    referring = re.compile(r"\b(?:do|does|did) (?:the same|likewise|so)\b", re.IGNORECASE)
    found = {}
    for pilot, answers in references.items():
        lines = answers["formats"].get("text", "").split("\n")[1:]
        for position, line in enumerate(lines):
            if referring.search(line):
                found[pilot] = lines[position - 1] if position else None

    assert found == {"pdf/python": PDF_A}


def _formats(capabilities: str, limitations: str = "") -> list[str]:
    def section(title: str, text: str) -> ReadmeSection:
        return ReadmeSection(title=title, text=text, commit="a" * 40, ordered=True, parts=1)

    readme = ReadmeSections(
        capabilities=section("Key Capabilities", capabilities),
        limitations=section("Scope and Limitations", limitations) if limitations else None,
    )
    result = get_product_reference(ProductReferenceInputs(), "formats", readme=readme)
    if not isinstance(result, ReferenceContent):
        return []
    return result.text.split("\n")[1:]


CHECKS = "- `validate_a()` runs the archive checks."
SAME = "- `validate_x()` does the same for PDF export."


def test_a_referred_bullet_without_a_format_verb_is_served_before_the_referring_one() -> None:
    assert _formats(f"{CHECKS}\n{SAME}") == [CHECKS, SAME]


def test_a_referred_sentence_of_the_same_bullet_is_served_before_the_referring_one() -> None:
    text = "- `validate_a()` runs the archive checks. `validate_x()` does the same for PDF export."

    assert _formats(text) == ["- `validate_a()` runs the archive checks", SAME]


def test_a_chain_of_references_is_served_from_its_start() -> None:
    third = "- `validate_u()` does likewise when it reads PDF."

    assert _formats(f"{CHECKS}\n{SAME}\n{third}") == [CHECKS, SAME, third]


@pytest.mark.parametrize(
    "before",
    [
        "",
        "- `validate_a()` runs the archive checks.\n\n#### Print\n\n",
        "- `validate_a()` runs the archive checks.\n\n| a | b |\n\n",
        "- `validate_a()` runs the archive checks.\n```\ncode()\n```\n",
        "- The commercial edition runs the archive checks.\n",
    ],
    ids=["nothing", "behind-a-heading", "behind-a-table", "behind-code", "a-statement-never-quoted"],
)
def test_a_referring_statement_with_nothing_to_quote_before_it_is_not_served(before: str) -> None:
    assert _formats(f"{before}{SAME}\n\n- Reads DOCX.") == ["- Reads DOCX."]


def test_the_line_limit_never_keeps_a_referring_line_and_drops_what_it_refers_to() -> None:
    fillers = [f"- Reads DOCX variant {number}." for number in range(7)]
    lines = _formats("\n".join([*fillers, CHECKS, SAME]))

    assert lines == [*fillers, CHECKS]


def test_a_referred_statement_keeps_the_negative_lead_in_that_governs_it() -> None:
    text = (
        "The following are not available:\n\n- archive checks\n- `validate_x()` does the same for PDF export."
    )

    lines = _formats("- Reads DOCX.", text)

    assert lines[1] == "- The following are not available: archive checks"
    assert lines[2].endswith("`validate_x()` does the same for PDF export.")


# --- 2. 3d/net: no export format is presented as safe -------------------------------------------------

EXPORT_DEFECTS = ("3D-NET-001", "3D-NET-003", "3D-NET-004", "3D-NET-006", "3D-NET-008", "3D-NET-016")


def test_3d_net_limitations_name_the_export_defects_and_say_where_the_fbx_one_is(
    references: dict[str, dict[str, dict[str, Any]]],
) -> None:
    text = references["3d/net"]["limitations"]["text"]
    paragraph = next(p for p in text.split("\n\n") if p.startswith(HAZARD_LEAD) and "Known defect (" not in p)

    for identifier in EXPORT_DEFECTS:
        assert identifier in paragraph, identifier
    assert "FBX (3D-NET-003): Scene.Save() to FBX silently loses all scene content on reopen" in paragraph
    assert "get_symbol on Aspose.ThreeD.Scene" in paragraph
    assert "presents no export format as safe" in paragraph
    for withdrawn in ("did not find to throw", "export only to the formats", "safe pattern"):
        assert withdrawn not in paragraph, withdrawn


def test_no_part_of_the_3d_net_limitations_answer_presents_a_format_as_functional(
    references: dict[str, dict[str, dict[str, Any]]],
) -> None:
    text = references["3d/net"]["limitations"]["text"]

    for withdrawn in (
        "found functional",
        "Export only to the formats",
        "did not find to throw",
        "functional (",
    ):
        assert withdrawn.lower() not in text.lower(), withdrawn
    assert "does not show that the written file is correct" in text


def test_3d_net_001_user_action_keeps_its_other_statements_and_sends_to_the_other_defects() -> None:
    registry = {defect.id: defect for defect in load_known_defects("3d", "net")}
    action = " ".join(registry["3D-NET-001"].user_action.split())

    for statement in (
        "Do not rely on RVM, AMF, HTML5/Aspose 3D Web viewer, or Universal/U3D export from Aspose.3D.FOSS 26.1.0",
        "every one throws at Scene.Save() time",
        "PLY itself is NOT affected by this entry, see evidence.repro",
        'RVM caveat ("RvmFormat.LoadAttributes is not implemented") is also incomplete',
        "RVM export fails entirely, not only attribute loading",
    ):
        assert statement in action, statement
    assert set(re.findall(r"3D-NET-\d{3}", action)) == set(EXPORT_DEFECTS) - {"3D-NET-001"}
    assert not re.search(r"\b(?:OBJ|3MF)\b", action)


def test_3d_net_hazard_keeps_every_statement_about_the_four_exports_that_throw() -> None:
    text = _hazard("3d", "net")

    for statement in (
        "claims RVM, AMF, and HTML5/Aspose3DWeb viewer export work (and implies Universal/U3D export works)",
        "every one of those four is non-functional",
        '.RvmBinary both throw NotImplementedException ("Save options not implemented for rvm")',
        '.AMF throws "Save options not implemented for .amf"',
        '.Aspose3DWeb/.HTML5 throw "Save options not implemented for .html"',
        'throws ArgumentException ("Unsupported file format: .<ext>")',
        '"Universal" (U3D) has no FileFormat static field at all in 26.1.0',
        "Treat RVM, AMF, HTML5/Aspose3DWeb, and Universal/U3D export as unsupported in 26.1.0",
    ):
        assert statement in text, statement


def test_every_defect_the_3d_net_hazard_names_is_open_in_the_registry_and_says_what_is_claimed() -> None:
    registry = {defect.id: defect for defect in load_known_defects("3d", "net")}
    named = set(re.findall(r"3D-NET-\d{3}", _hazard("3d", "net")))

    assert named == set(EXPORT_DEFECTS)
    assert all(registry[identifier].status == "open" for identifier in named)
    for identifier, phrase in (
        ("3D-NET-003", "FBX in Aspose.3D.FOSS 26.1.0 silently loses all scene content on reopen"),
        ("3D-NET-004", "spec-invalid"),
        ("3D-NET-004", "the library's own reader throws"),
        ("3D-NET-006", "second node's real geometry is never written"),
        ("3D-NET-016", "<scale>0 0 0</scale> on every node whose Transform.Scaling was never set"),
        ("3D-NET-008", "declared triangle count"),
    ):
        assert phrase in " ".join(registry[identifier].summary.split()), (identifier, phrase)
    assert list(registry["3D-NET-003"].subject.refs) == ["Aspose.ThreeD.Scene"]
    # the hazard's example of a format with no defect of its own: no entry says anything about OBJ
    assert [d.id for d in registry.values() if re.search(r"\bOBJ\b", f"{d.summary} {d.user_action}")] == []


def test_get_symbol_on_scene_serves_every_defect_the_3d_net_hazard_sends_a_caller_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(_ENDPOINT_ENV, raising=False)
    monkeypatch.delenv(_API_KEY_ENV, raising=False)

    (answer,) = _ask("3d/net", [("get_symbol", {"fqn": "Aspose.ThreeD.Scene"})])

    served = str(answer)
    assert "Scene.Save() to FBX in Aspose.3D.FOSS 26.1.0 silently loses all scene content" in served


# --- 3. tex/python: the LaTeX contradiction is disclosed, neither statement dropped -------------------

_DISCLOSURE = re.compile(
    r"Contradiction disclosed, not resolved, for (\w+): the (capabilities/formats section|README introduction) "
    r'says "(.*?)" while the limitations section says "(.*?)"\. Both statements',
    re.DOTALL,
)


def test_tex_python_formats_discloses_the_latex_contradiction_and_keeps_both_statements(
    references: dict[str, dict[str, dict[str, Any]]],
) -> None:
    answer = references["tex/python"]["formats"]

    assert _DISCLOSURE.findall(answer["notice"]) == [("LATEX", "README introduction", TEX_CLAIM, TEX_DENIAL)]
    lines = answer["text"].split("\n")
    assert f"- {TEX_CLAIM}" in lines and f"- {TEX_DENIAL}" in lines


def test_the_disclosed_contradictions_of_the_fleet_are_exactly_these_two(
    references: dict[str, dict[str, dict[str, Any]]],
) -> None:
    found = {
        (pilot, match[0], match[1])
        for pilot, answers in references.items()
        for match in _DISCLOSURE.findall(answers["formats"].get("notice") or "")
    }
    everywhere = sum(
        (answers["formats"].get("notice") or "").count("Contradiction disclosed")
        for answers in references.values()
    )

    assert found == {
        ("3d/java", "OBJ", "capabilities/formats section"),
        ("tex/python", "LATEX", "README introduction"),
    }
    assert everywhere == len(found)


# --- 4. pdf/go: the ai package ------------------------------------------------------------------------


def test_pdf_go_limitations_state_what_the_ai_package_needs(
    references: dict[str, dict[str, dict[str, Any]]],
) -> None:
    answer = references["pdf/go"]["limitations"]
    paragraph = next(
        p for p in answer["text"].split("\n\n") if p.startswith(f"{HAZARD_LEAD}, 2026-11-26: The ai")
    )
    for phrase in (
        "github.com/aspose-pdf-foss/aspose-pdf-foss-for-go/ai",
        "ai.OpenAIClient",
        "It runs no model itself",
        "OCR takes an ai.OCREngine",
        "https://api.openai.com/v1",
        "go to that endpoint",
        "No verified example for the ai package is offered: find_examples has none",
    ):
        assert phrase in paragraph, phrase
    assert answer["untrusted_upstream_content"] is True


def test_pdf_go_find_examples_still_has_nothing_for_the_ai_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_ENDPOINT_ENV, raising=False)
    monkeypatch.delenv(_API_KEY_ENV, raising=False)
    queries = ("OCR", "NewOcrCopilot", "summary copilot", "chat copilot", "OpenAIClient", "image description")

    answers = _ask("pdf/go", [("find_examples", {"query": query}) for query in queries])

    assert [answer["found"] for answer in answers] == [False] * len(queries)
