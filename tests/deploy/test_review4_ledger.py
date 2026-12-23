"""G3/TC-906 (REQ-G3-013, REQ-G3-015): docs/ROUND4_REVIEW.md, the register of the 2026-11-27 reference-surface
review (findings F01..F27, rows RD4-001..RD4-027).

The register is checked structurally, and every row marked FIXED or DISCLOSED has a replay here that asks the real
server (``infra/serve_stdio.build_stdio_server`` over the committed ``infra/demo-manifests``, the path
``scripts/audit/replay.py`` uses) and fails when the row no longer holds. Offline, read-only: nothing is
published, and nothing upstream is read.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client

from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.indexing.known_defects import (
    ENTRY_POINT_REFS,
    SEVERITY_OTHER,
    KnownDefect,
    defect_severity,
    load_known_defects,
    public_text,
)
from foss_mcp.mcp.routing import DeploymentConfig, Scope
from foss_mcp.mcp.tools.search_symbols import search_symbols

REPO_ROOT = Path(__file__).resolve().parents[2]
for _directory in (REPO_ROOT / "scripts" / "audit", REPO_ROOT / "infra"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

import replay  # noqa: E402
import serve_stdio  # noqa: E402

REVIEW_DOC = REPO_ROOT / "docs" / "ROUND4_REVIEW.md"
MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
COLUMNS = ("Id", "Finding", "Sev", "Library", "Summary", "Status", "Evidence or next action")
STATUSES = ("FIXED", "DISCLOSED", "OPEN")

PILOTS = sorted(
    "/".join(path.name.split("__")[:2])
    for path in MANIFESTS.iterdir()
    if path.is_dir() and path.name.endswith("__self_extracted")
)

#: G3/TC-910: the pre-re-index pdf/go indexed commit, still used below as a known-stale value a caller
#: might supply. pdf/go itself is no longer in UNSAFE_COMMITS: all 6 of its known_defects are now
#: `fixed_upstream` at the re-indexed commit 91dec40a431f7b87d7edc13113618c810c692d88 (v0.20.3).
PDF_GO_COMMIT = "cdf43df10c8c565ecaa978428b1fe66ad6685f8d"
#: Libraries whose indexed commit has an open security defect: the indexed commit, and what the install answer
#: advises instead (a registry command, or the newer commit a source build checks out). ``None`` means the
#: advice is the generic "this server records none" fallback rather than a specific registry pin.
UNSAFE_COMMITS: dict[str, tuple[str, str | None]] = {
    "pdf/net": ("b7172877651413cff57a8bfe41fb8a8befb2406b", "Aspose.PDF.FOSS --version 26.11.0"),
    # G3/TC-910 re-index: cells/go's indexed commit moved from fa4e890e to d4e55cab (v26.12.0).
    # get_product_reference.py's _SECURITY_UPGRADES dict is still keyed by the OLD commit, so the
    # specific "Aspose.Cells-FOSS-for-Go/v26@v26.11.0" pin advice no longer matches and the answer
    # falls back to its generic "this server records none" text - a real gap outside this card's
    # write_paths, flagged in the worker report for a follow-up card.
    "cells/go": ("d4e55cab7700ad129fb9f5fb930a01a2a9550914", None),
    "pdf/cpp": ("4b83c9fec1e37fd205156770161f6843bac00ceb", "git checkout 3b9edb5fccbc"),
    "pdf/typescript": ("155bfc7a33f0ba23fb4252b6ba201828b02a5b9d", "git checkout 2534581d6051"),
    "imaging/net": ("c5e77bdc7b4a5c19190b6dfae5ae9d420b5886fa", "git checkout 0f8899ff8372"),
}

INTERNAL = re.compile(
    r"\bRD\d-\d+\b|\bTC-\d{3}\b|\bREQ-G\d|\bround-?[23]\b|\bOQ-\d{3}\b|\bledger\b|\bconfig/products|"
    r"\bdocs/round|(?<![\w/.-])work/[\w.-]+|\bscratchpad\b|[A-Z]:\\Users|\bknown_hazards\b",
    re.IGNORECASE,
)


def _ask(pilot: str, calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    probes = [
        replay.Probe(str(number), "RD4", pilot, "OPEN", tool, args, {}, "test", "test")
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


@cache
def _reference(pilot: str) -> dict[str, Any]:
    sections = ("install", "formats", "limitations", "compatibility")
    answers = _ask(
        pilot,
        [("get_product_reference", {"section": section}) for section in sections]
        + [("report_index_freshness", {})],
    )
    return dict(zip((*sections, "freshness"), answers, strict=True))


def _text(pilot: str, section: str) -> str:
    answer = _reference(pilot)[section]
    return answer.get("text") or answer.get("reason") or ""


def _defects(pilot: str) -> list[KnownDefect]:
    return load_known_defects(*pilot.split("/"))


def _defect(pilot: str, defect_id: str) -> KnownDefect:
    (found,) = [defect for defect in _defects(pilot) if defect.id == defect_id]
    return found


def _carries(lines: Any, defect: KnownDefect) -> bool:
    return any(public_text(defect.summary) in line for line in lines)


def _tools(pilot: str) -> dict[str, str]:
    """The description of each tool the pilot's real server lists."""
    family, platform = pilot.split("/")

    async def session() -> dict[str, str]:
        server = serve_stdio.build_stdio_server(
            DeploymentConfig(family=family, platform=platform), manifests_dir=MANIFESTS
        )
        async with Client(server) as client:
            return {tool.name: tool.description or "" for tool in (await client.list_tools()).tools}

    with replay.no_embedding_gateway_env():
        return anyio.run(session)


