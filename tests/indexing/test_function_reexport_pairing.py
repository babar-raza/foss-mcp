"""G3/TC-883 (RD2-047): a re-exported python function is one function with two public paths."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from foss_mcp.extraction import run_extraction
from foss_mcp.indexing.chunk_builder import build_chunks_from_api_surface
from foss_mcp.indexing.lexical_index_writer import build_lexical_index
from foss_mcp.indexing.symbol_identity import compute_canonical_identities
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_symbol import SymbolSignature, get_symbol


def _types(tmp_path: Path) -> list[dict]:
    package = tmp_path / "demo"
    package.mkdir()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (package / "__init__.py").write_text(
        "from .api import encode\nfrom ._private import hidden\n\n__all__ = ['encode', 'hidden']\n",
        encoding="utf-8",
    )
    (package / "api.py").write_text(
        'def encode(value: str, *, wide: bool = False) -> bytes:\n    """Encode *value*."""\n    return b""\n\n\n'
        "__all__ = ['encode']\n",
        encoding="utf-8",
    )
    (package / "_private.py").write_text("def hidden() -> None:\n    pass\n", encoding="utf-8")
    types, _unresolved = run_extraction.extract_from_clone(tmp_path, {"platform": "python", "family": "demo"})
    return types


def test_the_re_export_names_its_definition(tmp_path: Path) -> None:
    entries = {entry["class_import"]: entry for entry in _types(tmp_path)}
    assert entries["demo.encode"]["reexport_of"] == "demo.api.encode"
    assert "reexport_of" not in entries["demo.api.encode"]


def test_a_function_whose_definition_is_not_served_stays_a_plain_entry(tmp_path: Path) -> None:
    entries = {entry["class_import"]: entry for entry in _types(tmp_path)}
    assert "reexport_of" not in entries["demo.hidden"]


def test_the_function_is_counted_once(tmp_path: Path) -> None:
    types = _types(tmp_path)
    identities = compute_canonical_identities(types)
    assert run_extraction.summarize_symbols(types, identities=identities) == {"types": 0, "functions": 2}
    assert run_extraction.summarize_symbols(types) == {"types": 0, "functions": 3}


def test_both_public_paths_are_served_and_the_coverage_line_counts_one(tmp_path: Path) -> None:
    types = _types(tmp_path)
    identities = compute_canonical_identities(types)
    fixture = {
        "source_repository": "example/demo",
        "source_commit": "0" * 40,
        "types": types,
        "type_count": len(types),
        "symbol_counts": run_extraction.summarize_symbols(types, identities=identities),
    }
    text = "\n".join(chunk.text for chunk in build_chunks_from_api_surface(fixture, title="demo"))
    assert "API-Coverage: 0 of 0 types; 2 of 2 functions" in text
    assert "FQN: demo.encode\nKind: function\nDefined-In: demo.api.encode" in text
    assert "Exported-As: demo.encode" in text
    assert text.count("  - encode(value: str, *, wide: bool = False) -> bytes") == 1


class _Store:
    """One active generation of in-memory chunks, standing in for GenerationManifestStore."""

    def __init__(self, chunks: list) -> None:
        ids = [f"chunk-{index}" for index in range(len(chunks))]
        self._manifest = SimpleNamespace(payload={"lexical_index": build_lexical_index(chunks, ids, "gen-1")})

    def read_active(self, scope: str) -> str:
        return "gen-1"

    def read_generation(self, scope: str, generation_id: str) -> SimpleNamespace:
        return self._manifest


def test_get_symbol_answers_both_public_paths_with_the_definitions_signature(tmp_path: Path) -> None:
    types = _types(tmp_path)
    fixture = {"source_repository": "example/demo", "source_commit": "0" * 40, "types": types}
    store = _Store(build_chunks_from_api_surface(fixture, title="demo"))
    scope = Scope(family="demo", platform="python")
    shell = get_symbol(store, scope, "demo.encode")  # type: ignore[arg-type]
    definition = get_symbol(store, scope, "demo.api.encode")  # type: ignore[arg-type]
    assert isinstance(shell, SymbolSignature) and isinstance(definition, SymbolSignature)
    assert shell.fqn == "demo.encode" and shell.canonical_fqn == "demo.api.encode"
    assert shell.methods == definition.methods
    assert definition.methods[0].startswith("encode(value: str, *, wide: bool = False) -> bytes")
