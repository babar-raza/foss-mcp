"""Parallel test execution for the gate (2026-11-25).

A full test sweep takes about 70 minutes on one core of a 32-core host, and the gate ran card checks and the
related tests serially. This module runs them with pytest-xdist. It changes only HOW tests run: the same tests
run, a skip is still rejected, two clean runs must still agree on exit codes and the falsifier must still fail.

The plugin is installed from ``ops/parallel-requirements.txt`` (pinned by version and hash). If it cannot be
installed, or ``FOSS_MCP_GATE_WORKERS`` is 0 or 1, everything runs serially as before. The worker count is passed
on the command line, never through ``PYTEST_ADDOPTS``: some tests start pytest themselves and an inherited
environment variable would make those nested runs parallel too.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

REQUIREMENTS = Path(__file__).resolve().parent / "parallel-requirements.txt"
WORKERS_ENV = "FOSS_MCP_GATE_WORKERS"
DEFAULT_WORKERS = 12
# One file stays on one worker, so module-scoped fixtures behave as they do serially.
DISTRIBUTION = "loadfile"
# These start containers under fixed compose project names and ports: two at once collide.
SERIAL_ONLY_HINTS = ("tests/e2e",)
# A card check below this many tests (its own ``min_tests``) stays serial: starting the workers costs more than
# they save. First measurement: a 92-test check took 9.0 and 6.3 minutes in parallel against about 4.5 serially.
SMALL_CHECK_TESTS = 500
# 2026-12-26 (docs/gate_exit_speedup_design_2026-12-25.md, "a real process-count ceiling"): the
# 2026-12-25 gate-exit trial oversubscribed a 32-logical-core box (4 concurrent cards x 12
# workers each = 48 pytest-worker processes), the verified cause of 12 timeouts, 6 flaky results
# and 1 socket-exhaustion failure. This bounds the TOTAL pytest-worker processes any number of
# concurrently-running cards may ask for at once; it is a ceiling added on top of
# ``DEFAULT_WORKERS``, never a new default for the ordinary one-card-at-a-time case.
TOTAL_WORKER_CEILING_ENV = "FOSS_MCP_GATE_TOTAL_WORKERS"


def total_worker_ceiling(environ: dict[str, str] | None = None) -> int:
    """The configured ceiling on pytest-worker processes in flight across every concurrently
    running card; an unset or unparsable value falls back to the host's own logical core count
    (the same quantity the 2026-12-25 trial's oversubscription was measured against)."""
    raw = (os.environ if environ is None else environ).get(TOTAL_WORKER_CEILING_ENV, "")
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value > 0:
        return value
    return os.cpu_count() or DEFAULT_WORKERS


def worker_count(environ: dict[str, str] | None = None, concurrent_cards: int = 1) -> int:
    """The configured number of workers for one check; anything unparsable means the default.

    ``concurrent_cards`` is the number of OTHER cards whose own checks may be running at the same
    time (gate-exit's own card concurrency); when more than one, the total ceiling
    (``total_worker_ceiling``) is divided across them, so N big concurrent checks can never
    together ask for more than the ceiling's worth of processes. With the default
    ``concurrent_cards=1`` (every caller before this ceiling existed, and ``gatectl verify`` on
    a single card), behaviour is unchanged."""
    raw = (os.environ if environ is None else environ).get(WORKERS_ENV, "")
    try:
        value = int(raw)
    except ValueError:
        value = DEFAULT_WORKERS
    value = max(value, 0)
    if value <= 1 or concurrent_cards <= 1:
        return value
    ceiling = total_worker_ceiling(environ)
    return max(1, min(value, ceiling // max(concurrent_cards, 1)))


def _run(argv: list[str]) -> int:
    return subprocess.run(argv, capture_output=True, text=True, timeout=600).returncode


def plugin_ready(py: Path | str, run: Callable[[list[str]], int] = _run) -> bool:
    """True when ``py`` can import xdist, installing the pinned plugin once if it cannot."""
    probe = [str(py), "-c", "import xdist, execnet"]
    try:
        if run(probe) == 0:
            return True
        install = [
            str(py),
            "-m",
            "pip",
            "install",
            "--quiet",
            "--require-hashes",
            "--no-deps",
            "-r",
            str(REQUIREMENTS),
        ]
        return run(install) == 0 and run(probe) == 0
    except (OSError, subprocess.SubprocessError):
        return False


def parallel_args(
    py: Path | str, ready: Callable[[Path | str], bool] = plugin_ready, concurrent_cards: int = 1
) -> list[str]:
    """The pytest arguments that make a run parallel, or nothing when it must stay serial."""
    workers = worker_count(concurrent_cards=concurrent_cards)
    if workers <= 1 or not ready(py):
        return []
    return ["-n", str(workers), "--dist", DISTRIBUTION]


def parallelize_command(
    command: str,
    py: Path | str,
    min_tests: int | None = None,
    ready: Callable[[Path | str], bool] = plugin_ready,
    concurrent_cards: int = 1,
) -> str:
    """A card check command with the parallel arguments appended.

    Left unchanged when it is not a ``-m pytest`` command, already names a worker count, is a small check,
    or runs the container tests that cannot share a machine with a copy of themselves.
    """
    if min_tests is not None and min_tests < SMALL_CHECK_TESTS:
        return command
    tokens = command.split()
    if "-m pytest" not in command or "-n" in tokens or any(h in command for h in SERIAL_ONLY_HINTS):
        return command
    args = parallel_args(py, ready, concurrent_cards=concurrent_cards)
    return f"{command} {' '.join(args)}" if args else command
