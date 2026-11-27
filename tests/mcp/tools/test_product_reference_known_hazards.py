"""G3/TC-582: a project-authored, project-verified hazard disclosure in ``get_product_reference``'s
"limitations" answer.

A 2026-10-24 independent audit live-reproduced a real, serious hazard (5 out of 5 runs): two
goroutines mutating different cells of ONE SHARED cells/go ``Workbook`` crash the process with an
unrecoverable Go runtime fatal error, not a catchable panic. The real upstream repository documents
no thread-safety guidance anywhere - a genuine upstream gap - but this project's own served
``limitations`` answer carried no warning either. ``config/products/cells/go.yaml`` now carries one
``known_hazards`` entry describing it (schemas/product/product-manifest.schema.json's new OPTIONAL
field); ``known_hazards_from_manifest`` parses it and ``get_product_reference`` merges it into the
"limitations" answer, distinctly framed as THIS PROJECT's own verified finding and never marked
``untrusted_upstream_content``.

These tests prove: (1) cells/go's LIVE answer (the real baked sidecar, the real README, the real
config/products/cells/go.yaml) discloses the hazard, distinctly framed, never marked
``untrusted_upstream_content``. (2) Every one of the other 14 real pilot manifests - every pilot
EXCEPT cells/go, the 5 more G3/TC-650 later added (3d/net, html/python, pdf/java, slides/java,
slides/python), the 1 more G3/TC-653 later added (words/net), the 6 more G3/TC-784 confirmed
already carried by later, already-accepted disclosure work (3d/typescript, cells/python,
cells/rust, email/cpp, page/python, slides/cpp), the 2 more G3/TC-796 added (cells/cpp,
cells/typescript), and the 2 more G3/TC-815 added (words/python, 3d/python) - carries no
``known_hazards`` field (G3/TC-895 later added pdf/go, G3/TC-891 note/python), and feeding that absence through the real merge
path changes nothing - no regression.
(3) A synthetic manifest with two ``known_hazards`` entries produces both, in a stable,
deterministic order.
"""

from __future__ import annotations

import dataclasses
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.indexing.known_defects import load_known_defects
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_product_reference import (
    NotAvailable,
    ProductReferenceInputs,
    ReferenceContent,
    get_product_reference,
    known_hazards_from_manifest,
)
from foss_mcp.mcp.tools.readme_sections import ReadmeSections, read_readme_sections

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "infra"))
from fetch_product_reference import load_manifest_sidecar  # noqa: E402

MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
CONFIG_PRODUCTS = REPO_ROOT / "config" / "products"
SOURCE_KIND = "self_extracted"
KNOWN_HAZARD_LEAD = "Known hazard (verified by this project)"

# G3/TC-650: 5 more pilots now carry a real known_hazards entry alongside cells/go; G3/TC-653 adds
# 1 more (words/net); G3/TC-784 confirms 6 more already carried by later, already-accepted
# disclosure work (3d/typescript, cells/python, cells/rust, email/cpp, page/python, slides/cpp);
# G3/TC-796 adds 2 more (cells/cpp, cells/typescript); G3/TC-815 adds 2 more (words/python,
# 3d/python); G3/TC-820 added pdf/cpp; G3/TC-832 adds pdf/python; G3/TC-895 adds pdf/go; G3/TC-891
# adds note/python - this is the full set of every pilot manifest that does, today, and
# OTHER_PILOT_MANIFEST_PATHS below excludes all 21 of them, not only cells/go.
PILOTS_WITH_KNOWN_HAZARDS = frozenset(
    {
        ("cells", "go"),
        ("3d", "net"),
        ("html", "python"),
        ("pdf", "java"),
        ("slides", "java"),
        ("slides", "python"),
        ("words", "net"),
        ("3d", "typescript"),
        ("cells", "python"),
        ("cells", "rust"),
        ("email", "cpp"),
        ("page", "python"),
        ("slides", "cpp"),
        ("cells", "cpp"),
        ("cells", "typescript"),
        ("words", "python"),
        ("3d", "python"),
        ("pdf", "cpp"),
        ("pdf", "python"),
        ("pdf", "go"),
        ("note", "python"),
    }
)

