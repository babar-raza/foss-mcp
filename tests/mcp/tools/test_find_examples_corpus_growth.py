"""G3/TC-905 (REQ-G3-014): adding examples to a library never takes a ``find_examples`` answer away.

Why it did. Several admission rules read the WHOLE example set of a scope: the rare-code-word tier needs the
word in fewer than half of the examples, needs it twice unless only one example holds it, and above
``_RARE_CODE_WORD_MAX_SCOPE_EXAMPLES`` examples needs an upstream README description to name it; a generic
README example's opening sentence anchors one word only while that word is not ubiquitous. Adding 274 drafted
examples to the ten python pilots measured, among others, html/python losing 93 of 215 answered single words
(``css``, ``htmldocument``, ``mutationobserver``) and slides/python 108 of 280 (``autoshape``, ``shapetype``).

The rule (``MATCH_BASIS_LOOSE_WORD``): when every earlier stage misses, ONE word is still answered, loosely, by
an example whose code holds it while at least two of the scope's examples do not - the exact set of words the
rare-code-word tier could have answered over any part of the scope's examples - or by a generic-titled example
whose opening sentence names it. Both conditions can only stay true when examples are added.

Offline and deterministic: small in-test generations published through the real ``publish_generation``, and
grown COPIES of the committed ``infra/demo-manifests`` (nothing in the repository is written). The embedding
gateway is replaced by a provider whose ``embed`` raises, as the standalone image behaves with no gateway. No
clock, no network, no skip.
"""

from __future__ import annotations

import functools
import itertools
import json
import re
import shutil
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import pytest

from foss_mcp.indexing.generation_manifest import GenerationManifestStore
from foss_mcp.indexing.lexical_index_writer import doc_id, tokenize
from foss_mcp.indexing.publisher import publish_generation
from foss_mcp.mcp import server as server_module
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools import find_examples as find_examples_module
from foss_mcp.mcp.tools.find_examples import (
    MATCH_BASIS_LOOSE_CODE,
    MATCH_BASIS_LOOSE_WORD,
    MATCH_BASIS_RARE_CODE_WORD,
    MATCH_BASIS_TITLE_WORD,
    MATCH_CONFIDENCE_CONFIDENT,
    MATCH_CONFIDENCE_LOOSE,
    ExampleMatch,
    NoExampleFound,
    find_examples,
    is_verified_example_text,
)
from foss_mcp.mcp.tools.lookup import TaskAnswer, lookup
from foss_mcp.mcp.tools.search_symbols import MATCH_EXACT, scope_key
from foss_mcp.mcp.tools.vector_guard import _set_guard
from foss_mcp.normalization.chunker import chunk_document
from foss_mcp.normalization.document_schema import Provenance, SourceKind, make_document
from tests.indexing.test_index_writers import DeterministicEmbeddingProvider

REPO_ROOT = Path(__file__).resolve().parents[3]
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"

SCOPE = Scope(family="pdf", platform="net")
COMMIT = "10a363830fea952c29df20fdb37d35ad3a881433"
EXAMPLE_PREFIX = "Example: "

SYMBOL_CHUNK = f"FQN: Aspose.Pdf.Document\nKind: class_declaration\nA document.\nSource-Commit: {COMMIT}"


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


def _example(title: str, code: str, *, prose: str = "", extra_lines: str = "") -> str:
    description = f"\n{prose}\n\n" if prose else ""
    return (
        f"FQN: Example: {title}\nKind: verified_example\n{extra_lines}{description}"
        f"Example:\n{code}\nSource-Commit: {COMMIT}"
    )


def _padding(count: int, *, start: int = 0) -> list[str]:
    """*count* unrelated examples whose titles and code share no word with the queries below."""
    return [
        _example(f"Pad Topic {index}", f"pad{index} = Pad{index}()\npad{index}.run()")
        for index in range(start, start + count)
    ]


