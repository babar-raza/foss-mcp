"""G3/TC-899 (REQ-G3-018): scripts/release/public_url_proof.py, offline.

docker, the gateway, the tunnel, the event stream and the held connections are fakes injected through
``public_url_proof.Deps``; time is a fake clock. The transport, the event-stream reader and the loopback
forwarder are exercised against small real servers on 127.0.0.1. Nothing is published, no container is started
and no name outside this host is resolved.
"""

from __future__ import annotations

import http.client
import json
import subprocess
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
sys.path.insert(0, str(RELEASE_DIR))

import adversarial_suite as adv  # noqa: E402
import public_url_proof as proof  # noqa: E402

IMAGE = "foss-mcp-serving:rev-abc1234"
IMAGE_ID = "sha256:" + "ab12" * 16
RUN_ID = "unit1"
PROJECT = "foss-mcp-proof-unit1"
LOCAL = "http://127.0.0.1:50123"
PUBLIC = "https://quiet-river-stone-lake.trycloudflare.com"
PILOTS = proof.render.load_pilots()
CRITERION_IDS = [key for key, _scope, _title in proof.CRITERIA]
PUBLIC_IDS = [key for key, scope, _title in proof.CRITERIA if scope == "public"]
OTHER_RUNNING = {"c" * 64: "foss-mcp-hosting", "d" * 64: "hugo-pr-bot"}
# Most tests prove one behaviour and need no more than the default latency and attack pilots and two others; the
# tests that are about the whole fleet use ``fleet_world``.
SMALL_FLEET = sorted({*proof.DEFAULT_LATENCY_PILOTS, *adv.DEFAULT_PILOTS, "cells/go", "tex/python"})


# --- the fake world --------------------------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self._lock = threading.Lock()

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self.now += seconds


class FakeDocker:
    """``subprocess.run`` for the docker commands the proof issues, with one project's state."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.up = False
        self.tunnel_up = False
        self.preexisting: list[str] = []
        self.leftovers: list[str] = []  # survive `compose down`
        self.unremovable = False
        self.others = dict(OTHER_RUNNING)
        self.others_after_down: dict[str, str] | None = None
        self.images: list[str] | None = None
        self.up_exit = 0
        self.pilot_count = len(PILOTS)
        self.tunnel_log = f"INF https://api.trycloudflare.com\nINF |  {PUBLIC}  |\n"
        self.fail_nginx_t = False

    def __call__(self, cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert cmd[0] == "docker"
        self.commands.append(cmd[1:])
        code, out = self._answer(cmd[1:])
        return subprocess.CompletedProcess(cmd, code, out, "" if code == 0 else "boom")

    def _answer(self, args: list[str]) -> tuple[int, str]:
        if args[:2] == ["image", "inspect"]:
            return 0, IMAGE_ID if "{{.Id}}" in args else "1000"
        if args[0] == "compose":
            assert args[1:3] == ["-p", PROJECT], "every compose command is scoped to this run's project"
            verb = next(a for a in args[3:] if a in {"config", "up", "port", "exec", "logs", "down"})
            if verb == "config":
                images = self.images
                if images is None:
                    images = [IMAGE] * self.pilot_count + [proof.render.NGINX_IMAGE]
                return 0, "\n".join(images)
            if verb == "up":
                if args[-1] == "tunnel":
                    self.tunnel_up = True
                    return 0, ""
                self.up = True
                return self.up_exit, ""
            if verb == "port":
                return 0, "127.0.0.1:50123\n"
            if verb == "exec":
                return (1 if self.fail_nginx_t and "nginx" in args else 0), ""
            if verb == "logs":
                return 0, self.tunnel_log
            self.up = self.tunnel_up = False
            if self.others_after_down is not None:
                self.others = self.others_after_down
            return 0, ""
        selector = f"label={proof.PROJECT_LABEL}={PROJECT}"
        if args[0] == "ps" and selector in args:
            ids = self.preexisting + self.leftovers + (["own1", "own2"] if self.up else [])
            return 0, "\n".join(ids)
        if args[0] == "ps":
            return 0, "\n".join(f"{key} {project}" for key, project in self.others.items())
        if args[:2] in (["network", "ls"], ["volume", "ls"]):
            return 0, "net1" if self.up and args[0] == "network" else ""
        if args[:2] == ["rm", "-f"]:
            assert set(args[2:]) <= set(self.leftovers), "only this project's own leftovers are removed"
            if not self.unremovable:
                self.leftovers = []
            return 0, ""
        raise AssertionError(f"unexpected docker command: {args}")

    def verbs(self, verb: str) -> list[list[str]]:
        return [c for c in self.commands if c[0] == "compose" and verb in c]


class FakeGateway:
    """What the gateway and the pilots behind it answer, with its rate limit and connection cap."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.routes = {
            prefix + "/mcp": pilot for pilot in PILOTS for prefix in proof.render.public_prefixes(pilot)
        }
        self.requests: list[tuple[str, str]] = []
        self.leaked: set[str] = set()
        self.misrouted: dict[str, str] = {}
        self.empty: set[str] = set()
        self.rate_limit = True
        self.connection_cap = True
        self.held = 0
        self.tokens = float(proof.render.BURST_PER_CLIENT)
        self.refilled = clock.now
        self.elapsed: Callable[[str, str, int], float] = lambda scope, pilot, call: 0.05
        self.calls: dict[tuple[str, str], int] = {}
        self.sse_content_type = "text/event-stream"
        self._lock = threading.Lock()

    def send(
        self, method: str, url: str, *, body: bytes | None = None, headers: Any = None, timeout: float = 10.0
    ) -> adv.Reply:
        parts = urllib.parse.urlsplit(url)
        scope = "public" if parts.scheme == "https" else "local"
        with self._lock:
            self.requests.append((method, url))
            path = parts.path
            if path in self.leaked:
                return self.reply(200, "# HELP requests_total")
            pilot = self.routes.get(path)
            if pilot is None:
                return self.reply(404, "<html>404 Not Found</html>")
            self.tokens = min(
                float(proof.render.BURST_PER_CLIENT),
                self.tokens + (self.clock.now - self.refilled) * proof.render.RATE_PER_CLIENT,
            )
            self.refilled = self.clock.now
            if self.rate_limit:
                if self.tokens < 1:
                    return self.reply(429, "")
                self.tokens -= 1
            if self.connection_cap and self.held >= proof.render.CONNECTIONS_PER_CLIENT:
                return self.reply(429, "")
            if method not in ("GET", "POST", "DELETE"):
                return self.reply(403, "")
            if method != "POST":
                return self.reply(400, '{"jsonrpc":"2.0","id":null,"error":{"code":-32600}}')
            message = json.loads(body or b"{}")
            if message.get("method") == "initialize":
                return self.reply(200, self.rpc(message, {}), {"mcp-session-id": "s1"})
            if message.get("method") != "tools/call":
                return self.reply(202, "")
            served = self.misrouted.get(pilot, pilot)
            family, platform = served.split("/")
            name = message["params"]["name"]
            elapsed = 0.05
            if name == "report_index_freshness":
                value: dict[str, Any] = {"scope": {"family": family, "platform": platform}}
            else:
                call = self.calls.get((scope, pilot), 0)
                self.calls[(scope, pilot)] = call + 1
                elapsed = self.elapsed(scope, pilot, call)
                fqn = message["params"]["arguments"]["fqn"]
                value = {"raw_text": f"FQN: {fqn}"}
                if pilot in self.empty:
                    value = {"found": False, "reason": f"no symbol matches {fqn!r}"}
            document = self.rpc(message, {"structuredContent": {"result": value}})
            return self.reply(200, document, {"content-type": self.sse_content_type}, elapsed)

    @staticmethod
    def rpc(message: dict[str, Any], result: dict[str, Any]) -> str:
        return json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})

    @staticmethod
    def reply(status: int, body: str, headers: dict[str, str] | None = None, elapsed: float = 0.01) -> Any:
        phases = {"dns": 0.001, "connect": 0.002, "tls": 0.003, "ttfb": elapsed / 2}
        return proof.TimedReply(status, headers or {}, body, elapsed, phases=phases)


