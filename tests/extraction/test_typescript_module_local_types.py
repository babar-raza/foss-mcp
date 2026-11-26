"""G3/TC-883 (RD2-043): a type its TypeScript module does not export is not served. Offline, deterministic."""

from __future__ import annotations

from pathlib import Path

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
