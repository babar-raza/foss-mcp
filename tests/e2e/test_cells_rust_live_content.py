"""G2/TC-102: cells/rust's real, live first publish, proven end to end through real
docker-compose services - not a test's in-memory store, not code-reading.

Mirrors ``tests/e2e/test_pdf_net_live_content.py`` (TC-064/069/080/089),
``tests/e2e/test_pdf_typescript_live_content.py`` (TC-098),
``tests/e2e/test_pdf_java_live_content.py`` (TC-099),
``tests/e2e/test_pdf_go_live_content.py`` (TC-100), and
``tests/e2e/test_slides_python_live_content.py`` (TC-101) exactly: bring up the new one-shot
``ingest-cells-rust`` service (which really publishes a generation into the real, named
``manifests-cells-rust`` volume via ``infra/build_chunks.py`` + ``infra/ingest.py`` - the latter's
``--library-platform rust`` dispatch, TC-091, driving a real ``git clone`` of the pinned reference
crate, a real ``cargo build`` of it, then a real per-candidate ``cargo build`` inside the ingestion
container, TC-097), then bring up ``serving-cells-rust`` (which mounts that SAME volume), poll the
real ``/readyz`` until ready, then run a real MCP-over-HTTP session and assert real content comes
back.

Every value below is this pilot's OWN real, distinctive data - never copied from pdf/net's,
pdf/typescript's, pdf/java's, pdf/go's, or slides/python's:

- ``REAL_SYMBOL``/``REAL_SOURCE_COMMIT`` come from the real, committed
  ``tests/fixtures/cells_rust/api_surface.json`` fixture. Its real ``source_commit`` is
  ``1a6004af47b1ef15385f9d36d381a8172428cc7e``. Its raw ``types`` list is alphabetically sorted;
  the 18th entry (index 17, well within ``build_chunks_from_api_surface``'s default
  ``max_types=20``) is the real ``AutoShapeType`` enum (``kind: "enum_item"``, ``class_import``
  identical to its bare ``name`` - this fixture's own raw entries carry no crate-qualified dotted
  path, unlike pdf/net's C#-style fixture), with 38 real members including ``Rectangle`` -
  confirmed by reading every one of the first 20 raw entries directly.
- Unlike pdf/go's/slides/python's own fixtures, this one DOES carry a real, member-bearing enum
  within its own ``max_types=20`` slice (two, in fact: ``AutoShapeType`` at index 17 and
  ``BorderLineStyle`` at index 19 - confirmed by inspecting every one of the first 20 raw entries'
  own ``enum_members`` directly), so this file keeps pdf/net's/pdf/java's own
  ``REAL_ENUM_FQN``/``REAL_ENUM_MEMBER`` ``get_symbol`` shape rather than pdf/typescript's/pdf/go's/
  slides/python's adaptation. ``AutoShapeType`` (the same real entry as ``REAL_SYMBOL`` above) is
  used for both: its real ``class_import`` is the FQN, and ``Rectangle`` is one of its 38 real,
  distinctive members.
- ``REAL_EXAMPLE_SYMBOL``/``REAL_TASK_QUERY``: this pilot's own real, committed furnished page
  (``tests/fixtures/furnished/cells_rust/pages/_index.md``) has 3 real candidates. The first,
  "Create, Save, and Reload a Workbook", is a COMPLETE, self-contained ``fn main() -> Result<(),
  Box<dyn Error>> { ... }`` file (its own ``use`` statements included) - unlike the other 2
  candidates ("Load XLSX Files with Repair Options", "Add Charts from Data Ranges"), which are bare
  statement fragments referencing undefined locals (``valid_path``, ``sheet``) with no ``fn main``
  of their own. Its real code calls ``Workbook::new``, ``get_worksheets_mut``, ``get_cells_mut``,
  and ``put_formula_with_cached_value`` - all real methods on real types
  (``Workbook``/``WorksheetsMut``/``CellsMut``/``CellMut``) confirmed directly in the fixture above
  - and a real, hands-on containerized run of ``ingest-cells-rust`` below (real ``cargo build``
  against the real pinned ``aspose-cells-foss/Aspose.Cells-FOSS-for-Rust`` commit
  ``1a6004af47b1ef15385f9d36d381a8172428cc7e``) confirms it genuinely compiles - reported
  "verified 1/3 candidate examples" - and, unlike pdf/go's/slides/python's own gaps, this one real,
  compile-verified example IS published: its own description text cites no bare, unqualified
  inline-code method name the citation-validation authority path
  (``foss_mcp.normalization.citation``) would reject - confirmed both by inspecting the real local
  manifest store directly and by the real MCP-over-HTTP tests below against the real running
  container. ``put_formula_with_cached_value`` is the real, distinctive method call this candidate's
  real code uses (also named directly in the furnished page's own overview prose: "formulas with
  cached values via ``put_formula_with_cached_value``").
- ``REAL_TASK_QUERY`` ("how do I create an xlsx workbook and save it") is the exact literal,
  API-naive task question CONFIRMED live, by hand, today, through both a real local generation and
  the real running cells-rust container, to make ``lookup`` correctly compose a real ``TaskAnswer``
  carrying the real, compile-verified ``put_formula_with_cached_value`` example above - the same
  developer-context bar pdf/net (TC-080/TC-089) was proven against.
- ``REAL_DOC_QUERY``/``REAL_DOC_CONTENT_TYPE``/``REAL_DOC_FRAGMENT`` (REQ-G2-047, TC-118): real
  doc content, observed live through this exact container by hand on 2026-09-29, now genuinely
  published and served. cells/rust's own real furnished-content page carries a real "Installation,
  Dependencies, and Quick Start" content block whose own "Required Package Dependencies" section
  lists a real, distinctive crate pin - `` `roxmltree 0.20` ``. Confirmed live, by hand, by
  querying every one of the 4 real content_types against this exact running container:
  content_type="getting_started" for "roxmltree" returns exactly one real "FQN: Doc: Installation,
  Dependencies, and Quick Start" chunk whose own text contains the literal "- `roxmltree 0.20`"
  (and no others) - never a guess at what a container might return. This pilot's own real "Scope
  and Limitations" content block's opening paragraph names "troubleshooting-relevant scope
  boundaries" verbatim, which DOES land that one specific chunk in "troubleshooting" too
  (confirmed live, matching pdf/java's/pdf/go's/slides/python's own documented pattern), but that
  chunk shares no lexical overlap with "roxmltree", so a content_type="troubleshooting" query for
  THIS exact query stays a real, honest Miss.
- ``REAL_DOC_TASK_QUERY`` (REQ-G2-047, TC-118): the real, API-naive task question CONFIRMED live,
  by hand, on 2026-09-29, to make lookup's own doc-fallback path (``_compose_from_docs``) surface
  the SAME real "getting_started"-classified ``roxmltree`` chunk above as ``doc_matches``, with
  ``example`` genuinely ``None`` (this exact query matches no real verified example - confirmed
  live, ``find_examples`` itself returns a bare Miss for it) - never ``()`` as every prior
  comprehensive live verification pass found for every pilot, for every query, before TC-109
  through TC-112 (and TC-113/TC-114/TC-115/TC-116/TC-117/this card) closed the gap.

network: true on this card, for exactly this reason - everything here talks to containers this
file itself builds, starts and tears down.
"""

