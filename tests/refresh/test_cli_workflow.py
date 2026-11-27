"""The scheduled workflow is read-only and runs a command the tool really has; every module is on the command's
import path (nothing here is dead code)."""

from __future__ import annotations

import ast
import json
import re
import shlex
from pathlib import Path

import pytest
import refresh
import yaml
from refreshlib import discover
from refreshlib.common import write_json

from tests.refresh import support

WORKFLOW = support.REPO_ROOT / ".github" / "workflows" / "product-discovery.yml"
BASELINE = support.REPO_ROOT / "config" / "discovery" / "baseline.json"


def workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_it_runs_on_a_schedule_and_by_hand_only() -> None:
    triggers = workflow().get("on") or workflow()[True]
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert re.fullmatch(r"\d+ \d+ \* \* \*", triggers["schedule"][0]["cron"])


def test_it_holds_no_secret_and_no_write_permission() -> None:
    data = workflow()
    assert data["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in data["jobs"].values())
    text = "\n".join(
        line for line in WORKFLOW.read_text(encoding="utf-8").split("\n") if not line.lstrip().startswith("#")
    )
    for forbidden in (
        "secrets.",
        "github.token",
        "GITHUB_TOKEN",
        "git push",
        "gh ",
        "upload-artifact",
        "create-pull-request",
        "issues:",
        "refresh.py publish",
        "refresh.py prepare",
        "refresh.py auto",
        "docker ",
    ):
        assert forbidden not in text, forbidden
    steps = [s for job in data["jobs"].values() for s in job["steps"]]
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout["with"]["persist-credentials"] is False
    assert {s["uses"].split("@")[0] for s in steps if "uses" in s} == {
        "actions/checkout",
        "actions/setup-python",
    }


def test_its_command_is_one_the_tool_parses_with_the_committed_baseline() -> None:
    commands = [
        s["run"]
        for job in workflow()["jobs"].values()
        for s in job["steps"]
        if "refresh.py" in str(s.get("run"))
    ]
    assert len(commands) == 1
    tokens = shlex.split(commands[0])
    assert tokens[:2] == ["python", "scripts/refresh/refresh.py"]
    args = refresh.build_parser().parse_args(tokens[2:])
    assert args.run is refresh.cmd_detect
    assert (support.REPO_ROOT / args.baseline) == BASELINE
    assert set(args.fail_on.split(",")) <= set(refresh.FAIL_KINDS)
    assert args.fail_on == refresh.DEFAULT_FAIL_ON


def test_the_committed_baseline_projects_and_names_every_served_repository() -> None:
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    projected = discover.project(baseline)
    served = [r for r in projected["repositories"].values() if r["class"] == "served"]
    from refreshlib.common import served_index

    names = {
        name.casefold() for name, record in projected["repositories"].items() if record["class"] == "served"
    }
    assert set(served_index(support.REPO_ROOT)) <= names, served_index(support.REPO_ROOT).keys() - names
    assert served and baseline["update_signals"] == sorted(baseline["update_signals"])
    assert "@" not in BASELINE.read_text(encoding="utf-8").replace("@asposefoss/", "")


def test_a_baseline_written_from_a_run_shows_no_change_against_that_run(tmp_path: Path) -> None:
    record = {
        "head": "a" * 40,
        "tags": [f"26.{n}.0" for n in range(80)],
        "registry": {"latest": "26.79.0"},
        "classification": {"class": "launchable"},
    }
    snapshot = {
        "generated_at": "now",
        "complete": True,
        "organisations": {"aspose-x-foss": {"status": "listed", "committed": True}},
        "served_missing": [],
        "repositories": {"aspose-x-foss/R": record},
    }
    write_json(tmp_path / "state" / "discovery.json", snapshot)
    write_json(tmp_path / "state" / "updates.json", {"complete": True, "libraries": []})
    out = tmp_path / "baseline.json"
    assert refresh.main(["--home", str(tmp_path), "baseline", "--out", str(out)]) == refresh.EXIT_OK
    assert discover.changes(json.loads(out.read_text(encoding="utf-8")), snapshot) == []


def test_a_baseline_is_not_written_from_an_incomplete_run(tmp_path: Path) -> None:
    write_json(tmp_path / "state" / "discovery.json", {"complete": True})
    write_json(tmp_path / "state" / "updates.json", {"complete": False, "libraries": []})
    out = tmp_path / "baseline.json"
    assert refresh.main(["--home", str(tmp_path), "baseline", "--out", str(out)]) == refresh.EXIT_FAILED
    assert not out.exists()


def test_detect_refuses_an_unknown_change_kind_and_a_missing_baseline(tmp_path: Path) -> None:
    base = ["--home", str(tmp_path), "detect", "--baseline", str(tmp_path / "none.json")]
    assert refresh.main([*base, "--fail-on", "nonsense"]) == refresh.EXIT_FAILED
    assert refresh.main(base) == refresh.EXIT_FAILED


@pytest.mark.parametrize(
    ("discovered", "signals", "complete", "expected"),
    [
        ([], [], True, refresh.EXIT_OK),
        ([("new_commits", "o/r")], [], True, refresh.EXIT_OK),
        ([("new_launchable", "o/r")], [], True, refresh.EXIT_CHANGES),
        ([], [("new_security_signal", "pdf_go")], True, refresh.EXIT_CHANGES),
        ([], [], False, refresh.EXIT_INCOMPLETE),
    ],
)
def test_the_scheduled_detection_fails_only_on_what_needs_attention(
    tmp_path: Path, monkeypatch, discovered, signals, complete, expected
) -> None:
    def changes(items):
        return [{"kind": kind, "subject": subject, "detail": "d"} for kind, subject in items]

    snapshot = {
        "generated_at": "now",
        "complete": True,
        "organisations": {},
        "other_organisations": [],
        "errors": [],
        "repositories": {},
    }
    report = {"complete": complete, "libraries": [], "limits": [], "generated_at": "now", "max_examples": 1}
    monkeypatch.setattr(refresh, "run_discover", lambda *a, **k: (snapshot, changes(discovered)))
    monkeypatch.setattr(refresh, "run_updates", lambda *a, **k: (report, []))
    monkeypatch.setattr(refresh.updates, "new_signals", lambda *a: changes(signals))
    summary = tmp_path / "summary.md"
    code = refresh.main(
        ["--home", str(tmp_path / "home"), "detect", "--baseline", str(BASELINE), "--summary", str(summary)]
    )
    assert code == expected
    assert "Nothing was changed, pushed or published" in summary.read_text(encoding="utf-8")


def test_the_refresh_home_may_not_be_inside_the_repository(capsys) -> None:
    code = refresh.main(["--home", str(support.REPO_ROOT / "work"), "proposals"])
    assert code == refresh.EXIT_FAILED and "inside the repository" in capsys.readouterr().err
    assert not (support.REPO_ROOT / "work").exists()


# -- wiring ---------------------------------------------------------------------------------------------------


def sources() -> dict[str, ast.Module]:
    files = [support.REFRESH_DIR / "refresh.py", *sorted((support.REFRESH_DIR / "refreshlib").glob("*.py"))]
    return {f.stem: ast.parse(f.read_text(encoding="utf-8")) for f in files}


def imported(tree: ast.Module) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            if node.module == "refreshlib":
                found.update(a.name for a in node.names)
            elif node.module.startswith("refreshlib."):
                found.add(node.module.split(".")[1])
    return found


def test_every_module_is_reached_from_the_command_line() -> None:
    trees = sources()
    reached, queue = {"refresh", "__init__"}, ["refresh"]
    while queue:
        for name in imported(trees[queue.pop()]):
            if name not in reached:
                reached.add(name)
                queue.append(name)
    # in_worktree.py runs as a script in the prepared repository: prepare names it by path and calls both commands.
    helper = (support.REFRESH_DIR / "refreshlib" / "prepare.py").read_text(encoding="utf-8")
    assert '"in_worktree.py"' in helper and '"page"' in helper and '"chain"' in helper
    assert set(trees) - reached == {"in_worktree"}


def names_in(node: ast.AST) -> set[str]:
    found = {child.id for child in ast.walk(node) if isinstance(child, ast.Name)}
    return found | {child.attr for child in ast.walk(node) if isinstance(child, ast.Attribute)}


def test_every_public_function_and_class_is_used_outside_its_own_definition() -> None:
    statements = [(module, top, names_in(top)) for module, tree in sources().items() for top in tree.body]
    unused = [
        f"{module}.{node.name}"
        for module, node, _ in statements
        if isinstance(node, ast.FunctionDef | ast.ClassDef)
        and not node.name.startswith("_")
        and not any(node.name in names for _, other, names in statements if other is not node)
    ]
    # ReplayClient is the recorded-answers client the offline tests use in place of HttpClient.
    assert unused == ["net.ReplayClient"], unused


@pytest.mark.parametrize(
    "command",
    [
        "discover",
        "check-updates",
        "prepare",
        "publish",
        "verify-approval",
        "auto",
        "retest",
        "baseline",
        "detect",
        "proposals",
    ],
)
def test_every_command_has_a_handler(command: str) -> None:
    parser = refresh.build_parser()
    extra = {
        "prepare": ["x_go"],
        "publish": ["p", "--approval", "a"],
        "retest": ["p"],
        "baseline": ["--out", "o"],
        "verify-approval": ["p", "--approval", "a"],
        "detect": ["--baseline", "b"],
    }
    assert callable(parser.parse_args([command, *extra.get(command, [])]).run)