# --------------------------------------------------------------------------------------------
# the register
# --------------------------------------------------------------------------------------------


def _rows() -> list[dict[str, str]]:
    lines = REVIEW_DOC.read_text(encoding="utf-8").splitlines()
    header = next(index for index, line in enumerate(lines) if line.startswith("| Id |"))
    assert tuple(cell.strip() for cell in lines[header].strip("|").split("|")) == COLUMNS
    rows = []
    for line in lines[header + 2 :]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip()[1:-1])]
        assert len(cells) == len(COLUMNS), line
        rows.append(dict(zip(COLUMNS, cells, strict=True)))
    return rows


ROWS = _rows()
CLOSED = [row["Id"] for row in ROWS if row["Status"] != "OPEN"]


def test_the_register_has_one_row_for_each_finding_in_order() -> None:
    assert [row["Id"] for row in ROWS] == [f"RD4-{number:03d}" for number in range(1, 28)]
    assert [row["Finding"] for row in ROWS] == [f"F{number:02d}" for number in range(1, 28)]
    for row in ROWS:
        assert row["Sev"] in ("P0", "P1", "P2", "P3"), row["Id"]
        assert row["Status"] in STATUSES, row["Id"]
        assert row["Library"] and row["Summary"] and row["Evidence or next action"], row["Id"]
        if row["Status"] == "OPEN":
            assert "Next:" in row["Evidence or next action"], row["Id"]


def test_every_closed_row_has_a_replay_and_no_open_row_has_one() -> None:
    assert set(CLOSED) == set(REPLAYS)


def test_the_register_notes_the_round_two_rows_closed_on_get_symbol_only() -> None:
    text = REVIEW_DOC.read_text(encoding="utf-8")
    assert "RD2-002" in text and "RD2-011" in text


# --------------------------------------------------------------------------------------------
# replays
# --------------------------------------------------------------------------------------------


