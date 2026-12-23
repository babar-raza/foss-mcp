"""G2/TC-099: pdf/java's real, live first publish, proven end to end through real
docker-compose services - not a test's in-memory store, not code-reading.

Mirrors ``tests/e2e/test_pdf_net_live_content.py`` (TC-064/069/080/089) and
``tests/e2e/test_pdf_typescript_live_content.py`` (TC-098) exactly: bring up the new one-shot
``ingest-pdf-java`` service (which really publishes a generation into the real, named
``manifests-pdf-java`` volume via ``infra/build_chunks.py`` + ``infra/ingest.py`` - the latter's
``--library-platform java`` dispatch, TC-091, driving a real ``mvn package`` build of the pinned
reference library and a real ``javac`` compile of every candidate example inside the ingestion
container), then bring up ``serving-pdf-java`` (which mounts that SAME volume), poll the real
``/readyz`` until ready, then run a real MCP-over-HTTP session and assert real content comes
back.

Every value below is this pilot's OWN real, distinctive data - never copied from pdf/net's or
pdf/typescript's:

- ``REAL_SYMBOL``/``REAL_SOURCE_COMMIT`` come from the real, committed
  ``tests/fixtures/pdf_java/api_surface.json`` fixture. TC-256 regenerated this fixture with
  ``run_extraction.reduce_fixture()``'s centrality-ranked selection (TC-252) at the project's
  real default cap of 300 (the live repository has grown to 1239 public types since this
  fixture's original TC-044 snapshot of 1158). Its real ``source_commit`` is now
  ``736cedaa2922e4952f429364bdb9a4bbb1d97863``. The real enum ``ArtifactSubtype`` (``kind:
  "enum_declaration"``) is still present - at index 248 of the 300 kept types - but it is a
  nested enum, so its real ``class_import`` is ``org.aspose.pdf.Artifact.ArtifactSubtype``, not
  the flat ``org.aspose.pdf.ArtifactSubtype`` this file used before TC-256: confirmed directly
  against the regenerated fixture's own entry, and independently by the real ``suggestions``
  list ``get_symbol`` returned for the old fqn during TC-256's own live run. Every one of this
  pilot's ``ingest-*`` compose services passes ``--max-types 300`` to
  ``build_chunks_from_api_surface``, i.e. every one of the 300 kept types is indexed - not a
  ``max_types=20`` subset, which was true only of an older, now-superseded default.
- ``REAL_ENUM_FQN``/``REAL_ENUM_MEMBER``: the same ``ArtifactSubtype`` entry's real
  ``class_import`` (``org.aspose.pdf.Artifact.ArtifactSubtype``) and one of its 5 real
  ``enum_members`` (``Header``, ``Footer``, ``Watermark``, ``Background``, ``None``) - real,
  distinctive values a stub or an empty index could never produce, re-verified directly against
  TC-256's regenerated fixture (the member set itself is unchanged - only the fqn needed under
  which to find it changed). This file keeps pdf/net's own enum-``get_symbol`` shape rather than
  adapting it to a constant.
- ``REAL_EXAMPLE_SYMBOL``/``REAL_TASK_QUERY`` come from the real, committed
  ``tests/fixtures/furnished/pdf_java/pages/_index.md`` furnished content. A real, hands-on
  ``docker compose up --build`` run of ``ingest-pdf-java`` today reported "verified 1/3
  candidate examples" - of the 3 real candidates in this pilot's real furnished page (Widget
  Annotation, Radio Buttons, Page Dimensions), only "Inspect Document Page Dimensions" actually
  compiles with ``javac`` against the pinned Aspose.PDF-FOSS-for-Java commit (the other two
  reference real methods - e.g. ``RadioButtonField.addOption`` - that this pinned commit's real
  jar does not actually expose with that signature; a real compiler rejection, not a bug in this
  card). Confirmed by hand today, through the real container, by querying the real running
  ``serving-pdf-java`` for each candidate's own topic and inspecting the one real
  ``ExampleMatch`` that ever comes back. ``getMediaBox`` is the real, distinctive method call
  this candidate's real code uses. The literal task query below was CONFIRMED, by that same real
  run, to make ``lookup`` compose a real ``TaskAnswer`` carrying exactly this example.

network: true on this card, for exactly this reason - everything here talks to containers this
file itself builds, starts and tears down.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2 as httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
PROJECT_NAME = "foss-mcp-e2e-tc099"
BASE_URL = "http://127.0.0.1:8083"
MCP_PATH = "/mcp"
READYZ_PATH = "/readyz"
# Matches pdf/net's own TC-069 budget: this pilot's ingestion container also does a real git
# clone plus a real `mvn package` build of the reference library, then a real `javac` compile
# per real furnished-content candidate - genuinely slower than a type-only publish.
INGEST_TIMEOUT_SECONDS = 1500
READYZ_TIMEOUT_SECONDS = 180
POLL_INTERVAL_SECONDS = 2

PROTOCOL_VERSION = "2025-06-18"

# TC-256's regenerated pdf/java fixture (tests/fixtures/pdf_java/api_surface.json): its real
# source_commit is "736cedaa2922e4952f429364bdb9a4bbb1d97863" (the live
# aspose-pdf-foss/Aspose.PDF-FOSS-for-Java repository has grown to 1239 public types; this
# fixture keeps the real default cap of 300, selected by centrality, not alphabetically). The
# real enum ArtifactSubtype (class_import "org.aspose.pdf.Artifact.ArtifactSubtype", a nested
# type) is still among the kept 300, at index 248. A real query response containing this exact
# string is genuine, falsifiable proof of real content, never a guess.
REAL_SYMBOL = "ArtifactSubtype"
REAL_SOURCE_COMMIT = "736cedaa2922e4952f429364bdb9a4bbb1d97863"

# REQ-G2-047 (pdf/net's TC-080 pattern): the real enum FQN (``class_import``, not the bare
# ``name``) this pilot's own real, TC-256-regenerated fixture carries for its nested
# ArtifactSubtype enum, and one of its 5 real enum_members - real, distinctive values a stub or
# an empty index could never produce. Re-verified directly against the regenerated fixture's own
# entry (index 248): ArtifactSubtype is nested inside Artifact, so its real fqn is
# "org.aspose.pdf.Artifact.ArtifactSubtype", not the flat "org.aspose.pdf.ArtifactSubtype" this
# file used before TC-256 - confirmed both from the fixture's own class_import field and from the
# real ``suggestions`` list get_symbol returned for the old, now-wrong fqn.
REAL_ENUM_FQN = "org.aspose.pdf.Artifact.ArtifactSubtype"
REAL_ENUM_MEMBER = "Watermark"

# REQ-G2-048 (TC-091/TC-097 pattern): the real, compile-verified example this card's real
# containerized ingestion run produces - of the 3 real candidates in
# tests/fixtures/furnished/pdf_java's real furnished page, only "Inspect Document Page
# Dimensions" really compiles against the real pinned Aspose.PDF-FOSS-for-Java commit (confirmed
# today by a real, hands-on `docker compose up --build` run of `ingest-pdf-java`: "verified 1/3
# candidate examples", then confirmed again by querying the real running `serving-pdf-java`
# container). ``getMediaBox`` is the real, distinctive method call this candidate's real code
# uses - never a guess at what a container might return.
REAL_EXAMPLE_SYMBOL = "getMediaBox"

# REQ-G2-050 (TC-080/TC-089/TC-098 pattern): the exact literal, API-naive task question
# CONFIRMED live, by hand, today, through the real running pdf/java container, to make
# ``lookup`` compose a real ``TaskAnswer`` carrying the real example above. This exact string is
# required verbatim - the card's own negative control corrupts it, and that corruption must
# break this test's assertions.
REAL_TASK_QUERY = "how do I get the page dimensions of a PDF"

# REQ-G2-047 (TC-115): real doc content, observed live through this exact container by hand on
# 2026-09-29, now genuinely published and served. pdf/java's own furnished-content page
# (regenerated from repository-presenter's real sealed candidate via TC-119, same as pdf/net's)
# carries a real "Scope and Limitations" content block - just like pdf/net's own equivalent
# block. Unlike pdf/net's, this pilot's block opens with a sentence whose own text happens to
# trip ``classify_content_type``'s "troubleshoot" hint word (from "...troubleshooting-relevant
# scope boundaries..."), so THIS chunk genuinely buckets "troubleshooting" - not
# "developer_guide". This directly contradicts an assumption every prior pilot's own
# experience (and this card's own dispatch notes) suggested: that "troubleshooting" would stay
# a permanent, correct Miss for every pilot, since no committed furnished content anywhere
# else touches that category. Confirmed live, by hand, by querying every one of the 4 real
# content_types against this exact running container: content_type="troubleshooting" for
# "known issues" is the ONLY content_type/query combination that returns exactly this single
# real chunk - never a guess at what a container might return.
REAL_DOC_QUERY = "known issues"
REAL_DOC_CONTENT_TYPE = "troubleshooting"
REAL_DOC_FRAGMENT = "troubleshooting-relevant scope boundaries"

# REQ-G2-047 (TC-115, restated by TC-248): the real, API-naive task question that makes
# lookup's own doc-fallback path (_compose_from_docs) surface the SAME real
# "troubleshooting"-classified chunk above as doc_matches.
#
# TC-115's original query here was "what functionality is unsupported" - confirmed live, by
# hand, on 2026-09-29, to have zero lexical overlap with any real getting_started/
# developer_guide chunk published at the time. TC-238 (2026-10-08) raised pdf/java's live
# symbol-index cap (build_chunks_from_api_surface's max_types) from 20 to 300, making ALL 150
# real types in this fixture reachable for the first time - including the real
# org.aspose.pdf.GenericAction type ("Represents a PDF action of an unknown or unsupported
# type"), which classify_content_type buckets "developer_guide" (its own default) and which
# genuinely contains the word "unsupported". That is a GENUINE IMPROVEMENT (more real content
# is now findable, exactly what TC-238 set out to fix) - but it means the OLD query now stops
# at "developer_guide" before ever reaching "troubleshooting", breaking this test's own
# long-standing assumption. TC-248 replaced the query below with one proven, by a deterministic
# OFFLINE replica of this exact decision process against these same real, committed fixtures
# (tests/indexing/test_lookup_doc_fallback_query_safety.py's OFFLINE_SAFE_QUERY and its own
# tests), to share BM25 tokens with exactly one chunk in the whole generation: the real
# troubleshooting-classified "Scope and Limitations" paragraph carrying REAL_DOC_FRAGMENT
# below - never with any getting_started/developer_guide chunk (type or doc), and never with
# any real symbol FQN or candidate example either.
#
# This was verified OFFLINE, not live: OWNER-10 (ops/owner_items.yaml) records that this
# environment denies the docker compose lifecycle actions a live confirmation would need. The
# classification (classify_content_type) and ranking (query_lexical_index) functions this
# query's safety depends on are pure functions over already-committed chunk text - real
# container plumbing and a real javac compile are the only things live adds, and neither
# changes what those functions return over the same text - so this offline evidence is sound,
# but it is NOT a live confirmation, and this comment makes no claim that it is.
REAL_DOC_TASK_QUERY = "what documentation issues were reviewed"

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
            "clientInfo": {"name": "tc-099-e2e-client", "version": "0.0.1"},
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
    """The real, live first publish: build and run the one-shot ``ingest-pdf-java`` service to
    completion, then bring up ``serving-pdf-java`` against the SAME named volume it just
    published into.

    ``docker compose down -v`` first, so this is idempotent against any stale volume state left
    by a prior run. A distinct ``PROJECT_NAME`` (``foss-mcp-e2e-tc099``) and only these two
    services are ever brought up, so this never collides with pdf/net's, pdf/typescript's, or
    any other pilot's own concurrent E2E run.
    """
    _compose("down", "-v", "--remove-orphans")
    try:
        ingest = _compose(
            "up",
            "--build",
            "--exit-code-from",
            "ingest-pdf-java",
            "ingest-pdf-java",
            timeout=INGEST_TIMEOUT_SECONDS,
        )
        assert ingest.returncode == 0, (ingest.stdout + ingest.stderr)[-4000:]

        up = _compose("up", "-d", "--build", "serving-pdf-java")
        assert up.returncode == 0, (up.stdout + up.stderr)[-4000:]
        _wait_for_readyz()
        yield
    finally:
        _compose("down", "-v", "--remove-orphans")


class _McpSession:
    """A real MCP-over-HTTP client session against the real running ``serving-pdf-java``
    container: initialize, capture the session id, acknowledge, then issue whatever the test
    needs.
    """

    def __init__(self) -> None:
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

    def call_tool(self, name: str, arguments: dict, *, request_id: int = 1) -> dict:
        response = httpx.post(
            f"{BASE_URL}{MCP_PATH}",
            json={
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
            headers=self.headers,
            timeout=15,
        )
        assert response.status_code == 200, response.text
        return _sse_json(response.text)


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
    assert result["indexed_generation_id"].startswith("pdf::java::self_extracted::")
    expected_stale, why = _expected_report_index_freshness_stale(session)
    assert result["stale"] is expected_stale, f"{result['reason']!r}; independently derived: {why}"
    if expected_stale:
        assert result["drift_message"], result["reason"]


@pytest.mark.live
def test_search_symbols_returns_real_content_from_the_real_fixture(session: _McpSession) -> None:
    """``search_symbols`` for a real enum name from this pilot's real fixture returns real,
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
def test_find_examples_returns_the_real_compile_verified_example(
    session: _McpSession,
) -> None:
    """REQ-G2-048 (TC-091/TC-097 pattern): the concrete answer to a real operator's own worked
    question, proven through the FULL containerized production path - not only at the
    host/test level, but through a real ``docker compose up --build`` of ``ingest-pdf-java``
    (real git clone + a real ``mvn package`` build + a real ``javac`` compile INSIDE the
    container) feeding the same real ``serving-pdf-java`` container every other test in this
    file already queries.

    A task-oriented query ('page dimensions') takes ``find_examples``'s semantic/lexical
    fallback path (this real fixture chunk is deliberately labeled with an
    ``FQN: Example: <title>`` pseudo-FQN, not a real symbol FQN, so no exact-match path would
    fire here) - ranking every real ``Example:``-bearing chunk against the query text and
    returning the one real, compile-verified match.
    """
    body = session.call_tool("find_examples", {"query": "page dimensions"})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, list) and result, f"expected real ExampleMatch(es), got a Miss: {result}"
    assert any(REAL_EXAMPLE_SYMBOL in match["snippet"] for match in result), result


