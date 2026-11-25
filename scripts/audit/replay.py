#!/usr/bin/env python3
"""Replay the reported audit problems against the committed data, an image or a deployed URL (G3/TC-871).

Usage:
    python scripts/audit/replay.py                                   # in-process over infra/demo-manifests
    python scripts/audit/replay.py --image NAME:TAG                  # one container per pilot of that image
    python scripts/audit/replay.py --base-url "https://host/{family}-{platform}/mcp"     # a deployment
    options: --only FAMILY/PLATFORM (repeatable)  --probes DIR  --manifests DIR (in-process only)
             --report-dir DIR  --ready-timeout S (image only)  --call-timeout S (image and URL)

Every ``tests/audit/probes/*.yaml`` file (names starting with ``_`` are not probe files) is a YAML list of
probes written by the ledger closure cards. A probe names one MCP tool call for one pilot and what the served
answer must look like for the disposition of its ``docs/ROUND2_REVIEW.md`` row to stay true:

    - id, row, pilot, disposition, evidence
      probe:  {tool, args}                 or {manual: true, reason}   (a manual probe has no ``expect``)
      expect: any of found, match_quality, result_contains, result_not_contains, min_results, max_results

In-process the call goes through the real server (``infra/serve_stdio.build_stdio_server``) and an in-memory MCP
client, with the embedding-gateway variables unset, exactly as the closure cards observed the answers. The image
mode starts one container per pilot with the helpers of ``scripts/release/image_workflow_gate.py`` (same budget,
read-only, loopback only, always removed) and the URL mode calls a running deployment; both talk to it with the
live MCP client of ``scripts/poc/pilot_workflow_proof.py``. No gateway variable is passed to a container.

How an answer is judged:

* the *result* is ``structuredContent.result`` (for a tool error: the whole error object), and the two
  ``result_*`` lists are substrings of that value serialised with ``json.dumps(..., ensure_ascii=False)``;
* ``found``: false for an empty list, for ``found: false`` and for a miss that states a ``reason`` instead of
  content; ``match_quality``: the answer's own label, or the first item's, ``none`` for a miss;
  ``min_results`` / ``max_results``: the length of a result list, 0 for a miss;
* a tool error is a MATCH only for an ``invalid_argument`` answer whose probe states nothing but expected and
  forbidden substrings, at least one of them expected; every other tool error is ERROR;
* an unknown tool, a failed call, an answer for another pilot's scope and an unreachable pilot are ERROR.

Output: one line per probe (``id pilot tool MATCH|MISMATCH|ERROR|MANUAL``), a summary, and ``replay.json`` and
``replay.md`` in --report-dir (default: a temporary directory). ``results_sha256`` hashes the sorted verdicts and
the failed checks of the mismatches: no time, port, URL, mode or generation id, so two runs with the same verdicts
have the same hash. Exit 0 when no probe whose disposition is not OPEN mismatched or errored and every selected
pilot was reachable; 1 otherwise; 2 when the request was refused before anything ran (invalid probe file, unknown
pilot, bad image reference or URL template); 130 on an interrupt.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PROBES = REPO_ROOT / "tests" / "audit" / "probes"
DEFAULT_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
DEFAULT_REPORT_DIR = Path(tempfile.gettempdir()) / "foss-mcp-probe-replay"
UNPROBED_NAME = "_unprobed.yaml"

# None of these directories is a package; each module is imported from its path, as the release tools do.
for _directory in (
    REPO_ROOT / "src",
    REPO_ROOT / "infra",
    REPO_ROOT / "scripts" / "deploy",
    REPO_ROOT / "scripts" / "release",
):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

import anyio  # noqa: E402
import image_workflow_gate as gate  # noqa: E402
import pilots as chart  # noqa: E402
from answer_diff import no_embedding_gateway_env  # noqa: E402

SCHEMA_VERSION = 1
JSON_REPORT = "replay.json"
MARKDOWN_REPORT = "replay.md"
SCOPE_SUFFIX = "__self_extracted"

EXIT_PASS = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2
EXIT_INTERRUPTED = 130

DEFAULT_CALL_TIMEOUT = 60.0
EXCERPT_LIMIT = 600

MATCH = "MATCH"
MISMATCH = "MISMATCH"
ERROR = "ERROR"
MANUAL = "MANUAL"
STATUSES: tuple[str, ...] = (MATCH, MISMATCH, ERROR, MANUAL)

OPEN = "OPEN"
DISPOSITIONS = frozenset(
    {"OPEN", "FIXED", "DISCLOSED", "NOT_REPRODUCED", "DEFINITIONAL", "ACCEPTED(P3)", "BLOCKED_UPSTREAM"}
)
ENTRY_KEYS = frozenset({"id", "row", "pilot", "disposition", "probe", "expect", "evidence"})
MATCH_QUALITIES = frozenset({"exact", "partial", "none"})
TEXT_EXPECTATIONS = frozenset({"result_contains", "result_not_contains"})
COUNT_EXPECTATIONS = ("min_results", "max_results")
EXPECT_KEYS = TEXT_EXPECTATIONS | {"found", "match_quality", *COUNT_EXPECTATIONS}
# The one tool error that is a contract a probe may expect: the caller's own argument was refused.
CLIENT_ERROR_CODE = "invalid_argument"
# A dict answer of these tools may carry a ``reason`` and still be an answer, never a miss.
_REASON_IS_NOT_A_MISS = frozenset({"report_index_freshness"})

_ROW = re.compile(r"RD[23]-\d{3}")
_PILOT = re.compile(r"[a-z0-9]+/[a-z0-9]+")


class Refused(Exception):
    """The request cannot be run as asked. Nothing has been started; the exit code is 2."""


class PilotUnreachable(Exception):
    """No answer can be obtained for this pilot; every one of its probes is an ERROR."""


# --------------------------------------------------------------------------- the probe files


@dataclass(frozen=True)
class Probe:
    id: str
    row: str
    pilot: str
    disposition: str
    tool: str | None  # None for a manual probe
    args: Mapping[str, Any]
    expect: Mapping[str, Any]
    evidence: str
    source: str
    manual_reason: str = ""


def _text_value(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _expect_problems(expect: Any) -> list[str]:
    if not isinstance(expect, dict) or not expect:
        return ["expect must be a non-empty mapping"]
    problems = [f"unknown expect key {key!r}" for key in expect if key not in EXPECT_KEYS]
    if "found" in expect and not isinstance(expect["found"], bool):
        problems.append("expect.found must be true or false")
    if "match_quality" in expect and expect["match_quality"] not in MATCH_QUALITIES:
        problems.append(f"expect.match_quality must be one of {sorted(MATCH_QUALITIES)}")
    for key in sorted(TEXT_EXPECTATIONS & set(expect)):
        value = expect[key]
        if not isinstance(value, list) or not value or not all(_text_value(item) for item in value):
            problems.append(f"expect.{key} must be a non-empty list of non-empty strings")
    for key in COUNT_EXPECTATIONS:
        if key in expect:
            value = expect[key]
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                problems.append(f"expect.{key} must be a whole number of at least 0")
    return problems


def validate_entry(entry: Any) -> list[str]:
    """Everything wrong with the shape of one probe entry; ``[]`` when it is valid."""
    if not isinstance(entry, dict):
        return ["a probe entry must be a mapping"]
    problems = [f"unknown key {key!r}" for key in entry if key not in ENTRY_KEYS]
    for key in ("id", "evidence"):
        if not _text_value(entry.get(key)):
            problems.append(f"{key} must be a non-empty string")
    if not (isinstance(entry.get("row"), str) and _ROW.fullmatch(entry["row"])):
        problems.append("row must look like RD2-001")
    if not (isinstance(entry.get("pilot"), str) and _PILOT.fullmatch(entry["pilot"])):
        problems.append("pilot must look like family/platform")
    if entry.get("disposition") not in DISPOSITIONS:
        problems.append(f"disposition must be one of {sorted(DISPOSITIONS)}")
    probe = entry.get("probe")
    if not isinstance(probe, dict):
        return [*problems, "probe must be a mapping"]
    if "manual" in probe:
        if set(probe) != {"manual", "reason"} or probe["manual"] is not True:
            problems.append("a manual probe is exactly {manual: true, reason: <why>}")
        elif not _text_value(probe["reason"]):
            problems.append("a manual probe needs a non-empty reason")
        if "expect" in entry:
            problems.append("a manual probe has no expect")
        return problems
    if set(probe) != {"tool", "args"}:
        problems.append("probe is exactly {tool, args} or {manual: true, reason}")
    if not _text_value(probe.get("tool")):
        problems.append("probe.tool must be a tool name")
    args = probe.get("args")
    if not isinstance(args, dict) or not all(isinstance(name, str) for name in args):
        problems.append("probe.args must be a mapping of argument names (possibly empty)")
    return [*problems, *_expect_problems(entry.get("expect"))]


def probe_from_entry(entry: Mapping[str, Any], source: str) -> Probe:
    """The ``Probe`` of an entry ``validate_entry`` accepted."""
    probe = entry["probe"]
    manual = "manual" in probe
    return Probe(
        id=entry["id"],
        row=entry["row"],
        pilot=entry["pilot"],
        disposition=entry["disposition"],
        tool=None if manual else probe["tool"],
        args={} if manual else dict(probe["args"]),
        expect={} if manual else dict(entry["expect"]),
        evidence=entry["evidence"],
        source=source,
        manual_reason=probe["reason"] if manual else "",
    )


def probe_files(directory: Path) -> list[Path]:
    return sorted(path for path in directory.glob("*.yaml") if not path.name.startswith("_"))


def load_probes(directory: Path = DEFAULT_PROBES) -> list[Probe]:
    """Every probe of every probe file, or ``Refused`` naming each invalid or duplicated entry."""
    files = probe_files(directory)
    if not files:
        raise Refused(f"{directory}: no probe files")
    probes: list[Probe] = []
    problems: list[str] = []
    seen: dict[str, str] = {}
    for path in files:
        try:
            entries = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            problems.append(f"{path.name}: unreadable ({type(exc).__name__}: {exc})")
            continue
        if not isinstance(entries, list) or not entries:
            problems.append(f"{path.name}: a probe file is a non-empty YAML list")
            continue
        for position, entry in enumerate(entries, start=1):
            label = entry.get("id") if isinstance(entry, dict) else None
            where = f"{path.name} entry {position} ({label})"
            found = validate_entry(entry)
            if found:
                problems += [f"{where}: {problem}" for problem in found]
                continue
            if entry["id"] in seen:
                problems.append(f"{where}: id already used in {seen[entry['id']]}")
                continue
            seen[entry["id"]] = path.name
            probes.append(probe_from_entry(entry, path.name))
    if problems:
        raise Refused("invalid probe files:\n  " + "\n  ".join(problems))
    return probes


def unprobed_count(directory: Path = DEFAULT_PROBES) -> int:
    """How many ledger rows ``_unprobed.yaml`` lists as closed with no probe (0 when there is no such file)."""
    path = directory / UNPROBED_NAME
    if not path.is_file():
        return 0
    entries = yaml.safe_load(path.read_text(encoding="utf-8"))
    return len(entries) if isinstance(entries, list) else 0


def pilot_key(name: str) -> str:
    """``family/platform`` for either spelling of a pilot name."""
    return name.strip().replace("_", "/")


def select_probes(probes: Sequence[Probe], only: Sequence[str]) -> list[Probe]:
    if not only:
        return list(probes)
    wanted = {pilot_key(name) for name in only}
    unknown = sorted(wanted - {probe.pilot for probe in probes})
    if unknown:
        raise Refused(f"--only {unknown}: no probe names such a pilot")
    return [probe for probe in probes if probe.pilot in wanted]


# --------------------------------------------------------------------------- judging an answer


@dataclass(frozen=True)
class Answer:
    """What one tool call returned. ``failure`` is set when there is no answer at all."""

    is_error: bool = False
    structured: Any = None
    text: str = ""
    failure: str = ""


@dataclass(frozen=True)
class Result:
    id: str
    row: str
    pilot: str
    tool: str
    disposition: str
    status: str
    failures: tuple[str, ...] = ()
    excerpt: str = ""

    @property
    def fails_the_run(self) -> bool:
        return self.disposition != OPEN and self.status in (MISMATCH, ERROR)


def result_of(answer: Answer) -> Any:
    """The value the expectations describe."""
    if isinstance(answer.structured, dict) and "result" in answer.structured:
        return answer.structured["result"]
    return answer.structured if answer.structured is not None else answer.text


def serialise(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _is_miss(tool: str, value: Any) -> bool:
    if isinstance(value, list):
        return not value or all(isinstance(item, dict) and item.get("found") is False for item in value)
    if isinstance(value, dict):
        if isinstance(value.get("found"), bool):
            return not value["found"]
        return tool not in _REASON_IS_NOT_A_MISS and "reason" in value and "text" not in value
    return False


def _quality_of(tool: str, value: Any) -> Any:
    if _is_miss(tool, value):
        return "none"
    if isinstance(value, list):
        value = value[0]
    return value.get("match_quality") if isinstance(value, dict) else None


def _count_of(tool: str, value: Any) -> int | None:
    if isinstance(value, list):
        return len(value)
    return 0 if _is_miss(tool, value) else None


def failed_checks(tool: str, expect: Mapping[str, Any], value: Any) -> list[str]:
    """One sentence per expectation *value* does not meet."""
    failures: list[str] = []
    if "found" in expect:
        found = not _is_miss(tool, value)
        if found is not expect["found"]:
            failures.append(f"found: expected {expect['found']}, got {found}")
    if "match_quality" in expect:
        quality = _quality_of(tool, value)
        if quality != expect["match_quality"]:
            failures.append(f"match_quality: expected {expect['match_quality']!r}, got {quality!r}")
    if any(key in expect for key in COUNT_EXPECTATIONS):
        count = _count_of(tool, value)
        if count is None:
            failures.append("min_results/max_results: this answer is not a list of results")
        else:
            if "min_results" in expect and count < expect["min_results"]:
                failures.append(f"min_results: expected at least {expect['min_results']}, got {count}")
            if "max_results" in expect and count > expect["max_results"]:
                failures.append(f"max_results: expected at most {expect['max_results']}, got {count}")
    text = serialise(value)
    failures += [
        f"result_contains: missing {part!r}" for part in expect.get("result_contains", ()) if part not in text
    ]
    failures += [
        f"result_not_contains: present {part!r}"
        for part in expect.get("result_not_contains", ())
        if part in text
    ]
    return failures


def _scope_problem(pilot: str, structured: Any) -> str | None:
    """Why a successful answer cannot be taken as *pilot*'s own (a mis-routed URL must never pass)."""
    scope = structured.get("scope") if isinstance(structured, dict) else None
    if not isinstance(scope, dict):
        return "the answer states no scope"
    served = f"{scope.get('family')}/{scope.get('platform')}"
    return None if served == pilot else f"the answer is for scope {served}, not {pilot}"


