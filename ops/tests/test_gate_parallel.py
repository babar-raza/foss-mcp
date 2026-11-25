"""The gate runs tests in parallel (2026-11-25).

Parallel execution changes only how tests run. These tests pin that: serial when switched off or when the
plugin cannot be installed, never parallel for the container tests, and the review step runs the whole offline
suite (not only the related files) when it can run it in parallel.
"""

from __future__ import annotations

import inspect

import gatecli as C
import gateparallel as PAR
import gateverify as V
import pytest


def _ready(_py) -> bool:
    return True


def _absent(_py) -> bool:
    return False


@pytest.fixture(autouse=True)
def _default_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PAR.WORKERS_ENV, raising=False)


def test_default_is_twelve_workers_one_file_per_worker() -> None:
    assert PAR.parallel_args("py", ready=_ready) == ["-n", "12", "--dist", "loadfile"]


@pytest.mark.parametrize("value", ["0", "1", "-3"])
def test_the_switch_forces_a_serial_run(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv(PAR.WORKERS_ENV, value)
    assert PAR.parallel_args("py", ready=_ready) == []


def test_an_unparsable_worker_count_means_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PAR.WORKERS_ENV, "many")
    assert PAR.worker_count() == PAR.DEFAULT_WORKERS


def test_without_the_plugin_the_run_stays_serial() -> None:
    command = "python -m pytest tests/deploy -q"
    assert PAR.parallel_args("py", ready=_absent) == []
    assert PAR.parallelize_command(command, "py", ready=_absent) == command


def test_a_pytest_check_gains_the_parallel_arguments() -> None:
    command = "python -m pytest tests/deploy tests/conformance -q -rfE -p no:cacheprovider"
    assert PAR.parallelize_command(command, "py", ready=_ready) == f"{command} -n 12 --dist loadfile"


@pytest.mark.parametrize(
    "command",
    [
        "python ops/gatectl.py validate",
        "python -m pytest tests/e2e/test_pdf_net_live_content.py -q",
        "python -m pytest tests/deploy -n 4 -q",
    ],
)
def test_other_checks_are_left_alone(command: str) -> None:
    assert PAR.parallelize_command(command, "py", ready=_ready) == command


def test_a_small_check_stays_serial_and_a_large_one_is_parallel() -> None:
    command = "python -m pytest tests/conformance -q"
    assert PAR.parallelize_command(command, "py", min_tests=92, ready=_ready) == command
    assert PAR.parallelize_command(command, "py", min_tests=3000, ready=_ready).endswith("--dist loadfile")


def test_the_plugin_is_installed_once_when_missing_and_pinned_by_hash() -> None:
    calls: list[list[str]] = []

    def run(argv: list[str]) -> int:
        calls.append(argv)
        return 1 if len(calls) == 1 else 0

    assert PAR.plugin_ready("py", run=run) is True
    assert "--require-hashes" in calls[1] and "--no-deps" in calls[1]
    pinned = PAR.REQUIREMENTS.read_text(encoding="utf-8")
    assert pinned.count("--hash=sha256:") == 2 and "pytest-xdist==" in pinned


def test_a_failed_install_means_serial_not_an_error() -> None:
    assert PAR.plugin_ready("py", run=lambda _argv: 1) is False


def test_the_full_selection_covers_both_test_trees_without_container_or_recursive_tests() -> None:
    tests = {
        "tests/deploy/test_a.py": "x = 1",
        "tests/e2e/test_live.py": "x = 1",
        "tests/infra/test_hook.py": "run([" + C.CL.CI_HINTS[0] + "])",
        "ops/tests/test_b.py": "x = 1",
    }
    assert C.full_suite_selection(tests) == [
        "tests",
        "ops/tests",
        "--ignore=tests/e2e",
        "--ignore=tests/infra/test_hook.py",
    ]


def test_review_and_card_checks_use_the_parallel_runner() -> None:
    assert "PAR.parallelize_command(" in inspect.getsource(V.run_checks)
    review = inspect.getsource(C._review_related_tests)
    assert "full_suite_selection(texts)" in review
    assert "PAR.parallel_args(" in inspect.getsource(C._run_related_once)


def test_only_a_card_that_can_change_the_product_runs_the_whole_suite() -> None:
    assert C.touches_product(["docs/ROUND2_REVIEW.md", "tests/audit/probes/ws_i.yaml"]) is False
    for path in ("src/x.py", "infra/demo-manifests/a/**", "config/known_defects/a.yaml", "scripts/audit/**"):
        assert C.touches_product(["docs/a.md", path]) is True
    review = inspect.getsource(C._review_related_tests)
    assert (
        "touches_product(" in review
        and "REVIEW_SUITE_ENV" in review
        and C.REVIEW_SUITE_ENV == "FOSS_MCP_REVIEW_SUITE"
    )


def test_the_second_attempt_runs_only_the_failed_files_serially() -> None:
    calls: list[tuple[list[str], bool]] = []

    def run(files: list[str], head: str, parallel: bool) -> tuple[bool, str, list[str]]:
        calls.append((files, parallel))
        return (not parallel), "out", ["tests/b/test_two.py"] if parallel else []

    ok, _ = C.related_with_one_retry(C.related_runner(["tests/a", "tests/b"], "head", run), 2)
    assert ok is True
    assert calls == [(["tests/a", "tests/b"], True), (["tests/b/test_two.py"], False)]


def test_unnamed_failures_make_the_second_attempt_run_everything_and_a_real_failure_stays_rejected() -> None:
    calls: list[tuple[list[str], bool]] = []

    def run(files: list[str], head: str, parallel: bool) -> tuple[bool, str, list[str]]:
        calls.append((files, parallel))
        return False, "boom", []

    ok, out = C.related_with_one_retry(C.related_runner(["tests/a"], "head", run), 1)
    assert ok is False and "failed on both attempts" in out
    assert calls == [(["tests/a"], True), (["tests/a"], False)]


def test_failed_files_are_read_from_the_junit_report() -> None:
    report = (
        '<testsuites><testsuite><testcase classname="tests.release.test_x" name="a"><failure/></testcase>'
        '<testcase classname="tests.mcp.tools.test_y.TestZ" name="b"><error/></testcase>'
        '<testcase classname="tests.ok.test_fine" name="c"/></testsuite></testsuites>'
    )
    assert C.failed_test_files(report) == ["tests/mcp/tools/test_y.py", "tests/release/test_x.py"]
    assert (
        C.failed_test_files('<testsuite><testcase classname="" name="a"><error/></testcase></testsuite>')
        == []
    )
    assert C.failed_test_files("not xml") == []