from __future__ import annotations

import itertools
import json
import subprocess
import time
from collections.abc import Iterator, Mapping
from pathlib import Path

import httpx2 as httpx
import pytest

from .env_retry import run_with_environment_retry

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
PROJECT_NAME = "foss-mcp-e2e-tc102"
BASE_URL = "http://127.0.0.1:8086"
MCP_PATH = "/mcp"
DEFAULT_CALL_TIMEOUT_SECONDS = 15.0
READYZ_PATH = "/readyz"
# Matches pdf/net's own TC-069 budget: this pilot's ingestion container also does a real git
# clone, a real `cargo build` of the pinned reference crate (which pulls its own real
# dependency graph - confirmed today to be ~90 crates), then a real `cargo build` per real
# furnished-content candidate - budgeted the same as the other pilots.
INGEST_TIMEOUT_SECONDS = 1500
READYZ_TIMEOUT_SECONDS = 180
POLL_INTERVAL_SECONDS = 2

PROTOCOL_VERSION = "2025-06-18"

# TC-102's own real, committed cells_rust fixture (tests/fixtures/cells_rust/api_surface.json):
# its real ``source_commit`` is "1a6004af47b1ef15385f9d36d381a8172428cc7e", and its 18th type
# entry (index 17, well within build_chunks_from_api_surface's default max_types=20) is the real
# enum AutoShapeType. A real query response containing this exact string is genuine, falsifiable
# proof of real content, never a guess.
REAL_SYMBOL = "AutoShapeType"
REAL_SOURCE_COMMIT = "1a6004af47b1ef15385f9d36d381a8172428cc7e"

