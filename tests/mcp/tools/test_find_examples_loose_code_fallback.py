"""G3/TC-890 (REQ-G3-014): ``find_examples``'s LAST-RESORT tier for a one-word query an example's code answers.

Five round-2 rows recorded the same gap (docs/ROUND2_REVIEW.md RD2-078, RD2-088, RD2-097, RD2-121, RD2-203):
a served example's own code does exactly what a one-word query names (``cell.GetStyle()`` for ``style``,
``sheet.Cells.Merge(...)`` for ``merge``, ``message.save_to_eml(...)`` for ``save_to_eml``), yet the query is
an honest miss because no title holds the word.

The tier runs only when the exact, lexical and vector stages returned no example. It admits at most three
examples, each labelled ``confidence="loose"``, ``source="code"``, ``coverage=0.0`` and its own
``match_basis``. What admits an example, measured on the 32 committed pilots (the numbers are in the module
comment of ``find_examples``):

- a COMPOUND identifier query (``save_to_eml``) that the code holds as a whole identifier; or
- one PLAIN word that names a member the code CALLS or reaches through - the member itself or its get/set
  accessor (``GetStyle`` -> ``style``) - and that a type of this scope's own index declares.

Strings, comments, local variables, enum constants, members no indexed type declares, the eight generic
verbs, queries of two or more words and words shorter than four characters never admit. The last tests pin
those measured limits, including the two recorded queries that stay open (``load``, ``hello world``).

Offline and deterministic: small in-test generations published through the real ``publish_generation``, and
read-only copies of the committed ``infra/demo-manifests`` for the recorded queries. The embedding gateway is
replaced by a provider whose ``embed`` raises, as the standalone image behaves with no gateway. No clock, no
network, no skip.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.indexing.publisher import publish_generation
from foss_mcp.mcp import server as server_module
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools import find_examples as find_examples_module
from foss_mcp.mcp.tools.find_examples import (
    MATCH_BASIS_LOOSE_CODE,
    MATCH_BASIS_TITLE_WORD,
    MATCH_CONFIDENCE_LOOSE,
    ExampleMatch,
    NoExampleFound,
    find_examples,
)
from foss_mcp.mcp.tools.lookup import TaskAnswer, lookup
from foss_mcp.mcp.tools.search_symbols import MATCH_EXACT
from foss_mcp.mcp.tools.vector_guard import _set_guard
from foss_mcp.normalization.chunker import chunk_document
from foss_mcp.normalization.document_schema import Provenance, SourceKind, make_document
from tests.indexing.test_index_writers import DeterministicEmbeddingProvider

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"

SCOPE = Scope(family="cells", platform="net")
COMMIT = "10a363830fea952c29df20fdb37d35ad3a881433"
EXAMPLE_PREFIX = "Example: "


class _NoGatewayEmbeddingProvider:
    """What the standalone image has when no embedding gateway is configured: embedding fails."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("no embedding gateway in this deployment")


@pytest.fixture(autouse=True)
def _no_embedding_gateway(monkeypatch: pytest.MonkeyPatch) -> object:
    monkeypatch.setattr(find_examples_module, "GatewayEmbeddingProvider", _NoGatewayEmbeddingProvider)
    _set_guard(None)
    yield None
    _set_guard(None)


def _symbol(fqn: str, members: str) -> str:
    return f"FQN: {fqn}\nKind: class_declaration\nA type.\n\n{members}\n\nSource-Commit: {COMMIT}"


CELL_SYMBOL = _symbol(
    "Aspose.Cells_FOSS.Cell",
    "Methods:\n"
    "  - GetStyle() -> Style\n"
    "  - SetStyle(style: Style) -> void\n"
    "  - Merge(rows: int, columns: int) -> void\n"
    "  - Load(path: string) -> void\n"
    "  - Tag() -> string\n"
    "  - Replace(old: string, new: string) -> void\n"
    "  - Rect() -> Area\n\n"
    "Properties:\n"
    "  - Encoding: Encoding (writable)\n"
    "  - Font: Font (writable)\n"
    "  - Column: int (read-only)\n"
    "  - Cells: Cells (read-only)",
)
MESSAGE_SYMBOL = _symbol("Aspose.Cells_FOSS.Message", "Methods:\n  - save_to_eml(path: string) -> void")


def _example(title: str, code: str, *, extra_lines: str = "") -> str:
    return f"FQN: Example: {title}\nKind: verified_example\n{extra_lines}Example:\n{code}\nSource-Commit: {COMMIT}"


