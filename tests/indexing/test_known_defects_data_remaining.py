"""KD9 (G3/TC-647, workstream J, REQ-G3-015): the round-2 audit's 15 remaining confirmed
upstream-library-bug findings across the eight remaining families, written as real,
schema-conforming ``known_defects`` entries - closing KD6-KD9's full coverage of the audit's own
47-issue ``upstream-library-bug`` category.

KD6/KD7/KD8 (TC-644/TC-645/TC-646) wrote the 3d, cells, and pdf/slides families' own data. This
module proves the eight files this card writes (``config/known_defects/barcode__python.yaml``,
``email__cpp.yaml``, ``email__python.yaml``, ``imaging__net.yaml``, ``note__python.yaml``,
``page__python.yaml``, ``tex__python.yaml``, ``words__python.yaml``) are real,
schema-conforming, loader-validated, and that every entry's ``id`` is traceable, algorithmically
(not a hand-copied id list that could silently drift from either file), back to a real
``category: "upstream-library-bug"`` finding in ``docs/round2/issues.json`` for one of these eight
families - the round-2 audit's own already-committed evidence.

``IMAGING-NET-004`` is the round-2 audit's own second headline example (the schema's own ``id``
docstring example): the exact commit ``get_product_reference(install)`` tells users to build
(``c5e77bdc7b4a5c19190b6dfae5ae9d420b5886fa``) has upstream-acknowledged hang/CPU/memory-blowup
bugs fixed 5 commits later. Unlike every other entry in this card, it is ``indexed_commit``-scoped
(``applies_to.indexed_commit``), never ``package_versions``-scoped, since it is a claim about one
specific commit, not a published package version range - the schema's own ``fixed_upstream``
non-contradiction rule makes exactly this distinction. This module proves that scoping choice
structurally, proves ``defect_is_stale`` is never even asked about it (the production
``report_index_freshness.known_defect_lines`` ``continue``s past commit-scoped defects before
reaching the ``defect_is_stale`` branch at all), and proves a REAL end-to-end
``report_index_freshness`` call surfaces it only when the indexed commit matches.

This module reads the real, committed ``config/known_defects/`` directory - never a
``tmp_path``-monkeypatched one - because the whole point is to prove the REAL data this card wrote
loads and surfaces correctly, not a synthetic fixture. The one exception is the generation store
used by the ``report_index_freshness`` end-to-end test, which is a real ``GenerationManifestStore``
built the same way ``tests/mcp/tools/test_freshness_provenance.py`` (KD5's own tests) already
established for its own ``pdf/net`` scope; here it is built for the real ``imaging/net`` scope
instead, since ``test_freshness_provenance._publish`` is hardcoded to the ``pdf/net`` scope key and
cannot be reused across families. The REGISTRY data that end-to-end test reads is real and
uncontrolled by this test; only the symbol chunk content and generation plumbing are synthetic
(there is no committed, indexed, queryable chunk corpus for imaging/net in this repository).

**Widened (TC-656 rework attempt 3, 2026-11-02):** the real "which finding needs an entry" source
is now the UNION of ``docs/round2/issues.json`` and ``docs/round3/issues.json`` (a DIFFERENT real
shape - a dict with a ``"pilots"`` key, each pilot an object with its own ``"issues"`` list), both
filtered to this card's eight family prefixes and ``category: "upstream-library-bug"``. Confirmed
directly: the real union is 16 ids, not 15 - ``PAGE-PYTHON-010``
(``PsDocument.create(page_size=...)`` silently ignored by ``to_pdf()``/``to_image()``) is
genuinely new in round3 and is this card's own addition; no other of these eight families' round-2
ids are missing or reclassified in round3.

**Widened again (G3/TC-767, 2026-11-12):** ``PAGE-PYTHON-011`` (a previously-undisclosed defect
found and independently re-verified while authoring ``TC-764``'s page/python examples, with no
round-2/round-3 audit record at all - a project-minted id, the same shape
``test_known_defects_completeness.py``'s own ``_ADDITIONAL_DISCLOSABLE_IDS`` already established
for ids such as ``3D-TYPESCRIPT-STL-001``/``3D-TYPESCRIPT-FBX-001``) is a real, independently
reproduced silent-page-count-loss defect: ``PsDocument.to_pdf()``/``to_image()`` on an
``is_eps=True`` multi-page document silently merge every page's drawing commands onto one output
page with zero error (a real 3-page EPS document, built via the real installed package's own
``create()``/``add_page()`` API with distinct real content per page, produced a PDF with
``/Count 1``). This module's own ``_real_upstream_library_bug_ids`` is widened the same deliberate,
additive way ``test_known_defects_completeness.py`` already uses: a small, hand-reviewed,
comment-documented ``_ADDITIONAL_DISCLOSABLE_IDS`` frozenset, seeded with exactly
``{"PAGE-PYTHON-011"}``, unioned into the returned id set - never a loosened filter, only an
explicit addition to what this module admits. The real new union count is 17 (not 16); the real
written entry count for page/python is now 3 (not 2).

**Widened again (G3/TC-772, 2026-11-12):** ``WORDS-PY-013`` (a previously-undisclosed defect found
and independently re-verified while authoring ``TC-770``'s words/python examples, with no
round-2/round-3 audit record at all - a project-minted id, the same additive shape as
``PAGE-PYTHON-011`` above) is a real, independently reproduced always-zero defect:
``Document.page_count`` in the real pinned ``aspose-words-foss`` 26.7.0 package is a plain
pydantic field (``light_document_model.Document.page_count``, default 0) that nothing in the
installed package's own source ever assigns; a real 400-paragraph document saved to PDF genuinely
paginates (independently confirmed via ``pypdf`` to produce 26 real pages), yet ``page_count``
reads 0 both before and after ``save()``. This module's own ``_ADDITIONAL_DISCLOSABLE_IDS`` is
widened the same deliberate, additive way, now seeded with ``{"PAGE-PYTHON-011", "WORDS-PY-013"}``.
The real new union count is 18 (not 17); the real written entry count for words/python is now 2
(not 1).

**Widened again (G3/TC-856, 2026-11-21):** ``WORDS-PY-004`` (round-2 finding, category ``"honesty"``,
ledger row RD2-278: ``DocumentBuilder`` on words/python surfaces only the internal Markdown-import
helpers while words/net has a real ``Aspose.Words.DocumentBuilder``) is a real, committed audit
finding this module's category-filtered id source never admits; it is added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way. Re-verified on 2026-11-21 by a
static ``ast.parse`` read of the real upstream source at the indexed commit ``2d2efee2``
(``aspose-words-foss`` 26.7.0, not on PyPI): no ``DocumentBuilder`` is defined anywhere. The real
union count after TC-853's retirement of ``TEX-PYTHON-001`` (17) is now 18, and the real written
entry count for words/python is now 3 (not 2).

**Widened again (G3/TC-933, 2026-12-29):** ``IMAGING-NET-014`` (project-minted id, no round-2/round-3
audit record - a finding surfaced during Step 3.5's full 32-pilot agent test and independently
re-verified by the supervisor; see ``docs/DECISION_LOG.md``'s ``## 2026-12-29 - Step 3.5, item 3``
entry): this pilot's documented install command (``dotnet add package Aspose.Imaging.Foss``) 404s on
nuget.org - no such package exists there, and the install text discloses no registry-absence caveat,
unlike sibling FOSS pilots whose libraries are also unpublished. It is added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way. The real union count (26 as of
TC-906, see the ``_ADDITIONAL_DISCLOSABLE_IDS`` and ``_EXPECTED_COUNTS`` comments below for the
running history since this docstring's last paragraph) is now 27, and the real written entry count
for imaging/net is now 6 (not 5).
"""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.indexing.known_defects import defect_is_stale, load_known_defects
from foss_mcp.indexing.publisher import publish_generation
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.report_index_freshness import (
    known_defect_lines as freshness_known_defect_lines,
)
from foss_mcp.mcp.tools.report_index_freshness import report_index_freshness
from foss_mcp.normalization.chunker import chunk_document
from foss_mcp.normalization.document_schema import Provenance, SourceKind, make_document
from tests.indexing.test_index_writers import DeterministicEmbeddingProvider

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCHEMA_PATH = REPO_ROOT / "schemas" / "product" / "known_defects.schema.json"
REGISTRY_DIR = REPO_ROOT / "config" / "known_defects"
ROUND2_ISSUES_PATH = REPO_ROOT / "docs" / "round2" / "issues.json"
ROUND3_ISSUES_PATH = REPO_ROOT / "docs" / "round3" / "issues.json"