def judge(probe: Probe, tool_names: frozenset[str], answer: Answer | None) -> Result:
    """The verdict on one probe. *answer* is None only for a manual probe or an unregistered tool."""

    def verdict(status: str, failures: Sequence[str] = (), excerpt: str = "") -> Result:
        return Result(
            probe.id,
            probe.row,
            probe.pilot,
            probe.tool or "-",
            probe.disposition,
            status,
            tuple(failures),
            excerpt,
        )

    if probe.tool is None:
        return verdict(MANUAL, (probe.manual_reason,))
    if probe.tool not in tool_names:
        registered = ", ".join(sorted(tool_names))
        return verdict(ERROR, (f"probe {probe.id}: unknown tool {probe.tool!r}; registered: {registered}",))
    if answer is None:
        return verdict(ERROR, ("no answer",))
    if answer.failure:
        return verdict(ERROR, (answer.failure,))
    value = result_of(answer)
    excerpt = serialise(value)[:EXCERPT_LIMIT]
    if answer.is_error:
        body = answer.structured if isinstance(answer.structured, dict) else {}
        expected_error = (
            body.get("code") == CLIENT_ERROR_CODE
            and set(probe.expect) <= TEXT_EXPECTATIONS
            and "result_contains" in probe.expect
            and not failed_checks(probe.tool, probe.expect, value)
        )
        if expected_error:
            return verdict(MATCH)
        message = body.get("message") or answer.text
        return verdict(ERROR, (f"tool error [{body.get('code', '?')}]: {message}",), excerpt)
    wrong_scope = _scope_problem(probe.pilot, answer.structured)
    if wrong_scope:
        return verdict(ERROR, (wrong_scope,), excerpt)
    failures = failed_checks(probe.tool, probe.expect, value)
    return verdict(MISMATCH, failures, excerpt) if failures else verdict(MATCH)


