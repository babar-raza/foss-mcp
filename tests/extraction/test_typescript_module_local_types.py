"""G3/TC-883 (RD2-043): a type its TypeScript module does not export is not served. Offline, deterministic."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import yaml

from foss_mcp.extraction import run_extraction

_EXPORTER = """\
import { Base } from './base';

interface GltfNode { name?: string; }

type Local = [number, number];

interface Listed { listed: boolean; }

interface Renamed { renamed: boolean; }

class Defaulted { value: number = 0; }

class Hidden { shared(): void {} }

export class Exporter extends Hidden {
    run(): void {
        interface Inner { x: number; }
    }
}

export interface Options { flag: boolean; }

function helper(): number { return 0; }

export { Listed, Renamed as Public };
export default Defaulted;
"""

_SCRIPT = """\
interface GlobalShape { size: number; }
"""

_OTHER = """\
export interface GltfNode { exported: boolean; }
"""


def _extract(tmp_path: Path) -> dict[str, dict]:
    source = tmp_path / "src"
    source.mkdir()
    (source / "base.ts").write_text("export class Base {}\n", encoding="utf-8")
    (source / "exporter.ts").write_text(_EXPORTER, encoding="utf-8")
    (source / "globals.ts").write_text(_SCRIPT, encoding="utf-8")
    (source / "other.ts").write_text(_OTHER, encoding="utf-8")
    types, _unresolved = run_extraction.extract_from_clone(
        tmp_path, {"platform": "typescript", "family": "demo"}
    )
    return {entry.get("class_import") or entry["name"]: entry for entry in types}


def test_a_type_the_module_does_not_export_is_not_served(tmp_path: Path) -> None:
    served = _extract(tmp_path)
    for fqn in ("exporter.GltfNode", "exporter.Local", "exporter.Hidden", "exporter.Inner"):
        assert fqn not in served, fqn


def test_every_exported_type_is_still_served(tmp_path: Path) -> None:
    served = _extract(tmp_path)
    for fqn in (
        "base.Base",
        "exporter.Exporter",
        "exporter.Options",
        "exporter.Listed",
        "exporter.Renamed",
        "exporter.Defaulted",
        "other.GltfNode",
        "globals.GlobalShape",
    ):
        assert fqn in served, fqn
    assert not any("_module_local" in entry for entry in served.values())


def test_a_public_class_keeps_the_members_of_a_base_the_module_does_not_export(tmp_path: Path) -> None:
    exporter = _extract(tmp_path)["exporter.Exporter"]
    assert "shared" in {method["name"] for method in exporter["methods"]}


def test_functions_are_not_covered_by_the_type_rule(tmp_path: Path) -> None:
    assert any(entry["name"] == "helper" for entry in _extract(tmp_path).values())


# -- G3/TC-893: a type a served document names must not disappear -------------------------------

_RENDERER = """\
interface AxisInfo { min: number; }

interface Unnamed { x: number; }

interface Rect { w: number; }

export class Renderer { render(): void {} }
"""

_PUBLIC_RECT = """\
export interface Rect { exported: boolean; }
"""

_PAGE = """\
---
title: demo
---
# Demo

The word Unnamed in prose is not a mention.