# G3/TC-853 (RD2-258): ("tex", "python") was REMOVED from this table. tex/python was re-pinned at the upstream release 26.11.1
# (07db3203), where every source file parses and `import aspose_tex` works, so its only entry (TEX-PYTHON-001, "the library cannot be
# imported") was re-verified fixed and retired; config/known_defects/tex__python.yaml no longer exists (pinned below). The module now
# covers seven pilots and 17 entries (was eight and 18); TC-856 added WORDS-PY-004, so 18 entries.
# The eight (family, platform) pilots this card writes, and the real registry filename for each -
# confirmed against known_defects.registry_path_for's own ``<family>__<platform>.yaml`` pattern.
_PILOTS: tuple[tuple[str, str], ...] = (
    ("barcode", "python"),
    ("email", "cpp"),
    ("email", "python"),
    ("imaging", "net"),
    ("note", "python"),
    ("page", "python"),
    ("words", "python"),
)

# The real entry count actually WRITTEN per pilot (1+3+1+5+2+3+1+2 = 18): the 15 real round-2
# findings TC-647 wrote, plus TC-656's own PAGE-PYTHON-010 (page/python 1 -> 2), plus TC-767's own
# project-minted PAGE-PYTHON-011 (page/python 2 -> 3), plus TC-772's own project-minted
# WORDS-PY-013 (words/python 1 -> 2), plus (after TC-853 removed tex/python, 18 -> 17) TC-856's own
# WORDS-PY-004 (words/python 2 -> 3; 17 -> 18), plus TC-858's own EMAIL-CPP-004 (email/cpp 3 -> 4; 18 -> 19), plus
# TC-859's own PAGE-PYTHON-005 (page/python 3 -> 4) and WORDS-PY-009 (words/python 3 -> 4; 19 -> 21), plus TC-902's
# EMAIL-CPP-009 (email/cpp 4 -> 5), PAGE-PYTHON-012 and PAGE-PYTHON-013 (page/python 4 -> 6; 21 -> 24), plus
# TC-904's EMAIL-CPP-010 (email/cpp 5 -> 6; 24 -> 25), plus TC-933's own IMAGING-NET-014 (imaging/net 5 -> 6; 26 -> 27).
_EXPECTED_COUNTS: dict[tuple[str, str], int] = {
    ("barcode", "python"): 1,
    ("email", "cpp"): 6,
    ("email", "python"): 1,
    ("imaging", "net"): 6,
    ("note", "python"): 3,  # G3/TC-906: NOTE-PY-011
    ("page", "python"): 6,
    ("words", "python"): 4,
}