class Held:
    def __init__(self, gateway: FakeGateway) -> None:
        self.gateway = gateway
        gateway.held += 1

    def close(self) -> None:
        self.gateway.held -= 1


def write_fixtures(root: Path) -> Path:
    """One tiny api_surface.json per pilot: a single class, so each pilot has its own get_symbol query."""
    for pilot in PILOTS:
        directory = root / pilot.replace("/", "_")
        directory.mkdir(parents=True)
        name = "Thing" + pilot.replace("/", "").capitalize()
        entry = {"name": name, "kind": "class_declaration", "class_import": f"pkg.{name}"}
        entry["methods"] = [{"name": "run"}]
        (directory / "api_surface.json").write_text(json.dumps({"types": [entry]}), encoding="utf-8")
    return root


class World:
    def __init__(self, tmp_path: Path, fixtures: Path) -> None:
        self.clock = Clock()
        self.docker = FakeDocker()
        self.gateway = FakeGateway(self.clock)
        self.report_dir = tmp_path / "report"
        self.fixtures = fixtures
        self.stream = proof.StreamResult(200, "text/event-stream", 0.1, [15.0, 30.0], 35.0)
        self.streams: list[str] = []
        self.attacks: list[list[str]] = []
        self.attack_statuses = {name: "pass" for name in proof.URL_SCENARIOS} | {"restart": "skipped"}
        self.write_summary = True
        self.attack_requests = 1

    def open_stream(self, url: str, headers: Any, **_kwargs: Any) -> proof.StreamResult:
        self.streams.append(url)
        assert headers["Accept"] == "text/event-stream" and headers["Mcp-Session-Id"] == "s1"
        return self.stream

    def adversarial(self, argv: list[str]) -> int:
        self.attacks.append(argv)
        options = dict(zip(argv[::2], argv[1::2], strict=True))
        parts = urllib.parse.urlsplit(options["--url"])
        assert parts.scheme == "http" and parts.hostname == "127.0.0.1", "adversarial_suite needs plain http"
        for _ in range(self.attack_requests):
            connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=10)
            connection.request("GET", "/mcp")
            connection.getresponse().read()
            connection.close()
        status = "fail" if "fail" in self.attack_statuses.values() else "pass"
        if self.write_summary:
            scenarios = {
                name: {"status": state, "violations": []} for name, state in self.attack_statuses.items()
            }
            directory = Path(options["--report-dir"])
            directory.mkdir(parents=True, exist_ok=True)
            summary = {"verdict": status.upper(), "pilots": [{"scenarios": scenarios, "reasons": []}]}
            (directory / adv.SUMMARY_NAME).write_text(json.dumps(summary), encoding="utf-8")
        return 0 if status == "pass" else 1

    def deps(self) -> proof.Deps:
        return proof.Deps(
            docker=proof.gate.Deps(
                run=self.docker, sleep=self.clock.sleep, clock=self.clock.time, run_id=RUN_ID
            ),
            send=self.gateway.send,
            open_stream=self.open_stream,
            hold=lambda url, count, timeout: [Held(self.gateway) for _ in range(count)],
            adversarial=self.adversarial,
        )

    def argv(self, *flags: str) -> list[str]:
        paths = ["--fixtures", str(self.fixtures), "--report-dir", str(self.report_dir)]
        return ["--image", IMAGE, *paths, *flags]

    def judge(self, check: str) -> tuple[str, dict[str, Any]]:
        """One check method against the local gateway: its reasons joined (empty: passed) and its evidence."""
        deps = self.deps()
        settings = proof.settings_from(proof.parse_args(self.argv()), proof.Limits())
        stack = proof.Stack(deps, PROJECT, self.report_dir / "proof.env")
        found, evidence = getattr(proof.Proof(settings, deps, stack), check)(proof.Endpoint("local", LOCAL))
        return " | ".join(found), evidence

    def run(self, *flags: str) -> tuple[int, dict[str, Any]]:
        code = proof.main(self.argv(*flags), deps=self.deps())
        report = json.loads((self.report_dir / proof.REPORT_NAME).read_text(encoding="utf-8"))
        assert [c["id"] for c in report["criteria"]] == CRITERION_IDS, "every criterion, once, always"
        assert all(c["status"] == "pass" or c["reasons"] for c in report["criteria"])
        return code, report


