"""G3/TC-913 (RD4-007, PDF-JAVA-009): a registry-verification sidecar's own 24-hour freshness cache can
go un-refreshed for days while the real registry has already moved - Maven served 26.11.0 for days while
the served notice still claimed the stale 26.9.0 a verification sidecar had cached on 2026-11-11.

``infra/fetch_product_reference.py``'s ``recheck_registry`` always re-fetches the registry LIVE (never
that cache) and records the result - and when it was checked - directly into the product-reference
sidecar; it signals the regeneration build must fail when the live version is newer than what the sidecar
already claims is served. ``get_product_reference`` and ``report_index_freshness`` both prefer that live
value over whatever a possibly-stale cache handed them.

Offline and deterministic: ``served_version_or_none`` is monkeypatched, never a real network call.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from foss_mcp.extraction.github_release_reader import Release
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_product_reference import ProductReferenceInputs
from foss_mcp.mcp.tools.release_alignment import parse_release_version
from foss_mcp.mcp.tools.report_index_freshness import FreshnessReport, report_index_freshness
from tests.mcp.tools.test_freshness_provenance import SYMBOL_COMMIT, _publish, _symbol

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "infra"))
import fetch_product_reference as fpr  # noqa: E402

# ``_publish`` (test_freshness_provenance) always publishes under pdf/net - the freshness tests below
# use that scope for report_index_freshness even though RD4-007's own real finding is pdf/java; the
# sidecar-level (infra/fetch_product_reference) tests above are the ones that use the real java shape.
SCOPE = Scope(family="pdf", platform="net")
COMMIT = SYMBOL_COMMIT


def _sidecar(tmp_path: Path, **overrides: object) -> Path:
    data = {
        "manifest_text": None,
        "platform": "java",
        "contributing": {"status": "not_present", "path": "CONTRIBUTING.md"},
        "agent_guidance": {"status": "not_present", "path": "AGENTS.md"},
        "source_repository": "aspose-pdf-foss/Aspose.PDF-FOSS-for-Java",
        "source_ref": COMMIT,
        "install_served_version": "26.9.0",
        **overrides,
    }
    path = tmp_path / "product_reference_pdf_java.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_recheck_registry_detects_a_live_version_newer_than_the_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = _sidecar(tmp_path)
    monkeypatch.setattr(fpr, "served_version_or_none", lambda ecosystem, coordinate: "26.11.0")

    is_stale = fpr.recheck_registry(ecosystem="maven", coordinate="com.aspose:aspose-pdf-foss", output=output)

    assert is_stale is True
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["registry_recheck_served_version"] == "26.11.0"
    assert data["registry_recheck_checked_at"]
    # The stale claim itself is left exactly as it was - this function signals, never rewrites it.
    assert data["install_served_version"] == "26.9.0"


def test_recheck_registry_is_not_stale_when_the_live_version_matches_the_claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = _sidecar(tmp_path)
    monkeypatch.setattr(fpr, "served_version_or_none", lambda ecosystem, coordinate: "26.9.0")

    is_stale = fpr.recheck_registry(ecosystem="maven", coordinate="com.aspose:aspose-pdf-foss", output=output)

    assert is_stale is False
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["registry_recheck_served_version"] == "26.9.0"


def test_recheck_registry_is_not_stale_when_the_live_version_is_older(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = _sidecar(tmp_path)
    monkeypatch.setattr(fpr, "served_version_or_none", lambda ecosystem, coordinate: "26.8.0")

    assert fpr.recheck_registry(ecosystem="maven", coordinate="x:y", output=output) is False


def test_recheck_registry_major_version_mismatch_is_never_called_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # TC-657's guard: a differing major means the claimed version is not a trustworthy comparand.
    output = _sidecar(tmp_path, install_served_version="0.1.0")
    monkeypatch.setattr(fpr, "served_version_or_none", lambda ecosystem, coordinate: "26.11.0")

    assert fpr.recheck_registry(ecosystem="maven", coordinate="x:y", output=output) is False


def test_recheck_registry_never_raises_on_a_fetch_failed_placeholder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "product_reference_pdf_java.json"
    output.write_text(json.dumps({"state": "fetch_failed", "status": "fetch_failed"}), encoding="utf-8")
    monkeypatch.setattr(
        fpr,
        "served_version_or_none",
        lambda *a, **k: pytest.fail("the live registry must never be called for a failed sidecar"),
    )

    assert fpr.recheck_registry(ecosystem="maven", coordinate="x:y", output=output) is False


def test_recheck_registry_missing_sidecar_is_never_an_error(tmp_path: Path) -> None:
    assert (
        fpr.recheck_registry(ecosystem="maven", coordinate="x:y", output=tmp_path / "missing.json") is False
    )


def test_load_manifest_sidecar_round_trips_the_recheck_fields(tmp_path: Path) -> None:
    output = _sidecar(
        tmp_path,
        registry_recheck_served_version="26.11.0",
        registry_recheck_checked_at="2026-12-23T00:00:00Z",
    )

    inputs = fpr.load_manifest_sidecar(output)

    assert inputs is not None
    assert inputs.registry_recheck_served_version == "26.11.0"
    assert inputs.registry_recheck_checked_at == "2026-12-23T00:00:00Z"


def test_load_manifest_sidecar_without_recheck_fields_loads_as_none(tmp_path: Path) -> None:
    # Every sidecar written before this card - backward compatible, not an error.
    output = _sidecar(tmp_path)

    inputs = fpr.load_manifest_sidecar(output)

    assert inputs is not None
    assert inputs.registry_recheck_served_version is None
    assert inputs.registry_recheck_checked_at is None


def test_java_install_text_prefers_the_recheck_version_and_names_when_it_was_checked() -> None:
    from foss_mcp.mcp.tools.get_product_reference import _java_install_text

    text = _java_install_text("com.aspose:aspose-pdf-foss", "26.9.0", "26.11.0", "2026-12-23T00:00:00Z")

    assert "com.aspose:aspose-pdf-foss:26.11.0" in text
    assert "checked at 2026-12-23T00:00:00Z" in text
    assert "26.9.0" in text  # the stale pom version is still named, as a disagreement


def _release(tag: str) -> Release:
    return Release(tag, "", "none")


def _freshness(
    tmp_path: Path, inputs: ProductReferenceInputs, releases: list[Release], registry: str | None
) -> FreshnessReport:
    from foss_mcp.indexing.generation_manifest import GenerationManifestStore

    root = tmp_path / "m"
    store = (
        GenerationManifestStore(root)
        if root.exists()
        else _publish(root, [_symbol("Alpha", COMMIT), _symbol("Beta", COMMIT)])
    )
    return report_index_freshness(
        store,
        SCOPE,
        "self_extracted",
        None,
        product_reference=inputs,
        releases=releases,
        registry_served_version=parse_release_version(registry) if registry else None,
    )


_POM_XML = (
    "<project><groupId>com.aspose</groupId><artifactId>aspose-pdf-foss</artifactId>"
    "<version>26.9.0</version></project>"
)


def test_freshness_prefers_a_live_rechecked_version_over_the_stale_cached_one(tmp_path: Path) -> None:
    # The caller's own registry_served_version (26.9.0, built from the stale cache) is overridden by
    # product_reference's own live recheck (26.11.0) - PDF-JAVA-009's exact failure mode.
    inputs = ProductReferenceInputs(
        manifest_text=_POM_XML,
        platform="java",
        registry_recheck_served_version="26.11.0",
        registry_recheck_checked_at="2026-12-23T00:00:00Z",
    )

    stale_cache = _freshness(tmp_path, inputs, [_release("V26.10.0")], "26.9.0")

    assert stale_cache.published_version == "26.11.0"
    assert stale_cache.drift_message is not None
    assert "26.11.0" in stale_cache.drift_message
    assert "checked at 2026-12-23T00:00:00Z" in stale_cache.drift_message


def test_freshness_with_no_recheck_data_is_unchanged(tmp_path: Path) -> None:
    # Every pilot before this card, and any pilot the recheck was never requested for.
    with_recheck = _freshness(
        tmp_path,
        ProductReferenceInputs(manifest_text=_POM_XML, platform="java"),
        [_release("V26.10.0")],
        "26.9.0",
    )
    without = _freshness(
        tmp_path,
        ProductReferenceInputs(manifest_text=_POM_XML, platform="java"),
        [_release("V26.10.0")],
        "26.9.0",
    )

    assert with_recheck == without