IMAGING_NET_COMMIT = "c5e77bdc7b4a5c19190b6dfae5ae9d420b5886fa"

# G3/TC-767 (REQ-G3-015): a small, hand-reviewed, additive allowlist of real, independently
# verified known-defects ids that this module's own round2/round3-category-filtered id source
# would otherwise never admit, because they were never recorded by either audit round at all -
# the same deliberate widening shape ``test_known_defects_completeness.py``'s own
# ``_ADDITIONAL_DISCLOSABLE_IDS`` already established for its project-minted ids. Each id here
# still traces to one real, independently reproduced defect, confirmed directly against the real
# installed package's own source, never assumed from an earlier worker's report.
#
# - ``PAGE-PYTHON-011``: found and independently re-verified by TC-767 while authoring TC-764's
#   page/python examples - ``PsDocument.to_pdf()``/``to_image()`` on an ``is_eps=True``
#   multi-page document silently merge every page's content onto a single output page with zero
#   error (a real 3-page EPS document produced a PDF with ``/Count 1``). No round-2/round-3 audit
#   record names this id; it is a project-minted disclosure, not a reclassified audit finding.
# - ``WORDS-PY-013`` (G3/TC-772): found and independently re-verified by TC-772 while authoring
#   TC-770's words/python examples - ``Document.page_count`` in the real pinned
#   ``aspose-words-foss`` 26.7.0 package is a plain pydantic field that nothing in the installed
#   package ever assigns; it stays 0 even after a real multi-page save to PDF (independently
#   confirmed, fresh, via a 400-paragraph document that genuinely renders to a real 26-page PDF
#   per ``pypdf``). No round-2/round-3 audit record names this id; it is a project-minted
#   disclosure, not a reclassified audit finding.
# - ``WORDS-PY-004`` (G3/TC-856): the round-2 finding (category ``"honesty"``, RD2-278) that
#   ``DocumentBuilder`` does not exist in the real pinned ``aspose-words-foss`` 26.7.0 package; re-verified
#   2026-11-21 by an ``ast.parse`` scan of the real upstream source at the indexed commit ``2d2efee2`` (no
#   class, function or assignment of that name; the only ``document_builder`` module holds the internal
#   ``MarkdownDocumentBuilder``/``HtmlInsertOptions``). A missing class, not a bug, so the audit never filed it
#   as ``"upstream-library-bug"``.
# - ``EMAIL-CPP-004`` (G3/TC-858): the round-2 finding (category ``"coverage-gap"``, RD2-120) that the references
#   returned by ``add_attachment``/``add_recipient``/``add_embedded_message_attachment`` point into a ``std::vector``
#   member and are invalidated by the next ``add_*`` call; re-verified 2026-11-23 by a static read of
#   ``src/msg/mapi_message.cpp`` at the indexed commit ``c844a467`` (``push_back`` then ``.back()``, no ``reserve()``
#   anywhere). A missing documentation caveat, so the audit never filed it as ``"upstream-library-bug"``.
# - ``PAGE-PYTHON-005`` (G3/TC-859): the round-2 finding (category ``"mcp-docs-quality"``, RD2-171) that
#   ``XpsGlyphs.font_uri`` accepts a font part that was never added to the package and the renderer silently falls back
#   to a default font; re-verified 2026-11-23 on the real PyPI ``aspose-page-foss`` 26.9.0 (installed into a scratch
#   directory and run: a 1-page PDF with the text in the default font ``F1`` and no error). Not a library crash, so the
#   audit never filed it as ``"upstream-library-bug"``.
# - ``WORDS-PY-009`` (G3/TC-859): the round-2 finding (category ``"coverage-gap"``, RD2-283) that
#   ``Paragraph(children=[...])`` works only through a private wrap-validator on a private ``_children`` slot; re-verified
#   2026-11-23 by a static read of ``light_document_model.py`` at the indexed commit ``2d2efee2`` (26.7.0 is not on PyPI).
#   A missing documentation caveat, so the audit never filed it as ``"upstream-library-bug"``.
# - ``EMAIL-CPP-009``, ``PAGE-PYTHON-012``, ``PAGE-PYTHON-013`` (G3/TC-902): project-minted ids with no audit record,
#   reproduced 2026-11-26 by a program: MSG output without named-property streams (rejected by extract-msg), XPS written
#   without ``[Content_Types].xml``, and ``set_xmp`` output that Ghostscript rejects.
# - ``EMAIL-CPP-010`` (G3/TC-904): project-minted id with no audit record: the library at ``c844a467`` does not compile
#   with g++ 13.3.0 or 14.2.0 (``cfb_reader.hpp``, ``-Wchanges-meaning``); reproduced 2026-11-26 by building the served
#   install recipe verbatim.
# - ``IMAGING-NET-014`` (G3/TC-933): project-minted id with no round-2/round-3 audit record: this pilot's documented
#   ``dotnet add package Aspose.Imaging.Foss`` 404s on nuget.org (confirmed directly against both the flatcontainer and
#   search endpoints on 2026-12-29), and the install text gives no registry-absence caveat, unlike sibling FOSS pilots
#   whose libraries are also unpublished; surfaced during Step 3.5's full 32-pilot agent test and independently
#   re-verified by the supervisor.
_ADDITIONAL_DISCLOSABLE_IDS: frozenset[str] = frozenset(
    {
        "PAGE-PYTHON-011",
        "WORDS-PY-013",
        "WORDS-PY-004",
        "EMAIL-CPP-004",
        "PAGE-PYTHON-005",
        "WORDS-PY-009",
        "EMAIL-CPP-009",
        "EMAIL-CPP-010",
        "PAGE-PYTHON-012",
        "PAGE-PYTHON-013",
        # G3/TC-906: single-byte text silently dropped (read in the code at 0014dbee and the 26.9.0 wheel).
        "NOTE-PY-011",
        "IMAGING-NET-014",
    }
)


