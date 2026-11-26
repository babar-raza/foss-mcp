"""Bare enum-constant and static-member names in ``search_symbols`` (TC-898, G3/REQ-G3-001).

Two causes made the fleet smoke miss them. (1) Enum constants are rendered under ``Members:``, which no
matching tier reads. (2) A static method WAS matched, but its declaring chunk is long and the server's
response budget excerpts a symbol chunk to its head, so the served answer never showed the member.

The rule proved here: a single identifier that is, case included, the whole name of an enum constant adds the
declaring enum as a ``partial`` ``enum_member`` match AFTER an answer that already exists - nothing that
answered before moves or changes, and a query nothing else answers stays the Miss it was (``lookup`` composes
a documentation answer on that Miss). A member match whose declaring line the served excerpt would hide names
that line in ``matched_members``; every other match is serialised exactly as before.

Offline: in-memory fixtures, plus copies of committed ``infra/demo-manifests`` pilot scopes.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from foss_mcp.indexing.gateway_embedding_provider import _API_KEY_ENV, _ENDPOINT_ENV
from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.indexing.lexical_index_writer import build_lexical_index
from foss_mcp.mcp.response_budget import ITEM_TEXT_CAP, apply_budget
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.server import _to_jsonable
from foss_mcp.mcp.tools.get_symbol import extract_fqn
from foss_mcp.mcp.tools.lookup import TaskAnswer, lookup
from foss_mcp.mcp.tools.search_symbols import (
    MATCH_EXACT,
    MATCH_PARTIAL,
    MemberMatch,
    Miss,
    SymbolMatch,
    _enum_matches_to_append,
    search_symbols,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
SCOPE = Scope(family="sample", platform="python")
_GENERATION_ID = "gen-tc898-member-names"


@pytest.fixture(autouse=True)
def _no_embedding_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(_ENDPOINT_ENV, raising=False)
    monkeypatch.delenv(_API_KEY_ENV, raising=False)


class _InMemoryStore:
    def __init__(self, *chunk_texts: str) -> None:
        chunks = [SimpleNamespace(text=text) for text in chunk_texts]
        lexical = build_lexical_index(chunks, [f"chunk-{i}" for i in range(len(chunks))], _GENERATION_ID)  # type: ignore[arg-type]
        self._manifest = SimpleNamespace(payload={"lexical_index": lexical})

    def read_active(self, scope: str) -> str:
        return _GENERATION_ID

    def read_generation(self, scope: str, generation_id: str) -> SimpleNamespace:
        return self._manifest


def _chunk(fqn: str, header: str = "", *items: str) -> str:
    lines = [f"FQN: {fqn}", "Kind: enum" if header == "Members:" else "Kind: class"]
    if header:
        lines.append("")
        lines.append(header)
        lines.extend(f"  - {item}" for item in items)
    return "\n".join(lines) + "\n"


def _search(store: object, query: str, **kwargs: int) -> object:
    return search_symbols(store, SCOPE, query, **kwargs)  # type: ignore[arg-type]


def _matches(result: object) -> list[SymbolMatch]:
    assert isinstance(result, list), f"expected a list of matches, got {result!r}"
    return result


def _fqns(result: object) -> list[str]:
    return [extract_fqn(match.text) or "" for match in _matches(result)]


def _lines(match: SymbolMatch) -> tuple[str, ...]:
    assert isinstance(match, MemberMatch), match
    return match.matched_members


# Enough earlier member lines to push whatever follows them out of the served head excerpt.
_FILLER = tuple(f"filler{index:03d}(argument: str) -> None" for index in range(80))


def _served(result: object, query: str, family: str = "sample") -> list[dict]:
    payload, _notes = apply_budget("search_symbols", _to_jsonable(result), query=query, family=family)
    return payload  # type: ignore[return-value]


# A type whose NAME answers "NOT_DEFINED" (bag of words), so there is an answer to add the member match to.
_ANCHOR = _chunk("sample.NotDefinedHandler")


# ---- enum constants ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "item",
    [
        "NOT_DEFINED",
        "NOT_DEFINED = ('NotDefined')",
        "NOT_DEFINED = 0  (nothing chosen)",
        "NOT_DEFINED(String)",
    ],
)
def test_a_bare_enum_constant_adds_its_declaring_enum_as_a_labelled_member_match(item: str) -> None:
    store = _InMemoryStore(_ANCHOR, _chunk("sample.FillType", "Members:", item), _chunk("sample.Other"))

    result = _matches(_search(store, "NOT_DEFINED"))

    assert _fqns(result) == ["sample.NotDefinedHandler", "sample.FillType"]
    assert result[0].match_kind == "bag_of_words" and result[0].match_quality == MATCH_EXACT
    assert result[1].match_kind == "enum_member"
    assert result[1].match_quality == MATCH_PARTIAL, "a bare member word is never labelled exact"
    assert not isinstance(result[1], MemberMatch), "the served text already shows the constant"
    assert result[0].total_matches == 2


def test_an_enum_constant_the_excerpt_would_hide_travels_in_matched_members() -> None:
    constants = [f"FILLER_CONSTANT_{index:04d} = {index}" for index in range(120)]
    store = _InMemoryStore(_ANCHOR, _chunk("sample.Huge", "Members:", *constants, "NOT_DEFINED = -1"))

    result = _matches(_search(store, "NOT_DEFINED"))

    assert result[1].match_kind == "enum_member"
    assert _lines(result[1]) == ("Members: NOT_DEFINED = -1",)
    served = _served(result, "NOT_DEFINED")
    assert "NOT_DEFINED = -1" not in served[1]["text"]
    assert served[1]["matched_members"] == ["Members: NOT_DEFINED = -1"]


def test_the_added_enums_follow_the_whole_existing_answer_in_a_stable_order_across_pages() -> None:
    members = [_chunk(f"sample.Owner{index}", "Properties:", "text: str") for index in range(9)]
    enums = [_chunk(f"sample.Kind{index}", "Members:", "TEXT = 'Text'") for index in range(4)]
    before = _fqns(_search(_InMemoryStore(*members), "TEXT", top_k=100))

    first = _matches(_search(_InMemoryStore(*members, *enums), "TEXT", top_k=10))
    second = _matches(_search(_InMemoryStore(*members, *enums), "TEXT", top_k=10, offset=10))

    assert _fqns(first)[:9] == before
    assert sorted(_fqns(first)[9:] + _fqns(second)) == [f"sample.Kind{index}" for index in range(4)]
    assert first[0].total_matches == 13 and first[0].next_offset == 10
    assert [match.match_kind for match in first[:9]] == ["member_declared"] * 9
    assert {match.match_quality for match in first[:9]} == {MATCH_EXACT}
    reversed_store = _InMemoryStore(*members, *reversed(enums))
    assert _fqns(_search(reversed_store, "TEXT", top_k=10))[9] == _fqns(first)[9]


def test_a_constant_nothing_else_answers_stays_a_miss_that_names_its_enum() -> None:
    store = _InMemoryStore(_chunk("sample.FillType", "Members:", "NOT_DEFINED = 'NotDefined'"))

    result = _search(store, "NOT_DEFINED")

    assert isinstance(result, Miss)
    assert result.reason == "no symbol matches 'NOT_DEFINED'"
    assert "sample.FillType.NOT_DEFINED" in result.suggestions


@pytest.mark.parametrize(
    "query",
    [
        "not_defined",  # the case is part of the constant's name
        "Not_Defined",
        "NOT_DEFINE",  # not the whole name
        "NOT_DEFINEDX",
        "FillType.NOT_DEFINED",  # qualified: today's answer is kept
        "the NOT_DEFINED value",  # a sentence
    ],
)
def test_anything_but_the_bare_case_exact_constant_name_adds_no_enum_member_match(query: str) -> None:
    store = _InMemoryStore(_ANCHOR, _chunk("sample.FillType", "Members:", "NOT_DEFINED = 'NotDefined'"))

    result = _search(store, query)

    if not isinstance(result, Miss):
        assert all(match.match_kind != "enum_member" for match in result)


def test_a_constant_shorter_than_the_fragment_floor_keeps_todays_answer() -> None:
    store = _InMemoryStore(_chunk("sample.Xy"), _chunk("sample.Axis", "Members:", "X", "XY"))

    for query in ("X", "XY"):
        result = _search(store, query)
        assert isinstance(result, Miss) or all(match.match_kind != "enum_member" for match in result), query


def test_an_example_or_doc_chunk_is_never_an_enum_member_match() -> None:
    store = _InMemoryStore(_ANCHOR, _chunk("Doc: constants", "Members:", "NOT_DEFINED"))

    assert _fqns(_search(store, "NOT_DEFINED")) == ["sample.NotDefinedHandler"]


def test_type_name_hits_and_member_hits_stay_ahead_of_the_added_enum() -> None:
    store = _InMemoryStore(
        _chunk("sample.enums.NodeType", "Members:", "Document = 'document'"),
        _chunk("sample.model.Document"),
        _chunk("sample.legacy.Document"),
        _chunk("sample.model.Node", "Properties:", "Document: Document (read-only)"),
    )

    result = _matches(_search(store, "Document"))

    assert [match.match_kind for match in result] == [
        "final_segment",
        "final_segment",
        "member_declared",
        "enum_member",
    ]
    assert _fqns(result)[3] == "sample.enums.NodeType"


def test_an_enum_that_already_answered_keeps_its_place_and_label() -> None:
    store = _InMemoryStore(_chunk("sample.Binormal", "Members:", "Binormal"))

    result = _matches(_search(store, "Binormal"))

    assert [(match.match_kind, match.match_quality) for match in result] == [("final_segment", MATCH_EXACT)]
    assert not isinstance(result[0], MemberMatch)


def test_a_type_already_answering_under_another_name_is_not_added_again() -> None:
    documents = {
        "shell": {"text": "FQN: sample.Kind\nKind: enum\nDefined-In: sample.defs.Kind\n"},
        "definition": {"text": _chunk("sample.defs.Kind", "Members:", "AUTO")},
        "other": {"text": _chunk("sample.Mode", "Members:", "AUTO")},
    }
    items = {"definition": "AUTO", "other": "AUTO"}

    assert _enum_matches_to_append(documents, ["shell"], items, {}) == ["other"]
    assert _enum_matches_to_append(documents, [], items, {"definition": 2.0}) == ["definition", "other"]


# ---- matched_members: a declaring line the excerpt would hide travels with the member match ----------


def test_a_static_member_match_names_its_declaring_line_when_the_excerpt_cuts_it_off() -> None:
    line = "fromFile(path: String) -> Scene [static]"
    store = _InMemoryStore(_chunk("sample.Scene", "Methods:", *_FILLER, line))

    result = _matches(_search(store, "fromFile"))

    assert result[0].match_kind == "member_declared"
    assert _lines(result[0]) == (f"Methods: {line}",)
    assert result[0].text.index("fromFile") > ITEM_TEXT_CAP
    served = _served(result, "fromFile")
    assert "fromFile" not in served[0]["text"]
    assert served[0]["matched_members"] == [f"Methods: {line}"]


def test_a_declared_line_wins_over_an_inherited_one_and_one_bounded_line_is_given() -> None:
    long_line = "save(" + "x" * 400 + ")"
    inherited = "save() -> None  (inherited from sample.Base)"
    store = _InMemoryStore(_chunk("sample.Book", "Methods:", *_FILLER, inherited, long_line))

    (line,) = _lines(_matches(_search(store, "save"))[0])

    assert line.startswith("Methods: save(xxx") and line.endswith("...")
    assert len(line) == 160


@pytest.mark.parametrize("query", ["fromFile", "Scene.fromFile", "Scene"])
def test_a_match_whose_line_the_served_text_shows_serialises_exactly_as_before(query: str) -> None:
    store = _InMemoryStore(_chunk("sample.Scene", "Methods:", "fromFile(path) -> Scene [static]", *_FILLER))

    result = _matches(_search(store, query))

    assert not isinstance(result[0], MemberMatch)
    served = _to_jsonable(result)
    assert "matched_members" not in served[0]
    assert list(served[0])[-1] == "match_kind"
    assert query.split(".")[-1] in _served(result, query)[0]["text"]


def test_the_line_is_added_exactly_when_the_servers_excerpt_drops_it() -> None:
    """Slide one member line across the excerpt boundary: it travels in ``matched_members`` if and only if the
    server's own excerpt of that very answer no longer contains it."""
    line = "fromFile(path: String) -> Scene [static]"
    seen = set()
    for before in range(20, 60):
        store = _InMemoryStore(_chunk("sample.Scene", "Methods:", *_FILLER[:before], line, *_FILLER[before:]))
        result = _matches(_search(store, "fromFile"))
        item = _served(result, "fromFile")[0]
        assert (line in item["text"]) is not ("matched_members" in item), before
        seen.add("matched_members" in item)
    assert seen == {True, False}


