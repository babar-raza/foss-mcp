#!/usr/bin/env python3
"""Prove, through a temporary public URL, that the release image serves real content (G3/TC-899, REQ-G3-018).

Usage:
    python scripts/release/public_url_proof.py --image NAME:TAG [--open-public-tunnel]
        [--latency-pilot FAMILY/PLATFORM ...] [--adversarial-pilot FAMILY/PLATFORM ...]
        [--fixtures DIR] [--report-dir DIR] [--ready-timeout 300] [--dry-run]

SAFETY. ``--open-public-tunnel`` PUBLISHES THE SERVER TO THE INTERNET through an anonymous cloudflared quick
tunnel. Without it no tunnel definition is even given to docker: every local check runs against the gateway on
loopback, every public criterion is reported ``not_run`` and the verdict cannot be ``PASS``. With it, the tunnel
is still opened only after the stack, the blocked and allowed paths, the gateway limits and the adversarial
suite's protocol, arguments, isolation and disclosure scenarios have passed locally (a latency failure of its
concurrency scenario fails the verdict but does not by itself keep the stack private). No credential is read,
logged or written.

What runs:

1. One compose project of its own (``foss-mcp-proof-<run id>``, from ``infra/hosting/public/``): one container per
   pilot of ``infra/hosting/pilots.txt`` behind the hardened gateway. No container name is fixed, so it runs
   beside any other stack, and only resources carrying this project's label are ever changed or removed.
2. Local checks against the gateway, then the same checks against the public URL: only the MCP paths answer
   (each of the four forms routes to its own pilot); every pilot answers a real ``get_symbol`` query with
   non-empty content (``fleet_live_smoke``'s own fact plan); at least six pilots take 100 sequential
   ``get_symbol`` calls each, timed per phase (DNS, connect, TLS, time to first byte), with
   p95 <= max(2 s, 8 x warm median) and max < 10 s; an event stream stays open and delivers the server's pings;
   ``adversarial_suite.py --url`` attacks three pilots. Locally only, the rate limit and connection cap are shown
   to refuse (429) and to recover.
3. Teardown in every outcome, then a machine-readable report, ``public_url_proof.json``, with one entry per
   criterion: ``pass``, ``fail`` or ``not_run`` with the reason. The verdict is ``PASS`` only when every criterion
   passed, ``FAIL`` when any failed, otherwise ``INCOMPLETE``. The report is rewritten after every criterion.

``adversarial_suite.py --url`` speaks plain HTTP and probes ``/readyz``, which the gateway does not publish. So it
attacks a loopback forwarder (``Shim``) which sends ``/mcp`` unchanged to the pilot's URL (https when public) and
answers ``/readyz`` by asking inside the pilot's own container. Its restart scenario and the memory half of its
concurrency scenario need ``docker`` access to one container and are skipped in that mode; the report says so.

Exit codes: 0 PASS; 1 FAIL; 2 refused before anything ran; 3 INCOMPLETE; 130 interrupted.

If this process is killed outright, nothing can tear the stack down: run the ``cleanup_command`` of the report.
"""

from __future__ import annotations

import argparse
import contextlib
import http.client
import importlib.util
import json
import re
import shlex
import signal
import socket
import socketserver
import ssl
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
_RELEASE_DIR = Path(__file__).resolve().parent
if str(_RELEASE_DIR) not in sys.path:
    # scripts/release is not a package; these siblings own the docker, MCP client and fact-plan helpers.
    sys.path.insert(0, str(_RELEASE_DIR))

import adversarial_suite as adv  # noqa: E402
import fleet_live_smoke as smoke  # noqa: E402
import image_workflow_gate as gate  # noqa: E402

chart = gate.chart
PUBLIC_DIR = REPO_ROOT / "infra" / "hosting" / "public"


def _load_render() -> Any:
    """infra/hosting/public/render.py, imported by file path: the gateway's one source of pins and limits."""
    name = "_public_gateway_render"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, PUBLIC_DIR / "render.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {PUBLIC_DIR / 'render.py'}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


render = _load_render()

SCHEMA_VERSION = 1
REPORT_NAME = "public_url_proof.json"
PROJECT_PREFIX = "foss-mcp-proof-"
PROJECT_LABEL = "com.docker.compose.project"
DEFAULT_REPORT_DIR = Path(tempfile.gettempdir()) / "foss-mcp-public-url-proof"
USER_AGENT = "foss-mcp-public-url-proof/1"
REQUIRED_LATENCY_PILOTS = ("3d/net", "cells/net", "cells/python", "pdf/python")
DEFAULT_LATENCY_PILOTS = (*REQUIRED_LATENCY_PILOTS, "pdf/net", "cells/rust")
MIN_LATENCY_PILOTS = 6
MIN_ADVERSARIAL_PILOTS = 3
# A quick tunnel's name is several hyphenated words; api.trycloudflare.com in an error line is not one.
TUNNEL_URL = re.compile(r"https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com\b")
READY_SNIPPET = (
    "import urllib.request,sys; "
    "sys.exit(0 if urllib.request.urlopen('http://localhost:8080/readyz', timeout=3).status==200 else 1)"
)

EXIT_PASS = 0
EXIT_FAILED = gate.EXIT_FAILED
EXIT_REFUSED = gate.EXIT_REFUSED
EXIT_INCOMPLETE = 3
EXIT_INTERRUPTED = gate.EXIT_INTERRUPTED

PASS, FAIL, NOT_RUN = "pass", "fail", "not_run"
MAX_REASONS = 20
MAX_CONSECUTIVE_FAILURES = 5

# Paths that must never reach a pilot, appended to every public prefix of every pilot.
PRIVATE_SUFFIXES = ("/metrics", "/readyz", "/healthz")
# The adversarial_suite scenarios that apply to a URL; "restart" needs a container.
URL_SCENARIOS = ("protocol", "arguments", "isolation", "disclosure", "concurrency")
URL_MODE_SKIPS = (
    "restart persistence: needs a container, skipped by adversarial_suite --url",
    "memory half of the concurrency scenario: needs a container, skipped by adversarial_suite --url",
)

_CHECK_TITLES = {
    "gateway_paths": "only the MCP paths answer, and each of the four forms routes to its own pilot",
    "all_pilots_answer": "every pilot answers a real get_symbol query with non-empty content",
    "latency": "at least 6 pilots x 100 sequential get_symbol calls: p95 <= max(2 s, 8 x warm median), max < 10 s",
    "sse_stream": "server-sent events are delivered as they are sent and the stream stays open",
    "adversarial": "adversarial_suite.py --url passes on at least 3 pilots",
}
CRITERIA: tuple[tuple[str, str, str], ...] = (
    ("stack", "local", "the pinned stack runs under its own compose project and the gateway answers"),
    *((f"{name}.local", "local", title) for name, title in _CHECK_TITLES.items()),
    ("gateway_limits.local", "local", "the rate limit and the connection cap refuse with 429 and recover"),
    ("tunnel", "public", "the public tunnel opens and reaches the gateway"),
    *((f"{name}.public", "public", title) for name, title in _CHECK_TITLES.items()),
    ("teardown", "always", "everything this run started is removed"),
    ("bystanders", "always", "containers of other compose projects that were running still run"),
)
# What must pass locally before anything is published: these criteria, and on every attacked pilot the scenarios
# that are about safety. A slow answer under load (the concurrency scenario) makes nothing unsafe to publish.
TUNNEL_GATES = ("stack", "gateway_paths.local", "gateway_limits.local")
SAFETY_SCENARIOS = ("protocol", "arguments", "isolation", "disclosure")


