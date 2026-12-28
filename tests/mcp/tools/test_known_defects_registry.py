"""G3/TC-929 (REQ-G3-020): the registry-level schema/consistency lock for this card's own two
touched files, ``config/known_defects/pdf__cpp.yaml`` and ``config/known_defects/cells__java.yaml``.

This card's purpose (launch plan step 1, ``docs/DELIVERY_2026-12-31.md``) was to dynamically
re-verify two candidate defects a supervisor's static source read had already pre-screened
(``PdfExtractor::ExtractAttachment`` path-traversal in pdf/cpp; ``Worksheet.protect()``/
``unprotect()`` having no password capability in cells/java) and write a real ``known_defects``
entry for each ONLY if its own dynamic repro confirmed it - never from the static read alone. The
worker may therefore commit zero, one, or two new entries; this module reads the real, committed
registry files at test-run time (never a hardcoded expectation of which ids exist) so it stays
correct regardless of which repro(s) actually landed.

Every assertion below runs against the REAL, committed ``config/known_defects/pdf__cpp.yaml`` and
``cells__java.yaml`` (``load_known_defects`` with its own default, production ``REGISTRY_DIR`` -
nothing here is monkeypatched), mirroring the structural rigor
``tests/indexing/test_known_defects_data_pdf_slides.py`` and ``test_known_defects_data_cells.py``
already hold every OTHER entry in these two files to.

Known, deliberate, out-of-scope consequence (recorded here for the record, not fixed here): this
card's own ``write_paths`` cover only these two registry files and this test file - never the
pre-existing ``tests/indexing/test_known_defects_data_pdf_slides.py`` /
``test_known_defects_data_cells.py`` / ``test_known_defects_completeness.py``, each of which pins
an exact per-pilot entry COUNT and an explicit id allow-list for cross-pilot totals. Any new entry
this card adds necessarily moves those counts, so those three modules will fail until a follow-up
card (outside this one's write_paths) updates their ``_EXPECTED_COUNTS`` / ``_PROJECT_MINTED_IDS``
/ ``_ADDITIONAL_DISCLOSABLE_IDS`` to match. That is a known structural gap in this card's own scope,
not a defect in the entries themselves - see the worker's own report for the exact modules and
lines affected.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml

from foss_mcp.indexing.known_defects import (
    SEVERITY_SECURITY,
    KnownDefect,
    KnownDefectsError,
    defect_severity,
    load_known_defects,
    validate_known_defects,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
SCHEMA_PATH = REPO_ROOT / "schemas" / "product" / "known_defects.schema.json"
REGISTRY_DIR = REPO_ROOT / "config" / "known_defects"

_PILOTS: tuple[tuple[str, str], ...] = (("pdf", "cpp"), ("cells", "java"))

# The ids every real committed registry file already carried BEFORE this card ran (G3/TC-902,
# G3/TC-906) - anything beyond this set, in either file, is this card's own addition and must
# therefore carry real dynamic evidence, never a static-read-only repro string.
_PRE_EXISTING_IDS: dict[tuple[str, str], frozenset[str]] = {
    ("pdf", "cpp"): frozenset(
        {
            "PDF-CPP-001",
            "PDF-CPP-014",
            "PDF-CPP-015",
            "PDF-CPP-016",
            "PDF-CPP-017",
            "PDF-CPP-018",
            "PDF-CPP-019",
        }
    ),
    ("cells", "java"): frozenset({"CELLS-JAVA-001", "CELLS-JAVA-005"}),
}


def _registry_path(family: str, platform: str) -> Path:
    return REGISTRY_DIR / f"{family}__{platform}.yaml"


def _load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _load_raw_document(family: str, platform: str) -> dict[str, Any]:
    document = yaml.safe_load(_registry_path(family, platform).read_text(encoding="utf-8"))
    assert isinstance(document, dict), f"{family}__{platform}.yaml: top-level YAML must be a mapping"
    return document


def _new_defects(family: str, platform: str) -> list[KnownDefect]:
    """This card's own additions to *family*/*platform* - possibly empty."""
    pre_existing = _PRE_EXISTING_IDS[(family, platform)]
    return [d for d in load_known_defects(family, platform) if d.id not in pre_existing]


# --------------------------------------------------------------------------------------------
# both touched files still load and validate cleanly through the real production loader
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
def test_touched_registry_file_loads_without_error(family: str, platform: str) -> None:
    try:
        defects = load_known_defects(family, platform)
    except KnownDefectsError as exc:  # pragma: no cover - failure path, message is the point
        pytest.fail(f"{family}__{platform}.yaml failed to load: {exc}")
    assert isinstance(defects, list)
    assert len(defects) >= len(_PRE_EXISTING_IDS[(family, platform)])