def _replay_f01() -> None:
    install = _reference("pdf/go")["install"]
    # G3/TC-910 re-index: all 6 pdf/go known_defects are now `fixed_upstream` (re-verified against the
    # re-indexed commit 91dec40a431f7b87d7edc13113618c810c692d88, v0.20.3 - a real security release
    # fixing the issues this card previously disclosed), so the install answer correctly no longer opens
    # with a SECURITY WARNING; _security_defects() filters to status == "open" and finds none for pdf/go.
    assert not install["text"].startswith("SECURITY WARNING")
    assert "SECURITY WARNING" not in install.get("notice", "")
    whole = json.dumps(install)
    assert f"@{PDF_GO_COMMIT}" not in whole
    # get_symbol's known_defect lines are never filtered by status, so a fixed_upstream entry's current
    # (rewritten) text still surfaces on its subject symbol.
    (symbol,) = _ask("pdf/go", [("get_symbol", {"fqn": "Document.ApplyRedactions"})])
    assert _carries(symbol["known_defects"], _defect("pdf/go", "PDF-GO-010"))
    for pilot, (commit, advised) in UNSAFE_COMMITS.items():
        answer = _reference(pilot)["install"]
        text = answer["text"]
        assert text.startswith("SECURITY WARNING"), pilot
        if advised is not None:
            assert advised in text, (pilot, advised)
        else:
            assert "this server records none" in text, pilot
        assert "Do not pin, fetch or build the indexed commit" in text, pilot
        for advice in (f"git checkout {commit}", f"GIT_TAG {commit}", f"@{commit}", f'rev = "{commit}"'):
            assert advice not in json.dumps(answer), (pilot, advice)
        for section in ("install", "compatibility"):
            said = json.dumps(_reference(pilot)[section])
            assert "build the library from that commit" not in said, (pilot, section)
            assert "build from the commit" not in said, (pilot, section)


def _replay_f02() -> None:
    for pilot in PILOTS:
        text = _text(pilot, "limitations")
        positions: list[tuple[int, int]] = []
        for defect in _defects(pilot):
            if defect.status != "open":
                continue
            marker = f"Registry entry {defect.id}."
            assert text.count(marker) == 1, (pilot, defect.id)
            assert public_text(" ".join(defect.summary.split())) in text, (pilot, defect.id)
            positions.append((text.index(marker), min(defect_severity(defect), SEVERITY_OTHER)))
        severe = [position for position, severity in positions if severity < SEVERITY_OTHER]
        other = [position for position, severity in positions if severity == SEVERITY_OTHER]
        assert not severe or not other or max(severe) < min(other), pilot
        ordered = [severity for _, severity in sorted(positions)]
        assert ordered == sorted(ordered), pilot


def _replay_f03() -> None:
    cases = {
        "3d/java": ("3D-JAVA-002", "3D-JAVA-004", "3D-JAVA-015"),
        "3d/net": ("3D-NET-003", "3D-NET-004", "3D-NET-006", "3D-NET-008", "3D-NET-001"),
        "3d/typescript": ("3D-TYPESCRIPT-STL-001", "3D-TYPESCRIPT-FBX-001", "3D-TYPESCRIPT-011"),
        "slides/java": ("SLIDES-JAVA-010",),
    }
    for pilot, ids in cases.items():
        text = _text(pilot, "formats")
        assert text.startswith("WARNING - known defects of this library"), pilot
        warnings = text.split("\n\n", 1)[0]
        for defect_id in ids:
            assert f"Registry entry {defect_id}." in warnings, (pilot, defect_id)


def _replay_f04() -> None:
    for pilot in PILOTS:
        description = _tools(pilot)["get_product_reference"]
        assert "no structured source" not in description, pilot
        assert "Read 'limitations' before writing code" in description, pilot


def _replay_f05() -> None:
    defect = _defect("slides/net", "SLIDES-NET-010")
    (symbol,) = _ask("slides/net", [("get_symbol", {"fqn": "Aspose.Slides.Foss.ISlide.Remove"})])
    assert _carries(symbol["known_defects"], defect)
    assert public_text(defect.summary) in _text("slides/net", "limitations")
    assert _carries(_reference("slides/net")["freshness"]["known_defects"], defect)