def _publish(root: Path, texts: list[str]) -> GenerationManifestStore:
    """One generation whose chunks have exactly *texts*, published through the real publisher."""
    store = GenerationManifestStore(root)
    body = "\n\n".join(f"## section {index}\n\n{text}" for index, text in enumerate(texts))
    doc = make_document(
        source_kind=SourceKind.SELF_EXTRACTED,
        content_type="api_surface",
        provenance=Provenance(repository="aspose-cells-foss/Aspose.Cells-FOSS-for-.NET", commit=COMMIT),
        evidence_refs=(),
        title="cells/net synthetic",
        body=body,
    )
    chunks = chunk_document(doc)
    assert [chunk.text for chunk in chunks] == texts
    lease = store.acquire_lease("cells::net::self_extracted", "worker-1", "pending")
    publish_generation(
        store,
        family="cells",
        platform="net",
        source_kind="self_extracted",
        expected_active=None,
        chunks=chunks,
        embedding_provider=DeterministicEmbeddingProvider(),
        lease=lease,
    )
    return store


def _store(tmp_path: Path, *examples: str) -> GenerationManifestStore:
    return _publish(tmp_path / "m", [CELL_SYMBOL, MESSAGE_SYMBOL, *examples])


def _titles(result: object) -> list[str]:
    assert isinstance(result, list), result
    return [match.fqn[len(EXAMPLE_PREFIX) :] for match in result]


def _assert_loose(result: object) -> list[ExampleMatch]:
    """Every match of the tier says what it is: loose, from code, its own basis, no relevance number."""
    assert isinstance(result, list) and result, result
    assert 1 <= len(result) <= 3
    for match in result:
        assert match.confidence == MATCH_CONFIDENCE_LOOSE
        assert match.match_basis == MATCH_BASIS_LOOSE_CODE
        assert match.source == "code"
        assert match.coverage == 0.0
        assert match.found is True
        assert match.verification and match.source_commit == match.source_commit.strip()
    return result


PAD_TITLE = "Print a Greeting"
PAD = _example(PAD_TITLE, 'Console.WriteLine("greetings");')


# --- what the tier admits -------------------------------------------------------------------------


def test_a_get_accessor_call_answers_the_word_it_names(tmp_path: Path) -> None:
    styled = _example("Apply a bold header", "var header = sheet.Cells[0].GetStyle();")
    result = find_examples(_store(tmp_path, styled, PAD), SCOPE, "style")
    matches = _assert_loose(result)
    assert _titles(result) == ["Apply a bold header"]
    assert matches[0].snippet == "var header = sheet.Cells[0].GetStyle();"
    assert matches[0].source_commit == COMMIT


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("merge", "sheet.Cells.Merge(0, 0, 1, 3);"),
        ("font", "style.Font.IsBold = true;"),
        ("style", "cell.SetStyle(header);"),
        ("Merge", "sheet.Cells.Merge(0, 0, 1, 3);"),
        ("encoding", "sheet.Encoding.Apply();"),
        ("rect", "var area = sheet.Rect();"),
    ],
    ids=[
        "method-call",
        "reached-through-property",
        "set-accessor",
        "any-case",
        "the-library-s-own-encoding",
        "the-library-s-own-rect",
    ],
)
def test_a_declared_member_the_code_calls_or_reaches_through_answers(
    tmp_path: Path, query: str, code: str
) -> None:
    store = _store(tmp_path, _example("Restrict edits and combine a header block", code), PAD)
    result = find_examples(store, SCOPE, query)
    _assert_loose(result)
    assert _titles(result) == ["Restrict edits and combine a header block"]


def test_a_compound_identifier_answers_as_a_whole_identifier(tmp_path: Path) -> None:
    # "save_to_eml" misses the lexical stage because its required piece "to" is a stop word no chunk token
    # holds; the code holds the identifier itself.
    saved = _example("Write a Message and Read It Back", "message.save_to_eml(output);")
    store = _store(tmp_path, saved, PAD)
    result = find_examples(store, SCOPE, "save_to_eml")
    _assert_loose(result)
    assert _titles(result) == ["Write a Message and Read It Back"]
    # the whole identifier, never a fragment of a longer one or the same words apart
    other = _example("Write Elsewhere", "message.save_to_eml_file(output);\nsave = to = eml;")
    assert isinstance(find_examples(_store(tmp_path / "o", other, PAD), SCOPE, "save_to_eml"), NoExampleFound)


def test_at_most_three_examples_most_uses_first_and_top_k_is_respected(tmp_path: Path) -> None:
    examples = [
        _example(f"Header Variant {index}", "\n".join(["cell.GetStyle();"] * index)) for index in range(1, 6)
    ]
    store = _store(tmp_path, *examples, *[_example(f"Pad {i}", f"pad{i}();") for i in range(4)])
    result = find_examples(store, SCOPE, "style", top_k=50)
    assert len(_assert_loose(result)) == 3
    assert _titles(result) == ["Header Variant 5", "Header Variant 4", "Header Variant 3"]
    assert _titles(find_examples(store, SCOPE, "style", top_k=1)) == ["Header Variant 5"]


