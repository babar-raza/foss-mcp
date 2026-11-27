"""G3/TC-660 (REQ-G3-015): real end-to-end coverage for this card's own two changes.

1. ``search_symbols.py``'s ``_SYMBOL_DEFECT_SUBJECT_KINDS`` widened from ``{"method", "class"}`` to
   ``{"method", "class", "package"}`` (the architectural fix: a ``package``-kind known-defect entry's
   ``subject.refs`` was silently unreachable from ``search_symbols``/``lookup`` before, even though
   ``get_symbol.known_defect_lines`` has no such kind filter and already surfaced it).
2. 9 real, already-committed ``known_defects`` entries across 9 pilots gained real sibling-symbol
   names in their own ``subject.refs`` arrays, confirmed live against each pilot's real baked
   ``infra/demo-manifests`` generation (never a guess at the FQN string - this card's own text warns
   a wrong string is worse than a missing one), plus the independent ``CELLS-GO-001``/``CELLS-GO-011``
   correction (Go's real FQN convention has no package prefix, unlike the two always-broken refs the
   registry carried before).

Every test below reads the REAL, committed ``config/known_defects/*.yaml`` registry files this card
wrote (``load_known_defects`` uses its own default, production ``REGISTRY_DIR`` - nothing here is
monkeypatched) and queries REAL symbol content loaded from the real, committed
``infra/demo-manifests`` directory via ``tests.conformance.corpus.load_demo_manifests_corpus`` (copied
to a temp directory first; the repository itself is never written to). Calls go through
``foss_mcp.mcp.server``'s own ``_wrap_get_symbol``/``_wrap_search_symbols`` closures - the exact
callables a real deployed server registers as its ``get_symbol``/``search_symbols`` tools - rather than
calling ``foss_mcp.mcp.tools.get_symbol.get_symbol``/``search_symbols.search_symbols`` directly, so this
module also proves the real server wiring, not just the underlying functions.

Ambiguous-FQN findings worth recording here (this card's own "ambiguous-FQN note" anticipated exactly
this): for several symbols, ``get_symbol`` and ``search_symbols`` resolve a bare name to DIFFERENT
primary FQN strings when the real registry has both a canonical module-qualified form and a
re-export/alias shell for the same type (``PdfDevice``/``TeXOptions`` in tex/python, ``Scene`` in
3d/python, ``SlideCollection``/``NotesSlideManager`` in slides/python all show this). Confirmed live,
not assumed: both forms were added to the relevant entry's own ``refs`` array so the disclosure
reaches whichever surface a caller uses, regardless of which form that surface's own alias-collapsing
logic happens to prefer. ``TeXJob`` (tex/python) and every ``cells``/``pdf`` method/class addition
below did NOT show this disagreement - both tools already agree on one primary form - so only that one
form was added for those.

``ObjSaveOptions``/``GltfSaveOptions`` (3d/python) are genuinely, unresolvably ambiguous bare names in
the real registry (``get_symbol`` itself reports "names 2 different types in this index" for the bare
query) - two real, distinct, non-aliased types share the same short name. The entry's own repro text
names the exact import path (``from aspose.threed.formats.obj import ObjSaveOptions``), so the
qualified, unambiguous form matching that import was used, confirmed to resolve to exactly one real
type on both surfaces.

**G3/TC-668 (OQ-028) addendum:** Group A2 below adds 6 further tests (one ``get_symbol`` + one
``search_symbols`` per pilot) proving that CELLS-NET-002, CELLS-JAVA-001 and CELLS-PY-005's own
PRE-EXISTING ``Workbook`` ref - never touched by TC-660 above, and never actually matching any real
symbol in this corpus before TC-668 - now surfaces correctly through each pilot's real,
namespace-qualified ``Workbook`` FQN.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest

from foss_mcp.indexing.known_defects import load_known_defects
from foss_mcp.mcp import server as server_module
from foss_mcp.mcp.tools.get_symbol import NotFound, SymbolSignature, extract_fqn
from tests.conformance.corpus import ConformanceCorpus, load_demo_manifests_corpus

_REPO_ROOT = Path(__file__).resolve().parents[3]
for _directory in (_REPO_ROOT / "scripts" / "audit", _REPO_ROOT / "infra"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

import replay  # noqa: E402


def _served_answers(pilot: str, calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    """The answers of the real server of *pilot* (``family/platform``) over the committed demo manifests, with the
    embedding-gateway variables unset - the path ``scripts/audit/replay.py`` uses."""
    probes = [
        replay.Probe(str(number), "TC-889", pilot, "OPEN", tool, args, {}, "test", "test")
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


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> ConformanceCorpus:
    """The real, committed ``infra/demo-manifests`` loaded through a temp-directory copy - the exact
    pattern ``tests/mcp/tools/test_lookup_table_guard_and_exact_predicate.py`` already established.
    Nothing in the real repository is ever written to; reading it is always allowed."""
    root = tmp_path_factory.mktemp("tc660-refs-population-corpus")
    return load_demo_manifests_corpus(root)


def _pilot_get_symbol(corpus: ConformanceCorpus, pilot_name: str, fqn: str):
    pilot = corpus.pilots[pilot_name]
    tool = server_module._wrap_get_symbol(corpus.store, pilot.scope)
    return tool(fqn=fqn)


def _pilot_search_symbols(corpus: ConformanceCorpus, pilot_name: str, query: str):
    pilot = corpus.pilots[pilot_name]
    tool = server_module._wrap_search_symbols(corpus.store, pilot.scope)
    return tool(query=query)


def _defect_ids(known_defect_lines: tuple[str, ...], registry_defects) -> set[str]:
    """Which real registry ``id``s a rendered ``known_defects`` tuple corresponds to, matched by each
    defect's own (always-unique) ``summary`` substring - the rendered line never carries the bare id
    itself, only ``summary``/``user_action``/``evidence.repro`` text (see ``_render_known_defect``)."""
    ids = set()
    for defect in registry_defects:
        if any(defect.summary in line for line in known_defect_lines):
            ids.add(defect.id)
    return ids


# --------------------------------------------------------------------------------------------
# Group A: method/class-kind additions (cells/net, cells/java, cells/python, pdf/java, pdf/cpp) -
# real end-to-end get_symbol AND search_symbols calls on the NEW ref name, through the real server
# wrapper, against the real infra/demo-manifests data.
# --------------------------------------------------------------------------------------------


def test_cells_net_save_options_surfaces_cells_net_002_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "cells__net", "SaveOptions")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("cells", "net")
    assert _defect_ids(result.known_defects, defects) == {"CELLS-NET-002"}


def test_cells_net_pdf_save_options_surfaces_cells_net_002_via_search_symbols(
    corpus: ConformanceCorpus,
) -> None:
    result = _pilot_search_symbols(corpus, "cells__net", "PdfSaveOptions")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("cells", "net")
    hit_ids: set[str] = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"CELLS-NET-002"}


def test_cells_java_save_options_surfaces_cells_java_001_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "cells__java", "SaveOptions")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("cells", "java")
    assert _defect_ids(result.known_defects, defects) == {"CELLS-JAVA-001"}


def test_cells_java_save_options_surfaces_cells_java_001_via_search_symbols(
    corpus: ConformanceCorpus,
) -> None:
    result = _pilot_search_symbols(corpus, "cells__java", "SaveOptions")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("cells", "java")
    hit_ids = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"CELLS-JAVA-001"}


def test_cells_python_cell_surfaces_cells_py_005_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "cells__python", "Cell")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("cells", "python")
    assert _defect_ids(result.known_defects, defects) == {"CELLS-PY-005"}


def test_cells_python_cell_surfaces_cells_py_005_via_search_symbols(corpus: ConformanceCorpus) -> None:
    result = _pilot_search_symbols(corpus, "cells__python", "Cell")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("cells", "python")
    hit_ids = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"CELLS-PY-005"}


def test_pdf_java_text_stamp_surfaces_pdf_java_002_only_via_get_symbol(corpus: ConformanceCorpus) -> None:
    """Confirms both the addition (PDF-JAVA-002) and the explicit non-addition this card calls for:
    PDF-JAVA-001 (WatermarkArtifact) recommends TextStamp only as a workaround, never as another
    affected symbol, so querying TextStamp must never surface PDF-JAVA-001."""
    result = _pilot_get_symbol(corpus, "pdf__java", "org.aspose.pdf.TextStamp")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("pdf", "java")
    assert _defect_ids(result.known_defects, defects) == {"PDF-JAVA-002"}


def test_pdf_java_text_stamp_surfaces_pdf_java_002_only_via_search_symbols(corpus: ConformanceCorpus) -> None:
    result = _pilot_search_symbols(corpus, "pdf__java", "org.aspose.pdf.TextStamp")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("pdf", "java")
    hit_ids = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"PDF-JAVA-002"}


def test_pdf_cpp_text_absorber_surfaces_pdf_cpp_001_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "pdf__cpp", "Aspose::Pdf::Text::TextAbsorber")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("pdf", "cpp")
    assert _defect_ids(result.known_defects, defects) == {"PDF-CPP-001"}


def test_pdf_cpp_crypto_algorithm_surfaces_pdf_cpp_001_via_search_symbols(corpus: ConformanceCorpus) -> None:
    result = _pilot_search_symbols(corpus, "pdf__cpp", "Aspose::Pdf::CryptoAlgorithm")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("pdf", "cpp")
    hit_ids = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"PDF-CPP-001"}


# --------------------------------------------------------------------------------------------
# Group A2 (G3/TC-668, OQ-028): CELLS-NET-002, CELLS-JAVA-001 and CELLS-PY-005's own PRE-EXISTING
# ``Workbook`` ref was a bare, unqualified name that never matched any real symbol in the real
# ``infra/demo-manifests`` data (TC-660's own worker found this live while adding the
# SaveOptions/PdfSaveOptions/Cell sibling refs above, but it was out of that card's scope - see
# OQ-028). This card corrected each entry's ``Workbook`` ref to its real, namespace-qualified FQN
# (``Aspose.Cells_FOSS.Workbook``, ``org.aspose.cells_foss.Workbook``,
# ``aspose.cells_foss.workbook.Workbook`` respectively - each confirmed live against the real,
# committed ``infra/demo-manifests`` corpus before being written, via the exact same
# ``_wrap_get_symbol``/``_wrap_search_symbols`` calls these tests themselves make). These tests
# query the bare short name ``Workbook`` - the real server's own symbol-resolution path maps it to
# the qualified FQN, and it is that qualified FQN which must now appear in the entry's ``refs`` and
# therefore surface the defect; before this card's fix, the bare ``Workbook`` ref in the registry
# never matched the qualified resolved FQN and these calls would have surfaced no defect at all.
# --------------------------------------------------------------------------------------------


def test_cells_net_workbook_surfaces_cells_net_002_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "cells__net", "Workbook")
    assert isinstance(result, SymbolSignature) and result.found
    assert result.fqn == "Aspose.Cells_FOSS.Workbook"
    defects = load_known_defects("cells", "net")
    assert _defect_ids(result.known_defects, defects) == {"CELLS-NET-002"}


def test_cells_net_workbook_surfaces_cells_net_002_via_search_symbols(corpus: ConformanceCorpus) -> None:
    result = _pilot_search_symbols(corpus, "cells__net", "Workbook")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("cells", "net")
    hit_ids: set[str] = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"CELLS-NET-002"}


def test_cells_java_workbook_surfaces_cells_java_001_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "cells__java", "Workbook")
    assert isinstance(result, SymbolSignature) and result.found
    assert result.fqn == "org.aspose.cells_foss.Workbook"
    defects = load_known_defects("cells", "java")
    # G3/TC-906 (F10): the data-loss entry about loading a workbook now also names Workbook.
    assert _defect_ids(result.known_defects, defects) == {"CELLS-JAVA-001", "CELLS-JAVA-005"}


def test_cells_java_workbook_surfaces_cells_java_001_via_search_symbols(corpus: ConformanceCorpus) -> None:
    result = _pilot_search_symbols(corpus, "cells__java", "Workbook")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("cells", "java")
    hit_ids: set[str] = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    # G3/TC-906 (F10): a search hit on Workbook carries the data-loss entry's compact line too.
    assert hit_ids == {"CELLS-JAVA-001", "CELLS-JAVA-005"}


def test_cells_python_workbook_surfaces_cells_py_005_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "cells__python", "Workbook")
    assert isinstance(result, SymbolSignature) and result.found
    assert result.fqn == "aspose.cells_foss.workbook.Workbook"
    defects = load_known_defects("cells", "python")
    assert _defect_ids(result.known_defects, defects) == {"CELLS-PY-003", "CELLS-PY-005"}


def test_cells_python_workbook_surfaces_cells_py_005_via_search_symbols(corpus: ConformanceCorpus) -> None:
    result = _pilot_search_symbols(corpus, "cells__python", "Workbook")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("cells", "python")
    hit_ids: set[str] = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"CELLS-PY-003", "CELLS-PY-005"}


# --------------------------------------------------------------------------------------------
# Group B: package-kind additions (tex/python, slides/python, 3d/python) - at least one test per
# pilot proving search_symbols now surfaces the defect (the architectural fix itself) and at least
# one proving get_symbol still works too (it never needed the fix; regression guard).
# --------------------------------------------------------------------------------------------


def test_tex_python_tex_job_surfaces_no_known_defect_via_search_symbols(corpus: ConformanceCorpus) -> None:
    """G3/TC-853 (RD2-258): TEX-PYTHON-001 (subject.kind "package", the architectural case this group once proved through
    tex/python) was RETIRED: at the pin tex/python now serves (07db3203, release 26.11.1) every source file parses and
    ``import aspose_tex`` works, so a disclosure that the library cannot be imported would be false. The package-kind
    mechanism itself is still proven below through slides/python (SLIDES-PY-001) and 3d/python; here the symbol must be found
    and carry NO defect, and the pilot's registry must be empty."""
    result = _pilot_search_symbols(corpus, "tex__python", "TeXJob")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    assert not load_known_defects("tex", "python")
    assert not any(match.known_defects for match in result)