def _replay_f06() -> None:
    for pilot in ("3d/java", "3d/net", "3d/python", "words/python"):
        report = _reference(pilot)["freshness"]
        assert report["freshness_state"] == "unknown" and report["stale"] is True, pilot
        assert report["drift"] == "unknown" and report["drift_commit_distance"] is None, pilot
        assert report["index_ahead_of_package"] is None and report["package_ahead_of_index"] is None, pilot
        assert "Only version strings were compared" in report["drift_message"], pilot
    for pilot in PILOTS:
        report = _reference(pilot)["freshness"]
        if report["freshness_basis"] == "registry_served_version":
            assert report["drift"] != "in_sync" and report["drift_commit_distance"] != 0, pilot


def _replay_f09() -> None:
    text = _text("imaging/net", "install")
    assert text.startswith("SECURITY WARNING") and "hang ImageProbe" in text.split("\n\n", 1)[0]
    for step in ("git clone ", "git checkout 0f8899ff8372", "dotnet build src/Aspose.Imaging.Foss/"):
        assert step in text, step
    (symbol,) = _ask("imaging/net", [("get_symbol", {"fqn": "Aspose.Imaging.Foss.ImageProbe"})])
    assert _carries(symbol["known_defects"], _defect("imaging/net", "IMAGING-NET-004"))


def _replay_f10() -> None:
    by_pilot: dict[str, list[tuple[KnownDefect, str]]] = {}
    for pilot in PILOTS:
        for defect in _defects(pilot):
            for ref in sorted(ENTRY_POINT_REFS.get(defect.id, ())):
                by_pilot.setdefault(pilot, []).append((defect, ref))
    assert sum(len(found) for found in by_pilot.values()) == sum(map(len, ENTRY_POINT_REFS.values()))
    for pilot, found in by_pilot.items():
        answers = _ask(pilot, [("get_symbol", {"fqn": ref}) for _, ref in found])
        for (defect, ref), answer in zip(found, answers, strict=True):
            assert _carries(answer.get("known_defects", ()), defect), (pilot, defect.id, ref)
    (workbook,) = _ask("cells/java", [("get_symbol", {"fqn": "org.aspose.cells_foss.Workbook"})])
    assert _carries(workbook["known_defects"], _defect("cells/java", "CELLS-JAVA-005"))


def _final_segment(fqn_line: str) -> str:
    """The last ``.``- or ``::``-separated segment of a symbol chunk's ``FQN: <fqn>`` first line."""
    fqn = fqn_line.removeprefix("FQN: ").strip()
    return re.split(r"\.|::", fqn)[-1]


def _replay_f12() -> None:
    # G3/TC-917 (RD4-012): re-confirmed directly against the real server, not trusted from
    # docs/ROUND4_REVIEW.md's prose. "encrypt workbook" against each of cells/net, cells/java,
    # cells/cpp, cells/rust degrades WorkbookProtection's loose-tier "exact" hit to "partial",
    # names "encrypt" as the unmatched term, and attaches the "No file-encryption API" limitation
    # (lookup.py's `_encryption_claim_unsupported`). A real non-degraded case - cells/python's own
    # `encrypt_xlsx` example, whose own chunk text genuinely spells out "encrypt" - stays "exact".
    for pilot in ("cells/net", "cells/java", "cells/cpp", "cells/rust"):
        (matches,) = _ask(pilot, [("lookup", {"query": "encrypt workbook"})])
        protection = [
            match
            for match in matches
            if _final_segment(match["text"].splitlines()[0]) == "WorkbookProtection"
        ]
        assert len(protection) == 1, (pilot, [m["text"].splitlines()[0] for m in matches])
        (match,) = protection
        assert match["match_quality"] == "partial", pilot
        assert "encrypt" in match["unmatched_terms"], pilot
        assert "No file-encryption API" in match["limitation"], pilot
    (matches,) = _ask("cells/python", [("lookup", {"query": "encrypt xlsx"})])
    encryptors = [
        match for match in matches if _final_segment(match["text"].splitlines()[0]) == "encrypt_xlsx"
    ]
    assert encryptors, [m["text"].splitlines()[0] for m in matches]
    for encryptor in encryptors:
        assert encryptor["match_quality"] == "exact", encryptor
        assert not encryptor["unmatched_terms"]


