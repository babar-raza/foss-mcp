"""run_checks' subprocess environment must not depend on what the launching shell
exported (2026-12-25, found during a gate-exit trial: 32 cards failed with
ModuleNotFoundError because PYTHONPATH was never set, and two more, TC-805/TC-538,
silently lost live-marked tests because FOSS_MCP_NETWORK_TESTS was never opted in for
a network:true card).
"""

from __future__ import annotations

from pathlib import Path

import gateverify as V
import pytest


def _run_checks_env(monkeypatch: pytest.MonkeyPatch, network: bool) -> dict[str, str]:
    captured: dict[str, dict[str, str]] = {}

    def fake_run(cmd, cwd, env, timeout):  # noqa: ANN001 - test double
        captured["env"] = env
        return 0, "", ""

    monkeypatch.setattr(V, "run", fake_run)
    card = {
        "network": network,
        "checks": [{"command": "{python} -m pytest -q"}],
    }
    wt = Path("/work") if network else Path("E:/wt")
    py = wt / "venv" / "Scripts" / "python.exe"
    V.run_checks(card, wt, py, log_lines=[], runner="host")
    return captured["env"]


def test_pythonpath_covers_repo_root_src_and_infra_of_the_verified_worktree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wt = Path("E:/wt")
    env = _run_checks_env(monkeypatch, network=False)
    # Built from the `wt` passed to run_checks (the worktree actually under
    # verification), not the module's own REPO - a different card can be verified
    # in a different worktree in the same process.
    for expected_root in (str(wt), str(wt / "src"), str(wt / "infra")):
        assert expected_root in env["PYTHONPATH"], (
            f"{expected_root!r} missing from PYTHONPATH {env['PYTHONPATH']!r}"
        )


def test_offline_card_gets_no_network_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _run_checks_env(monkeypatch, network=False)
    assert env["GATECTL_OFFLINE"] == "1"
    assert "FOSS_MCP_NETWORK_TESTS" not in env


def test_network_card_gets_the_live_test_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    env = _run_checks_env(monkeypatch, network=True)
    assert "GATECTL_OFFLINE" not in env
    assert env["FOSS_MCP_NETWORK_TESTS"] == "1"