# --------------------------------------------------------------------------- obtaining answers

# pilot, its non-manual probes -> (the tool names the server registers, {probe id: Answer})
Ask = Callable[[str, Sequence[Probe]], tuple[frozenset[str], dict[str, Answer]]]


@dataclass
class Replay:
    results: list[Result] = field(default_factory=list)
    unreachable: dict[str, str] = field(default_factory=dict)


def replay(probes: Sequence[Probe], ask: Ask) -> Replay:
    """Ask every pilot its probes (one session per pilot) and judge every answer; results sorted by id."""
    done = Replay()
    for pilot in sorted({probe.pilot for probe in probes}):
        mine = [probe for probe in probes if probe.pilot == pilot]
        callable_ones = [probe for probe in mine if probe.tool is not None]
        tool_names: frozenset[str] = frozenset()
        answers: dict[str, Answer] = {}
        if callable_ones:
            try:
                tool_names, answers = ask(pilot, callable_ones)
            except PilotUnreachable as exc:
                done.unreachable[pilot] = str(exc)
        for probe in mine:
            if probe.tool is not None and pilot in done.unreachable:
                reason = f"pilot unreachable: {done.unreachable[pilot]}"
                done.results.append(
                    Result(
                        probe.id,
                        probe.row,
                        pilot,
                        probe.tool,
                        probe.disposition,
                        ERROR,
                        (reason,),
                    )
                )
            else:
                done.results.append(judge(probe, tool_names, answers.get(probe.id)))
    done.results.sort(key=lambda result: result.id)
    return done