def test_tex_python_tex_job_surfaces_no_known_defect_via_get_symbol(corpus: ConformanceCorpus) -> None:
    """Regression guard for the retirement above: ``get_symbol`` answers TeXJob and attaches no defect line."""
    result = _pilot_get_symbol(corpus, "tex__python", "TeXJob")
    assert isinstance(result, SymbolSignature) and result.found
    assert not result.known_defects


def test_slides_python_notes_slide_manager_surfaces_slides_py_001_via_search_symbols(
    corpus: ConformanceCorpus,
) -> None:
    result = _pilot_search_symbols(corpus, "slides__python", "NotesSlideManager")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("slides", "python")
    hit_ids = set()
    for match in result:
        hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"SLIDES-PY-001"}


def test_slides_python_slide_collection_still_surfaces_slides_py_001_via_get_symbol(
    corpus: ConformanceCorpus,
) -> None:
    result = _pilot_get_symbol(corpus, "slides__python", "SlideCollection")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("slides", "python")
    assert _defect_ids(result.known_defects, defects) == {"SLIDES-PY-001"}


def test_3d_python_scene_surfaces_all_five_package_entries_via_search_symbols(
    corpus: ConformanceCorpus,
) -> None:
    """All 5 real 3d/python package-kind entries name Scene (export/reload behavior) - a query that
    reaches the real Scene chunk must surface all 5, not merely one, now that search_symbols no
    longer drops package-kind entries."""
    result = _pilot_search_symbols(corpus, "3d__python", "Scene")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("3d", "python")
    hit_ids: set[str] = set()
    for match in result:
        if extract_fqn(match.text) in ("aspose.threed.Scene", "aspose.threed.Scene.Scene"):
            hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"3D-PYTHON-001", "3D-PYTHON-002", "3D-PYTHON-006", "3D-PYTHON-008", "3D-PYTHON-010"}


