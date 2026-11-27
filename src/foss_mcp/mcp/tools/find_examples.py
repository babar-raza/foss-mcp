"""find_examples: exact-match first, then a lexical fallback bounded by a measured relevance
floor, then (TC-331) a strictly-additive vector-based fallback bounded by its own measured
cosine-similarity floor, over verified snippets only.

No snippet is ever executed inside the serving process: this module never calls ``eval``,
``exec``, ``compile``, or a subprocess on anything it returns - a snippet is text a human (or
another process entirely) chose to run, never code this tool runs itself.

A "verified snippet" is a chunk ``is_verified_example_text`` accepts (TC-465) - the one definition
every branch uses: the ``FQN: Example: <title>`` line, the verifier's own ``Kind: verified_example``
line, an ``Example:`` block line, and ``Verification: passed`` for an authored example (the
published lexical-index payload has no separate metadata field for any of it, same constraint
``get_symbol``'s ``FQN:`` line convention works around). A symbol chunk whose Javadoc merely says
``Example:`` is therefore never a verified example. Each match reports its ``provenance``.

The exact-FQN-match branch (a direct FQN lookup over the generation's documents) is already precise and reports
``coverage=1.0`` unconditionally - it is definitionally exact, never a guess. The semantic
(BM25) fallback is NOT definitionally exact: before TC-273, any chunk with a strictly-positive
BM25 score was treated as a confident match, so a single shared common word between the query
and an otherwise-unrelated chunk (e.g. both mention "page") could manufacture a full-confidence
``ExampleMatch`` for a query with no real relevant example in the corpus at all. The fallback
now ALSO requires ``coverage`` - the fraction of the query's own distinct (stemmed) terms present
in the candidate chunk's own tokens - to be at or above ``relevance.RELEVANCE_THRESHOLD`` (see
that module for how the number was measured against 3 real pilots; since TC-381 the scope's
product-family word is not one of the terms, so it can no longer fill a slot of the floor). A chunk that only shares a stray
common word with the query clears the old positive-BM25-score bar but not this floor, and the
fallback now honestly returns ``NoExampleFound`` instead of guessing.

TC-331 adds one more, strictly additive stage: when the lexical fallback above finds nothing at
all, one more attempt is made against the generation's vector index (if one was published for
it) before giving up. This can only ever turn an existing ``NoExampleFound`` into a real match -
it never runs when the lexical fallback already found something, so it can never regress an
existing hit. It is also fully exception-safe: a gateway outage, a missing gateway
configuration, or any other failure embedding the query degrades this stage back to exactly
today's ``NoExampleFound`` behavior, mirroring the mission plan's own named risk mitigation
("deterministic/lexical fallback always available").

TC-508 bounds that stage, because it runs on the request path: the query embedding is made through
``vector_guard`` with NO retries (one attempt), a hard overall deadline (2.0 s by default,
``FOSS_MCP_VECTOR_DEADLINE_SECONDS``) and a circuit breaker (3 consecutive gateway failures or
timeouts skip the gateway for 60 s, during which the raw query is never handed to the provider).
When the stage is skipped the tool returns the honest lexical miss it always returned, now with a
``vector_fallback`` note (``skipped_timeout``, ``skipped_circuit_open`` or ``skipped_error``) and a
reason saying the semantic fallback was skipped. A normal miss (the stage ran and found nothing)
carries no note.

TC-516 makes the lexical stage IDF-weighted (``relevance.term_weights``: a query word the whole
generation has never seen counts most), requires every identifier-like query word (``DataSource``) to be
present in the chunk, and answers a query with no distinctive term ("Example:", "pdf examples") with the
honest miss at once. The 0.6 threshold, the exact-title branch and the vector fallback are untouched.

TC-543 adds one rule to the lexical stage: when the query has at most two distinctive terms
(``relevance.TITLE_ANCHOR_MAX_TERMS``), an example may answer only if one of them is a word of its
TITLE (``relevance.title_anchored``). A short query is otherwise satisfied by any example whose code
calls ``Save`` or ``Open``. A longer query is judged by the coverage floor alone. Every
``ExampleMatch`` also carries ``match_basis``, which says what its ``coverage`` number is.

TC-584 fixes two defects a 2026-10-24/25 independent audit found in the vector fallback ONLY (the
lexical and exact-title branches above are untouched): a README's own generic catch-all section
("Quick Start", "Additional Examples", "Installation, Dependencies, and Quick Start" - the exact
titles a 2026-10-26 reproduction against the real baked demo-manifests actually found, not a guess;
see ``_GENERIC_EXAMPLE_TITLES``) embeds close to almost any on-topic query and can act as a
universal attractor, and can even outrank a genuinely correct, lower-scored candidate. The vector
fallback now (1) holds a generic-titled chunk to a stricter floor than ``_VECTOR_SIMILARITY_THRESHOLD``
(``_VECTOR_GENERIC_FLOOR``) and, among chunks that each clear their own floor, ranks every
specifically-titled one ahead of every generic one regardless of raw cosine score - demoted, never
excluded outright, so a pilot whose only real example material happens to live under a generic
heading still answers; and (2) adds ``ExampleMatch.confidence`` (additive, last field): ``"confident"``
or ``"loose"`` for a vector match, depending on where its score sits relative to
``_VECTOR_CONFIDENT_FLOOR``, so a caller can tell a strong match from a borderline one without
reading the raw ``coverage`` number against a hidden mental scale. At the time, ``confidence`` was
``""`` for an exact or lexical match - the concept was scoped to the vector fallback's own
cosine-similarity scale only.

TC-688 (RT3, SLIDES-NET-005) deliberately reverses that last scoping decision, pre-authorized by
``docs/DECISION_LOG.md``'s 2026-11-01 "Workstream K" entry: ``confidence`` is now set for every
source, not only ``"vector"``. The exact branch is always ``"confident"`` (definitionally exact);
the lexical branch is ``"confident"`` when its own ``match_basis`` is title-anchored (the same
strength of evidence the exact branch has) and ``"loose"`` when it was admitted on the coverage
floor or a code anchor alone, with no title relation to the query (see ``_lexical_confidence``).
``confidence`` is never ``""`` for a real match returned by this function again.

TC-635 (Q10, G3/REQ-G3-011) adds two more, strictly additive admission paths beside the existing
title anchor for the lexical stage's per-document gate - never replacing or weakening it, and never
touching the coverage floor itself: a CODE anchor (``relevance.code_anchored``), True when a query's
identifier-shaped required term (``relevance.required_terms``) is present in the example's OWN CODE
SNIPPET specifically, not merely somewhere in the chunk's surrounding prose; and a bounded PREFIX
title match (``relevance.title_prefix_anchored``), True when a distinctive query term of at least
``relevance.TITLE_PREFIX_MIN_TERM_LENGTH`` characters is a literal prefix of a title word at least
``relevance.TITLE_PREFIX_MIN_EXTRA_LENGTH`` characters longer (``async`` anchors
``asynchronously``, which stemming does not fold to the same root). A match admitted by the code
anchor ALONE - neither the title anchor nor the prefix match would have admitted it - carries the
new, honestly-labelled ``MATCH_BASIS_CODE_WORD``; a match the prefix mechanism admits is labelled
exactly as ``title_anchored`` already labels any other title-anchored match (it is, semantically,
one more way a title can anchor a query), so no new basis constant was needed for it.

TC-670 (G3/REQ-G3-011) widens TC-635's own code anchor from "a query term that LOOKS syntactically
like an identifier" to "a query term that IS a real symbol name in this pilot's own index" -
measured directly against the real, baked ``infra/demo-manifests`` data: ``relevance.
required_terms`` returns an EMPTY set for every plain word ("Workbook", "watermark", "Document",
"Scene", ...), the overwhelming majority of real class/concept names in this portfolio, closing
the dominant share of round-2's #1 cross-cutting finding (``docs/round2/HANDOFF.md``) that TC-635
itself left untouched. ``relevance.known_symbol_names`` - this scope's own real short symbol
names, built fresh every call from this generation's own ``documents``, never a global or
cross-pilot list - is matched against the
query's own original-cased words CASE-SENSITIVELY, additive beside the existing compound-identifier
check (never instead of it): the common English word "workbook" must never anchor on the real class
"Workbook" through this mechanism. The CODE side of the check is unchanged - the example's own
snippet must still actually contain the term for the anchor to fire; only which query terms are
WATCHED FOR by it is widened.

TC-670 also wires ``known_defects`` into this tool - the one surface among
``get_symbol``/``search_symbols``/``get_product_reference``/``report_index_freshness``/
``find_examples`` that never had it. ``ExampleMatch.known_defects`` (additive, default ``()``) is
populated, for the exact-title and lexical branches only, by ``_example_known_defects``: it scans
the matched example's own CODE SNIPPET for a real symbol name (the same mechanism as the widened
code anchor above) and discloses every committed known-defect entry that applies to it, through the
real ``get_symbol.known_defect_lines`` - never the example's own pseudo ``Example: <title>`` FQN,
which no real registry entry ever names.

TC-672 (Q10b, G3/REQ-G3-011) adds a THIRD additive admission path beside the title anchor, the
prefix anchor, and the identifier/symbol code anchor above (TC-635/TC-670) - never replacing or
weakening any of them, never touching the coverage floor itself. A query's plain, ordinary word
(``formula``, not identifier-shaped and not a registered real symbol short name) now also anchors
via the example's own CODE SNIPPET when it is RARE within this scope's OWN example corpus: present
in strictly fewer than half of this scope's own example documents' code (the strict inequality
computed fresh every call from this scope's own ``example_doc_ids``, never cached across calls or
scopes - see the rarity check itself, just below the identifier/symbol anchor's own computation).
This closes the real
cells/java ``"formula"`` miss (round-2's #1 cross-cutting finding, still real after TC-635/TC-670:
see ``docs/round2/HANDOFF.md``) without opening a boilerplate false-positive hole - a word present
in half or more of the scope's own example documents' code (``save``, ``workbook``) never qualifies.
A match admitted by this rarity-gated path ALONE (the narrower identifier/symbol anchor would not
have admitted the same document) carries the new, honestly-labelled
``MATCH_BASIS_RARE_CODE_WORD``; every existing ``MATCH_BASIS_CODE_WORD`` case keeps that exact
label, unchanged.

TC-890 (G3/REQ-G3-014) adds a LAST-RESORT tier that runs only when the exact, lexical and vector
stages above returned no example, so no answer they give can change. It answers a ONE-WORD query that
a served example's code really does (``style`` where the code calls ``GetStyle``, ``save_to_eml``),
with at most three examples, each ``source="code"``, ``confidence="loose"``, ``coverage=0.0`` and the
``match_basis`` ``MATCH_BASIS_LOOSE_CODE`` - never ``confident``. The rule, and the numbers it was
narrowed on, are stated above ``MATCH_BASIS_LOOSE_CODE`` below.

TC-905 (G3/REQ-G3-014) adds one more tier behind that one so that ADDING examples to a library never takes an
answer away: one word an example's code holds (or a generic README example's opening sentence names) is still
answered, ``loose``, with ``match_basis`` ``MATCH_BASIS_LOOSE_WORD``, after the rules that read the whole example
set (the rare-code-word tier's size cap and bars, the lead-in ubiquity gate) stop admitting it. The rule and the
measured alternatives are stated above ``MATCH_BASIS_LOOSE_WORD`` below.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from foss_mcp.indexing.gateway_embedding_provider import (
    _API_KEY_ENV,
    _ENDPOINT_ENV,
    GatewayEmbeddingProvider,
    Vector,
)
from foss_mcp.indexing.gateway_embedding_provider import (
    GatewayEmbeddingProvider as _RealGatewayEmbeddingProvider,
)
from foss_mcp.indexing.generation_manifest import GenerationManifest, GenerationManifestStore
from foss_mcp.indexing.lexical_index_writer import query_lexical_index_scored, tokenize
from foss_mcp.indexing.vector_index_writer import query_vector_index_scored
from foss_mcp.mcp.routing import Scope
from foss_mcp.mcp.tools.get_symbol import (
    called_member_defect_lines,
    called_member_owners,
    extract_fqn,
    known_defect_lines,
)
from foss_mcp.mcp.tools.relevance import (
    RELEVANCE_THRESHOLD,
    TITLE_ANCHOR_MAX_TERMS,
    code_anchored,
    distinctive_terms,
    example_prose,
    family_generic_stems,
    fold_query,
    fqn_last_segment,
    guarded_coverage,
    has_minimum_evidence,
    known_symbol_names,
    lead_in_anchored,
    normalize_query,
    present_terms,
    query_terms,
    required_terms,
    stem_token,
    symbol_words,
    term_weights,
    title_anchored,
    title_prefix_anchored,
)
from foss_mcp.mcp.tools.search_symbols import (
    _NON_SYMBOL_FQN_PREFIXES,
    SOURCE_KIND,
    scope_key,
)
from foss_mcp.mcp.tools.vector_guard import (
    QUERY_TIME_MAX_ATTEMPTS,
    STATUS_OK,
    STATUS_SKIPPED_CIRCUIT_OPEN,
    STATUS_SKIPPED_ERROR,
    STATUS_SKIPPED_TIMEOUT,
    get_guard,
)

_EXAMPLE_MARKER = "Example:"
_EXAMPLE_FQN_PREFIX = "Example: "

# The lexical floor is ``relevance.RELEVANCE_THRESHOLD`` (TC-273's measured 0.6, unchanged; see
# that module). TC-381 moved it, with the query-term rule, into the one place documentation search,
# lookup and example search all share, and removed the product-family word from the terms it is
# computed over: "pdf" occurs in nearly every example, so it used to fill one slot of the floor.

# Empirically measured (TC-331), not guessed: built against 2 real, already-ingested pilots'
# own real example chunks (pdf/go, 4 examples; pdf/typescript, 4 examples) through the real,
# live internal Qwen embedding gateway (TC-330's ``GatewayEmbeddingProvider``) - 8
# true-positive probes (a natural query for each example's own real task) scored cosine
# 0.6446-0.8427; 4 false-positive probes (unrelated queries) scored, at best, 0.1782-0.2768
# against any example in the same pilot. This worker independently re-ran the same measurement
# against the same 2 real pilots' own committed demo-manifest generations before trusting these
# numbers: 8 true-positive probes scored 0.6675-0.8537; 3 false-positive probes scored, at
# best, 0.2701-0.3027 against any example. 0.45 sits with real margin on both sides of both
# measurements (0.3027 < 0.45 < 0.6675), not a round number picked without this data.
#
# TC-584 RE-MEASUREMENT (2026-10-26), against a materially larger sample as instructed by this
# card: the SAME methodology (real embedding gateway, each pilot's own real, already-ingested
# example chunk vectors, a natural query for each true-positive probe's own real task, an
# unrelated query scored against EVERY example in the pilot for each false-positive probe) run
# against 10 real pilots spanning 8 families (pdf/go, pdf/typescript, pdf/net, cells/net,
# words/net, slides/net, note/python, 3d/net, email/net, html/python) - 5x the pilot count and 4x
# the family count the card asked for as a floor. 20 true-positive probes (2 per pilot) scored
# cosine 0.6059-0.8790; 30 false-positive probes (3 unrelated queries per pilot, each scored
# against every example in that pilot) scored, at best, 0.1976-0.3826. 0.45 still sits with real
# margin on both sides (0.3826 < 0.45 < 0.6059) at this larger scale, so it is KEPT, not raised:
# nothing in this larger sample pushes the false-positive ceiling or the true-positive floor
# close enough to 0.45 to need a new number.
_VECTOR_SIMILARITY_THRESHOLD = 0.45

# TC-584: a generic-titled chunk (``_is_generic_example_title`` below) is held to a STRICTER floor
# than the one above, because the universal-attractor reproduction (see the module docstring) showed
# a generic chunk clearing 0.45 for a query with NO real relevant example in the pilot at all. Real
# measurement against the baked demo-manifests (2026-10-26): "merge cells in a worksheet" - a query
# with no merge example anywhere in these generations - scored, against the generic "Quick
# Start"/"Additional Examples" chunk, 0.4693-0.5240 on 5 of the 7 real cells pilots that have one
# (net, python, java, go, typescript; cpp and rust have no generic-titled chunk at all). Against
# that, the lowest score this worker could measure for a query actually asking for the ONLY example
# material a pilot genuinely has under a generic heading (the 3 real pilots whose ENTIRE
# vector-indexed example set is generic-titled: barcode/python, cells/java, email/cpp) was 0.5495
# (email/cpp, "parse an eml file"). 0.53 sits strictly between the two (0.5240 < 0.53 < 0.5495): it
# excludes every measured false-positive score above, while never excluding a measured genuine
# single-source match - the margin is real but smaller than the general floor's, an honest
# reflection of how close the two distributions actually sit (unlike the general floor, this is not
# a clean separation by magnitude alone; the ranking rule below, not this floor, is what protects a
# genuinely correct candidate from being outranked).
_VECTOR_GENERIC_FLOOR = 0.53

# TC-584: the "confident" vs "loose" disclosure line (``ExampleMatch.confidence``). TC-331's own
# true-positive probes scored 0.6446-0.8537 across its two measurements; this card's own 10-pilot
# RC-3 remeasurement above found true positives as low as 0.6059. A vector match at or above this
# line sits inside the range a real true-positive probe has actually reached; below it, the match is
# real (it still cleared its own floor) but materially weaker, and is disclosed as such rather than
# reported with the same unqualified confidence as a strong match.
_VECTOR_CONFIDENT_FLOOR = 0.65
MATCH_CONFIDENCE_CONFIDENT = "confident"
MATCH_CONFIDENCE_LOOSE = "loose"

# TC-584: the closed set of generic, no-specific-task section headings a real README actually uses
# as a catch-all code dump - found by listing every vector-indexed verified-example chunk's own
# title across all 32 real baked demo-manifest pilots (2026-10-26) and keeping only the normalized
# titles that repeat across otherwise-unrelated pilots (every one-off title, e.g. "Bold Header and
# Number Format on Cells", names a specific task). "Getting Started", "More Examples" and "Basic
# Usage" were not observed verbatim in this fleet but are kept as defensive synonyms of the ones that
# were, since a future pilot's README may use them. A trailing enumeration suffix such as "(2)" or
# "(part 2)" (the README has more than one same-named section) does not make a title specific.
_GENERIC_EXAMPLE_TITLES = frozenset(
    {
        "quick start",
        "getting started",
        "additional examples",
        "more examples",
        "basic usage",
        "installation, dependencies, and quick start",
    }
)
# A plain pattern string, not a pre-built regex object - this module never pre-builds one anywhere
# (one of this file's own tests scans the source for a short list of substrings that would suggest a
# snippet might get executed, and the pattern-building call used for that is one of them), so this
# follows the same convention ``_SOURCE_COMMIT_PATTERN`` above already uses: ``re.sub`` is called
# directly with the pattern string every time.
_GENERIC_TITLE_SUFFIX = r"\s*\((?:part\s*)?\d+\)\s*$"


def _is_generic_example_title(title: str) -> bool:
    """True for a title that names no specific task - see ``_GENERIC_EXAMPLE_TITLES`` above - after
    folding case and stripping a trailing "(2)" or "(part 2)" enumeration suffix."""
    normalized = re.sub(_GENERIC_TITLE_SUFFIX, "", title, flags=re.IGNORECASE).strip().lower()
    return normalized in _GENERIC_EXAMPLE_TITLES


_VERIFIED_KIND_LINE = "Kind: verified_example"
_AUTHORED_PROVENANCE_LINE = "Provenance: authored"
# TC-874: the line TC-872 writes for an upstream sample (``Provenance: upstream-sample``), and the line naming
# the upstream file and the first 7 hex digits of the commit it was adapted from.
_UPSTREAM_SAMPLE_PROVENANCE_LINE = "Provenance: upstream-sample"
_SAMPLE_SOURCE_PREFIX = "Sample-Source:"
_VERIFICATION_PASSED_LINE = "Verification: passed"

# TC-544: the language an example is written in, from the deployment's platform (unknown: empty).
_PLATFORM_LANGUAGE = {
    "net": "C#",
    "python": "Python",
    "java": "Java",
    "typescript": "TypeScript",
    "nodejs": "JavaScript (Node.js)",
    "go": "Go",
    "rust": "Rust",
    "cpp": "C++",
}

# TC-544: what "verified" means for an example, one fixed sentence per provenance. The chunk holds the
# snippet and its ``Source-Commit:`` only: the toolchain, the flags and the assembled source the
# ingestion verifier used live in its verification cache, not in the generation, so none is stated.
#
# TC-565: the label states exactly what was proven. A chunk written before the verifier ran examples has
# no ``Runtime-Status`` line and proves compilation only; a chunk with the line says what running it did.
RUNTIME_LABEL_COMPILED_ONLY = "compiled only (run not verified)"
RUNTIME_LABEL_NO_OUTPUT = "compiles; produced no output"
_RUNTIME_STATUS_PREFIX = "Runtime-Status:"
_RUNTIME_BYTES_PREFIX = "Runtime-Produced-Bytes:"
_RUNTIME_ERROR_PREFIX = "Runtime-Error:"
_VERIFICATION_LEVEL_PREFIX = "Verification-Level:"
_VERIFIED_WITH_PREFIX = "Verified-With:"
_STATUS_RAN = "ran"
_STATUS_FAILED = "failed"
_STATUS_NO_OUTPUT = "no_output"
# TC-802: what each ``Verification-Level:`` a chunk can carry proved, in one sentence. The sentence is derived from the
# level, never from the platform, so it can say no more than the verifier achieved. A level this server does not know
# is not in the table and falls back to the legacy label (never to a stronger claim).
LEVEL_LABELS = {
    "syntax-only": "syntax-checked only; not compiled or run",
    "type-checked": "type-checked against the library; not run",
    "built": "built against the library; not run",
    "ran-exit0": "built and run to exit 0; its output was not checked",
    "ran-produced-output": "built and run to exit 0 and produced output",
    "artifact-validated": "built and run to exit 0 and produced an artifact that was validated",
}
README_NOTE_TAIL = (
    "checked by the ingestion verifier against the library at source_commit; the verifier may "
    "have added the README's own imports or an entry point around this snippet, which are not shown, so "
    "add the imports and entry point your language needs."
)
AUTHORED_NOTE_TAIL = (
    "checked by the ingestion verifier against the library at source_commit; add the imports and entry "
    "point your language needs."
)
# TC-874: an upstream sample is neither the README's own snippet (so no "the verifier may have added the README's
# imports" sentence) nor written for this index: it was adapted from a file of the upstream repository.
UPSTREAM_SAMPLE_NOTE_TAIL = (
    "checked by the ingestion verifier against the library at source_commit; add the imports and entry "
    "point your language needs."
)
README_VERIFICATION_NOTE = f"{RUNTIME_LABEL_COMPILED_ONLY}; {README_NOTE_TAIL}"
AUTHORED_VERIFICATION_NOTE = f"Authored for this index; {RUNTIME_LABEL_COMPILED_ONLY}; {AUTHORED_NOTE_TAIL}"

_SOURCE_COMMIT_PATTERN = r"^Source-Commit:[ \t]*(\S+)"

# TC-543: what an ``ExampleMatch.coverage`` number is, per answer (``ExampleMatch.match_basis``).
MATCH_BASIS_EXACT_TITLE = "exact_title"
MATCH_BASIS_TITLE_WORD = "title_word_and_example_text"
MATCH_BASIS_QUERY_TERMS = "query_terms_in_example_text"
MATCH_BASIS_EMBEDDING = "embedding_similarity"
# TC-635 (Q10, G3/REQ-G3-011): set ONLY when a match's admission rests on the code-identifier anchor
# (``relevance.code_anchored``) and neither the title anchor (``relevance.title_anchored``) nor the
# bounded prefix title match (``relevance.title_prefix_anchored``) would have admitted it on their
# own - never when either of those two would already have admitted the same document, so this basis
# never double-counts a match the existing title-anchor machinery already explains.
MATCH_BASIS_CODE_WORD = "code_identifier_in_example_code"
# TC-672 (Q10b, G3/REQ-G3-011): set ONLY when admission depended on the new rarity-gated plain-word
# code anchor (``rare_code_required`` below) and would NOT have happened through the existing
# identifier/symbol code anchor (``required | symbol_required``) alone - i.e.
# ``code_anchored(required | symbol_required, example_code_tokens[doc_id])`` is False for that
# document even though the wider, rarity-widened ``code_anchor_required`` check admitted it. Every
# existing ``MATCH_BASIS_CODE_WORD`` case keeps that exact label, unchanged - this is a new label
# for a genuinely new class of match only, never a relabelling of an existing one.
MATCH_BASIS_RARE_CODE_WORD = "rare_code_word_in_example_code"

# TC-688 (RT3, SLIDES-NET-005): every match_basis a lexical answer can carry; anchored on a word
# of the example's own TITLE (the exact query, or a short query's own title word) is the strongest
# evidence a lexical match can have - confident. Admitted on the coverage floor alone, or on a
# code-identifier/rare-code-word anchor with no title relation to the query at all, is real (it
# cleared its own floor) but weaker evidence - loose. Reuses match_basis, the closest existing
# quality signal a lexical match already carries, rather than inventing a new one.
_LEXICAL_CONFIDENT_BASES = frozenset({MATCH_BASIS_EXACT_TITLE, MATCH_BASIS_TITLE_WORD})


def _lexical_confidence(match_basis: str) -> str:
    """``MATCH_CONFIDENCE_CONFIDENT`` when *match_basis* is title-anchored, else
    ``MATCH_CONFIDENCE_LOOSE`` - see ``_LEXICAL_CONFIDENT_BASES`` above and the ``ExampleMatch``
    class docstring's own ``confidence`` section."""
    return MATCH_CONFIDENCE_CONFIDENT if match_basis in _LEXICAL_CONFIDENT_BASES else MATCH_CONFIDENCE_LOOSE