# REQ-G2-047 (TC-080 companion): unlike pdf/go's/slides/python's own fixtures, this one carries a
# real, member-bearing enum within max_types=20 (confirmed by inspecting every one of the first 20
# raw entries' own "enum_members"). AutoShapeType's own real FQN (its class_import, identical to
# the bare REAL_SYMBOL name above - this fixture's own raw entries carry no crate-qualified dotted
# path) and one of its 38 real, distinctive members are real, falsifiable values a stub or an
# empty index could never produce.
REAL_ENUM_FQN = "AutoShapeType"
REAL_ENUM_MEMBER = "Rectangle"

# REQ-G2-048 (TC-091/TC-097 pattern): a real, hands-on containerized run of ingest-cells-rust
# (below) reports "verified 1/3 candidate examples" for this pilot's real furnished page
# (tests/fixtures/furnished/cells_rust/pages/_index.md): "Create, Save, and Reload a Workbook" is
# the one real candidate that is already a complete, self-contained fn main() file, and it
# genuinely compiles against the real pinned commit via verify_rust_example (a real throwaway
# Cargo project depending on the real, built reference crate). Unlike pdf/go's/slides/python's own
# gaps, this real, compile-verified example survives the citation-validation authority path too
# (confirmed both by inspecting the real local manifest store and through the real running
# container below), so it is genuinely published. put_formula_with_cached_value is the real,
# distinctive method call this candidate's real code uses.
REAL_EXAMPLE_SYMBOL = "put_formula_with_cached_value"

# REQ-G2-050 (TC-080/TC-089/TC-098/TC-099/TC-100/TC-101 pattern): the exact literal, API-naive
# task question CONFIRMED live, by hand, today, through both a real local generation and the real
# running cells-rust container, to make `lookup` compose a real TaskAnswer carrying the real
# put_formula_with_cached_value example above. This exact string is required verbatim - the
# card's own negative control corrupts it, and that corruption must break this test's assertions.
REAL_TASK_QUERY = "how do I create an xlsx workbook and save it"

# REQ-G2-047 (TC-118): real doc content, observed live through this exact container by hand on
# 2026-09-29, now genuinely published and served. cells/rust's own real, committed furnished page
# (tests/fixtures/furnished/cells_rust/pages/_index.md) carries a real "Installation,
# Dependencies, and Quick Start" content block whose own "Required Package Dependencies" section
# lists 7 real, distinctive crate-version pins, including `roxmltree 0.20` - the only occurrence
# of the word "roxmltree" anywhere in the furnished page. build_chunks.py's own _build_doc_chunks
# prefixes EVERY chunk split from that same candidate block with the candidate's own title line
# ("FQN: Doc: Installation, Dependencies, and Quick Start\n..."), and that title text itself
# contains the literal substring "installation" - one of search_docs.classify_content_type's own
# getting_started hint words - so this "Required Package Dependencies" sub-chunk (its own body
# text carrying no getting_started/troubleshooting/faq hint word of its own) inherits
# getting_started from its title line rather than falling through to the developer_guide default.
# Confirmed live, by hand, by querying every one of the 4 real content_types against this exact
# running container: content_type="getting_started" for "roxmltree" returns exactly one real "FQN:
# Doc: Installation, Dependencies, and Quick Start" chunk whose own text contains the literal
# "- `roxmltree 0.20`" (and no others) - never a guess at what a container might return.
#
# This pilot's own real "Scope and Limitations" content block opens with a paragraph naming
# "troubleshooting-relevant scope boundaries" verbatim, which DOES land that one specific
# paragraph-chunk in content_type="troubleshooting" (confirmed live, matching pdf/java's/pdf/go's/
# slides/python's own documented pattern) - but that chunk's own text has zero lexical overlap
# with "roxmltree", so content_type="troubleshooting" for THIS query stays a real, honest Miss;
# this file only pins down what it actually observed for this exact query, not every other
# chunk's own classification.
REAL_DOC_QUERY = "roxmltree"
REAL_DOC_CONTENT_TYPE = "getting_started"
REAL_DOC_FRAGMENT = "roxmltree 0.20"