def _replay_f07() -> None:
    # G3/TC-918: infra/fetch_product_reference.py's recheck_registry is now wired into
    # scripts/refresh/refreshlib/prepare.py's real repin path (sidecars(), reading pdf/java's own
    # package_registry_pdf_java.json for its ecosystem/coordinate - never onboard.py's Helm-
    # ingestion-job command, deliberately deferred as OQ-030), and product_reference_pdf_java.json
    # was regenerated for real against the live Maven Central registry. The install and freshness
    # answers now carry that live-rechecked version instead of the stale 2026-11-11 claim.
    install = _reference("pdf/java")["install"]
    freshness = _reference("pdf/java")["freshness"]
    assert "org.aspose:aspose-pdf-foss:26.12.0" in install["text"]
    assert "Maven Central serves version 26.12.0." in install["text"]
    assert "26.9.0, which is not the served version" in install["text"]
    assert "registry checked 2026-12-23T20:04:08Z" in install["notice"]
    assert freshness["published_version"] == "26.12.0"


def _replay_f08() -> None:
    # G3/TC-918: the same registry recheck also regenerated product_reference_cells_net.json,
    # product_reference_cells_python.json and product_reference_pdf_net.json for real; the
    # ``compatibility`` answer for each now serves the published package's OWN live-refetched
    # metadata instead of transcribing the packaging manifest at the indexed commit.
    cases = {
        "cells/net": "net8.0",
        "cells/python": ">=3.10",
        "pdf/net": "net10.0, .NETFramework4.8, net8.0, net9.0, .NETStandard2.0",
    }
    for pilot, expected in cases.items():
        compat = _reference(pilot)["compatibility"]
        assert compat["text"] == expected, pilot
        assert "published package's own metadata" in compat["notice"], pilot
        assert "not transcribed from the packaging manifest" in compat["notice"], pilot


def _replay_f11() -> None:
    # G3/TC-918: product_reference_pdf_typescript.json and product_reference_tex_python.json were
    # re-fetched for real. pdf/typescript's own THIRD-PARTY-NOTICES.md genuinely discloses an
    # embedded AGPLv3-with-font-exception font (confirmed live) and now reaches the license answer.
    # tex/python's own LICENSE-FONTS file is ALSO now fetched and served verbatim - but its real
    # content at the indexed commit says no font is bundled yet: there is no live AGPL notice to
    # disclose for tex/python today, so this asserts the real (honest) placeholder text reaches the
    # answer, never a fabricated AGPL fingerprint that is not actually there.
    (pdf_ts_license,) = _ask("pdf/typescript", [("get_product_reference", {"section": "license"})])
    assert pdf_ts_license["text"] == "MIT"
    assert "THIRD-PARTY-NOTICES.md" in pdf_ts_license["notice"]
    assert "AGPLv3 with font exception" in pdf_ts_license["notice"]
    (tex_license,) = _ask("tex/python", [("get_product_reference", {"section": "license"})])
    assert tex_license["text"] == "MIT"
    assert "LICENSE-FONTS" in tex_license["notice"]
    assert "will be added here when fonts are bundled in a future task" in tex_license["notice"]


#: Ranked searches whose pages the response size cap trims: library, query, page size. The first four are the
#: pages that held one match fewer once the warnings were added; each walk follows next_offset to the end.
PAGED_QUERIES = (
    ("3d/java", "Scene", 10),
    ("3d/net", "Scene", 10),
    ("3d/typescript", "Scene", 10),
    ("slides/python", "slide", 50),
    ("slides/python", "slide", 100),
    ("pdf/net", "Text", 100),
)