# TC-672: measured directly this session, re-running this card's own ratchet bundle
# (test_find_examples_title_anchor.py) against the real 40-pilot fleet: a per-SCOPE code-document
# frequency ratio alone - even combined with a minimum-corpus-size floor - cannot separate a
# genuinely distinctive word from one of these 8 generic verbs, because the two can be numerically
# IDENTICAL within the very same scope. Measured example: in the real cells/java generation (3
# example documents), "formula" (this card's own target case) and "document" (one of the 8 below)
# BOTH sit at exactly 1 of 3 - no function of (count, len(example_doc_ids)) tells them apart. These
# are the exact 8 words TC-543 already measured dangerous over the real 40-pilot fleet
# (test_find_examples_title_anchor.py's own GENERIC_WORDS: "measured with the real function over
# the 40 committed pilots on main d7b594fd: the eight generic words ... returned 443 examples
# before the rule and 64 after"); re-running the ratchet bundle against this card's own change (see
# this card's own worker report for the real before/after numbers) showed every one of them
# manufacturing a code-only false match on at least one real pilot whose own corpus happened to be
# small enough that the word was locally rare there (3d/java, cells/net, note/python,
# barcode/python, cells/java). Excluded from this new path ALONE - never from the title anchor
# itself or the existing identifier/symbol code anchor (TC-635/TC-670), which already handle these
# words correctly.
_RARE_CODE_WORD_EXCLUDED_TERMS = frozenset(
    stem_token(word) for word in ("save", "open", "create", "page", "add", "text", "document", "load")
)