def in_process_ask(manifests_dir: Path = DEFAULT_MANIFESTS) -> Ask:
    """Answers from the real server of each pilot, over an in-memory MCP client."""

    def ask(pilot: str, probes: Sequence[Probe]) -> tuple[frozenset[str], dict[str, Answer]]:
        import serve_stdio
        from mcp import Client

        from foss_mcp.mcp.routing import DeploymentConfig

        family, platform = pilot.split("/")
        scope_dir = manifests_dir / f"{family}__{platform}{SCOPE_SUFFIX}"
        if not scope_dir.is_dir():
            raise PilotUnreachable(f"{manifests_dir.name} has no {scope_dir.name} directory")

        async def session() -> tuple[frozenset[str], dict[str, Answer]]:
            server = serve_stdio.build_stdio_server(
                DeploymentConfig(family=family, platform=platform), manifests_dir=manifests_dir
            )
            answers: dict[str, Answer] = {}
            async with Client(server) as client:
                names = frozenset(tool.name for tool in (await client.list_tools()).tools)
                for probe in probes:
                    if probe.tool not in names:
                        continue
                    try:
                        reply = await client.call_tool(probe.tool, dict(probe.args))
                    except Exception as exc:
                        answers[probe.id] = Answer(failure=f"call failed: {type(exc).__name__}: {exc}")
                        continue
                    answers[probe.id] = Answer(
                        is_error=bool(reply.is_error),
                        structured=reply.structured_content,
                        text=getattr(reply.content[0], "text", "") if reply.content else "",
                    )
            return names, answers

        try:
            return anyio.run(session)
        except Exception as exc:
            raise PilotUnreachable(f"the server could not be run: {type(exc).__name__}: {exc}") from exc

    return ask