# REQ-G2-047 (TC-118): the real, API-naive task question CONFIRMED live, by hand, on 2026-09-29,
# to make lookup's own doc-fallback path (_compose_from_docs) surface the SAME real
# "getting_started"-classified roxmltree chunk above as doc_matches, with example genuinely None
# (this exact query matches no real verified example - confirmed live, find_examples itself
# returns a bare Miss for it, since the one real, compile-verified "Create, Save, and Reload a
# Workbook" example's own text shares no lexical overlap with "crate"/"depend"/"roxmltree") -
# never () as every prior comprehensive live verification pass found for every pilot, for every
# query, before TC-109 through TC-112 (and TC-113 through TC-117/this card) closed the gap.
# TC-381: restated. The shared relevance floor (0.6 over the query's meaningful terms, product-family
# word excluded) needs at least three meaningful terms for a natural question; the previous wording
# reduced to two and no longer reaches it. The question is still answered by the same real page chunk.
REAL_DOC_TASK_QUERY = "what installation dependencies include roxmltree"

VALID_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
    "MCP-Protocol-Version": PROTOCOL_VERSION,
}


def _compose(*args: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    """Retries on transient Docker daemon errors ("removal ... is already in
    progress", "network ... not found") seen when a preceding module's ``down``
    returns before the daemon has actually finished the async container/network
    teardown - common on a machine running several unrelated docker-compose stacks.
    """
    result: subprocess.CompletedProcess[str] | None = None
    for attempt in range(3):
        result = subprocess.run(
            ["docker", "compose", "-p", PROJECT_NAME, "-f", str(COMPOSE_FILE), *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        if result.returncode == 0 or "Error response from daemon" not in result.stderr:
            return result
        time.sleep(2 * (attempt + 1))
    return result


def _initialize_body(request_id: int = 0) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "initialize",
        "params": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "tc-102-e2e-client", "version": "0.0.1"},
        },
    }


def _sse_json(text: str) -> dict:
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[len("data:") :].strip())
    raise AssertionError(f"no SSE data line found in response: {text!r}")


def _wait_for_readyz() -> None:
    """Poll the real published ``/readyz`` route until it reports ready - a bounded retry,
    never an unbounded loop, and never a fixed sleep.
    """
    deadline = time.monotonic() + READYZ_TIMEOUT_SECONDS
    last_error = "never attempted"
    while time.monotonic() < deadline:
        try:
            response = httpx.get(f"{BASE_URL}{READYZ_PATH}", timeout=5)
            if response.status_code == 200:
                return
            last_error = f"HTTP {response.status_code}: {response.text[:300]}"
        except httpx.HTTPError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(POLL_INTERVAL_SECONDS)
    raise AssertionError(f"/readyz never returned 200 within {READYZ_TIMEOUT_SECONDS}s: {last_error}")