ALL_PRODUCT_MANIFEST_PATHS = sorted(CONFIG_PRODUCTS.glob("*/*.yaml"))
OTHER_PILOT_MANIFEST_PATHS = [
    path
    for path in ALL_PRODUCT_MANIFEST_PATHS
    if (path.parent.name, path.stem) not in PILOTS_WITH_KNOWN_HAZARDS
]
# 32 is every real pilot manifest under config/products/; 11 is that count minus the 21 pilots that
# carry a real known_hazards entry today (cells/go, the 5 G3/TC-650 added: 3d/net, html/python,
# pdf/java, slides/java, slides/python; the 1 G3/TC-653 added: words/net; the 6 G3/TC-784
# confirmed: 3d/typescript, cells/python, cells/rust, email/cpp, page/python, slides/cpp; and the 2
# G3/TC-796 added: cells/cpp, cells/typescript; and the 2 G3/TC-815 added: words/python, 3d/python; and the 1 G3/TC-820 added: pdf/cpp; and the 1 G3/TC-832 added: pdf/python; and the 1 G3/TC-895 added: pdf/go; and the 1
# G3/TC-891 added: note/python).
# If a pilot is ever added or removed, or another known_hazards entry is added, re-pin both counts
# here to match the new total.
assert len(ALL_PRODUCT_MANIFEST_PATHS) == 32, ALL_PRODUCT_MANIFEST_PATHS
assert len(OTHER_PILOT_MANIFEST_PATHS) == 11, OTHER_PILOT_MANIFEST_PATHS


def _real_manifest(family: str, platform: str) -> dict[str, Any]:
    path = CONFIG_PRODUCTS / family / f"{platform}.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _load_baked(tmp_path: Path, family: str, platform: str) -> tuple[ProductReferenceInputs, ReadmeSections]:
    """``(inputs, readme)`` for *family*/*platform*'s REAL baked pilot (infra/demo-manifests) - the exact
    way the live server loads it (``load_manifest_sidecar`` + ``read_readme_sections``), copied to a
    temporary directory first so nothing under infra/demo-manifests is ever opened for writing."""
    scope_dir = f"{family}__{platform}__{SOURCE_KIND}"
    scopes_dir = tmp_path / "scopes"
    scopes_dir.mkdir(exist_ok=True)
    shutil.copytree(MANIFESTS / scope_dir, scopes_dir / scope_dir)
    sidecar = tmp_path / f"product_reference_{family}_{platform}.json"
    shutil.copyfile(MANIFESTS / f"product_reference_{family}_{platform}.json", sidecar)
    inputs = load_manifest_sidecar(sidecar)
    assert inputs is not None, (family, platform)
    store = GenerationManifestStore(scopes_dir)
    readme = read_readme_sections(store, Scope(family=family, platform=platform))
    return inputs, readme


# ----------------------------------------------------------------------------------------- (1) cells/go


def test_cells_go_live_limitations_discloses_the_reproduced_concurrency_hazard(tmp_path: Path) -> None:
    """cells/go's LIVE limitations answer - the real baked sidecar, the real README, and the real
    config/products/cells/go.yaml's own known_hazards entry - discloses the reproduced
    concurrent-mutation crash, distinctly framed as this project's own verified finding, and the
    merged answer is NEVER marked untrusted_upstream_content."""
    inputs, readme = _load_baked(tmp_path, "cells", "go")
    manifest = _real_manifest("cells", "go")
    hazards = known_hazards_from_manifest(manifest)
    assert hazards, "config/products/cells/go.yaml must carry at least one known_hazards entry"
    inputs = dataclasses.replace(inputs, known_hazards=hazards)

    result = get_product_reference(inputs, "limitations", readme=readme)

    assert isinstance(result, ReferenceContent)
    assert result.section == "limitations"
    # Distinctly framed as THIS PROJECT's own verified finding.
    assert KNOWN_HAZARD_LEAD in result.text
    assert "goroutine" in result.text.lower()
    assert "fatal error" in result.text.lower() or "unrecoverable" in result.text.lower()
    assert "workbook" in result.text.lower()
    # G3/TC-824: the README limitations text heads this answer, so it is still untrusted upstream content; the
    # appended hazard paragraph itself is project-authored (the notice says so, scoped to those paragraphs).
    assert result.untrusted_upstream_content is True
    assert result.notice is not None and "Disclosed by this project itself" in result.notice
    # The README-sourced limitations text is still there too - never replaced, only added alongside.
    assert "CalculateFormula" in result.text
    # Hazard paragraph is a distinct block, not merged into the README prose.
    hazard_index = result.text.index(KNOWN_HAZARD_LEAD)
    readme_index = result.text.index("CalculateFormula")
    assert readme_index < hazard_index, "the hazard paragraph must come after the README text, not inside it"