def _registry_path(family: str, platform: str) -> Path:
    return REGISTRY_DIR / f"{family}__{platform}.yaml"


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _load_real_registry_document(family: str, platform: str) -> dict:
    return yaml.safe_load(_registry_path(family, platform).read_text(encoding="utf-8"))


def _real_upstream_library_bug_ids() -> set[str]:
    """The real, algorithmic answer to "which findings, from EITHER committed audit round, is
    this card about" - the union of every ``docs/round2/issues.json`` entry and every
    ``docs/round3/issues.json`` entry whose ``pilot`` is EXACTLY one of this card's eight
    ``<family>/<platform>`` pilots and whose ``category`` is ``"upstream-library-bug"``. Computed
    directly from both audits' own committed data, never a hand-copied id list, so drift in any of
    the three files (round2, round3, the registry) is caught by the tests below.

    **Bug fixed here, 2026-11-02 (TC-656 rework attempt 3):** the pre-existing round-2-only version
    of this helper matched by FAMILY PREFIX (``pilot.startswith("email/")``), which happens to also
    match ``email/net`` - a NINTH pilot this card does not cover at all (its own
    ``config/known_defects/email__net.yaml`` is TC-656's own sibling file, written separately).
    That prefix bug was latent and harmless under round2-only data (round2 never classified any
    ``email/net`` issue as ``upstream-library-bug``), but round3 reclassifies ``EML-NET-003`` into
    this category, which the old prefix match would incorrectly pull into THIS card's expected set
    and fail it for a pilot it was never responsible for. Fixed by matching the exact
    ``<family>/<platform>`` pilot string, the same pattern
    ``test_known_defects_data_cells.py``'s own ``cells_platforms`` set already uses correctly."""
    exact_pilots = {f"{family}/{platform}" for family, platform in _PILOTS}
    round2_issues = json.loads(ROUND2_ISSUES_PATH.read_text(encoding="utf-8"))
    round2_ids = {
        issue["id"]
        for issue in round2_issues
        if issue.get("category") == "upstream-library-bug" and issue.get("pilot") in exact_pilots
    }
    round3_document = json.loads(ROUND3_ISSUES_PATH.read_text(encoding="utf-8"))
    round3_ids = {
        issue["id"]
        for pilot in round3_document["pilots"]
        if pilot.get("pilot") in exact_pilots
        for issue in pilot["issues"]
        if issue.get("category") == "upstream-library-bug"
    }
    return round2_ids | round3_ids | _ADDITIONAL_DISCLOSABLE_IDS


