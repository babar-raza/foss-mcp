"""KD10 (G3/TC-649, workstream J, REQ-G3-015): the disclosure program's completeness lock.

TC-644/645/646/647 (KD6-KD9) together wrote real, schema-conforming ``known_defects`` entries for
every ``category: "upstream-library-bug"`` issue in ``docs/round2/issues.json`` - one entry per
issue id, across eight pilot registry files (14 3d-family + 12 cells-family + 6 pdf/slides-family +
15 remaining-family = 47 real findings as of 2026-11-01, split across 23 real
``config/known_defects/*.yaml`` files, since several of those files record zero entries for a pilot
with no recorded upstream-library-bug finding).

This module writes the permanent completeness lock those four cards' own tests never asserted as a
cross-cutting whole: that the real-world data sources - originally just the round-2 audit's own
``docs/round2/issues.json``, widened here (TC-656 rework, 2026-11-02) to the UNION of
``docs/round2/issues.json`` and ``docs/round3/issues.json`` - and this project's own
``config/known_defects/`` registry agree EXACTLY, with no drift possible in either direction,
regardless of which family a future id lands in, and regardless of which committed audit round
first recorded it. Every assertion here is derived algorithmically from the real, committed data at
test-collection or test-run time; nothing here is a hand-copied id list that could silently fall out
of sync with either file.

Why a union, not a replacement: ``docs/round3/issues.json`` re-ran the identical audit protocol
against a later build and reconciled every round-2 finding (FIXED / STILL BROKEN / CHANGED) before
hunting for anything new, so most of its ``upstream-library-bug`` ids are the SAME ids round-2 named
(carried over verbatim). A handful are genuinely new in round3 (``round2_status: null`` in
``docs/round3/issues.json``), including this card's own ``CELLS-TYPESCRIPT-013``. A few ids also
move OUT of the category between rounds in either direction (``CELLS-RUST-011`` was
``upstream-library-bug`` in round2 and is ``coverage-gap``/FIXED in round3; ``EML-NET-003`` and
``PDF-NET-003`` were a different category in round2 and are ``upstream-library-bug`` in round3) -
this lock's real intent (every id ever confirmed as a real upstream-library-bug finding, by EITHER
committed round, has exactly one entry; no orphans) means a later round reclassifying a finding away
from this category does not retroactively erase an earlier round's own real, committed record of it,
so the union is the honest union of both rounds' own id sets, not round3's reconciled view alone.

**Rework history, for the record:** TC-656 attempt 2 widened this module's id source to the
round2-union-round3 set (53 ids, not the 47 a round-2-only view gives - computed directly via
``len(_real_upstream_library_bug_ids())``, never hardcoded) and found, by mechanically applying
that widening rather than cherry-picking it, that the real registry at the time had a written
entry for only ONE of round3's 6 genuinely-new ids (``CELLS-TYPESCRIPT-013``); the other 5 -
``3D-JAVA-014`` (3d/java), ``CELLS-GO-012`` (cells/go), ``EML-NET-003`` (email/net),
``PAGE-PYTHON-010`` (page/python), and ``PDF-NET-003`` (pdf/net) - had no registry entry anywhere,
and their registry files were outside that attempt's ``write_paths``. That attempt reported the
gap rather than working around it (AGENTS.md worker rule 5), leaving this module's two equality
assertions (``test_registry_ids_exactly_equal_the_real_upstream_library_bug_issue_ids`` and
``test_registry_entry_count_equals_upstream_library_bug_issue_count``) failing, correctly - the
completeness lock doing exactly its designed job, not a defect in the widening. Attempt 3 added all
5 missing registry files/entries to this card's ``write_paths`` and disclosed them for real; both
assertions now pass with zero remaining gaps, and neither assertion was ever weakened across either
attempt.

Deviation from this card's own text, noted for the record: TC-649's own ``inputs`` instruct a
sanity test asserting "the real count of files found is 8" for the glob in point 1. That figure is
TC-647's own per-card file count (the eight files TC-647 itself wrote), not the real total file
count under ``config/known_defects/`` once TC-644/645/646/647 are all present - which was 23 as of
2026-11-01 (4 3d + 6 cells + 2 pdf + 3 slides + 8 remaining), and is 25 as of TC-656 attempt 3 (plus
the brand-new ``email__net.yaml`` and ``pdf__net.yaml``). This module's own file-count sanity test
therefore asserts the real current total, 25, with the same "not a floor on the future" caveat the
card's own text uses for the (evidently miscopied) "8".

**Widened again (TC-706, 2026-11-06):** ``3D-JAVA-001`` (round-2, ``docs/round2/issues.json``,
severity P0, category ``"coverage-gap"`` - NOT ``"upstream-library-bug"``) is a real, cited,
committed audit finding this module's own category-filtered id source would otherwise never admit.
TC-706 independently re-verified the finding against the real, currently-pinned
``org.aspose:aspose-3d-foss:26.5.0`` Maven Central artifact (confirmed current directly via its own
real ``maven-metadata.xml``, not assumed from round-2's pin) and found 39 - not round-2's claimed
37, a transcription discrepancy in round-2's own ``repro`` field, corrected here - rendering-engine
type names that resolve via ``get_symbol``/``search_symbols`` as confident real classes with zero
caveat, yet are genuinely absent from the real published jar. This module's own
``_real_upstream_library_bug_ids`` is widened the same deliberate, additive way TC-656 widened it
from round2-only to round2-union-round3: a small, hand-reviewed, comment-documented
``_ADDITIONAL_DISCLOSABLE_IDS`` frozenset, seeded with exactly ``{"3D-JAVA-001"}``, unioned into
the returned id set - never a loosened filter, only an explicit addition to what the lock admits.
Every id in that set still traces to one real, cited, committed audit record. The real new union
count is 54 (not 53): both equality assertions (``test_registry_ids_exactly_equal_the_real_upstream_
library_bug_issue_ids`` and ``test_registry_entry_count_equals_upstream_library_bug_issue_count``)
still hold exactly, just against this slightly wider set; the real registry file count is unchanged
at 25 (this entry lands in the already-existing ``3d__java.yaml``, not a new file).

**Widened again (TC-707, 2026-11-06):** ``3D-NET-001`` (round-2, ``docs/round2/issues.json``,
severity P0, category ``"reference-section"`` - NOT ``"upstream-library-bug"``, the same category
gap TC-706 hit for ``3D-JAVA-001``) is a real, cited, committed audit finding this module's own
category-filtered id source would otherwise never admit. TC-707 independently re-ran round-2's own
repro against the real, currently-pinned ``Aspose.3D.FOSS 26.1.0`` NuGet package (confirmed still
the real pin via ``config/products/3d/net.yaml``/``config/known_defects/3d__net.yaml``'s own 4
pre-existing entries, not assumed from round-2's own text) via a throwaway dotnet 8 console app,
run twice for determinism, and confirmed ``Scene.Save()`` genuinely throws
``System.NotImplementedException`` for RVM (``RvmText``/``RvmBinary``), AMF, and HTML5/
``Aspose3DWeb``, and that reflection finds no public ``FileFormat.Universal``/``U3D`` field at all -
exactly round-2's own ``actual`` field, reused here verbatim as this entry's evidence. Round-2's own
finding TITLE also names PLY as falsely claimed working, but its own ``suggested_fix`` field says
the real dispatcher table supports ``ply`` - TC-707's own re-verification resolves that internal
inconsistency in favor of ``suggested_fix``: ``Scene.Save("x.ply")`` (the real, documented API path)
succeeds and writes a real file with no exception on this same real package; only the separate,
non-dispatched ``FileFormat.PLY`` enum value throws ``NotImplementedException``, matching this
project's own existing ``config/products/3d/net.yaml`` "Scope and Limitations" text already
correctly disclosing that PLY gotcha. PLY is therefore deliberately NOT part of this entry. This
module's own ``_ADDITIONAL_DISCLOSABLE_IDS`` is widened the same deliberate, additive way, now
seeded with ``{"3D-JAVA-001", "3D-NET-001"}``; every id in that set still traces to one real, cited,
committed audit record, independently re-verified against the real currently-published package.
The real new union count is 55 (not 54): both equality assertions above still hold exactly, just
against this slightly wider set; the real registry file count is unchanged at 25 (this entry lands
in the already-existing ``3d__net.yaml``, not a new file).

**Widened again (TC-711, 2026-11-07):** ``WORDS-NET-001`` (round-2, ``docs/round2/issues.json``,
severity P1, category ``"coverage-gap"`` - the same category gap ``3D-JAVA-001``/TC-706 hit, NOT
``"upstream-library-bug"``) is a real, cited, committed audit finding this module's own
category-filtered id source would otherwise never admit. TC-711 independently re-ran round-2's own
repro against the real, currently-pinned ``Aspose.Words.FOSS 26.3.0`` NuGet package: .NET reflection
over ``Aspose.Words.Node`` in the real net8.0 DLL found exactly 2 ``GetAncestor`` overloads
(``GetAncestor(Type)``, ``GetAncestor(NodeType)``) and zero methods named ``GetAncestorOf`` anywhere
in the whole assembly, and a raw byte-string search of the real net462, net8.0, and netstandard2.0
``Aspose.Words.FOSS.dll`` files each found zero occurrences of the literal ``GetAncestorOf`` -
confirming round-2's own finding exactly. All 42 owning-type FQNs round-2's own finding names (the
real ``Node`` base type plus 41 real subclasses) were independently re-derived from the real,
committed ``tests/fixtures/words_net/api_surface.json`` fixture and cross-checked against the real
indexed ``infra/demo-manifests/words__net__self_extracted`` manifest (the exact mechanism this
module's own ``test_every_method_or_class_kind_ref_matches_a_real_indexed_fqn`` below already
checks every ``subject.refs`` entry against); all 42 match exactly, with no correction needed. This
module's own ``_ADDITIONAL_DISCLOSABLE_IDS`` is widened the same deliberate, additive way, now
seeded with ``{"3D-JAVA-001", "3D-NET-001", "WORDS-NET-001"}``; every id in that set still traces to
one real, cited, committed audit record, independently re-verified against the real currently-
published package. The real new union count is 56 (not 55): both equality assertions above still
hold exactly, just against this slightly wider set; the real registry file count is now 26 (not
25): this entry lands in a brand-new ``words__net.yaml`` file, this pilot's first known-defects
entry.

**Widened again (TC-728, 2026-11-09):** ``SLIDES-JAVA-010`` (round-3, ``docs/round3/issues.json``,
severity P1, category ``"mcp-content-missing"``, ``round3_verdict: "NEW"``, same category gap
``3D-JAVA-001``/``3D-NET-001``/``WORDS-NET-001`` already hit) is a real, cited, committed audit
finding this module's own category-filtered id source would otherwise never admit. Unlike those
three prior widenings, the underlying upstream facts were NOT re-derived by TC-728 - both P0s this
finding names (``Presentation.save()`` ignoring ``SaveFormat`` and never throwing;
``ISlideCollection.addEmptySlide()``/``insertEmptySlide()``/``addClone()`` each producing an
orphaned, unregistered slide part) were already independently verified by TC-650 (2026-10-29)
against the real published ``org.aspose:aspose-slides-foss`` 26.7.0 jar and already disclosed via
``config/products/slides/java.yaml``'s own ``known_hazards`` prose, which this card reused verbatim
- the real gap TC-728 closed is that ``known_hazards`` prose only ever surfaces inside
``get_product_reference``'s limitations section, never per-symbol via ``get_symbol``/
``search_symbols``/``find_examples``. TC-728 confirmed the real indexed FQNs directly
(``org.aspose.slides.foss.Presentation``, ``org.aspose.slides.foss.export.SaveFormat``,
``org.aspose.slides.foss.ISlideCollection``, each present in the real, committed
``infra/demo-manifests/slides__java__self_extracted`` generation) and split the one round-3 finding
id into TWO registry ids, ``SLIDES-JAVA-010`` and ``SLIDES-JAVA-010B``, because the two P0s are
genuinely distinct causal chains sharing only the same pilot and the same round-3 finding id -
``config/known_defects/pdf__java.yaml``'s own ``PDF-JAVA-001``/``PDF-JAVA-002`` is the precedent for
two separate ids on one pilot. ``SLIDES-JAVA-010B`` is a project-minted id, not a second real
audit-cited finding id (round-3's own ``issues.json`` names only ``SLIDES-JAVA-010`` for both facts
combined). This module's own ``_ADDITIONAL_DISCLOSABLE_IDS`` is widened the same deliberate,
additive way, now seeded with ``{"3D-JAVA-001", "3D-NET-001", "WORDS-NET-001", "SLIDES-JAVA-010",
"SLIDES-JAVA-010B"}``; every id in that set still traces to one real, cited, committed audit record.
The real new union count is 58 (not 56): both equality assertions above still hold exactly, just
against this slightly wider set; the real registry file count is now 27 (not 26): these two entries
land in a brand-new ``slides__java.yaml`` file, this pilot's first known-defects entry.

**Widened again (G3/TC-758, 2026-11-11, for the record):** ``3D-TYPESCRIPT-STL-001`` and
``3D-TYPESCRIPT-FBX-001`` (project-minted ids, no round-2/round-3 audit record) were added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way; see that frozenset's own
in-code comment for the full detail. The real new union count became 60 (not 58); the real
registry file count was unchanged at 27 (both entries land in the already-existing
``3d__typescript.yaml``).

**Widened again (G3/TC-767, 2026-11-12):** ``PAGE-PYTHON-011`` (project-minted id, no
round-2/round-3 audit record - a previously undisclosed defect found while authoring TC-764's
page/python examples) is added to ``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive
way; see that frozenset's own in-code comment for the full detail of the independent
re-reproduction against the real, currently-pinned ``aspose-page-foss`` 26.9.0 package. The real
new union count is 61 (not 60): both equality assertions above still hold exactly, just against
this slightly wider set; the real registry file count is unchanged at 27 (this entry lands in the
already-existing ``page__python.yaml``, which already carried ``PAGE-PYTHON-006`` and
``PAGE-PYTHON-010``).

**Widened again (G3/TC-771, 2026-11-12):** ``3D-PYTHON-013`` (project-minted id, no
round-2/round-3 audit record - a previously undisclosed defect found while authoring TC-768's
3d/python examples) is added to ``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive
way; see that frozenset's own in-code comment for the full detail of the independent
re-reproduction, fresh, against the real, currently-pinned ``aspose-3d-foss`` 26.1.0 package. The
real new union count is 62 (not 61): both equality assertions above still hold exactly, just
against this slightly wider set; the real registry file count is unchanged at 27 (this entry
lands in the already-existing ``3d__python.yaml``, which already carried ``3D-PYTHON-001/002/006/
008/010``).

**Widened again (G3/TC-772, 2026-11-12):** ``WORDS-PY-013`` (project-minted id, no round-2/round-3
audit record - a previously undisclosed defect found while authoring TC-770's words/python
examples) is added to ``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way; see that
frozenset's own in-code comment for the full detail of the independent re-reproduction, fresh,
against the real, currently-pinned ``aspose-words-foss`` 26.7.0 package. The real new union count
is 63 (not 62): both equality assertions above still hold exactly, just against this slightly
wider set; the real registry file count is unchanged at 27 (this entry lands in the
already-existing ``words__python.yaml``, which already carried ``WORDS-PY-008``).

**Widened again (G3/TC-796, 2026-11-14):** ``CELLS-TYPESCRIPT-006`` (round-2/round-3, category
``"mcp-content-missing"``) and ``CELLS-TYPESCRIPT-009`` (round-2/round-3, category
``"mcp-error-handling"``) are real, cited, committed audit findings this module's own
category-filtered id source would otherwise never admit; both are added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way (see that frozenset's own in-code
comment for the independent re-verification against the real indexed ``excel-cells`` 1.0.0 source
at ``fc186507``). The real new union count is 65 (not 63): both equality assertions above still
hold exactly, just against this slightly wider set; the real registry file count is unchanged at
27 (both entries land in the already-existing ``cells__typescript.yaml``).

**Widened again (G3/TC-815, 2026-11-14):** ``3D-PYTHON-009`` (round-2/round-3, category
``"mcp-docs-quality"`` in round-2 / ``"coverage-gap"`` in round-3; ledger row RD2-034) and
``WORDS-NET-005`` (round-2/round-3, category ``"coverage-gap"``; ledger row RD2-269) are real,
cited, committed audit findings this module's own category-filtered id source would otherwise never
admit; both are added to ``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way. Both were
re-verified on 2026-11-14 against the real upstream source and the real published package (the
``aspose-3d-foss`` 26.1.0 wheel, and the ``Aspose.Words.FOSS`` 26.3.0 NuGet package's three
per-framework assemblies). The real new union count is 67 (not 65): both equality assertions above
still hold exactly, just against this slightly wider set; the real registry file count is unchanged
at 27 (the entries land in the already-existing ``3d__python.yaml`` and ``words__net.yaml``).

**Widened again (G3/TC-828, 2026-11-14):** ``PDF-NET-009`` (round-3, category
``"mcp-content-missing"``, ``round3_verdict: "NEW"``: "known_defects schema present but empty in
every check, including the clearest candidate (OcspSettings)") is a real, cited, committed audit
finding this module's own category-filtered id source would otherwise never admit; it is added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way. Re-verified on 2026-11-14 against
the real upstream source (``b7172877``, and tags ``v26.10.0``/``v26.11.0``) and the real published
``Aspose.PDF.FOSS`` 26.9.0/26.10.0/26.11.0 NuGet packages. The real new union count is 68 (not 67):
both equality assertions above still hold exactly, just against this slightly wider set; the real
registry file count is unchanged at 27 (the entry lands in the already-existing ``pdf__net.yaml``).

**Widened again (G3/TC-856, 2026-11-21):** ``WORDS-PY-004`` (round-2, category ``"honesty"``; ledger row
RD2-278: ``DocumentBuilder`` on words/python surfaces only the internal Markdown-import helpers
``MarkdownDocumentBuilder`` / ``HtmlInsertOptions`` while the sibling words/net pilot has a real
``Aspose.Words.DocumentBuilder``) is a real, cited, committed audit finding this module's own
category-filtered id source would otherwise never admit; it is added to ``_ADDITIONAL_DISCLOSABLE_IDS`` the
same deliberate, additive way. Re-verified on 2026-11-21 by reading the real upstream source at the indexed
commit ``2d2efee2`` (``aspose-words-foss`` 26.7.0, which is not on PyPI: ``pip download`` finds no
distribution): no class, function or assignment named ``DocumentBuilder`` exists anywhere under ``aspose/``.
The real new union count is 68 after ``TC-853``'s retirement of ``TEX-PYTHON-001`` took it to 67: both
equality assertions above still hold exactly, just against this slightly wider set; the real registry file
count is unchanged at 26 (the entry lands in the already-existing ``words__python.yaml``).

**Widened again (G3/TC-857, 2026-11-23):** ``3D-JAVA-007`` (round-2, category ``"mcp-content-wrong"``; ledger row
RD2-007) and ``CELLS-CPP-004`` (round-2, category ``"mcp-content-missing"``; ledger row RD2-055) are real, cited,
committed audit findings this module's own category-filtered id source would otherwise never admit; both are added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way (see that frozenset's own in-code comment for the
re-verification against the real pinned package and commit). The real new union count is 70 (not 68): both equality
assertions above still hold exactly, just against this slightly wider set; the real registry file count is now 27
(not 26): ``CELLS-CPP-004`` lands in a brand-new ``cells__cpp.yaml`` file, this pilot's first known-defects entry
(``3D-JAVA-007`` lands in the already-existing ``3d__java.yaml``).

**Widened again (G3/TC-858, 2026-11-23):** ``CELLS-PY-004`` (round-2 category ``"mcp-content-missing"``; ledger row
RD2-086), ``CELLS-RUST-006`` (``"mcp-docs-quality"``; RD2-099) and ``EMAIL-CPP-004`` (``"coverage-gap"``; RD2-120)
are real, cited, committed audit findings this module's own category-filtered id source would otherwise never admit;
all three are added to ``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way (see that frozenset's own
in-code comment for the re-verification against the real pinned package and commits). The real new union count is
73 (not 70): both equality assertions above still hold exactly, just against this slightly wider set; the real
registry file count is unchanged at 27 (all three land in already-existing files: ``cells__python.yaml``,
``cells__rust.yaml``, ``email__cpp.yaml``).

**Widened again (G3/TC-859, 2026-11-23):** ``PAGE-PYTHON-005`` (round-2 category ``"mcp-docs-quality"``; ledger row
RD2-171), ``SLIDES-CPP-003`` (``"mcp-docs-quality"``; RD2-229), ``WORDS-PY-009`` (``"coverage-gap"``; RD2-283),
``SLIDES-NET-007`` (``"coverage-gap"``; RD2-250) and ``SLIDES-PY-005`` (``"mcp-docs-quality"``; RD2-256) are real, cited,
committed audit findings this module's own category-filtered id source would otherwise never admit; all five are added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way (see that frozenset's own in-code comment for the
re-verification against the real pinned packages and commits). The real new union count is 78 (not 73): both equality
assertions above still hold exactly, just against this slightly wider set; the real registry file count is unchanged at
27 (all five land in already-existing files: ``page__python.yaml``, ``slides__cpp.yaml``, ``words__python.yaml``,
``slides__net.yaml``, ``slides__python.yaml``).

**Widened again (G3/TC-884, 2026-11-26):** eleven disclosures of limits of the indexed snapshot or of the upstream
library, none categorized ``"upstream-library-bug"``: the round-2 findings ``PDF-PYTHON-001`` (RD2-210),
``CELLS-GO-002`` (RD2-062), ``CELLS-PY-002`` (RD2-084), ``CELLS-PY-009`` (RD2-091), ``3D-NET-007`` (RD2-017) and
``PDF-NET-005`` (RD2-206), and the project-minted ``3D-NET-016``, ``3D-NET-017``, ``CELLS-GO-014``, ``CELLS-NET-010``
and ``PDF-JAVA-009`` (see that frozenset's own in-code comment for the verification of each). The real new union count
is 89 (not 78): both equality assertions above still hold exactly, just against this slightly wider set; the real
registry file count is now 28 (not 27): ``PDF-PYTHON-001`` lands in a brand-new ``pdf__python.yaml`` file, this
pilot's first known-defects entry.

**Widened again (G3/TC-889, 2026-11-26):** nine project-minted ids with no audit-round record, for library defects the
example adoption workers saw (TC-877, TC-878) and for the load-then-save damage found while verifying them, each
reproduced before it was recorded: ``CELLS-TYPESCRIPT-015`` to ``CELLS-TYPESCRIPT-019``, ``SLIDES-JAVA-012`` and
``3D-JAVA-015`` to ``3D-JAVA-017`` (see ``_ADDITIONAL_DISCLOSABLE_IDS``'s own comment). The real new union count is 98
(not 89): both equality assertions above still hold exactly, just against this slightly wider set; the real registry file
count is unchanged at 28 (all nine land in already-existing files: ``cells__typescript.yaml``, ``slides__java.yaml``,
``3d__java.yaml``).

**Widened again (G3/TC-933, 2026-12-29):** ``IMAGING-NET-014`` and ``WORDS-NET-013`` (project-minted ids, no
round-2/round-3 audit record - two findings surfaced during Step 3.5's full 32-pilot agent test and independently
re-verified by the supervisor; see ``docs/DECISION_LOG.md``'s ``## 2026-12-29 - Step 3.5, item 3`` entry) are added to
``_ADDITIONAL_DISCLOSABLE_IDS`` the same deliberate, additive way; see that frozenset's own in-code comment for the
full detail. The real new union count is 148 (not 146, the count as of TC-929); the real registry file
count is unchanged at 30 (both entries land in the already-existing ``imaging__net.yaml`` and ``words__net.yaml``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from foss_mcp.mcp.tools.get_symbol import extract_fqn
from tests.conformance.corpus import ConformanceCorpus, load_demo_manifests_corpus

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCHEMA_PATH = REPO_ROOT / "schemas" / "product" / "known_defects.schema.json"
REGISTRY_DIR = REPO_ROOT / "config" / "known_defects"
ROUND2_ISSUES_PATH = REPO_ROOT / "docs" / "round2" / "issues.json"
ROUND3_ISSUES_PATH = REPO_ROOT / "docs" / "round3" / "issues.json"


def _registry_files() -> list[Path]:
    """Every real, committed known-defects registry file, found by glob - never a hardcoded
    filename list, so a future 9th (or 24th) family file is picked up automatically."""
    return sorted(REGISTRY_DIR.glob("*.yaml"))


def _load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _load_registry_document(path: Path) -> dict[str, Any]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict), f"{path.name}: top-level YAML document must be a mapping"
    return document


def _all_registry_entries() -> list[tuple[Path, dict[str, Any]]]:
    """Every ``(file path, raw defect mapping)`` pair across every real registry file."""
    entries: list[tuple[Path, dict[str, Any]]] = []
    for path in _registry_files():
        document = _load_registry_document(path)
        for defect in document.get("defects", []):
            entries.append((path, defect))
    return entries


def _all_registry_ids() -> list[str]:
    return [defect["id"] for _path, defect in _all_registry_entries()]


def _real_round2_issues() -> list[dict[str, Any]]:
    issues = json.loads(ROUND2_ISSUES_PATH.read_text(encoding="utf-8"))
    assert isinstance(issues, list), "docs/round2/issues.json must be a top-level JSON array"
    return issues


def _real_round3_issues() -> list[dict[str, Any]]:
    """Every real issue recorded in ``docs/round3/issues.json`` - a DIFFERENT real shape from
    round2's flat list: a dict with a ``"pilots"`` key, each pilot object holding its own
    ``"issues"`` list. Confirmed directly against the real, committed file (not assumed) before
    writing this helper."""
    document = json.loads(ROUND3_ISSUES_PATH.read_text(encoding="utf-8"))
    assert isinstance(document, dict) and "pilots" in document, (
        "docs/round3/issues.json must be a top-level JSON object with a 'pilots' key"
    )
    issues: list[dict[str, Any]] = []
    for pilot in document["pilots"]:
        assert isinstance(pilot, dict) and "issues" in pilot, (
            f"docs/round3/issues.json: pilot entry missing 'issues': {pilot!r}"
        )
        issues.extend(pilot["issues"])
    return issues


# TC-706 (G3, workstream J, REQ-G3-015): an explicit, hand-reviewed, additive allowlist of real,
# cited, committed audit findings that this module's own category-filtered id source would
# otherwise never admit, because their recorded ``category`` is not ``"upstream-library-bug"`` -
# the same deliberate widening shape this module's own TC-656 rework already used to go from
# round2-only to round2-union-round3. Each id here still traces to one real, cited, committed
# audit record; this is never a loosened filter, only an explicit addition to what the lock
# admits.
#
# - ``3D-JAVA-001`` (round-2, ``docs/round2/issues.json``, severity P0, category
#   ``"coverage-gap"``): 39 phantom rendering-engine type names (independently re-verified by
#   TC-706 against the real, currently-pinned ``org.aspose:aspose-3d-foss:26.5.0`` jar) resolve
#   via ``get_symbol``/``search_symbols`` as confident real classes with zero caveat - a genuine
#   index-truth/disclosure gap, just not categorized ``"upstream-library-bug"`` in the original
#   audit.
# - ``3D-NET-001`` (round-2, ``docs/round2/issues.json``, severity P0, category
#   ``"reference-section"``): the "formats" reference text claims RVM, AMF, HTML5/Aspose 3D Web
#   viewer, and Universal/U3D export all work; independently re-verified by TC-707 against the
#   real, currently-pinned ``Aspose.3D.FOSS 26.1.0`` NuGet package that ``Scene.Save()`` throws
#   ``NotImplementedException`` for every one of them and that ``FileFormat`` has no public
#   ``Universal``/``U3D`` field at all - a genuine reference-text/disclosure gap, just not
#   categorized ``"upstream-library-bug"`` in the original audit. PLY, which round-2's own TITLE
#   (but not its ``suggested_fix``/``actual`` fields) names as also falsely claimed, was
#   independently re-verified and found NOT broken (``Scene.Save("x.ply")`` succeeds); PLY is
#   deliberately excluded from this id's own registry entry.
# - ``WORDS-NET-001`` (round-2, ``docs/round2/issues.json``, severity P1, category
#   ``"coverage-gap"``): ``Node.GetAncestorOf<T>()`` is disclosed by ``get_symbol``/``list_members``
#   as inherited by 42 real ``Aspose.Words``-namespace types (the base ``Node`` plus 41 real
#   subclasses) with zero caveat; independently re-verified by TC-711 against the real,
#   currently-pinned ``Aspose.Words.FOSS 26.3.0`` NuGet package via .NET reflection (only
#   ``GetAncestor(Type)``/``GetAncestor(NodeType)`` exist on ``Node``, never ``GetAncestorOf``
#   anywhere in the assembly) and a raw byte-string search of the real net462/net8.0/netstandard2.0
#   DLLs (zero occurrences of the literal ``GetAncestorOf`` in any of the three) - a genuine
#   index-truth/disclosure gap, just not categorized ``"upstream-library-bug"`` in the original
#   audit.
# - ``SLIDES-JAVA-010`` / ``SLIDES-JAVA-010B`` (round-3, ``docs/round3/issues.json``, severity P1,
#   category ``"mcp-content-missing"``, ``round3_verdict: "NEW"``): "known_defects empty for
#   Presentation/SaveFormat/ISlideCollection despite limitations text documenting both P0s." Both
#   P0s were already independently verified by TC-650 (2026-10-29) against the real published
#   ``org.aspose:aspose-slides-foss`` 26.7.0 jar and already disclosed via
#   ``config/products/slides/java.yaml``'s own ``known_hazards`` prose - which never surfaces
#   per-symbol, only inside ``get_product_reference``'s limitations section - a genuine
#   index-truth/disclosure gap, just not categorized ``"upstream-library-bug"`` in the original
#   audit. TC-728 split the one round-3 finding id into TWO registry ids because the underlying
#   facts are two genuinely distinct causal chains, not one bug: ``SLIDES-JAVA-010`` is
#   ``Presentation.save(path, SaveFormat)`` silently ignoring the requested format and never
#   throwing; ``SLIDES-JAVA-010B`` is ``ISlideCollection.addEmptySlide()``/``insertEmptySlide()``/
#   ``addClone()`` each adding an orphaned, never-registered slide part. ``SLIDES-JAVA-010B`` is a
#   project-minted id (round-3's own ``issues.json`` names only one id, ``SLIDES-JAVA-010``, for
#   both facts combined), chosen over a bare sequential ``SLIDES-JAVA-011`` so it reads as a
#   deliberate split of ``SLIDES-JAVA-010``, never as an 11th independently audited finding that
#   was never actually recorded.
# - ``3D-TYPESCRIPT-STL-001`` / ``3D-TYPESCRIPT-FBX-001`` (G3/TC-758, REQ-G3-015, project-minted
#   ids with no round-2/round-3 audit record): two previously undisclosed upstream defects of the
#   pinned ``@aspose/3d`` 24.12.0 at ``66cb26df3b031f0bf6976d4e88dc89721983afa4``. STL-001:
#   ``Scene.save`` to ``.stl`` writes polygon vertex indices instead of coordinates. FBX-001:
#   ``Scene.save`` to ``.fbx`` falls through to the OBJ exporter. Both are disclosure-only and
#   were recorded during the TC-756 verification (2026-11-11), not an audit round.
# - ``PAGE-PYTHON-011`` (G3/TC-767, REQ-G3-015, project-minted id with no round-2/round-3 audit
#   record): a previously undisclosed defect found while authoring TC-764's page/python examples
#   and independently re-reproduced here against the real, currently-pinned ``aspose-page-foss``
#   26.9.0 package: ``PsDocument.to_pdf()``/``to_image()`` on an ``is_eps=True`` multi-page
#   document silently merge every page's drawing commands onto a single output page with zero
#   error - a real 3-page EPS document, built via the real installed package's own ``create()``/
#   ``add_page()`` API with distinct real content per page, produced a PDF with ``/Count 1``. The
#   identical real page-building API with ``is_eps=False`` and the same kind of per-page content
#   was independently confirmed, in this same re-verification, to correctly serialize and render
#   the real page count - isolating the defect to ``is_eps=True`` specifically, not to multi-page
#   PostScript documents generally. This is disclosure-only, recorded during the TC-767
#   verification (2026-11-12), not an audit round.
# - ``3D-PYTHON-013`` (G3/TC-771, REQ-G3-015, project-minted id with no round-2/round-3 audit
#   record): a previously undisclosed defect found while authoring TC-768's 3d/python examples
#   and independently re-reproduced fresh here against the real, currently-pinned
#   ``aspose-3d-foss`` 26.1.0 package: ``Mesh.get_bounding_box()`` (``aspose/threed/entities/
#   Mesh.py``) is a literal stub, ``return BoundingBox()``, that never reads the mesh's own
#   control points and always returns a null/empty box; ``Node.get_bounding_box()`` (``aspose/
#   threed/Node.py``) merges every attached entity's box via ``BoundingBox.merge()`` (``aspose/
#   threed/utilities/BoundingBox.py``), whose null-self branch unconditionally reads
#   ``arg._minimum.x``/``.y``/``.z`` off the incoming box - ``None`` for the stub's always-null
#   box - raising a real, confirmed ``AttributeError: 'NoneType' object has no attribute 'x'``,
#   reproduced directly with a real ``Box(2, 2, 2).to_mesh()`` attached to a scene node. This is
#   disclosure-only, recorded during the TC-771 verification (2026-11-12), not an audit round.
# - ``WORDS-PY-013`` (G3/TC-772, REQ-G3-015, project-minted id with no round-2/round-3 audit
#   record): a previously undisclosed defect found while authoring TC-770's words/python examples
#   and independently re-reproduced fresh here against the real, currently-pinned
#   ``aspose-words-foss`` 26.7.0 package: ``Document.page_count`` is a one-line passthrough
#   (``document.py``) to ``light_document_model.Document.page_count``, a plain pydantic field
#   (``page_count: int = 0``) that no reader, writer, or converter module anywhere in the
#   installed package's own source ever assigns - confirmed by a whole-package grep for the
#   literal string ``page_count`` finding only those two sites. A real 400-paragraph document
#   saved to PDF genuinely paginates (independently confirmed via ``pypdf`` to produce 26 real
#   pages), yet ``page_count`` reads 0 both before and after ``save()``. This is disclosure-only,
#   recorded during the TC-772 verification (2026-11-12), not an audit round.
# - ``CELLS-TYPESCRIPT-006`` / ``CELLS-TYPESCRIPT-009`` (G3/TC-796, REQ-G3-015, round-2/round-3
#   audit findings, categories ``"mcp-content-missing"`` / ``"mcp-error-handling"`` rather than
#   ``"upstream-library-bug"``): independently re-verified on 2026-11-14 against the real indexed
#   ``excel-cells`` 1.0.0 source at ``fc186507`` by reading ``aspose_cells/workbook.ts`` and by
#   running a node/tsx script against it. 006: ``Workbook.toCsv()``/``toMarkdown()`` read only
#   ``this._sheets.worksheets[0]`` (a second sheet's A1/B2 never appeared in either output, while
#   ``toJson()`` listed both sheets). 009: ``Workbook.save(path)`` branches only on
#   ``SaveFormat.HTML`` and otherwise always writes an XLSX zip - ``.pdf``, ``.txt``, ``.xls``,
#   ``.bin`` and even ``.csv``/``.json``/``.md``/``.markdown`` paths all produced files beginning
#   with the ZIP signature ``PK`` with no error. Disclosure-only.
# - ``PDF-NET-009`` (G3/TC-828, REQ-G3-015, round-3 audit finding, category
#   ``"mcp-content-missing"``): ``Signature.OcspSettings`` (``Aspose.Pdf.OcspSettings`` with
#   ``ServerUrl``/``RequestTimeout``) is documented as "honoured by the signer when set", yet a grep
#   of all of ``src`` in the real indexed ``Aspose.PDF-FOSS-for-.NET`` source (``b7172877``, 26.9.0;
#   unchanged at tags ``v26.10.0`` and ``v26.11.0``) finds no read of it outside the declarations, and
#   ``Forms/Signature.cs`` states revocation validation (OCSP/CRL) is not implemented in this FOSS
#   build; reflection over the published 26.9.0/26.10.0/26.11.0 packages confirms the properties
#   exist. A silently ignored configuration. Disclosure-only.
# - ``WORDS-PY-004`` (G3/TC-856, REQ-G3-015, round-2 audit finding, category ``"honesty"`` rather than
#   ``"upstream-library-bug"``; ledger row RD2-278): re-verified on 2026-11-21 by an ``ast.parse`` scan of every
#   ``.py`` file of the real upstream ``Aspose.Words-FOSS-for-Python`` at the indexed commit ``2d2efee2``
#   (``aspose-words-foss`` 26.7.0): no class, function or assignment named ``DocumentBuilder`` exists, and
#   ``aspose.words_foss.__all__`` does not export one; the only ``document_builder`` module holds the internal
#   Markdown-import cursor ``MarkdownDocumentBuilder`` and ``HtmlInsertOptions``. A missing class, not a bug
#   in an existing one, so the audit never filed it as ``"upstream-library-bug"``. Disclosure-only, attached to
#   those two look-alike symbols that ``lookup``/``search_symbols`` return for a ``DocumentBuilder`` query.
# - ``3D-JAVA-007`` (G3/TC-857, REQ-G3-015, round-2 audit finding, category ``"mcp-content-wrong"`` rather than
#   ``"upstream-library-bug"``; ledger row RD2-007): re-verified on 2026-11-23 by a static bytecode read (``javap -c -p``)
#   of the real ``com.aspose.threed.Mesh`` in the Maven Central ``org.aspose:aspose-3d-foss:26.5.0`` jar (the only published
#   version): ``isManifold()`` is the two instructions ``iconst_0; ireturn``, a constant ``false`` that never reads the mesh.
#   No upstream code was executed. Disclosure-only.
# - ``CELLS-CPP-004`` (G3/TC-857, REQ-G3-015, round-2 audit finding, category ``"mcp-content-missing"`` rather than
#   ``"upstream-library-bug"``; ledger row RD2-055): re-verified on 2026-11-23 by a static source read at the pinned commit
#   ``9f852d0f`` of ``Aspose.Cells-FOSS-for-Cpp``: ``Cell::SetFormula`` only stores the normalized formula string, no source
#   file implements an evaluator, and the XLSX writer emits ``<v>`` only from a value already stored on the cell. Already
#   disclosed in ``get_product_reference``'s limitations by ``config/products/cells/cpp.yaml``'s ``known_hazards`` (TC-796);
#   this entry adds the per-symbol disclosure on ``Aspose::Cells_FOSS::Cell`` (``get_symbol`` / ``find_examples``).
#   Disclosure-only.
# - ``CELLS-PY-004`` (G3/TC-858, REQ-G3-015, round-2 audit finding, category ``"mcp-content-missing"`` rather than
#   ``"upstream-library-bug"``; ledger row RD2-086): re-verified on 2026-11-23 by a static read of ``formula_evaluator.py``
#   in the real PyPI ``aspose-cells-foss`` 26.10.0 wheel (the latest published version): ``_evaluate_function`` dispatches
#   only CONCATENATE/CONCAT, TEXT, IF, AND, OR, NOT, LEN, TRIM, UPPER and LOWER and ends in an unconditional
#   ``return None``, and ``_evaluate_expression`` handles only literals, cell references and defined names, so SUM,
#   AVERAGE and raw arithmetic silently return None. No upstream code was executed. Already disclosed in
#   ``get_product_reference``'s limitations by ``config/products/cells/python.yaml``'s ``known_hazards`` (TC-721); this
#   entry adds the per-symbol disclosure on ``FormulaEvaluator``. Disclosure-only.
# - ``CELLS-RUST-006`` (G3/TC-858, REQ-G3-015, round-2 audit finding, category ``"mcp-docs-quality"`` rather than
#   ``"upstream-library-bug"``; ledger row RD2-099): re-verified on 2026-11-23 by a static read of ``Cells.rs`` at the
#   pinned commit ``1a6004af`` of ``Aspose.Cells-FOSS-for-Rust``: ``CellsMut::merge`` computes ``end = first + total - 1``
#   (zero-based counts, not end indices) and its only doc comment says "zero-based coordinates". Already disclosed in
#   ``get_product_reference``'s limitations by ``config/products/cells/rust.yaml``'s ``known_hazards`` (TC-796); this
#   entry adds the per-symbol disclosure on ``CellsMut``. Disclosure-only.
# - ``EMAIL-CPP-004`` (G3/TC-858, REQ-G3-015, round-2 audit finding, category ``"coverage-gap"`` rather than
#   ``"upstream-library-bug"``; ledger row RD2-120): re-verified on 2026-11-23 by a static read of
#   ``src/msg/mapi_message.cpp`` at the pinned commit ``c844a467`` of ``Aspose.Email-FOSS-for-Cpp``: ``add_attachment``,
#   ``add_recipient`` and ``add_embedded_message_attachment`` ``push_back`` onto a ``std::vector`` member and return
#   ``.back()``, with no ``reserve()`` anywhere. Already disclosed in ``get_product_reference``'s limitations by
#   ``config/products/email/cpp.yaml``'s ``known_hazards`` (TC-722); this entry adds the per-symbol disclosure on
#   ``mapi_message``. Disclosure-only.
# - ``PAGE-PYTHON-005`` (G3/TC-859, REQ-G3-015, round-2 audit finding, category ``"mcp-docs-quality"`` rather than
#   ``"upstream-library-bug"``; ledger row RD2-171): re-verified on 2026-11-23 against the real PyPI ``aspose-page-foss``
#   26.9.0 (installed into a scratch directory and run): an ``XpsGlyphs`` whose ``font_uri`` names a part that was never
#   added to the package saves, reloads and renders through ``to_pdf()`` with no error, the PDF content stream drawing the
#   text in its own default font ``F1``. Already disclosed in ``get_product_reference``'s limitations by
#   ``config/products/page/python.yaml``'s ``known_hazards``; this entry adds the per-symbol disclosure on ``XpsGlyphs``.
#   Disclosure-only.
# - ``SLIDES-CPP-003`` (G3/TC-859, round-2 category ``"mcp-docs-quality"``; RD2-229): re-verified on 2026-11-23 by a static
#   read of ``shape_collection.cpp`` at the indexed commit ``469ce77a`` of ``Aspose.Slides-FOSS-for-Cpp``: ``add_table_impl``
#   stores the table in the separate ``tables_`` vector and ``ShapeCollection::size()`` returns ``shapes_.size()``; the served
#   verified example asserts ``shapes.size() == 0`` and ``shapes.table_count() == 1`` after ``add_table()``. Already disclosed
#   in ``get_product_reference``'s limitations by ``config/products/slides/cpp.yaml``'s ``known_hazards``; this entry adds the
#   per-symbol disclosure on ``ShapeCollection``. Disclosure-only.
# - ``WORDS-PY-009`` (G3/TC-859, round-2 category ``"coverage-gap"``; RD2-283): re-verified on 2026-11-23 by a static read of
#   ``light_document_model.py`` at the indexed commit ``2d2efee2`` of ``Aspose.Words-FOSS-for-Python`` (26.7.0 is not on
#   PyPI): ``Paragraph`` keeps its content on a private ``_children`` slot that a wrap-validator fills from a ``children``
#   constructor key, and its docstring calls the collection "intentionally not part of the public attribute surface".
#   Already disclosed in ``get_product_reference``'s limitations by ``config/products/words/python.yaml``'s
#   ``known_hazards``; this entry adds the per-symbol disclosure on ``Paragraph``. Disclosure-only.
# - ``SLIDES-NET-007`` (G3/TC-859, round-2 category ``"coverage-gap"``; RD2-250): re-verified on 2026-11-23 by a static read
#   of the C# source at the indexed commit ``86c441b5`` of ``Aspose.Slides-FOSS-for-.NET``: ``Shape.Placeholder`` is
#   ``=> null``, ``Connector`` overrides it with ``=> null``, nothing constructs a ``Placeholder`` and ``IPlaceholder`` /
#   ``Placeholder`` have empty bodies (the audit saw the empty stubs; the stronger always-null fact is new). Not disclosed
#   anywhere else. Disclosure-only.
# - ``SLIDES-PY-005`` (G3/TC-859, round-2 category ``"mcp-docs-quality"``; RD2-256): re-verified on 2026-11-23 against the real
#   PyPI ``aspose-slides-foss`` 26.8.0 (installed into a scratch directory and run) and by a static read of the indexed
#   commit ``4e63447b``: ``IShape.placeholder`` is a bare stub, so ``shape.placeholder`` is ``None`` for the real layout
#   placeholders of a slide made with ``add_empty_slide(layout)``, which are told apart only by ``shape.name``; their
#   ``text_frame.text`` round-trips through save and reload. Not disclosed anywhere else. Disclosure-only.
# - G3/TC-884 (REQ-G3-015), verified on 2026-11-26 against the pinned upstream commits and the public packages; each
#   entry's ``evidence.repro`` states exactly what was read or run. All are disclosure-only.
#   ``PDF-PYTHON-001`` (round-2 ``"coverage-gap"``; RD2-210): no ``Permissions`` class at ``c391ee72``; the PyPI 0.1.0
#   wheel has ``aspose_pdf.permissions.Permissions``. ``CELLS-GO-002`` (``"mcp-docs-quality"``; RD2-062): the served
#   AGENTS.md names files, ``SaveFormat``, ``DataValidations.Add`` and ``ws.Cells[...]`` absent at ``fa4e890e``.
#   ``CELLS-PY-002`` (``"coverage-gap"``; RD2-084): the 26.10.0 wheel adds ``SaveFormat.PDF`` and ``save_as_pdf``.
#   ``CELLS-PY-009`` (``"coverage-gap"``; RD2-091): PyPI serves 26.10.0, the index is 26.7.0. ``3D-NET-007``
#   (``"coverage-gap"``; RD2-017): 104 served types are not in the published 26.1.0 assembly. ``PDF-NET-005``
#   (``"coverage-gap"``; RD2-206): 26.11.0 adds public members to 36 indexed types.
#   Project-minted ids with no round-2/round-3 audit record, reproduced by a program or read from the public registry
#   before recording: ``3D-NET-016`` (COLLADA export writes ``scale 0 0 0``), ``3D-NET-017``
#   (``PbrMaterial.FromMaterial`` ignores its argument), ``CELLS-GO-014`` (CSV export writes formula cells empty),
#   ``CELLS-NET-010`` (formulas are saved with no cached value) and ``PDF-JAVA-009`` (Maven Central lists 26.11.0,
#   the index and the registry check say 26.9.0).
# - G3/TC-889 (REQ-G3-015), project-minted ids with no round-2/round-3 audit record, each reproduced on 2026-11-26 by a
#   program run against the indexed source (and, for Java, the Maven Central jar) before recording; all disclosure-only.
#   ``CELLS-TYPESCRIPT-015`` (``Cell.style`` undefined after load; a new style then overwrites a loaded format),
#   ``CELLS-TYPESCRIPT-016`` (no protection or encryption is written), ``CELLS-TYPESCRIPT-017`` (load drops the auto
#   filter), ``CELLS-TYPESCRIPT-018`` (``HtmlDocument.tables`` is always empty), ``CELLS-TYPESCRIPT-019`` (load then
#   save writes ``rgb="1"``, which openpyxl rejects, and drops custom number formats and formulas), ``SLIDES-JAVA-012``
#   (``getPicture().getImage()`` is null), ``3D-JAVA-015`` (binary STL does not round-trip), ``3D-JAVA-016``
#   (``FileFormat.detect`` reads only the name; jar and source differ in ``getExtension`` and STLASCII) and
#   ``3D-JAVA-017`` (jar and source differ in the ``NurbsCurve`` rational default).
# - G3/TC-902 (REQ-G3-015), project-minted ids with no round-2/round-3 audit record: serious defects that independent
#   runs reported, each reproduced on 2026-11-26 before recording (published package where one exists, and the indexed
#   source). ``CELLS-JAVA-005`` (absolute relationship targets load with no cells), ``PDF-CPP-014`` (no cryptographic
#   signature verification), ``PDF-CPP-015`` (signing with a bundled test key), ``3D-NET-018`` (glTF names missing from
#   the published package), ``3D-NET-019`` (invalid 3MF), ``3D-NET-020`` (wrong primitive faces),
#   ``3D-TYPESCRIPT-011`` to ``-016`` (glTF export, FBX import, binary STL import, 3MF, OBJ export, Euler angles),
#   ``PAGE-PYTHON-012`` (XPS without content types), ``PAGE-PYTHON-013`` (XMP breaks PostScript), ``EML-NET-008`` and
#   ``EMAIL-CPP-009`` (MSG without named-property streams), ``SLIDES-PY-009`` and ``-010`` (schema-invalid transition
#   and table output of the released 26.8.0).
# - G3/TC-904 (REQ-G3-010), project-minted ids with no round-2/round-3 audit record: ``CELLS-CPP-012`` (the library
#   compiles with ``-Werror`` and uses ``std::numeric_limits`` without ``<limits>``) and ``EMAIL-CPP-010``
#   (``cfb_reader.hpp`` is rejected under ``-Wchanges-meaning``). Both were reproduced on 2026-11-26 by building the
#   served install recipe verbatim with g++ 13.3 and 14.2 at the indexed commits.
# - G3/TC-906 (REQ-G3-015), project-minted ids with no round-2/round-3 audit record: the security, privacy and
#   data-loss defects an upstream audit of 2026-11-27 found at the indexed commits or in the published packages (each
#   entry's ``evidence.repro`` says what was read; nothing was built or run). They include pdf/go and pdf/typescript,
#   which had no registry file.
# - G3/TC-929 (REQ-G3-020), project-minted ids with no round-2/round-3 audit record, both real dynamic repros
#   confirmed 2026-12-28: ``PDF-CPP-020`` (pdf/cpp, ``PdfExtractor::ExtractAttachment`` path traversal) and
#   ``CELLS-JAVA-006`` (cells/java, ``Worksheet.protect()``/``unprotect()`` take no password) - see each entry's own
#   ``evidence.repro`` in ``config/known_defects/pdf__cpp.yaml`` and ``cells__java.yaml`` for the citation.
# - G3/TC-933 (REQ-G3-015), project-minted ids with no round-2/round-3 audit record, both surfaced during Step
#   3.5's 2026-12-29 full 32-pilot agent test and independently re-verified by the supervisor (see
#   ``docs/DECISION_LOG.md``'s ``## 2026-12-29 - Step 3.5, item 3`` entry): ``IMAGING-NET-014`` (imaging/net's
#   documented ``dotnet add package Aspose.Imaging.Foss`` 404s on nuget.org - no such package exists there, and
#   the install text discloses no registry-absence caveat) and ``WORDS-NET-013`` (``Aspose.Words.ParagraphFormat.
#   StyleIdentifier`` throws ``InvalidOperationException`` on the real ``Aspose.Words.FOSS`` 26.4.0 NuGet package
#   on net8.0; 26.3.0, this pilot's own pin, does not have the defect) - see each entry's own ``evidence.repro``
#   in ``config/known_defects/imaging__net.yaml`` and ``words__net.yaml`` for the citation.
_ADDITIONAL_DISCLOSABLE_IDS: frozenset[str] = frozenset(
    {
        "PDF-CPP-020",
        "CELLS-JAVA-006",
        "IMAGING-NET-014",
        "WORDS-NET-013",
        "PDF-GO-010",
        "PDF-GO-011",
        "PDF-GO-012",
        "PDF-GO-013",
        "PDF-GO-014",
        "PDF-GO-015",
        "PDF-CPP-016",
        "PDF-CPP-017",
        "PDF-CPP-018",
        "PDF-CPP-019",
        "PDF-TS-012",
        "PDF-TS-013",
        "PDF-TS-014",
        "PDF-NET-011",
        "PDF-NET-012",
        "CELLS-GO-015",
        "CELLS-GO-016",
        "CELLS-GO-017",
        "PDF-JAVA-010",
        "SLIDES-JAVA-013",
        "SLIDES-JAVA-014",
        "SLIDES-NET-010",
        "SLIDES-PY-011",
        "NOTE-PY-011",
        "CELLS-TYPESCRIPT-020",
        "SLIDES-CPP-010",
        "CELLS-CPP-012",
        "EMAIL-CPP-010",
        "CELLS-JAVA-005",
        "PDF-CPP-014",
        "PDF-CPP-015",
        "3D-NET-018",
        "3D-NET-019",
        "3D-NET-020",
        "3D-TYPESCRIPT-011",
        "3D-TYPESCRIPT-012",
        "3D-TYPESCRIPT-013",
        "3D-TYPESCRIPT-014",
        "3D-TYPESCRIPT-015",
        "3D-TYPESCRIPT-016",
        "PAGE-PYTHON-012",
        "PAGE-PYTHON-013",
        "EML-NET-008",
        "EMAIL-CPP-009",
        "SLIDES-PY-009",
        "SLIDES-PY-010",
        "CELLS-TYPESCRIPT-015",
        "CELLS-TYPESCRIPT-016",
        "CELLS-TYPESCRIPT-017",
        "CELLS-TYPESCRIPT-018",
        "CELLS-TYPESCRIPT-019",
        "SLIDES-JAVA-012",
        "3D-JAVA-015",
        "3D-JAVA-016",
        "3D-JAVA-017",
        "3D-JAVA-001",
        "3D-NET-001",
        "WORDS-NET-001",
        "SLIDES-JAVA-010",
        "SLIDES-JAVA-010B",
        "3D-TYPESCRIPT-STL-001",
        "3D-TYPESCRIPT-FBX-001",
        "PAGE-PYTHON-011",
        "3D-PYTHON-013",
        "WORDS-PY-013",
        "CELLS-TYPESCRIPT-006",
        "CELLS-TYPESCRIPT-009",
        "3D-PYTHON-009",
        "WORDS-NET-005",
        "PDF-NET-009",
        "WORDS-PY-004",
        "3D-JAVA-007",
        "CELLS-CPP-004",
        "CELLS-PY-004",
        "CELLS-RUST-006",
        "EMAIL-CPP-004",
        "PAGE-PYTHON-005",
        "SLIDES-CPP-003",
        "WORDS-PY-009",
        "SLIDES-NET-007",
        "SLIDES-PY-005",
        "PDF-PYTHON-001",
        "CELLS-GO-002",
        "CELLS-PY-002",
        "CELLS-PY-009",
        "3D-NET-007",
        "PDF-NET-005",
        "3D-NET-016",
        "3D-NET-017",
        "CELLS-GO-014",
        "CELLS-NET-010",
        "PDF-JAVA-009",
    }
)

# G3/TC-853 (RD2-258, AGENTS.md "no pilot ever gets worse": a disclosure is removed only on re-verification): findings the
# audits recorded as upstream library bugs whose defect was re-verified FIXED at the pin the index now serves, so their
# registry entry was retired rather than kept as a now-false disclosure. Each id needs the evidence below; this is not a
# way to drop an entry that still reproduces.
#   TEX-PYTHON-001: 35 of 45 files of aspose-tex at 181015d2 failed ast.parse (IndentationError) and `import aspose_tex`
#   raised. At 07db3203 (upstream release 26.11.1, PyPI `aspose-tex-foss` 26.11.1) all 59 ``.py`` files pass ``ast.parse``
#   and ``py_compile`` and ``from aspose_tex import TeXJob, TeXOptions, PdfDevice, create_input_source`` imports in a clean
#   venv (re-measured 2026-11-20 by the TC-853 worker); tex/python is served from that commit, so the disclosure was false.
_RETIRED_FIXED_UPSTREAM_IDS: frozenset[str] = frozenset({"TEX-PYTHON-001"})


def _real_upstream_library_bug_ids() -> set[str]:
    """The real, algorithmic answer to "which findings, from EITHER committed audit round, must
    have a known-defect entry" - the union of every ``docs/round2/issues.json`` entry and every
    ``docs/round3/issues.json`` entry whose ``category`` is ``"upstream-library-bug"``, computed
    directly from both audits' own committed data. Never a hand-copied id list, so drift in any of
    the three files (round2, round3, the registry) is caught below.

    A union, not round3's reconciled view alone: see this module's own docstring for why a finding
    round3 reclassifies OUT of this category does not erase round2's own real record of it, and a
    finding round3 reclassifies INTO it (e.g. ``EML-NET-003``, ``PDF-NET-003``) is included even
    though round2 named it under a different category."""
    round2_ids = {
        issue["id"] for issue in _real_round2_issues() if issue.get("category") == "upstream-library-bug"
    }
    round3_ids = {
        issue["id"] for issue in _real_round3_issues() if issue.get("category") == "upstream-library-bug"
    }
    return (round2_ids | round3_ids | _ADDITIONAL_DISCLOSABLE_IDS) - _RETIRED_FIXED_UPSTREAM_IDS


# --------------------------------------------------------------------------------------------
# point 3: the two sets of ids are EXACTLY equal, with the real symmetric difference reported on
# failure so a future drift is immediately actionable
# --------------------------------------------------------------------------------------------


def test_registry_ids_exactly_equal_the_real_upstream_library_bug_issue_ids() -> None:
    expected_ids = _real_upstream_library_bug_ids()
    written_ids = set(_all_registry_ids())

    missing_entries = expected_ids - written_ids
    orphan_entries = written_ids - expected_ids

    assert expected_ids == written_ids, (
        "config/known_defects/*.yaml drifted from docs/round2/issues.json's upstream-library-bug "
        f"category. Real round-2 upstream-library-bug issues with NO registry entry: "
        f"{sorted(missing_entries) or 'none'}. Registry entries with NO matching real round-2 "
        f"upstream-library-bug issue: {sorted(orphan_entries) or 'none'}."
    )


# --------------------------------------------------------------------------------------------
# point 4: every entry, in every real registry file, validates against the real schema
# --------------------------------------------------------------------------------------------


def test_every_registry_file_validates_against_the_real_known_defects_schema() -> None:
    schema = _load_schema()
    validator = jsonschema.Draft202012Validator(schema)
    failures: list[str] = []
    for path in _registry_files():
        document = _load_registry_document(path)
        errors = list(validator.iter_errors(document))
        if errors:
            failures.append(f"{path.name}: {errors}")
    assert failures == [], "schema validation failed for: " + "; ".join(failures)


# --------------------------------------------------------------------------------------------
# point 5: no id appears in more than one file, GLOBALLY across every real registry file - not
# merely within one file (TC-647's own test already checked only within its own 8 files)
# --------------------------------------------------------------------------------------------


def test_no_id_appears_in_more_than_one_registry_file_globally() -> None:
    locations: dict[str, list[str]] = {}
    for path, defect in _all_registry_entries():
        locations.setdefault(defect["id"], []).append(path.name)

    duplicates = {defect_id: files for defect_id, files in locations.items() if len(files) > 1}
    assert duplicates == {}, f"id(s) duplicated across multiple registry files: {duplicates}"


# --------------------------------------------------------------------------------------------
# point 6: the real, current registry entry count equals the real, current upstream-library-bug
# issue count - both derived from the real data at test time, never hardcoded to 55 as the actual
# assertion (only this module's docstring and the sanity comment below name 58, the real round2
# union round3 union _ADDITIONAL_DISCLOSABLE_IDS count as of today, 2026-11-09 - see this module's
# own docstring for why this is 58, not the round2-only 47 a narrower view would give, nor the 53
# TC-656 computed before TC-706/TC-707's own additive widening, nor the 54 TC-706 alone computed,
# nor the 56 TC-711 computed before TC-728's own additive widening)
# --------------------------------------------------------------------------------------------


def test_registry_entry_count_equals_upstream_library_bug_issue_count() -> None:
    upstream_issue_ids = _real_upstream_library_bug_ids()
    registry_ids = _all_registry_ids()

    # Every registry id is unique (proven by the global no-duplicate test above), so the raw
    # entry count and the id-set size agree; comparing both derived counts directly here, not the
    # literal 53, is what makes this assertion non-tautological.
    assert len(registry_ids) == len(upstream_issue_ids), (
        f"registry entry count ({len(registry_ids)}) does not equal the real upstream-library-bug "
        f"issue count ({len(upstream_issue_ids)})"
    )

    # Sanity anchor only, not a floor on the future: as of G3/TC-904 (2026-11-26) this real count is
    # 118 (116 as of TC-902, plus TC-904's two additive ids ``CELLS-CPP-012`` and ``EMAIL-CPP-010``);
    # earlier, as of G3/TC-902 (2026-11-26), it was
    # 116 (98 as of TC-889, plus TC-902's eighteen additive ids named in ``_ADDITIONAL_DISCLOSABLE_IDS``'s comment);
    # earlier, as of G3/TC-889 (2026-11-26), it was
    # 98 (89 as of TC-884, plus TC-889's own nine additive ids named in ``_ADDITIONAL_DISCLOSABLE_IDS``'s comment);
    # earlier, as of G3/TC-884 (2026-11-26), it was
    # 89 (78 as of TC-859, plus TC-884's own eleven additive ids named in ``_ADDITIONAL_DISCLOSABLE_IDS``'s comment);
    # earlier, as of G3/TC-859 (2026-11-23) it was
    # 78 (73 as of TC-858, plus TC-859's own additive ``PAGE-PYTHON-005``, ``SLIDES-CPP-003``, ``WORDS-PY-009``,
    # ``SLIDES-NET-007`` and ``SLIDES-PY-005``); earlier, as of G3/TC-858 (2026-11-23) it was
    # 73 (70 as of TC-857, plus TC-858's own additive ``CELLS-PY-004``, ``CELLS-RUST-006`` and ``EMAIL-CPP-004``);
    # earlier, as of G3/TC-857 (2026-11-23) it was
    # 70 (68 as of TC-856, plus TC-857's own additive ``3D-JAVA-007`` and ``CELLS-CPP-004``); earlier, as of
    # G3/TC-856 (2026-11-21) it was 68 (67 as of TC-853, plus TC-856's own additive ``WORDS-PY-004``); earlier, as of G3/TC-853 (2026-11-20) it was
    # 67 (68 as of TC-828, minus the retired ``TEX-PYTHON-001``, see ``_RETIRED_FIXED_UPSTREAM_IDS``); earlier, as of
    # G3/TC-828 (2026-11-14) this real union
    # count was 68 (67 as of TC-815, plus TC-828's own additive ``PDF-NET-009``); earlier, as of
    # G3/TC-815 (2026-11-14) this real union count was 67 (65 as of TC-796, plus TC-815's own additive ``3D-PYTHON-009`` and
    # ``WORDS-NET-005``); earlier, as of G3/TC-796 (2026-11-14) it was 65 (63 as of TC-772, plus
    # TC-796's own additive ``CELLS-TYPESCRIPT-006`` and ``CELLS-TYPESCRIPT-009``); earlier, as of G3/TC-772 (2026-11-12) this real union
    # count was 63 (62 as of TC-771, plus TC-772's own additive ``WORDS-PY-013``); earlier, as of
    # TC-771 (2026-11-12) this real union count was 62 (61 as of TC-767, plus TC-771's own
    # additive ``3D-PYTHON-013``); earlier, as of TC-767 (2026-11-12) this real union count was 61
    # (60 as of TC-758, plus TC-767's own additive ``PAGE-PYTHON-011``); earlier, as of TC-758
    # (2026-11-11) this real union count was 60 (58 as of TC-728, plus TC-758's own additive
    # ``3D-TYPESCRIPT-STL-001`` and ``3D-TYPESCRIPT-FBX-001``); earlier, as of 2026-11-09, the
    # real union count was 58 (56 round2-union-round3-union-_ADDITIONAL_DISCLOSABLE_IDS as of
    # TC-711, see this module's docstring for that id list, plus TC-728's own additive
    # ``_ADDITIONAL_DISCLOSABLE_IDS`` entries ``SLIDES-JAVA-010`` and ``SLIDES-JAVA-010B``, two
    # registry ids for one round-3 finding id, split because the underlying facts are two
    # genuinely distinct causal chains). A future card adding or retiring a confirmed
    # upstream-library-bug finding (and its matching entry) is expected to move both sides
    # together and may need to update this comment and number; the equality assertion above is
    # the one that must hold forever.
    # re-pinned by TC-906: 118 -> 144 (the twenty-six ids of the upstream audit of 2026-11-27).
    # re-pinned by TC-929: 144 -> 146 (PDF-CPP-020 and CELLS-JAVA-006, both additive).
    # re-pinned by TC-933: 146 -> 148 (IMAGING-NET-014 and WORDS-NET-013, both additive).
    assert len(upstream_issue_ids) == 148


# --------------------------------------------------------------------------------------------
# point 1 sanity check: the glob actually finds every real file currently under
# config/known_defects/ - today that is 27 real pilot files (26 as of TC-711, plus TC-728's own
# brand-new slides__java.yaml, this pilot's first known-defects entry; see this module's own
# docstring for why this is 27, not the "8" named in TC-649's own original inputs text, which was
# TC-647's own per-card file count, not the real running total)
# --------------------------------------------------------------------------------------------


def test_glob_finds_the_real_current_registry_file_count() -> None:
    files = _registry_files()
    # Not a floor on the future: a later card adding a 28th family file is expected and welcome.
    # This only proves the glob pattern itself is correct against today's real, committed tree.
    # re-pinned by TC-853: 27 -> 26 (config/known_defects/tex__python.yaml was deleted: its only entry, TEX-PYTHON-001, was
    # re-verified fixed at the new pin 07db3203, see ``_RETIRED_FIXED_UPSTREAM_IDS``).
    # re-pinned by TC-857: 26 -> 27 (config/known_defects/cells__cpp.yaml is new: CELLS-CPP-004, cells/cpp's first entry).
    # re-pinned by TC-884: 27 -> 28 (config/known_defects/pdf__python.yaml is new: PDF-PYTHON-001, pdf/python's first entry).
    # re-pinned by TC-906: 28 -> 30 (config/known_defects/pdf__go.yaml and pdf__typescript.yaml are new).
    assert len(files) == 30, f"expected 30 real registry files today, found {len(files)}: {files}"


# --------------------------------------------------------------------------------------------
# additional input: every registry id matches the exact string format used in the real issue
# data (round2 or round3) - no incidental whitespace, no case difference silently tolerated
# --------------------------------------------------------------------------------------------


def test_every_registry_id_matches_its_real_issue_id_exactly() -> None:
    exact_issue_ids = _real_upstream_library_bug_ids()
    normalized_issue_ids = {issue_id.strip().casefold() for issue_id in exact_issue_ids}

    for path, defect in _all_registry_entries():
        raw_id = defect["id"]
        assert isinstance(raw_id, str), f"{path.name}: id must be a string, got {raw_id!r}"
        assert raw_id == raw_id.strip(), (
            f"{path.name}: id {raw_id!r} has leading or trailing whitespace that issues.json ids never do"
        )
        if raw_id.casefold() in normalized_issue_ids and raw_id not in exact_issue_ids:
            raise AssertionError(
                f"{path.name}: id {raw_id!r} matches a real round2/round3 issue id only after "
                "case-folding - the exact case must match the audit's own issues.json verbatim"
            )


# --------------------------------------------------------------------------------------------
# G3/TC-702 (REQ-G3-015): the PERMANENT corpus-wide ref-completeness lock.
#
# Every point above proves the registry agrees with docs/round2+round3's own issue data and with
# its own schema - but none of it ever checks a `subject.refs` value against anything that could
# actually be WRONG as a string. TC-702 found, by a real script run against the real
# `infra/demo-manifests` corpus, that 11 of 46 real `subject.kind: method` refs across this
# registry never matched any real indexed FQN for their own pilot - including
# `CELLS-TYPESCRIPT-013`, the round-3 re-audit's own #1 priority finding (`Workbook.save()`
# silently drops worksheets past the 2nd) - so a live `get_symbol`/`search_symbols` call for any
# of those 11 bare/wrong names returned ZERO known-defect disclosures, despite the entry parsing,
# validating, and even having its own dedicated (but synthetic-FQN, by-construction-passing) test
# file. This happened TWICE (TC-660 and TC-668 each hand-fixed a named list of entries, and every
# entry added by a LATER card silently reintroduced the same defect class) specifically because
# nothing checked a ref against the real corpus as a cross-cutting whole. This test is that check,
# added here because it is squarely `KD10`'s own already-established scope (completeness against
# the real data), just not yet built against the real indexed FQN set specifically.
#
# The real indexed FQN set is loaded from the real, committed `infra/demo-manifests` directory via
# `tests.conformance.corpus.load_demo_manifests_corpus` - the exact pattern
# `tests/mcp/tools/test_known_defects_refs_population.py` (TC-660/TC-668) already established -
# copied to a temp directory first; the real repository is never written to. A registry file's own
# stem (e.g. `cells__typescript` from `cells__typescript.yaml`) is exactly `ConformanceCorpus.pilots`'
# own dict key format (`f"{family}__{platform}"`), so no separate family/platform parsing is needed.
# --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> ConformanceCorpus:
    """The real, committed ``infra/demo-manifests`` loaded through a temp-directory copy - the
    exact pattern ``tests/mcp/tools/test_known_defects_refs_population.py`` already established.
    Nothing in the real repository is ever written to; reading it is always allowed."""
    root = tmp_path_factory.mktemp("tc702-known-defects-completeness-corpus")
    return load_demo_manifests_corpus(root)


def _real_indexed_fqns(corpus: ConformanceCorpus, pilot_key: str) -> frozenset[str]:
    """Every real FQN indexed for *pilot_key* (e.g. ``"cells__typescript"``) - the exact
    ``extract_fqn`` over ``symbol_chunks()`` pattern ``tests/conformance/test_symbol_self_retrieval.py``'s
    own ``_symbol_texts`` helper, and ``test_known_defects_refs_population.py``, both already use."""
    pilot = corpus.pilots[pilot_key]
    fqns: set[str] = set()
    for chunk in pilot.symbol_chunks():
        fqn = extract_fqn(chunk["text"])
        if fqn:
            fqns.add(fqn)
    return frozenset(fqns)


def test_every_method_or_class_kind_ref_matches_a_real_indexed_fqn(corpus: ConformanceCorpus) -> None:
    """The PERMANENT completeness lock this card (TC-702) exists to add: every real registry entry
    whose ``subject.kind`` is ``"method"`` or ``"class"`` must have every one of its ``subject.refs``
    match a real indexed FQN for its own pilot, loaded from the real, committed
    ``infra/demo-manifests`` corpus (never a synthetic/``tmp_path``-only stand-in). A registry ref
    that never matches any real indexed FQN is a disclosure that can NEVER surface through a live
    ``get_symbol``/``search_symbols`` call, regardless of how well-formed and schema-valid its YAML
    entry is - exactly the silent-failure class this card fixed 11 real, live instances of (see
    ``docs/DECISION_LOG.md``'s ``## 2026-11-02`` entry), which had already recurred once despite two
    prior hand-curated fix passes (``TC-660``, ``TC-668``). Confirmed directly by this card's own
    worker, in scratch work never committed, that this exact assertion fails against the unfixed
    registry content and names all 11 real mismatches - proof the mechanism actually works, not
    merely that it exists."""
    failures: list[str] = []
    for path, defect in _all_registry_entries():
        subject = defect.get("subject", {})
        if subject.get("kind") not in ("method", "class"):
            continue
        pilot_key = path.stem  # e.g. "cells__typescript" - matches ConformanceCorpus.pilots' own key
        if pilot_key not in corpus.pilots:
            failures.append(
                f"{path.name}: defect {defect.get('id')!r} - no real corpus pilot {pilot_key!r} "
                "exists to check its refs against"
            )
            continue
        real_fqns = _real_indexed_fqns(corpus, pilot_key)
        for ref in subject.get("refs", []):
            if ref not in real_fqns:
                failures.append(
                    f"{path.name}: defect {defect.get('id')!r} subject.refs entry {ref!r} does not "
                    f"match any real indexed FQN for pilot {pilot_key!r}"
                )
    assert failures == [], (
        "known_defects subject.refs entries that never match a real indexed FQN (a disclosure "
        "that can never surface through a live get_symbol/search_symbols call):\n" + "\n".join(failures)
    )