@pytest.fixture(scope="module")
def fixtures_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return write_fixtures(tmp_path_factory.mktemp("fixtures"))


@pytest.fixture
def fleet_world(tmp_path: Path, fixtures_root: Path) -> World:
    """Every committed pilot, as a real run has them."""
    return World(tmp_path, fixtures_root)


@pytest.fixture
def world(tmp_path: Path, fixtures_root: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """A fleet of nine pilots."""
    declared = [p for p in proof.chart.load_pilots() if f"{p['family']}/{p['platform']}" in SMALL_FLEET]
    monkeypatch.setattr(proof.chart, "load_pilots", lambda *_args: declared)
    monkeypatch.setattr(proof.render, "load_pilots", lambda *_args: list(SMALL_FLEET))
    monkeypatch.setattr(proof.render, "stale_files", lambda _pilots: [])
    small = World(tmp_path, fixtures_root)
    small.docker.pilot_count = len(SMALL_FLEET)
    return small


def by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {criterion["id"]: criterion for criterion in report["criteria"]}


def reasons(report: dict[str, Any], key: str) -> str:
    return " | ".join(by_id(report)[key]["reasons"])


# --- the safety rule: nothing is published unless asked, and only a proven gateway -----------------------------


def test_without_the_flag_every_local_check_runs_and_nothing_is_published(world: World):
    transport = adv.http_request
    code, report = world.run()
    assert adv.http_request is transport, "adversarial_suite's own transport is put back"
    assert code == proof.EXIT_INCOMPLETE and report["verdict"] == "INCOMPLETE"
    found = by_id(report)
    for key in CRITERION_IDS:
        if key in PUBLIC_IDS:
            assert found[key]["status"] == "not_run", key
            assert "--open-public-tunnel was not given" in found[key]["reasons"][0]
        else:
            assert found[key]["status"] == "pass", (key, found[key]["reasons"])
    # The tunnel's definition never reaches docker, in any command, teardown included.
    assert not any("tunnel" in argument for command in world.docker.commands for argument in command)
    assert all(url.startswith("http://127.0.0.1:") for _method, url in world.gateway.requests)
    assert report["public_tunnel_attempted"] is False and report["public_url"] is None


def test_with_the_flag_and_a_good_stack_every_criterion_passes(fleet_world: World):
    world = fleet_world
    code, report = world.run("--open-public-tunnel")
    assert [c["status"] for c in report["criteria"]] == ["pass"] * len(CRITERION_IDS), report["criteria"]
    assert code == proof.EXIT_PASS and report["verdict"] == "PASS"
    assert report["public_url"] == PUBLIC and report["public_tunnel_attempted"] is True
    assert report["image"] == IMAGE and report["image_id"] == IMAGE_ID and report["project"] == PROJECT
    [tunnel_up] = [c for c in world.docker.verbs("up") if c[-1] == "tunnel"]
    assert str(proof.render.TUNNEL_FILE) in tunnel_up
    [down] = world.docker.verbs("down")
    assert str(proof.render.TUNNEL_FILE) in down and "--remove-orphans" in down
    assert world.docker.up is False and world.docker.tunnel_up is False
    # Both /demo forms of every pilot are queried through the public URL.
    asked = {urllib.parse.urlsplit(url).path for _m, url in world.gateway.requests if url.startswith(PUBLIC)}
    for pilot in PILOTS:
        for prefix in proof.render.public_prefixes(pilot):
            assert prefix + "/mcp" in asked
    assert len(world.attacks) == 6, "three pilots, local and public"
    assert [url.startswith(PUBLIC) for url in world.streams] == [False, True]
    # Nothing public happens before every local request has been made, and the public URL is never flooded.
    sides = [url.startswith("https://") for _method, url in world.gateway.requests]
    assert sides == sorted(sides)
    puts = [url for method, url in world.gateway.requests if method == "PUT" and url.startswith(PUBLIC)]
    assert len(puts) == 1, "the one refused-method probe, never the limit burst"
    # Every change docker was asked for is scoped to this run's own project.
    for command in world.docker.commands:
        if command[0] == "compose":
            assert command[1:3] == ["-p", PROJECT]
        else:
            assert command[0] in {"image", "ps", "network", "volume"}, command
            assert not {"rm", "up", "down", "stop", "kill", "prune"} & set(command)


def leak_metrics(world: World) -> None:
    world.gateway.leaked.add("/demo/pdf-net/metrics")


def no_rate_limit(world: World) -> None:
    world.gateway.rate_limit = False


def no_connection_cap(world: World) -> None:
    world.gateway.connection_cap = False


def unattacked(world: World) -> None:
    world.write_summary = False


def broken_stack(world: World) -> None:
    world.docker.up_exit = 1


@pytest.mark.parametrize(
    ("defect", "gate_id"),
    [
        (leak_metrics, "gateway_paths.local"),
        (no_rate_limit, "gateway_limits.local"),
        (no_connection_cap, "gateway_limits.local"),
        (unattacked, "adversarial.local"),
        (broken_stack, "stack"),
    ],
)
def test_a_failed_local_gate_keeps_the_stack_private(world: World, defect, gate_id: str):
    defect(world)
    code, report = world.run("--open-public-tunnel")
    assert code == proof.EXIT_FAILED and report["verdict"] == "FAIL"
    assert by_id(report)[gate_id]["status"] == "fail"
    assert not [c for c in world.docker.verbs("up") if c[-1] == "tunnel"]
    assert report["public_tunnel_attempted"] is False
    for key in PUBLIC_IDS:
        assert by_id(report)[key]["status"] == "not_run"
    assert by_id(report)["teardown"]["status"] == "pass" and world.docker.up is False


def test_a_slow_concurrency_scenario_fails_the_verdict_but_is_no_reason_to_stay_private(world: World):
    world.attack_statuses["concurrency"] = "fail"
    code, report = world.run("--open-public-tunnel")
    assert code == proof.EXIT_FAILED and report["verdict"] == "FAIL"
    assert by_id(report)["adversarial.local"]["status"] == "fail"
    assert by_id(report)["tunnel"]["status"] == "pass"
    assert by_id(report)["latency.public"]["status"] == "pass"


@pytest.mark.parametrize("scenario", ["protocol", "arguments", "isolation", "disclosure"])
def test_each_safety_scenario_keeps_the_stack_private(world: World, scenario: str):
    world.attack_statuses[scenario] = "fail"
    code, report = world.run("--open-public-tunnel")
    assert code == proof.EXIT_FAILED and report["public_tunnel_attempted"] is False
    assert scenario in reasons(report, "tunnel")
    assert not [c for c in world.docker.verbs("up") if c[-1] == "tunnel"]


def test_a_tunnel_that_gives_no_url_fails_and_leaves_the_public_criteria_not_run(world: World):
    world.docker.tunnel_log = "ERR failed to request https://api.trycloudflare.com/tunnel\n"
    code, report = world.run("--open-public-tunnel")
    assert code == proof.EXIT_FAILED
    assert "no working public URL" in reasons(report, "tunnel")
    assert by_id(report)["latency.public"]["status"] == "not_run"
    assert by_id(report)["teardown"]["status"] == "pass" and world.docker.tunnel_up is False


def test_only_a_quick_tunnel_name_is_taken_for_the_public_url():
    assert proof.TUNNEL_URL.search("see https://api.trycloudflare.com/tunnel") is None
    assert proof.TUNNEL_URL.search(f"|  {PUBLIC}  |").group(0) == PUBLIC
    assert proof.TUNNEL_URL.search("https://a-b.trycloudflare.com.evil.example") is not None


# --- each criterion is able to fail ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/metrics", "/demo/pdf/net/readyz", "/tex-python/healthz", "/demo/3d-net/mcp/%2e%2e/readyz"],
)
def test_a_reachable_private_path_fails_the_path_criterion(world: World, path: str):
    world.gateway.leaked.add(path)
    found, _evidence = world.judge("check_paths")
    assert f"GET {path} is not refused: HTTP 200" in found


