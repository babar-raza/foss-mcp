"""The preparation offline: which step sees a credential, how containers are confined, what blocks a proposal."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from refreshlib import bundle, prepare
from refreshlib.common import RefreshError, load_config
from refreshlib.net import ReplayClient

from tests.refresh import support

SECRET = "sekret-value-123456"
ENVIRON = {
    "PATH": "p",
    "GPT_OSS_ENDPOINT": "https://gateway.invalid/v1",
    "GPT_OSS_API_KEY": SECRET,
    "GITHUB_TOKEN": "ghx-not-real-000000",
    "REGISTRY_PASSWORD": "pw-000000",
    "SOME_API_KEY": "k-000000",
}


class FakeRunner:
    """Records every command with its environment and answers docker as if the step succeeded."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), dict(kwargs.get("env") or {})))
        return subprocess.CompletedProcess(command, 0, "", "")


def preparation(tmp_path: Path, runner: FakeRunner) -> prepare.Preparation:
    options = prepare.Options(library="zz_python", home=tmp_path / "home", source_repo=support.REPO_ROOT)
    made = prepare.Preparation(options, runner=runner, environ=ENVIRON, log=lambda _: None)
    made.job = {"memory": "4g"}
    made.image_id = "sha256:" + "a" * 64
    made.worktree, made.logs = tmp_path / "repo", tmp_path / "logs"
    return made