def _walk(pilot: str, query: str, top_k: int) -> tuple[list[str], int]:
    """The doc ids of every page of a ``search_symbols`` query, following ``next_offset``, and how many
    matches the size cap left off those pages."""
    family, platform = pilot.split("/")

    async def session() -> tuple[list[str], int]:
        server = serve_stdio.build_stdio_server(
            DeploymentConfig(family=family, platform=platform), manifests_dir=MANIFESTS
        )
        received: list[str] = []
        omitted = 0
        offset: int | None = 0
        async with Client(server) as client:
            while offset is not None:
                arguments = {"query": query, "top_k": top_k, "offset": offset}
                reply = await client.call_tool("search_symbols", arguments)
                assert not reply.is_error and reply.structured_content is not None, (pilot, arguments)
                page = reply.structured_content["result"]
                (following,) = {item["next_offset"] for item in page}
                assert following is None or following == offset + len(page), (pilot, arguments, following)
                received += [item["doc_id"] for item in page]
                omitted += reply.structured_content["response_budget"]["omitted_items"]
                offset = following
        return received, omitted

    with replay.no_embedding_gateway_env():
        return anyio.run(session)


def _replay_f13() -> None:
    store = GenerationManifestStore(MANIFESTS)
    for pilot, query, top_k in PAGED_QUERIES:
        family, platform = pilot.split("/")
        ranked = search_symbols(store, Scope(family=family, platform=platform), query, top_k=100_000)
        assert isinstance(ranked, list) and ranked, (pilot, query)
        received, omitted = _walk(pilot, query, top_k)
        assert omitted > 0, (pilot, query, top_k, "no page of this walk is trimmed any more")
        assert received == [match.doc_id for match in ranked], (pilot, query, top_k)


def _replay_f14() -> None:
    for pilot, name in (
        ("3d/java", "com.aspose.threed.Scene.save"),
        ("cells/typescript", "Workbook.save"),
        ("slides/net", "Aspose.Slides.Foss.ISlide.Remove"),
    ):
        symbol, members = _ask(pilot, [("get_symbol", {"fqn": name}), ("list_members", {"fqn": name})])
        warnings = list(symbol["known_defects"])
        assert warnings, (pilot, name)
        assert members[: len(warnings)] == warnings, (pilot, name)
        assert set(symbol["member_lines"]) <= set(members), (pilot, name)


def _replay_f17() -> None:
    for pilot in ("3d/java", "3d/net", "slides/net", "words/net"):
        assert "Sources disagree" not in json.dumps(_reference(pilot)["compatibility"]), pilot
    # G3/TC-910 re-index: cells/go used to be the pilot with a real, disclosed disagreement here
    # (AGENTS.md said "1.18", go.mod said otherwise, at the old commit fa4e890e). The re-index's fresh
    # fetch_product_reference.py run (at d4e55cab, v26.12.0) pulled a current AGENTS.md that now agrees
    # with go.mod (both say Go 1.24.5) - a genuine upstream improvement, not a weakened check. No pilot
    # currently has a live "Sources disagree" case to replay positively; this keeps the negative guard.
    assert "Sources disagree" not in json.dumps(_reference("cells/go")["compatibility"])


def _replay_f19() -> None:
    indexed = {
        "3d/typescript": "66cb26df3b031f0bf6976d4e88dc89721983afa4",
        "barcode/python": "06eca5c01e13ed6d59a640f1cf330c1c5a57d151",
        "html/python": "bf0f1e7a6d29ca9e14de576fe3ff1aa49ddbaf11",
        "cells/rust": "1a6004af47b1ef15385f9d36d381a8172428cc7e",
        "cells/typescript": "fc186507e5b7124f4664aa6035f25cfd3112367d",
        "pdf/typescript": "2534581d6051d750a5ffba1232febab5c1dbd9b0",
    }
    for pilot, commit in indexed.items():
        assert f"git checkout {commit}" in _text(pilot, "install"), pilot
    for pilot in PILOTS:
        lines = [line.strip() for line in _text(pilot, "install").splitlines()]
        for number, line in enumerate(lines):
            if not line.startswith("git clone "):
                continue
            following = lines[number + 1 : number + 3]
            assert any(step.startswith("git checkout ") for step in following), (pilot, line)
        for line in lines:
            if re.search(r'\bgit = "https', line):
                assert 'rev = "' in line, (pilot, line)
    assert "Once the repository is live" not in _text("cells/rust", "install")