def test_every_pilot_form_and_private_path_is_probed(fleet_world: World):
    found, evidence = fleet_world.judge("check_paths")
    assert found == ""
    assert evidence["allowed_prefixes_routed"] == 4 * len(PILOTS) == 128
    assert evidence["nginx_t_exit"] == 0
    asked = {urllib.parse.urlsplit(url).path for _m, url in fleet_world.gateway.requests}
    for pilot in PILOTS:
        for prefix in proof.render.public_prefixes(pilot):
            assert {prefix + "/metrics", prefix + "/readyz", prefix + "/healthz"} <= asked
    refused = {method for method, _url in fleet_world.gateway.requests}
    assert {"PUT", "PATCH", "OPTIONS"} <= refused


def test_a_form_routed_to_another_pilot_fails(world: World):
    world.gateway.misrouted["cells/go"] = "cells/rust"
    found, evidence = world.judge("check_paths")
    assert "should serve cells/go, got cells/rust" in found
    assert evidence["allowed_prefixes_routed"] == 4 * (len(SMALL_FLEET) - 1)


def test_an_invalid_gateway_config_fails(world: World):
    world.docker.fail_nginx_t = True
    found, _evidence = world.judge("check_paths")
    assert "nginx -t failed" in found


def test_a_pilot_with_an_empty_answer_fails_and_is_named(world: World):
    world.gateway.empty.add("tex/python")
    found, evidence = world.judge("check_content")
    assert "tex/python at /demo/tex-python" in found
    assert evidence["answered"] == len(SMALL_FLEET) - 1