def test_a_failing_example_is_served_after_the_working_ones(tmp_path: Path) -> None:
    broken = _example(
        "Broken Header", "cell.GetStyle();\ncell.GetStyle();", extra_lines="Runtime-Status: failed\n"
    )
    working = _example("Working Header", "cell.GetStyle();")
    result = find_examples(_store(tmp_path, broken, working, PAD), SCOPE, "style")
    assert _titles(result) == ["Working Header", "Broken Header"]


# --- the tier is a last resort --------------------------------------------------------------------


def test_a_lexical_answer_is_returned_alone_and_unchanged(tmp_path: Path) -> None:
    titled = _example("Set the Style of a Cell", "cell.GetStyle();")
    code_only = _example("Apply a bold header", "cell.GetStyle();")
    result = find_examples(_store(tmp_path, titled, code_only, PAD), SCOPE, "style")
    assert _titles(result) == ["Set the Style of a Cell"]
    assert [(m.source, m.match_basis, m.confidence) for m in result] == [  # type: ignore[union-attr]
        ("lexical", MATCH_BASIS_TITLE_WORD, "confident")
    ]


def test_the_tier_is_not_consulted_when_an_earlier_stage_answered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_args: object, **_kwargs: object) -> list[str]:
        raise AssertionError("the last-resort tier ran although an earlier stage had answered")

    monkeypatch.setattr(find_examples_module, "_loose_code_doc_ids", _boom)
    store = _store(tmp_path, _example("Set the Style of a Cell", "cell.GetStyle();"), PAD)
    assert _titles(find_examples(store, SCOPE, "style")) == ["Set the Style of a Cell"]
    assert _titles(find_examples(store, SCOPE, "Example: Set the Style of a Cell")) == [
        "Set the Style of a Cell"
    ]


def test_a_vector_answer_wins_over_the_code_tier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = _store(tmp_path, _example("Apply a bold header", "cell.GetStyle();"), PAD)
    key = "cells::net::self_extracted"
    manifest = store.read_generation(key, store.read_active(key) or "")
    (vector,) = [
        point["vector"]
        for point in manifest.payload["vector_index"]["points"]
        if f"FQN: Example: {PAD_TITLE}" in point["text"]
    ]

    class _PointsAtThePad:
        def embed(self, texts: list[str]) -> list[list[float]]:
            return [list(vector) for _ in texts]

    monkeypatch.setattr(find_examples_module, "GatewayEmbeddingProvider", _PointsAtThePad)
    result = find_examples(store, SCOPE, "style")
    assert isinstance(result, list) and result
    assert {match.source for match in result} == {"vector"}


def test_a_loose_code_match_never_makes_lookup_answer_exact(tmp_path: Path) -> None:
    # lookup composes find_examples (top_k=1) and calls an example whose coverage is 1.0 an exact answer;
    # the tier reports 0.0, so a loose code match can never be promoted. "save_to_eml" names no symbol of
    # this generation as a type, so only the example can explain it.
    store = _publish(
        tmp_path / "m", [CELL_SYMBOL, _example("Write a Message", "message.save_to_eml(output);"), PAD]
    )
    answer = lookup(store, SCOPE, "save_to_eml")
    assert isinstance(answer, TaskAnswer), answer
    assert answer.example is not None and answer.example.match_basis == MATCH_BASIS_LOOSE_CODE
    assert answer.match_quality != MATCH_EXACT


def test_the_registered_server_tool_serves_the_tier(tmp_path: Path) -> None:
    store = _store(tmp_path, _example("Apply a bold header", "cell.GetStyle();"), PAD)
    tool = server_module._wrap_find_examples(store, SCOPE)
    _assert_loose(tool(query="style"))


def test_the_production_function_calls_the_tier_after_the_vector_fallback() -> None:
    source = (REPO_ROOT / "src" / "foss_mcp" / "mcp" / "tools" / "find_examples.py").read_text(
        encoding="utf-8"
    )
    body = source[source.index("def find_examples(") : source.index("def _vector_fallback(")]
    assert body.count("_loose_code_doc_ids(") == 1
    assert body.index("_vector_fallback(") < body.index("_loose_code_doc_ids(")