def _replay_f20() -> None:
    report = _reference("page/python")["freshness"]
    assert report["published_version"] == "26.9.0"
    assert report["latest_release_tag"] == "26.7.0"
    assert "published package" not in report["drift_message"]
    assert "26.9.0" in report["drift_message"]
    assert "published package" not in json.dumps(_reference("page/python")["install"])


def _replay_f23() -> None:
    for pilot in PILOTS:
        served = json.dumps(_reference(pilot), ensure_ascii=False)
        found = sorted({match.group(0) for match in INTERNAL.finditer(served)})
        assert not found, (pilot, found)
        refs = sorted(
            {defect.subject.refs[0] for defect in _defects(pilot) if defect.subject.kind != "commit"}
        )
        for ref, answer in zip(refs, _ask(pilot, [("get_symbol", {"fqn": r}) for r in refs]), strict=True):
            lines = json.dumps(answer.get("known_defects", ()), ensure_ascii=False)
            assert not INTERNAL.search(lines), (pilot, ref, INTERNAL.search(lines))


def _replay_f24() -> None:
    from foss_mcp.mcp.identity import _TASK_VERBS, _TITLE_MAX

    for pilot in PILOTS:
        tasks = re.findall(r"query='how do I ([^']*)'", _tools(pilot)["lookup"])
        assert tasks, pilot
        for task in tasks:
            assert task.split()[0] in _TASK_VERBS and len(task) < _TITLE_MAX, (pilot, task)


def _replay_f26() -> None:
    # G3/TC-910 re-index: pdf/go's indexed commit moved to 91dec40a (v0.20.3), which is now in sync
    # with the latest release, so pdf/go is no longer a usable "drifted library" example here.
    # pdf/net still is; its own indexed commit plays the role pdf/go's used to.
    pdf_net_commit = UNSAFE_COMMITS["pdf/net"][0]
    (report,) = _ask("pdf/net", [("report_index_freshness", {"current_source_commit": pdf_net_commit})])
    assert report["package_ahead_of_index"] is True
    assert report["freshness_state"] == "stale" and report["stale"] is True
    for pilot in PILOTS:
        commit = _reference(pilot)["freshness"]["indexed_source_commit"]
        (supplied,) = _ask(pilot, [("report_index_freshness", {"current_source_commit": commit})])
        for answer in (supplied, _reference(pilot)["freshness"]):
            if answer["package_ahead_of_index"] is True:
                assert answer["freshness_state"] != "fresh" and answer["stale"] is True, pilot


REPLAYS: dict[str, Callable[[], None]] = {
    "RD4-001": _replay_f01,
    "RD4-002": _replay_f02,
    "RD4-003": _replay_f03,
    "RD4-004": _replay_f04,
    "RD4-005": _replay_f05,
    "RD4-006": _replay_f06,
    "RD4-007": _replay_f07,
    "RD4-008": _replay_f08,
    "RD4-009": _replay_f09,
    "RD4-010": _replay_f10,
    "RD4-011": _replay_f11,
    "RD4-012": _replay_f12,
    "RD4-013": _replay_f13,
    "RD4-014": _replay_f14,
    "RD4-017": _replay_f17,
    "RD4-019": _replay_f19,
    "RD4-020": _replay_f20,
    "RD4-023": _replay_f23,
    "RD4-024": _replay_f24,
    "RD4-026": _replay_f26,
}