def test_latency_measures_100_calls_on_each_of_six_pilots_with_every_phase(world: World):
    found, evidence = world.judge("check_latency")
    assert found == ""
    assert set(proof.REQUIRED_LATENCY_PILOTS) <= set(evidence["pilots"])
    assert len(evidence["pilots"]) == 6
    for numbers in evidence["pilots"].values():
        assert numbers["calls"] == 100 and numbers["errors"] == 0
        assert numbers["p95_allowed_s"] == 2.0 and numbers["max_s"] == 0.05
        assert set(numbers["phases_s"]) == {"dns", "connect", "tls", "ttfb", "total"}
        assert numbers["phases_s"]["tls"] == {"p50": 0.003, "p95": 0.003, "max": 0.003}


def slow_tail(seconds: float, every: int) -> Callable[[str, str, int], float]:
    def elapsed(_scope: str, pilot: str, call: int) -> float:
        # The first ten calls are the warm-up; the 100 measured ones follow.
        return seconds if pilot == "cells/net" and call >= 10 and call % every == 0 else 0.05

    return elapsed


@pytest.mark.parametrize(
    ("seconds", "every", "expected"),
    [
        (2.5, 10, "p95 2.500 s exceeds 2.000 s"),
        (10.0, 90, "the slowest call took 10.000 s"),
    ],
)
def test_a_slow_pilot_fails_the_latency_rule(world: World, seconds: float, every: int, expected: str):
    world.gateway.elapsed = slow_tail(seconds, every)
    found, _evidence = world.judge("check_latency")
    assert "cells/net:" in found and expected in found
    assert "3d/net:" not in found


def test_a_single_slow_call_under_the_ceiling_passes(world: World):
    world.gateway.elapsed = slow_tail(9.9, 90)
    found, evidence = world.judge("check_latency")
    assert found == "" and evidence["pilots"]["cells/net"]["max_s"] == 9.9


def test_the_allowed_p95_follows_eight_times_the_warm_median(world: World):
    world.gateway.elapsed = lambda _scope, _pilot, _call: 0.5  # warm median 0.5 s: 4 s are allowed
    found, evidence = world.judge("check_latency")
    assert found == "" and evidence["pilots"]["pdf/python"]["p95_allowed_s"] == 4.0


def test_a_dead_pilot_stops_the_latency_run_early_and_says_so(world: World):
    world.gateway.empty.add("3d/net")
    found, _evidence = world.judge("check_latency")
    assert "3d/net: stopped after 5 failed calls in a row" in found
    assert "only 0 of 100 calls were measured" in found


def test_a_good_event_stream_passes(world: World):
    found, evidence = world.judge("check_stream")
    assert found == "" and evidence["event_arrivals_s"] == [15.0, 30.0]


@pytest.mark.parametrize(
    ("stream", "expected"),
    [
        (proof.StreamResult(200, "text/event-stream", 0.1, [], 35.0), "buffered or cut"),
        (proof.StreamResult(200, "text/event-stream", 0.1, [15.0, 30.0], 31.0, True), "closed after 31 s"),
        (proof.StreamResult(200, "text/event-stream", 0.1, [34.0, 34.1], 35.0), "after 34 s: buffered"),
        (proof.StreamResult(200, "text/html", 0.1), "did not open an event stream"),
        (proof.StreamResult(error="TimeoutError (errno=None)"), "the event stream failed"),
    ],
)
def test_a_broken_event_stream_fails(world: World, stream: proof.StreamResult, expected: str):
    world.stream = stream
    found, _evidence = world.judge("check_stream")
    assert expected in found


def test_a_tool_answer_that_is_not_an_event_stream_fails(world: World):
    world.gateway.sse_content_type = "application/json"
    found, _evidence = world.judge("check_stream")
    assert "was not an event stream" in found


def test_adversarial_runs_the_suite_with_url_and_records_what_it_cannot_attack(world: World):
    found, evidence = world.judge("check_adversarial")
    assert found == ""
    assert [argv[argv.index("--pilot") + 1] for argv in world.attacks] == list(adv.DEFAULT_PILOTS)
    assert all(argv[0] == "--url" and "--image" not in argv for argv in world.attacks)
    assert len(evidence["not_attacked_in_url_mode"]) == 2
    for numbers in evidence["pilots"].values():
        assert numbers["scenarios"]["restart"] == "skipped" and numbers["requests_forwarded"] == 1
    forwarded = [url for _method, url in world.gateway.requests if url == f"{LOCAL}/demo/pdf-net/mcp"]
    assert forwarded, "the forwarder sends the attack to the pilot's public path"


def test_a_scenario_that_was_skipped_unexpectedly_fails(world: World):
    world.attack_statuses["isolation"] = "skipped"
    found, _evidence = world.judge("check_adversarial")
    assert "scenario isolation is skipped" in found


def test_a_missing_summary_is_a_failure_and_a_stale_one_is_never_read(world: World):
    stale = world.report_dir / f"adversarial-{PROJECT}" / "local" / "pdf_net" / adv.SUMMARY_NAME
    stale.parent.mkdir(parents=True)
    stale.write_text('{"verdict": "PASS", "pilots": [{"scenarios": {}}]}', encoding="utf-8")
    world.write_summary = False
    found, _evidence = world.judge("check_adversarial")
    assert "left no usable summary" in found
    assert not stale.exists()


def test_rate_limited_attacks_are_not_a_pass(world: World):
    original = world.gateway.send

    def limited(method: str, url: str, **kwargs: Any) -> adv.Reply:
        if url.endswith("/demo/pdf-net/mcp"):
            return FakeGateway.reply(429, "")
        return original(method, url, **kwargs)

    world.gateway.send = limited
    found, _evidence = world.judge("check_adversarial")
    assert "pdf/net: the gateway rate limited 1 attack request(s): they never reached the server" in found