def test_3d_python_scene_still_surfaces_all_five_package_entries_via_get_symbol(
    corpus: ConformanceCorpus,
) -> None:
    result = _pilot_get_symbol(corpus, "3d__python", "Scene")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("3d", "python")
    assert _defect_ids(result.known_defects, defects) == {
        "3D-PYTHON-001",
        "3D-PYTHON-002",
        "3D-PYTHON-006",
        "3D-PYTHON-008",
        "3D-PYTHON-010",
    }


def test_3d_python_obj_save_options_surfaces_3d_python_001_and_010_via_search_symbols(
    corpus: ConformanceCorpus,
) -> None:
    """ObjSaveOptions is genuinely ambiguous as a bare name (2 real, non-aliased types share it) - the
    exact import-path-qualified form the entries' own repro text names is used, and resolves to
    exactly one real type carrying both affected entries."""
    result = _pilot_search_symbols(corpus, "3d__python", "aspose.threed.formats.obj.ObjSaveOptions")
    assert isinstance(result, list) and result, f"expected a real symbol hit, got {result!r}"
    defects = load_known_defects("3d", "python")
    hit_ids: set[str] = set()
    for match in result:
        if extract_fqn(match.text) == "aspose.threed.formats.obj.ObjSaveOptions":
            hit_ids |= _defect_ids(match.known_defects, defects)
    assert hit_ids == {"3D-PYTHON-001", "3D-PYTHON-010"}