def run_in_process(probes: Sequence[Probe], manifests_dir: Path = DEFAULT_MANIFESTS) -> Replay:
    with no_embedding_gateway_env():
        return replay(probes, in_process_ask(manifests_dir))


class LiveSession:
    """One MCP session at a running server: the repository's live client, asked for the raw tool result
    (the client's own ``invoke`` raises on a tool error, and a probe may expect one)."""

    def __init__(self, base_url: str, call_timeout: float = DEFAULT_CALL_TIMEOUT) -> None:
        proof = gate._load_proof_module()
        self._client = proof.open_live_client(base_url, call_timeout=call_timeout)

    def tool_names(self) -> frozenset[str]:
        return frozenset(tool["name"] for tool in self._client.list_tools())

    def call(self, tool: str, arguments: Mapping[str, Any]) -> Answer:
        body = self._client._session.call_tool(tool, dict(arguments))
        if "error" in body:
            return Answer(failure=f"{tool} returned a JSON-RPC error: {body['error']}")
        reply = body["result"]
        content = reply.get("content") or [{}]
        return Answer(
            is_error=bool(reply.get("isError")),
            structured=reply.get("structuredContent"),
            text=content[0].get("text", ""),
        )


def ask_live(
    base_url: str, factory: Callable[[str], Any], probes: Sequence[Probe]
) -> tuple[frozenset[str], dict[str, Answer]]:
    try:
        client = factory(base_url)
        names = frozenset(client.tool_names())
    except Exception as exc:
        raise PilotUnreachable(f"no MCP session: {type(exc).__name__}: {exc}") from exc
    answers: dict[str, Answer] = {}
    for probe in probes:
        if probe.tool not in names:
            continue
        try:
            answers[probe.id] = client.call(probe.tool, dict(probe.args))
        except Exception as exc:
            answers[probe.id] = Answer(failure=f"call failed: {type(exc).__name__}: {exc}")
    return names, answers