def _publish(root: Path, texts: Sequence[str]) -> GenerationManifestStore:
    """One generation whose chunks have exactly *texts*, published through the real publisher."""
    store = GenerationManifestStore(root)
    body = "\n\n".join(f"## section {index}\n\n{text}" for index, text in enumerate(texts))
    doc = make_document(
        source_kind=SourceKind.SELF_EXTRACTED,
        content_type="api_surface",
        provenance=Provenance(repository="aspose-pdf-foss/Aspose.PDF-FOSS-for-.NET", commit=COMMIT),
        evidence_refs=(),
        title="pdf/net synthetic",
        body=body,
    )
    chunks = chunk_document(doc)
    assert [chunk.text for chunk in chunks] == list(texts)
    lease = store.acquire_lease("pdf::net::self_extracted", "worker-1", "pending")
    publish_generation(
        store,
        family="pdf",
        platform="net",
        source_kind="self_extracted",
        expected_active=None,
        chunks=chunks,
        embedding_provider=DeterministicEmbeddingProvider(),
        lease=lease,
    )
    return store


def _library(root: Path, *examples: str) -> GenerationManifestStore:
    return _publish(root, [SYMBOL_CHUNK, *examples])


def _titles(result: object) -> list[str]:
    assert isinstance(result, list), result
    return [match.fqn[len(EXAMPLE_PREFIX) :] for match in result]


def _assert_loose_word(result: object, word: str) -> list[ExampleMatch]:
    """Every match of the tier says what it is - loose, its own basis, no relevance number - and really holds
    the word in its code: nothing is invented."""
    assert isinstance(result, list) and result, result
    assert 1 <= len(result) <= 3
    for match in result:
        assert match.confidence == MATCH_CONFIDENCE_LOOSE
        assert match.match_basis == MATCH_BASIS_LOOSE_WORD
        assert match.source == "code"
        assert match.coverage == 0.0
        assert match.found is True
        assert match.verification and match.source_commit == COMMIT
        assert word.lower() in match.snippet.lower(), match.fqn
    return result


MOUNT = _example("Mount a Bracket", "bracket = Bracket()\nbracket.flange()\nbracket.run()")
RAIL = _example("Mount a Rail", "rail = Rail()\nrail.flange()\nrail.run()")
SPINDLE = _example("Turn a Shaft", "shaft = Shaft()\nshaft.flange()\nshaft.run()")


# --- each way a growing library used to take an answer away ----------------------------------------------


def test_a_word_answered_at_the_cap_is_still_answered_past_it(tmp_path: Path) -> None:
    at_cap = _library(tmp_path / "a", MOUNT, *_padding(11))
    before = find_examples(at_cap, SCOPE, "flange")
    assert _titles(before) == ["Mount a Bracket"]
    assert {match.match_basis for match in before} == {MATCH_BASIS_RARE_CODE_WORD}  # type: ignore[union-attr]
    for pads in (12, 40):
        grown = _library(tmp_path / f"b{pads}", MOUNT, *_padding(pads))
        result = find_examples(grown, SCOPE, "flange")
        _assert_loose_word(result, "flange")
        assert _titles(result) == ["Mount a Bracket"]


def test_a_word_stays_answered_when_a_second_example_uses_it_once(tmp_path: Path) -> None:
    before = find_examples(_library(tmp_path / "a", MOUNT, *_padding(6)), SCOPE, "flange")
    assert _titles(before) == ["Mount a Bracket"]
    result = find_examples(_library(tmp_path / "b", MOUNT, RAIL, *_padding(6)), SCOPE, "flange")
    _assert_loose_word(result, "flange")
    assert sorted(_titles(result)) == ["Mount a Bracket", "Mount a Rail"]


def test_a_word_stays_answered_when_most_examples_come_to_use_it(tmp_path: Path) -> None:
    before = find_examples(_library(tmp_path / "a", MOUNT, *_padding(2)), SCOPE, "flange")
    assert _titles(before) == ["Mount a Bracket"]
    grown = _library(tmp_path / "b", MOUNT, RAIL, SPINDLE, *_padding(2))  # 3 of 5: no longer rare
    _assert_loose_word(find_examples(grown, SCOPE, "flange"), "flange")