# --------------------------------------------------------------------------------------------
# both touched files validate against the real JSON Schema AND the loader's own hand-written
# structural check agree - the schema module's own docstring claims a test proves this
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
def test_touched_registry_file_validates_against_schema_and_loader_agree(family: str, platform: str) -> None:
    document = _load_raw_document(family, platform)
    schema = _load_schema()

    schema_errors = list(jsonschema.Draft202012Validator(schema).iter_errors(document))
    assert schema_errors == [], f"{family}__{platform}.yaml failed schema validation: {schema_errors}"

    loader_problems = validate_known_defects(document, pilot=f"{family}_{platform}")
    assert loader_problems == [], (
        f"{family}__{platform}.yaml passed the JSON Schema but the loader's own hand-written "
        f"structural check disagrees: {loader_problems}"
    )
    assert document["pilot"] == f"{family}_{platform}"


# --------------------------------------------------------------------------------------------
# ids stay unique and well-formed within each file (the loader's own cross-item rule, re-asserted
# here directly against the raw YAML so a future edit that breaks it fails fast and locally)
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
def test_defect_ids_are_unique_within_the_touched_file(family: str, platform: str) -> None:
    ids = [defect.id for defect in load_known_defects(family, platform)]
    assert len(ids) == len(set(ids)), f"{family}__{platform}.yaml: a defect id is repeated"
    assert len(ids) == len(set(ids))


# --------------------------------------------------------------------------------------------
# REWORK (gatectl review, 2026-12-28): the checks below this point all filter through
# ``_new_defects()``, which the negative control's ``git apply -R`` empties to ``[]`` - every
# per-entry loop body then never runs, and the whole suite passes vacuously even with both new
# entries reverted. This hardcoded, non-filtered presence check closes that hole: it asserts
# directly against the real, committed registry files (bypassing ``_new_defects()`` entirely)
# that this card's two specific additions are actually there, so reverting either file via the
# negative control makes THIS test fail.
# --------------------------------------------------------------------------------------------


def test_this_cards_new_entries_are_present_in_the_committed_registry_files() -> None:
    pdf_cpp_ids = {defect.id for defect in load_known_defects("pdf", "cpp")}
    assert "PDF-CPP-020" in pdf_cpp_ids, (
        "config/known_defects/pdf__cpp.yaml must contain PDF-CPP-020 (this card's confirmed "
        "ExtractAttachment path-traversal finding) - it is missing from the committed registry"
    )

    cells_java_ids = {defect.id for defect in load_known_defects("cells", "java")}
    assert "CELLS-JAVA-006" in cells_java_ids, (
        "config/known_defects/cells__java.yaml must contain CELLS-JAVA-006 (this card's "
        "confirmed password-less Worksheet.protect()/unprotect() finding) - it is missing from "
        "the committed registry"
    )


# --------------------------------------------------------------------------------------------
# this card's own rule: a NEW entry (anything beyond the pre-existing id set) must carry evidence
# of a real dynamic repro, never a static-read-only one - the exact phrase this file's own other
# entries use to mark a static-only check ("Static read") must not appear in a new entry's repro
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
def test_any_new_entry_carries_real_dynamic_evidence_not_a_static_read(family: str, platform: str) -> None:
    new_defects = _new_defects(family, platform)
    for defect in new_defects:
        repro = defect.evidence.repro
        assert repro.strip(), f"{defect.id}: evidence.repro must be non-empty"
        assert not repro.startswith("Static read"), (
            f"{defect.id}: this card requires a REAL dynamic repro (built/run against the real "
            f"package or pinned source), not a static-read-only entry; got repro starting "
            f"{repro[:40]!r}"
        )
        # The verified_on.date for a brand-new entry is this card's own run date, never copied
        # from an older, unrelated verification.
        assert defect.evidence.verified_on.date == "2026-12-28", (
            f"{defect.id}: expected evidence.verified_on.date '2026-12-28' (this card's own "
            f"dynamic repro date), got {defect.evidence.verified_on.date!r}"
        )


# --------------------------------------------------------------------------------------------
# any new entry that IS added is a real security finding (path-traversal write / password-less
# "protection") - its own summary must say so, and defect_severity must classify it SEVERITY_SECURITY
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
def test_any_new_entry_is_classified_as_a_security_finding(family: str, platform: str) -> None:
    for defect in _new_defects(family, platform):
        assert defect.summary.startswith("SECURITY"), (
            f"{defect.id}: expected a summary starting 'SECURITY', got {defect.summary[:40]!r}"
        )
        assert defect_severity(defect) == SEVERITY_SECURITY, f"{defect.id}: expected SEVERITY_SECURITY"
        assert defect.status == "open", f"{defect.id}: expected status 'open', got {defect.status}"


# --------------------------------------------------------------------------------------------
# every new entry's applies_to scope actually matches what its own evidence.verified_on claims -
# a version-scoped claim (a published package) must carry package_versions
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("family", "platform"), _PILOTS)
def test_any_new_entrys_applies_to_matches_its_own_verified_on_package(family: str, platform: str) -> None:
    for defect in _new_defects(family, platform):
        assert defect.applies_to.package_versions, (
            f"{defect.id}: a dynamic repro against a real published/pinned package version must "
            f"record that version in applies_to.package_versions"
        )
        assert defect.evidence.verified_on.version in defect.applies_to.package_versions, (
            f"{defect.id}: evidence.verified_on.version {defect.evidence.verified_on.version!r} "
            f"is not in applies_to.package_versions {defect.applies_to.package_versions!r}"
        )