def _all_written_defects() -> list:
    return [defect for family, platform in _PILOTS for defect in load_known_defects(family, platform)]


# --------------------------------------------------------------------------------------------
# each real, committed registry file parses as valid YAML and validates against the real schema
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("family,platform", _PILOTS)
def test_real_registry_file_parses_as_valid_yaml_and_validates_against_schema(
    family: str, platform: str
) -> None:
    document = _load_real_registry_document(family, platform)
    schema = _load_schema()
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(document))
    assert errors == [], f"{family}/{platform} registry file failed schema validation: {errors}"
    assert document["pilot"] == f"{family}_{platform}"


# --------------------------------------------------------------------------------------------
# load_known_defects returns exactly the real number of entries written per pilot
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("family,platform", _PILOTS)
def test_load_known_defects_returns_the_real_written_count_for_this_pilot(family: str, platform: str) -> None:
    defects = load_known_defects(family, platform)
    expected = _EXPECTED_COUNTS[(family, platform)]
    assert len(defects) == expected, (
        f"{family}/{platform}: expected {expected} real written entries, got {len(defects)}"
    )


def test_sixteen_entries_total_across_all_eight_pilots() -> None:
    # Name kept for the record (TC-767 added a 17th entry additively, TC-772 an 18th; renaming
    # would obscure the history of this module's own counts the way every other widening comment
    # here documents).
    # re-pinned by TC-853: 18 -> 17 (TEX-PYTHON-001 retired, see _PILOTS); by TC-856: 17 -> 18 (WORDS-PY-004);
    # by TC-858: 18 -> 19 (EMAIL-CPP-004); by TC-859: 19 -> 21 (PAGE-PYTHON-005, WORDS-PY-009);
    # by TC-902: 21 -> 24 (EMAIL-CPP-009, PAGE-PYTHON-012, PAGE-PYTHON-013); by TC-904: 24 -> 25 (EMAIL-CPP-010).
    # by TC-906: 25 -> 26 (NOTE-PY-011). by TC-933: 26 -> 27 (IMAGING-NET-014).
    assert len(_all_written_defects()) == 27


def test_tex_python_has_no_registry_file_any_more() -> None:
    """TC-853: TEX-PYTHON-001 was retired on re-verification at 07db3203; no entry may come back without a new finding."""
    assert not _registry_path("tex", "python").exists()
    assert load_known_defects("tex", "python") == []


def test_no_duplicate_ids_across_any_of_the_eight_registry_files() -> None:
    all_ids = [defect.id for defect in _all_written_defects()]
    assert len(all_ids) == len(set(all_ids)), "a defect id is repeated across these registry files"


# --------------------------------------------------------------------------------------------
# every written id is one of the real round-2 upstream-library-bug findings for these eight
# families, and every such real finding has a written entry - proven algorithmically against
# docs/round2/issues.json itself, not a hand-copied id list
# --------------------------------------------------------------------------------------------


def test_every_written_defect_id_is_a_real_upstream_library_bug_finding() -> None:
    expected_ids = _real_upstream_library_bug_ids()
    written_ids = {defect.id for defect in _all_written_defects()}
    assert written_ids <= expected_ids, (
        f"written ids not found among real upstream-library-bug findings (round2 union round3): "
        f"{written_ids - expected_ids}"
    )


def test_every_real_upstream_library_bug_finding_has_a_written_entry() -> None:
    expected_ids = _real_upstream_library_bug_ids()
    written_ids = {defect.id for defect in _all_written_defects()}
    assert expected_ids <= written_ids, (
        f"real upstream-library-bug findings (round2 union round3) with no written entry: "
        f"{expected_ids - written_ids}"
    )
    # re-pinned by TC-853: 18 -> 17 (the tex/python pilot left this module's table, see _PILOTS).
    # Both sets equal, and both have exactly 18 members (17 after TC-853, plus TC-856's own ``WORDS-PY-004``) - the
    # real union count as of G3/TC-772 (2026-11-12): 17 as of TC-767 (16 as of TC-656, plus TC-767's own
    # project-minted ``PAGE-PYTHON-011``), plus TC-772's own project-minted ``WORDS-PY-013``.
    # re-pinned by TC-858: 18 -> 19 (TC-858's own project-allowlisted ``EMAIL-CPP-004``).
    # re-pinned by TC-859: 19 -> 21 (TC-859's own project-allowlisted ``PAGE-PYTHON-005`` and ``WORDS-PY-009``).
    # re-pinned by TC-902: 21 -> 24 (``EMAIL-CPP-009``, ``PAGE-PYTHON-012``, ``PAGE-PYTHON-013``).
    # re-pinned by TC-904: 24 -> 25 (``EMAIL-CPP-010``).
    assert expected_ids == written_ids
    # re-pinned by TC-906: 25 -> 26 (``NOTE-PY-011``).
    # re-pinned by TC-933: 26 -> 27 (``IMAGING-NET-014``).
    assert len(expected_ids) == 27