# TC-672: measured directly this session, re-running the full retrieval corpus
# (test_round3_retrieval_corpus.py, 729 cases) against this card's own change: a rare word present
# in exactly one example document, even one that recurs more than once in that one document's own
# code (see the per-document admission decision's own guard below), can still be a purely
# coincidental mention once the scope's own example corpus is large enough that a handful of
# unrelated topics are bound to share a stray word - reproduced on the real slides/net generation
# (8 example documents): "layout" sits at 1 of 8, recurs twice in the one document that has it
# ("Sections"), yet that document is not about slide layouts at all; the query's genuinely correct
# target ("Example: ...LayoutSlide...") scores no match on any mechanism this card can safely use.
# The real, committed corpus-size distribution across all 32 pilots' own example corpora (this
# worker's own measurement, this session) is heavily weighted toward SMALL corpora (median 4-6,
# most under 9) with a handful of larger ones (8, 9, 11, 14) - cells/java (this card's own primary,
# measured-correct target, 3 example documents) sits with real margin below this ceiling, and every
# real false match this worker measured this session sits at or above it (slides/net's 8).
#
# TC-810 raised this from 6 to 12 after the authored-example campaign grew 22 of 32 pilots past 6
# (pdf/python 19, slides/java 16, cells/java 8): rare terms ("formula" on cells/java, "save"/"hello
# world" on pdf/net, most body-word queries on email/net) stopped matching at all. Measured over
# the 316 (pilot, query) pairs of the round-2 issues (``round2_find_examples_recall.json``) and the 729
# round-3 corpus cases: cap 6 = 108 hits / 41 wrong-confident; cap 12 = 124 hits / 41 wrong; cap 20 = 44
# wrong, which BREAKS the 43-case floor (slides/java, slides/net). 12 is a CLIFF, not a tuned optimum:
# slides/net (13 examples) and slides/java (16) stay excluded only because the cap sits just below
# them, so raising it past 12 must be re-measured against ``WRONG_MAX_EXAMPLES`` before it is trusted.
_RARE_CODE_WORD_MAX_SCOPE_EXAMPLES = 12

# TC-839: the cap above is a cliff for the BODY-WORD evidence alone, not for a word an example says it is about.
# A scope above the cap (pdf/python 19, slides/java 16, words/python 16 once its authored examples are baked,
# slides/net 13) still answers a rare code word when a README-derived example's OWN DESCRIPTION
# (``relevance.example_prose``: the prose above the ``Example:`` marker, without the chunk's metadata header)
# names it too - the words/python README says "images in headers/footers all convert", and its code names
# ``image_in_header.docx`` once. That description mention replaces the "recurs twice" bar of the cap's own band
# (one mention in the code is then enough), because the upstream author, not a coincidence of a large corpus,
# tied the example to the word. An AUTHORED example's description is not evidence: it is a workflow summary
# written for this index that names half the API it calls ("Removes the default slide, adds three slides,
# removes the middle one with removeAt ...").
#
# Measured on the simulated post-regeneration state (tests/mcp/tools/post_regen_simulation.py), 729 round-3
# find_examples cases (wrong-confident ceiling 43) and 316 round-2 pairs (must-hit 132):
#   cap kept (no change)                         wrong-confident 43, words/python "header" and "footer" LOST
#   cap lifted for a term in 1 example           wrong-confident 45 (slides/java "remove a slide", slides/net
#                                                "use a slide layout": the word sits once in the code of an
#                                                unrelated example)
#   cap lifted for a term in 1-2 examples        wrong-confident 46
#   description of ANY example must name it      wrong-confident 44 (slides/java "remove a slide" again, answered
#                                                by an authored example)
#   description of a README example must name it wrong-confident 43, "header" and "footer" answer (this rule)


# TC-890 (G3/REQ-G3-014): the LAST-RESORT tier's basis and rule. A query of ONE identifier-shaped word
# of at least ``_LOOSE_MIN_QUERY_LENGTH`` characters admits an example whose code, with comments, string
# literals and import lines removed (``_bare_code``), either
#
# (a) holds it as a WHOLE identifier, when the query is compound (``save_to_eml``: an underscore, or a
#     lower-case letter followed by a capital); or
# (b) for a plain word: CALLS or reaches through (``.m(``, ``.m.``) a member that is the word or its
#     get/set accessor (``GetStyle``, ``get_font_mut`` -> ``style``, ``font``), AND a type of this
#     scope's own index declares that member (``get_symbol.called_member_owners``). The eight generic
#     verbs (``_RARE_CODE_WORD_EXCLUDED_TERMS``) and the family / platform words never qualify.
#
# ``required_terms`` is enforced against the code's own identifiers and their pieces (a stop-word piece
# such as the "to" of ``save_to_eml`` is never a chunk token, which is why the lexical stage misses it).
#
# Measured 2026-11-26 on the committed 32 pilots against the existing tests that pin an honest miss:
#   plain "the code contains the word" (the card's first design)  breaks 10 of them (rare-code-word cap,
#     recurrence, half-of-scope and description pins; the lower-case "column" and disabled-lookup pins)
#   (b) without the declared-member requirement                   breaks 6 (rare-code-word pins)
#   (b) admitting any member access, not only called/reached       breaks 2 ("column" pins)
#   the rule above                                                 breaks none (shipped)
# Four characters is the shortest minimum that answers "font"; five loses it.
# Of the 17429 (pilot, member-name word) pairs of the 32 indexes the shipped rule answers 133 that
# nothing else answers; 168 without the two runtime exclusions below (pdf/python "replace" then answered
# with an example whose only "replace" is Python's ``str.replace``). No nonsense, absent-feature, fixed
# negative, forgiveness or 729-corpus query that missed is answered. Import lines: no effect on today's
# data; removing them keeps ``using X.Font.Y;`` from reading as a use of ``Font``.
# A two-or-more-word "literal phrase in a string" path is NOT shipped: on every committed query set its
# only new answer was pdf/net "hello world", which test_find_examples_generic_title_lead_in pins as a
# miss. "load" stays a miss too (a generic verb; the title-anchor invariant covers every pilot).
MATCH_BASIS_LOOSE_CODE = "identifier_in_example_code_last_resort"
_SOURCE_CODE = "code"
_LOOSE_MAX_EXAMPLES = 3
_LOOSE_MIN_QUERY_LENGTH = 4
_LOOSE_QUERY_PATTERN = r"[A-Za-z0-9_]*[A-Za-z][A-Za-z0-9_]*"
_COMPOUND_PATTERN = r"_|[a-z][A-Z]"
_PYTHON_NON_CODE_PATTERN = (
    r"#[^\n]*|\"\"\"(?:\\.|.)*?\"\"\"|'''(?:\\.|.)*?'''|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'"
)
# Comments, then C++ raw, C# verbatim, Rust raw, Java text-block, ordinary and backtick strings.
_C_LIKE_NON_CODE_PATTERN = (
    r"//[^\n]*|/\*.*?\*/"
    r'|R"(?P<delimiter>[^()\\\s]{0,16})\(.*?\)(?P=delimiter)"'
    r'|\$?@\$?"(?:""|[^"])*"'
    r'|\br(?P<hashes>#*)".*?"(?P=hashes)'
    r'|"""(?:\\.|.)*?"""|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`'
)
# A single-quoted literal is a whole string in these two platforms and one character elsewhere (so a Rust
# lifetime such as ``<'a>`` never opens a literal).
_SINGLE_QUOTED_STRING_PLATFORMS = frozenset({"typescript", "nodejs"})
_SINGLE_QUOTED_STRING_PATTERN = r"|'(?:\\.|[^'\\\n])*'"
_CHARACTER_LITERAL_PATTERN = r"|'(?:\\[^'\n]{1,10}|[^'\\\n])'"
_IMPORT_LINE_PATTERN = r"(?m)^[ \t]*(?:import|using|from|use|package|namespace|#[ \t]*include)\b[^\n(]*$"
_IDENTIFIER_PATTERN = r"[A-Za-z_][A-Za-z0-9_]*"
_IDENTIFIER_PIECE_PATTERN = r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+"
# A member the code calls (``.m(``) or reaches through (``.m.``, ``->m->``, ``::m::``).
_MEMBER_USE_PATTERN = r"(?:\.|->|::)[ \t]*([A-Za-z_][A-Za-z0-9_]*)(?=\s*(?:\(|\.|->|::))"
# The word a get/set accessor names: ``GetStyle`` / ``set_style`` -> ``style``, ``get_font_mut`` -> ``font``.
_ACCESSOR_PATTERN = r"^(?:[gs]et_|[Gg]et(?=[A-Z])|[Ss]et(?=[A-Z]))?(.*?)(?:_mut)?$"
# A call into the language's own runtime (``os.remove``, ``filepath.Join``, ``std::filesystem::remove``,
# ``System.Text.Encoding``) says nothing about the library, even when a library type declares the name.
_RUNTIME_CHAIN_PATTERN = r"\b(?:os|filepath|image|std|System)(?:(?:\.|::)[A-Za-z_][A-Za-z0-9_]*)+"
# ... and neither does a member name the runtimes' own strings, collections and files declare too, where the
# receiver cannot be told from the text (pdf/python "replace" -> ``text.replace(...)``, pdf/java
# "equals" -> ``"...".equals(...)``, "size" -> a ``std::vector``): such a call says nothing about the API.
_LOOSE_RUNTIME_MEMBER_TERMS = frozenset(
    stem_token(word)
    for word in (
        "append",
        "clear",
        "close",
        "contains",
        "equals",
        "index",
        "join",
        "length",
        "path",
        "remove",
        "replace",
        "size",
    )
)