@pytest.mark.parametrize("row", sorted(REPLAYS))
def test_a_closed_row_still_holds(row: str) -> None:
    REPLAYS[row]()


#: The warnings TC-906 added or re-stated for defects found by the upstream audit of 2026-11-27: library,
#: entry id, a name a caller asks get_symbol for.
DRIFT_ENTRIES = (
    # G3/TC-910 re-index: all 6 pdf/go rows (PDF-GO-010..015) were removed from here - the re-indexed
    # commit 91dec40a (v0.20.3) is a real security release that fixed every one of them, so none is
    # `open` any more and pdf/go no longer has a live upstream-drift warning to demonstrate.
    ("pdf/cpp", "PDF-CPP-016", "Aspose::Pdf::Annotations::RedactionAnnotation::Redact"),
    ("pdf/cpp", "PDF-CPP-017", "Aspose::Pdf::Facades::PdfFileSignature::RemoveSignatures"),
    ("pdf/cpp", "PDF-CPP-018", "Aspose::Pdf::Forms::Form::Flatten"),
    ("pdf/cpp", "PDF-CPP-019", "Aspose::Pdf::Annotations::AnnotationCollection"),
    ("pdf/typescript", "PDF-TS-012", "revocation.OcspResponse"),
    ("pdf/typescript", "PDF-TS-013", "document.Document.Sign"),
    ("pdf/typescript", "PDF-TS-014", "redact.RedactOptions"),
    ("pdf/net", "PDF-NET-011", "Aspose.Pdf.Document.Save"),
    ("pdf/net", "PDF-NET-012", "Aspose.Pdf.Annotations.RedactionAnnotation.Redact"),
    ("pdf/java", "PDF-JAVA-010", "org.aspose.pdf.EmbeddedFileCollection.add"),
    # G3/TC-910 re-index: CELLS-GO-016 and CELLS-GO-017 (re-verified against d4e55cab, v26.12.0) are
    # now `fixed_upstream` too, leaving CELLS-GO-015 as cells/go's only remaining open drift warning.
    ("cells/go", "CELLS-GO-015", "Workbook.SetPassword"),
    ("imaging/net", "IMAGING-NET-004", "Aspose.Imaging.Foss.ImageProbe.Probe"),
    ("slides/java", "SLIDES-JAVA-013", "org.aspose.slides.foss.Presentation"),
    ("slides/java", "SLIDES-JAVA-014", "org.aspose.slides.foss.ISlideCollection.removeAt"),
    ("slides/net", "SLIDES-NET-010", "Aspose.Slides.Foss.Slide"),
    ("slides/python", "SLIDES-PY-011", "aspose.slides_foss.Comment"),
    ("note/python", "NOTE-PY-011", "aspose.note.RichText"),
    ("cells/typescript", "CELLS-TYPESCRIPT-020", "aspose_cells.workbook.Workbook"),
    ("slides/cpp", "SLIDES-CPP-010", "Aspose::Slides::Foss::AutoShape"),
)


@pytest.mark.parametrize("pilot", sorted({pilot for pilot, _, _ in DRIFT_ENTRIES}))
def test_every_upstream_drift_warning_reaches_its_symbol_limitations_and_freshness(pilot: str) -> None:
    wanted = [(defect_id, name) for library, defect_id, name in DRIFT_ENTRIES if library == pilot]
    answers = _ask(pilot, [("get_symbol", {"fqn": name}) for _, name in wanted])
    for (defect_id, name), answer in zip(wanted, answers, strict=True):
        defect = _defect(pilot, defect_id)
        assert defect.status == "open", defect_id
        assert re.search(r"read|changelog|upstream", f"{defect.summary} {defect.evidence.repro}"), defect_id
        assert _carries(answer.get("known_defects", ()), defect), (defect_id, name)
        assert f"Registry entry {defect_id}." in _text(pilot, "limitations"), defect_id
        assert _carries(_reference(pilot)["freshness"]["known_defects"], defect), defect_id