def _client_factory(deps: gate.Deps, call_timeout: float) -> Callable[[str], Any]:
    return deps.client_factory or (lambda url: LiveSession(url, call_timeout))


def base_url_for(template: str, pilot: str) -> str:
    """The client's base URL for *pilot*: the template filled in, without its ``/mcp`` path (the client adds it)."""
    family, platform = pilot.split("/")
    url = template.rstrip("/").replace("{family}", family).replace("{platform}", platform)
    return url.removesuffix("/mcp")


def validate_template(template: str) -> str:
    """The template, if it is an http(s) URL with both placeholders that ends in ``/mcp`` and holds no secret."""
    parts = urlsplit(template)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise Refused("--base-url must be an http or https URL")
    if "@" in parts.netloc or parts.query or parts.fragment:
        raise Refused("--base-url must carry no user name, password, query or fragment")
    if "{family}" not in template or "{platform}" not in template:
        raise Refused("--base-url must contain both {family} and {platform}")
    if re.search(r"[{}]", template.replace("{family}", "").replace("{platform}", "")):
        raise Refused("--base-url knows no placeholder but {family} and {platform}")
    if not template.rstrip("/").endswith("/mcp"):
        raise Refused("--base-url must end in /mcp")
    return template


def run_base_url(
    probes: Sequence[Probe], template: str, deps: gate.Deps, call_timeout: float = DEFAULT_CALL_TIMEOUT
) -> Replay:
    factory = _client_factory(deps, call_timeout)

    def ask(pilot: str, mine: Sequence[Probe]) -> tuple[frozenset[str], dict[str, Answer]]:
        return ask_live(base_url_for(template, pilot), factory, mine)

    return replay(probes, ask)