@pytest.fixture(scope="module")
def real_generation() -> Iterator[None]:
    """The real, live first publish: build and run the one-shot ``ingest-cells-rust`` service to
    completion, then bring up ``serving-cells-rust`` against the SAME named volume it just
    published into.

    ``docker compose down -v`` first, so this is idempotent against any stale volume state left
    by a prior run. A distinct ``PROJECT_NAME`` (``foss-mcp-e2e-tc102``) and only these two
    services are ever brought up, so this never collides with pdf/net's, pdf/typescript's,
    pdf/java's, pdf/go's, slides/python's, or any other pilot's own concurrent E2E run.
    """
    _compose("down", "-v", "--remove-orphans")
    try:
        attempts_made = 0

        def _ingest_once() -> subprocess.CompletedProcess[str]:
            # REQ-G2-048 (TC-196): a registry outage exits 75 and is retried. Each retry first
            # tears the stack down with its volume, so every attempt starts from empty state.
            nonlocal attempts_made
            if attempts_made:
                _compose("down", "-v", "--remove-orphans")
            attempts_made += 1
            return _compose(
                "up",
                "--build",
                "--exit-code-from",
                "ingest-cells-rust",
                "ingest-cells-rust",
                timeout=INGEST_TIMEOUT_SECONDS,
            )

        ingest = run_with_environment_retry(_ingest_once)
        assert ingest.returncode == 0, (ingest.stdout + ingest.stderr)[-4000:]

        up = _compose("up", "-d", "--build", "serving-cells-rust")
        assert up.returncode == 0, (up.stdout + up.stderr)[-4000:]
        _wait_for_readyz()
        yield
    finally:
        _compose("down", "-v", "--remove-orphans")