def test_the_added_lines_never_push_a_match_out_of_a_full_answer() -> None:
    """Pages that fill the response budget: with or without the lines the very same matches are served, and the
    best match still names its line."""
    chunks = [
        _chunk(
            f"sample.Owner{index:02d}",
            "Methods:",
            *_FILLER,
            f"fromFile(path: str) -> Owner{index:02d}" + "y" * 90,
        )
        for index in range(30)
    ]
    store = _InMemoryStore(*chunks)
    squeezed = 0
    for top_k in range(8, 31):
        result = _matches(_search(store, "fromFile", top_k=top_k))
        stripped = [
            SymbolMatch(**{k: v for k, v in vars(m).items() if k != "matched_members"}) for m in result
        ]
        served = _served(result, "fromFile")
        assert [item["doc_id"] for item in served] == [
            item["doc_id"] for item in _served(stripped, "fromFile")
        ]
        assert "matched_members" in served[0]
        squeezed += sum(isinstance(m, MemberMatch) for m in result) < len(result)
    assert squeezed, "no page was ever near enough to the cap to leave a line off"


# ---- the real committed pilots the smoke named -----------------------------------------------------

_REAL_FOUND = (
    ("3d", "java", "BINORMAL", "enum_member", "com.aspose.threed.VertexElementType"),
    ("3d", "python", "CONSTANT", "enum_member", "aspose.threed.animation.Interpolation.Interpolation"),
    ("email", "net", "MessageClass", "enum_member", "Aspose.Email.Foss.Msg.CommonMessagePropertyId"),
    ("3d", "java", "fromFile", "member_declared", "com.aspose.threed.Scene"),
    ("pdf", "net", "IntToRotation", "member_declared", "Aspose.Pdf.Page"),
    ("slides", "cpp", "build_picture_frame_xml", "member_declared", "Aspose::Slides::Foss::ShapeCollection"),
)
# The residue this card could not close inside search_symbols: nothing else answers these constants, so they
# stay a Miss whose suggestions name declaring enums.
_REAL_STILL_MISSING = (
    ("slides", "java", "NOT_DEFINED"),
    ("slides", "cpp", "NOT_DEFINED"),
    ("slides", "python", "NOT_DEFINED"),
    ("pdf", "java", "CHANGE"),
)
_REAL_PILOTS = sorted(
    {case[:2] for case in (*_REAL_FOUND, *_REAL_STILL_MISSING)} | {("pdf", "python"), ("email", "cpp")}
)


