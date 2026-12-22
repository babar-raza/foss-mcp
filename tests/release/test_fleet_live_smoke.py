"""G3/TC-566: scripts/release/fleet_live_smoke.py, offline.

subprocess.run, the HTTP readiness probe, and the MCP client are all replaced by fakes (the same
``gate.Deps`` injection ``scripts/release/image_workflow_gate.py``'s own tests use), so no docker
command ever runs and no container is ever started. Every fact plan is built from a hand-written
fixture dict the test controls directly -- never from a committed fixture, and never from a running
container -- so these tests prove the PLAN-BUILDING and FACT-CHECKING logic, exactly as
``--dry-run`` does for a real run.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
SOURCE = RELEASE_DIR / "fleet_live_smoke.py"

sys.path.insert(0, str(RELEASE_DIR))

import fleet_live_smoke as smoke  # noqa: E402
import image_workflow_gate as gate  # noqa: E402

IMAGE = "foss-mcp-serving:rev-abc1234"
IMAGE_ID = "sha256:" + "ab12" * 16
RUN_ID = "smoketest1"

ENTRIES = smoke.chart.load_pilots()
KEYS = [smoke.chart.pilot_key(entry) for entry in ENTRIES]
FIRST = KEYS[0]


def entry_of(key: str) -> dict[str, Any]:
    return next(entry for entry in ENTRIES if smoke.chart.pilot_key(entry) == key)


def _type(
    name: str,
    kind: str = "class_declaration",
    *,
    methods: list[dict] | None = None,
    properties: list[dict] | None = None,
    enum_members: list[dict] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "kind": kind,
        "class_import": name,
        "methods": methods or [],
        "properties": properties or [],
        "enum_members": enum_members or [],
    }


def _complete(language: str, types: list[dict[str, Any]], **metadata: Any) -> dict[str, Any]:
    """A fixture that says it is the whole surface: untruncated, every source file parsed."""
    return {
        "language": language,
        "truncated": False,
        "parse_failures": {"failed": 0, "total": 3, "examples": []},
        "types": types,
        **metadata,
    }


_FULL_FIXTURE = {
    "types": [
        _type(
            "Workbook",
            methods=[
                {"name": "__init__", "is_constructor": True, "params": []},
                {"name": "Save", "params": [{"name": "path"}]},
                {"name": "Create", "params": [], "modifiers": ["static"]},
            ],
        ),
        _type(
            "SaveFormat",
            "enum_declaration",
            enum_members=[{"name": "Xlsx", "value": "0"}, {"name": "Csv", "value": "1"}],
        ),
    ]
}


# --- build_plan: deriving the fact plan from a fixture, never fabricating ---------------------------


def test_build_plan_derives_all_four_facts_from_a_rich_fixture():
    plan = smoke.build_plan("cells_net", _FULL_FIXTURE)
    assert plan.reasons == []
    ids = [fact.id for fact in plan.facts]
    assert ids == ["F1", "F2", "F3", "F4"]
    f1 = plan.facts[0]
    assert (
        f1.tool == "get_symbol" and f1.arguments == {"fqn": "Workbook"} and f1.expect_contains == "Workbook"
    )
    f2 = plan.facts[1]
    assert f2.tool == "search_symbols" and f2.arguments == {"query": "__init__"}
    f3 = plan.facts[2]
    assert f3.expect_contains in {"Xlsx", "Csv"}
    f4 = plan.facts[3]
    assert f4.expect_contains == "Create"


def test_build_plan_picks_the_type_with_the_most_members_as_central():
    fixture = {
        "types": [
            _type("Small", methods=[{"name": "Small", "is_constructor": True, "params": []}]),
            _type(
                "Big",
                methods=[
                    {"name": "Big", "is_constructor": True, "params": []},
                    {"name": "A", "params": []},
                    {"name": "B", "params": []},
                ],
            ),
        ]
    }
    plan = smoke.build_plan("x", fixture)
    assert plan.facts[0].arguments == {"fqn": "Big"}


def test_build_plan_records_a_reason_when_no_class_like_type_exists():
    plan = smoke.build_plan("cells_go", {"types": [{"name": "frob", "kind": "function", "methods": []}]})
    assert any(reason.startswith("F1") for reason in plan.reasons)
    assert not plan.facts


def test_build_plan_records_a_reason_when_the_central_class_has_no_constructor():
    fixture = {"types": [_type("Widget", methods=[{"name": "Build", "params": []}])]}
    plan = smoke.build_plan("x", fixture)
    assert any(reason.startswith("F2") for reason in plan.reasons)
    assert [fact.id for fact in plan.facts] == ["F1"]


def test_build_plan_records_a_reason_when_no_enum_exists():
    fixture = {"types": [_type("Widget", methods=[{"name": "Widget", "is_constructor": True, "params": []}])]}
    plan = smoke.build_plan("x", fixture)
    assert any(reason.startswith("F3") for reason in plan.reasons)


def test_build_plan_records_a_reason_when_no_static_member_exists():
    fixture = {
        "types": [
            _type("Widget", methods=[{"name": "Widget", "is_constructor": True, "params": []}]),
            _type("Kind", "enum_declaration", enum_members=[{"name": "A", "value": "0"}]),
        ]
    }
    plan = smoke.build_plan("x", fixture)
    assert any(reason.startswith("F4") for reason in plan.reasons)
    assert [fact.id for fact in plan.facts] == ["F1", "F2", "F3"]


def test_build_plan_finds_a_static_property_too():
    fixture = {
        "types": [
            _type("Widget", properties=[{"name": "Default", "modifiers": ["static"]}]),
        ]
    }
    plan = smoke.build_plan("x", fixture)
    f4 = next(fact for fact in plan.facts if fact.id == "F4")
    assert f4.expect_contains == "Default"


def test_build_plan_an_empty_fixture_proves_nothing_and_fails_every_fact_class():
    for fixture in ({"types": []}, _complete("go", [])):
        plan = smoke.build_plan("x", fixture)
        assert plan.facts == []
        assert [reason[:2] for reason in plan.reasons] == ["F1", "F2", "F3", "F4"]
        assert plan.not_applicable == []


# --- not applicable only when the fixture proves the pilot has no such thing (TC-898) -----------------


def _go_fixture() -> dict[str, Any]:
    """A Go surface: a struct with methods, no constructor, no static member, no enum, only constants."""
    return _complete(
        "go",
        [
            _type("Worksheet", "type_spec", methods=[{"name": "Cells", "params": []}]),
            {"name": "AlignLeft", "kind": "constant", "value": '"left"'},
        ],
    )


def test_a_go_fixture_with_no_constructor_enum_or_static_member_proves_all_three_absent():
    plan = smoke.build_plan("cells_go", _go_fixture())
    assert [fact.id for fact in plan.facts] == ["F1"]
    assert plan.reasons == []
    assert [reason[:2] for reason in plan.not_applicable] == ["F2", "F3", "F4"]


@pytest.mark.parametrize("language", ["csharp", "java", "python", "typescript", "cpp", "rust", ""])
def test_a_language_with_constructors_and_none_recorded_is_a_suspected_extractor_gap(language):
    fixture = _complete(language, [_type("Widget", methods=[{"name": "Build", "params": []}])])
    plan = smoke.build_plan("x", fixture)
    assert any(r.startswith("F2") and "suspected extractor gap" in r for r in plan.reasons)
    assert not any(r.startswith("F2") for r in plan.not_applicable)


def test_a_central_class_without_a_constructor_is_probed_on_the_largest_type_that_records_one():
    fixture = _complete(
        "csharp",
        [
            _type("PageSetup", methods=[{"name": "A"}, {"name": "B"}, {"name": "C"}]),
            _type("Small", methods=[{"name": "Small", "is_constructor": True}]),
            _type("Style", methods=[{"name": "Style", "is_constructor": True}, {"name": "D"}]),
        ],
    )
    plan = smoke.build_plan("cells_net", fixture)
    assert plan.facts[0].arguments == {"fqn": "PageSetup"}
    f2 = next(fact for fact in plan.facts if fact.id == "F2")
    assert f2.arguments == {"query": "Style"} and f2.expect_contains == "Style"
    assert not any(r.startswith("F2") for r in (*plan.reasons, *plan.not_applicable))


def test_the_central_classs_own_constructor_still_wins():
    fixture = _complete(
        "python",
        [
            _type(
                "Big", methods=[{"name": "__init__", "is_constructor": True}, {"name": "a"}, {"name": "b"}]
            ),
            _type("Other", methods=[{"name": "Other", "is_constructor": True}]),
        ],
    )
    f2 = next(fact for fact in smoke.build_plan("x", fixture).facts if fact.id == "F2")
    assert f2.arguments == {"query": "__init__"}


def test_enum_members_on_a_go_type_spec_make_the_enum_fact_applicable():
    fixture = _complete(
        "go",
        [
            _type("Document", "type_spec", methods=[{"name": "Pages"}]),
            _type("BorderStyle", "type_spec", enum_members=[{"name": "BorderSolid", "value": 0}]),
        ],
    )
    plan = smoke.build_plan("pdf_go", fixture)
    f3 = next(fact for fact in plan.facts if fact.id == "F3")
    assert f3.expect_contains == "BorderSolid"


def test_an_enum_type_that_records_no_member_is_a_suspected_extractor_gap():
    fixture = _complete(
        "java",
        [
            _type("Widget", methods=[{"name": "Widget", "is_constructor": True}]),
            _type("Kind", "enum_declaration"),
        ],
    )
    plan = smoke.build_plan("x", fixture)
    assert any(r.startswith("F3") and "suspected extractor gap" in r for r in plan.reasons)


@pytest.mark.parametrize(
    "metadata",
    [
        {"truncated": True},
        {"truncated": None},
        {"parse_failures": {"failed": 1, "total": 383, "examples": ["src/uafont.ts: syntax error"]}},
        {"parse_failures": None},
    ],
)
def test_an_incomplete_fixture_cannot_prove_an_absent_enum_or_static_member(metadata):
    fixture = _complete(
        "typescript",
        [_type("Widget", methods=[{"name": "constructor", "is_constructor": True}])],
        **metadata,
    )
    plan = smoke.build_plan("pdf_typescript", fixture)
    assert [reason[:2] for reason in plan.reasons] == ["F3", "F4"]
    assert plan.not_applicable == []


def test_a_complete_fixture_with_no_enum_and_no_static_member_proves_both_absent():
    fixture = _complete(
        "python", [_type("Widget", "class", methods=[{"name": "__init__", "is_constructor": True}])]
    )
    plan = smoke.build_plan("tex_python", fixture)
    assert plan.reasons == []
    assert [reason[:2] for reason in plan.not_applicable] == ["F3", "F4"]


def _committed_plan(key: str) -> Any:
    path = REPO_ROOT / "tests" / "fixtures" / key / "api_surface.json"
    return smoke.build_plan(key, json.loads(path.read_text(encoding="utf-8")))


# The whole list of what the committed fixtures of the chart's pilots cannot or need not probe. A change here
# means a pilot gained or lost an applicable fact: read the fixture before editing it.
_PROVEN_ABSENT = {
    "pdf_go": ["F2", "F4"],
    # G3/TC-910: the re-index found a real enum member in the fixture, so F3 ("search_symbols
    # finds a real enum member") is covered as an applicable fact now, not proven absent.
    "cells_go": ["F2", "F4"],
    "barcode_python": ["F4"],
    "tex_python": ["F4"],
}
_SUSPECTED_OR_UNPROVEN = {"pdf_typescript": ["F3"]}  # src/uafont.ts does not parse


@pytest.mark.parametrize("key", KEYS)
def test_every_committed_pilot_plan_names_exactly_the_known_absent_and_failing_facts(key):
    plan = _committed_plan(key)
    assert [reason[:2] for reason in plan.not_applicable] == _PROVEN_ABSENT.get(key, [])
    assert [reason[:2] for reason in plan.reasons] == _SUSPECTED_OR_UNPROVEN.get(key, [])
    covered = [fact.id for fact in plan.facts]
    covered += _PROVEN_ABSENT.get(key, []) + _SUSPECTED_OR_UNPROVEN.get(key, [])
    assert sorted(covered) == ["F1", "F2", "F3", "F4"]


# --- fact_result: substring matching, and the Miss-echo trap -----------------------------------------


def test_fact_result_passes_when_the_tool_result_names_the_expectation():
    fact = smoke.Fact("F1", "name", "get_symbol", {"fqn": "Workbook"}, "Workbook")

    class Client:
        def invoke(self, name, arguments):
            return {"raw_text": "FQN: Workbook\nMethods:\n  - Save() -> void"}

    outcome = smoke.fact_result(Client(), fact)
    assert outcome["status"] == "pass"


def test_fact_result_never_treats_a_miss_reason_as_a_match():
    """A Miss's own reason text often echoes the query (e.g. "no symbol matches 'Workbook'"); that
    must never be read as a real hit.
    """
    fact = smoke.Fact("F2", "name", "search_symbols", {"query": "Workbook"}, "Workbook")

    class Client:
        def invoke(self, name, arguments):
            return {"query": "Workbook", "reason": "no symbol matches 'Workbook'", "suggestions": []}

    outcome = smoke.fact_result(Client(), fact)
    assert outcome["status"] == "fail"


def test_fact_result_fails_on_an_empty_list():
    fact = smoke.Fact("F3", "name", "search_symbols", {"query": "Xlsx"}, "Xlsx")

    class Client:
        def invoke(self, name, arguments):
            return []

    assert smoke.fact_result(Client(), fact)["status"] == "fail"


def test_fact_result_reads_text_from_a_list_of_matches():
    fact = smoke.Fact("F3", "name", "search_symbols", {"query": "Xlsx"}, "Xlsx")

    class Client:
        def invoke(self, name, arguments):
            return [{"text": "FQN: SaveFormat.Xlsx\nKind: enum_item"}]

    assert smoke.fact_result(Client(), fact)["status"] == "pass"


def test_fact_result_reads_the_matched_member_lines_of_an_excerpted_match():
    fact = smoke.Fact("F4", "name", "search_symbols", {"query": "fromFile"}, "fromFile")
    excerpt = {"text": "FQN: Scene\n[truncated: showing 1500 of 9000 characters]"}

    class Client:
        def __init__(self, item):
            self.item = item

        def invoke(self, name, arguments):
            return [self.item]

    labelled = {**excerpt, "matched_members": ["Methods: fromFile(path: String) -> Scene [static]"]}
    assert smoke.fact_result(Client(labelled), fact)["status"] == "pass"
    assert smoke.fact_result(Client({**excerpt, "matched_members": []}), fact)["status"] == "fail"
    assert smoke.fact_result(Client(excerpt), fact)["status"] == "fail"


def test_fact_result_fails_cleanly_when_invoke_raises():
    fact = smoke.Fact("F1", "name", "get_symbol", {"fqn": "Workbook"}, "Workbook")

    class Client:
        def invoke(self, name, arguments):
            raise RuntimeError("boom")

    outcome = smoke.fact_result(Client(), fact)
    assert outcome["status"] == "fail" and "boom" in outcome["reason"]


# --- a fake docker/HTTP/MCP world, mirroring tests/deploy/test_image_workflow_gate.py's World -------


class World:
    def __init__(self) -> None:
        self.running: set[str] = set()
        self.port_of: dict[str, int] = {}
        self.container_at_port: dict[int, str] = {}
        self.next_port = 41000
        self.removed: list[str] = []
        self.calls: list[list[str]] = []
        self.client: Any = None
        self.now = 0.0  # a virtual clock: sleep() advances it so a bounded wait actually terminates

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def run(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        assert cmd[0] == "docker", cmd
        verb = cmd[1]
        if verb == "image":
            return subprocess.CompletedProcess(cmd, 0, (IMAGE_ID if "{{.Id}}" in cmd else "123") + "\n", "")
        if verb == "run":
            name = cmd[cmd.index("--name") + 1]
            self.next_port += 1
            self.port_of[name] = self.next_port
            self.container_at_port[self.next_port] = name
            self.running.add(name)
            return subprocess.CompletedProcess(cmd, 0, "0123456789abcdef\n", "")
        name = cmd[-1] if verb != "port" else cmd[2]
        if verb == "port":
            if name not in self.running:
                return subprocess.CompletedProcess(cmd, 1, "", "no such container")
            return subprocess.CompletedProcess(cmd, 0, f"127.0.0.1:{self.port_of[name]}\n", "")
        if verb == "inspect":
            return subprocess.CompletedProcess(cmd, 0, "true false\n", "")
        if verb == "logs":
            return subprocess.CompletedProcess(cmd, 0, "serving started\n", "")
        if verb == "rm":
            self.removed.append(name)
            self.running.discard(name)
            return subprocess.CompletedProcess(cmd, 0, name + "\n", "")
        raise AssertionError(f"unexpected docker command {cmd}")

    def http_get(self, url: str, timeout: float) -> int | None:
        import re

        match = re.fullmatch(r"http://127\.0\.0\.1:(\d+)(/.*)", url)
        assert match is not None, url
        name = self.container_at_port.get(int(match.group(1)))
        if name is None or name not in self.running:
            return None
        return 200 if match.group(2) == "/readyz" else 404

    def open_client(self, url: str):
        return self.client() if callable(self.client) else self.client

    def deps(self, **overrides: Any) -> smoke.Deps:
        values: dict[str, Any] = {
            "run": self.run,
            "http_get": self.http_get,
            "client_factory": self.open_client,
            "sleep": self.sleep,
            "clock": self.clock,
            "environ": {},
            "run_id": RUN_ID,
        }
        values.update(overrides)
        return smoke.Deps(**values)


@pytest.fixture
def world() -> World:
    return World()


class ScriptedClient:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers

    def invoke(self, name: str, arguments: dict[str, Any]) -> Any:
        key = arguments.get("fqn") or arguments.get("query")
        return self.answers.get(key, {"query": key, "reason": f"no symbol matches {key!r}"})


def _write_fixture(fixtures_root: Path, key: str, document: dict[str, Any]) -> None:
    directory = fixtures_root / key
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "api_surface.json").write_text(json.dumps(document), encoding="utf-8")


# --- the dry run --------------------------------------------------------------------------------------


def test_dry_run_builds_the_plan_and_starts_nothing(world, tmp_path, capsys):
    fixtures = tmp_path / "fixtures"
    for key in KEYS:
        _write_fixture(fixtures, key, _FULL_FIXTURE)
    code = smoke.main(["--image", IMAGE, "--fixtures", str(fixtures), "--dry-run"], world.deps())
    assert code == 0
    assert world.calls == [] and world.running == set()
    out = capsys.readouterr().out
    assert "F1" in out and "fact(s) planned" in out


def test_dry_run_reports_not_applicable_reasons_without_starting_docker(world, tmp_path, capsys):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _go_fixture())
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--dry-run"], world.deps()
    )
    assert code == 0
    assert world.calls == []
    out = capsys.readouterr().out
    assert "not_applicable: F2" in out and "missing" not in out


def test_dry_run_never_calls_an_unproven_absence_not_applicable(world, tmp_path, capsys):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, {"types": []})
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--dry-run"], world.deps()
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "missing (fails the pilot): F2" in out and "not_applicable" not in out


def test_a_live_run_passes_with_proven_absent_facts_and_reports_them(world, tmp_path, capsys):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _go_fixture())
    world.client = lambda: ScriptedClient({"Worksheet": {"raw_text": "FQN: Worksheet"}})
    report_dir = tmp_path / "report"
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--report-dir", str(report_dir)],
        world.deps(),
    )
    assert code == 0
    pilot = json.loads((report_dir / smoke.REPORT_NAME).read_text(encoding="utf-8"))["pilots"][0]
    assert [fact["id"] for fact in pilot["facts"]] == ["F1"], "an absent fact is never counted as a pass"
    assert [reason[:2] for reason in pilot["not_applicable"]] == ["F2", "F3", "F4"]
    assert "not_applicable: F3" in capsys.readouterr().out


def test_a_live_run_with_proven_absent_facts_still_fails_when_a_built_fact_misses(world, tmp_path):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _go_fixture())
    world.client = lambda: ScriptedClient({})
    code = smoke.main(["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST], world.deps())
    assert code == smoke.EXIT_FAILED


def test_a_live_run_fails_on_a_suspected_extractor_gap_even_when_every_built_fact_passes(world, tmp_path):
    fixtures = tmp_path / "fixtures"
    gap = _complete("csharp", [_type("Workbook", methods=[{"name": "Save"}])])
    _write_fixture(fixtures, FIRST, gap)
    world.client = lambda: ScriptedClient({"Workbook": {"raw_text": "FQN: Workbook"}})
    report_dir = tmp_path / "report"
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--report-dir", str(report_dir)],
        world.deps(),
    )
    assert code == smoke.EXIT_FAILED
    pilot = json.loads((report_dir / smoke.REPORT_NAME).read_text(encoding="utf-8"))["pilots"][0]
    assert all(fact["status"] == "pass" for fact in pilot["facts"])
    assert any("suspected extractor gap" in reason for reason in pilot["reasons"])


# --- the live run (fully faked docker/http/mcp) -------------------------------------------------------


def test_a_live_run_passes_when_every_fact_matches(world, tmp_path):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _FULL_FIXTURE)
    world.client = lambda: ScriptedClient(
        {
            "Workbook": {"raw_text": "FQN: Workbook\nMethods:\n  - Save(path) -> void"},
            "__init__": [{"text": "FQN: Workbook.__init__"}],
            "Xlsx": [{"text": "FQN: SaveFormat.Xlsx"}],
            "Create": [{"text": "FQN: Workbook.Create"}],
        }
    )
    report_dir = tmp_path / "report"
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--report-dir", str(report_dir)],
        world.deps(),
    )
    assert code == 0, (report_dir / smoke.REPORT_NAME).read_text()
    document = json.loads((report_dir / smoke.REPORT_NAME).read_text(encoding="utf-8"))
    assert document["verdict"] == "PASS"
    assert document["pilots"][0]["key"] == FIRST
    assert all(fact["status"] == "pass" for fact in document["pilots"][0]["facts"])
    assert sorted(world.removed) == [gate.container_name(entry_of(FIRST), RUN_ID)]
    assert not world.running


def test_a_live_run_fails_when_a_fact_never_matches(world, tmp_path):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _FULL_FIXTURE)
    world.client = lambda: ScriptedClient({"Workbook": {"raw_text": "FQN: Workbook"}})  # F2/F3/F4 miss
    report_dir = tmp_path / "report"
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--report-dir", str(report_dir)],
        world.deps(),
    )
    assert code == smoke.EXIT_FAILED
    document = json.loads((report_dir / smoke.REPORT_NAME).read_text(encoding="utf-8"))
    pilot = document["pilots"][0]
    assert pilot["status"] == "fail"
    assert any("F2 failed" in reason for reason in pilot["reasons"])
    assert not world.running, "the container is still removed even when a fact fails"


def test_a_live_run_fails_when_no_fact_could_be_built_at_all(world, tmp_path):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, {"types": []})
    world.client = lambda: ScriptedClient({})
    code = smoke.main(["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST], world.deps())
    assert code == smoke.EXIT_FAILED


def test_a_readiness_timeout_fails_the_pilot_and_still_removes_the_container(world, tmp_path):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _FULL_FIXTURE)

    def never_ready(url, timeout):
        return 503

    deps = world.deps(http_get=never_ready)
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--ready-timeout", "0.1"], deps
    )
    assert code == smoke.EXIT_FAILED
    assert sorted(world.removed) == [gate.container_name(entry_of(FIRST), RUN_ID)]


def test_a_docker_run_failure_fails_the_pilot(world, tmp_path):
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _FULL_FIXTURE)

    def failing_run(cmd, **kwargs):
        if cmd[1] == "run":
            return subprocess.CompletedProcess(cmd, 125, "", "Conflict")
        return world.run(cmd, **kwargs)

    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST], world.deps(run=failing_run)
    )
    assert code == smoke.EXIT_FAILED


def test_every_selected_pilot_is_run_and_the_container_removed(world, tmp_path):
    second = KEYS[1]
    fixtures = tmp_path / "fixtures"
    for key in (FIRST, second):
        _write_fixture(fixtures, key, _FULL_FIXTURE)
    world.client = lambda: ScriptedClient(
        {
            "Workbook": {"raw_text": "FQN: Workbook"},
            "__init__": [{"text": "__init__"}],
            "Xlsx": [{"text": "Xlsx"}],
            "Create": [{"text": "Create"}],
        }
    )
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--only", second], world.deps()
    )
    assert code == 0
    assert sorted(world.removed) == sorted(
        gate.container_name(entry_of(key), RUN_ID) for key in (FIRST, second)
    )
    assert not world.running


# --- refusals ------------------------------------------------------------------------------------------


def test_an_unknown_only_name_is_refused_before_anything_runs(world, tmp_path, capsys):
    code = smoke.main(["--image", IMAGE, "--only", "no_such_pilot"], world.deps())
    assert code == smoke.EXIT_REFUSED
    assert world.calls == []
    assert "no_such_pilot" in capsys.readouterr().err


def test_an_untagged_image_is_refused(world, capsys):
    code = smoke.main(["--image", "foss-mcp-serving:latest"], world.deps())
    assert code == smoke.EXIT_REFUSED
    assert world.calls == []


def test_a_missing_image_fails_before_any_container_starts(world, tmp_path):
    def missing_image(cmd, **kwargs):
        if cmd[1] == "image":
            return subprocess.CompletedProcess(cmd, 1, "", "no such image")
        return world.run(cmd, **kwargs)

    code = smoke.main(["--image", IMAGE, "--only", FIRST], world.deps(run=missing_image))
    assert code == smoke.EXIT_FAILED
    assert world.running == set()


# --- the client_factory fallback (G3/TC-709): the default Deps() path every test above bypasses -------


def test_main_falls_back_to_the_proof_modules_open_live_client_with_no_injected_deps(monkeypatch, tmp_path):
    """The exact path every other test bypasses: ``smoke.main()`` called with NO ``deps`` argument at
    all, so ``main()``'s own default ``Deps()`` (``client_factory=None``) is what's live. Only the
    proof-module loader is faked -- docker/readiness are faked too so this stays a hermetic unit test,
    but no ``deps`` override and no ``client_factory`` override are ever given. The fallback chain
    (``ctx.deps.client_factory or ctx.proof.open_live_client``) must reach a real client factory, not
    the hardcoded "no client_factory" failure reason, which is exactly the bug TC-709 fixes.
    """
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _FULL_FIXTURE)
    calls: list[str] = []

    class FakeProof:
        @staticmethod
        def open_live_client(url: str) -> Any:
            calls.append(url)
            return ScriptedClient(
                {
                    "Workbook": {"raw_text": "FQN: Workbook\nMethods:\n  - Save(path) -> void"},
                    "__init__": [{"text": "FQN: Workbook.__init__"}],
                    "Xlsx": [{"text": "FQN: SaveFormat.Xlsx"}],
                    "Create": [{"text": "FQN: Workbook.Create"}],
                }
            )

    monkeypatch.setattr(gate, "_load_proof_module", lambda: FakeProof)
    monkeypatch.setattr(gate, "inspect_image", lambda deps, image: (IMAGE_ID, 123))
    monkeypatch.setattr(
        gate, "run_docker", lambda deps, args, **kwargs: gate.DockerResult(0, "127.0.0.1:41999\n", "")
    )
    monkeypatch.setattr(gate, "wait_until_ready", lambda ctx, name, url: None)

    report_dir = tmp_path / "report"
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--report-dir", str(report_dir)]
    )
    assert code == 0, (report_dir / smoke.REPORT_NAME).read_text()
    assert calls == ["http://127.0.0.1:41999"], "proof.open_live_client was never reached as the factory"
    document = json.loads((report_dir / smoke.REPORT_NAME).read_text(encoding="utf-8"))
    pilot = document["pilots"][0]
    assert pilot["status"] == "pass", pilot["reasons"]
    assert all("no client_factory" not in reason for reason in pilot["reasons"])


def test_the_safety_net_reason_still_fires_when_both_factory_sources_are_absent(world, tmp_path, monkeypatch):
    """Even with the fallback wired, a client factory can in principle still be unavailable (both
    ``deps.client_factory`` and ``proof.open_live_client`` absent) -- that case must still produce the
    "no client_factory" reason, never a silent skip or a crash.
    """
    fixtures = tmp_path / "fixtures"
    _write_fixture(fixtures, FIRST, _FULL_FIXTURE)

    class EmptyProof:
        open_live_client = None

    monkeypatch.setattr(gate, "_load_proof_module", lambda: EmptyProof)
    deps = world.deps(client_factory=None)
    report_dir = tmp_path / "report"
    code = smoke.main(
        ["--image", IMAGE, "--fixtures", str(fixtures), "--only", FIRST, "--report-dir", str(report_dir)],
        deps,
    )
    assert code == smoke.EXIT_FAILED
    document = json.loads((report_dir / smoke.REPORT_NAME).read_text(encoding="utf-8"))
    pilot = document["pilots"][0]
    assert pilot["status"] == "fail"
    assert any("no client_factory was supplied" in reason for reason in pilot["reasons"])


# --- source hygiene -------------------------------------------------------------------------------------


def test_the_script_reuses_image_workflow_gate_rather_than_copying_it():
    source = SOURCE.read_text(encoding="utf-8")
    assert "import image_workflow_gate as gate" in source
    for reused in ("run_docker", "run_command", "wait_until_ready", "container_name", "host_port"):
        assert f"gate.{reused}" in source, f"fleet_live_smoke does not reuse gate.{reused}"