@pytest.mark.live
def test_lookup_composes_the_real_task_answer(
    session: _McpSession,
) -> None:
    """REQ-G2-050 (TC-080/TC-089/TC-098 pattern): the developer-context vision's own concrete
    target, now proven for pdf/java too - not only the supervisor's repeated manual, ephemeral
    hand-verification.

    The real ``lookup`` tool (never ``find_examples`` directly - a caller with no prior API
    knowledge asking a real, API-naive task question) with the EXACT literal query CONFIRMED
    live, by hand, today: through the real running pdf/java container, this reads as a task
    question (``_looks_like_a_task_question``), so ``lookup`` composes a real ``TaskAnswer`` -
    ``doc_matches`` (empty here, since no getting_started/developer_guide/troubleshooting/faq
    content has ever been published for this pilot) plus the same real, compile-verified example
    ``find_examples`` itself proves above, carrying the real source commit
    ``infra/build_chunks.py`` appends to every real chunk's text.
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
def test_get_symbol_returns_the_real_enum_members_for_artifact_subtype(session: _McpSession) -> None:
    """REQ-G2-047's own live proof, now proven for pdf/java too: the real running pdf/java
    container's ``get_symbol`` for the real, nested ``org.aspose.pdf.Artifact.ArtifactSubtype``
    enum (this real, TC-256-regenerated fixture's index-248 entry among its 300 kept types, all
    of which ``build_chunks_from_api_surface`` indexes - every ``ingest-pdf-java``-style compose
    service passes ``--max-types 300``) returns its real 5 enum members - not a stub, not an
    empty index.
    """
    body = session.call_tool("get_symbol", {"fqn": REAL_ENUM_FQN})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, dict) and "members" in result, f"expected a real SymbolSignature: {result}"
    members = result["members"]
    assert isinstance(members, list) and members, f"expected real enum members, got none: {result}"
    assert any(member.startswith(REAL_ENUM_MEMBER) for member in members), members


# ---------------------------------------------------------------------
# REQ-G2-047 (TC-115): pdf/java's own real documentation content (TC-112's real
# _build_doc_chunks, reachable via TC-109's search_docs routing fix, no longer confused for a
# real symbol by search_symbols since TC-120) genuinely served through the FULL containerized
# production path - not merely replayed offline by TC-112's own unit-level check. Sourced from
# this pilot's own real furnished page, regenerated from repository-presenter's real sealed
# candidate via TC-119 (faq.enable is real-confirmed False both before and after that
# regeneration, so only the overview/content sections ever produce a doc candidate here).
# ---------------------------------------------------------------------


@pytest.mark.live
def test_search_docs_returns_real_furnished_content_for_pdf_java(session: _McpSession) -> None:
    """``search_docs`` with an explicit ``content_type`` for a real, distinctive query returns
    real, non-empty documentation content from pdf/java's own real, regenerated furnished page
    (TC-119) - never the "no published generation for this scope"/empty-index Miss every content
    tool call gave before TC-112 wired real doc chunks into ingestion.

    ``troubleshooting`` is deliberately used here, not ``developer_guide``: unlike every other
    pilot proven so far (pdf/net, pdf/typescript), this pilot's real "Scope and Limitations"
    content block opens with a sentence whose own text trips ``classify_content_type``'s
    "troubleshoot" hint word (confirmed live, by hand, against the real running container -
    every one of the 4 real content_types was queried, not assumed), so this real chunk
    genuinely buckets "troubleshooting" instead of the classifier's own "developer_guide"
    default every other real doc chunk in this fixture lands in.
    """
    body = session.call_tool("search_docs", {"query": REAL_DOC_QUERY, "content_type": REAL_DOC_CONTENT_TYPE})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, list) and result, f"expected real doc matches, got a Miss: {result}"
    assert all(match["content_type"] == REAL_DOC_CONTENT_TYPE for match in result), result
    assert any(REAL_DOC_FRAGMENT in match["text"] for match in result), result
    assert any(match["text"].startswith("FQN: Doc: ") for match in result), result


@pytest.mark.live
def test_lookup_returns_real_doc_matches_for_an_api_naive_query(session: _McpSession) -> None:
    """The concrete, final proof the whole pipeline (TC-109 through TC-112, TC-113, TC-114,
    plus this card) closes the real gap end to end for pdf/java too, through a real MCP client's
    own eyes: ``lookup``'s doc-fallback path (``_compose_from_docs``) now genuinely composes a
    ``TaskAnswer`` whose ``doc_matches`` is non-empty for a real, API-naive query - previously
    ``()`` for every pilot, for every query, confirmed by this project's own earlier
    comprehensive live verification pass (see ``lookup.py``'s own module docstring, REQ-G2-049).

    REAL_DOC_TASK_QUERY was restated by TC-248 (see its own comment above for why the original
    TC-115 query went stale once TC-238 made pdf/java's real GenericAction type reachable).
    This replacement query's safety - zero lexical overlap with any real getting_started or
    developer_guide chunk (type or doc) in this fixture, so ``_compose_from_docs``'s own
    ``CONTENT_TYPES``-ordered fallback genuinely reaches "troubleshooting" and surfaces the
    same real chunk the test above proves - was confirmed OFFLINE, via a deterministic replica
    of this exact decision process over these same real, committed fixtures
    (tests/indexing/test_lookup_doc_fallback_query_safety.py), NOT via a live run of this file
    (OWNER-10: this environment denies the docker compose lifecycle actions a live run needs).
    When live verification becomes available again, this assertion is the one that would
    confirm the offline evidence transfers to the real running container.
    """
    body = session.call_tool("lookup", {"query": REAL_DOC_TASK_QUERY})
    result = body["result"]["structuredContent"]["result"]
    assert isinstance(result, dict), f"expected a composed TaskAnswer, got: {result}"
    assert "doc_matches" in result and "example" in result, result
    doc_matches = result["doc_matches"]
    assert isinstance(doc_matches, list) and doc_matches, f"expected real doc_matches, got none: {result}"
    assert any(REAL_DOC_FRAGMENT in match["text"] for match in doc_matches), doc_matches