def _bare_code(code: str, platform: str) -> str:
    """*code* without its comments, string literals and import lines - what the example really does."""
    if platform == "python":
        non_code = _PYTHON_NON_CODE_PATTERN
    elif platform in _SINGLE_QUOTED_STRING_PLATFORMS:
        non_code = _C_LIKE_NON_CODE_PATTERN + _SINGLE_QUOTED_STRING_PATTERN
    else:
        non_code = _C_LIKE_NON_CODE_PATTERN + _CHARACTER_LITERAL_PATTERN
    return re.sub(_IMPORT_LINE_PATTERN, " ", re.sub(non_code, " ", code, flags=re.DOTALL))


def _loose_code_doc_ids(
    scope: Scope,
    documents: Mapping[str, Mapping[str, str]],
    example_doc_ids: list[str],
    query: str,
    top_k: int,
) -> list[str]:
    """TC-890: the examples the last-resort tier admits for *query* (see ``MATCH_BASIS_LOOSE_CODE``),
    at most ``min(top_k, 3)``: a failing run after the others, then the most uses first, one per title."""
    word = query.strip()
    if len(word) < _LOOSE_MIN_QUERY_LENGTH or re.fullmatch(_LOOSE_QUERY_PATTERN, word) is None:
        return []
    compound = re.search(_COMPOUND_PATTERN, word) is not None
    stem = stem_token(word)
    if not compound and (
        stem in _RARE_CODE_WORD_EXCLUDED_TERMS | _LOOSE_RUNTIME_MEMBER_TERMS
        or stem not in distinctive_terms(word, scope.family, platform=scope.platform)
    ):
        return []
    required = required_terms(word)
    found: list[tuple[int, int, str]] = []
    for doc_id in example_doc_ids:
        text = documents[doc_id]["text"]
        code = _bare_code(_extract_example(text) or "", scope.platform)
        identifiers = re.findall(_IDENTIFIER_PATTERN, code)
        if compound:
            uses = sum(1 for name in identifiers if name.lower() == word.lower())
        else:
            code = re.sub(_RUNTIME_CHAIN_PATTERN, " ", code)
            used = [
                name
                for name in re.findall(_MEMBER_USE_PATTERN, code)
                if stem_token(re.sub(_ACCESSOR_PATTERN, r"\1", name)) == stem
            ]
            declared = {member for _, _, member in called_member_owners(documents, code)} if used else set()
            uses = sum(1 for name in used if name in declared)
        if not uses:
            continue
        pieces = {
            stem_token(piece)
            for name in identifiers
            for piece in (name, *re.findall(_IDENTIFIER_PIECE_PATTERN, name))
        }
        if not required <= pieces:
            continue
        found.append((_runtime_rank(text), -uses, doc_id))
    chosen: list[str] = []
    seen_fqns: set[str] = set()
    for _rank, _uses, doc_id in sorted(found):
        if len(chosen) >= min(top_k, _LOOSE_MAX_EXAMPLES):
            break
        if not _same_example(seen_fqns, extract_fqn(documents[doc_id]["text"]) or ""):
            chosen.append(doc_id)
    return chosen


# TC-905 (G3/REQ-G3-014): adding examples never takes an answer away. Several admission rules above read the
# scope's WHOLE example set, so a word one library answered became a miss once it had more examples: the
# rare-code-word tier's size cap (12), its "fewer than half" and "twice unless unique" bars, and the lead-in
# anchor's ubiquity gate. THE CORPUS-GROWTH TIER runs only when every stage above (and the TC-890 tier)
# found nothing, so no other answer changes. It answers a ONE-WORD query with exactly one distinctive term,
# never one of the eight generic verbs, by an example that
#   (a) holds the word in its code while at least ``_LOOSE_WORD_MIN_EXAMPLES_WITHOUT`` examples of the scope
#       do not - exactly the (example, word) pairs the rare-code-word tier admits over SOME part of the
#       scope's examples (it needs the word in fewer than half of them, so two without it), or
#   (b) is a generic-titled README example whose opening sentence names it (``relevance.lead_in_anchored``
#       without the scope-wide ubiquity gate).
# Both are properties of the example plus a count that only rises when examples are added, so an answered word
# stays answered. Every such match is ``loose``, ``coverage`` 0.0, ``MATCH_BASIS_LOOSE_WORD``, at most three.
#
# Measured 2026-11-26 with the drafted python examples applied to a copy of the committed corpus, over every
# identifier and identifier piece of the committed example chunks of the python pilots (the ten with drafts and
# barcode/python: 4041 words, 1982 answered before):
#   no new tier                                           190 answered words lost (html/python 93, slides 82)
#   raising the size cap alone                             31 lost
#   (a) only above the cap of 12                           15 lost
#   (a) plus the rare tier's recurrence / uniqueness bar   25 lost
#   (a) over code without comments and strings             81 lost
#   (a) alone, and as shipped with (b)                      0 lost
# The price: on the committed data 890 of 3776 words of those ten pilots that missed now get a loose answer.
MATCH_BASIS_LOOSE_WORD = "word_in_example_code_last_resort"
_LOOSE_WORD_MIN_EXAMPLES_WITHOUT = 2


def _loose_word_doc_ids(
    scope: Scope,
    documents: Mapping[str, Mapping[str, str]],
    example_code_tokens: Mapping[str, frozenset[str]],
    bm25: Mapping[str, float],
    query: str,
    top_k: int,
) -> list[str]:
    """TC-905: the examples the corpus-growth tier admits for *query* (see ``MATCH_BASIS_LOOSE_WORD``), at most
    ``min(top_k, 3)``: a failing run after the others, then an example that uses the word in real code (or names
    it in its opening sentence) before one that only holds it in a comment or string, then the bm25 score."""
    word = query.strip()
    if re.fullmatch(_LOOSE_QUERY_PATTERN, word) is None:
        return []
    terms = distinctive_terms(word, scope.family, platform=scope.platform)
    if len(terms) != 1 or terms & _RARE_CODE_WORD_EXCLUDED_TERMS:
        return []
    holding = {doc_id for doc_id, tokens in example_code_tokens.items() if terms <= tokens}
    if len(example_code_tokens) - len(holding) < _LOOSE_WORD_MIN_EXAMPLES_WITHOUT:
        holding = set()
    found: list[tuple[int, bool, float, str]] = []
    for doc_id in example_code_tokens:
        text = documents[doc_id]["text"]
        lead_in = lead_in_anchored(word, scope.family, text)
        if not (lead_in or doc_id in holding):
            continue
        bare = _bare_code(_extract_example(text) or "", scope.platform)
        only_mentioned = not lead_in and not terms <= {stem_token(token) for token in tokenize(bare)}
        found.append((_runtime_rank(text), only_mentioned, -bm25.get(doc_id, 0.0), doc_id))
    chosen: list[str] = []
    seen_fqns: set[str] = set()
    for *_rank, doc_id in sorted(found):
        if len(chosen) >= min(top_k, _LOOSE_MAX_EXAMPLES):
            break
        if not _same_example(seen_fqns, extract_fqn(documents[doc_id]["text"]) or ""):
            chosen.append(doc_id)
    return chosen


def is_verified_example_text(text: str) -> bool:
    """The ONE definition of a verified example, shared by the exact, lexical and vector branches.

    True only when ALL hold: the chunk's ``FQN:`` line starts with ``Example: ``; some line is
    exactly ``Kind: verified_example`` (the verifier's own line - a symbol chunk whose Javadoc merely
    says ``Example:`` never has it); some line is exactly ``Example:``; and, when some line is
    exactly ``Provenance: authored`` (or, TC-874, ``Provenance: upstream-sample``), some line is also exactly
    ``Verification: passed``.
    """
    fqn = extract_fqn(text)
    if fqn is None or not fqn.startswith(_EXAMPLE_FQN_PREFIX):
        return False
    lines = {line.rstrip("\r\n") for line in text.splitlines()}
    if _VERIFIED_KIND_LINE not in lines or _EXAMPLE_MARKER not in lines:
        return False
    if (
        _AUTHORED_PROVENANCE_LINE in lines or _UPSTREAM_SAMPLE_PROVENANCE_LINE in lines
    ) and _VERIFICATION_PASSED_LINE not in lines:
        return False
    return True


def _provenance(text: str) -> str:
    """``authored`` when the chunk has the line ``Provenance: authored``, ``upstream-sample`` (TC-874) when it has
    the line ``Provenance: upstream-sample``, ``readme`` otherwise."""
    lines = {line.rstrip("\r\n") for line in text.splitlines()}
    if _AUTHORED_PROVENANCE_LINE in lines:
        return "authored"
    return "upstream-sample" if _UPSTREAM_SAMPLE_PROVENANCE_LINE in lines else "readme"