def test_a_lead_in_answer_survives_the_word_becoming_ubiquitous(tmp_path: Path) -> None:
    quick = _example("Quick Start", "run()", prose="Resolve the computed gradient of a node.")
    pads = _padding(2)
    # twenty documents, "gradient" in one: the generic example's opening sentence anchors it
    symbols = [
        f"FQN: Aspose.Pdf.Part{index}\nKind: class_declaration\nA part.\nSource-Commit: {COMMIT}"
        for index in range(20)
    ]
    before = find_examples(_publish(tmp_path / "a", [*symbols, quick, *pads]), SCOPE, "gradient")
    assert _titles(before) == ["Quick Start"]
    assert [match.match_basis for match in before] == [MATCH_BASIS_TITLE_WORD]  # type: ignore[union-attr]
    # now far more than 12 percent of the documents hold it, and no new example anchors it
    shading = [
        f"FQN: Aspose.Pdf.Shade{index}\nKind: class_declaration\nA gradient.\nSource-Commit: {COMMIT}"
        for index in range(10)
    ]
    grown = _publish(tmp_path / "b", [*symbols, *shading, quick, *pads])
    after = find_examples(grown, SCOPE, "gradient")
    assert _titles(after) == ["Quick Start"]
    assert [(m.confidence, m.match_basis) for m in after] == [  # type: ignore[union-attr]
        (MATCH_CONFIDENCE_LOOSE, MATCH_BASIS_LOOSE_WORD)
    ]


def test_a_confident_title_answer_stays_confident_after_growth(tmp_path: Path) -> None:
    titled = _example("Weld a Flange Joint", "joint = Joint()\njoint.run()")
    for index, examples in enumerate(([titled, *_padding(2)], [titled, MOUNT, RAIL, *_padding(30)])):
        result = find_examples(_library(tmp_path / str(index), *examples), SCOPE, "flange")
        assert _titles(result)[0] == "Weld a Flange Joint"
        assert result[0].confidence == MATCH_CONFIDENCE_CONFIDENT  # type: ignore[index]


def test_no_chain_of_additions_ever_loses_a_word(tmp_path: Path) -> None:
    """Every subset of six examples is a library, every added example a growth step: a word answered by the
    smaller library is answered by the larger one."""
    base = _padding(2)
    additions = [
        MOUNT,
        RAIL,
        _example("Turn a Shaft", "shaft.flange()\nshaft.flange()\nshaft.chamfer()"),
        _example("Quick Start", "node.run()", prose="Resolve the computed gradient of a node."),
        _example("Plane a Board", 'board.chamfer("dovetail"); // knurl the grip'),
        _example("Grind an Edge", "edge.chamfer()\nedge.knurl()\nedge.flange()"),
    ]
    words = ["flange", "chamfer", "dovetail", "knurl", "gradient", "rail", "shaft", "board", "grip", "node"]
    answered: dict[frozenset[int], set[str]] = {}
    for size in range(len(additions) + 1):
        for chosen in itertools.combinations(range(len(additions)), size):
            root = tmp_path / "".join(map(str, chosen or ("none",)))
            store = _library(root, *base, *[additions[index] for index in chosen])
            answered[frozenset(chosen)] = {
                word for word in words if isinstance(find_examples(store, SCOPE, word), list)
            }
    lost = [
        (sorted(chosen), index, sorted(found - answered[chosen | {index}]))
        for chosen, found in answered.items()
        for index in range(len(additions))
        if index not in chosen and found - answered[chosen | {index}]
    ]
    assert lost == []
    assert answered[frozenset(range(len(additions)))] >= {
        "flange",
        "chamfer",
        "dovetail",
        "knurl",
        "gradient",
    }


# --- what the tier admits, and in which order ------------------------------------------------------------


def test_real_code_comes_before_a_string_or_comment_mention_and_a_failing_run_comes_last(
    tmp_path: Path,
) -> None:
    mention = _example("Print a Label", 'show("flange"); // flange flange flange')
    failing = _example("Bend a Pipe", "pipe.flange()", extra_lines="Runtime-Status: failed\n")
    store = _library(tmp_path / "m", mention, failing, MOUNT, RAIL, *_padding(12))
    result = find_examples(store, SCOPE, "flange", top_k=50)
    _assert_loose_word(result, "flange")
    titles = _titles(result)
    assert sorted(titles[:2]) == ["Mount a Bracket", "Mount a Rail"] and titles[2] == "Print a Label"
    assert _titles(find_examples(store, SCOPE, "flange", top_k=1)) == titles[:1]
    two = _library(tmp_path / "t", mention, failing, *_padding(13))
    assert _titles(find_examples(two, SCOPE, "flange")) == ["Print a Label", "Bend a Pipe"]


