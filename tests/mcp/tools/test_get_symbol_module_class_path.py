"""G3/TC-879 (REQ-G3-011/012, RD2-028): ``get_symbol`` resolves a python module path named after its class.

The 3d/python limitations text tells the caller to import COLLADA classes by their exact file path
(``aspose.threed.formats.collada.ColladaSaveOptions``, "and so on"), and ``get_symbol`` on that path
answered ``found: false``. At the indexed upstream commit (65b1f577)
``aspose/threed/formats/collada/__init__.py`` is empty and ``collada/ColladaSaveOptions.py`` defines
``class ColladaSaveOptions``: the short path is a real import path - the MODULE's - and the class is
indexed as ``module.Class``. These tests prove the lookup answers with that class, says how the path
was resolved, and changes nothing else: an exact name wins, a name that already resolved keeps its
answer, no other platform is touched, and only exactly one ``<requested>.<last segment>`` symbol counts.

Offline: synthetic generations in memory, and a COPY of the committed ``infra/demo-manifests``.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from foss_mcp.indexing.lexical_index_writer import build_lexical_index
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_symbol import (
    NotFound,
    ResolvedSignature,
    SymbolSignature,
    extract_defined_in,
    extract_fqn,
    get_symbol,
)
from foss_mcp.mcp.tools.list_members import list_members
from tests.conformance.corpus import ConformanceCorpus, load_demo_manifests_corpus

SCOPE = Scope(family="pkg", platform="python")
_GENERATION_ID = "gen-tc879"
THREED = "aspose.threed.formats"


class _InMemoryStore:
    """One active generation of in-memory chunks, standing in for GenerationManifestStore."""

    def __init__(self, *texts: str) -> None:
        chunks = [SimpleNamespace(text=text) for text in texts]
        lexical = build_lexical_index(chunks, [f"chunk-{i}" for i in range(len(chunks))], _GENERATION_ID)  # type: ignore[arg-type]
        self._manifest = SimpleNamespace(payload={"lexical_index": lexical})

    def read_active(self, scope: str) -> str:
        return _GENERATION_ID

    def read_generation(self, scope: str, generation_id: str) -> SimpleNamespace:
        return self._manifest


def _chunk(fqn: str, *methods: str, kind: str = "class", extra: tuple[str, ...] = ()) -> str:
    lines = [f"FQN: {fqn}", f"Kind: {kind}", *extra]
    if methods:
        lines += ["", "Methods:", *(f"  - {method}" for method in methods)]
    return "\n".join(lines) + "\n"


def _get(store: object, fqn: str, scope: Scope = SCOPE) -> object:
    return get_symbol(store, scope, fqn)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> ConformanceCorpus:
    """The committed pilots, read from a temp copy - the real directory is never written to."""
    root: Path = tmp_path_factory.mktemp("tc879-module-path")
    return load_demo_manifests_corpus(root)


# ---- the reported row, on the committed 3d/python data -----------------------------------------------


@pytest.mark.parametrize(
    ("name", "base", "method"),
    [
        ("ColladaSaveOptions", "SaveOptions", "flip_coordinate_system"),
        ("ColladaLoadOptions", "LoadOptions", "flip_coordinate_system"),
    ],
)
def test_the_collada_path_the_limitations_text_names_resolves_to_its_class(
    corpus: ConformanceCorpus, name: str, base: str, method: str
) -> None:
    scope = corpus.pilots["3d__python"].scope
    module = f"{THREED}.collada.{name}"
    target = f"{module}.{name}"

    answer = _get(corpus.store, module, scope)

    assert isinstance(answer, ResolvedSignature), answer
    assert answer.found is True
    assert (answer.fqn, answer.canonical_fqn, answer.resolved_from) == (target, target, module)
    assert answer.member == "" and answer.member_lines == ()
    assert answer.bases == (base,)
    direct = _get(corpus.store, target, scope)
    assert isinstance(direct, SymbolSignature)
    assert (answer.methods, answer.properties, answer.doc_id) == (
        direct.methods,
        direct.properties,
        direct.doc_id,
    )
    assert answer.known_defects == direct.known_defects
    assert answer.limitations == direct.limitations
    assert any(method in line for line in (*answer.methods, *answer.properties))
    (note,) = answer.notes  # type: ignore[attr-defined]
    assert f"'{module}' is not an indexed symbol name" in note
    assert "the module named after the class in it" in note
    assert f"'{target}'" in note
    assert f"'from {module} import {name}'" in note


def test_list_members_follows_the_resolution_and_carries_the_note(corpus: ConformanceCorpus) -> None:
    scope = corpus.pilots["3d__python"].scope
    module = f"{THREED}.collada.ColladaSaveOptions"
    answer = _get(corpus.store, module, scope)
    assert isinstance(answer, ResolvedSignature)

    listed = list_members(corpus.store, scope, module)

    assert isinstance(listed, tuple)
    assert answer.notes[0] in listed  # type: ignore[attr-defined]
    assert set(answer.methods) | set(answer.properties) <= set(listed)


def test_the_indexed_top_level_name_still_answers_exactly(corpus: ConformanceCorpus) -> None:
    """``aspose.threed.formats.ColladaSaveOptions`` is an indexed re-export shell AND
    ``...ColladaSaveOptions.ColladaSaveOptions`` is indexed: the exact name wins, unchanged."""
    scope = corpus.pilots["3d__python"].scope
    name = f"{THREED}.ColladaSaveOptions"

    answer = _get(corpus.store, name, scope)

    assert type(answer) is SymbolSignature
    assert answer.fqn == name
    assert answer.canonical_fqn == f"{name}.ColladaSaveOptions"


def test_every_served_python_module_path_resolves_and_an_indexed_name_always_wins(
    corpus: ConformanceCorpus,
) -> None:
    """Every python pilot: ``X`` with one indexed ``X.Name`` (``Name`` = last segment of ``X``) answers
    exactly when ``X`` is itself indexed, else with ``X.Name`` and the note."""
    resolved: list[tuple[str, str]] = []
    for name, pilot in sorted(corpus.pilots.items()):
        if pilot.scope.platform != "python":
            continue
        texts: dict[str, list[str]] = {}
        for document in pilot.symbol_chunks():
            fqn = extract_fqn(document["text"])
            if fqn:
                texts.setdefault(fqn, []).append(document["text"])
        for target, found in sorted(texts.items()):
            module, _, last = target.rpartition(".")
            if len(found) != 1 or not module.endswith("." + last) or module in texts:
                continue
            answer = _get(corpus.store, module, pilot.scope)
            assert isinstance(answer, ResolvedSignature), (name, module, answer)
            assert answer.fqn == target, (name, module, answer.fqn)
            assert answer.canonical_fqn == (extract_defined_in(found[0]) or target), (name, module)
            assert f"'from {module} import {last}'" in answer.notes[0]  # type: ignore[attr-defined]
            resolved.append((name, module))
        for fqn in sorted(texts):
            if f"{fqn}.{fqn.rpartition('.')[2]}" in texts:
                exact = _get(corpus.store, fqn, pilot.scope)
                assert isinstance(exact, SymbolSignature) and not isinstance(exact, ResolvedSignature), fqn
                assert exact.fqn == fqn
    assert ("3d__python", f"{THREED}.collada.ColladaSaveOptions") in resolved
    assert ("3d__python", f"{THREED}.collada.ColladaLoadOptions") in resolved


def test_a_non_python_pilot_with_the_same_shape_is_unchanged(corpus: ConformanceCorpus) -> None:
    pilot = corpus.pilots["3d__typescript"]
    indexed = {extract_fqn(document["text"]) for document in pilot.symbol_chunks()}
    modules = sorted(
        fqn.rpartition(".")[0]
        for fqn in indexed
        if fqn
        and fqn.rpartition(".")[0].endswith("." + fqn.rpartition(".")[2])
        and fqn.rpartition(".")[0] not in indexed
    )
    assert modules, "expected the committed 3d/typescript data to hold module-named-after-class names"

    for module in modules:
        assert isinstance(_get(corpus.store, module, pilot.scope), NotFound), module


# ---- the limits of the rule, on synthetic generations ------------------------------------------------


def test_the_class_of_a_module_named_after_it_is_answered() -> None:
    store = _InMemoryStore(_chunk("pkg.sub.Widget.Widget", "spin() -> None"))

    answer = _get(store, "pkg.sub.Widget")

    assert isinstance(answer, ResolvedSignature)
    assert answer.fqn == answer.canonical_fqn == "pkg.sub.Widget.Widget"
    assert answer.methods == ("spin() -> None",)
    assert "the class in it" in answer.notes[0]  # type: ignore[attr-defined]


def test_a_module_named_after_its_function_says_function() -> None:
    store = _InMemoryStore(_chunk("pkg.engine.sign.sign", kind="function"))

    answer = _get(store, "pkg.engine.sign")

    assert isinstance(answer, ResolvedSignature)
    assert answer.fqn == "pkg.engine.sign.sign"
    assert "the function in it" in answer.notes[0]  # type: ignore[attr-defined]


def test_an_exact_match_wins_over_the_module_path() -> None:
    store = _InMemoryStore(
        _chunk("pkg.sub.Widget", "own() -> None"),
        _chunk("pkg.sub.Widget.Widget", "inner() -> None"),
    )

    answer = _get(store, "pkg.sub.Widget")

    assert type(answer) is SymbolSignature
    assert answer.fqn == "pkg.sub.Widget"
    assert answer.methods == ("own() -> None",)


@pytest.mark.parametrize("platform", ["net", "java", "typescript", "go", "cpp", "rust"])
def test_no_other_platform_resolves_a_module_path(platform: str) -> None:
    store = _InMemoryStore(_chunk("pkg.sub.Widget.Widget"))

    answer = _get(store, "pkg.sub.Widget", Scope(family="pkg", platform=platform))

    assert isinstance(answer, NotFound)


def test_two_symbols_with_the_target_name_are_not_resolved() -> None:
    store = _InMemoryStore(
        _chunk("pkg.sub.Widget.Widget", "one() -> None"),
        _chunk("pkg.sub.Widget.Widget", "two() -> None"),
    )

    assert isinstance(_get(store, "pkg.sub.Widget"), NotFound)


@pytest.mark.parametrize("requested", ["pkg.sub.Gadget", "sub.Widget", "pkg.sub.widget", "pkg.sub.Widget."])
def test_only_the_full_requested_path_and_its_own_last_segment_count(requested: str) -> None:
    store = _InMemoryStore(_chunk("pkg.sub.Widget.Widget"), _chunk("pkg.sub.Gadget.Other"))

    assert isinstance(_get(store, requested), NotFound)


def test_a_name_that_already_resolves_to_a_member_keeps_that_answer() -> None:
    store = _InMemoryStore(
        _chunk("pkg.Owner", "Widget() -> None"),
        _chunk("pkg.Owner.Widget.Widget"),
    )

    answer = _get(store, "pkg.Owner.Widget")

    assert isinstance(answer, ResolvedSignature)
    assert (answer.fqn, answer.member) == ("pkg.Owner", "Widget")
    assert answer.canonical_fqn is None


def test_a_module_path_beats_a_member_miss() -> None:
    """``pkg.Owner`` declares no member ``Widget``; the module path ``pkg.Owner.Widget`` still names one
    indexed class, so the answer is that class instead of "no member named"."""
    store = _InMemoryStore(_chunk("pkg.Owner", "other() -> None"), _chunk("pkg.Owner.Widget.Widget"))

    answer = _get(store, "pkg.Owner.Widget")

    assert isinstance(answer, ResolvedSignature)
    assert answer.fqn == "pkg.Owner.Widget.Widget"


def test_a_target_that_is_a_re_export_shell_is_answered_with_its_definition() -> None:
    shell = _chunk("pkg.sub.Widget.Widget", extra=("Defined-In: pkg.core.Widget",))
    store = _InMemoryStore(shell, _chunk("pkg.core.Widget", "spin() -> None"))

    answer = _get(store, "pkg.sub.Widget")

    assert isinstance(answer, ResolvedSignature)
    assert answer.fqn == "pkg.sub.Widget.Widget"
    assert answer.canonical_fqn == "pkg.core.Widget"
    assert answer.methods == ("spin() -> None",)