def test_3d_python_gltf_save_options_surfaces_3d_python_002_via_get_symbol(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "3d__python", "aspose.threed.formats.gltf.GltfSaveOptions")
    assert isinstance(result, SymbolSignature) and result.found
    defects = load_known_defects("3d", "python")
    assert "3D-PYTHON-002" in _defect_ids(result.known_defects, defects)


# --------------------------------------------------------------------------------------------
# Group C: no-regression check - a pilot's existing method/class-kind entry, unaffected by the
# architectural change, still behaves identically.
# --------------------------------------------------------------------------------------------


def test_pdf_java_watermark_artifact_method_kind_entry_unaffected_by_the_architectural_change(
    corpus: ConformanceCorpus,
) -> None:
    """PDF-JAVA-001 (``org.aspose.pdf.WatermarkArtifact``, method-scoped, untouched by this card -
    its own text explicitly says TextStamp is a workaround, never another affected symbol) must
    still surface identically through both tools - the kind-set widening only ADDS "package", so a
    method-scoped entry's own behavior is untouched. Also re-confirms PDF-JAVA-001 never gained the
    TextStamp ref this card added to PDF-JAVA-002 only."""
    defects = load_known_defects("pdf", "java")

    gs_result = _pilot_get_symbol(corpus, "pdf__java", "org.aspose.pdf.WatermarkArtifact")
    assert isinstance(gs_result, SymbolSignature) and gs_result.found
    assert _defect_ids(gs_result.known_defects, defects) == {"PDF-JAVA-001"}

    ss_result = _pilot_search_symbols(corpus, "pdf__java", "org.aspose.pdf.WatermarkArtifact")
    assert isinstance(ss_result, list) and ss_result
    ss_hit_ids: set[str] = set()
    for match in ss_result:
        ss_hit_ids |= _defect_ids(match.known_defects, defects)
    assert ss_hit_ids == {"PDF-JAVA-001"}