# --- what the tier never admits (the measured limits) ---------------------------------------------


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("style", '// cell.GetStyle();\nConsole.WriteLine("greetings");'),
        ("style", '/* cell.GetStyle(); */\nConsole.WriteLine("cell.GetStyle()");'),
        ("style", 'var raw = @"C:\\cell.GetStyle()";'),
        ("style", "var style = 1;\nUse(style);"),
        ("style", "helper.MakeStyle();"),
        ("flange", "bracket.Flange();"),
        ("column", "chart.Add(ChartType.Column, 1);"),
        ("column", "sheet.Cells.Columns[0].Width = 20.0;"),
        ("cells", "sheet.Cells.Merge(0, 0, 1, 3);"),
        ("tag", "cell.Tag();"),
        ("load", "cell.Load(path);"),
        ("bold header", 'var label = "Bold Header";\ncell.GetStyle();'),
        ("GetFont", "cell.GetStyle();"),
        ("replace", 'var clean = text.Replace("a", "b");'),
        ("encoding", "var bytes = System.Text.Encoding.UTF8.GetBytes(name);"),
        ("rect", "var area = image.Rect(0, 0, 1, 1);"),
        ("font", "using Aspose.Cells_FOSS.Font.Extra;\nsheet.Calculate();"),
    ],
    ids=[
        "line-comment",
        "block-comment-and-string",
        "verbatim-string",
        "local-variable",
        "member-nobody-declares-as-this-word",
        "member-no-indexed-type-declares",
        "enum-style-constant-not-called",
        "plural-indexed-not-called",
        "family-word",
        "shorter-than-four",
        "generic-verb-even-when-declared-and-called",
        "two-words",
        "compound-not-in-code",
        "string-method-the-library-also-declares",
        "runtime-namespace-chain",
        "runtime-package-call",
        "import-line",
    ],
)
def test_the_tier_stays_an_honest_miss(tmp_path: Path, query: str, code: str) -> None:
    store = _store(tmp_path, _example("Print a Report", code), PAD)
    result = find_examples(store, SCOPE, query)
    assert isinstance(result, NoExampleFound), result


def test_a_generation_with_no_declaring_type_admits_no_plain_word(tmp_path: Path) -> None:
    bare = _symbol("Aspose.Cells_FOSS.Empty", "Methods:\n  - Nothing() -> void")
    store = _publish(tmp_path / "m", [bare, _example("Apply a bold header", "cell.GetStyle();"), PAD])
    assert isinstance(find_examples(store, SCOPE, "style"), NoExampleFound)


# --- the recorded queries over the committed generations ------------------------------------------


def _real_store(tmp_path: Path, pilot: str) -> GenerationManifestStore:
    root = tmp_path / "m"
    shutil.copytree(DEMO_MANIFESTS / f"{pilot}__self_extracted", root / f"{pilot}__self_extracted")
    return GenerationManifestStore(root)


@pytest.mark.parametrize(
    ("pilot", "query", "evidence"),
    [
        ("cells__net", "style", "GetStyle("),
        ("cells__net", "merge", ".Merge("),
        ("cells__rust", "style", "get_style("),
        ("cells__rust", "font", "get_font_mut("),
        ("cells__python", "font", ".font."),
        ("cells__python", "style", ".style."),
        ("email__cpp", "save_to_eml", "save_to_eml("),
    ],
)
def test_a_recorded_query_is_answered_by_an_example_whose_code_does_it(
    tmp_path: Path, pilot: str, query: str, evidence: str
) -> None:
    """The property that survives a data regeneration: the query answers, and an answered example's code
    holds the call. A regenerated title naming the word may answer through the lexical stage instead; a
    match of this tier is always labelled loose."""
    family, platform = pilot.split("__")
    result = find_examples(_real_store(tmp_path, pilot), Scope(family=family, platform=platform), query)
    assert isinstance(result, list) and result, result
    assert any(evidence.lower() in match.snippet.lower() for match in result), _titles(result)
    for match in result:
        if match.match_basis == MATCH_BASIS_LOOSE_CODE:
            assert (match.confidence, match.source, match.coverage) == ("loose", "code", 0.0)
    loose = [match for match in result if match.match_basis == MATCH_BASIS_LOOSE_CODE]
    assert len(loose) <= 3


@pytest.mark.parametrize(
    ("pilot", "query"),
    [
        ("cells__rust", "load"),
        ("cells__python", "load"),
        ("pdf__net", "save"),
        ("pdf__net", "hello world"),
        ("pdf__python", "replace"),
    ],
)
def test_the_recorded_queries_that_stay_open_are_never_answered_by_this_tier(
    tmp_path: Path, pilot: str, query: str
) -> None:
    """RD2-097 / RD2-088 ``load`` is one of the eight generic verbs (L-054's ``save`` rule and the
    title-anchor invariant); RD2-203 ``hello world`` is two words inside a string literal, and
    ``test_find_examples_generic_title_lead_in`` pins it as a miss; pdf/python ``replace`` (RD2-211) is
    only a Python string method in the served code."""
    family, platform = pilot.split("__")
    result = find_examples(_real_store(tmp_path, pilot), Scope(family=family, platform=platform), query)
    if isinstance(result, list):
        assert all(match.match_basis != MATCH_BASIS_LOOSE_CODE for match in result), _titles(result)