| Type | Notes |
|---|---|
| `AxisInfo` | Interface with 1 property. |
| `Rect` | The exported rectangle. |
"""


def _renderer_repo(tmp_path: Path) -> Path:
    source = tmp_path / "repo" / "src"
    source.mkdir(parents=True)
    (source / "renderer.ts").write_text(_RENDERER, encoding="utf-8")
    (source / "geometry.ts").write_text(_PUBLIC_RECT, encoding="utf-8")
    page = tmp_path / "_index.md"
    page.write_text(_PAGE, encoding="utf-8")
    return page


def test_a_module_local_type_a_served_document_names_is_kept(tmp_path: Path) -> None:
    page = _renderer_repo(tmp_path)
    named = run_extraction.document_named_identifiers(page)
    assert {"AxisInfo", "Rect"} <= named
    assert "Unnamed" not in named
    types, _unresolved, _health = run_extraction.extract_with_health(
        tmp_path / "repo", {"platform": "typescript", "family": "demo"}, document_named_types=named
    )
    served = {entry.get("class_import") or entry["name"] for entry in types}
    assert "renderer.AxisInfo" in served
    assert "renderer.Unnamed" not in served
    # the document means the exported Rect: the private namesake stays out
    assert "geometry.Rect" in served
    assert "renderer.Rect" not in served
    assert not any("_module_local" in entry for entry in types)


def test_without_a_served_document_the_rule_drops_the_type(tmp_path: Path) -> None:
    _renderer_repo(tmp_path)
    types, _unresolved = run_extraction.extract_from_clone(
        tmp_path / "repo", {"platform": "typescript", "family": "demo"}
    )
    assert "renderer.AxisInfo" not in {entry.get("class_import") or entry["name"] for entry in types}


def test_the_extraction_entry_point_passes_the_pages_names(tmp_path: Path, monkeypatch) -> None:
    """Wiring: ``run_extraction.main`` (the fixture producer) hands ``--keep-names-from`` to the engine."""
    page = _renderer_repo(tmp_path)
    manifest = tmp_path / "manifest.yaml"
    manifest.write_text("family: demo\nplatform: typescript\nrepository: demo/demo\n", encoding="utf-8")

    def _fake_clone(_repository: str, destination: Path, **_kwargs: object) -> str:
        shutil.copytree(tmp_path / "repo", destination, dirs_exist_ok=True)
        return "0" * 40

    monkeypatch.setattr(run_extraction, "load_manifest", lambda _path: yaml.safe_load(manifest.read_text()))
    monkeypatch.setattr(run_extraction, "clone_shallow", _fake_clone)
    output = tmp_path / "api_surface.json"
    monkeypatch.setattr(
        sys, "argv", ["run_extraction", str(manifest), str(output), "--keep-names-from", str(page)]
    )
    run_extraction.main()
    served = {entry.get("class_import") for entry in json.loads(output.read_text(encoding="utf-8"))["types"]}
    assert "renderer.AxisInfo" in served
    assert "renderer.Unnamed" not in served


_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_CHART_TYPES = ("AxisInfo", "ChartArea", "LegendInfo", "PlotArea", "SeriesInfo")


def _fixture_names(pilot: str) -> set[str]:
    document = json.loads((_FIXTURES / pilot / "api_surface.json").read_text(encoding="utf-8"))
    return {entry["name"] for entry in document["types"]}


def test_cells_typescript_keeps_the_five_chart_types_its_readme_names() -> None:
    page = _FIXTURES / "furnished" / "cells_typescript" / "pages" / "_index.md"
    assert set(_CHART_TYPES) <= run_extraction.document_named_identifiers(page)
    assert set(_CHART_TYPES) <= _fixture_names("cells_typescript")


def test_the_3d_typescript_result_of_tc_883_is_unchanged() -> None:
    document = json.loads((_FIXTURES / "3d_typescript" / "api_surface.json").read_text(encoding="utf-8"))
    assert len(document["types"]) == 144
    removed = ("GltfAccessor", "GltfBufferView", "GltfData", "GltfMaterial", "GltfMesh", "GltfNode")
    removed += ("GltfPrimitive", "GltfScene")
    page = _FIXTURES / "furnished" / "3d_typescript" / "pages" / "_index.md"
    assert not set(removed) & run_extraction.document_named_identifiers(page)
    assert not set(removed) & _fixture_names("3d_typescript")


def test_pdf_typescript_drops_only_private_namesakes_of_exported_types() -> None:
    document = json.loads((_FIXTURES / "pdf_typescript" / "api_surface.json").read_text(encoding="utf-8"))
    served = {entry["class_import"] for entry in document["types"] if entry.get("class_import")}
    for private, public in (
        ("annotdraw.RGB", "structattr.RGB"),
        ("barcodeplace.Rect", "text.Rect"),
        ("floatbox.Padding", "tableauthor.Padding"),
        ("pagerender.TilingPattern", "tiling.TilingPattern"),
        ("svgtext.Decoration", "textdecor.Decoration"),
    ):
        assert private not in served, private
        assert public in served, public
    assert len(document["types"]) == 536