class _McpSession:
    """A real MCP-over-HTTP client session against the real running ``serving-cells-rust``
    container: initialize, capture the session id, acknowledge, then issue whatever the test
    needs.
    """

    def __init__(
        self,
        *,
        call_timeout: float = DEFAULT_CALL_TIMEOUT_SECONDS,
        tool_timeouts: Mapping[str, float] | None = None,
    ) -> None:
        self.call_timeout = call_timeout
        self.tool_timeouts: dict[str, float] = dict(tool_timeouts or {})
        # One id per request within this session, across tools: an answer to an earlier (for
        # example timed-out) call can never carry the id of the call that is waiting now.
        self._request_ids = itertools.count(1)
        response = httpx.post(
            f"{BASE_URL}{MCP_PATH}", json=_initialize_body(), headers=VALID_HEADERS, timeout=10
        )
        assert response.status_code == 200, response.text
        self.session_id = response.headers["mcp-session-id"]
        self.headers = dict(VALID_HEADERS, **{"mcp-session-id": self.session_id})
        httpx.post(
            f"{BASE_URL}{MCP_PATH}",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers=self.headers,
            timeout=10,
        )

    def next_request_id(self) -> int:
        return next(self._request_ids)

    def timeout_for(self, name: str, timeout: float | None = None) -> float:
        """The explicit timeout, else this tool's own, else the session's call timeout."""
        if timeout is not None:
            return timeout
        return self.tool_timeouts.get(name, self.call_timeout)

    def call_tool(
        self,
        name: str,
        arguments: dict,
        *,
        request_id: int | None = None,
        timeout: float | None = None,
    ) -> dict:
        sent = request_id if request_id is not None else self.next_request_id()
        response = httpx.post(
            f"{BASE_URL}{MCP_PATH}",
            json={
                "jsonrpc": "2.0",
                "id": sent,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            headers=self.headers,
            timeout=self.timeout_for(name, timeout),
        )
        assert response.status_code == 200, response.text
        body = _sse_json(response.text)
        got = body.get("id")
        if got != sent:
            raise AssertionError(
                f"JSON-RPC response id {got!r} does not answer request id {sent!r} "
                f"(tools/call {name}): a late or foreign answer is never taken for this call"
            )
        return body


@pytest.fixture()
def session(real_generation: None) -> _McpSession:
    return _McpSession()


# ---------------------------------------------------------------------
# The real, live proof.
# ---------------------------------------------------------------------


@pytest.mark.live
def test_readyz_is_ready_after_the_real_ingestion_publish(real_generation: None) -> None:
    """The one real (non-unit-test) exercise of ``/readyz`` for this pilot: 200, because a real
    active generation now exists for this deployment's own scope - never process reachability.
    """
    response = httpx.get(f"{BASE_URL}{READYZ_PATH}", timeout=5)
    assert response.status_code == 200
    body = response.json()
    assert body["ready"] is True
    assert body["reasons"] == []


def _expected_report_index_freshness_stale(session: _McpSession) -> tuple[bool, str]:
    """G3/TC-911: the stale/fresh verdict ``report_index_freshness`` OUGHT to reach, independently
    re-derived - never a hardcoded ``True``/``False`` literal.

    ``report_index_freshness``'s own ``build()`` (G3/TC-906 finding F26) forces ``stale`` whenever
    the real evidence shows a published release the index does not include. That evidence - the
    recent-releases sidecar this same running container ingested - is read again here through a
    SEPARATE tool, ``list_recent_changes``, which carries each release's own ``in_index``
    (``release_alignment.align_releases``/``release_in_index``) and ``drift``
    (``release_alignment.drift_from_record``) exactly as ``report_index_freshness`` computes them
    from the identical sidecar data - so this checks the tool against independently-applied real
    logic through a different real tool call, never against itself.

    A release the index does not include (``in_index is False``) or whose recorded git ancestry
    shows the published package ahead of the index (``drift == "package_ahead_of_index"``) means
    the index is stale; with neither, it is fresh. When the releases themselves could not be
    fetched (``isError``), there is no release evidence to show drift either way, so this reads as
    fresh - the same answer ``report_index_freshness`` gives with no releases at all.
    """
    body = session.call_tool("list_recent_changes", {"limit": 50})
    if body["result"]["isError"]:
        return False, "list_recent_changes could not fetch release evidence; no drift to report"
    changes = body["result"]["structuredContent"]["result"]
    ahead_of_index = [c["tag_name"] for c in changes if c["in_index"] is False]
    package_ahead = [c["tag_name"] for c in changes if c["drift"] == "package_ahead_of_index"]
    if ahead_of_index or package_ahead:
        return True, (
            f"release(s) not in the index: {ahead_of_index}; "
            f"release(s) ahead of the indexed commit: {package_ahead}"
        )
    return False, "no committed release is ahead of the indexed commit(s)"


@pytest.mark.live
def test_report_index_freshness_reports_the_real_fresh_generation(session: _McpSession) -> None:
    """``stale``, compared against the SAME verdict independently re-derived from
    ``list_recent_changes``'s own ``release_alignment``-based evidence for this real running
    container - never a hardcoded ``True``/``False`` literal, so this keeps proving the real
    evidence whichever way it points (G3/TC-911; a committed release can land ahead of what this
    pilot has indexed, same as it did for real on 2026-12-22 - see docs/DECISION_LOG.md, "push
    blocked: 4 live-content tests are stale, not the push's commits, not the known credential
    flake").
    """
    body = session.call_tool("report_index_freshness", {"current_source_commit": REAL_SOURCE_COMMIT})
    result = body["result"]["structuredContent"]["result"]
    assert result["indexed_generation_id"] is not None
    assert result["indexed_generation_id"].startswith("cells::rust::self_extracted::")
    expected_stale, why = _expected_report_index_freshness_stale(session)
    assert result["stale"] is expected_stale, f"{result['reason']!r}; independently derived: {why}"
    if expected_stale:
        assert result["drift_message"], result["reason"]


@pytest.mark.live
def test_search_symbols_returns_real_content_from_the_real_fixture(session: _McpSession) -> None:
    """``search_symbols`` for a real type name from this pilot's real fixture returns real,
    non-empty content - never the "no published generation for this scope" Miss every content
    tool call gave before this card wired ingestion into anything that runs.
    """
    body = session.call_tool("search_symbols", {"query": REAL_SYMBOL})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, list) and result, f"expected real matches, got a Miss: {result}"
    assert any(REAL_SYMBOL in match["text"] for match in result), result