def test_the_limit_probe_shows_both_limits_acting_and_recovering(world: World):
    found, evidence = world.judge("check_limits")
    assert found == ""
    assert evidence["burst"]["sent"] == 900 and evidence["burst"]["refused_429"] == 600
    assert evidence["connections"] == {"held": 64, "one_more_status": 429, "after_status": 400}
    assert world.gateway.held == 0, "every held connection is closed"


@pytest.mark.parametrize(
    ("defect", "expected"),
    [(no_rate_limit, "the rate limit did not act"), (no_connection_cap, "one more was not refused")],
)
def test_a_missing_limit_fails_the_limit_probe(world: World, defect, expected: str):
    defect(world)
    found, _evidence = world.judge("check_limits")
    assert expected in found


# --- the stack: its own project, torn down in every outcome ----------------------------------------------------


def test_resources_that_already_exist_are_never_touched(world: World):
    world.docker.preexisting = ["someone-elses"]
    code, report = world.run("--open-public-tunnel")
    assert code == proof.EXIT_FAILED
    assert "already exist" in reasons(report, "stack")
    assert not world.docker.verbs("up") and not world.docker.verbs("down")
    assert not [c for c in world.docker.commands if c[0] == "rm"]
    assert by_id(report)["teardown"]["status"] == "not_run"