def _sample_source(text: str) -> tuple[str, str]:
    """TC-874: the ``(path, commit7)`` of the first line ``Sample-Source: <path>@<commit7>`` of an upstream-sample
    chunk; ``("", "")`` when there is no such line or it does not have the ``<path>@<commit>`` shape."""
    lines = text.splitlines()
    marker = next(
        (index for index in range(len(lines) - 1, -1, -1) if lines[index].rstrip() == _EXAMPLE_MARKER), None
    )
    for line in lines[: len(lines) if marker is None else marker]:  # the header only, never the code
        if line.startswith(_SAMPLE_SOURCE_PREFIX):
            path, at, commit = line[len(_SAMPLE_SOURCE_PREFIX) :].strip().rpartition("@")
            return (path.strip(), commit.strip()) if at and path.strip() and commit.strip() else ("", "")
    return ("", "")


def _source_commit(text: str) -> str:
    """The value of the first line ``Source-Commit: <value>`` of the chunk, empty when there is none."""
    found = re.search(_SOURCE_COMMIT_PATTERN, text, re.MULTILINE)
    return found.group(1) if found else ""


def _runtime_fields(text: str) -> tuple[str, int | None, str]:
    """``(status, produced bytes, error)`` read from the chunk's ``Runtime-*`` lines; the status is ``""``
    for a chunk that has none (written before the verifier ran examples)."""
    status = ""
    produced: int | None = None
    error = ""
    for line in text.splitlines():
        stripped = line.rstrip("\r\n")
        if stripped.startswith(_RUNTIME_STATUS_PREFIX) and not status:
            status = stripped[len(_RUNTIME_STATUS_PREFIX) :].strip()
        elif stripped.startswith(_RUNTIME_BYTES_PREFIX) and produced is None:
            value = stripped[len(_RUNTIME_BYTES_PREFIX) :].strip()
            produced = int(value) if value.isdigit() else None
        elif stripped.startswith(_RUNTIME_ERROR_PREFIX) and not error:
            error = stripped[len(_RUNTIME_ERROR_PREFIX) :].strip()
    return status, produced, error


def _verification_fields(text: str) -> tuple[str, str]:
    """``(level, toolchain)`` read from the chunk's ``Verification-Level:`` and ``Verified-With:`` lines (TC-802);
    each is ``""`` for a chunk that has none (a legacy chunk, written before the verifiers stamped a level)."""
    level = ""
    tool = ""
    for line in text.splitlines():
        stripped = line.rstrip("\r\n")
        if stripped.startswith(_VERIFICATION_LEVEL_PREFIX) and not level:
            level = stripped[len(_VERIFICATION_LEVEL_PREFIX) :].strip()
        elif stripped.startswith(_VERIFIED_WITH_PREFIX) and not tool:
            tool = stripped[len(_VERIFIED_WITH_PREFIX) :].strip()
    return level, tool


def runtime_label(text: str) -> str:
    """What the verifier proved about the chunk's example, in its own words.

    A ``Runtime-Status`` line (java, dotnet: the example was started) wins: ``compiled and ran, produced N
    bytes`` (ran, exit 0, an artefact with content); ``compiles; fails at runtime: <error>``; ``compiles;
    produced no output`` (ran, exit 0, an empty artefact). Otherwise a ``Verification-Level`` line this server
    knows gives its sentence (``LEVEL_LABELS``): python and cpp runs say they ran, go / rust / cpp-compile that
    they built, typescript that it type-checked. A chunk with neither (a legacy chunk, or an unknown level) is
    ``compiled only (run not verified)``. A label never claims more than the lines say.
    """
    status, produced, error = _runtime_fields(text)
    if status == _STATUS_RAN:
        return f"compiled and ran, produced {produced if produced is not None else 0} bytes"
    if status == _STATUS_FAILED:
        return f"compiles; fails at runtime: {error or 'error not recorded'}"
    if status == _STATUS_NO_OUTPUT:
        return RUNTIME_LABEL_NO_OUTPUT
    level = _verification_fields(text)[0]
    return LEVEL_LABELS.get(level, RUNTIME_LABEL_COMPILED_ONLY)


def _runtime_rank(text: str) -> int:
    """Sort rank of a chunk: 0 for one that is not known to fail, 1 for one whose run failed or produced
    nothing. Such an example is served after every other, with its honest label."""
    status = _runtime_fields(text)[0]
    return 1 if status in (_STATUS_FAILED, _STATUS_NO_OUTPUT) else 0


def _verification_note(text: str) -> str:
    """The fixed sentence saying what ``verified`` means for the chunk: its provenance and exactly what
    running it proved (``runtime_label``)."""
    label = runtime_label(text)
    tool = _verification_fields(text)[1]
    if tool:
        label = f"{label} (verified with {tool})"
    if _provenance(text) == "authored":
        return f"Authored for this index; {label}; {AUTHORED_NOTE_TAIL}"
    if _provenance(text) == "upstream-sample":
        # TC-874: say what it is - a file of the upstream repository, adapted - and never describe it as the
        # upstream README's example. The label (what running it proved) is the same derived one.
        path, commit = _sample_source(text)
        origin = f"{path} at {commit}" if path else "a file"
        return f"Adapted from {origin} of the upstream repository (MIT); {label}; {UPSTREAM_SAMPLE_NOTE_TAIL}"
    return f"{label}; {README_NOTE_TAIL}"


def _same_example(seen: set[str], fqn: str) -> bool:
    """True when an example with this title (the ``FQN:`` line, whitespace collapsed, case folded) was
    already taken; otherwise remembers it. One example is one answer, however many chunks hold it. Two
    DIFFERENT titles are two examples even when their code is the same."""
    key = " ".join(fqn.split()).lower()
    if not key:
        return False
    if key in seen:
        return True
    seen.add(key)
    return False


def _find_marker_line(lines: list[str]) -> int | None:
    """Index of the LAST line that is exactly ``Example:``, or ``None``."""
    for index in range(len(lines) - 1, -1, -1):
        if lines[index].rstrip("\r\n") == _EXAMPLE_MARKER:
            return index
    return None


def _extract_example(text: str) -> str | None:
    """The code alone: the text after the LAST line that is exactly ``Example:``, with trailing
    ``Source-Commit:`` lines and trailing blank lines removed and nothing else changed.

    (The earlier substring split at the first ``Example:`` landed inside the ``FQN: Example: <title>``
    line, so the snippet began with the title, ``Kind:`` and prose and ended with ``Source-Commit:``.)
    """
    lines = text.splitlines(keepends=True)
    marker = _find_marker_line(lines)
    if marker is None:
        return None
    body = lines[marker + 1 :]
    while body and (not body[-1].strip() or body[-1].startswith("Source-Commit:")):
        body.pop()
    return "".join(body).rstrip("\r\n")


@dataclass(frozen=True)
class ExampleMatch:
    """``coverage`` means two different things depending on ``source`` (TC-331): for
    ``source="exact"`` it is unconditionally ``1.0`` (definitionally exact); for
    ``source="lexical"`` it is the lexical fallback's own token-overlap fraction (see
    ``relevance.RELEVANCE_THRESHOLD``); for ``source="vector"`` it is the vector fallback's own cosine
    similarity (see ``_VECTOR_SIMILARITY_THRESHOLD``); for ``source="code"`` (TC-890, the last-resort
    tier) it is always ``0.0``: that tier computes no relevance score, so no threshold may read one.
    These numbers are not interchangeable - always check ``source`` before comparing or thresholding
    ``coverage`` across matches, rather than assuming it is one fixed kind of number.

    ``match_basis`` (TC-543, additive, last field) says plainly what ``coverage`` is for that answer:

    - ``exact_title``: the query was the example's own title (its ``FQN:`` line); ``coverage`` is 1.0.
    - ``title_word_and_example_text``: a lexical answer to a short query (at most two distinctive terms)
      that was anchored on a word of the example's title; ``coverage`` is the weighted share of the
      query's terms present in the example text, 1.0 meaning all are present.
    - ``query_terms_in_example_text``: a lexical answer to a longer query, judged by the coverage floor
      alone; ``coverage`` is the weighted share of the query's terms present in the example text.
    - ``embedding_similarity``: the vector fallback; ``coverage`` is a cosine similarity.
    - ``identifier_in_example_code_last_resort``: nothing else answered, and the example's code calls or
      names the one queried word (``MATCH_BASIS_LOOSE_CODE``); ``coverage`` is 0.0, not a measure.
    - ``word_in_example_code_last_resort``: nothing else answered, and the example's code holds the one queried
      word (a comment or string counts) while other examples do not, or a generic README example's opening
      sentence names it (``MATCH_BASIS_LOOSE_WORD``); ``coverage`` is 0.0, not a measure.

    A lexical ``coverage`` is not a relevance probability: 1.0 means every query term is present in the
    example, not that the example is about them. It defaults to ``""`` for a hand-built match.

    ``language``, ``source_commit`` and ``verification`` (TC-544, additive, last fields, all default ``""``)
    say what the generation really holds about the snippet: the language of the deployment's platform
    (``""`` for an unknown platform), the chunk's ``Source-Commit:`` value (``""`` when the line is
    absent) and one fixed sentence saying what ``verified`` means for this provenance. That sentence is
    deliberately short of a full record: the toolchain, flags and assembled source the ingestion verifier
    used are not in the generation, and the verifier may have added the README's imports or an entry
    point that the snippet does not show.

    ``confidence`` (TC-584, additive, last field) is ``MATCH_CONFIDENCE_CONFIDENT`` or
    ``MATCH_CONFIDENCE_LOOSE`` for every source now (TC-688, RT3, SLIDES-NET-005 - a deliberate,
    pre-authorized reversal of TC-584's original "vector only" scope; see
    ``docs/DECISION_LOG.md``'s 2026-11-01 "Workstream K" entry):

    - ``source="vector"``: unchanged - whether ``coverage`` (the cosine similarity) is at or above
      ``_VECTOR_CONFIDENT_FLOOR``.
    - ``source="exact"``: always ``MATCH_CONFIDENCE_CONFIDENT`` - the query WAS the example's own
      title, definitionally exact, the strongest evidence this tool can have.
    - ``source="lexical"``: ``MATCH_CONFIDENCE_CONFIDENT`` when ``match_basis`` is
      ``exact_title``/``title_word_and_example_text`` (the match is anchored on a word of the
      example's own TITLE - the same strong, title-level evidence the exact branch has);
      ``MATCH_CONFIDENCE_LOOSE`` otherwise (``query_terms_in_example_text``,
      ``code_identifier_in_example_code``, ``rare_code_word_in_example_code`` - admitted on
      coverage or a code-anchor alone, with no title relation to the query). See
      ``_lexical_confidence`` below - it reuses ``match_basis``, the closest existing quality
      signal a lexical match already carries, rather than inventing a new one.
    - ``source="code"`` (TC-890, TC-905): always ``MATCH_CONFIDENCE_LOOSE``.

    Never ``""`` for any source now - always one of the two named strings.

    ``known_defects`` (TC-670, G3/REQ-G3-011, additive, last field, defaults ``()``) is a rendered
    disclosure line (``get_symbol.known_defect_lines``'s own wording - the same function
    ``get_symbol.py``/``search_symbols.py`` already call) for every committed known-defect entry
    that applies to a REAL symbol this example's own CODE SNIPPET literally names - never the
    example's own pseudo ``Example: <title>`` FQN, which no real registry entry's ``subject.refs``
    ever names. Set for ``source="exact"``, ``source="lexical"`` and (TC-890) ``source="code"``
    matches; always ``()`` for ``source="vector"`` (out of this card's scope). Empty when no defect data is recorded for this
    pilot yet, or none of it applies to a symbol the example's own code actually uses.
    """

    scope: Scope
    generation_id: str
    fqn: str
    snippet: str
    coverage: float
    source: str
    found: bool = True
    # TC-465: "authored" when the chunk has the line ``Provenance: authored`` (an example written
    # for the library and really verified), "readme" for a README example the verifier passed.
    provenance: str = "readme"
    # TC-543: what ``coverage`` is for this answer; one of the MATCH_BASIS_* strings, "" when hand-built.
    match_basis: str = ""
    # TC-544: language of the deployment's platform, the chunk's pinned source commit, and what verified means.
    language: str = ""
    source_commit: str = ""
    verification: str = ""
    # TC-584/TC-688: "confident" or "loose" for EVERY source (see the class docstring); "" only for a
    # hand-built match that never went through find_examples() at all.
    confidence: str = ""
    # TC-670: a known-defect disclosure line for every real symbol the example's own CODE names;
    # () when none applies, or for a vector match (not wired by this card).
    known_defects: tuple[str, ...] = ()


