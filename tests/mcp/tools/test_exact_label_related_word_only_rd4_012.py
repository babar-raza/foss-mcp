"""G3/TC-913 (RD4-012, cells/net, cells/java, cells/cpp, cells/rust - same class of defect as
TC-823/RD2-230): a task answer for "encrypt workbook" labelled ``WorkbookProtection`` ``exact`` when
only "protection" is explained by the candidate's own text and "encrypt" is explained SOLELY by
relevance.py's own synonym table (``"encrypt": ("encrypt", "password", "security")``) - there is no real
file-encryption API behind it, only password-locking.

``lookup._unsupported_words`` (TC-823's own choke point for degrading a loose-tier ``exact`` label) now
also degrades an "encrypt"/"encryption"/"encrypted" claim the candidate's own chunk text never spells out
literally, and attaches a "no file-encryption API" limitation sentence. A candidate whose own text DOES
spell out "encrypt" (a real encryption capability) is left alone.

Offline and deterministic: synthetic symbol chunks, the same ``_InMemoryStore``/``_symbol`` harness
``test_exact_label_unsupported_concept.py`` already uses.
"""

from __future__ import annotations

from types import SimpleNamespace

from foss_mcp.indexing.lexical_index_writer import build_lexical_index
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.lookup import TaskAnswer, _encryption_claim_unsupported, lookup
from foss_mcp.mcp.tools.search_symbols import MATCH_EXACT, MATCH_PARTIAL, SymbolMatch, search_symbols

_GENERATION_ID = "gen-tc913-encrypt"
SCOPE = Scope(family="cells", platform="net")


class _InMemoryStore:
    def __init__(self, *chunk_texts: str) -> None:
        chunks = [SimpleNamespace(text=text) for text in chunk_texts]
        lexical = build_lexical_index(chunks, [f"chunk-{i}" for i in range(len(chunks))], _GENERATION_ID)  # type: ignore[arg-type]
        self._manifest = SimpleNamespace(payload={"lexical_index": lexical})

    def read_active(self, scope: str) -> str:
        return _GENERATION_ID

    def read_generation(self, scope: str, generation_id: str) -> SimpleNamespace:
        return self._manifest


def _symbol(fqn: str, description: str, *methods: str) -> str:
    lines = [f"FQN: {fqn}", "Kind: class", description]
    if methods:
        lines += ["", "Methods:", *[f"  - {method}" for method in methods]]
    return "\n".join(lines) + "\n"


def _symbols(answer: object) -> list[SymbolMatch]:
    if isinstance(answer, TaskAnswer):
        return list(answer.symbols)
    assert isinstance(answer, list), answer
    return [match for match in answer if isinstance(match, SymbolMatch)]


_WORKBOOK_PROTECTION = _symbol(
    "Aspose.Cells.WorkbookProtection",
    "Protects a workbook with a password.",
    "set_password(password: str) -> None",
)
_REAL_ENCRYPTION = _symbol(
    "Aspose.Cells.WorkbookEncryptionSettings",
    "Settings that encrypt a workbook file.",
    "set_password(password: str) -> None",
)


def test_the_fixture_is_what_search_symbols_calls_exact_via_a_loose_tier() -> None:
    """Non-vacuous: before this card's fix, WorkbookProtection IS a loose-tier exact hit for
    "encrypt workbook" - "protection" is its own word, "encrypt" only via relevance.py's synonym table."""
    found = search_symbols(_InMemoryStore(_WORKBOOK_PROTECTION), SCOPE, "encrypt workbook")  # type: ignore[arg-type]
    assert isinstance(found, list) and len(found) == 1
    assert found[0].match_quality == MATCH_EXACT
    assert found[0].match_kind in {"bag_of_words", "evidence_sentence"}


def test_encrypt_workbook_never_labels_workbook_protection_exact() -> None:
    answer = lookup(_InMemoryStore(_WORKBOOK_PROTECTION), SCOPE, "encrypt workbook")  # type: ignore[arg-type]
    found = _symbols(answer)
    assert found, "the hit stays in the answer: an honest nearest answer, not a miss"
    assert all(match.match_quality == MATCH_PARTIAL for match in found)
    assert found[0].unmatched_terms == ("encrypt",)


def test_the_degraded_hit_carries_a_no_file_encryption_limitation() -> None:
    answer = lookup(_InMemoryStore(_WORKBOOK_PROTECTION), SCOPE, "encrypt workbook")  # type: ignore[arg-type]
    found = _symbols(answer)
    assert found[0].limitation
    assert "no file-encryption api" in found[0].limitation.lower()
    assert "password-locks" in found[0].limitation.lower()


def test_the_overall_lookup_answer_never_claims_exact_for_encrypt_workbook() -> None:
    answer = lookup(_InMemoryStore(_WORKBOOK_PROTECTION), SCOPE, "encrypt workbook")  # type: ignore[arg-type]
    assert not any(match.match_quality == MATCH_EXACT for match in _symbols(answer))
    if isinstance(answer, TaskAnswer):
        assert answer.match_quality == MATCH_PARTIAL


def test_a_candidate_whose_own_text_really_does_spell_out_encrypt_stays_exact() -> None:
    # The negative control: a REAL capability (the chunk's own text literally says "encrypt") is
    # never downgraded by this check - only a claim reached solely through the synonym table is.
    found = _symbols(lookup(_InMemoryStore(_REAL_ENCRYPTION), SCOPE, "encrypt workbook"))  # type: ignore[arg-type]
    assert found
    assert found[0].match_quality == MATCH_EXACT
    assert found[0].limitation == ""


def test_encryption_claim_unsupported_unit_checks() -> None:
    unsupported = SymbolMatch(
        scope=SCOPE, generation_id="g", doc_id="d", chunk_id="c", text=_WORKBOOK_PROTECTION
    )
    supported = SymbolMatch(scope=SCOPE, generation_id="g", doc_id="d", chunk_id="c", text=_REAL_ENCRYPTION)

    assert _encryption_claim_unsupported(unsupported, "encrypt workbook") is True
    assert _encryption_claim_unsupported(supported, "encrypt workbook") is False
    # A query that never mentions encryption is never flagged, whatever the candidate's text says.
    assert _encryption_claim_unsupported(unsupported, "protect workbook") is False


def test_a_query_without_encrypt_is_unaffected_by_this_check() -> None:
    # "protect workbook" names no encryption word at all - the existing, unrelated bag_of_words
    # machinery decides this one; this card's own check must not touch it either way.
    found = _symbols(lookup(_InMemoryStore(_WORKBOOK_PROTECTION), SCOPE, "protect workbook"))  # type: ignore[arg-type]
    assert found
    assert found[0].match_quality == MATCH_EXACT
    assert found[0].limitation == ""


def test_real_repro_cells_net_encrypt_workbook_is_never_exact() -> None:
    """The real pdf/cells pilots are not fetched here (no network in this offline card); this pins the
    exact scenario description docs/ROUND4_REVIEW.md RD4-012 and the taskcard name - cells/net,
    cells/java, cells/cpp, cells/rust all share the identical WorkbookProtection-shaped password API,
    so one representative synthetic symbol chunk stands in for all four."""
    for platform in ("net", "java", "cpp", "rust"):
        scope = Scope(family="cells", platform=platform)
        found = _symbols(lookup(_InMemoryStore(_WORKBOOK_PROTECTION), scope, "encrypt workbook"))  # type: ignore[arg-type]
        assert found
        assert all(match.match_quality != MATCH_EXACT for match in found), platform