@pytest.fixture(scope="module")
def real_store(tmp_path_factory: pytest.TempPathFactory) -> GenerationManifestStore:
    root = tmp_path_factory.mktemp("tc898-demo")
    for family, platform in _REAL_PILOTS:
        name = f"{family}__{platform}__self_extracted"
        shutil.copytree(DEMO_MANIFESTS / name, root / name)
    return GenerationManifestStore(root)


@pytest.mark.parametrize(("family", "platform", "query", "kind", "owner"), _REAL_FOUND)
def test_the_smokes_bare_member_names_are_served_on_the_first_page_with_the_declaring_line(
    real_store: GenerationManifestStore, family: str, platform: str, query: str, kind: str, owner: str
) -> None:
    result = _matches(search_symbols(real_store, Scope(family=family, platform=platform), query))

    hits = {extract_fqn(match.text): match for match in result if match.match_kind == kind}
    assert owner in hits, [(extract_fqn(m.text), m.match_kind) for m in result]
    (item,) = [item for item in _served(result, query, family) if item["doc_id"] == hits[owner].doc_id]
    assert query in item["text"] or query in item["matched_members"][0]


@pytest.mark.parametrize(("family", "platform", "query"), _REAL_STILL_MISSING)
def test_a_real_constant_nothing_else_answers_is_still_a_miss_with_a_suggestion(
    real_store: GenerationManifestStore, family: str, platform: str, query: str
) -> None:
    result = search_symbols(real_store, Scope(family=family, platform=platform), query)

    assert isinstance(result, Miss)
    assert any(suggestion.endswith(query) for suggestion in result.suggestions), result.suggestions


def test_pdf_python_text_keeps_its_first_page_and_lists_the_enums_after_the_text_members(
    real_store: GenerationManifestStore,
) -> None:
    scope = Scope(family="pdf", platform="python")
    everything = _matches(search_symbols(real_store, scope, "TEXT", top_k=100))
    kinds = [match.match_kind for match in everything]
    first_enum = kinds.index("enum_member")

    assert first_enum >= 10, "the enum matches follow the answer that already existed"
    assert set(kinds[first_enum:]) == {"enum_member"}
    assert {"aspose_pdf.forms.FieldType", "aspose_pdf.annotations.AnnotationType"} <= {
        extract_fqn(match.text) for match in everything[first_enum:]
    }


def test_lookup_still_answers_an_unanswered_constant_from_the_documentation(
    real_store: GenerationManifestStore,
) -> None:
    answer = lookup(real_store, Scope(family="email", platform="cpp"), "ptyp_object")

    assert isinstance(answer, TaskAnswer), answer