class ExampleMissReason(str, Enum):
    """TC-688 (RT3): one stable, importable identity per distinct "no verified example" reason
    this tool reports - before this card, ``NoExampleFound.reason`` only ever carried free text:
    the module constant ``_NO_MATCH_REASON``, the near-identical-but-separately-spelled bare
    field default below, ``NOT_CONFIGURED_REASON``, and one inline literal in ``find_examples()``
    itself - four independently-worded strings with no shared, matchable identity. Each member's
    VALUE here is exactly the text this tool already served before this card (not reworded) - the
    only change is giving each one a name. Being ``(str, Enum)`` (the identical pattern this
    project's own ``revision_negotiation.FallbackReason`` already uses), a member compares equal
    to and JSON-encodes as its own plain string value with zero extra code, so every existing
    caller or test comparing ``result.reason == "no verified example matches this query"`` keeps
    working unchanged - this is a reversal of TC-584's "confidence not applicable" framing for a
    different, unrelated field, not a rename of any caller-visible text.

    ``str()``/f-string formatting is a DIFFERENT story: plain ``(str, Enum)`` with no explicit
    ``__str__`` override uses ``Enum.__str__``'s own default, which renders ``f"{member}"`` as
    ``"ExampleMissReason.NO_MATCH"`` (the class-qualified member name), not the plain value text -
    this is the exact, well-known reason Python added ``StrEnum`` in 3.11 (deliberately not used
    here; see this project's own ``pyproject.toml`` comment). The ``__str__`` override just below
    exists specifically to close that gap, so every f-string site that interpolates a reason
    (e.g. ``f"{reason} (semantic fallback skipped: ...)"``) renders the plain value text too.

    NO_MATCH: the general miss - nothing (lexical or vector) answered the query.
    NOT_CONFIGURED: the general miss's own by-design variant for a lexical-only deployment
    (TC-562) - no embedding gateway is configured, so the vector stage was never asked.
    NO_EXAMPLES_IN_GENERATION: the generation holds no verified example at all (TC-381) - no
    vector/lexical ranking is even attempted.
    """

    def __str__(self) -> str:
        """Render as the plain value text, not ``Enum.__str__``'s default ``"ClassName.MEMBER"``
        (see class docstring) - fixes every ``f"{reason}..."`` interpolation site at once."""
        return self.value

    NO_MATCH = "no verified example matches this query"
    NOT_CONFIGURED = (
        "no verified example matches this query (semantic search is not configured in this "
        "deployment: examples are matched on their words only)"
    )
    NO_EXAMPLES_IN_GENERATION = "no verified example exists in this generation"


@dataclass(frozen=True)
class NoExampleFound:
    """An explicit miss. Never smoothed over into an unrelated snippet.

    ``found`` (always ``False``) and ``reason`` are additive (TC-381): the miss shape the tool
    description promises carries a found marker and the reason nothing was returned.

    ``vector_fallback`` (TC-508, additive) is ``None`` when the semantic stage ran normally or was
    never applicable, and otherwise says why it was skipped: ``skipped_timeout``,
    ``skipped_circuit_open`` or ``skipped_error``.

    ``reason``'s default (TC-688) is ``ExampleMissReason.NO_MATCH`` - the SAME named identity
    ``find_examples()`` itself now assigns explicitly wherever this exact text was previously
    typed out a second time, rather than a separately-spelled literal that happened to read the
    same.
    """

    scope: Scope
    query: str
    found: bool = False
    reason: str = ExampleMissReason.NO_MATCH
    vector_fallback: str | None = None


# TC-562: the by-design lexical-only deployment (no embedding gateway configured) is not a failure.
STATUS_NOT_CONFIGURED = "not_configured"
# TC-688: kept as a public alias of ExampleMissReason.NOT_CONFIGURED's own value - nothing else in
# this codebase imports this name (confirmed), but the name itself predates this card.
NOT_CONFIGURED_REASON = ExampleMissReason.NOT_CONFIGURED
_SKIP_WORDS = {
    STATUS_SKIPPED_TIMEOUT: "timeout",
    STATUS_SKIPPED_CIRCUIT_OPEN: "circuit open",
    STATUS_SKIPPED_ERROR: "error",
}


def _real_symbol_fqns(documents: Mapping[str, Mapping[str, str]]) -> dict[str, frozenset[str]]:
    """TC-670: this scope's own real, fully-qualified symbol FQNs, grouped by short name - the
    identical ``extract_fqn``/``_NON_SYMBOL_FQN_PREFIXES`` filter ``search_symbols.py``'s own
    Miss-path loop uses to build its ``known_fqns`` list. Deliberately NOT the general-purpose
    symbol/example/documentation classifier ``relevance`` exports for other tools: this file's own
    ``is_verified_example_text`` is the ONE predicate it uses for what a chunk is (a dedicated test
    pins that this module's source never reaches for that other classifier at all), so this is
    reimplemented locally with the one predicate this file already has, exactly as
    ``relevance.known_symbol_names`` does the equivalent short-name-only computation for the code
    anchor above, in its own module, with its own equivalent tool). The last-segment SPLIT itself
    (``relevance.fqn_last_segment``) is shared with ``relevance.known_symbol_names``, not
    reimplemented here, because this module may never compile its own regex pattern (see
    ``relevance.fqn_last_segment``'s own docstring for the security-boundary reason).

    Used only by ``_example_known_defects`` below, to connect a real symbol an example's own CODE
    names back to a real committed known-defect entry, which may reference either the symbol's bare
    short name or its namespace-qualified form (confirmed against the real, committed
    ``config/known_defects/*.yaml`` registry: cells/typescript's own entries use the bare
    ``Workbook``, cells/net's own entries use the qualified ``Aspose.Cells_FOSS.Workbook``, for the
    identical real class).
    """
    grouped: dict[str, set[str]] = {}
    for document in documents.values():
        fqn = extract_fqn(document.get("text", ""))
        if fqn is None or fqn.startswith(_NON_SYMBOL_FQN_PREFIXES):
            continue
        short = fqn_last_segment(fqn)
        if short:
            grouped.setdefault(short, set()).add(fqn)
    return {short: frozenset(fqns) for short, fqns in grouped.items()}


def _example_known_defects(
    scope: Scope,
    fqns_by_short: Mapping[str, frozenset[str]],
    code: str,
    text: str,
    documents: Mapping[str, Mapping[str, str]] | None = None,
) -> tuple[str, ...]:
    """TC-670 (G3/REQ-G3-011): the known-defect disclosure for every REAL symbol this example's own
    CODE SNIPPET literally names, through the real ``get_symbol.known_defect_lines`` (the identical
    function ``get_symbol.py``/``search_symbols.py`` already call) - never the example's own pseudo
    ``Example: <title>`` FQN, which no real registry entry's ``subject.refs`` ever names, so that
    naive lookup would never surface anything against real data.

    A real symbol is recognised the same CASE-SENSITIVE way ``relevance.known_symbol_names`` is
    built for the code anchor above: *code* (the example's OWN CODE SNIPPET specifically - the same
    scoping ``code_anchored`` already enforces, so a symbol name appearing only in surrounding
    prose never triggers a disclosure here either) is scanned for alphanumeric runs, and each run
    that is a real short name in *fqns_by_short* is tried both as its bare short name and as every
    one of its real, fully-qualified FQNs - the real committed registry uses either form depending
    on the pilot (see ``_real_symbol_fqns``'s own docstring). *text* is the example chunk's own
    text, for the identical ``Source-Commit:`` commit-scoping every other ``known_defect_lines``
    call site already gets. Registry file order, deduplicated by rendered line.

    The alphanumeric-run scan itself is ``relevance.symbol_words``, not a locally compiled
    pattern - this module may never compile its own regex pattern (see
    ``relevance.symbol_words``'s own docstring for the security-boundary reason).

    TC-795 (RD2-237): when *documents* is given, the lines for the types that OWN a member this
    code calls are appended (``get_symbol.called_member_defect_lines``) - the literal scan above
    cannot see ``pres.getSlides().addClone(slide)``'s defective ``ISlideCollection``, since that
    type's name never appears. Appended after, deduplicated by rendered line.
    """
    code_words = symbol_words(code)
    if not code_words:
        return ()
    candidates: list[str] = []
    seen_candidates: set[str] = set()
    for short in code_words:
        fqns = fqns_by_short.get(short)
        if fqns is None:
            continue
        if short not in seen_candidates:
            seen_candidates.add(short)
            candidates.append(short)
        for fqn in sorted(fqns):
            if fqn not in seen_candidates:
                seen_candidates.add(fqn)
                candidates.append(fqn)
    lines: list[str] = []
    seen_lines: set[str] = set()
    for candidate in candidates:
        for line in known_defect_lines(scope, candidate, text, for_example=True):
            if line not in seen_lines:
                seen_lines.add(line)
                lines.append(line)
    if documents is not None:
        for line in called_member_defect_lines(scope, documents, code, text):
            if line not in seen_lines:
                seen_lines.add(line)
                lines.append(line)
    return tuple(lines)