@dataclass(frozen=True)
class Limits:
    """Every number of the proof. The tests lower them; the command line exposes only ``--ready-timeout``."""

    latency_calls: int = 100
    warmup_calls: int = 10
    p95_floor_s: float = 2.0
    baseline_factor: float = 8.0
    max_call_s: float = 10.0
    request_timeout_s: float = 30.0
    ready_timeout_s: float = 300.0
    gateway_wait_s: float = 60.0
    tunnel_wait_s: float = 180.0
    tunnel_settle_s: float = (
        10.0  # asking for a new name at once can leave the resolver caching "no such host"
    )
    poll_s: float = 3.0
    sse_open_s: float = 10.0
    sse_hold_s: float = 35.0
    sse_first_event_s: float = 25.0  # the server pings every 15 s; a later first ping means buffering
    sse_pings: int = 2
    pace_rate: float = (
        render.RATE_PER_CLIENT / 2
    )  # this script's own traffic stays inside the gateway's limit
    pace_burst: int = render.BURST_PER_CLIENT * 2 // 3
    attack_interval_s: float = 2.5 / render.RATE_PER_CLIENT  # between the suite's sequential requests
    flood_requests: int = render.BURST_PER_CLIENT * 3
    flood_threads: int = (
        render.CONNECTIONS_PER_CLIENT // 2
    )  # below the connection cap: only the rate is probed
    held_connections: int = render.CONNECTIONS_PER_CLIENT
    hold_settle_s: float = 1.0
    drain_s: float = render.BURST_PER_CLIENT / render.RATE_PER_CLIENT + 2.0


class Refused(gate.Refused):
    """The request cannot be run as asked. Nothing has been started; the exit code is 2."""


# ---------------------------------------------------------------------------------------------------------------
# HTTP with per-phase timing, event streams, held connections, pacing
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class TimedReply(adv.Reply):
    """An ``adversarial_suite.Reply`` with the seconds each phase took (None: not reached or not applicable)."""

    phases: dict[str, float | None] = field(default_factory=dict)


def open_connection(
    url: str, timeout: float, phases: dict[str, float | None]
) -> tuple[http.client.HTTPConnection, str]:
    """A connected ``http.client`` connection for *url* and the request path, timing DNS, connect and TLS."""
    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme == "https"
    host = parts.hostname or ""
    port = parts.port or (443 if secure else 80)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    started = time.monotonic()
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    phases["dns"] = time.monotonic() - started
    started = time.monotonic()
    sock: socket.socket | None = None
    failure: OSError = OSError("the name resolved to no address")
    for family, kind, proto, _canonical, address in addresses:
        candidate = socket.socket(family, kind, proto)
        candidate.settimeout(timeout)
        try:
            candidate.connect(address)
        except OSError as exc:
            candidate.close()
            failure = exc
            continue
        sock = candidate
        break
    if sock is None:
        raise failure
    phases["connect"] = time.monotonic() - started
    if secure:
        started = time.monotonic()
        try:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        except BaseException:
            sock.close()
            raise
        phases["tls"] = time.monotonic() - started
    kind_of = http.client.HTTPSConnection if secure else http.client.HTTPConnection
    connection = kind_of(host, port, timeout=timeout)
    connection.sock = sock
    return connection, path


def _describe(exc: BaseException) -> str:
    return f"{type(exc).__name__} (errno={getattr(exc, 'errno', None)})"


def timed_request(
    method: str,
    url: str,
    *,
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 10.0,
) -> TimedReply:
    """``adversarial_suite.http_request`` for http AND https, with per-phase timing. A failure is a reply with
    ``error``, never a raise. One new connection per request, so every call pays and shows every phase."""
    phases: dict[str, float | None] = {"dns": None, "connect": None, "tls": None, "ttfb": None}
    started = time.monotonic()
    sent = dict(headers or {})
    sent["Connection"] = "close"
    if not any(name.lower() == "user-agent" for name in sent):
        sent["User-Agent"] = USER_AGENT
    connection: http.client.HTTPConnection | None = None

    def failed(reason: str, status: int | None = None, *, oversize: bool = False) -> TimedReply:
        return TimedReply(status, {}, "", time.monotonic() - started, reason, oversize, phases=phases)

    try:
        connection, path = open_connection(url, timeout, phases)
        sending = time.monotonic()
        try:
            connection.request(method, path, body=body, headers=sent)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # a gateway may refuse a huge body before reading it; its answer is still readable
        response = connection.getresponse()
        phases["ttfb"] = time.monotonic() - sending
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = response.read(65536)
            if not chunk:
                break
            size += len(chunk)
            if size > adv.MAX_REPLY_BYTES:
                return failed("reply larger than the ceiling", int(response.status), oversize=True)
            chunks.append(chunk)
            if time.monotonic() - started > timeout:
                return failed(f"no complete reply within {timeout:g} s")
        return TimedReply(
            int(response.status),
            {key.lower(): value for key, value in response.getheaders()},
            b"".join(chunks).decode("utf-8", "replace"),
            time.monotonic() - started,
            phases=phases,
        )
    except TimeoutError:
        return failed(f"no reply within {timeout:g} s")
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return failed(f"{_describe(exc)}: no usable reply")
    finally:
        if connection is not None:
            connection.close()


@dataclass
class StreamResult:
    """What a ``GET`` event stream did while it was held open."""

    status: int | None = None
    content_type: str = ""
    opened_s: float | None = None
    events_s: list[float] = field(default_factory=list)  # arrival of each comment (ping) or data line
    held_s: float = 0.0
    closed_early: bool = False
    error: str | None = None


def open_event_stream(
    url: str, headers: Mapping[str, str], *, open_timeout: float, hold_s: float
) -> StreamResult:
    """Open the stream, then read it line by line for *hold_s* seconds, noting when each line arrived."""
    result = StreamResult()
    connection: http.client.HTTPConnection | None = None
    started = time.monotonic()
    try:
        connection, path = open_connection(url, open_timeout, {})
        sock = connection.sock
        connection.request("GET", path, headers={"User-Agent": USER_AGENT, **headers})
        response = connection.getresponse()
        result.status = int(response.status)
        result.content_type = response.getheader("Content-Type") or ""
        result.opened_s = time.monotonic() - started
        if result.status != 200 or not result.content_type.startswith("text/event-stream"):
            return result
        reading = time.monotonic()
        while (remaining := hold_s - (time.monotonic() - reading)) > 0:
            sock.settimeout(remaining)
            try:
                line = response.readline(65536)
            except TimeoutError:
                break  # still open when the hold ended
            if not line:
                result.closed_early = True
                break
            if line.startswith((b":", b"data:")):
                result.events_s.append(round(time.monotonic() - reading, 2))
        result.held_s = round(time.monotonic() - reading, 2)
    except (OSError, http.client.HTTPException, ValueError) as exc:
        result.error = _describe(exc)
    finally:
        if connection is not None:
            connection.close()
    return result


def hold_connections(url: str, count: int, timeout: float) -> list[Any]:
    """*count* requests whose declared body never arrives, so each keeps its connection counted at the gateway."""
    held: list[Any] = []
    try:
        for _ in range(count):
            connection, path = open_connection(url, timeout, {})
            held.append(connection)
            connection.putrequest("POST", path)
            connection.putheader("User-Agent", USER_AGENT)
            connection.putheader("Content-Type", "application/json")
            connection.putheader("Content-Length", "64")
            connection.endheaders()
    except BaseException:
        for connection in held:
            connection.close()
        raise
    return held


