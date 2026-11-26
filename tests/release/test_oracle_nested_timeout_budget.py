"""G3/TC-896 (REQ-G3-010): pins the wall-clock budget of the nested pytest runs inside
``test_oracle_inherited_verification.py`` and ``test_oracle_shell_resolution.py``.

Both files re-run existing oracle suites (which use docker) in a nested pytest subprocess. The
earlier hard-coded ``timeout=280`` was exceeded under ordinary host load and rejected unrelated
cards. This reads each file's real, current source and parses it (never imports or runs it), so it
stays fast and offline. For each file it requires:

1. a module-level ``NESTED_SUITE_TIMEOUT_SECONDS`` integer of at least 1200;
2. every nested suite run -- each ``subprocess.run`` call other than the ``--collect-only`` one --
   to pass exactly that name as its ``timeout``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

RELEASE_TESTS_DIR = Path(__file__).resolve().parent
TARGET_FILES = (
    "test_oracle_inherited_verification.py",
    "test_oracle_shell_resolution.py",
)
CONSTANT_NAME = "NESTED_SUITE_TIMEOUT_SECONDS"
MIN_ACCEPTABLE_TIMEOUT_SECONDS = 1200


def _parse(file_name: str) -> ast.Module:
    return ast.parse((RELEASE_TESTS_DIR / file_name).read_text(encoding="utf-8"))


def _module_level_values(tree: ast.Module) -> list[ast.expr]:
    """The value of every module-level plain assignment to ``CONSTANT_NAME``."""
    return [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == CONSTANT_NAME for target in node.targets)
    ]


def _nested_suite_runs(tree: ast.Module) -> list[ast.Call]:
    """Every ``subprocess.run`` call whose arguments do not include ``--collect-only``."""
    runs: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or ast.unparse(node.func) != "subprocess.run":
            continue
        collect_only = any(
            isinstance(child, ast.Constant) and child.value == "--collect-only" for child in ast.walk(node)
        )
        if not collect_only:
            runs.append(node)
    return runs


@pytest.mark.parametrize("file_name", TARGET_FILES)
def test_the_nested_suite_budget_constant_exists_and_has_enough_headroom(file_name: str) -> None:
    values = _module_level_values(_parse(file_name))
    assert len(values) == 1, f"{file_name} must assign {CONSTANT_NAME} exactly once at module level"
    value = values[0]
    assert isinstance(value, ast.Constant) and type(value.value) is int, (
        f"{file_name}: {CONSTANT_NAME} must be a plain integer literal, got {ast.unparse(value)}"
    )
    assert value.value >= MIN_ACCEPTABLE_TIMEOUT_SECONDS, (
        f"{file_name}: {CONSTANT_NAME} is {value.value}s, below the "
        f"{MIN_ACCEPTABLE_TIMEOUT_SECONDS}s floor a loaded host needs"
    )


@pytest.mark.parametrize("file_name", TARGET_FILES)
def test_the_nested_suite_run_really_uses_the_budget_constant(file_name: str) -> None:
    runs = _nested_suite_runs(_parse(file_name))
    assert runs, f"{file_name}: found no nested suite subprocess.run call to check"
    for run in runs:
        timeouts = [ast.unparse(keyword.value) for keyword in run.keywords if keyword.arg == "timeout"]
        assert timeouts == [CONSTANT_NAME], (
            f"{file_name} line {run.lineno}: the nested suite run must pass timeout={CONSTANT_NAME}, "
            f"got {timeouts or 'no timeout'}"
        )