# --------------------------------------------------------------------------------------------
# Group D: the independent cells/go correction - CELLS-GO-001/CELLS-GO-011's refs never matched
# anything (wrong FQN convention) until this card's correction; now they do.
# --------------------------------------------------------------------------------------------


def test_cells_go_001_corrected_ref_now_matches_a_real_get_symbol_cell_call(
    corpus: ConformanceCorpus,
) -> None:
    """Before this card's correction, CELLS-GO-001's ref was ``cells_foss.Cell`` - Go's real FQN
    convention (``chunk_builder._entry_fqn``: the bare name, no package prefix, confirmed against the
    real cells/go fixture and generation data) meant this literally never matched any real symbol, in
    any version of this registry. This proves the corrected bare ``Cell`` ref now does."""
    result = _pilot_get_symbol(corpus, "cells__go", "Cell")
    assert isinstance(result, SymbolSignature) and result.found
    assert result.fqn == "Cell"
    defects = load_known_defects("cells", "go")
    assert "CELLS-GO-001" in _defect_ids(result.known_defects, defects)


def test_cells_go_011_corrected_ref_now_matches_a_real_get_symbol_calculate_formula_call(
    corpus: ConformanceCorpus,
) -> None:
    result = _pilot_get_symbol(corpus, "cells__go", "CalculateFormula")
    assert isinstance(result, SymbolSignature) and result.found
    assert result.fqn == "CalculateFormula"
    defects = load_known_defects("cells", "go")
    assert "CELLS-GO-011" in _defect_ids(result.known_defects, defects)


