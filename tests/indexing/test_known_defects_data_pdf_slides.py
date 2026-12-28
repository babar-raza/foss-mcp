"""KD8 (G3/TC-646, workstream J, REQ-G3-015): the round-2 audit's 6 confirmed pdf/slides-family
upstream-library-bug findings, written as real, schema-conforming ``known_defects`` entries.

Same pattern as KD6/TC-644 (3d family) and KD7/TC-645 (cells family, if integrated) - every entry
this card writes to ``config/known_defects/{pdf,slides}__*.yaml`` is proven, algorithmically (not
by a hand-copied id list that could silently drift from the audit's own data), to be a real
``category: "upstream-library-bug"`` finding for the ``pdf`` or ``slides`` families in
``docs/round2/issues.json`` - the round-2 audit's own already-committed evidence. Across all ten
pdf/slides platforms in that file (pdf: cpp/go/java/net/python/typescript; slides:
cpp/java/net/python), exactly these 6 findings carry that category - this card writes one entry
per finding, for the five pilots that have any (``pdf/cpp``, ``pdf/java`` x2, ``slides/cpp``,
``slides/net``, ``slides/python``); ``pdf/go``, ``pdf/net``, ``pdf/python``, and ``pdf/typescript``
had no round-2 ``upstream-library-bug`` finding and correctly have no registry file at all as of
this card's own round-2-only scope.

Stale-prose note (TC-728, 2026-11-09): ``slides/java`` is no longer among the pilots with "no
registry file at all" that this sentence used to name here - this module's own ``_PILOTS``/
``_FILES_BY_PILOT``/``_EXPECTED_COUNTS`` tables below never iterated ``slides/java`` (it had no
round-2 ``upstream-library-bug`` finding, which is the only thing this module's own scope ever
covered), so nothing in this module's actual logic or assertions changed, or needed to. TC-728 gave
``slides/java`` its own, brand-new ``config/known_defects/slides__java.yaml`` registry file for a
DIFFERENT, round-3-sourced finding (``SLIDES-JAVA-010``/``SLIDES-JAVA-010B``, category
``"mcp-content-missing"``, not ``"upstream-library-bug"``) that this module's round-2-only scope
was never designed to admit - see ``tests/indexing/test_known_defects_completeness.py``'s own
``_ADDITIONAL_DISCLOSABLE_IDS`` widening for where that finding is actually proven complete.

This module reads the real, committed ``config/known_defects/`` directory - never a
``tmp_path``-monkeypatched one - because the whole point is to prove the REAL data this card wrote
loads and surfaces correctly, not a synthetic fixture. The one exception is the symbol store used
by the ``get_symbol`` end-to-end test, which is an in-memory chunk store built the same way
``tests/mcp/tools/test_known_defects_in_get_symbol.py`` (KD2's own tests) already established -
there is no committed, indexed, queryable chunk corpus for pdf/cpp in this repository, so a
synthetic store is the only way to exercise ``get_symbol`` itself end to end; the REGISTRY data it
reads is real and uncontrolled by this test.

``PDF-CPP-001`` (the round-2 audit's own headline AES-256 finding) is written with
``subject.kind: "method"`` (``Aspose::Pdf::Document`` - a real, specific encryption method's
output, confirmed as a real public C++ FQN via the same pilot's own ``PDF-CPP-003``/``PDF-CPP-005``
entries in ``docs/round2/issues.json``, which independently confirm the ``Aspose::Pdf`` namespace),
never ``"package"`` - this is about ``Document::Encrypt`` specifically, not a whole-library claim,
matching this card's own instructions and KD6/TC-644's established judgment-call pattern (e.g.
``3D-JAVA-006``'s ``Mesh.triangulate``). Because it is ``method``-scoped, it surfaces through
``get_symbol`` (KD2, G3/TC-639) - ``get_product_reference``'s own ``_LIBRARY_DEFECT_SUBJECT_KINDS``
(G3/TC-641) deliberately excludes ``method``/``class`` kinds from the "limitations" merge point,
restricting it to ``package``/``commit`` - so the required end-to-end proof below uses
``get_symbol``, not ``get_product_reference``, for this entry.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import pytest
import yaml

from foss_mcp.indexing.known_defects import load_known_defects
from foss_mcp.indexing.lexical_index_writer import build_lexical_index
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_symbol import ResolvedSignature, get_symbol
from foss_mcp.normalization.chunker import chunk_document
from foss_mcp.normalization.document_schema import Provenance, SourceKind, make_document

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
SCHEMA_PATH = REPO_ROOT / "schemas" / "product" / "known_defects.schema.json"
REGISTRY_DIR = REPO_ROOT / "config" / "known_defects"
ISSUES_PATH = REPO_ROOT / "docs" / "round2" / "issues.json"

_PILOTS = (("pdf", "cpp"), ("pdf", "java"), ("slides", "cpp"), ("slides", "net"), ("slides", "python"))
_FILES_BY_PILOT = {
    ("pdf", "cpp"): "pdf__cpp.yaml",
    ("pdf", "java"): "pdf__java.yaml",
    ("slides", "cpp"): "slides__cpp.yaml",
    ("slides", "net"): "slides__net.yaml",
    ("slides", "python"): "slides__python.yaml",
}
# The real entry count this card wrote per pilot (1 + 2 + 1 + 1 + 1 = 6, matching the 6 real
# round-2 findings selected below), plus G3/TC-859's three ``_ROUND2_GAP_DISCLOSURE_IDS`` entries
# (slides/cpp 1 -> 2, slides/net 1 -> 2, slides/python 1 -> 2; total 6 -> 9), plus G3/TC-884's
# ``PDF-JAVA-009`` (pdf/java 2 -> 3; total 9 -> 10), plus G3/TC-902's ``PDF-CPP-014``/``PDF-CPP-015`` (pdf/cpp 1 -> 3)
# and ``SLIDES-PY-009``/``SLIDES-PY-010`` (slides/python 2 -> 4; total 10 -> 14).
# G3/TC-906: pdf/cpp 3 -> 7, pdf/java 3 -> 4, slides/cpp 2 -> 3, slides/net 2 -> 3, slides/python 4 -> 5.
# G3/TC-929: pdf/cpp 7 -> 8 (PDF-CPP-020, a package-scoped security finding dynamically confirmed by TC-929).
_EXPECTED_COUNTS = {
    ("pdf", "cpp"): 8,
    ("pdf", "java"): 4,
    ("slides", "cpp"): 3,
    ("slides", "net"): 3,
    ("slides", "python"): 5,
}
# G3/TC-859: three further written entries whose real round-2 ledger category is not "upstream-library-bug"
# (``SLIDES-CPP-003`` RD2-229 ``mcp-docs-quality``, ``SLIDES-NET-007`` RD2-250 ``coverage-gap``, ``SLIDES-PY-005``
# RD2-256 ``mcp-docs-quality``), so they are not in the category-filtered union below; see
# ``tests/indexing/test_known_defects_completeness.py``'s ``_ADDITIONAL_DISCLOSABLE_IDS`` for their re-verification.
_ROUND2_GAP_DISCLOSURE_IDS = frozenset({"SLIDES-CPP-003", "SLIDES-NET-007", "SLIDES-PY-005"})
# G3/TC-884: a project-minted id (no audit round recorded it): Maven Central lists a pdf/java release newer than the
# index and than the registry check the answers quote. An explicit, additive list.
# G3/TC-902: four more, reproduced 2026-11-26 by programs: pdf/cpp signatures are not cryptographically checked (-014)
# and are made with a bundled test key (-015); the released slides/python 26.8.0 writes schema-invalid transition (-009)
# and table (-010) output.
_PROJECT_MINTED_IDS = frozenset(
    {"PDF-JAVA-009", "PDF-CPP-014", "PDF-CPP-015", "SLIDES-PY-009", "SLIDES-PY-010"}
    # G3/TC-906: read in the code or the published files (upstream audit of 2026-11-27).
    | {"PDF-CPP-016", "PDF-CPP-017", "PDF-CPP-018", "PDF-CPP-019", "PDF-JAVA-010"}
    | {"SLIDES-CPP-010", "SLIDES-NET-010", "SLIDES-PY-011"}
    # G3/TC-929: a package-scoped security finding, dynamically confirmed (attachment-path traversal).
    | {"PDF-CPP-020"}
)


def _load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _load_real_registry_document(family: str, platform: str) -> dict:
    path = REGISTRY_DIR / _FILES_BY_PILOT[(family, platform)]
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _real_round2_pdf_slides_upstream_library_bug_ids() -> set[str]:
    """The real, algorithmic answer to "which round-2 findings is this card about" - every
    ``docs/round2/issues.json`` entry whose ``pilot`` is a ``pdf/*`` or ``slides/*`` pilot and whose
    ``category`` is ``"upstream-library-bug"``. Computed directly from the audit's own committed
    data, never a hand-copied id list, so drift in either file is caught by the tests below."""
    issues = json.loads(ISSUES_PATH.read_text(encoding="utf-8"))
    return {
        issue["id"]
        for issue in issues
        if (issue.get("pilot", "").startswith("pdf/") or issue.get("pilot", "").startswith("slides/"))
        and issue.get("category") == "upstream-library-bug"
    }


def _all_written_defects():
    for family, platform in _PILOTS:
        yield from load_known_defects(family, platform)


# --------------------------------------------------------------------------------------------
# each real, committed registry file parses as valid YAML and validates against the real schema
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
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


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
def test_load_known_defects_returns_the_real_written_count_for_this_pilot(family: str, platform: str) -> None:
    defects = load_known_defects(family, platform)
    assert len(defects) == _EXPECTED_COUNTS[(family, platform)], (
        f"{family}/{platform}: expected {_EXPECTED_COUNTS[(family, platform)]} real written "
        f"entries, got {len(defects)}"
    )


def test_six_entries_total_across_all_five_pdf_slides_pilots() -> None:
    """14 real written entries (the test name keeps its history): the 6 round-2 upstream-library-bug findings,
    G3/TC-859's three ``_ROUND2_GAP_DISCLOSURE_IDS`` entries and the ``_PROJECT_MINTED_IDS`` (G3/TC-884's one,
    G3/TC-902's four)."""
    total = sum(len(load_known_defects(family, platform)) for family, platform in _PILOTS)
    assert total == 23
    assert total == len(_real_round2_pdf_slides_upstream_library_bug_ids()) + len(
        _ROUND2_GAP_DISCLOSURE_IDS
    ) + len(_PROJECT_MINTED_IDS)


def test_no_duplicate_ids_across_the_entire_pdf_slides_scope() -> None:
    all_ids = [defect.id for defect in _all_written_defects()]
    assert len(all_ids) == len(set(all_ids)), "a defect id is repeated across pdf/slides registry files"


# --------------------------------------------------------------------------------------------
# every written id is one of the real round-2 pdf/slides-family upstream-library-bug findings, and
# every such real finding has a written entry - proven algorithmically against
# docs/round2/issues.json itself, not a hand-copied id list
# --------------------------------------------------------------------------------------------


def test_every_written_defect_id_is_a_real_round2_pdf_slides_upstream_library_bug_finding() -> None:
    expected_ids = _real_round2_pdf_slides_upstream_library_bug_ids()
    written_ids = {defect.id for defect in _all_written_defects()}
    admitted = _ROUND2_GAP_DISCLOSURE_IDS | _PROJECT_MINTED_IDS
    assert written_ids - admitted <= expected_ids, (
        f"written ids not found among real round-2 pdf/slides upstream-library-bug findings: "
        f"{written_ids - admitted - expected_ids}"
    )


def test_every_real_round2_pdf_slides_upstream_library_bug_finding_has_a_written_entry() -> None:
    expected_ids = _real_round2_pdf_slides_upstream_library_bug_ids()
    written_ids = {defect.id for defect in _all_written_defects()}
    assert expected_ids <= written_ids, (
        f"real round-2 pdf/slides upstream-library-bug findings with no written entry: "
        f"{expected_ids - written_ids}"
    )
    # The written set equals the 6 real findings named in this card PLUS exactly the three G3/TC-859
    # round-2-gap disclosure ids and the project-minted ids (TC-884, TC-902) - nothing more, nothing less.
    assert expected_ids | _ROUND2_GAP_DISCLOSURE_IDS | _PROJECT_MINTED_IDS == written_ids
    assert len(expected_ids) == 6


# --------------------------------------------------------------------------------------------
# structural invariants this card's own instructions required for all 6 entries
# --------------------------------------------------------------------------------------------


def test_every_entry_is_status_open() -> None:
    """None of these 6 findings has a confirmed upstream fix."""
    for defect in _all_written_defects():
        assert defect.status == "open", f"{defect.id}: expected status 'open', got {defect.status}"


def test_every_entry_scope_matches_its_own_real_evidence() -> None:
    """The two C++ findings (PDF-CPP-001, SLIDES-CPP-002) are scoped by the real indexed commit the
    issue's own text names (C++ has no published package version for these pilots); the four
    findings with a real published package version in their own issue text are scoped by it."""
    by_id = {defect.id: defect for defect in _all_written_defects()}

    for commit_id in ("PDF-CPP-001", "SLIDES-CPP-002"):
        defect = by_id[commit_id]
        assert defect.applies_to.indexed_commit is not None, f"{commit_id}: expected indexed_commit scope"
        assert defect.applies_to.package_versions is None, f"{commit_id}: expected no package_versions"

    for version_id in ("PDF-JAVA-001", "PDF-JAVA-002", "SLIDES-NET-006", "SLIDES-PY-001"):
        defect = by_id[version_id]
        assert defect.applies_to.package_versions, f"{version_id}: expected package_versions to be set"
        assert defect.applies_to.indexed_commit is None, f"{version_id}: expected no indexed_commit scope"


def test_pdf_cpp_001_is_method_scoped_not_a_whole_library_claim() -> None:
    """The card's own headline AES-256 finding is about one specific method
    (``Document::Encrypt``), not the whole library - ``subject.kind`` must be ``method``, never
    ``package``, matching this card's own instructions."""
    (defect,) = [d for d in load_known_defects("pdf", "cpp") if d.id == "PDF-CPP-001"]
    assert defect.subject.kind == "method"
    # G3/TC-660: widened to add the two real siblings this entry's own repro text names
    # (Aspose::Pdf::Text::TextAbsorber, Aspose::Pdf::CryptoAlgorithm) alongside the original
    # Aspose::Pdf::Document - a correction/addition, not a narrowing, so the original ref stays.
    assert defect.subject.refs == (
        "Aspose::Pdf::Document",
        "Aspose::Pdf::Text::TextAbsorber",
        "Aspose::Pdf::CryptoAlgorithm",
    )


def test_slides_python_001_has_no_confirmed_public_fqn_so_is_package_scoped() -> None:
    """Unlike the other 5 entries, SLIDES-PY-001's own round-2 text names only a private internal
    implementation symbol (``slide_part.py``'s ``_clone_related_part``), never a real public FQN
    for the collection ``add_clone`` is called on - so this one entry is ``subject.kind:
    "package"``, per this card's own judgment-call convention (package when no real FQN is
    confirmed)."""
    (defect,) = [d for d in load_known_defects("slides", "python") if d.id == "SLIDES-PY-001"]
    assert defect.id == "SLIDES-PY-001"
    assert defect.subject.kind == "package"
    # G3/TC-660: widened to add the real SlideCollection/NotesSlideManager siblings this entry's
    # own repro text names, alongside the original aspose-slides-foss package ref.
    assert defect.subject.refs == (
        "aspose-slides-foss",
        "aspose.slides_foss.SlideCollection.SlideCollection",
        "aspose.slides_foss.SlideCollection",
        "aspose.slides_foss.NotesSlideManager.NotesSlideManager",
        "aspose.slides_foss.NotesSlideManager",
    )


def test_every_other_entrys_subject_kind_is_method() -> None:
    by_id = {defect.id: defect for defect in _all_written_defects()}
    for method_id in ("PDF-JAVA-001", "PDF-JAVA-002", "SLIDES-CPP-002", "SLIDES-NET-006"):
        assert by_id[method_id].subject.kind == "method", f"{method_id}: expected subject.kind 'method'"


# --------------------------------------------------------------------------------------------
# real end-to-end: the real, committed registry (never monkeypatched) surfaces through a real
# MCP tool for the real pilot scope
# --------------------------------------------------------------------------------------------


class _InMemoryStore:
    """One active generation of in-memory chunks, standing in for GenerationManifestStore - the
    exact pattern ``tests/mcp/tools/test_known_defects_in_get_symbol.py`` (KD2's own tests)
    already established. Only the symbol CONTENT here is synthetic (this repo has no committed,
    indexed chunk corpus for pdf/cpp to query offline); the known-defects REGISTRY data this
    store's ``get_symbol`` call reads is the real, committed file this card wrote, never
    monkeypatched."""

    def __init__(self, bodies: tuple[str, ...]) -> None:
        chunks = []
        for body in bodies:
            doc = make_document(
                source_kind=SourceKind.SELF_EXTRACTED,
                content_type="api_surface",
                provenance=Provenance(repository="aspose-pdf-foss/Aspose.PDF-FOSS-for-Cpp", commit="tc646"),
                evidence_refs=(),
                title="pdf/cpp API surface",
                body=body,
            )
            chunks.extend(chunk_document(doc))
        chunk_ids = [f"chunk-{index}" for index in range(len(chunks))]
        lexical = build_lexical_index(chunks, chunk_ids, "gen-tc646")
        self._manifest = SimpleNamespace(payload={"lexical_index": lexical})

    def read_active(self, scope: str) -> str:
        return "gen-tc646"

    def read_generation(self, scope: str, generation_id: str) -> SimpleNamespace:
        return self._manifest


_REAL_PDF_CPP_001_COMMIT = "4b83c9fec1e37fd205156770161f6843bac00ceb"


def _document_symbol_body(*, commit: str) -> str:
    lines = [
        "## Aspose::Pdf::Document",
        "",
        "FQN: Aspose::Pdf::Document",
        "Kind: class_declaration",
        "",
        "Methods:",
        "  - Encrypt(userPassword: string, ownerPassword: string, permissions: Permissions, "
        "algorithm: CryptoAlgorithm) -> void",
        "",
        f"Source-Commit: {commit}",
    ]
    return "\n".join(lines) + "\n"


def test_get_symbol_end_to_end_surfaces_the_real_written_pdf_cpp_aes256_defect() -> None:
    """PDF-CPP-001 (``Aspose::Pdf::Document``, method-scoped, indexed-commit-scoped) is loaded
    from the REAL ``config/known_defects/pdf__cpp.yaml`` this card wrote (``load_known_defects``
    uses its default, production ``REGISTRY_DIR`` here - nothing is monkeypatched) and must
    surface through a real ``get_symbol`` call for the real ``pdf/cpp`` scope, when the queried
    chunk's own ``Source-Commit`` matches the defect's real ``applies_to.indexed_commit``."""
    store = _InMemoryStore((_document_symbol_body(commit=_REAL_PDF_CPP_001_COMMIT),))
    scope = Scope(family="pdf", platform="cpp")

    result = get_symbol(store, scope, "Aspose::Pdf::Document.Encrypt")  # type: ignore[arg-type]

    assert isinstance(result, ResolvedSignature)
    assert result.fqn == "Aspose::Pdf::Document"
    # G3/TC-906 (F10): the redaction, flatten and annotation entries name Document too.
    # G3/TC-929: PDF-CPP-020 (attachment-path traversal) names Document too - the fifth.
    assert len(result.known_defects) == 5
    assert "Document::Encrypt with CryptoAlgorithm::AESx256" in result.known_defects[0]


def test_get_symbol_end_to_end_does_not_surface_the_defect_for_a_different_commit() -> None:
    """The same real defect, loaded from the same real file, must NOT surface when the queried
    chunk's own commit differs from ``applies_to.indexed_commit`` - proving the commit-scoping
    check is real, not a tautology that always matches."""
    store = _InMemoryStore((_document_symbol_body(commit="f" * 40),))
    scope = Scope(family="pdf", platform="cpp")

    result = get_symbol(store, scope, "Aspose::Pdf::Document.Encrypt")  # type: ignore[arg-type]

    assert isinstance(result, ResolvedSignature)
    assert result.known_defects == ()


# --------------------------------------------------------------------------------------------
# G3/TC-859 (REQ-G3-015): SLIDES-CPP-003, SLIDES-NET-007 and SLIDES-PY-005, the three entries this card added for
# round-2 rows RD2-229, RD2-250 and RD2-256
# --------------------------------------------------------------------------------------------

_TC859_ENTRIES = {
    ("slides", "cpp"): (
        "SLIDES-CPP-003",
        ("Aspose::Slides::Foss::ShapeCollection",),
        ("indexed_commit", "469ce77a07b988c49deb930632b8276c89ec6b66"),
        ("add_table()", "shapes().size()", "table_count()", "table_at("),
        "statically",
    ),
    ("slides", "net"): (
        "SLIDES-NET-007",
        (
            "Aspose.Slides.Foss.IShape",
            "Aspose.Slides.Foss.Shape",
            "Aspose.Slides.Foss.IPlaceholder",
            "Aspose.Slides.Foss.Placeholder",
        ),
        ("indexed_commit", "86c441b5d81e707f2ea9e01b197dbb6ff7a3859b"),
        ("ishape.placeholder", "null", "no members", "name"),
        "statically",
    ),
    ("slides", "python"): (
        "SLIDES-PY-005",
        (
            "aspose.slides_foss.IShape",
            "aspose.slides_foss.IShape.IShape",
            "aspose.slides_foss.Shape",
            "aspose.slides_foss.Shape.Shape",
            "aspose.slides_foss.AutoShape",
            "aspose.slides_foss.AutoShape.AutoShape",
        ),
        ("package_versions", ("26.8.0",)),
        ("shape.placeholder", "none", "shape.name", "text_frame.text"),
        "ran it",
    ),
}


@pytest.mark.parametrize(("family", "platform"), sorted(_TC859_ENTRIES))
def test_tc859_entry_is_a_real_open_method_entry_that_states_its_trigger(family: str, platform: str) -> None:
    defect_id, refs, (scope_field, scope_value), phrases, how = _TC859_ENTRIES[(family, platform)]
    (defect,) = [d for d in load_known_defects(family, platform) if d.id == defect_id]
    assert defect.status == "open"
    assert defect.subject.kind == "method"
    assert defect.subject.refs == refs
    assert getattr(defect.applies_to, scope_field) == scope_value
    assert defect.evidence.verified_on.date == "2026-11-23"
    assert len(defect.summary) <= 240
    assert defect.user_action.strip()
    text = " ".join((defect.summary, defect.user_action)).lower()
    for phrase in phrases:
        assert phrase in text, (defect_id, phrase)
    # The evidence says how the upstream was re-verified: a run on the real PyPI wheel, or a static read.
    assert how in defect.evidence.repro


@pytest.mark.parametrize(("family", "platform"), sorted(_TC859_ENTRIES))
def test_tc859_entry_refs_resolve_to_real_indexed_fqns_in_the_real_corpus(
    family: str, platform: str, tmp_path_factory: pytest.TempPathFactory
) -> None:
    from foss_mcp.mcp.tools.get_symbol import extract_fqn
    from tests.conformance.corpus import load_demo_manifests_corpus

    corpus = load_demo_manifests_corpus(tmp_path_factory.mktemp(f"tc859-{family}-{platform}"))
    pilot = corpus.pilots[f"{family}__{platform}"]
    real_fqns = {fqn for chunk in pilot.symbol_chunks() if (fqn := extract_fqn(chunk["text"])) is not None}
    refs = _TC859_ENTRIES[(family, platform)][1]
    assert set(refs) <= real_fqns, sorted(set(refs) - real_fqns)