@pytest.mark.parametrize(
    ("query", "code", "pads"),
    [
        ("flange", "bracket.flange()", 0),
        ("flange", "bracket.flange()", 1),
        ("save", "bracket.save()", 13),
        ("load", "bracket.load()", 13),
        ("document", "bracket.document()", 13),
        ("pdf", "bracket.pdf()", 13),
        ("net", "bracket.net()", 13),
        ("flange gasket", "bracket.flange()\nbracket.gasket()", 13),
        ("the flange", "bracket.flange()", 13),
        ("zyzzyva", "bracket.flange()", 13),
        ("flan", "bracket.flange()", 13),
    ],
    ids=[
        "every-example-holds-it",
        "all-but-one-example-hold-it",
        "generic-verb-save",
        "generic-verb-load",
        "generic-noun-document",
        "family-word",
        "platform-word",
        "two-words",
        "two-words-with-filler",
        "absent-word",
        "fragment-of-a-word",
    ],
)
def test_the_tier_stays_an_honest_miss(tmp_path: Path, query: str, code: str, pads: int) -> None:
    store = _library(tmp_path / "m", _example("Mount a Bracket", code), *_padding(pads))
    assert isinstance(find_examples(store, SCOPE, query), NoExampleFound)


def test_a_word_only_in_the_prose_of_a_specifically_titled_example_is_a_miss(tmp_path: Path) -> None:
    prose_only = _example("Mount a Bracket", "bracket.run()", prose="Trims the flange edge.")
    assert isinstance(
        find_examples(_library(tmp_path / "m", prose_only, *_padding(13)), SCOPE, "flange"), NoExampleFound
    )


def test_the_tier_runs_only_after_every_earlier_stage_missed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _boom(*_args: object, **_kwargs: object) -> list[str]:
        raise AssertionError("the corpus-growth tier ran although an earlier stage had answered")

    monkeypatch.setattr(find_examples_module, "_loose_word_doc_ids", _boom)
    store = _library(tmp_path / "m", MOUNT, *_padding(5))
    assert _titles(find_examples(store, SCOPE, "flange")) == ["Mount a Bracket"]
    monkeypatch.setattr(find_examples_module, "_loose_code_doc_ids", lambda *_args: [])
    with pytest.raises(AssertionError):
        find_examples(_library(tmp_path / "n", MOUNT, *_padding(13)), SCOPE, "flange")


def test_a_loose_word_match_never_makes_lookup_answer_exact(tmp_path: Path) -> None:
    store = _library(tmp_path / "m", MOUNT, *_padding(13))
    answer = lookup(store, SCOPE, "flange")
    assert isinstance(answer, TaskAnswer), answer
    assert answer.example is not None and answer.example.match_basis == MATCH_BASIS_LOOSE_WORD
    assert answer.match_quality != MATCH_EXACT


def test_the_registered_server_tool_serves_the_tier(tmp_path: Path) -> None:
    store = _library(tmp_path / "m", MOUNT, *_padding(13))
    _assert_loose_word(server_module._wrap_find_examples(store, SCOPE)(query="flange"), "flange")


def test_the_production_function_calls_the_tier_after_the_other_last_resort() -> None:
    source = (REPO_ROOT / "src" / "foss_mcp" / "mcp" / "tools" / "find_examples.py").read_text(
        encoding="utf-8"
    )
    body = source[source.index("def find_examples(") : source.index("def _vector_fallback(")]
    assert body.count("_loose_word_doc_ids(") == 1
    assert body.index("_vector_fallback(") < body.index("_loose_code_doc_ids(")
    assert body.index("_loose_code_doc_ids(") < body.index("_loose_word_doc_ids(")


