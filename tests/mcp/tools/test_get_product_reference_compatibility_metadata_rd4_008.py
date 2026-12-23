"""G3/TC-913 (RD4-008, cells/net, cells/python, pdf/net): ``get_product_reference``'s ``compatibility``
answer stated target frameworks / Python versions the installed package did not actually have - the
packaging manifest at the indexed commit can disagree with what was actually published.

``infra/fetch_product_reference.py``'s registry recheck re-fetches the published package's OWN
compatibility metadata (a NuGet ``.nuspec``'s target frameworks, or PyPI's ``info.requires_python``) and
records it onto the sidecar; ``get_product_reference`` serves that instead of transcribing the manifest by
hand, labelled with the indexed commit it was read against.

Offline and deterministic: the live HTTP reads are monkeypatched, never a real network call.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from foss_mcp.mcp.tools.get_product_reference import (
    ProductReferenceInputs,
    ReferenceContent,
    get_product_reference,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "infra"))
import fetch_product_reference as fpr  # noqa: E402

CSPROJ_NET6 = (
    "<Project><PropertyGroup><PackageId>Aspose.Cells.FOSS</PackageId>"
    "<TargetFramework>net6.0</TargetFramework></PropertyGroup></Project>"
)
PYPROJECT_PY37 = '[project]\nname = "aspose-cells-foss"\nversion = "26.9.0"\nrequires-python = ">=3.7"\n'


def _nuspec(frameworks: list[str]) -> bytes:
    groups = "".join(f'<group targetFramework="{fw}">' for fw in frameworks)
    return f"<package><metadata><dependencies>{groups}</dependencies></metadata></package>".encode()


def test_live_published_compatibility_pypi_reads_requires_python(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        fpr,
        "_registry_get",
        lambda url: json.dumps({"info": {"requires_python": ">=3.10", "version": "26.11.0"}}).encode(),
    )

    value, version = fpr._live_published_compatibility("pypi", "aspose-cells-foss", None)

    assert value == ">=3.10"
    assert version == "26.11.0"


def test_live_published_compatibility_pypi_absent_package_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fpr, "_registry_get", lambda url: None)

    assert fpr._live_published_compatibility("pypi", "nope", None) == (None, None)


def test_live_published_compatibility_nuget_reads_target_frameworks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fpr, "_registry_get", lambda url: _nuspec(["net6.0", "net8.0", "net6.0"]))

    value, version = fpr._live_published_compatibility("nuget", "Aspose.Cells.FOSS", "26.11.0")

    assert value == "net6.0, net8.0"  # de-duplicated, in nuspec order
    assert version == "26.11.0"


def test_live_published_compatibility_nuget_needs_a_served_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        fpr, "_registry_get", lambda url: pytest.fail("must not fetch with no served version")
    )

    assert fpr._live_published_compatibility("nuget", "Aspose.Cells.FOSS", None) == (None, None)


def test_live_published_compatibility_never_raises_on_a_bad_response(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fpr, "_registry_get", lambda url: b"not json")

    assert fpr._live_published_compatibility("pypi", "x", None) == (None, None)


def test_recheck_registry_records_published_compatibility_onto_the_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    output = tmp_path / "product_reference_cells_net.json"
    output.write_text(
        json.dumps(
            {
                "manifest_text": None,
                "platform": "net",
                "contributing": {"status": "not_present", "path": "CONTRIBUTING.md"},
                "agent_guidance": {"status": "not_present", "path": "AGENTS.md"},
                "source_repository": "aspose-cells-foss/Aspose.Cells-FOSS-for-.NET",
                "source_ref": "a" * 40,
                "install_served_version": "26.11.0",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(fpr, "served_version_or_none", lambda ecosystem, coordinate: "26.11.0")
    monkeypatch.setattr(fpr, "_registry_get", lambda url: _nuspec(["net6.0", "net8.0"]))

    is_stale = fpr.recheck_registry(ecosystem="nuget", coordinate="Aspose.Cells.FOSS", output=output)

    assert is_stale is False
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["published_compatibility"] == "net6.0, net8.0"
    assert data["published_compatibility_version"] == "26.11.0"


def test_load_manifest_sidecar_round_trips_published_compatibility(tmp_path: Path) -> None:
    output = tmp_path / "product_reference_cells_net.json"
    output.write_text(
        json.dumps(
            {
                "manifest_text": None,
                "platform": "net",
                "contributing": {"status": "not_present", "path": "CONTRIBUTING.md"},
                "agent_guidance": {"status": "not_present", "path": "AGENTS.md"},
                "published_compatibility": "net6.0, net8.0",
                "published_compatibility_version": "26.11.0",
            }
        ),
        encoding="utf-8",
    )

    inputs = fpr.load_manifest_sidecar(output)

    assert inputs is not None
    assert inputs.published_compatibility == "net6.0, net8.0"
    assert inputs.published_compatibility_version == "26.11.0"


def test_compatibility_answer_serves_the_published_metadata_over_the_manifests_own_claim() -> None:
    inputs = ProductReferenceInputs(
        manifest_text=CSPROJ_NET6,
        platform="net",
        source_ref="a" * 40,
        published_compatibility="net8.0",
        published_compatibility_version="26.11.0",
    )

    result = get_product_reference(inputs, "compatibility")

    assert isinstance(result, ReferenceContent)
    assert result.text == "net8.0"  # the published package's own metadata, not the manifest's net6.0
    assert result.notice is not None
    assert "published package's own metadata" in result.notice
    assert "26.11.0" in result.notice
    assert ("a" * 40) in result.notice


def test_compatibility_answer_serves_published_metadata_for_python_too() -> None:
    inputs = ProductReferenceInputs(
        manifest_text=PYPROJECT_PY37,
        platform="python",
        source_ref="b" * 40,
        published_compatibility=">=3.10",
        published_compatibility_version="26.11.0",
    )

    result = get_product_reference(inputs, "compatibility")

    assert isinstance(result, ReferenceContent)
    assert result.text == ">=3.10"
    assert result.notice is not None and "published package's own metadata" in result.notice


def test_compatibility_answer_is_unchanged_with_no_published_metadata() -> None:
    # Every pilot before this card, and any pilot the recheck was never requested for.
    inputs = ProductReferenceInputs(manifest_text=CSPROJ_NET6, platform="net", source_ref="a" * 40)

    result = get_product_reference(inputs, "compatibility")

    assert isinstance(result, ReferenceContent)
    assert result.text == "net6.0"
    assert result.notice is None