def find_examples(
    store: GenerationManifestStore, scope: Scope, query: str, *, top_k: int = 5
) -> list[ExampleMatch] | NoExampleFound:
    """A verified snippet for *query*: an exact FQN match first (a direct FQN lookup
    over the generation's documents), a semantic (lexical) search over every OTHER example-bearing chunk otherwise.

    Never executes a snippet, and never returns one when nothing - exact or semantic - has
    one to offer.
    """
    original_query = query
    query = fold_query(query)
    # TC-616 (Q3, G3/REQ-G3-011): a literal "Aspose.<family>" dotted product-name mention no longer
    # stays a single dotted token for this tool's own term machinery, exactly as TC-610 proved in
    # isolation. Additive to fold_query above, not a replacement.
    query = normalize_query(query, scope.family)
    key = scope_key(scope, SOURCE_KIND)
    active_generation_id = store.read_active(key)
    if active_generation_id is None:
        return NoExampleFound(scope, original_query, reason="no published generation for this scope")

    manifest = store.read_generation(key, active_generation_id)
    lexical_payload = manifest.payload.get("lexical_index")
    documents = (lexical_payload or {}).get("documents") or {}
    if not documents:
        return NoExampleFound(scope, original_query, reason="published generation has no document index")

    # Exact branch: the query IS an example's pseudo-FQN. Looked up directly over this generation's
    # documents (not through ``get_symbol``), so ``get_symbol`` can stop returning pseudo-symbols
    # without breaking this.
    exact_texts = [
        document["text"]
        for document in documents.values()
        if is_verified_example_text(document["text"])
        and extract_fqn(document["text"]) == query
        and _extract_example(document["text"]) is not None
    ]
    if exact_texts:
        # Two chunks with one title are one example: the one whose run did not fail is the answer (TC-565).
        text = min(exact_texts, key=_runtime_rank)
        exact_code = _extract_example(text) or ""
        return [
            ExampleMatch(
                scope,
                active_generation_id,
                query,
                exact_code,
                coverage=1.0,
                source="exact",
                provenance=_provenance(text),
                match_basis=MATCH_BASIS_EXACT_TITLE,
                language=_PLATFORM_LANGUAGE.get(scope.platform, ""),
                source_commit=_source_commit(text),
                verification=_verification_note(text),
                # TC-688 (RT3, SLIDES-NET-005): always confident - definitionally exact.
                confidence=_lexical_confidence(MATCH_BASIS_EXACT_TITLE),
                # TC-670: disclose a known defect for any real symbol this example's own CODE names.
                known_defects=_example_known_defects(
                    scope, _real_symbol_fqns(documents), exact_code, text, documents
                ),
            )
        ]

    example_doc_ids = [
        doc_id for doc_id, document in documents.items() if is_verified_example_text(document["text"])
    ]
    if not example_doc_ids:
        return NoExampleFound(scope, original_query, reason=ExampleMissReason.NO_EXAMPLES_IN_GENERATION)

    # TC-516: a query with no distinctive term ("Example:", "pdf examples") names no task, so no example
    # can answer it; and relevance is IDF-weighted with every identifier-like query word required.
    # TC-616: the scope's own platform/runtime word ("net", "java", ...) is excluded here too, exactly
    # like the family word, so it can no longer count as the query's one distinctive term.
    if not distinctive_terms(query, scope.family, platform=scope.platform) or not has_minimum_evidence(query):
        return NoExampleFound(scope, original_query)
    terms = query_terms(query, scope.family, platform=scope.platform)
    weights = term_weights(terms, lexical_payload)
    required = required_terms(query)
    # TC-670 (G3/REQ-G3-011): widens which query terms the CODE ANCHOR watches for, additive beside
    # the existing compound-identifier check (``required``) above - never replacing it, and never
    # touching ``guarded_coverage``'s own ``required`` gate just below, which stays exactly
    # ``required_terms(query)``, byte-for-byte as before. ``known_symbol_names`` below is called
    # with THIS generation's own ``documents`` for this scope's own real short symbol names (never
    # a global or cross-pilot list - see that function's own docstring). The match against
    # it is a literal, CASE-SENSITIVE comparison of the query's own original-cased words: the
    # common English word "workbook" must never anchor on the real class "Workbook" through this
    # mechanism, only an exact-case "Workbook" in the query does.
    symbol_names = known_symbol_names(documents)
    symbol_required = frozenset(stem_token(word) for word in symbol_words(query) if word in symbol_names)
    # TC-672 (Q10b, G3/REQ-G3-011): the narrower identifier/symbol anchor alone (TC-635/TC-670),
    # kept separately so the per-document loop below can tell whether admission would ALREADY have
    # happened through it alone, before the new rarity-gated word below ever widens it further.
    narrow_code_anchor_required = required | symbol_required
    # TC-672: a THIRD additive admission path - a rarity-gated plain-code-word anchor - beside the
    # title anchor, the prefix anchor and the identifier/symbol code anchor above. A query's plain,
    # ordinary distinctive term (``formula``) anchors through this path only when it is RARE within
    # THIS SCOPE'S OWN example corpus: present in strictly fewer than half of this scope's own
    # example documents' own CODE SNIPPET specifically (the same ``_extract_example(text)`` +
    # ``tokenize()`` scoping ``code_anchored`` already uses). Computed fresh every call from this
    # scope's own ``example_doc_ids`` alone - never cached across calls or scopes, never mixed with
    # any other scope's corpus.
    code_example_frequency: dict[str, int] = {}
    example_code_tokens: dict[str, frozenset[str]] = {}
    # TC-672: a per-document, per-term RAW occurrence count (never deduplicated) - additive beside
    # ``example_code_tokens`` above, used only by the rare-code-word admission decision below to
    # tell a term genuinely woven into an example's own code (named more than once, e.g.
    # ``setFormula1``/``setFormula2``) from one that merely happens to appear once in passing (see
    # that decision's own comment for the real measured regression this guards against).
    example_code_token_counts: dict[str, dict[str, int]] = {}
    for _doc_id in example_doc_ids:
        _code_tok_list = [
            stem_token(_tok) for _tok in tokenize(_extract_example(documents[_doc_id]["text"]) or "")
        ]
        _code_toks = frozenset(_code_tok_list)
        example_code_tokens[_doc_id] = _code_toks
        _counts: dict[str, int] = {}
        for _tok in _code_tok_list:
            _counts[_tok] = _counts.get(_tok, 0) + 1
        example_code_token_counts[_doc_id] = _counts
        for _tok in _code_toks:
            code_example_frequency[_tok] = code_example_frequency.get(_tok, 0) + 1
    # TC-672: two measured safety guards beside the card's own rarity comparison (both real
    # regressions this worker found by re-running the ratchet bundle, reported in this card's own
    # worker report):
    #
    # (1) a term with ZERO occurrences in this scope's own example code is trivially "rare" by the
    # comparison alone (0 * 2 < n for any n >= 1), which would make ``code_anchor_required``
    # non-empty for almost every query - silently breaking the pre-existing, deliberate "the call
    # itself is skipped, not just trivially False" guarantee TC-670 documents just below. A term
    # absent everywhere can never admit through ``code_anchored`` anyway (no document's code has
    # it), so requiring a real, strictly-positive count costs no real admission.
    #
    # (2) this path is eligible only for a query with AT MOST ONE distinctive term, and never for
    # one of the 8 measured-dangerous generic verbs (``_RARE_CODE_WORD_EXCLUDED_TERMS`` above) -
    # without this, a query of several terms where only ONE happens to be locally rare (e.g. "set
    # password" against the real pdf/go generation, where "password" sits at 1 of 6 example
    # documents) admits a document whose TITLE shares no word with the query at all, through
    # ``code_anchored``'s own "any required term present" semantics - exactly the single-shared-
    # word false-positive risk TC-543's title anchor exists to close for a short query, and a real
    # pinned-test regression this worker measured and is narrowing the mechanism to avoid, per this
    # card's own instruction.
    #
    # (3) this path is eligible only when this scope's own example corpus has at most
    # ``_RARE_CODE_WORD_MAX_SCOPE_EXAMPLES`` documents - see that constant's own comment for the
    # real measured regression (slides/net, 8 example documents) this guards against.
    rare_code_required = (
        frozenset(
            t
            for t in terms
            if t not in _RARE_CODE_WORD_EXCLUDED_TERMS
            and code_example_frequency.get(t, 0) > 0
            and code_example_frequency.get(t, 0) * 2 < len(example_doc_ids)
        )
        if len(distinctive_terms(query, scope.family, platform=scope.platform)) <= 1
        else frozenset()
    )
    # TC-839: above the cap the rare code word is judged per document (it must also be in the example's own
    # description, see the TC-839 note under ``_RARE_CODE_WORD_MAX_SCOPE_EXAMPLES``); at or below it, as TC-672/TC-810 always did.
    scope_above_rare_cap = len(example_doc_ids) > _RARE_CODE_WORD_MAX_SCOPE_EXAMPLES
    code_anchor_required = required | symbol_required | rare_code_required
    # TC-797: a query word this scope's own examples all use (cells' "workbook") names the product, not a
    # subject, so a lead-in sentence that merely repeats it (relevance.lead_in_anchored) must not anchor.
    ubiquitous_terms = family_generic_stems(
        distinctive_terms(query, scope.family), scope.family, lexical_payload
    )
    bm25 = dict(query_lexical_index_scored(lexical_payload, query, top_k=len(documents)))
    # TC-635 (Q10, G3/REQ-G3-011): two more, strictly additive admission paths beside the existing
    # title anchor - a code-identifier anchor and a bounded prefix title match - never replacing or
    # weakening the title anchor itself, nor the coverage floor above. ``code_basis`` records, per
    # document, WHICH code anchor admission rests on ALONE (title_anchored and title_prefix_anchored
    # both False for that document): ``"identifier"`` for the existing identifier/symbol anchor
    # (TC-635/TC-670, ``MATCH_BASIS_CODE_WORD``), ``"rare"`` for the new rarity-gated plain-word
    # anchor (TC-672, ``MATCH_BASIS_RARE_CODE_WORD``) that would NOT have admitted through the
    # identifier/symbol anchor alone, and ``""`` when neither admits - so neither basis ever
    # double-counts a match the existing title-anchor machinery already explains, and the new label
    # is never assigned to a match the narrower, pre-existing mechanism already explains on its own.
    scored: list[tuple[float, float, str, str]] = []
    for doc_id in example_doc_ids:
        doc_coverage = guarded_coverage(terms, documents[doc_id]["tokens"], required, weights)
        text = documents[doc_id]["text"]
        title = (extract_fqn(text) or "")[len(_EXAMPLE_FQN_PREFIX) :]
        # TC-797: a generic README heading ("Quick Start (2)") names no subject, so its lead-in sentence
        # (relevance.lead_in_anchored) stands in for the title; a specific title is judged as before.
        title_hit = title_anchored(query, scope.family, title) or lead_in_anchored(
            query, scope.family, text, ubiquitous_terms
        )
        prefix_hit = not title_hit and title_prefix_anchored(query, scope.family, title)
        # ``code_anchor_required`` (the compound-identifier check widened by the real-symbol-name
        # check, TC-670, and by the rarity-gated plain word, TC-672) is checked FIRST so that a
        # query with no eligible term never even calls ``code_anchored`` - not merely a trivially
        # False result, but the call itself skipped, exactly like every query that reached this gate
        # before any of these cards. TC-672 reuses ``example_code_tokens[doc_id]`` (computed once,
        # above) instead of re-tokenizing ``_extract_example(text)`` a second time here.
        code_basis = ""
        if code_anchor_required and not title_hit and not prefix_hit:
            code_tokens = example_code_tokens[doc_id]
            if narrow_code_anchor_required and code_anchored(narrow_code_anchor_required, code_tokens):
                code_basis = "identifier"
            elif code_anchored(code_anchor_required, code_tokens):
                # TC-672: a THIRD measured safety guard, beside the two above - a real regression
                # this worker found re-running the full ratchet bundle (test_round3_retrieval_corpus.py):
                # a rare word present only ONCE in this one document's own code can still be a purely
                # incidental mention (e.g. "recipient" named once while building an unrelated message,
                # or "layout" named once in an example about something else entirely), wrongly
                # outranking the document the query actually meant - "formula"'s own measured, genuine
                # case names its concept TWICE (``setFormula1``/``setFormula2``). Requiring the rare
                # term to recur at least twice in the SAME document's own code - never merely present -
                # is a real, measured additional bar this card's own worker report states in full,
                # with the real wrong_conf numbers before and after.
                rare_hits = rare_code_required & code_tokens
                if scope_above_rare_cap:
                    # TC-839: a scope past the cap admits the word only for an example whose description names it
                    # too; that mention stands in for the recurrence / uniqueness bar below.
                    # TC-874: README-derived ONLY, decided consciously for an upstream sample: its description is
                    # prose written here around an adapted upstream test/sample (a workflow summary, like an
                    # authored one), not the upstream author's own words tying the example to the word, so it is
                    # NOT evidence and falls through to the unmodified bar below. (The title anchor itself is not
                    # provenance-gated: an upstream sample is title-anchored exactly like an authored example.)
                    if _provenance(text) == "readme" and present_terms(
                        rare_hits, tokenize(example_prose(text))
                    ):
                        code_basis = "rare"
                    rare_hits = (
                        frozenset()
                    )  # judged above: the bar below is the at-or-under-the-cap band's own
                # TC-810: "recurs twice" is waived for a term UNIQUE in the scope (present in the code of
                # exactly one example): nothing else in this scope's examples could be the answer to a
                # query for it, so one mention is enough (measured: 124 -> 132 hits, wrong-confident
                # unchanged at 41; a term in two or more examples still has to recur twice).
                if rare_hits and any(
                    example_code_token_counts[doc_id].get(_term, 0)
                    >= (1 if code_example_frequency.get(_term, 0) == 1 else 2)
                    for _term in rare_hits
                ):
                    code_basis = "rare"
        code_only = code_basis != ""
        if doc_coverage >= RELEVANCE_THRESHOLD and (title_hit or prefix_hit or code_only):
            scored.append((doc_coverage, bm25.get(doc_id, 0.0), doc_id, code_basis))
    # TC-565: an example whose run failed or produced nothing is served after every other one, and one
    # example held by several chunks is answered once, by its highest-scoring chunk.
    # TC-810: a match admitted ONLY through the rare-code-word path (loose) is served after every match
    # that is title-, prefix- or identifier-anchored - widening that path to larger scopes must never let
    # a loose body mention outrank the example the query actually names (measured: pdf/net "extract",
    # email/net "attachment", 3d/python "STL" each had their confident title answer pushed down).
    scored.sort(
        key=lambda item: (
            _runtime_rank(documents[item[2]]["text"]),
            item[3] == "rare",
            -item[0],
            -item[1],
            item[2],
        )
    )
    hits: list[tuple[str, float, str]] = []
    seen_fqns: set[str] = set()
    for doc_coverage, _score, doc_id, code_basis in scored:
        if _same_example(seen_fqns, extract_fqn(documents[doc_id]["text"]) or ""):
            continue
        hits.append((doc_id, doc_coverage, code_basis))
        if len(hits) >= top_k:
            break
    if not hits:
        vector_matches, note = _vector_fallback(manifest, scope, active_generation_id, query, top_k)
        if vector_matches:
            return vector_matches
        # TC-890: the last resort, only here, after every stage above found nothing.
        loose_ids = _loose_code_doc_ids(scope, documents, example_doc_ids, query, top_k)
        loose_basis = MATCH_BASIS_LOOSE_CODE
        if not loose_ids:
            # TC-905: ... and when that finds nothing either, the word an example's code holds, so that a library
            # which gains examples keeps every answered word.
            loose_ids = _loose_word_doc_ids(scope, documents, example_code_tokens, bm25, query, top_k)
            loose_basis = MATCH_BASIS_LOOSE_WORD
        if loose_ids:
            fqns_by_short = _real_symbol_fqns(documents)
            return [
                ExampleMatch(
                    scope=scope,
                    generation_id=active_generation_id,
                    fqn=extract_fqn(text) or "",
                    snippet=code,
                    coverage=0.0,
                    source=_SOURCE_CODE,
                    provenance=_provenance(text),
                    match_basis=loose_basis,
                    language=_PLATFORM_LANGUAGE.get(scope.platform, ""),
                    source_commit=_source_commit(text),
                    verification=_verification_note(text),
                    confidence=MATCH_CONFIDENCE_LOOSE,
                    known_defects=_example_known_defects(scope, fqns_by_short, code, text, documents),
                )
                for text, code in (
                    (documents[doc_id]["text"], _extract_example(documents[doc_id]["text"]) or "")
                    for doc_id in loose_ids
                )
            ]
        reason: str = ExampleMissReason.NO_MATCH
        if note == STATUS_NOT_CONFIGURED:
            reason = ExampleMissReason.NOT_CONFIGURED
        elif note in _SKIP_WORDS:
            reason = f"{reason} (semantic fallback skipped: {_SKIP_WORDS[note]})"
        return NoExampleFound(scope, original_query, reason=reason, vector_fallback=note)

    lexical_basis = (
        MATCH_BASIS_TITLE_WORD
        if len(distinctive_terms(query, scope.family, platform=scope.platform)) <= TITLE_ANCHOR_MAX_TERMS
        else MATCH_BASIS_QUERY_TERMS
    )
    # TC-670: computed once for every hit of this call, not once per hit - the mapping is the same
    # for every document of this one generation.
    fqns_by_short = _real_symbol_fqns(documents)
    matches = []
    for doc_id, doc_coverage, code_basis in hits:
        text = documents[doc_id]["text"]
        lexical_code = _extract_example(text) or ""
        if code_basis == "identifier":
            match_basis = MATCH_BASIS_CODE_WORD
        elif code_basis == "rare":
            match_basis = MATCH_BASIS_RARE_CODE_WORD
        else:
            match_basis = lexical_basis
        matches.append(
            ExampleMatch(
                scope=scope,
                generation_id=active_generation_id,
                fqn=extract_fqn(text) or "",
                snippet=lexical_code,
                coverage=doc_coverage,
                source="lexical",
                provenance=_provenance(text),
                match_basis=match_basis,
                language=_PLATFORM_LANGUAGE.get(scope.platform, ""),
                source_commit=_source_commit(text),
                verification=_verification_note(text),
                # TC-688 (RT3, SLIDES-NET-005): confident when title-anchored, loose otherwise -
                # see _lexical_confidence and the ExampleMatch class docstring.
                confidence=_lexical_confidence(match_basis),
                # TC-670: disclose a known defect for any real symbol this example's own CODE names.
                known_defects=_example_known_defects(scope, fqns_by_short, lexical_code, text, documents),
            )
        )
    return matches