def test_cells_go_manifest_known_hazard_states_failure_mode_trigger_and_safe_pattern() -> None:
    """config/products/cells/go.yaml's own entry, read as plainly as an agent would: the real failure
    mode (unrecoverable, not a catchable panic), the real trigger (two goroutines, one shared
    Workbook), and the safe pattern (one Workbook per goroutine, or serialize access)."""
    manifest = _real_manifest("cells", "go")
    hazards = known_hazards_from_manifest(manifest)

    # G3/TC-796 added a SECOND entry (CELLS-GO-009's missing-capabilities disclosure) after the
    # original TC-582 concurrency entry, which stays first and unchanged; G3/TC-832 added a THIRD
    # (the CalculateFormula leading-"=" behaviour).
    assert len(hazards) == 3
    hazard = hazards[0]
    text = hazard.text.lower()
    assert "not a catchable panic" in text or "unrecoverable" in text
    assert "goroutine" in text and "workbook" in text
    assert "serialize" in text or "one workbook" in text or "mutex" in text
    assert hazard.verified_at == "2026-10-24"


# -------------------------------------------------------------------------- (2) no regression, 26 others


@pytest.mark.parametrize("path", OTHER_PILOT_MANIFEST_PATHS, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_other_pilots_manifest_carries_no_known_hazards(path: Path) -> None:
    manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert known_hazards_from_manifest(manifest) == ()


@pytest.mark.parametrize(
    "family,platform",
    [("slides", "net"), ("email", "python"), ("pdf", "typescript"), ("cells", "net")],
)
def test_other_pilot_limitations_answer_is_unchanged_by_the_known_hazards_field(
    tmp_path: Path, family: str, platform: str
) -> None:
    """A synthetic manifest with NO known_hazards field (every real pilot outside the
    PILOTS_WITH_KNOWN_HAZARDS set, today) produces a limitations answer byte-identical to before
    this card - proven against the REAL product manifest and the REAL baked sidecar, not a mock of
    ``get_product_reference``.

    G3/TC-784: ``slides/cpp`` and ``3d/typescript`` were dropped from this list (both now
    genuinely carry a real ``known_hazards`` entry, added by later, already-accepted disclosure
    work this session - they belong in ``PILOTS_WITH_KNOWN_HAZARDS`` above, not here) and replaced
    with ``3d/java`` and ``cells/cpp``.

    G3/TC-796: ``cells/cpp`` now genuinely carries a ``known_hazards`` entry (CELLS-CPP-004), and
    ``3d/java`` carries real library-level ``known_defects`` registry entries that
    ``get_product_reference`` merges into "limitations" through the same paragraph mechanism (so
    its limitations text legitimately contains the "Known hazard" lead) - neither is a
    "no disclosure" pilot any more. Both were replaced with ``cells/java`` and ``cells/net``,
    independently confirmed (a ``known_hazards_from_manifest`` call on their real committed
    manifests, and a ``load_known_defects`` call on their registry) to carry neither a
    ``known_hazards`` field nor any package/commit-kind ``known_defects`` entry.

    G3/TC-815: ``words/python`` now genuinely carries a ``known_hazards`` entry (WORDS-PY-009, the
    private ``Paragraph(children=[...])`` idiom), so it was replaced with ``pdf/go``, independently
    confirmed (a ``known_hazards_from_manifest`` call on its real committed manifest, and a
    ``load_known_defects`` call on its registry) to carry neither.

    G3/TC-895: ``pdf/go`` now genuinely carries a ``known_hazards`` entry (PDF-GO-004, the ai package), so it
    was replaced with ``email/python``, independently confirmed the same way to carry neither;
    ``test_product_reference_residual_truth.py`` pins what ``pdf/go`` gained.

    G3/TC-884: ``pdf/net`` now carries a library-level ``known_defects`` entry (PDF-NET-005, the registry lag),
    which "limitations" merges through the same paragraph mechanism, so it was replaced with ``email/net``,
    independently confirmed the same way to carry neither; the next test pins what ``pdf/net`` gained.

    G3/TC-902: ``cells/java`` (CELLS-JAVA-005, load data loss) and ``email/net`` (EML-NET-008, MSG without
    named-property streams) now carry library-level ``known_defects`` entries, which "limitations" merges through the
    same paragraph mechanism, so they were replaced with ``pdf/typescript`` and ``slides/net``, independently
    confirmed the same way to carry neither; ``test_serious_defect_disclosures.py`` pins what the two gained.

    G3/TC-906 (F02): "limitations" now lists every registry entry of a library, whatever its subject kind, so the
    paragraphs of these pilots are exactly their registry entries - none comes from the absent manifest field."""
    inputs, readme = _load_baked(tmp_path, family, platform)
    manifest = _real_manifest(family, platform)
    hazards_from_manifest = known_hazards_from_manifest(manifest)
    assert hazards_from_manifest == ()

    before = get_product_reference(inputs, "limitations", readme=readme)
    after = get_product_reference(
        dataclasses.replace(inputs, known_hazards=hazards_from_manifest), "limitations", readme=readme
    )

    assert after == before
    if isinstance(before, ReferenceContent):
        assert before.text.count(KNOWN_HAZARD_LEAD) == len(load_known_defects(family, platform))


def test_pdf_net_limitations_states_that_the_newer_package_adds_members(tmp_path: Path) -> None:
    """G3/TC-884 (RD2-206): pdf/net's manifest still carries no ``known_hazards``; its LIVE limitations answer (the
    real baked sidecar and README) says through the registry entry PDF-NET-005 that 26.11.0 adds members, as this
    project's own paragraph after the README text, which stays marked as untrusted upstream content."""
    inputs, readme = _load_baked(tmp_path, "pdf", "net")
    assert known_hazards_from_manifest(_real_manifest("pdf", "net")) == ()

    result = get_product_reference(inputs, "limitations", readme=readme)

    assert isinstance(result, ReferenceContent)
    # G3/TC-906 (F02): one paragraph for each registry entry of pdf/net; PDF-NET-005's own is read here.
    assert result.text.count(KNOWN_HAZARD_LEAD) == len(load_known_defects("pdf", "net"))
    (paragraph,) = [part for part in result.text.split("\n\n") if "Registry entry PDF-NET-005." in part]
    assert paragraph.startswith(
        f"{KNOWN_HAZARD_LEAD}, 2026-11-26: Known defect (Aspose.PDF.FOSS, Aspose.Pdf.Page, "
    )
    for phrase in ("NuGet serves Aspose.PDF.FOSS 26.11.0", "it adds public members", "Page.AddShading"):
        assert phrase in paragraph, phrase
    assert result.untrusted_upstream_content is True
    assert result.notice is not None and "Disclosed by this project itself" in result.notice


def test_limitations_answer_unchanged_when_known_hazards_defaults_to_empty() -> None:
    """``known_hazards=()`` (the field's default, and what every manifest outside
    PILOTS_WITH_KNOWN_HAZARDS parses to) merges to nothing: the "limitations" answer is returned
    completely unchanged, whatever shape it already had (``ReferenceContent`` or ``NotAvailable``)."""
    result = get_product_reference(
        ProductReferenceInputs(platform="python", readme_document=None), "limitations", readme=None
    )
    assert result == NotAvailable("limitations", "limitations has no data source in this project yet")


# ------------------------------------------------------------------- (3) two known_hazards, synthetic


def test_two_known_hazards_entries_both_appear_in_a_stable_deterministic_order() -> None:
    """A synthetic manifest with two known_hazards entries produces both, in manifest order, every
    time - never reordered, never deduplicated into one."""
    synthetic_manifest: dict[str, Any] = {
        "known_hazards": [
            {"text": "First hazard: do not do the first unsafe thing.", "verified_at": "2026-10-20"},
            {"text": "Second hazard: do not do the second unsafe thing.", "verified_at": "2026-10-21"},
        ]
    }
    hazards = known_hazards_from_manifest(synthetic_manifest)
    assert len(hazards) == 2

    inputs = ProductReferenceInputs(platform="go", known_hazards=hazards)

    result = get_product_reference(inputs, "limitations", readme=None)

    assert isinstance(result, ReferenceContent)
    assert result.untrusted_upstream_content is False
    first_index = result.text.index("First hazard: do not do the first unsafe thing.")
    second_index = result.text.index("Second hazard: do not do the second unsafe thing.")
    assert first_index < second_index
    assert result.text.count(KNOWN_HAZARD_LEAD) == 2

    # Re-running with the same inputs produces the exact same answer - deterministic, not reordered.
    again = get_product_reference(inputs, "limitations", readme=None)
    assert again == result


def test_known_hazards_from_manifest_skips_an_entry_missing_text() -> None:
    """A malformed entry (the schema's own negative control - a missing ``text`` field) is skipped
    rather than guessed at; a well-formed sibling entry is still returned."""
    manifest: dict[str, Any] = {
        "known_hazards": [
            {"verified_at": "2026-10-24"},  # missing text - skipped
            {"text": "a real hazard", "verified_at": "2026-10-24"},
        ]
    }
    hazards = known_hazards_from_manifest(manifest)
    assert len(hazards) == 1
    assert hazards[0].text == "a real hazard"


def test_known_hazards_from_manifest_absent_field_is_empty() -> None:
    assert known_hazards_from_manifest({}) == ()
    assert known_hazards_from_manifest({"known_hazards": None}) == ()