class Pacer:
    """A token bucket: at most *burst* requests at once, then *rate* per second. Thread safe."""

    def __init__(
        self,
        rate: float,
        burst: int,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.rate, self.burst = rate, burst
        self._clock, self._sleep = clock, sleep
        self._tokens = float(burst)
        self._last = clock()
        self._lock = threading.Lock()

    def wait(self) -> None:
        while True:
            with self._lock:
                now = self._clock()
                self._tokens = min(float(self.burst), self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= 1:
                    self._tokens -= 1
                    return
                # At least a millisecond: a rounding remainder must not ask for a sleep too short to move a clock.
                delay = max((1 - self._tokens) / self.rate, 0.001)
            self._sleep(delay)


# ---------------------------------------------------------------------------------------------------------------
# The loopback forwarder adversarial_suite --url attacks
# ---------------------------------------------------------------------------------------------------------------

_HOP_HEADERS = frozenset(
    {"host", "connection", "content-length", "transfer-encoding", "keep-alive", "te", "upgrade"}
)


class _ShimServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # the suite opens twenty sessions at once

    def handle_error(self, request: Any, client_address: Any) -> None:
        pass  # an attack that hangs up half way is the suite's business, and its report says what it saw

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)  # HTTPServer would also look the loopback address up by name
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


class Shim:
    """``http://127.0.0.1:<port>`` in front of one pilot's URL. Every request except ``/readyz`` is forwarded
    with its method, headers and body unchanged (hop-by-hop headers aside); the reply comes back unchanged.
    ``/readyz`` is not public, so it is answered from *ready*, which asks inside the container.

    A request that arrives while none is in flight starts at least *interval* after the previous such one, so
    the suite's long sequential runs stay inside the gateway's rate limit and leave its burst allowance full.
    Requests that overlap (the concurrency scenario) are never delayed: the suite measures their latency, and
    that burst has to fit the gateway's allowance."""

    def __init__(
        self,
        target: str,
        ready: Callable[[], bool],
        send: Callable[..., adv.Reply],
        timeout: float,
        interval: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.target = target.rstrip("/")
        self.ready, self.send, self.timeout = ready, send, timeout
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self._in_flight = 0
        self._next_start = 0.0
        self.forwarded = 0
        self.rate_limited = 0
        self.upstream_errors: list[str] = []
        self._lock = threading.Lock()
        self._server: _ShimServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        assert self._server is not None, "the shim is not running"
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def answer(
        self, method: str, path: str, headers: Mapping[str, str], body: bytes | None
    ) -> tuple[int, dict[str, str], bytes]:
        if path == adv.READY_PATH:
            status = 200 if self.ready() else 503
            document = {"ready": status == 200, "source": "asked inside the container; not a public path"}
            return status, {"content-type": "application/json"}, json.dumps(document).encode("utf-8")
        passed = {key: value for key, value in headers.items() if key.lower() not in _HOP_HEADERS}
        with self._lock:
            delay = 0.0
            if not self._in_flight:
                now = self.clock()
                delay = max(0.0, self._next_start - now)
                self._next_start = now + delay + self.interval
            self._in_flight += 1
        try:
            if delay:
                self.sleep(delay)
            reply = self.send(method, self.target + path, body=body, headers=passed, timeout=self.timeout)
        finally:
            with self._lock:
                self._in_flight -= 1
        with self._lock:
            self.forwarded += 1
            if reply.status == 429:
                self.rate_limited += 1
            if reply.error is not None:
                self.upstream_errors.append(f"{method} {path[:60]}: {reply.error}")
        if reply.error is not None:
            return (
                502,
                {"content-type": "application/json"},
                json.dumps({"error": reply.error}).encode("utf-8"),
            )
        kept = {k: v for k, v in reply.headers.items() if k.lower() not in {*_HOP_HEADERS, "date", "server"}}
        return int(reply.status or 502), kept, reply.body.encode("utf-8")

    def __enter__(self) -> Shim:
        shim = self

        class Handler(BaseHTTPRequestHandler):
            def _handle(self) -> None:
                declared = self.headers.get("Content-Length")
                body = None
                if declared is not None and declared.isdigit():
                    body = self.rfile.read(min(int(declared), adv.MAX_REPLY_BYTES))
                status, headers, payload = shim.answer(self.command, self.path, dict(self.headers), body)
                try:
                    self.send_response_only(status)
                    for key, value in headers.items():
                        self.send_header(key, value)
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    pass  # the attacker went away; there is nobody to answer

            do_GET = do_POST = do_DELETE = do_PUT = do_PATCH = do_OPTIONS = do_HEAD = _handle

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self._server = _ShimServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=10)


# ---------------------------------------------------------------------------------------------------------------
# Dependencies the tests replace, settings, and the compose project
# ---------------------------------------------------------------------------------------------------------------


def run_adversarial(argv: list[str]) -> int:
    """``adversarial_suite.py`` with an empty environment: it must read no gateway variable."""
    return adv.main(argv, deps=gate.Deps(environ={}))


@dataclass
class Deps:
    """Everything that reaches outside this process."""

    docker: gate.Deps = field(default_factory=gate.Deps)  # run, sleep, clock, run_id
    send: Callable[..., adv.Reply] = timed_request
    open_stream: Callable[..., StreamResult] = open_event_stream
    hold: Callable[[str, int, float], list[Any]] = hold_connections
    adversarial: Callable[[list[str]], int] = run_adversarial

    def sleep(self, seconds: float) -> None:
        (self.docker.sleep or time.sleep)(seconds)

    def clock(self) -> float:
        return (self.docker.clock or time.monotonic)()


@dataclass
class Settings:
    image: str
    open_tunnel: bool
    pilots: list[str]
    latency_pilots: list[str]
    adversarial_pilots: list[str]
    fixtures: Path
    report_dir: Path
    limits: Limits


class Stack:
    """The one compose project this run owns. Every change it makes is scoped by that project's name."""

    def __init__(self, deps: Deps, project: str, env_file: Path) -> None:
        self.deps, self.project, self.env_file = deps, project, env_file
        self.up_attempted = False
        self.tunnel_added = False

    def command(self, *args: str, tunnel: bool = False) -> list[str]:
        files = ["-f", str(render.COMPOSE_FILE)]
        if tunnel:
            files += ["-f", str(render.TUNNEL_FILE)]
        return ["compose", "-p", self.project, "--env-file", str(self.env_file), *files, *args]

    def compose(self, *args: str, tunnel: bool = False, timeout: float = 120.0) -> gate.DockerResult:
        return gate.run_docker(self.deps.docker, self.command(*args, tunnel=tunnel), timeout=timeout)

    def resources(self) -> dict[str, list[str]] | None:
        """The ids of everything carrying this project's label, or None when docker could not be asked."""
        selector = f"label={PROJECT_LABEL}={self.project}"
        found: dict[str, list[str]] = {}
        for kind, listing in (
            ("containers", ["ps", "-a", "-q", "--no-trunc"]),
            ("networks", ["network", "ls", "-q", "--no-trunc"]),
            ("volumes", ["volume", "ls", "-q"]),
        ):
            result = gate.run_docker(self.deps.docker, [*listing, "--filter", selector])
            if result.rc != 0:
                return None
            found[kind] = result.stdout.split()
        return found

    def pilot_ready(self, pilot: str) -> bool:
        probed = self.compose("exec", "-T", render.service_name(pilot), "python", "-c", READY_SNIPPET)
        return probed.rc == 0


def running_bystanders(deps: Deps, own_project: str) -> dict[str, str] | None:
    """Container id -> compose project, for every running container of a compose project other than ours."""
    result = gate.run_docker(
        deps.docker,
        [
            "ps",
            "--no-trunc",
            "--filter",
            "status=running",
            "--filter",
            f"label={PROJECT_LABEL}",
            "--format",
            f'{{{{.ID}}}} {{{{.Label "{PROJECT_LABEL}"}}}}',
        ],
    )
    if result.rc != 0:
        return None
    found = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] != own_project:
            found[parts[0]] = parts[1]
    return found