def run_image(
    probes: Sequence[Probe],
    image: str,
    deps: gate.Deps,
    *,
    ready_timeout: float = gate.DEFAULT_READY_TIMEOUT,
    call_timeout: float = DEFAULT_CALL_TIMEOUT,
) -> Replay:
    """One container of *image* per pilot, started and removed with the workflow gate's own helpers."""
    try:
        gate.validate_image(image)
        gate.inspect_image(deps, image)
    except gate.Refused as exc:
        raise Refused(str(exc)) from exc
    entries = {f"{entry['family']}/{entry['platform']}": entry for entry in chart.load_pilots()}
    containers = gate.Containers(deps)
    ctx = gate.Context(
        image=image,
        memory=gate.DEFAULT_MEMORY,
        memory_mib=gate.parse_memory_limit_mib(gate.DEFAULT_MEMORY),
        cpus=gate.DEFAULT_CPUS,
        ready_timeout=ready_timeout,
        fixtures=gate.DEFAULT_FIXTURES,
        report_dir=DEFAULT_REPORT_DIR,
        with_gateway=False,
        run_id=deps.run_id or uuid.uuid4().hex[:8],
        deps=deps,
        proof=None,
        containers=containers,
        redact=gate.Redactor([]),
    )
    factory = _client_factory(deps, call_timeout)

    def ask(pilot: str, mine: Sequence[Probe]) -> tuple[frozenset[str], dict[str, Answer]]:
        entry = entries.get(pilot)
        if entry is None:
            raise PilotUnreachable("the chart lists no such pilot")
        name = gate.container_name(entry, ctx.run_id)
        containers.add(name)
        try:
            command = gate.run_command(image, name, entry, ctx.memory, ctx.cpus, with_gateway=False)
            launched = gate.run_docker(deps, command[1:], timeout=gate.DOCKER_RUN_TIMEOUT_S)
            if launched.rc != 0:
                detail = " ".join((launched.stderr or launched.stdout).split())[:300]
                raise PilotUnreachable(f"docker run failed (exit {launched.rc}): {detail}")
            mapped = gate.run_docker(deps, gate.port_command(name)[1:])
            port = gate.host_port(mapped.stdout) if mapped.rc == 0 else None
            if port is None:
                raise PilotUnreachable("docker port did not report a loopback host port for the container")
            url = f"http://127.0.0.1:{port}"
            not_ready = gate.wait_until_ready(ctx, name, url)
            if not_ready is not None:
                raise PilotUnreachable(f"the container never became ready: {not_ready}")
            return ask_live(url, factory, mine)
        finally:
            containers.remove(name)

    try:
        return replay(probes, ask)
    finally:
        containers.remove_all()


# --------------------------------------------------------------------------- the report


def results_hash(results: Sequence[Result]) -> str:
    """SHA-256 of the verdicts sorted by id. Only a mismatch's failed checks are hashed: an error's text can
    name a port or a correlation id, and the excerpts name generation ids."""
    canonical = [
        {
            "id": r.id,
            "row": r.row,
            "pilot": r.pilot,
            "tool": r.tool,
            "disposition": r.disposition,
            "status": r.status,
            "failures": list(r.failures) if r.status == MISMATCH else [],
        }
        for r in sorted(results, key=lambda item: item.id)
    ]
    encoded = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def build_report(done: Replay, *, mode: str, target: str, unprobed: int) -> dict[str, Any]:
    results = done.results
    failing = [r.id for r in results if r.fails_the_run]
    passed = bool(results) and not failing and not done.unreachable
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "target": target,
        "verdict": "PASS" if passed else "FAIL",
        "results_sha256": results_hash(results),
        "probes": len(results),
        "totals": {status: sum(1 for r in results if r.status == status) for status in STATUSES},
        "failing": failing,
        "open_not_matching": [r.id for r in results if r.disposition == OPEN and r.status != MATCH],
        "unreachable_pilots": dict(sorted(done.unreachable.items())),
        "unprobed_ledger_rows": unprobed,
        "results": [asdict(r) for r in results],
    }


def _totals_line(report: Mapping[str, Any]) -> str:
    totals = ", ".join(f"{status} {report['totals'][status]}" for status in STATUSES)
    return f"{report['probes']} probes: {totals}"


def render_markdown(report: Mapping[str, Any]) -> str:
    out = [
        "# Replay of the reported problems",
        "",
        f"Mode `{report['mode']}`, target `{report['target']}`.",
        "",
        f"Verdict: {report['verdict']}. {_totals_line(report)}.",
        f"Results hash: `{report['results_sha256']}`.",
        f"Ledger rows listed as closed without a probe: {report['unprobed_ledger_rows']}.",
    ]
    if report["unreachable_pilots"]:
        out += ["", "## Unreachable pilots", ""]
        out += [f"- `{pilot}`: {reason}" for pilot, reason in report["unreachable_pilots"].items()]
    problems = [r for r in report["results"] if r["status"] in (MISMATCH, ERROR)]
    if problems:
        out += ["", "## Mismatches and errors", ""]
        for r in problems:
            out.append(
                f"### {r['id']} ({r['row']}, {r['pilot']}, {r['disposition']}): {r['status']} `{r['tool']}`"
            )
            out += ["", *[f"- {failure}" for failure in r["failures"]], ""]
            if r["excerpt"]:
                out += ["```json", r["excerpt"], "```", ""]
    out += ["", "## All probes", "", "| id | row | pilot | tool | disposition | status |"]
    out.append("|---|---|---|---|---|---|")
    out += [
        f"| {r['id']} | {r['row']} | {r['pilot']} | {r['tool']} | {r['disposition']} | {r['status']} |"
        for r in report["results"]
    ]
    return "\n".join(out) + "\n"