def test_every_written_defect_id_is_one_of_the_sixteen_named_ids() -> None:
    """TC-902 added ``EMAIL-CPP-009``, ``PAGE-PYTHON-012`` and ``PAGE-PYTHON-013`` to the 21 ids below, TC-904
    added ``EMAIL-CPP-010``, and TC-933 added ``IMAGING-NET-014``.

    The exact 21 ids this module's own history named (the 15 original round-2 ids, plus
    TC-656's own ``PAGE-PYTHON-010``, plus TC-767's own project-minted ``PAGE-PYTHON-011``, plus
    TC-772's own project-minted ``WORDS-PY-013``, plus TC-856's own ``WORDS-PY-004``, plus TC-858's own
    ``EMAIL-CPP-004``, plus TC-859's own ``PAGE-PYTHON-005`` and ``WORDS-PY-009``; test name kept for the record rather than
    renamed, the same way every other widening in this module's sibling
    ``test_known_defects_completeness.py`` keeps its own prior counts visible in
    comments/docstrings rather than rewriting history) - a second, independent cross-check
    against a hand-written (not algorithmically derived) list, so a mistake in the algorithmic
    filter above cannot silently hide a wrong id."""
    named_ids = {
        "BARCODE-PY-006",
        "EMAIL-CPP-001",
        "EMAIL-CPP-002",
        "EMAIL-CPP-003",
        "EMAIL-CPP-004",
        "EMAIL-CPP-009",
        "EMAIL-CPP-010",
        "EMAIL-PY-006",
        "IMAGING-NET-001",
        "IMAGING-NET-002",
        "IMAGING-NET-003",
        "IMAGING-NET-004",
        "IMAGING-NET-008",
        "IMAGING-NET-014",
        "NOTE-PY-002",
        "NOTE-PY-008",
        "NOTE-PY-011",
        "PAGE-PYTHON-005",
        "PAGE-PYTHON-006",
        "PAGE-PYTHON-010",
        "PAGE-PYTHON-011",
        "PAGE-PYTHON-012",
        "PAGE-PYTHON-013",
        "WORDS-PY-004",
        "WORDS-PY-008",
        "WORDS-PY-009",
        "WORDS-PY-013",
    }
    written_ids = {defect.id for defect in _all_written_defects()}
    assert written_ids == named_ids


# --------------------------------------------------------------------------------------------
# IMAGING-NET-004 is specifically indexed_commit-scoped with the real commit sha from the issue's
# own text - never package_versions-scoped, unlike every other entry in this card
# --------------------------------------------------------------------------------------------


def test_imaging_net_004_is_indexed_commit_scoped_with_the_real_commit_sha() -> None:
    defects = {defect.id: defect for defect in load_known_defects("imaging", "net")}
    defect = defects["IMAGING-NET-004"]
    assert defect.applies_to.indexed_commit == IMAGING_NET_COMMIT
    assert defect.applies_to.package_versions is None
    assert defect.subject.kind == "commit"
    # G3/TC-906 (F09/F10): the probe type, which hangs, carries the entry too.
    assert defect.subject.refs == (IMAGING_NET_COMMIT, "Aspose.Imaging.Foss.ImageProbe")
    assert defect.status == "open"


def test_every_other_imaging_net_entry_is_package_versions_scoped_not_commit_scoped() -> None:
    """Every imaging/net entry OTHER than IMAGING-NET-004 is ``package_versions``-scoped, per this
    card's own instruction that IMAGING-NET-004 alone is the ``indexed_commit``-scoped exception."""
    for defect in load_known_defects("imaging", "net"):
        if defect.id == "IMAGING-NET-004":
            continue
        assert defect.applies_to.package_versions, f"{defect.id}: expected package_versions to be set"


# --------------------------------------------------------------------------------------------
# defect_is_stale behaves correctly for IMAGING-NET-004 if given a package-version comparison it
# does not apply to - it should not even be asked, since this defect has no package_versions
# --------------------------------------------------------------------------------------------