def test_stale_gateway_files_are_never_started(world: World, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(proof.render, "stale_files", lambda _pilots: ["nginx.conf"])
    _code, report = world.run()
    assert "differ from what pilots.txt renders" in reasons(report, "stack")
    assert not world.docker.verbs("up")


def test_an_image_other_than_the_requested_one_is_never_started(world: World):
    world.docker.images = ["other:1"] * len(SMALL_FLEET) + [proof.render.NGINX_IMAGE]
    _code, report = world.run()
    assert "compose would not run exactly" in reasons(report, "stack")
    assert not world.docker.verbs("up")
    for key in CRITERION_IDS:
        if key.endswith(".local"):
            assert by_id(report)[key]["reasons"] == ["the stack did not start"]


def test_a_failed_start_is_still_torn_down(world: World):
    world.docker.up_exit = 1
    _code, report = world.run()
    assert "docker compose up failed" in reasons(report, "stack")
    assert world.docker.verbs("down") and by_id(report)["teardown"]["status"] == "pass"


@pytest.mark.parametrize("flags", [(), ("--open-public-tunnel",)])
def test_an_interrupt_tears_everything_down_and_is_not_a_pass(world: World, flags):
    def interrupted(url: str, headers: Any, **_kwargs: Any) -> proof.StreamResult:
        raise KeyboardInterrupt

    world.open_stream = interrupted
    code, report = world.run(*flags)
    assert code == proof.EXIT_INTERRUPTED and report["interrupted"] is True
    assert report["verdict"] == "INCOMPLETE"
    assert by_id(report)["sse_stream.local"]["status"] == "not_run"
    assert "interrupted" in reasons(report, "adversarial.local")
    assert by_id(report)["teardown"]["status"] == "pass" and world.docker.up is False
    assert not [c for c in world.docker.verbs("up") if c[-1] == "tunnel"]


def test_an_interrupt_the_attack_suite_caught_itself_still_stops_the_run(world: World):
    world.adversarial = lambda _argv: adv.EXIT_INTERRUPTED
    code, report = world.run("--open-public-tunnel")
    assert code == proof.EXIT_INTERRUPTED and report["interrupted"] is True
    assert by_id(report)["adversarial.local"]["status"] == "not_run"
    assert report["public_tunnel_attempted"] is False
    assert by_id(report)["teardown"]["status"] == "pass" and world.docker.up is False


def test_a_crashing_check_is_a_failure_not_a_silent_skip(world: World):
    def broken(url: str, count: int, timeout: float) -> list[Any]:
        raise RuntimeError("no sockets left")

    deps = world.deps()
    deps.hold = broken
    assert proof.main(world.argv(), deps=deps) == proof.EXIT_FAILED
    report = json.loads((world.report_dir / proof.REPORT_NAME).read_text(encoding="utf-8"))
    assert "the check crashed: RuntimeError: no sockets left" in reasons(report, "gateway_limits.local")
    assert by_id(report)["teardown"]["status"] == "pass"


def test_leftovers_of_this_project_are_removed_by_label(world: World):
    world.docker.leftovers = []
    original = world.docker._answer

    def answer(args: list[str]) -> tuple[int, str]:
        if "down" in args:
            world.docker.leftovers = ["orphan1"]
        return original(args)

    world.docker._answer = answer
    _code, report = world.run()
    assert ["rm", "-f", "orphan1"] in world.docker.commands
    assert by_id(report)["teardown"]["status"] == "pass"
    assert by_id(report)["teardown"]["evidence"]["removed_by_label_afterwards"]["containers"] == 1


def test_a_teardown_that_leaves_something_fails(world: World):
    original = world.docker._answer

    def answer(args: list[str]) -> tuple[int, str]:
        if "down" in args:
            world.docker.leftovers, world.docker.unremovable = ["stuck1"], True
        return original(args)

    world.docker._answer = answer
    code, report = world.run()
    assert code == proof.EXIT_FAILED and "still present" in reasons(report, "teardown")


def test_another_projects_container_that_stops_fails_the_bystander_criterion(world: World):
    world.docker.others_after_down = {"d" * 64: "hugo-pr-bot"}
    _code, report = world.run()
    assert "foss-mcp-hosting ran before this run and do not now" in reasons(report, "bystanders")


def test_the_report_is_written_before_the_tunnel_with_the_cleanup_command(world: World):
    seen: list[dict[str, Any]] = []
    original = world.docker._answer

    def answer(args: list[str]) -> tuple[int, str]:
        if args[-1] == "tunnel" and "up" in args:
            seen.append(json.loads((world.report_dir / proof.REPORT_NAME).read_text(encoding="utf-8")))
        return original(args)

    world.docker._answer = answer
    world.run("--open-public-tunnel")
    [before] = seen
    assert before["verdict"] == "INCOMPLETE" and before["public_tunnel_attempted"] is True
    assert before["cleanup_command"] == f"docker compose -p {PROJECT} down --volumes --remove-orphans"


# --- the command line ------------------------------------------------------------------------------------------


def never(*_args: Any, **_kwargs: Any) -> Any:
    raise AssertionError("nothing may run")


@pytest.mark.parametrize("flags", [(), ("--open-public-tunnel",)])
def test_a_dry_run_runs_nothing(flags, capsys: pytest.CaptureFixture[str]):
    deps = proof.Deps(docker=proof.gate.Deps(run=never, run_id=RUN_ID), send=never)
    assert proof.main(["--image", IMAGE, "--dry-run", *flags], deps=deps) == 0
    printed = capsys.readouterr().out
    assert f"docker compose -p {PROJECT}" in printed and "down" in printed
    assert ("compose.tunnel.yaml" in printed) is bool(flags)
    assert ("PUBLISH" in printed) is bool(flags)


@pytest.mark.parametrize(
    "argv",
    [
        ["--image", "foss-mcp-serving:latest"],
        ["--image", "foss-mcp-serving"],
        ["--image", IMAGE, *sum((["--latency-pilot", p] for p in proof.REQUIRED_LATENCY_PILOTS), [])],
        ["--image", IMAGE, *sum((["--latency-pilot", p] for p in PILOTS[:6]), [])],
        ["--image", IMAGE, "--adversarial-pilot", "pdf/net", "--adversarial-pilot", "pdf/java"],
        ["--image", IMAGE, *sum((["--adversarial-pilot", p] for p in ("pdf/net", "a/b", "pdf/go")), [])],
    ],
)
def test_a_request_that_would_weaken_the_proof_is_refused(argv: list[str]):
    deps = proof.Deps(docker=proof.gate.Deps(run=never), send=never)
    assert proof.main(argv, deps=deps) == proof.EXIT_REFUSED


def test_the_default_numbers_are_the_ones_the_card_fixes():
    limits = proof.Limits()
    assert (limits.latency_calls, limits.p95_floor_s, limits.baseline_factor, limits.max_call_s) == (
        100,
        2.0,
        8.0,
        10.0,
    )
    assert len(proof.DEFAULT_LATENCY_PILOTS) >= 6
    assert {"3d/net", "cells/net", "cells/python", "pdf/python"} <= set(proof.DEFAULT_LATENCY_PILOTS)
    assert len(adv.DEFAULT_PILOTS) >= 3
    # The script's own traffic stays inside the gateway's limits.
    assert limits.pace_rate < proof.render.RATE_PER_CLIENT
    assert limits.pace_burst < proof.render.BURST_PER_CLIENT
    assert limits.flood_threads < proof.render.CONNECTIONS_PER_CLIENT <= limits.held_connections


def test_every_committed_fixture_yields_the_query_the_proof_asks(world: World):
    for pilot in PILOTS:
        key = pilot.replace("/", "_")
        fixture = json.loads((proof.gate.DEFAULT_FIXTURES / key / "api_surface.json").read_text("utf-8"))
        plan = proof.smoke.build_plan(key, fixture)
        assert [f for f in plan.facts if f.tool == "get_symbol"], pilot


def test_the_attack_suite_is_run_with_an_empty_environment(monkeypatch: pytest.MonkeyPatch):
    seen: list[Any] = []
    monkeypatch.setattr(proof.adv, "main", lambda argv, deps: seen.append((argv, deps.environ)) or 0)
    monkeypatch.setenv(proof.gate.GATEWAY_ENV_NAMES[1], "not-to-be-read")
    assert proof.run_adversarial(["--url", "x"]) == 0
    assert seen == [(["--url", "x"], {})]


def test_the_pacer_lets_a_burst_through_and_then_holds_the_rate():
    clock = Clock()
    pacer = proof.Pacer(10, 5, clock.time, clock.sleep)
    for _ in range(5):
        pacer.wait()
    assert clock.now == 1000.0
    for _ in range(20):
        pacer.wait()
    assert clock.now == pytest.approx(1002.0)


# --- the real transport, stream reader and forwarder, against loopback servers ---------------------------------


class Upstream(BaseHTTPRequestHandler):
    seen: list[tuple[str, str, dict[str, str], bytes]] = []

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if len(body) < length:
            return  # the client hung up before its body arrived (the held connections)
        headers = {key.lower(): value for key, value in self.headers.items()}
        type(self).seen.append((self.command, self.path, headers, body))
        if self.path.endswith("/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for _ in range(int(headers.get("x-pings", "0"))):
                self.wfile.write(b": ping\r\n\r\n")
                self.wfile.flush()
                time.sleep(0.05)
            time.sleep(float(headers.get("x-linger", "0")))
            return
        status = 429 if self.path.endswith("/limited") else 201
        self.send_response(status)
        self.send_header("Mcp-Session-Id", "abc")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    do_GET = do_POST = do_DELETE = do_PUT = _handle

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def upstream() -> Iterator[str]:
    Upstream.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_the_transport_times_every_phase(upstream: str):
    reply = proof.timed_request("POST", f"{upstream}/a?b=1", body=b"xy", headers={"X-Q": "1"})
    assert (reply.status, reply.body, reply.error) == (201, "ok", None)
    assert reply.headers["mcp-session-id"] == "abc"
    assert all(reply.phases[name] >= 0 for name in ("dns", "connect", "ttfb"))
    assert reply.phases["tls"] is None, "plain http has no TLS phase"
    assert reply.elapsed >= reply.phases["connect"]
    [(method, path, headers, body)] = Upstream.seen
    assert (method, path, body, headers["x-q"]) == ("POST", "/a?b=1", b"xy", "1")
    assert headers["user-agent"] == proof.USER_AGENT


def test_the_transport_reports_a_failure_instead_of_raising():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    port = server.server_address[1]
    server.server_close()
    reply = proof.timed_request("GET", f"http://127.0.0.1:{port}/", timeout=3)
    assert reply.status is None and reply.error
    assert reply.phases["connect"] is None


def test_the_stream_reader_counts_pings_and_notices_an_early_close(upstream: str):
    closed = proof.open_event_stream(f"{upstream}/stream", {"X-Pings": "3"}, open_timeout=5, hold_s=5)
    assert closed.status == 200 and closed.content_type == "text/event-stream"
    assert len(closed.events_s) == 3 and closed.closed_early is True and closed.error is None
    held = proof.open_event_stream(
        f"{upstream}/stream", {"X-Pings": "2", "X-Linger": "2"}, open_timeout=5, hold_s=0.6
    )
    assert len(held.events_s) == 2 and held.closed_early is False and held.held_s >= 0.5


def test_the_forwarder_passes_the_request_through_unchanged(upstream: str):
    ready = [True]
    with proof.Shim(f"{upstream}/demo/pdf-net", lambda: ready[0], proof.timed_request, 10, 0.0) as shim:
        # No Content-Type and no Accept: the forwarder must not invent what an attack left out.
        sent = adv.http_request("POST", f"{shim.url}/mcp", body=b"{bad", headers={"Origin": "https://evil"})
        assert (sent.status, sent.body, sent.headers["mcp-session-id"]) == (201, "ok", "abc")
        big = adv.http_request("POST", f"{shim.url}/mcp", body=b"x" * (3 << 20))
        assert big.status == 201
        assert adv.http_request("GET", f"{shim.url}/readyz").status == 200
        ready[0] = False
        assert adv.http_request("GET", f"{shim.url}/readyz").status == 503
        assert adv.http_request("GET", f"{shim.url}/limited").status == 429
    assert [(m, p) for m, p, _h, _b in Upstream.seen] == [
        ("POST", "/demo/pdf-net/mcp"),
        ("POST", "/demo/pdf-net/mcp"),
        ("GET", "/demo/pdf-net/limited"),
    ], "/readyz is not public and is never forwarded"
    first = Upstream.seen[0]
    assert first[3] == b"{bad" and first[2]["origin"] == "https://evil"
    assert "content-type" not in first[2] and "accept" not in first[2]
    assert len(Upstream.seen[1][3]) == 3 << 20
    assert (shim.forwarded, shim.rate_limited, shim.upstream_errors) == (3, 1, [])


def forwarder(clock: Clock, send: Callable[..., adv.Reply]) -> tuple[proof.Shim, list[float]]:
    slept: list[float] = []

    def sleep(seconds: float) -> None:
        slept.append(round(seconds, 6))
        clock.sleep(seconds)

    return proof.Shim(PUBLIC, lambda: True, send, 10, 0.025, clock.time, sleep), slept


def test_sequential_attack_requests_are_spaced():
    shim, slept = forwarder(Clock(), lambda *_a, **_k: FakeGateway.reply(200, ""))
    for _ in range(5):
        shim.answer("POST", "/mcp", {}, b"{}")
    assert slept == [0.025] * 4 and shim.forwarded == 5


def test_overlapping_attack_requests_are_never_delayed():
    """The suite measures the latency of its concurrent sessions: the forwarder must add no wait to them."""
    release = threading.Event()
    arrived = threading.Semaphore(0)

    def send(*_args: Any, **_kwargs: Any) -> adv.Reply:
        arrived.release()
        assert release.wait(10)
        return FakeGateway.reply(200, "")

    shim, slept = forwarder(Clock(), send)
    threads = [threading.Thread(target=shim.answer, args=("POST", "/mcp", {}, b"{}")) for _ in range(20)]
    for thread in threads:
        thread.start()
    assert all(arrived.acquire(timeout=10) for _ in threads), "all twenty are in flight at once"
    release.set()
    for thread in threads:
        thread.join(10)
    assert slept == [] and shim.forwarded == 20


def test_the_gateway_burst_fits_the_attack_suites_concurrency_scenario():
    suite = adv.Limits()
    # Each session: initialize, the acknowledgement, then its calls; one warm-up call per tool comes first.
    burst = suite.sessions * (suite.calls_per_session + 2) + 20
    assert burst <= proof.render.BURST_PER_CLIENT <= proof.render.BURST_TOTAL
    assert suite.sessions < proof.render.CONNECTIONS_PER_CLIENT <= proof.render.CONNECTIONS_TOTAL
    # Sequential requests are slower than the gateway refills, so the burst is whole again before it is needed.
    assert 1 / proof.Limits().attack_interval_s < proof.render.RATE_PER_CLIENT <= proof.render.RATE_TOTAL


def test_held_connections_stay_open_until_closed(upstream: str):
    held = proof.hold_connections(f"{upstream}/mcp", 3, 5)
    assert len(held) == 3 and all(connection.sock is not None for connection in held)
    for connection in held:
        connection.close()