def console_lines(report: Mapping[str, Any]) -> list[str]:
    lines = [f"{r['id']} {r['pilot']} {r['tool']} {r['status']}" for r in report["results"]]
    for r in report["results"]:
        if r["status"] in (MISMATCH, ERROR):
            lines.append(f"{r['status']} {r['id']} (disposition {r['disposition']}):")
            lines += [f"    {failure}" for failure in r["failures"]]
    lines += [f"unreachable {pilot}: {reason}" for pilot, reason in report["unreachable_pilots"].items()]
    lines.append(_totals_line(report))
    if report["open_not_matching"]:
        lines.append(
            f"OPEN rows that no longer answer as recorded (not a failure): {report['open_not_matching']}"
        )
    lines.append(f"ledger rows listed as closed without a probe: {report['unprobed_ledger_rows']}")
    lines.append(f"results sha256: {report['results_sha256']}")
    lines.append(f"verdict: {report['verdict']} ({len(report['failing'])} non-OPEN probe(s) failing)")
    return lines


# --------------------------------------------------------------------------- command line


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="replay.py", description=__doc__.split("\n\n")[0])
    target = parser.add_mutually_exclusive_group()
    target.add_argument(
        "--image", help="replay against one container per pilot of this image (NAME:TAG, never latest)"
    )
    target.add_argument(
        "--base-url", help="replay against a deployment, e.g. https://host/{family}-{platform}/mcp"
    )
    parser.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="FAMILY/PLATFORM",
        help="only this pilot's probes (repeatable; family_platform is accepted too)",
    )
    parser.add_argument("--probes", type=Path, default=DEFAULT_PROBES, help="probe file directory")
    parser.add_argument(
        "--manifests", type=Path, default=DEFAULT_MANIFESTS, help="manifest tree of the in-process mode"
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=DEFAULT_REPORT_DIR,
        help=f"where {JSON_REPORT} and {MARKDOWN_REPORT} are written (default: a temporary directory)",
    )
    parser.add_argument("--ready-timeout", type=float, default=gate.DEFAULT_READY_TIMEOUT)
    parser.add_argument("--call-timeout", type=float, default=DEFAULT_CALL_TIMEOUT)
    return parser


def main(argv: Sequence[str] | None = None, deps: gate.Deps | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    deps = deps or gate.Deps()
    try:
        probes = select_probes(load_probes(args.probes), args.only)
        if args.image is not None:
            mode, target = "image", args.image
            done = run_image(
                probes, args.image, deps, ready_timeout=args.ready_timeout, call_timeout=args.call_timeout
            )
        elif args.base_url is not None:
            mode, target = "base-url", validate_template(args.base_url)
            done = run_base_url(probes, target, deps, args.call_timeout)
        else:
            if not args.manifests.is_dir():
                raise Refused(f"--manifests {args.manifests}: not a directory")
            mode, target = "in-process", args.manifests.name
            done = run_in_process(probes, args.manifests)
    except Refused as exc:
        print(f"replay: {gate.ascii_safe(str(exc))}", file=sys.stderr)
        return EXIT_REFUSED
    except KeyboardInterrupt:
        print("replay: interrupted; every container this run started was removed", file=sys.stderr)
        return EXIT_INTERRUPTED

    report = build_report(done, mode=mode, target=target, unprobed=unprobed_count(args.probes))
    args.report_dir.mkdir(parents=True, exist_ok=True)
    (args.report_dir / JSON_REPORT).write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
    )
    (args.report_dir / MARKDOWN_REPORT).write_text(render_markdown(report), encoding="utf-8", newline="\n")
    for line in console_lines(report):
        print(gate.ascii_safe(line))
    print(f"reports: {args.report_dir}")
    return EXIT_PASS if report["verdict"] == "PASS" else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
