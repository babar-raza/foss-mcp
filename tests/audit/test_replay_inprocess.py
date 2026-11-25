"""G3/TC-871 (REQ-G3-010): the permanent offline regression of the reported problems, and the replay runner.

(1) Every non-manual probe of tests/audit/probes runs through the real server over the committed
infra/demo-manifests (``scripts/audit/replay.py``, in-process). A probe whose disposition is not OPEN must MATCH:
that is the disposition of its ledger row still being true. An OPEN probe records a symptom; it must run, and it
may stop matching (the row is then a candidate to close, which is not a failure here).

(2) The runner really fails: a wrong expectation, an unknown tool, another pilot's scope, a tool error and an
unreachable pilot are shown to end MISMATCH or ERROR, with the documented exit codes.

(3) The image and URL modes, with a fake docker and a fake client (no docker, no network), plus the real live MCP
client driven against the real HTTP app in memory.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest
import yaml
from starlette.testclient import TestClient

from foss_mcp.indexing.gateway_embedding_provider import _API_KEY_ENV, _ENDPOINT_ENV

REPO_ROOT = Path(__file__).resolve().parents[2]
for _directory in (REPO_ROOT / "scripts" / "audit", REPO_ROOT / "infra"):
    if str(_directory) not in sys.path:
        sys.path.insert(0, str(_directory))

import replay  # noqa: E402

gate = replay.gate
DEMO_MANIFESTS = REPO_ROOT / "infra" / "demo-manifests"
PROBES = replay.load_probes(replay.DEFAULT_PROBES)
RUNNABLE = [probe for probe in PROBES if probe.tool is not None]


@pytest.fixture(scope="module")
def committed_run() -> replay.Replay:
    return replay.run_in_process(PROBES, DEMO_MANIFESTS)


# --------------------------------------------------------------------------- (1) the permanent regression


@pytest.mark.parametrize("probe", RUNNABLE, ids=lambda probe: probe.id)
def test_the_reported_problem_still_has_its_recorded_answer(
    probe: replay.Probe, committed_run: replay.Replay
):
    result = {r.id: r for r in committed_run.results}[probe.id]
    allowed = {replay.MATCH, replay.MISMATCH} if probe.disposition == replay.OPEN else {replay.MATCH}
    assert result.status in allowed, (
        f"{probe.id} ({probe.row}, {probe.pilot}, {probe.disposition}) {result.status}: "
        f"{list(result.failures)}\nserved: {result.excerpt}"
    )


def test_every_probe_has_a_verdict_and_every_pilot_answered(committed_run: replay.Replay):
    assert committed_run.unreachable == {}
    assert sorted(r.id for r in committed_run.results) == sorted(probe.id for probe in PROBES)
    manual = {probe.id for probe in PROBES if probe.tool is None}
    assert {r.id for r in committed_run.results if r.status == replay.MANUAL} == manual


def _main(tmp_path: Path, *argv: str, deps: Any = None) -> tuple[int, dict[str, Any] | None]:
    report_dir = tmp_path / "report"
    code = replay.main([*argv, "--report-dir", str(report_dir)], deps=deps)
    path = report_dir / replay.JSON_REPORT
    return code, json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def test_main_replays_in_process_prints_each_probe_and_hashes_deterministically(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], committed_run: replay.Replay
):
    mine = [probe for probe in PROBES if probe.pilot == "cells/cpp"]
    code, first = _main(tmp_path / "a", "--only", "cells_cpp")
    printed = capsys.readouterr().out.splitlines()
    _code, second = _main(tmp_path / "b", "--only", "cells/cpp")
    assert code == 0 and first is not None and second is not None
    assert first["mode"] == "in-process" and first["verdict"] == "PASS"
    assert first["probes"] == len(mine) > 0
    same_pilot = [r for r in committed_run.results if r.pilot == "cells/cpp"]
    status = {r.id: r.status for r in same_pilot}  # an OPEN row may have stopped matching
    for probe in mine:
        assert f"{probe.id} cells/cpp {probe.tool} {status[probe.id]}" in printed
    assert replay.MATCH in status.values()
    assert first["results_sha256"] == second["results_sha256"] == replay.results_hash(same_pilot)
    markdown = (tmp_path / "a" / "report" / replay.MARKDOWN_REPORT).read_text(encoding="utf-8")
    assert first["results_sha256"] in markdown and mine[0].id in markdown


def test_the_gateway_variables_are_unset_while_the_in_process_replay_asks(
    monkeypatch: pytest.MonkeyPatch,
):
    seen: list[tuple[str | None, str | None]] = []

    def spy(manifests_dir: Path) -> replay.Ask:
        def ask(pilot: str, probes: Any) -> tuple[frozenset[str], dict[str, replay.Answer]]:
            seen.append((os.environ.get(_ENDPOINT_ENV), os.environ.get(_API_KEY_ENV)))
            return frozenset(), {}

        return ask

    monkeypatch.setattr(replay, "in_process_ask", spy)
    monkeypatch.setenv(_ENDPOINT_ENV, "http://example.invalid")
    monkeypatch.setenv(_API_KEY_ENV, "not-a-real-key")
    replay.run_in_process(RUNNABLE[:1], DEMO_MANIFESTS)
    assert seen == [(None, None)]
    assert os.environ[_ENDPOINT_ENV] == "http://example.invalid"


# --------------------------------------------------------------------------- (2) the runner really fails


def _entry(
    identifier: str,
    expect: Mapping[str, Any],
    *,
    disposition: str = "FIXED",
    pilot: str = "cells/cpp",
    tool: str = "report_index_freshness",
    args: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": identifier,
        "row": "RD2-057",
        "pilot": pilot,
        "disposition": disposition,
        "probe": {"tool": tool, "args": dict(args or {})},
        "expect": dict(expect),
        "evidence": "test",
    }


def _write_probes(directory: Path, entries: list[dict[str, Any]]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "t.yaml").write_text(yaml.safe_dump(entries), encoding="utf-8")
    return directory


ABSENT = {"result_contains": ["no served answer ever says this"]}


def test_a_wrong_expectation_on_a_dispositioned_row_fails_the_run(tmp_path: Path):
    probes = _write_probes(
        tmp_path / "p",
        [
            _entry("T-GOOD", {"result_contains": ["index_ahead_of_package"]}),
            _entry("T-BAD", ABSENT),
        ],
    )
    code, report = _main(tmp_path, "--probes", str(probes))
    assert code == 1 and report is not None
    assert report["verdict"] == "FAIL" and report["failing"] == ["T-BAD"]
    statuses = {r["id"]: r["status"] for r in report["results"]}
    assert statuses == {"T-GOOD": "MATCH", "T-BAD": "MISMATCH"}


def test_an_open_row_that_no_longer_matches_is_reported_but_does_not_fail(tmp_path: Path):
    probes = _write_probes(tmp_path / "p", [_entry("T-OPEN", ABSENT, disposition="OPEN")])
    code, report = _main(tmp_path, "--probes", str(probes))
    assert code == 0 and report is not None
    assert report["open_not_matching"] == ["T-OPEN"] and report["failing"] == []


def test_a_manual_probe_is_listed_and_never_called(tmp_path: Path):
    manual = _entry("T-MANUAL", {"found": True}, pilot="nowhere/none")
    del manual["expect"]
    manual["probe"] = {"manual": True, "reason": "needs a compiler"}
    probes = _write_probes(tmp_path / "p", [manual])
    code, report = _main(tmp_path, "--probes", str(probes))
    assert code == 0 and report is not None
    assert report["totals"] == {"MATCH": 0, "MISMATCH": 0, "ERROR": 0, "MANUAL": 1}
    assert report["unreachable_pilots"] == {}


def test_an_unknown_tool_is_an_error_naming_the_probe(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    probes = _write_probes(tmp_path / "p", [_entry("T-TOOL", {"found": True}, tool="explain_everything")])
    code, report = _main(tmp_path, "--probes", str(probes))
    assert code == 1 and report is not None
    (result,) = report["results"]
    assert result["status"] == "ERROR"
    assert "probe T-TOOL: unknown tool 'explain_everything'" in result["failures"][0]
    assert "report_index_freshness" in result["failures"][0]  # the server's registered list is named
    assert "T-TOOL cells/cpp explain_everything ERROR" in capsys.readouterr().out


def test_a_pilot_missing_from_the_manifests_is_unreachable_even_for_an_open_row(tmp_path: Path):
    probes = _write_probes(
        tmp_path / "p", [_entry("T-GONE", {"found": True}, pilot="cells/cobol", disposition="OPEN")]
    )
    code, report = _main(tmp_path, "--probes", str(probes))
    assert code == 1 and report is not None
    assert list(report["unreachable_pilots"]) == ["cells/cobol"]
    assert report["results"][0]["status"] == "ERROR"


def test_refused_requests_exit_2_and_write_nothing(tmp_path: Path):
    probes = _write_probes(tmp_path / "p", [{"id": "T"}])
    assert _main(tmp_path, "--probes", str(probes)) == (2, None)
    assert _main(tmp_path, "--only", "no/such") == (2, None)
    assert _main(tmp_path, "--manifests", str(tmp_path / "absent")) == (2, None)


def _judge(
    expect: Mapping[str, Any],
    structured: Any,
    *,
    tool: str = "search_symbols",
    is_error: bool = False,
) -> replay.Result:
    probe = replay.probe_from_entry(_entry("T", expect, tool=tool), "t.yaml")
    return replay.judge(probe, frozenset({tool}), replay.Answer(is_error=is_error, structured=structured))


SCOPE = {"family": "cells", "platform": "cpp", "source_kind": "self_extracted"}


def _served(result: Any) -> dict[str, Any]:
    return {"result": result, "scope": SCOPE}


HITS = [{"match_quality": "partial", "text": "FQN: A"}, {"match_quality": "exact", "text": "FQN: B"}]
MISS = {"query": "x", "reason": "no symbol matches 'x'", "suggestions": []}


@pytest.mark.parametrize(
    ("expect", "result", "tool", "status"),
    [
        ({"found": True, "match_quality": "partial"}, HITS, "search_symbols", "MATCH"),
        ({"match_quality": "exact"}, HITS, "search_symbols", "MISMATCH"),  # the first item's label counts
        ({"min_results": 2, "max_results": 2}, HITS, "search_symbols", "MATCH"),
        ({"min_results": 3}, HITS, "search_symbols", "MISMATCH"),
        ({"max_results": 1}, HITS, "search_symbols", "MISMATCH"),
        ({"found": False, "match_quality": "none", "max_results": 0}, MISS, "search_symbols", "MATCH"),
        ({"found": True}, MISS, "search_symbols", "MISMATCH"),
        ({"found": False}, [], "list_recent_changes", "MATCH"),
        ({"found": False}, [{"found": False}], "find_examples", "MATCH"),
        ({"found": False}, {"found": False, "reason": "absent"}, "get_symbol", "MATCH"),
        ({"found": True}, {"found": True}, "get_symbol", "MATCH"),
        ({"found": True}, {"section": "formats", "text": "t"}, "get_product_reference", "MATCH"),
        ({"found": False}, {"section": "formats", "reason": "r"}, "get_product_reference", "MATCH"),
        ({"found": True}, {"reason": "why it is stale"}, "report_index_freshness", "MATCH"),
        ({"match_quality": "exact"}, {"match_quality": "exact", "symbols": []}, "lookup", "MATCH"),
        ({"min_results": 1}, {"section": "formats", "text": "t"}, "get_product_reference", "MISMATCH"),
        ({"result_contains": ['"text": "FQN: B"']}, HITS, "search_symbols", "MATCH"),
        ({"result_not_contains": ["FQN: B"]}, HITS, "search_symbols", "MISMATCH"),
    ],
)
def test_the_expectations_are_judged_on_the_served_result(
    expect: dict[str, Any], result: Any, tool: str, status: str
):
    judged = _judge(expect, _served(result), tool=tool)
    assert judged.status == status, judged.failures


def test_the_result_text_is_the_result_alone_with_non_ascii_kept():
    served = {"result": [{"text": "naïve"}], "scope": SCOPE, "content_origin": "upstream"}
    expect = {"result_contains": ["naïve"], "result_not_contains": ["content_origin"]}
    assert _judge(expect, served).status == "MATCH"


def test_an_answer_for_another_pilot_or_without_a_scope_is_an_error():
    other = {"result": HITS, "scope": {**SCOPE, "platform": "go"}}
    wrong = _judge({"result_not_contains": ["zzz"]}, other)
    assert wrong.status == "ERROR" and "scope cells/go, not cells/cpp" in wrong.failures[0]
    assert _judge({"found": True}, {"result": HITS}).status == "ERROR"


@pytest.mark.parametrize(
    ("expect", "code", "status"),
    [
        ({"result_contains": ["top_k: too big"]}, "invalid_argument", "MATCH"),
        (
            {"result_contains": ["top_k: too big"], "result_not_contains": ["Traceback"]},
            "invalid_argument",
            "MATCH",
        ),
        ({"result_contains": ["something else"]}, "invalid_argument", "ERROR"),
        ({"result_not_contains": ["Traceback"]}, "invalid_argument", "ERROR"),  # would pass vacuously
        ({"result_contains": ["top_k: too big"], "found": False}, "invalid_argument", "ERROR"),
        ({"result_contains": ["top_k: too big"]}, "internal", "ERROR"),
        ({"result_contains": ["top_k: too big"]}, "unavailable", "ERROR"),
    ],
)
def test_a_tool_error_matches_only_a_probe_that_expects_the_argument_refusal(
    expect: dict[str, Any], code: str, status: str
):
    body = {"code": code, "message": "top_k: too big", "correlation_id": "abc"}
    assert _judge(expect, body, is_error=True).status == status


def test_the_hash_ignores_excerpts_and_error_text_but_not_verdicts():
    def result(status: str, failures: tuple[str, ...], excerpt: str = "") -> replay.Result:
        return replay.Result("T", "RD2-057", "cells/cpp", "t", "FIXED", status, failures, excerpt)

    port_a = replay.results_hash([result("ERROR", ("port 1",), "x")])
    assert port_a == replay.results_hash([result("ERROR", ("port 2",), "y")])
    assert port_a != replay.results_hash([result("MATCH", ())])
    assert replay.results_hash([result("MISMATCH", ("a",))]) != replay.results_hash(
        [result("MISMATCH", ("b",))]
    )


# --------------------------------------------------------------------------- (3) the live modes

IMAGE = "foss-mcp-serving:replay-test"


class FakeDocker:
    """Answers the docker commands the workflow gate's helpers build, and records every argv."""

    def __init__(self, *, run_rc: int = 0, image_known: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.run_rc = run_rc
        self.image_known = image_known
        self.running: set[str] = set()
        self.ports: dict[str, int] = {}

    def __call__(self, cmd: list[str], **_kwargs: Any) -> SimpleNamespace:
        self.calls.append(cmd)
        verb, out, rc = cmd[1], "", 0
        if verb == "image":
            if not self.image_known:
                rc = 1
            elif "{{.Id}}" in cmd:
                out = "sha256:" + "a" * 64
            else:
                out = "1000"
        elif verb == "run":
            name = cmd[cmd.index("--name") + 1]
            rc = self.run_rc
            if rc == 0:
                self.running.add(name)
                self.ports[name] = 40000 + len(self.ports)
        elif verb == "port":
            out = f"127.0.0.1:{self.ports[cmd[2]]}\n"
        elif verb == "inspect":
            out = "true false"
        elif verb == "rm":
            self.running.discard(cmd[-1])
        return SimpleNamespace(returncode=rc, stdout=out, stderr="boom" if rc else "")

    def verbs(self, verb: str) -> list[list[str]]:
        return [cmd for cmd in self.calls if cmd[1] == verb]


class FakeClient:
    """A live client that serves ``index_ahead_of_package`` for whichever pilot its container runs."""

    def __init__(self, pilot: str, *, interrupt: bool = False) -> None:
        self.pilot, self.interrupt = pilot, interrupt
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def tool_names(self) -> frozenset[str]:
        return frozenset({"report_index_freshness"})

    def call(self, tool: str, arguments: Mapping[str, Any]) -> replay.Answer:
        if self.interrupt:
            raise KeyboardInterrupt
        self.calls.append((tool, dict(arguments)))
        family, platform = self.pilot.split("/")
        scope = {"family": family, "platform": platform}
        return replay.Answer(structured={"result": {"drift": "index_ahead_of_package"}, "scope": scope})


def _fleet(docker: FakeDocker, urls: list[str], *, interrupt: bool = False, ready: int = 200) -> Any:
    def factory(url: str) -> FakeClient:
        urls.append(url)
        port = int(url.rsplit(":", 1)[1])
        name = next(name for name, number in docker.ports.items() if number == port)
        pilot = "pdf/go" if "-pdf-go-" in name else "cells/cpp"
        return FakeClient(pilot, interrupt=interrupt)

    ticks = iter(range(0, 10_000_000, 50))
    return gate.Deps(
        run=docker,
        http_get=lambda _url, _timeout: ready,
        client_factory=factory,
        sleep=lambda _seconds: None,
        clock=lambda: float(next(ticks)),
        run_id="t1",
    )


def _two_pilots(tmp_path: Path) -> Path:
    expect = {"result_contains": ["index_ahead_of_package"]}
    return _write_probes(
        tmp_path / "p",
        [_entry("T-CPP", expect), _entry("T-GO", expect, pilot="pdf/go")],
    )


def test_image_mode_runs_one_gate_container_per_pilot_and_removes_each(tmp_path: Path):
    docker, urls = FakeDocker(), []
    code, report = _main(
        tmp_path, "--probes", str(_two_pilots(tmp_path)), "--image", IMAGE, deps=_fleet(docker, urls)
    )
    assert code == 0 and report is not None
    assert report["mode"] == "image" and report["target"] == IMAGE
    assert report["totals"]["MATCH"] == 2
    entries = {f"{e['family']}/{e['platform']}": e for e in replay.chart.load_pilots()}
    expected = [
        gate.run_command(
            IMAGE,
            gate.container_name(entries[pilot], "t1"),
            entries[pilot],
            gate.DEFAULT_MEMORY,
            gate.DEFAULT_CPUS,
            with_gateway=False,
        )
        for pilot in ("cells/cpp", "pdf/go")
    ]
    assert docker.verbs("run") == expected
    assert urls == ["http://127.0.0.1:40000", "http://127.0.0.1:40001"]
    assert docker.running == set() and len(docker.verbs("rm")) == 2
    # one container at a time: the first is removed before the second starts
    order = [cmd[1] for cmd in docker.calls if cmd[1] in ("run", "rm")]
    assert order == ["run", "rm", "run", "rm"]


def test_image_mode_reports_a_container_that_never_starts_or_is_never_ready(tmp_path: Path):
    probes = str(_two_pilots(tmp_path))
    broken = FakeDocker(run_rc=125)
    code, report = _main(tmp_path / "a", "--probes", probes, "--image", IMAGE, deps=_fleet(broken, []))
    assert code == 1 and report is not None
    assert report["totals"]["ERROR"] == 2
    assert "docker run failed (exit 125)" in report["unreachable_pilots"]["pdf/go"]
    assert len(broken.verbs("rm")) == 2

    slow, urls = FakeDocker(), []
    code, report = _main(
        tmp_path / "b", "--probes", probes, "--image", IMAGE, deps=_fleet(slow, urls, ready=503)
    )
    assert code == 1 and report is not None and urls == []
    assert "never became ready" in report["unreachable_pilots"]["cells/cpp"]
    assert slow.running == set() and len(slow.verbs("rm")) == 2


def test_image_mode_removes_the_container_on_an_interrupt(tmp_path: Path):
    docker = FakeDocker()
    code, report = _main(
        tmp_path,
        "--probes",
        str(_two_pilots(tmp_path)),
        "--image",
        IMAGE,
        deps=_fleet(docker, [], interrupt=True),
    )
    assert (code, report) == (130, None)
    assert docker.running == set() and len(docker.verbs("run")) == 1


@pytest.mark.parametrize("image", ["foss-mcp-serving", "foss-mcp-serving:latest", "bad image:1"])
def test_image_mode_refuses_a_bad_reference_before_docker_runs(tmp_path: Path, image: str):
    docker = FakeDocker()
    assert _main(tmp_path, "--image", image, deps=_fleet(docker, [])) == (2, None)
    assert docker.calls == []


def test_image_mode_refuses_an_unknown_image_without_starting_anything(tmp_path: Path):
    docker = FakeDocker(image_known=False)
    assert _main(tmp_path, "--image", IMAGE, deps=_fleet(docker, [])) == (2, None)
    assert docker.verbs("run") == []


def test_base_url_mode_asks_each_pilots_own_url(tmp_path: Path):
    urls: list[str] = []

    def factory(url: str) -> FakeClient:
        urls.append(url)
        return FakeClient("pdf/go" if "/pdf-go" in url else "cells/cpp")

    code, report = _main(
        tmp_path,
        "--probes",
        str(_two_pilots(tmp_path)),
        "--base-url",
        "https://host.example/{family}-{platform}/mcp",
        deps=gate.Deps(client_factory=factory),
    )
    assert code == 0 and report is not None and report["mode"] == "base-url"
    assert urls == ["https://host.example/cells-cpp", "https://host.example/pdf-go"]


def test_base_url_mode_fails_when_a_url_serves_another_pilot_or_nothing(tmp_path: Path):
    def factory(url: str) -> FakeClient:
        if "/pdf-go" in url:
            raise OSError("refused")
        return FakeClient("pdf/go")  # mis-routed: cells/cpp's URL answers as pdf/go

    code, report = _main(
        tmp_path,
        "--probes",
        str(_two_pilots(tmp_path)),
        "--base-url",
        "http://host/{family}-{platform}/mcp",
        deps=gate.Deps(client_factory=factory),
    )
    assert code == 1 and report is not None
    assert report["totals"] == {"MATCH": 0, "MISMATCH": 0, "ERROR": 2, "MANUAL": 0}
    assert list(report["unreachable_pilots"]) == ["pdf/go"]


@pytest.mark.parametrize(
    "template",
    [
        "host/{family}-{platform}/mcp",
        "ftp://host/{family}-{platform}/mcp",
        "https://host/{family}/mcp",
        "https://host/{family}-{platform}",
        "https://host/{family}-{platform}/{other}/mcp",
        "https://user:secret@host/{family}-{platform}/mcp",
        "https://host/{family}-{platform}/mcp?token=secret",
    ],
)
def test_base_url_mode_refuses_an_unusable_template_without_echoing_it(
    tmp_path: Path, template: str, capsys: pytest.CaptureFixture[str]
):
    assert _main(tmp_path, "--base-url", template, deps=gate.Deps()) == (2, None)
    assert "secret" not in capsys.readouterr().err


def test_the_real_live_client_gets_the_same_verdicts_from_the_http_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, committed_run: replay.Replay
):
    """No fake client: ``LiveSession`` over the repository's live MCP client, its HTTP calls handed to the real
    ``serve_http`` app in memory. cells/cpp includes a probe that expects an argument refusal."""
    import serve_http

    from foss_mcp.indexing.generation_manifest import GenerationManifestStore
    from foss_mcp.mcp.routing import DeploymentConfig
    from tests.e2e import test_cells_rust_live_content as e2e

    monkeypatch.delenv(_ENDPOINT_ENV, raising=False)
    monkeypatch.delenv(_API_KEY_ENV, raising=False)
    app = serve_http.build_app(
        DeploymentConfig(family="cells", platform="cpp"),
        manifest_store=GenerationManifestStore(DEMO_MANIFESTS),
        allowed_origins=[],
        manifests_dir=DEMO_MANIFESTS,
    )
    posted: list[str] = []
    with TestClient(app) as client:

        def post(url: str, *, json: Any, headers: dict[str, str], timeout: float) -> Any:
            posted.append(url)
            # The reverse proxy of such a deployment: it strips the pilot's path prefix.
            return client.post(urlsplit(url).path.removeprefix("/cells-cpp"), json=json, headers=headers)

        monkeypatch.setattr(e2e, "httpx", SimpleNamespace(post=post))
        monkeypatch.setattr(e2e, "BASE_URL", e2e.BASE_URL)  # restored after the live client rebinds it
        code, report = _main(
            tmp_path,
            "--only",
            "cells/cpp",
            "--base-url",
            "http://testserver/{family}-{platform}/mcp",
        )
    assert set(posted) == {"http://testserver/cells-cpp/mcp"}
    assert code == 0 and report is not None, report
    offline = [r for r in committed_run.results if r.pilot == "cells/cpp"]
    assert report["results_sha256"] == replay.results_hash(offline)
    assert any(r["id"] == "CELLS-CPP-009" and r["status"] == "MATCH" for r in report["results"])