def _vector_fallback(
    manifest: GenerationManifest, scope: Scope, generation_id: str, query: str, top_k: int
) -> tuple[list[ExampleMatch], str | None]:
    """TC-331: one more, strictly additive attempt when the lexical fallback above found
    nothing at all - never called otherwise, so it can only ever turn an existing
    ``NoExampleFound`` into a real match, never regress an existing hit.

    Embeds *query* through the real embedding gateway and ranks the WHOLE vector-indexed
    corpus against it first (never cuts candidates by ``top_k`` before filtering - the same
    discipline ``search_symbols.py``'s own docstring establishes), filtered to verified-example
    points scoring at or above ``_VECTOR_SIMILARITY_THRESHOLD`` (or ``_VECTOR_GENERIC_FLOOR`` for a
    generic-titled one, TC-584), truncated to the caller's real ``top_k`` only at the end. Among
    candidates that each clear their own floor, every specifically-titled one is ranked ahead of
    every generic-titled one (TC-584) - never excluded outright, just never allowed to outrank a
    real, on-topic answer.

    Fully exception-safe end to end, not only around the embed call itself: a missing vector
    index (an older-shaped generation published before vector indexing existed), a missing
    gateway configuration, a network error, a budget-exceeded error, or any other failure
    anywhere in this stage returns no matches instead of raising - ``find_examples()`` then
    falls through to its existing ``NoExampleFound`` return, exactly mirroring the
    mission plan's own named risk mitigation ("deterministic/lexical fallback always
    available").

    Returns ``(matches, note)``. The query embedding runs through the process-wide
    ``VectorFallbackGuard`` (TC-508): one attempt, a hard deadline, and a circuit breaker. When it
    is skipped, *note* is the guard's status string (``skipped_timeout``, ``skipped_circuit_open``
    or ``skipped_error``); otherwise it is ``None``. The query text is only ever handed to the
    provider inside the guarded function, so with the circuit open the provider is not even
    constructed.
    """
    vector_payload = manifest.payload.get("vector_index")
    points = (vector_payload or {}).get("points") or []
    if not points:
        return [], None

    # TC-562: with the real provider and no gateway endpoint or key set, the deployment is lexical-only BY DESIGN:
    # say so (``not_configured``) instead of reporting an error, and do not ask the guard, so it can never count
    # the missing configuration as a gateway failure. A stand-in provider is always asked.
    if GatewayEmbeddingProvider is _RealGatewayEmbeddingProvider and not (
        os.environ.get(_ENDPOINT_ENV, "").strip() and os.environ.get(_API_KEY_ENV, "").strip()
    ):
        return [], STATUS_NOT_CONFIGURED

    try:
        guard = get_guard()
    except Exception:
        # An unusable deadline setting must not take the tool down: degrade to the lexical miss.
        return [], STATUS_SKIPPED_ERROR

    def _embed_query() -> Vector:
        provider = GatewayEmbeddingProvider()
        # Query time, not ingestion: one attempt and no longer than the guard's deadline. A stand-in
        # provider that only has ``embed`` simply skips this.
        set_limits = getattr(provider, "set_query_time_limits", None)
        if set_limits is not None:
            set_limits(max_attempts=QUERY_TIME_MAX_ATTEMPTS, timeout_seconds=guard.deadline_seconds)
        return provider.embed([query])[0]

    status, query_vector = guard.call(_embed_query)
    if status != STATUS_OK:
        return [], status
    if query_vector is None:
        return [], STATUS_SKIPPED_ERROR

    try:
        point_by_id = {point["point_id"]: point for point in points}
        ranked = query_vector_index_scored(vector_payload, query_vector, top_k=len(points))

        candidates: list[tuple[tuple[int, int, float], ExampleMatch]] = []
        for point_id, score in ranked:
            point = point_by_id[point_id]
            text = point["text"]
            if not is_verified_example_text(text):
                continue
            if score < _VECTOR_SIMILARITY_THRESHOLD:
                continue
            fqn = extract_fqn(text) or ""
            title = fqn[len(_EXAMPLE_FQN_PREFIX) :] if fqn.startswith(_EXAMPLE_FQN_PREFIX) else fqn
            # TC-584: a generic-titled chunk is held to a stricter floor than the general one above
            # (see ``_VECTOR_GENERIC_FLOOR``'s own comment for the real measurement behind this) -
            # demoted, never excluded by the general floor alone.
            is_generic = _is_generic_example_title(title)
            if is_generic and score < _VECTOR_GENERIC_FLOOR:
                continue
            confidence = (
                MATCH_CONFIDENCE_CONFIDENT if score >= _VECTOR_CONFIDENT_FLOOR else MATCH_CONFIDENCE_LOOSE
            )
            candidates.append(
                (
                    # TC-584: a specifically-titled chunk that clears its floor outranks EVERY
                    # generic-titled one that clears its own, whatever the raw cosine score of either
                    # - the fix for a generic chunk outranking a genuinely correct, lower-scored
                    # candidate (reproduced on note/python; see the module docstring). Within the same
                    # (runtime rank, generic-ness) group, the higher raw score still wins.
                    (_runtime_rank(text), 1 if is_generic else 0, -score),
                    ExampleMatch(
                        scope=scope,
                        generation_id=generation_id,
                        fqn=fqn,
                        snippet=_extract_example(text) or "",
                        coverage=score,
                        source="vector",
                        provenance=_provenance(text),
                        match_basis=MATCH_BASIS_EMBEDDING,
                        language=_PLATFORM_LANGUAGE.get(scope.platform, ""),
                        source_commit=_source_commit(text),
                        verification=_verification_note(text),
                        confidence=confidence,
                    ),
                )
            )
        # TC-565: failing examples after the others (a stable sort keeps the similarity order inside each
        # rank), and one example held by several chunks is answered once, by its highest-scoring chunk.
        # TC-584: within an unfailing rank, a specific title before a generic one (see above).
        candidates.sort(key=lambda item: item[0])
        matches: list[ExampleMatch] = []
        seen_fqns: set[str] = set()
        for _rank, match in candidates:
            if _same_example(seen_fqns, match.fqn):
                continue
            matches.append(match)
            if len(matches) >= top_k:
                break
        return matches, None
    except Exception:
        return [], None