def test_the_new_basis_is_a_distinct_documented_string() -> None:
    assert MATCH_BASIS_LOOSE_WORD not in {MATCH_BASIS_LOOSE_CODE, MATCH_BASIS_RARE_CODE_WORD}
    assert MATCH_BASIS_LOOSE_WORD in (ExampleMatch.__doc__ or "")


# --- the committed libraries, grown -----------------------------------------------------------------------


def _read_generation(directory: Path) -> tuple[Path, dict]:
    (path,) = sorted(directory.glob("generation__*.json"))
    return path, json.loads(path.read_text(encoding="utf-8"))


def _grow(directory: Path, shape: str) -> int:
    """Add examples to the copied generation in *directory* and rebuild its token statistics. ``variants``:
    every example once more under another title (a word one example held is now held twice, and the scope
    passes the cap). ``saturating``: as many examples again, each using EVERY code word of the library (no word
    stays rare, none is held once, lead-in words become ubiquitous)."""
    path, data = _read_generation(directory)
    lexical = data["payload"]["lexical_index"]
    documents = lexical["documents"]
    examples = [d["text"] for d in documents.values() if is_verified_example_text(d["text"])]
    if shape == "variants":
        added = []
        for text in examples:
            first, _, rest = text.partition("\n")
            added.append(f"{first} (variant)\n{rest}")
    else:
        names: set[str] = set()
        for text in examples:
            names.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text.rpartition("\nExample:\n")[2]))
        code = " ".join(sorted(names))
        added = [_example(f"Grown Case {index}", code) for index in range(max(len(examples), 13))]
    for index, text in enumerate(added):
        chunk_id = f"grown-{index}"
        documents[doc_id(lexical["generation_id"], chunk_id)] = {
            "chunk_id": chunk_id,
            "text": text,
            "tokens": tokenize(text),
        }
    frequency: Counter[str] = Counter()
    for document in documents.values():
        frequency.update(set(document["tokens"]))
    lexical["doc_freq"] = dict(frequency)
    path.write_text(json.dumps(data), encoding="utf-8")
    return len(added)


def _cached_store(root: Path) -> GenerationManifestStore:
    """A store that parses each generation once: the test asks hundreds of queries of the same two libraries."""
    store = GenerationManifestStore(root)
    store.read_generation = functools.cache(store.read_generation)  # type: ignore[method-assign]
    return store


def _code_words(directory: Path) -> list[str]:
    """Every identifier and identifier piece of the library's example chunks, lower-cased."""
    _path, data = _read_generation(directory)
    words: set[str] = set()
    for document in data["payload"]["lexical_index"]["documents"].values():
        if not is_verified_example_text(document["text"]):
            continue
        for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", document["text"]):
            for piece in (name, *name.split("_"), *re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])", name)):
                if len(piece) >= 3:
                    words.add(piece.lower())
    return sorted(words)


@pytest.mark.parametrize("shape", ["variants", "saturating"])
@pytest.mark.parametrize("pilot", ["html__python", "slides__python", "cells__java"])
def test_a_grown_committed_library_answers_every_word_it_answered_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pilot: str, shape: str
) -> None:
    # rendering the known-defect disclosure of each match takes no part in what is answered, only time
    monkeypatch.setattr(find_examples_module, "_example_known_defects", lambda *_args: ())
    name = f"{pilot}__self_extracted"
    for label in ("before", "after"):
        shutil.copytree(DEMO_MANIFESTS / name, tmp_path / label / name)
    assert _grow(tmp_path / "after" / name, shape) >= 8
    before_store = _cached_store(tmp_path / "before")
    after_store = _cached_store(tmp_path / "after")
    family, platform = pilot.split("__")
    scope = Scope(family=family, platform=platform)
    key = scope_key(scope, "self_extracted")
    assert before_store.read_active(key) is not None
    words = _code_words(tmp_path / "before" / name)
    answered, lost = 0, []
    for word in words:
        before = find_examples(before_store, scope, word)
        if not isinstance(before, list):
            continue
        answered += 1
        if not isinstance(find_examples(after_store, scope, word), list):
            lost.append((word, before[0].match_basis))
    assert answered > 50, "the committed library answers too few words for this test to mean anything"
    assert lost == [], f"{len(lost)} of {answered} answered words were taken away: {lost[:20]}"