@pytest.mark.live
def test_lookup_returns_real_content_from_the_real_fixture(session: _McpSession) -> None:
    """``lookup`` (the forgiving entry point) for the same real symbol, through the same real
    running container - a second, independent tool proving the same real generation is served.
    """
    body = session.call_tool("lookup", {"query": REAL_SYMBOL})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, list) and result, f"expected real matches, got a Miss: {result}"
    assert any(REAL_SYMBOL in match["text"] for match in result), result


@pytest.mark.live
def test_find_examples_returns_the_real_compile_verified_workbook_example(
    session: _McpSession,
) -> None:
    """REQ-G2-048 (TC-091/TC-097): the concrete answer to the operator's own worked question ("how
    do I create an xlsx workbook and save it"), proven through the FULL containerized production
    path - not only at the host/test level but through a real ``docker compose up --build`` of
    ``ingest-cells-rust`` (real git clone + real ``cargo build`` of the reference crate, then a
    real ``cargo build`` per candidate INSIDE the container) feeding the same real
    ``serving-cells-rust`` container every other test in this file already queries.
    """
    body = session.call_tool("find_examples", {"query": "create and save a workbook"})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, list) and result, f"expected real ExampleMatch(es), got a Miss: {result}"
    assert any(REAL_EXAMPLE_SYMBOL in match["snippet"] for match in result), result


@pytest.mark.live
def test_lookup_composes_the_real_task_answer_for_the_workbook_question(
    session: _McpSession,
) -> None:
    """REQ-G2-050 (TC-080/TC-089/TC-098/TC-099/TC-100/TC-101 pattern): the developer-context
    vision's own concrete target, now a PERMANENT, automated test for cells/rust too.

    The real ``lookup`` tool (never ``find_examples`` directly - a caller with no prior API
    knowledge asking a real, API-naive task question) with the EXACT literal query CONFIRMED live,
    by hand, today: through the real running cells-rust container, this reads as a task question
    (``_looks_like_a_task_question``), so ``lookup`` composes a real ``TaskAnswer`` - ``doc_matches``
    (empty here, since no getting_started/developer_guide/troubleshooting/faq content has ever been
    published for this pilot) plus the same real, compile-verified
    ``put_formula_with_cached_value`` example ``find_examples`` itself proves above, carrying the
    real source commit ``infra/build_chunks.py`` appends to every real chunk's text.
    """
    body = session.call_tool("lookup", {"query": REAL_TASK_QUERY})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, dict), f"expected a composed TaskAnswer, got: {result}"
    assert "doc_matches" in result and "example" in result, result
    assert result["example"] is not None, f"expected a real, verified example, got none: {result}"
    snippet = result["example"]["snippet"]
    assert REAL_EXAMPLE_SYMBOL in snippet, snippet
    assert not any(line.startswith(("Kind:", "Source-Commit:", "FQN:")) for line in snippet.splitlines()), (
        snippet
    )
    assert snippet == snippet.strip(), snippet
    assert result["example"]["fqn"].startswith("Example: "), result["example"]


@pytest.mark.live
def test_get_symbol_returns_the_real_enum_members_for_autoshapetype(session: _McpSession) -> None:
    """REQ-G2-047's own live proof, now a permanent artifact for cells/rust too: the real running
    cells-rust container's ``get_symbol`` for the real ``AutoShapeType`` enum (this fixture's own
    18th raw entry, well within ``build_chunks_from_api_surface``'s default ``max_types=20``)
    returns its real 38 enum members - not a stub, not an empty index.
    """
    body = session.call_tool("get_symbol", {"fqn": REAL_ENUM_FQN})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, dict) and "members" in result, f"expected a real SymbolSignature: {result}"
    members = result["members"]
    assert isinstance(members, list) and members, f"expected real enum members, got none: {result}"
    assert any(member.startswith(REAL_ENUM_MEMBER) for member in members), members