def test_cells_go_001_ref_would_never_have_matched_under_the_old_wrong_fqn_form(
    corpus: ConformanceCorpus,
) -> None:
    """Documents the real, independent bug this card fixed: the OLD ref value
    (``cells_foss.Cell``) is not a real FQN in this pilot's index at all - proving the correction was
    necessary, not cosmetic."""
    result = _pilot_get_symbol(corpus, "cells__go", "cells_foss.Cell")
    assert isinstance(result, NotFound)
    assert result.found is False


# --------------------------------------------------------------------------------------------
# Sanity: an unrelated query in an affected pilot carries no known_defects at all.
# --------------------------------------------------------------------------------------------


def test_an_unrelated_cells_net_symbol_carries_no_known_defects(corpus: ConformanceCorpus) -> None:
    result = _pilot_get_symbol(corpus, "cells__net", "Color")
    assert isinstance(result, SymbolSignature) and result.found
    assert result.known_defects == ()


# --------------------------------------------------------------------------------------------
# Group E (G3/TC-889): the library defects seen during example adoption. Each entry reaches the affected symbols, the
# limitations answer and the freshness answer, and follows only the served examples that use what it describes.
# --------------------------------------------------------------------------------------------

_JAVA_SLIDES = "org.aspose.slides.foss."
_JAVA_3D = "com.aspose.threed."

# (pilot, entry id) -> the exact titles of the served examples that carry the entry.
_ADOPTION_ENTRY_EXAMPLES: dict[tuple[str, str], tuple[str, ...]] = {
    # Every served cells/typescript example names Workbook; none loads and then restyles, sets protection, loads a
    # filtered sheet or reads HtmlDocument.tables, so these four follow no example.
    ("cells__typescript", "CELLS-TYPESCRIPT-015"): (),
    ("cells__typescript", "CELLS-TYPESCRIPT-016"): (),
    ("cells__typescript", "CELLS-TYPESCRIPT-017"): (),
    ("cells__typescript", "CELLS-TYPESCRIPT-018"): (),
    # Load and save damage: the one example that loads a workbook and saves it again, and the one other example that
    # sets a formula and loads the file back. No example that never loads carries it.
    ("cells__typescript", "CELLS-TYPESCRIPT-019"): (
        "Example: Quick Start: save Products in XLSX format, update and reload",
        "Example: Write typed entries and a calculation expression, then reload and confirm them",
    ),
    ("slides__java", "SLIDES-JAVA-012"): (),
    ("3d__java", "3D-JAVA-015"): (),
    ("3d__java", "3D-JAVA-016"): (
        "Example: Detect the STL format of a file stream and load its mesh",
        "Example: Save a sphere mesh as an ASCII STL file",
    ),
    ("3d__java", "3D-JAVA-017"): ("Example: Define a NURBS curve's control data and read it back",),
}