def test_defect_is_stale_is_never_asked_about_a_commit_only_scoped_defect_in_production() -> None:
    """``report_index_freshness.known_defect_lines`` ``continue``s past a commit-scoped defect
    (``commit_scope is not None``) before it ever reaches the ``defect_is_stale`` branch - proven
    here by giving a ``registry_served_version`` that WOULD make this defect look stale if it were
    (wrongly) treated as package-version-scoped, and confirming the disclosure line carries none of
    ``_render_stale_known_defect``'s "last verified broken on" wording when the commit matches."""
    defects = load_known_defects("imaging", "net")
    defect = next(d for d in defects if d.id == "IMAGING-NET-004")
    assert defect.applies_to.package_versions is None

    lines = freshness_known_defect_lines([defect], IMAGING_NET_COMMIT, (9999, 0, 0))
    assert len(lines) == 1
    assert "last verified broken on" not in lines[0]
    assert "not re-verified on" not in lines[0]


def test_defect_is_stale_would_raise_nothing_useful_if_misapplied_but_is_structurally_unreachable() -> None:
    """Calling ``defect_is_stale`` directly on IMAGING-NET-004 is possible (the function itself has
    no commit-vs-package guard - that guard lives in the CALLER, ``known_defect_lines``), which is
    exactly why the production wiring must never ask: this defect's own
    ``evidence.verified_on.version`` is the commit sha, not a real package version, so any answer
    ``defect_is_stale`` gives for it is meaningless. This test documents that boundary rather than
    asserting a specific nonsensical return value."""
    defects = load_known_defects("imaging", "net")
    defect = next(d for d in defects if d.id == "IMAGING-NET-004")
    # defect_is_stale parses a leading digit run out of evidence.verified_on.version; it does not
    # raise, but the comparison is meaningless for a commit-scoped defect - which is exactly why
    # the production caller never performs it (proven above).
    result = defect_is_stale(defect, (999,))
    assert isinstance(result, bool)


# --------------------------------------------------------------------------------------------
# real end-to-end: the real, committed imaging/net registry (never monkeypatched) surfaces
# IMAGING-NET-004 through a real report_index_freshness call only when the indexed commit matches
# --------------------------------------------------------------------------------------------


def _symbol_chunk_text(fqn: str, commit: str) -> str:
    return (
        "\n".join(
            [
                f"## {fqn}",
                "",
                f"FQN: {fqn}",
                "Kind: class_declaration",
                "",
                f"Source-Commit: {commit}",
            ]
        )
        + "\n"
    )


def _publish_imaging_net(root: Path, commit: str) -> GenerationManifestStore:
    """Publish one real ``imaging/net`` generation whose single symbol chunk records *commit* as
    its ``Source-Commit:`` - the exact mechanism ``test_freshness_provenance._publish`` already
    established, rebuilt here for the real ``imaging/net`` scope key (``_publish`` itself is
    hardcoded to ``pdf::net::self_extracted`` and cannot be reused across families)."""
    store = GenerationManifestStore(root)
    text = _symbol_chunk_text("Aspose.Imaging.Foss.ImageProbe", commit)
    doc = make_document(
        source_kind=SourceKind.SELF_EXTRACTED,
        content_type="api_surface",
        provenance=Provenance(repository="aspose-imaging-foss/Aspose.Imaging-FOSS-for-.NET", commit=commit),
        evidence_refs=(),
        title="imaging/net synthetic",
        body=f"## section 0\n\n{text}",
    )
    chunks = chunk_document(doc)
    lease = store.acquire_lease("imaging::net::self_extracted", "worker-1", "pending")
    publish_generation(
        store,
        family="imaging",
        platform="net",
        source_kind="self_extracted",
        expected_active=None,
        chunks=chunks,
        embedding_provider=DeterministicEmbeddingProvider(),
        lease=lease,
    )
    return store


def test_imaging_net_004_surfaces_through_report_index_freshness_when_commit_matches(
    tmp_path: Path,
) -> None:
    """A real ``report_index_freshness`` call for the real ``imaging/net`` scope, reading the REAL
    committed ``config/known_defects/imaging__net.yaml`` this card wrote (nothing monkeypatched),
    surfaces IMAGING-NET-004 when the generation's own indexed commit equals the defect's
    ``applies_to.indexed_commit``."""
    store = _publish_imaging_net(tmp_path / "gen", IMAGING_NET_COMMIT)
    scope = Scope(family="imaging", platform="net")

    report = report_index_freshness(store, scope, "self_extracted", IMAGING_NET_COMMIT)

    assert report.indexed_source_commit == IMAGING_NET_COMMIT
    assert any("hang" in line.lower() or "memory" in line.lower() for line in report.known_defects), (
        report.known_defects
    )
    # IMAGING-NET-004's own summary text (never its bare id, which _render_known_defect never
    # emits) must be among the surfaced lines since the indexed commit matches exactly.
    assert any("5131c44a" in line for line in report.known_defects), report.known_defects