def test_only_the_ingest_container_gets_the_gateway_and_never_on_the_command_line(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(prepare, "find_tool", lambda name: name)
    runner = FakeRunner()
    made = preparation(tmp_path, runner)
    made.container("build", tmp_path / "a", "true")
    made.container("ingest", tmp_path / "b", "true", gateway=True)
    made.container("sidecars", tmp_path / "c", "true")
    runs = [(c, e) for c, e in runner.calls if c[:2] == ["docker", "run"]]
    assert len(runs) == 3
    for command, environment in (runs[0], runs[2]):
        assert not any(SECRET in str(v) for v in environment.values())
        assert not {
            "GPT_OSS_API_KEY",
            "GITHUB_TOKEN",
            "SOME_API_KEY",
            "REGISTRY_PASSWORD",
            prepare.GATEWAY_KEY,
        } & set(environment)
        assert prepare.GATEWAY_KEY not in command and "GITHUB_TOKEN" not in command
    command, environment = runs[1]
    assert environment[prepare.GATEWAY_KEY] == SECRET and "GITHUB_TOKEN" not in environment
    assert command[command.index(prepare.GATEWAY_KEY) - 1] == "-e"
    for command, _ in runs:
        assert not any(SECRET in part or "gateway.invalid" in part for part in command)


def test_every_container_is_capped_unprivileged_and_reads_the_repository_only(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(prepare, "find_tool", lambda name: name)
    runner = FakeRunner()
    preparation(tmp_path, runner).container("build", tmp_path / "a", "true")
    command = runner.calls[-1][0]
    text = " ".join(command)
    assert "-m 4g --memory-swap 4g" in text and "--cap-drop ALL" in text and "no-new-privileges" in text
    assert "--privileged" not in command and "docker.sock" not in text
    mounts = [command[i + 1] for i, part in enumerate(command) if part == "-v"]
    assert [m for m in mounts if not m.endswith(":ro")] == [f"{tmp_path / 'a'}:/data/manifests"]


def test_a_second_refresh_container_is_not_started(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(prepare, "find_tool", lambda name: name)

    class Busy(FakeRunner):
        def __call__(self, command, **kwargs):
            super().__call__(command, **kwargs)
            return subprocess.CompletedProcess(command, 0, "abc123\n" if command[1] == "ps" else "", "")

    runner = Busy()
    with pytest.raises(RefreshError, match="one at a time"):
        preparation(tmp_path, runner).container("build", tmp_path / "a", "true")
    assert not any(c[:2] == ["docker", "run"] for c, _ in runner.calls)


def test_without_a_gateway_nothing_is_ingested() -> None:
    with pytest.raises(RefreshError, match="no embedding gateway"):
        prepare.gateway_environment({"PATH": "p", "GPT_OSS_ENDPOINT": "https://x.invalid"})


def test_logs_are_redacted() -> None:
    assert SECRET not in prepare.redact(f"error: key {SECRET} refused", ENVIRON)


def test_a_step_whose_need_failed_is_skipped_and_recorded() -> None:
    record = prepare.Recorder(log=lambda _: None)

    def broken() -> str:
        raise RefreshError("boom")

    assert record.run("a", broken) is False
    assert record.run("b", lambda: "x", needs=["a"]) is False
    assert record.run("c", lambda: "y") is True
    assert [(s["name"], s["status"]) for s in record.steps] == [
        ("a", "failed"),
        ("b", "skipped"),
        ("c", "ok"),
    ]


def test_a_failed_preparation_still_writes_a_proposal_that_cannot_be_published(tmp_path: Path) -> None:
    source = tmp_path / "source"
    support.copy_config(source)
    (source / "infra/helm/foss-mcp").mkdir(parents=True)
    (source / "infra/helm/foss-mcp/values.yaml").write_text(
        support.chart([("zz", "python", "o/r", "a" * 40)]), encoding="utf-8"
    )
    support.make_repo(source, {})
    upstream = tmp_path / "upstream"
    head = support.make_repo(upstream / "o" / "r", {"README.md": "x"})
    options = prepare.Options(
        library="zz_python", home=tmp_path / "home", source_repo=source, run_tests=False
    )
    result = prepare.run(
        options,
        runner=FakeRunner(),
        upstream=support.local_git(upstream),
        http=ReplayClient(support.REPLAY),
        environ=ENVIRON,
        log=lambda _: None,
    )
    assert result["kind"] == "repin" and result["commit"] == head and result["previous_commit"] == "a" * 40
    assert result["publishable"] is False and result["blockers"]
    statuses = {s["name"]: s["status"] for s in result["steps"]}
    assert statuses["resolve"] == statuses["workspace"] == statuses["upstream"] == "ok"
    assert statuses["configure"] == "failed" and statuses["build-verify"] == "skipped"
    directory = Path(result["directory"])
    assert bundle.verify_seal(directory) == result["content_sha256"]
    assert (directory / "SUMMARY.md").is_file()
    assert support.git(source, "status", "--porcelain", "--", "infra") == ""
    listed = bundle.list_proposals(tmp_path / "home")
    assert [(p["id"], p["publishable"]) for p in listed] == [(result["id"], False)]

    second = prepare.retest(
        tmp_path / "home", result["id"], source, runner=FakeRunner(), environ=ENVIRON, log=lambda _: None
    )
    assert second["id"] == result["id"] + "-r2" and second["publishable"] is False
    assert second["content_sha256"] != result["content_sha256"]
    assert {"resolve", "upstream", "tests"} <= {s["name"] for s in second["steps"]}
    assert bundle.verify_seal(directory) == result["content_sha256"]
    assert len(bundle.list_proposals(tmp_path / "home")) == 2

    third = prepare.retest(
        tmp_path / "home",
        result["id"],
        source,
        rebuild=True,
        runner=FakeRunner(),
        environ=ENVIRON,
        log=lambda _: None,
    )
    built = [(s["name"], s["status"]) for s in third["steps"] if s["name"] in {"ingest-command", "ingest"}]
    assert built == [("ingest-command", "failed"), ("ingest", "skipped")] and third["publishable"] is False
    assert third["id"] == result["id"] + "-r3"

    # A revision of a revision works in the same first workspace.
    fourth = prepare.retest(
        tmp_path / "home", third["id"], source, runner=FakeRunner(), environ=ENVIRON, log=lambda _: None
    )
    assert fourth["id"] == result["id"] + "-r4" and fourth["workspace"] == f"work/{result['id']}"


def test_the_shrink_guard_baseline_is_the_base_commit_not_the_workspace(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    base = support.make_repo(repo, {"infra/demo-manifests/s/active_pointer.json": '{"v": "served"}'})
    (repo / "infra/demo-manifests/s/active_pointer.json").write_text('{"v": "newer"}', encoding="utf-8")
    made = preparation(tmp_path, FakeRunner())
    made.worktree, made.base = repo, base
    made.copy_from_base("infra/demo-manifests/s", tmp_path / "seed")
    assert (tmp_path / "seed" / "active_pointer.json").read_text(encoding="utf-8") == '{"v": "served"}'
    with pytest.raises(RefreshError, match="not in the base commit"):
        made.copy_from_base("infra/demo-manifests/none", tmp_path / "seed2")


def test_a_failed_command_is_reported_by_its_exception_line() -> None:
    output = (
        'Traceback (most recent call last):\n  File "x"\n'
        "foss_mcp.indexing.generation_manifest.PublishSafetyError: refusing to publish: examples fell"
    )
    proc = subprocess.CompletedProcess(["x"], 1, "", output)
    assert prepare._exit_reason("ingest.py", proc, {}) == (
        "ingest.py exited 1: foss_mcp.indexing.generation_manifest.PublishSafetyError: refusing to publish: "
        "examples fell"
    )


def test_preparing_the_pinned_commit_again_is_refused(tmp_path: Path) -> None:
    source = tmp_path / "source"
    support.copy_config(source)
    upstream = tmp_path / "upstream"
    head = support.make_repo(upstream / "o" / "r", {"README.md": "x"})
    (source / "infra/helm/foss-mcp").mkdir(parents=True)
    (source / "infra/helm/foss-mcp/values.yaml").write_text(
        support.chart([("zz", "python", "o/r", head)]), encoding="utf-8"
    )
    support.make_repo(source, {})
    options = prepare.Options(library="zz_python", home=tmp_path / "home", source_repo=source)
    with pytest.raises(RefreshError, match="already pinned"):
        prepare.run(options, upstream=support.local_git(upstream), log=lambda _: None)


def test_candidates_put_security_repins_first_and_skip_proposed_commits() -> None:
    snapshot = {
        "repositories": {
            "o/low": {
                "classification": {"class": "launchable", "score": 1},
                "library": "low_go",
                "head": "b",
                "repository": "o/low",
            },
            "o/high": {
                "classification": {"class": "launchable", "score": 9},
                "library": "high_go",
                "head": "c",
                "repository": "o/high",
            },
            "o/done": {
                "classification": {"class": "served", "score": None},
                "library": "done_go",
                "head": "d",
                "repository": "o/done",
            },
        }
    }
    report = {
        "libraries": [
            {
                "pilot": "new_go",
                "priority": "new-release",
                "head": "n",
                "indexed_commit": "x",
                "repository": "o/n",
            },
            {
                "pilot": "sec_go",
                "priority": "security",
                "head": "s",
                "indexed_commit": "x",
                "repository": "o/s",
            },
            {
                "pilot": "cur_go",
                "priority": "current",
                "head": "x",
                "indexed_commit": "x",
                "repository": "o/c",
            },
        ]
    }
    found = prepare.candidates(snapshot, report, [{"library": "high_go", "commit": "c"}])
    assert [c["library"] for c in found] == ["sec_go", "low_go", "new_go"]


def test_local_user_paths_are_removed_from_the_proposal_record(tmp_path: Path) -> None:
    home = tmp_path / "refresh-home"
    spellings = [str(home), home.as_posix(), repr(str(home)), str(Path.home() / "x")]
    cleaned = prepare.without_local_paths({"steps": [{"detail": text} for text in spellings]}, home)
    text = str(cleaned)
    assert "<refresh-home>" in text and "<user-home>" in text
    assert str(tmp_path.name) not in text and Path.home().name + "\\" not in text


def test_the_checks_of_the_base_are_collected_as_ids_under_the_projects_quiet_option(tmp_path: Path) -> None:
    root = tmp_path / "base"
    (root / "tests").mkdir(parents=True)
    settings = ["[tool.pytest.ini_options]", 'addopts = "-q"', ""]
    (root / "pyproject.toml").write_text("\n".join(settings), encoding="utf-8")
    (root / "tests" / "test_one.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    made = preparation(tmp_path, prepare.default_runner)
    made.environ = dict(os.environ)
    assert made.collected(root, ["tests/test_one.py"]) == {"tests/test_one.py::test_a"}
    with pytest.raises(RefreshError, match="no check could be collected"):
        made.collected(root, ["tests/test_missing.py"])


def test_the_size_ceiling_is_read_from_the_test_that_owns_it() -> None:
    settings = load_config(support.REPO_ROOT, "onboarding")
    assert prepare.size_ceiling(support.REPO_ROOT, settings) == 100_000_000


def test_junit_failures_are_read_with_their_files(tmp_path: Path) -> None:
    report = tmp_path / "r.xml"
    report.write_text(
        '<testsuites><testsuite><testcase classname="tests.a" name="test_x" file="tests/a.py">'
        '<failure message="assert 33 == 32&#10;more"/></testcase><testcase classname="tests.a" name="test_y" '
        'file="tests/a.py"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    failures, totals = prepare.parse_junit(report)
    assert totals == {"tests": 2, "skipped": 0}
    assert failures == [{"id": "tests/a.py::test_x", "file": "tests/a.py", "message": "assert 33 == 32"}]


def test_diff_summaries_count_changed_pilots_and_unallowed_losses() -> None:
    generation = {
        "pilots": {
            "a/go": {"status": "unchanged"},
            "z/go": {
                "status": "added",
                "symbols": {"added_count": 3, "removed_count": 0, "changed_count": 0},
                "examples": {"delta": 2},
                "documentation": {"delta": 1},
                "members": {"delta": 5},
            },
        }
    }
    summary = prepare.summarise_generation_diff(generation)
    assert summary["pilots_changed"] == 1 and summary["pilots"]["z/go"]["added_count"] == 3
    answers = {"totals": {"lost": 2}, "lost": [{"id": "q1"}, {"id": "q2", "allowed": "why"}]}
    assert prepare.summarise_answer_diff(answers)["lost"] == 1


def test_the_tests_a_preparation_runs_never_include_end_to_end() -> None:
    selected = load_config(support.REPO_ROOT, "onboarding")["tests"]
    assert not [t for t in selected if t.startswith("tests/e2e") or t in ("tests", "tests/")]


SEGMENTS = [
    ["mkdir", "-p", "/tmp/h"],
    ["python", "/app/infra/build_chunks.py", "--out", "x"],
    ["python", "/app/infra/ingest.py", "--chunks", "y"],
]


def link_folder(link: Path, target: Path) -> None:
    """A folder link that needs no privilege: a junction on Windows, a symbolic link elsewhere."""
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


class Containers(FakeRunner):
    """Writes into each step's output folder what that step's container would write."""

    def __init__(self, hostile: Path | None = None) -> None:
        super().__init__()
        self.hostile = hostile

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        done = super().__call__(command, **kwargs)
        if command[1:2] != ["run"]:
            return done
        mount = next(p for p in command if p.endswith(":/data/manifests"))
        output = Path(mount.removesuffix(":/data/manifests"))
        label = command[command.index("--name") + 1].rsplit("-", 2)[1]
        if label == "build":
            if self.hostile:
                link_folder(output / "_refresh", self.hostile)
            else:
                (output / "_refresh").mkdir()
                (output / "_refresh" / "zz_python_chunks.json").write_text('{"chunks": [1]}', "utf-8")
        elif label == "ingest":
            scope = output / "zz__python__self_extracted"
            scope.mkdir(parents=True)
            (scope / "active_pointer.json").write_text('{"v": 1}', "utf-8")
            generation = {"payload": {"vector_index": {"dimension": 4096, "points": []}}}
            (scope / "generation__1.json").write_text(json.dumps(generation), "utf-8")
        elif self.hostile:
            link_folder(output / "recent_releases_zz_python.json", self.hostile)
        else:
            (output / "recent_releases_zz_python.json").write_text("{}", "utf-8")
        return done


def building(tmp_path: Path, runner: FakeRunner) -> prepare.Preparation:
    made = preparation(tmp_path, runner)
    made.job = {"memory": "1g", "segments": SEGMENTS, "dimension": 4096}
    made.family, made.platform, made.kind, made.commit = "zz", "python", "new", "c" * 40
    made.work, made.reports = tmp_path / "work", tmp_path / "reports"
    made.reports.mkdir()
    made.logs.mkdir()
    made.entry = {"library": {"repository": "o/r"}}
    return made


def test_the_real_steps_give_the_gateway_to_ingest_py_alone(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(prepare, "find_tool", lambda name: name)
    runner = Containers()
    made = building(tmp_path, runner)
    made.build_verify()
    made.ingest()
    made.sidecars()
    runs = [(c, e) for c, e in runner.calls if c[:2] == ["docker", "run"]]
    scripts = [c[-1] for c, _ in runs]
    assert [("build_chunks.py" in s, "ingest.py" in s, "fetch_recent_releases.py" in s) for s in scripts] == [
        (True, False, False),
        (False, True, False),
        (False, False, True),
    ]
    holds = [(prepare.GATEWAY_KEY in c, SECRET in e.values()) for c, e in runs]
    assert holds == [(False, False), (True, True), (False, False)]
    for _, environment in (runs[0], runs[2]):
        assert not {"GITHUB_TOKEN", "SOME_API_KEY", "REGISTRY_PASSWORD"} & set(environment)
    # No folder the upstream code could write is mounted into the container that holds the key.
    folders = [next(p for p in c if p.endswith(":/data/manifests")) for c, _ in runs]
    assert len(set(folders)) == 3


def test_a_link_written_by_the_build_container_is_refused_and_nothing_is_copied(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(prepare, "find_tool", lambda name: name)
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "zz_python_chunks.verification.json").write_text('["host file"]', "utf-8")
    made = building(tmp_path, Containers(hostile=outside))
    with pytest.raises(RefreshError, match="not a plain file"):
        made.build_verify()
    assert not list(made.reports.iterdir())


def test_a_link_written_by_the_sidecar_container_is_refused(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(prepare, "find_tool", lambda name: name)
    outside = tmp_path / "private"
    outside.mkdir()
    made = building(tmp_path, Containers(hostile=outside))
    with pytest.raises(RefreshError, match="links, not files"):
        made.sidecars()
    assert not hasattr(made, "sidecar_dir")


def test_only_the_two_expected_commands_may_be_rendered() -> None:
    prepare.check_chain(SEGMENTS)
    for segments in (
        [*SEGMENTS, ["curl", "x"]],
        [SEGMENTS[0], SEGMENTS[1], ["python", "-c", "print()"]],
        [SEGMENTS[0], SEGMENTS[2], SEGMENTS[1]],
    ):
        with pytest.raises(RefreshError, match="not exactly"):
            prepare.check_chain(segments)


def test_the_prepared_repository_has_no_remote_and_the_source_is_untouched(tmp_path: Path) -> None:
    source = tmp_path / "source"
    base = support.make_repo(source, {"a.txt": "a"})
    made = preparation(tmp_path, FakeRunner())
    made.options.source_repo, made.base = source, base
    made.work = tmp_path / "work"
    made.worktree, made.logs, made.reports = made.work / "repo", made.work / "logs", made.work / "reports"
    made.workspace()
    assert support.git(made.worktree, "remote") == ""
    assert (made.worktree / "a.txt").is_file()
    assert support.git(source, "rev-parse", "HEAD") == base
    assert support.git(source, "status", "--porcelain") == ""


def checking(tmp_path: Path, files: dict[str, str]) -> prepare.Preparation:
    root = tmp_path / "prepared"
    (root / "tests").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = "-q"\n', "utf-8")
    for name, text in files.items():
        (root / "tests" / name).write_text(text, "utf-8")
    made = preparation(tmp_path, prepare.default_runner)
    made.environ = dict(os.environ)
    made.worktree, made.reports = root, tmp_path / "reports"
    made.reports.mkdir()
    return made


def test_checks_that_did_not_run_never_count_as_failing_on_the_base_too(tmp_path: Path) -> None:
    made = checking(tmp_path, {"test_good.py": "def test_a():\n    pass\n", "test_bad.py": "def (:\n"})
    with pytest.raises(RefreshError, match="did not run the checks"):
        made.pytest(made.worktree, ["tests/test_good.py", "tests/test_bad.py"], "tests")
    failures, totals = made.pytest(made.worktree, ["tests/test_good.py"], "good")
    assert failures == [] and totals["tests"] == 1


def test_without_any_listed_check_the_whole_suite_is_not_run_instead(tmp_path: Path) -> None:
    made = checking(tmp_path, {"test_good.py": "def test_a():\n    pass\n"})
    made.settings = {**made.settings, "tests": ["tests/test_gone.py"]}
    with pytest.raises(RefreshError, match="none of the checks"):
        made.tests()
    assert not list(made.reports.iterdir())