def _one_line(text: str, width: int = 300) -> str:
    return gate.ascii_safe(" ".join(text.split()))[-width:]


def _capped(reasons: list[str]) -> list[str]:
    if len(reasons) <= MAX_REASONS:
        return reasons
    return [*reasons[:MAX_REASONS], f"and {len(reasons) - MAX_REASONS} more"]


def _spread(values: Sequence[float | None]) -> dict[str, float] | None:
    ordered = sorted(value for value in values if value is not None)
    if not ordered:
        return None
    return {
        "p50": round(ordered[(len(ordered) - 1) // 2], 4),
        "p95": round(adv.percentile_95(ordered), 4),
        "max": round(ordered[-1], 4),
    }


class _Invoker:
    """The client ``fleet_live_smoke.fact_result`` expects, over one adversarial_suite MCP session."""

    def __init__(self, session: adv.McpSession) -> None:
        self.session = session
        self.last: adv.Outcome | None = None

    def invoke(self, name: str, arguments: dict[str, Any]) -> Any:
        self.last = self.session.call_tool(name, arguments)
        if self.last.kind != "ok":
            raise RuntimeError(f"{self.last.kind}: {self.last.detail}")
        return self.last.value


@dataclass(frozen=True)
class Endpoint:
    """One side of the proof: the gateway on loopback (``local``) or the tunnel's URL (``public``)."""

    scope: str
    base: str

    def url(self, prefix: str) -> str:
        return self.base.rstrip("/") + prefix

    def pilot_url(self, pilot: str) -> str:
        """The pilot's ``/demo/{family}-{platform}`` base; ``/mcp`` is appended by the MCP client."""
        return self.url(render.public_prefixes(pilot)[0])


Verdict = tuple[list[str], dict[str, Any]]  # the reasons it failed (empty: passed), and the evidence


# ---------------------------------------------------------------------------------------------------------------
# The proof
# ---------------------------------------------------------------------------------------------------------------


class Proof:
    def __init__(self, settings: Settings, deps: Deps, stack: Stack, image_id: str | None = None) -> None:
        self.settings, self.deps, self.stack, self.image_id = settings, deps, stack, image_id
        self.limits = settings.limits
        self.pacer = Pacer(self.limits.pace_rate, self.limits.pace_burst, deps.clock, deps.sleep)
        self.local: Endpoint | None = None
        self.public: Endpoint | None = None
        self.interrupted = False
        self.finished = False
        self.started_at = gate.utc_timestamp()
        self.bystanders_before: dict[str, str] | None = None
        self._facts: dict[str, smoke.Fact] = {}
        self.criteria: dict[str, dict[str, Any]] = {
            key: {
                "id": key,
                "scope": scope,
                "title": title,
                "status": NOT_RUN,
                "reasons": ["not reached"],
                "evidence": {},
            }
            for key, scope, title in CRITERIA
        }

    # -- the report ----------------------------------------------------------------------------------------------

    def verdict(self) -> str:
        statuses = [criterion["status"] for criterion in self.criteria.values()]
        if FAIL in statuses:
            return "FAIL"
        if self.finished and not self.interrupted and all(status == PASS for status in statuses):
            return "PASS"
        return "INCOMPLETE"

    def document(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "tool": "public_url_proof",
            "image": self.settings.image,
            "image_id": self.image_id,
            "project": self.stack.project,
            "cleanup_command": f"docker compose -p {self.stack.project} down --volumes --remove-orphans",
            "started_at": self.started_at,
            "written_at": gate.utc_timestamp(),
            "finished": self.finished,
            "interrupted": self.interrupted,
            "public_tunnel_requested": self.settings.open_tunnel,
            "public_tunnel_attempted": self.stack.tunnel_added,
            "public_url": self.public.base if self.public else None,
            "gateway": {
                "nginx_image": render.NGINX_IMAGE,
                "cloudflared_image": render.CLOUDFLARED_IMAGE,
                "requests_per_second_per_client": render.RATE_PER_CLIENT,
                "connections_per_client": render.CONNECTIONS_PER_CLIENT,
            },
            "pilots": self.settings.pilots,
            "latency_pilots": self.settings.latency_pilots,
            "adversarial_pilots": self.settings.adversarial_pilots,
            "criteria": list(self.criteria.values()),
            "verdict": self.verdict(),
        }

    def write(self) -> None:
        self.settings.report_dir.mkdir(parents=True, exist_ok=True)
        gate.write_json(self.settings.report_dir / REPORT_NAME, self.document())

    def record(self, key: str, reasons: list[str], evidence: dict[str, Any] | None = None) -> None:
        self.criteria[key].update(
            status=FAIL if reasons else PASS, reasons=_capped(reasons), evidence=evidence or {}
        )
        self.write()
        print(f"public_url_proof: {key}: {self.criteria[key]['status']}", file=sys.stderr, flush=True)

    def not_run(self, key: str, reason: str) -> None:
        self.criteria[key].update(status=NOT_RUN, reasons=[reason])

    def passed(self, key: str) -> bool:
        return self.criteria[key]["status"] == PASS

    def check(self, key: str, run: Callable[[], Verdict]) -> None:
        """One criterion. A crash is a failure; an interrupt leaves it ``not_run`` and stops the run."""
        try:
            reasons, evidence = run()
        except KeyboardInterrupt:
            self.not_run(key, "interrupted while this criterion was running")
            raise
        except Exception as exc:
            reasons = [f"the check crashed: {type(exc).__name__}: {_one_line(str(exc))}"]
            evidence = {}
        self.record(key, reasons, evidence)

    # -- transport ------------------------------------------------------------------------------------------------

    def send(self, method: str, url: str, **kwargs: Any) -> adv.Reply:
        """One paced request of this script's own."""
        self.pacer.wait()
        kwargs.setdefault("timeout", self.limits.request_timeout_s)
        return self.deps.send(method, url, **kwargs)

    @contextlib.contextmanager
    def transport(self) -> Iterator[list[adv.Reply]]:
        """Run adversarial_suite's own MCP client over this script's paced http/https transport, keeping each
        reply (for its headers and phase timings). The original transport is always put back."""
        replies: list[adv.Reply] = []

        def send(method: str, url: str, **kwargs: Any) -> adv.Reply:
            reply = self.send(method, url, **kwargs)
            replies.append(reply)
            return reply

        original = adv.http_request
        adv.http_request = send
        try:
            yield replies
        finally:
            adv.http_request = original

    def session(self, url: str) -> adv.McpSession:
        timeout = self.limits.request_timeout_s
        session = adv.McpSession(url, adv.Limits(protocol_timeout_s=timeout, tool_timeout_s=timeout / 2))
        session.open()
        return session

    def symbol_fact(self, pilot: str) -> smoke.Fact:
        """The pilot's ``get_symbol`` fact from its committed fixture (``fleet_live_smoke``'s own plan)."""
        if pilot not in self._facts:
            key = pilot.replace("/", "_")
            path = self.settings.fixtures / key / "api_surface.json"
            plan = smoke.build_plan(key, json.loads(path.read_text(encoding="utf-8")))
            found = [fact for fact in plan.facts if fact.tool == "get_symbol"]
            if not found:
                raise LookupError(
                    f"{pilot}: the fixture yields no get_symbol fact: {'; '.join(plan.reasons)}"
                )
            self._facts[pilot] = found[0]
        return self._facts[pilot]

    # -- the stack ------------------------------------------------------------------------------------------------

    def check_stack(self) -> Verdict:
        stack, limits = self.stack, self.limits
        evidence: dict[str, Any] = {"project": stack.project}
        stale = render.stale_files(self.settings.pilots)
        if stale:
            return [f"the committed gateway files differ from what pilots.txt renders: {stale}"], evidence
        images = stack.compose("config", "--images")
        if images.rc != 0:
            return [f"docker compose config failed: {_one_line(images.stderr)}"], evidence
        expected = sorted([self.settings.image] * len(self.settings.pilots) + [render.NGINX_IMAGE])
        if sorted(images.stdout.split()) != expected:
            # An exported FOSS_MCP_PROOF_IMAGE would override --image: never prove a different image.
            return [
                f"compose would not run exactly {self.settings.image} behind the pinned gateway"
            ], evidence
        before = stack.resources()
        if before is None:
            return ["docker could not list this project's resources"], evidence
        if any(before.values()):
            return [f"resources of project {stack.project} already exist; this run did not create them"], (
                evidence
            )
        started = self.deps.clock()
        stack.up_attempted = True
        up = stack.compose(
            "up",
            "-d",
            "--wait",
            "--wait-timeout",
            str(int(limits.ready_timeout_s)),
            timeout=limits.ready_timeout_s + 120,
        )
        evidence["up_seconds"] = round(self.deps.clock() - started, 1)
        if up.rc != 0:
            return [f"docker compose up failed (exit {up.rc}): {_one_line(up.stderr, 600)}"], evidence
        mapped = stack.compose("port", "gateway", "8080")
        port = gate.host_port(mapped.stdout) if mapped.rc == 0 else None
        if port is None:
            return ["the gateway publishes no loopback port"], evidence
        base = f"http://127.0.0.1:{port}"
        deadline = self.deps.clock() + limits.gateway_wait_s
        while True:
            reply = self.send("GET", f"{base}/", timeout=5.0)
            if reply.status == 404:
                break
            if self.deps.clock() >= deadline:
                return [
                    f"the gateway did not answer 404 on / (last: {reply.status or reply.error})"
                ], evidence
            self.deps.sleep(limits.poll_s)
        self.local = Endpoint("local", base)
        evidence.update(gateway=base, pilot_containers=len(self.settings.pilots))
        return [], evidence

    # -- the checks, shared by both endpoints ---------------------------------------------------------------------

    def private_requests(self) -> list[tuple[str, str]]:
        """Requests the gateway must refuse."""
        pilots = self.settings.pilots
        requests = [
            ("GET", prefix + suffix)
            for pilot in pilots
            for prefix in render.public_prefixes(pilot)
            for suffix in PRIVATE_SUFFIXES
        ]
        first = render.public_prefixes(pilots[0])[0]
        family = pilots[0].split("/")[0]
        requests += [
            ("GET", path)
            for path in (
                "/",
                "/mcp",
                "/metrics",
                "/readyz",
                "/healthz",
                "/demo",
                "/demo/",
                f"/demo/{family}/mcp",
                "/demo/nosuch-pilot/mcp",
                first,
                f"{first}/",
                f"{first}/mcp/",
                f"{first}/MCP",
                f"{first}/mcp/../metrics",
                f"{first}/mcp/%2e%2e/readyz",
                f"{first}/mcp/..%2fmetrics",
                f"{first}/%6detrics",
                f"/{first}/metrics",
            )
        ]
        requests += [(method, f"{first}/mcp") for method in ("PUT", "PATCH", "OPTIONS")]
        return requests

    def check_paths(self, endpoint: Endpoint) -> Verdict:
        reasons: list[str] = []
        evidence: dict[str, Any] = {}
        if endpoint.scope == "local":
            tested = self.stack.compose("exec", "-T", "gateway", "nginx", "-t")
            evidence["nginx_t_exit"] = tested.rc
            if tested.rc != 0:
                reasons.append(f"nginx -t failed in the gateway: {_one_line(tested.stderr)}")
        refused: dict[str, int] = {}
        private = self.private_requests()
        for method, path in private:
            reply = self.send(method, endpoint.url(path))
            if reply.error is not None:
                reasons.append(f"{method} {path}: no answer, so not shown to be refused ({reply.error})")
            elif reply.status not in (400, 403, 404, 405):
                reasons.append(f"{method} {path} is not refused: HTTP {reply.status}")
            else:
                refused[str(reply.status)] = refused.get(str(reply.status), 0) + 1
            if len(reasons) > MAX_REASONS:
                reasons.append("stopped probing after too many failures")
                return reasons, evidence
        evidence.update(private_requests=len(private), refused_by_status=refused)
        routed = 0
        for pilot in self.settings.pilots:
            for prefix in render.public_prefixes(pilot):
                try:
                    with self.transport():
                        outcome = self.session(endpoint.url(prefix)).call_tool("report_index_freshness", {})
                except adv.SessionError as exc:
                    reasons.append(f"{prefix}/mcp does not answer: {exc}")
                else:
                    value = outcome.value if isinstance(outcome.value, dict) else {}
                    scope = value.get("scope") or {}
                    served = f"{scope.get('family')}/{scope.get('platform')}"
                    if served == pilot:
                        routed += 1
                    else:
                        reasons.append(
                            f"{prefix}/mcp should serve {pilot}, got {served} ({outcome.kind} {outcome.detail})"
                        )
                if len(reasons) > MAX_REASONS:
                    reasons.append("stopped probing after too many failures")
                    return reasons, evidence
        evidence["allowed_prefixes_routed"] = routed
        return reasons, evidence

    def check_content(self, endpoint: Endpoint) -> Verdict:
        reasons: list[str] = []
        answers: dict[str, str] = {}
        for pilot in self.settings.pilots:
            try:
                fact = self.symbol_fact(pilot)
                for prefix in render.public_prefixes(pilot)[:2]:  # both /demo forms
                    with self.transport():
                        outcome = smoke.fact_result(_Invoker(self.session(endpoint.url(prefix))), fact)
                    if outcome["status"] != PASS:
                        reasons.append(f"{pilot} at {prefix}: {_one_line(outcome['reason'])}")
                        break
                else:
                    answers[pilot] = str(fact.arguments.get("fqn"))
            except (adv.SessionError, LookupError, OSError, ValueError) as exc:
                reasons.append(f"{pilot}: {type(exc).__name__}: {_one_line(str(exc))}")
        total = len(self.settings.pilots)
        if len(answers) != total and not reasons:
            reasons.append(f"only {len(answers)} of {total} pilots answered")
        return reasons, {"pilots": total, "answered": len(answers), "symbols_asked": answers}

    def check_latency(self, endpoint: Endpoint) -> Verdict:
        reasons: list[str] = []
        measured: dict[str, Any] = {}
        pilots = self.settings.latency_pilots
        if len(pilots) < MIN_LATENCY_PILOTS or not set(REQUIRED_LATENCY_PILOTS) <= set(pilots):
            reasons.append(f"the latency pilots must be at least {MIN_LATENCY_PILOTS} and include the four")
        for pilot in pilots:
            try:
                found, numbers = self._measure(endpoint, pilot)
            except (adv.SessionError, LookupError, OSError, ValueError) as exc:
                found, numbers = [f"{type(exc).__name__}: {_one_line(str(exc))}"], {}
            reasons += [f"{pilot}: {reason}" for reason in found]
            measured[pilot] = numbers
        rule = {
            "calls_per_pilot": self.limits.latency_calls,
            "p95_allowed": f"max({self.limits.p95_floor_s:g} s, {self.limits.baseline_factor:g} x warm median)",
            "max_below_s": self.limits.max_call_s,
        }
        return reasons, {"rule": rule, "pilots": measured}

    def _measure(self, endpoint: Endpoint, pilot: str) -> tuple[list[str], dict[str, Any]]:
        limits = self.limits
        fact = self.symbol_fact(pilot)
        reasons: list[str] = []
        warm: list[float] = []
        latencies: list[float] = []
        timings: list[dict[str, float | None]] = []
        errors: list[str] = []
        consecutive = 0
        with self.transport() as replies:
            invoker = _Invoker(self.session(endpoint.pilot_url(pilot)))
            for number in range(limits.warmup_calls + limits.latency_calls):
                outcome = smoke.fact_result(invoker, fact)
                reply = replies[-1]
                if outcome["status"] != PASS:
                    errors.append(_one_line(outcome["reason"], 160))
                    consecutive += 1
                else:
                    consecutive = 0
                if number < limits.warmup_calls:
                    warm.append(reply.elapsed)
                else:
                    latencies.append(reply.elapsed)
                    timings.append(getattr(reply, "phases", {}))
                if consecutive >= MAX_CONSECUTIVE_FAILURES:
                    reasons.append(f"stopped after {consecutive} failed calls in a row")
                    break
        if errors:
            reasons.append(f"{len(errors)} call(s) returned no real content; first: {errors[0]}")
        if len(latencies) < limits.latency_calls:
            reasons.append(f"only {len(latencies)} of {limits.latency_calls} calls were measured")
        p95, allowed, median = adv.latency_rule(latencies, warm, limits.p95_floor_s, limits.baseline_factor)
        slowest = max(latencies, default=0.0)
        if p95 > allowed:
            reasons.append(
                f"p95 {p95:.3f} s exceeds {allowed:.3f} s (warm median {median:.3f} s, floor "
                f"{limits.p95_floor_s:g} s)"
            )
        if slowest >= limits.max_call_s:
            reasons.append(f"the slowest call took {slowest:.3f} s, not less than {limits.max_call_s:g} s")
        phases = {
            name: _spread([timing.get(name) for timing in timings])
            for name in ("dns", "connect", "tls", "ttfb")
        }
        numbers = {
            "calls": len(latencies),
            "errors": len(errors),
            "warm_median_s": round(median, 4),
            "p95_s": round(p95, 4),
            "p95_allowed_s": round(allowed, 4),
            "max_s": round(slowest, 4),
            "phases_s": {**phases, "total": _spread(list(latencies))},
        }
        return reasons, numbers

    def check_stream(self, endpoint: Endpoint) -> Verdict:
        limits = self.limits
        pilot = self.settings.latency_pilots[0]
        reasons: list[str] = []
        with self.transport() as replies:
            session = self.session(endpoint.pilot_url(pilot))
            outcome = session.call_tool("report_index_freshness", {})
            answered_as = replies[-1].headers.get("content-type", "")
        if outcome.kind != "ok":
            reasons.append(f"the tool call over the stream failed: {outcome.kind}: {outcome.detail}")
        if not answered_as.startswith("text/event-stream"):
            reasons.append(f"the tool answer was not an event stream: {answered_as!r}")
        headers = {**session.headers, "Accept": "text/event-stream"}
        headers.pop("Content-Type", None)
        url = endpoint.pilot_url(pilot) + adv.MCP_PATH
        self.pacer.wait()
        stream = self.deps.open_stream(url, headers, open_timeout=limits.sse_open_s, hold_s=limits.sse_hold_s)
        if stream.error is not None:
            reasons.append(f"the event stream failed: {stream.error}")
        elif stream.status != 200 or not stream.content_type.startswith("text/event-stream"):
            reasons.append(f"GET did not open an event stream: HTTP {stream.status} {stream.content_type!r}")
        else:
            if stream.closed_early:
                reasons.append(f"the stream was closed after {stream.held_s:g} s of {limits.sse_hold_s:g} s")
            if len(stream.events_s) < limits.sse_pings:
                reasons.append(
                    f"{len(stream.events_s)} event line(s) arrived in {limits.sse_hold_s:g} s, expected at "
                    f"least {limits.sse_pings}: the stream is buffered or cut"
                )
            if stream.events_s and stream.events_s[0] > limits.sse_first_event_s:
                reasons.append(f"the first event arrived after {stream.events_s[0]:g} s: buffered")
        self.send("DELETE", url, headers=session.headers)
        evidence = {
            "pilot": pilot,
            "tool_answer_content_type": answered_as,
            "status": stream.status,
            "content_type": stream.content_type,
            "opened_s": None if stream.opened_s is None else round(stream.opened_s, 3),
            "event_arrivals_s": stream.events_s,
            "held_s": stream.held_s,
        }
        return reasons, evidence

    def check_adversarial(self, endpoint: Endpoint) -> Verdict:
        reasons: list[str] = []
        pilots: dict[str, Any] = {}
        root = self.settings.report_dir / f"adversarial-{self.stack.project}" / endpoint.scope
        if len(self.settings.adversarial_pilots) < MIN_ADVERSARIAL_PILOTS:
            reasons.append(f"fewer than {MIN_ADVERSARIAL_PILOTS} pilots were selected for the attacks")
        for pilot in self.settings.adversarial_pilots:
            directory = root / pilot.replace("/", "_")
            summary_path = directory / adv.SUMMARY_NAME
            summary_path.unlink(missing_ok=True)  # an earlier summary is never read as this run's
            shim = Shim(
                endpoint.pilot_url(pilot),
                lambda pilot=pilot: self.stack.pilot_ready(pilot),
                self.deps.send,
                self.limits.request_timeout_s,
                self.limits.attack_interval_s,
                self.deps.clock,
                self.deps.sleep,
            )
            with shim:
                code = self.deps.adversarial(
                    ["--url", shim.url, "--pilot", pilot, "--report-dir", str(directory)]
                )
            if code == adv.EXIT_INTERRUPTED:
                raise KeyboardInterrupt  # the suite catches Ctrl-C itself; the whole run must still stop
            found: list[str] = []
            statuses: dict[str, str] = {}
            try:
                summary = json.loads(summary_path.read_text(encoding="utf-8"))
                report = summary["pilots"][0]
                statuses = {name: data["status"] for name, data in report["scenarios"].items()}
                for name in URL_SCENARIOS:
                    if statuses.get(name) != PASS:
                        violations = (report["scenarios"].get(name) or {}).get("violations") or []
                        first = f": {violations[0]['case']}: {violations[0]['problem']}" if violations else ""
                        found.append(f"scenario {name} is {statuses.get(name, 'missing')}{first}")
                found += [
                    f"scenario {n} failed"
                    for n, s in statuses.items()
                    if s == FAIL and n not in URL_SCENARIOS
                ]
                found += [str(reason) for reason in report.get("reasons") or []]
                if code != 0 or summary.get("verdict") != "PASS":
                    found.append(f"adversarial_suite exit {code}, verdict {summary.get('verdict')}")
            except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
                found.append(f"adversarial_suite exit {code} left no usable summary ({type(exc).__name__})")
            if shim.rate_limited:
                found.append(
                    f"the gateway rate limited {shim.rate_limited} attack request(s): they never reached the server"
                )
            if not shim.forwarded:
                found.append("not one request was forwarded to the endpoint")
            reasons += [f"{pilot}: {_one_line(reason)}" for reason in found]
            pilots[pilot] = {
                "exit": code,
                "scenarios": statuses,
                "requests_forwarded": shim.forwarded,
                "rate_limited": shim.rate_limited,
                "transport_errors": len(shim.upstream_errors),
                "report_dir": str(directory),
            }
        return reasons, {"pilots": pilots, "not_attacked_in_url_mode": list(URL_MODE_SKIPS)}

    def check_limits(self, endpoint: Endpoint) -> Verdict:
        """Locally only: a public URL is not flooded."""
        limits = self.limits
        reasons: list[str] = []
        url = endpoint.pilot_url(self.settings.pilots[0]) + adv.MCP_PATH

        def probe(method: str = "GET") -> adv.Reply:
            return self.deps.send(method, url, timeout=limits.request_timeout_s)  # unpaced on purpose

        self.deps.sleep(limits.drain_s)
        # A PUT is counted by the rate limit and then refused by the gateway itself, so the burst goes as fast as
        # the gateway answers and does not depend on how fast a pilot does.
        started = self.deps.clock()
        with ThreadPoolExecutor(max_workers=limits.flood_threads) as pool:
            replies = list(pool.map(lambda _n: probe("PUT"), range(limits.flood_requests)))
        seconds = self.deps.clock() - started
        limited = sum(1 for reply in replies if reply.status == 429)
        answered = sum(1 for reply in replies if reply.error is None and reply.status != 429)
        if not limited:
            reasons.append(
                f"no 429 for {len(replies)} requests in {seconds:.1f} s: the rate limit did not act (it allows "
                f"{render.BURST_PER_CLIENT} at once, then {render.RATE_PER_CLIENT} a second)"
            )
        if not answered:
            reasons.append("every request of the burst was refused: the allowed burst was not served")
        self.deps.sleep(limits.drain_s)
        recovered = probe()
        if recovered.error is not None or recovered.status == 429:
            reasons.append(
                f"no recovery after the burst: HTTP {recovered.status} {recovered.error or ''}".strip()
            )
        held = self.deps.hold(url, limits.held_connections, limits.request_timeout_s)
        try:
            self.deps.sleep(limits.hold_settle_s)
            over = probe()
        finally:
            for connection in held:
                connection.close()
        if over.status != 429:
            reasons.append(
                f"with {len(held)} connections held, one more was not refused: HTTP {over.status} "
                f"{over.error or ''}".strip()
            )
        self.deps.sleep(limits.drain_s)
        after = probe()
        if after.error is not None or after.status == 429:
            reasons.append(f"no recovery after the held connections closed: HTTP {after.status}")
        evidence = {
            "burst": {
                "sent": len(replies),
                "refused_429": limited,
                "answered": answered,
                "seconds": round(seconds, 2),
            },
            "after_burst_status": recovered.status,
            "connections": {
                "held": len(held),
                "one_more_status": over.status,
                "after_status": after.status,
            },
        }
        return reasons, evidence

    # -- the tunnel -----------------------------------------------------------------------------------------------

    def check_tunnel(self) -> Verdict:
        stack, limits = self.stack, self.limits
        stack.tunnel_added = True  # before the command: a failed start may still leave a container
        self.write()
        up = stack.compose("up", "-d", "--no-deps", "tunnel", tunnel=True, timeout=limits.tunnel_wait_s)
        if up.rc != 0:
            return [f"the tunnel did not start (exit {up.rc}): {_one_line(up.stderr)}"], {}
        deadline = self.deps.clock() + limits.tunnel_wait_s
        url = None
        last = "no URL in the tunnel's log"
        while True:
            if url is None:
                logs = stack.compose("logs", "--no-color", "tunnel", tunnel=True)
                found = TUNNEL_URL.search(logs.stdout + logs.stderr)
                url = found.group(0) if found else None
                if url is not None:
                    self.deps.sleep(limits.tunnel_settle_s)
            if url is not None:
                target = Endpoint("public", url).pilot_url(self.settings.pilots[0])
                try:
                    with self.transport():
                        self.session(target)
                except adv.SessionError as exc:
                    last = f"{url} does not reach the gateway yet: {exc}"
                else:
                    self.public = Endpoint("public", url)
                    return [], {"url": url}
            if self.deps.clock() >= deadline:
                return [f"no working public URL within {limits.tunnel_wait_s:g} s: {last}"], {"url": url}
            self.deps.sleep(limits.poll_s)

    # -- teardown ----------------------------------------------------------------------------------------------

    def teardown(self) -> None:
        stack = self.stack
        if not stack.up_attempted:
            self.not_run("teardown", "this run started nothing")
            return

        def run() -> Verdict:
            down = stack.compose(
                "down",
                "--volumes",
                "--remove-orphans",
                "--timeout",
                "10",
                tunnel=stack.tunnel_added,
                timeout=600,
            )
            left = stack.resources()
            evidence: dict[str, Any] = {"compose_down_exit": down.rc}
            if left and any(left.values()):
                evidence["removed_by_label_afterwards"] = {k: len(v) for k, v in left.items()}
                for kind, verb in (
                    ("containers", ["rm", "-f"]),
                    ("networks", ["network", "rm"]),
                    ("volumes", ["volume", "rm"]),
                ):
                    if left[kind]:
                        gate.run_docker(stack.deps.docker, [*verb, *left[kind]], timeout=300)
                left = stack.resources()
            if left is None:
                return ["docker could not confirm that nothing of this project is left"], evidence
            if any(left.values()):
                return [f"resources of project {stack.project} are still present: {left}"], evidence
            return [], evidence

        self.check("teardown", run)

    def check_bystanders(self) -> None:
        before = self.bystanders_before
        after = running_bystanders(self.deps, self.stack.project)
        if before is None or after is None:
            self.not_run("bystanders", "docker could not list the other projects' containers")
            return
        gone = sorted({before[key] for key in before if key not in after})
        reasons = (
            [f"containers of project(s) {', '.join(gone)} ran before this run and do not now"] if gone else []
        )
        self.record("bystanders", reasons, {"running_before": len(before)})

    # -- the run ----------------------------------------------------------------------------------------------

    def _checks(self, endpoint: Endpoint) -> list[tuple[str, Callable[[], Verdict]]]:
        runs = [
            ("gateway_paths", self.check_paths),
            ("all_pilots_answer", self.check_content),
            ("latency", self.check_latency),
            ("sse_stream", self.check_stream),
            ("adversarial", self.check_adversarial),
        ]
        if endpoint.scope == "local":
            runs.append(("gateway_limits", self.check_limits))
        return [(f"{name}.{endpoint.scope}", lambda run=run: run(endpoint)) for name, run in runs]

    def _local_phase(self) -> None:
        self.check("stack", self.check_stack)
        if not self.passed("stack") or self.local is None:
            for key, scope, _title in CRITERIA:
                if scope == "local" and key != "stack":
                    self.not_run(key, "the stack did not start")
            return
        for key, run in self._checks(self.local):
            self.check(key, run)

    def _unproven(self) -> list[str]:
        """Why the stack may not be published yet; empty when every gate passed."""
        unproven = [key for key in TUNNEL_GATES if not self.passed(key)]
        attacked = self.criteria["adversarial.local"]["evidence"].get("pilots") or {}
        for pilot in self.settings.adversarial_pilots:
            statuses = (attacked.get(pilot) or {}).get("scenarios") or {}
            unsafe = [name for name in SAFETY_SCENARIOS if statuses.get(name) != PASS]
            if unsafe:
                unproven.append(f"adversarial.local ({pilot}: {', '.join(unsafe)})")
        return unproven

    def _public_phase(self) -> None:
        keys = [key for key, scope, _title in CRITERIA if scope == "public"]
        if not self.settings.open_tunnel:
            for key in keys:
                self.not_run(key, "--open-public-tunnel was not given: nothing was published")
            return
        blocking = self._unproven()
        if blocking:
            for key in keys:
                self.not_run(
                    key,
                    f"the tunnel was not opened: {', '.join(blocking)} did not pass locally, and an unproven "
                    "gateway is not published",
                )
            return
        self.check("tunnel", self.check_tunnel)
        if not self.passed("tunnel") or self.public is None:
            for key in keys:
                if key != "tunnel":
                    self.not_run(key, "the public URL never worked")
            return
        for key, run in self._checks(self.public):
            self.check(key, run)

    def run(self) -> int:
        self.write()  # replaces any earlier report before anything starts
        try:
            self.bystanders_before = running_bystanders(self.deps, self.stack.project)
            self._local_phase()
            self._public_phase()
        except KeyboardInterrupt:
            self.interrupted = True
            for criterion in self.criteria.values():
                if criterion["reasons"] == ["not reached"]:
                    criterion["reasons"] = ["the run was interrupted before this criterion"]
        finally:
            # A second Ctrl-C (or terminate) must not stop the teardown half way.
            with _signals(("SIGINT", "SIGTERM", "SIGBREAK"), signal.SIG_IGN):
                self.teardown()
                self.check_bystanders()
                self.finished = True
                self.write()
        if self.interrupted:
            return EXIT_INTERRUPTED
        return {"PASS": EXIT_PASS, "FAIL": EXIT_FAILED}.get(self.verdict(), EXIT_INCOMPLETE)


@contextlib.contextmanager
def _signals(names: tuple[str, ...], handler: Any) -> Iterator[None]:
    """*handler* for the named signals this platform has, for the length of the block (main thread only)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    numbers = [getattr(signal, name) for name in names if hasattr(signal, name)]
    previous = {number: signal.signal(number, handler) for number in numbers}
    try:
        yield
    finally:
        for number, old in previous.items():
            signal.signal(number, old)


def _raise_interrupt(_signum: int, _frame: Any) -> None:
    raise KeyboardInterrupt


# ---------------------------------------------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------------------------------------------


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prove through a temporary public URL that the release image serves real content.",
    )
    parser.add_argument(
        "--image", required=True, help="image NAME:TAG to prove (an explicit tag, never latest)"
    )
    parser.add_argument(
        "--open-public-tunnel",
        action="store_true",
        help="PUBLISH the stack to the internet through a cloudflared quick tunnel; without it nothing is published",
    )
    parser.add_argument(
        "--latency-pilot",
        action="append",
        default=[],
        metavar="FAMILY/PLATFORM",
        help=f"latency pilot (repeatable, replaces the default {', '.join(DEFAULT_LATENCY_PILOTS)}; at least "
        f"{MIN_LATENCY_PILOTS}, including {', '.join(REQUIRED_LATENCY_PILOTS)})",
    )
    parser.add_argument(
        "--adversarial-pilot",
        action="append",
        default=[],
        metavar="FAMILY/PLATFORM",
        help=f"pilot to attack (repeatable, at least {MIN_ADVERSARIAL_PILOTS}; default "
        f"{', '.join(adv.DEFAULT_PILOTS)})",
    )
    parser.add_argument("--fixtures", type=Path, default=gate.DEFAULT_FIXTURES, help="fixtures root")
    parser.add_argument(
        "--report-dir", type=Path, default=DEFAULT_REPORT_DIR, help=f"where {REPORT_NAME} is written"
    )
    parser.add_argument(
        "--ready-timeout",
        type=gate._positive_float,
        default=Limits.ready_timeout_s,
        help="seconds to wait for every container to become healthy",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the docker commands and run nothing")
    return parser.parse_args(argv)


def settings_from(args: argparse.Namespace, limits: Limits) -> Settings:
    try:
        gate.validate_image(args.image)
        pilots = render.load_pilots()
        declared = {f"{pilot['family']}/{pilot['platform']}" for pilot in chart.load_pilots()}
    except (gate.Refused, OSError, ValueError) as exc:
        raise Refused(str(exc)) from exc
    if set(pilots) != declared:
        raise Refused(
            "infra/hosting/pilots.txt and the chart name different pilots: "
            f"{sorted(set(pilots) ^ declared)}. Nothing was run."
        )
    latency = list(dict.fromkeys(args.latency_pilot or DEFAULT_LATENCY_PILOTS))
    attacked = list(dict.fromkeys(args.adversarial_pilot or adv.DEFAULT_PILOTS))
    unknown = sorted({*latency, *attacked} - set(pilots))
    if unknown:
        raise Refused(f"unknown pilot(s): {', '.join(unknown)}. Nothing was run.")
    missing = [pilot for pilot in REQUIRED_LATENCY_PILOTS if pilot not in latency]
    if missing or len(latency) < MIN_LATENCY_PILOTS:
        raise Refused(
            f"--latency-pilot needs at least {MIN_LATENCY_PILOTS} pilots including "
            f"{', '.join(REQUIRED_LATENCY_PILOTS)}. Nothing was run."
        )
    if len(attacked) < MIN_ADVERSARIAL_PILOTS:
        raise Refused(f"--adversarial-pilot needs at least {MIN_ADVERSARIAL_PILOTS} pilots. Nothing was run.")
    return Settings(
        image=args.image,
        open_tunnel=args.open_public_tunnel,
        pilots=pilots,
        latency_pilots=latency,
        adversarial_pilots=attacked,
        fixtures=args.fixtures,
        report_dir=args.report_dir,
        limits=replace(limits, ready_timeout_s=args.ready_timeout),
    )


def print_dry_run(settings: Settings, stack: Stack) -> None:
    commands = [
        stack.command("config", "--images"),
        stack.command("up", "-d", "--wait"),
        stack.command("port", "gateway", "8080"),
    ]
    if settings.open_tunnel:
        print("# the next command would PUBLISH the stack to the internet")
        commands.append(stack.command("up", "-d", "--no-deps", "tunnel", tunnel=True))
    commands.append(stack.command("down", "--volumes", "--remove-orphans", tunnel=settings.open_tunnel))
    for command in commands:
        print(shlex.join(["docker", *command]))
    print("public_url_proof: dry run; nothing was run and nothing was written.", file=sys.stderr)


def main(argv: list[str] | None = None, deps: Deps | None = None, limits: Limits | None = None) -> int:
    deps = deps or Deps()
    args = parse_args(argv)
    try:
        settings = settings_from(args, limits or Limits())
    except Refused as exc:
        print(f"public_url_proof: {exc}", file=sys.stderr)
        return EXIT_REFUSED
    project = PROJECT_PREFIX + (deps.docker.run_id or uuid.uuid4().hex[:8])
    with tempfile.TemporaryDirectory(prefix="foss-mcp-proof-") as scratch:
        env_file = Path(scratch) / "proof.env"
        stack = Stack(deps, project, env_file)
        if args.dry_run:
            print_dry_run(settings, stack)
            return 0
        env_file.write_text(f"{render.IMAGE_ENV}={settings.image}\n", encoding="utf-8", newline="\n")
        try:
            image_id, _size = gate.inspect_image(deps.docker, settings.image)
        except gate.Refused as exc:
            print(f"public_url_proof: {exc}", file=sys.stderr)
            return EXIT_REFUSED
        proof = Proof(settings, deps, stack, image_id)
        print(
            f"public_url_proof: project {project}; report {settings.report_dir / REPORT_NAME}",
            file=sys.stderr,
            flush=True,
        )
        if settings.open_tunnel:
            print(
                "public_url_proof: --open-public-tunnel: if the local gates pass, the stack WILL BE PUBLIC. "
                f"If this process is killed, run: docker compose -p {project} down --volumes --remove-orphans",
                file=sys.stderr,
                flush=True,
            )
        # SIGTERM (and Ctrl-Break on Windows) tears the stack down like Ctrl-C does.
        with _signals(("SIGTERM", "SIGBREAK"), _raise_interrupt):
            code = proof.run()
    for criterion in proof.criteria.values():
        print(f"{criterion['id']:<26} {criterion['status'].upper()}")
        if criterion["status"] != PASS:
            for reason in criterion["reasons"][:5]:
                print(f"    {gate.ascii_safe(reason)}")
    print(f"verdict: {proof.verdict()}; report: {settings.report_dir / REPORT_NAME}")
    return code


if __name__ == "__main__":
    sys.exit(main())