# (pilot, entry id, the name a caller asks get_symbol for): whole types and members of the affected types.
_ADOPTION_SYMBOL_QUERIES = (
    ("cells__typescript", "CELLS-TYPESCRIPT-015", "aspose_cells.cell.Cell"),
    ("cells__typescript", "CELLS-TYPESCRIPT-015", "Cell.style"),
    ("cells__typescript", "CELLS-TYPESCRIPT-015", "aspose_cells.types.Border"),
    ("cells__typescript", "CELLS-TYPESCRIPT-016", "aspose_cells.types.Protection"),
    ("cells__typescript", "CELLS-TYPESCRIPT-016", "aspose_cells.types.EncryptionType"),
    ("cells__typescript", "CELLS-TYPESCRIPT-017", "Worksheet.setAutoFilter"),
    ("cells__typescript", "CELLS-TYPESCRIPT-017", "aspose_cells.autofilter.AutoFilter"),
    ("cells__typescript", "CELLS-TYPESCRIPT-018", "aspose_cells.html.htmlTable.HtmlTable"),
    ("cells__typescript", "CELLS-TYPESCRIPT-019", "aspose_cells.cell.Cell"),
    ("cells__typescript", "CELLS-TYPESCRIPT-019", "Cell.setFormula"),
    ("cells__typescript", "CELLS-TYPESCRIPT-019", "aspose_cells.types.Font"),
    ("slides__java", "SLIDES-JAVA-012", _JAVA_SLIDES + "ISlidesPicture.getImage"),
    ("slides__java", "SLIDES-JAVA-012", _JAVA_SLIDES + "IPictureFillFormat.getPicture"),
    ("slides__java", "SLIDES-JAVA-012", _JAVA_SLIDES + "IPictureFrame"),
    ("3d__java", "3D-JAVA-015", _JAVA_3D + "StlSaveOptions"),
    ("3d__java", "3D-JAVA-015", _JAVA_3D + "StlLoadOptions"),
    ("3d__java", "3D-JAVA-016", _JAVA_3D + "FileFormat.detect"),
    ("3d__java", "3D-JAVA-016", _JAVA_3D + "FileFormat.getExtension"),
    ("3d__java", "3D-JAVA-017", _JAVA_3D + "NurbsCurve"),
)


def _registry_entry(pilot_name: str, defect_id: str):
    family, platform = pilot_name.split("__")
    found = [defect for defect in load_known_defects(family, platform) if defect.id == defect_id]
    assert len(found) == 1, f"{defect_id} is not recorded for {pilot_name}"
    return found[0]


def _carries(lines, entry) -> bool:
    return any(entry.summary in line and entry.user_action in line for line in lines)


@pytest.mark.parametrize("pilot_name, defect_id, name", _ADOPTION_SYMBOL_QUERIES)
def test_adoption_defect_reaches_get_symbol(
    corpus: ConformanceCorpus, pilot_name: str, defect_id: str, name: str
) -> None:
    entry = _registry_entry(pilot_name, defect_id)
    result = _pilot_get_symbol(corpus, pilot_name, name)
    assert not isinstance(result, NotFound), result
    assert _carries(result.known_defects, entry), result.known_defects


@pytest.mark.parametrize("pilot_name, defect_id", sorted(_ADOPTION_ENTRY_EXAMPLES))
def test_adoption_defect_refs_are_real_indexed_symbols_and_reach_search(
    corpus: ConformanceCorpus, pilot_name: str, defect_id: str
) -> None:
    """The completeness lock checks ``method`` and ``class`` refs only; these entries are ``package``-scoped so that the
    limitations answer states them, and every ref must still be a real indexed FQN that search surfaces."""
    entry = _registry_entry(pilot_name, defect_id)
    assert entry.subject.kind == "package"
    indexed = {extract_fqn(chunk["text"]) for chunk in corpus.pilots[pilot_name].symbol_chunks()}
    assert set(entry.subject.refs) <= indexed, set(entry.subject.refs) - indexed
    for ref in entry.subject.refs:
        hits = _pilot_search_symbols(corpus, pilot_name, ref)
        assert isinstance(hits, list) and hits, (ref, hits)
        assert any(_carries(match.known_defects, entry) for match in hits), ref