# ---------------------------------------------------------------------
# REQ-G2-047 (TC-118): cells/rust's own real documentation content (TC-112's real
# _build_doc_chunks, reachable via TC-109's search_docs routing fix, no longer confused for a
# real symbol by search_symbols since TC-120) genuinely served through the FULL containerized
# production path - not merely replayed offline by TC-112's own unit-level check. Sourced from
# this pilot's own real furnished page.
# ---------------------------------------------------------------------


@pytest.mark.live
def test_search_docs_returns_real_furnished_content_for_cells_rust(session: _McpSession) -> None:
    """``search_docs`` with an explicit ``content_type`` for a real, distinctive query returns
    real, non-empty documentation content from cells/rust's own real furnished page - never the
    "no published generation for this scope"/empty-index Miss every content tool call gave before
    TC-112 wired real doc chunks into ingestion.

    ``getting_started`` is confirmed live, by hand, against the real running container: this
    pilot's own real "Required Package Dependencies" chunk (under the "Installation, Dependencies,
    and Quick Start" content block) lists a real, distinctive crate pin - `` `roxmltree 0.20` `` -
    and inherits ``getting_started`` from its own candidate title line ("Installation,
    Dependencies, and Quick Start"), which ``_build_doc_chunks`` prepends to every chunk split
    from that block.
    """
    body = session.call_tool("search_docs", {"query": REAL_DOC_QUERY, "content_type": REAL_DOC_CONTENT_TYPE})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, list) and result, f"expected real doc matches, got a Miss: {result}"
    assert all(match["content_type"] == REAL_DOC_CONTENT_TYPE for match in result), result
    assert any(REAL_DOC_FRAGMENT in match["text"] for match in result), result
    assert any(match["text"].startswith("FQN: Doc: ") for match in result), result


@pytest.mark.live
def test_search_docs_troubleshooting_is_an_honest_miss_for_the_dependency_query(
    session: _McpSession,
) -> None:
    """``troubleshooting`` correctly stays an honest ``Miss`` for this same query - confirmed
    live, by hand, against the real running container: the real ``roxmltree`` crate pin chunk
    genuinely classifies as ``getting_started`` (asserted above), never as ``troubleshooting`` too,
    so a caller who explicitly asks for ``troubleshooting`` content for this query gets a real,
    honest absence rather than the same content silently duplicated across categories. (This
    pilot's own "Scope and Limitations" block DOES publish a separate, real troubleshooting chunk
    of its own - confirmed live - but that chunk shares no lexical overlap with "roxmltree", so
    this query specifically still misses it.)
    """
    body = session.call_tool("search_docs", {"query": REAL_DOC_QUERY, "content_type": "troubleshooting"})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, dict) and "reason" in result, f"expected an honest Miss, got: {result}"


@pytest.mark.live
def test_lookup_returns_real_doc_matches_for_an_api_naive_query(session: _McpSession) -> None:
    """The concrete, final proof the whole pipeline (TC-109 through TC-112, TC-113 through
    TC-117, plus this card) closes the real gap end to end for cells/rust too, through a real MCP
    client's own eyes: ``lookup``'s doc-fallback path (``_compose_from_docs``) now genuinely
    composes a ``TaskAnswer`` whose ``doc_matches`` is non-empty for a real, API-naive query -
    previously ``()`` for every pilot, for every query, confirmed by this project's own earlier
    comprehensive live verification pass (see ``lookup.py``'s own module docstring, REQ-G2-049).

    This real query matches no real verified example (confirmed live: ``example`` is ``None``),
    so this is also a real, live instance of a ``TaskAnswer`` composed from a doc match alone,
    never fabricated.
    """
    body = session.call_tool("lookup", {"query": REAL_DOC_TASK_QUERY})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, dict), f"expected a composed TaskAnswer, got: {result}"
    assert "doc_matches" in result and "example" in result, result
    doc_matches = result["doc_matches"]
    assert isinstance(doc_matches, list) and doc_matches, f"expected real doc_matches, got none: {result}"
    assert any(REAL_DOC_FRAGMENT in match["text"] for match in doc_matches), doc_matches
    assert result["example"] is None, f"expected no verified example for this query, got: {result['example']}"
