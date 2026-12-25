# Gate-exit reliability and throughput: design notes (2026-12-25)

Not a taskcard: `ops/**` is in `GLOBAL_DENY` (`ops/gatectl.py:53-65`), so no taskcard may
ever declare write_paths there. Changes to `ops/gatecli.py`, `ops/gateverify.py` or
`ops/gateparallel.py` are supervisor-direct commits (`chore(ops): ... (supervisor)`,
confirmed against `git log --follow -- ops/gateparallel.py`), never a dispatched worker.
This file is a parked design note on its own branch, to be applied as a direct supervisor
edit once gate-exit trial 1's report is written and committed - not before, per the
standing instruction not to touch main's `ops/` or anything else until then.

## Why: trial 1's own receipts, read directly

Of the 57 cards `git status` showed as modified (gate-exit's `persist="on_fail"` only
rewrites a receipt when a card now fails, so every one of these is a card that failed
re-verification), read-only inspection of `evidence/build/G3/<card>/receipt.json` and
`stdout.log` found:

- 32: `ModuleNotFoundError: No module named 'verify_package_registry'` -
  `infra/fetch_product_reference.py:79`'s bare `from verify_package_registry import ...`
  needs `infra/` on `PYTHONPATH`; `ops/gateverify.py` never sets it for the subprocess
  pytest calls it makes in each `.gatectl-worktrees/venv-*`. Confirmed directly: the same
  import fails this way with `PYTHONPATH` empty, collects fine with it set to the repo
  root, `src` and `infra`.
- 12: timeout (each card's own configured `timeout_seconds`, 180s-3000s, exceeded).
- 6: `FLAKY: the two clean runs disagreed`.
- 1: Windows socket exhaustion (`errno=10048`) mid-test.
- 3: `VACUOUS CHECKS: the suite still passed with the falsifier applied` - the plan's own
  pre-approved category, not a bug.
- 1: falsifier base commit no longer resolves against current HEAD - also the plan's own
  pre-approved category.
- 2 (TC-538, TC-583) not yet classified; need a closer look, not assumed environmental.

Machine state during the trial (read-only, nothing stopped): 24 physical / 32 logical
cores, only ~4.8 of 63.7 GB RAM free, 68% CPU load, well over a dozen Python processes
from this trial plus an unrelated concurrent session's own jobs.

## Root cause, code-verified (not assumed)

- `ops/gatecli.py:1355`: `cmd_gate_exit` runs cards with
  `ThreadPoolExecutor(max_workers=4)`.
- `ops/gateparallel.py`: `SMALL_CHECK_TESTS = 500`, `DEFAULT_WORKERS = 12`. A check whose
  card `min_tests >= 500` gets `-n 12 --dist loadfile` appended; `SERIAL_ONLY_HINTS =
  ("tests/e2e",)` keeps a single check from double-starting containers, but nothing stops
  two DIFFERENT concurrently-running cards from both being large.
- Worst case: 4 concurrent cards x 12 workers = 48 pytest processes against 32 logical
  cores - this oversubscription is the direct, verified explanation for the 12 timeouts,
  6 flaky results and 1 socket-exhaustion failure above.
- `scripts/ci_check.sh`'s pytest step (`run_step pytest "$PY" -m pytest -q`) has no
  `-n`/xdist flag at all - fully serial, ~70-90 minutes by its own comment in
  `ops/gateparallel.py`.
- `gate-exit`'s argparse subparser (`ops/gatecli.py:1890-1891`) takes only a bare `gate`
  positional argument - no card subset, no resume/cache.

## The fix, as four pieces (same files `ops/gateverify.py`, `ops/gatecli.py`,
## `ops/gateparallel.py`, plus their existing test files, already own)

1. **PYTHONPATH correctness.** `ops/gateverify.py`'s subprocess environment construction
   must explicitly set `PYTHONPATH` to the worktree root, `src` and `infra` - the same
   convention every taskcard's own `inputs` field already documents for a human running
   the same command by hand - rather than relying on whatever the launching shell
   happened to export. Regression test: run a check importing
   `infra.fetch_product_reference` inside a deliberately-PYTHONPATH-stripped subprocess
   and assert it still collects.
2. **A real process-count ceiling.** `cmd_gate_exit`'s card concurrency and
   `gateparallel`'s per-check worker count must jointly respect a ceiling on total
   pytest-worker processes in flight (so 4 big concurrent checks can never together ask
   for 48 workers on a 32-logical-core box), extend the `tests/e2e` single-container rule
   across concurrently-running DIFFERENT cards (not just within one check), and start the
   longest-running cards first (by their own stored `duration_s` history). Keep today's
   card concurrency, 4, as the default - this is a ceiling added on top, not a new
   default.
3. **A commit-keyed resume cache.** Persist a per-card result keyed to (card id, head
   commit, the same fingerprint `gatectl verify` already records: python version,
   platform, lock hash) so an interrupted gate-exit run can resume without re-running
   cards already cleanly verified AT THAT SAME commit. A cached result whose key does not
   match the current commit or fingerprint must never be reused. Reuse the existing
   fingerprint block in the receipt writer; do not invent a second one.
4. **A `--card` subset mode**, repeatable, for checking a fix quickly. Wired so
   `cmd_gate_exit` refuses to print a MET verdict or write a gate-exit report when a
   `--card` subset was used - only a run over every live card in the gate may conclude
   MET.

Every card still gets its two clean runs and its falsifier at the final commit, exactly
as the standing rule requires: no skipped tests, no loosened timeout, no softened check -
neither in these changes themselves nor by way of the ceiling/resume/subset features
being misused later to skip real verification.

## Sequencing

Do not measure, benchmark, or run any heavy test sweep for this while gate-exit trial 1
is still running. Write the code and its own unit tests now if useful, but the real 4 vs
8 vs 12 concurrency comparison this change exists to enable happens only after trial 1's
report is written and committed, and only once the fix itself is safely on main via a
direct supervisor commit (never a dispatched worker, never while gate-exit's own process
has `ops/gatecli.py` loaded and running).