@pytest.mark.parametrize("pilot_name, defect_id", sorted(_ADOPTION_ENTRY_EXAMPLES))
def test_adoption_defect_reaches_the_limitations_and_freshness_answers(
    pilot_name: str, defect_id: str
) -> None:
    entry = _registry_entry(pilot_name, defect_id)
    limitations, freshness = _served_answers(
        pilot_name.replace("__", "/"),
        [("get_product_reference", {"section": "limitations"}), ("report_index_freshness", {})],
    )
    assert entry.summary in limitations["text"] and entry.user_action in limitations["text"]
    assert _carries(freshness["known_defects"], entry), freshness["known_defects"]


@pytest.mark.parametrize("pilot_name", ["cells__typescript", "slides__java", "3d__java"])
def test_adoption_defects_follow_exactly_the_examples_that_use_them(
    corpus: ConformanceCorpus, pilot_name: str
) -> None:
    """Every served example of the pilot is asked for by its exact title through the real server: each new entry is
    carried by exactly the titles listed above, so none follows most examples or one that relies on nothing it says."""
    titles = sorted(
        {
            fqn
            for chunk in corpus.pilots[pilot_name].documents
            if (fqn := extract_fqn(chunk["text"]) or "").startswith("Example: ")
        }
    )
    assert len(titles) >= 10
    answers = _served_answers(
        pilot_name.replace("__", "/"), [("find_examples", {"query": title}) for title in titles]
    )
    expected = {key[1]: set(value) for key, value in _ADOPTION_ENTRY_EXAMPLES.items() if key[0] == pilot_name}
    assert expected
    for defect_id, expected_titles in expected.items():
        entry = _registry_entry(pilot_name, defect_id)
        assert [answer[0]["fqn"] for answer in answers] == titles
        carrying = {
            title
            for title, answer in zip(titles, answers, strict=True)
            if _carries(answer[0]["known_defects"], entry)
        }
        assert carrying == expected_titles, defect_id


def test_load_then_save_defect_follows_every_example_that_saves_a_loaded_workbook_and_none_that_never_loads(
    corpus: ConformanceCorpus,
) -> None:
    """CELLS-TYPESCRIPT-019, derived from the served code itself rather than from titles: every example that binds the
    result of ``Workbook.load`` and calls ``save`` on it carries the entry, and no example without a load does. A new
    load-and-save example that the refs cannot reach fails here."""
    codes = {
        fqn: chunk["text"].split("\nExample:\n", 1)[1]
        for chunk in corpus.pilots["cells__typescript"].documents
        if (fqn := extract_fqn(chunk["text"]) or "").startswith("Example: ")
    }
    saves_a_loaded_workbook = {
        title
        for title, code in codes.items()
        if any(
            re.search(rf"\b{name}\.save\(", code)
            for name in re.findall(r"\b(\w+) = await Workbook\.load\(", code)
        )
    }
    never_loads = {title for title, code in codes.items() if "Workbook.load(" not in code}
    assert "Example: Quick Start: save Products in XLSX format, update and reload" in saves_a_loaded_workbook
    assert len(never_loads) >= 6

    entry = _registry_entry("cells__typescript", "CELLS-TYPESCRIPT-019")
    titles = sorted(codes)
    answers = _served_answers("cells/typescript", [("find_examples", {"query": title}) for title in titles])
    carrying = {
        title
        for title, answer in zip(titles, answers, strict=True)
        if _carries(answer[0]["known_defects"], entry)
    }
    assert saves_a_loaded_workbook <= carrying, saves_a_loaded_workbook - carrying
    assert not carrying & never_loads, carrying & never_loads