def test_imaging_net_004_does_not_surface_through_report_index_freshness_when_commit_differs(
    tmp_path: Path,
) -> None:
    """The same real registry, the same real tool, but a DIFFERENT indexed commit: IMAGING-NET-004
    must not surface, proving the commit-scoping is a real equality check, not a tautology."""
    other_commit = "d947d11cc6b282443231c2025ee43bf974a335dd"
    store = _publish_imaging_net(tmp_path / "gen", other_commit)
    scope = Scope(family="imaging", platform="net")

    report = report_index_freshness(store, scope, "self_extracted", other_commit)

    assert report.indexed_source_commit == other_commit
    assert not any("5131c44a" in line for line in report.known_defects), report.known_defects


# --------------------------------------------------------------------------------------------
# G3/TC-858 (REQ-G3-015): EMAIL-CPP-004, added for round-2 row RD2-120 (also disclosed in get_product_reference's
# limitations by config/products/email/cpp.yaml's known_hazards entry)
# --------------------------------------------------------------------------------------------


def test_email_cpp_004_is_a_real_open_method_entry_scoped_to_the_indexed_commit() -> None:
    (defect,) = [d for d in load_known_defects("email", "cpp") if d.id == "EMAIL-CPP-004"]
    assert defect.status == "open"
    assert defect.subject.kind == "method"
    assert defect.subject.refs == ("aspose::email::foss::msg::mapi_message",)
    assert defect.applies_to.package_versions == ("c844a467cf7f2503819b655f4d6ceaef91056c40",)
    assert defect.evidence.verified_on.date == "2026-11-23"
    assert len(defect.summary) <= 240
    text = " ".join((defect.summary, defect.user_action)).lower()
    for phrase in (
        "add_attachment",
        "add_recipient",
        "add_embedded_message_attachment",
        "std::vector",
        "dangling",
    ):
        assert phrase in text, phrase
    assert "attachments()" in defect.user_action and "recipients()" in defect.user_action
    # A static source read, said plainly: the entry never claims it ran upstream code.
    assert "statically" in defect.evidence.repro


# --------------------------------------------------------------------------------------------
# G3/TC-859 (REQ-G3-015): PAGE-PYTHON-005 and WORDS-PY-009, the two entries this card added for round-2 rows RD2-171 and
# RD2-283 (each also disclosed in get_product_reference's limitations by a config/products known_hazards entry)
# --------------------------------------------------------------------------------------------

_TC859_ENTRIES = {
    ("page", "python"): (
        "PAGE-PYTHON-005",
        "aspose.page.xps.editing.XpsGlyphs",
        "26.9.0",
        ("font_uri", "never added", "fallback font", "raises nothing"),
        "ran it",
    ),
    ("words", "python"): (
        "WORDS-PY-009",
        "aspose.words_foss.light_document_model.Paragraph",
        "26.7.0",
        ("children", "private", "wrap-validator", "unsupported"),
        "statically",
    ),
}


@pytest.mark.parametrize(("family", "platform"), sorted(_TC859_ENTRIES))
def test_tc859_entry_is_a_real_open_method_entry_that_states_its_trigger(family: str, platform: str) -> None:
    defect_id, ref, version, phrases, how = _TC859_ENTRIES[(family, platform)]
    (defect,) = [d for d in load_known_defects(family, platform) if d.id == defect_id]
    assert defect.status == "open"
    assert defect.subject.kind == "method"
    assert defect.subject.refs == (ref,)
    assert defect.applies_to.package_versions == (version,)
    assert defect.evidence.verified_on.version == version
    assert defect.evidence.verified_on.date == "2026-11-23"
    assert len(defect.summary) <= 240
    assert defect.user_action.strip()
    text = " ".join((defect.summary, defect.user_action)).lower()
    for phrase in phrases:
        assert phrase in text, (defect_id, phrase)
    # The evidence says how the upstream package was re-verified: a run on the real PyPI wheel, or a static read.
    assert how in defect.evidence.repro


@pytest.mark.parametrize(("family", "platform"), sorted(_TC859_ENTRIES))
def test_tc859_entry_ref_resolves_to_a_real_indexed_fqn_in_the_real_corpus(
    family: str, platform: str, tmp_path_factory: pytest.TempPathFactory
) -> None:
    from foss_mcp.mcp.tools.get_symbol import extract_fqn
    from tests.conformance.corpus import load_demo_manifests_corpus

    corpus = load_demo_manifests_corpus(tmp_path_factory.mktemp(f"tc859-{family}-{platform}"))
    pilot = corpus.pilots[f"{family}__{platform}"]
    real_fqns = {fqn for chunk in pilot.symbol_chunks() if (fqn := extract_fqn(chunk["text"])) is not None}
    assert _TC859_ENTRIES[(family, platform)][1] in real_fqns
