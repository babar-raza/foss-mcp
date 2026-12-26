"""gate-exit speed changes (2026-12-26, docs/gate_exit_speedup_design_2026-12-25.md).

Four pieces, each pinned here: a card-concurrency setting, a total pytest-worker ceiling shared
across concurrently-running cards, a commit+fingerprint-keyed --resume cache, and a repeatable
--card subset run that can never conclude MET. Every new knob's default must reproduce today's
existing behaviour exactly - that is what "no check gets weaker" means for this change.
"""

from __future__ import annotations

import inspect

import gatecli as C
import gateparallel as PAR
import pytest


# --------------------------------------------------------------------------
# total_worker_ceiling / worker_count(concurrent_cards=...)
# --------------------------------------------------------------------------
def test_an_unset_ceiling_falls_back_to_the_host_cpu_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PAR.TOTAL_WORKER_CEILING_ENV, raising=False)
    monkeypatch.setattr(PAR.os, "cpu_count", lambda: 32)
    assert PAR.total_worker_ceiling() == 32


def test_an_unparsable_ceiling_also_falls_back_to_cpu_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PAR.TOTAL_WORKER_CEILING_ENV, "lots")
    monkeypatch.setattr(PAR.os, "cpu_count", lambda: 32)
    assert PAR.total_worker_ceiling() == 32


def test_a_configured_ceiling_is_used_as_is(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PAR.TOTAL_WORKER_CEILING_ENV, "16")
    assert PAR.total_worker_ceiling() == 16


def test_one_card_at_a_time_is_unchanged_by_the_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PAR.WORKERS_ENV, raising=False)
    monkeypatch.setenv(PAR.TOTAL_WORKER_CEILING_ENV, "4")
    # concurrent_cards=1 is every pre-existing call site; the ceiling must not apply to it.
    assert PAR.worker_count() == PAR.DEFAULT_WORKERS
    assert PAR.worker_count(concurrent_cards=1) == PAR.DEFAULT_WORKERS


def test_several_concurrent_cards_divide_the_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PAR.WORKERS_ENV, raising=False)
    monkeypatch.setenv(PAR.TOTAL_WORKER_CEILING_ENV, "32")
    # 12 workers requested x 4 concurrent cards = 48, over the 32 ceiling: divided down to 8 each.
    assert PAR.worker_count(concurrent_cards=4) == 8


def test_the_ceiling_never_divides_a_requested_count_below_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(PAR.WORKERS_ENV, raising=False)
    monkeypatch.setenv(PAR.TOTAL_WORKER_CEILING_ENV, "4")
    assert PAR.worker_count(concurrent_cards=50) == 1


def test_a_serial_request_is_unaffected_by_concurrent_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PAR.WORKERS_ENV, "0")
    monkeypatch.setenv(PAR.TOTAL_WORKER_CEILING_ENV, "4")
    assert PAR.worker_count(concurrent_cards=8) == 0


def test_parallel_args_and_parallelize_command_default_to_one_concurrent_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(PAR.WORKERS_ENV, raising=False)
    monkeypatch.delenv(PAR.TOTAL_WORKER_CEILING_ENV, raising=False)
    command = "python -m pytest tests/deploy -q"
    assert PAR.parallel_args("py", ready=lambda _py: True) == ["-n", "12", "--dist", "loadfile"]
    assert (
        PAR.parallelize_command(command, "py", ready=lambda _py: True) == f"{command} -n 12 --dist loadfile"
    )


def test_parallel_args_passes_concurrent_cards_through_to_worker_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(PAR.WORKERS_ENV, raising=False)
    monkeypatch.setenv(PAR.TOTAL_WORKER_CEILING_ENV, "16")
    assert PAR.parallel_args("py", ready=lambda _py: True, concurrent_cards=4) == [
        "-n",
        "4",
        "--dist",
        "loadfile",
    ]


# --------------------------------------------------------------------------
# _gate_exit_card_concurrency
# --------------------------------------------------------------------------
def test_an_unset_card_concurrency_is_the_unchanged_default() -> None:
    assert C._gate_exit_card_concurrency({}) == C.DEFAULT_GATE_EXIT_CARD_CONCURRENCY == 4


def test_an_unparsable_card_concurrency_is_also_the_default() -> None:
    assert C._gate_exit_card_concurrency({C.GATE_EXIT_CARD_CONCURRENCY_ENV: "many"}) == 4


def test_a_configured_card_concurrency_is_used() -> None:
    assert C._gate_exit_card_concurrency({C.GATE_EXIT_CARD_CONCURRENCY_ENV: "8"}) == 8


def test_card_concurrency_is_never_less_than_one() -> None:
    assert C._gate_exit_card_concurrency({C.GATE_EXIT_CARD_CONCURRENCY_ENV: "0"}) == 1
    assert C._gate_exit_card_concurrency({C.GATE_EXIT_CARD_CONCURRENCY_ENV: "-3"}) == 1


# --------------------------------------------------------------------------
# _card_touches_e2e
# --------------------------------------------------------------------------
def test_a_card_whose_check_names_tests_e2e_touches_e2e() -> None:
    card = {"checks": [{"command": "python -m pytest tests/e2e -q"}]}
    assert C._card_touches_e2e(card) is True


def test_an_ordinary_card_does_not_touch_e2e() -> None:
    card = {"checks": [{"command": "python -m pytest tests/deploy -q"}]}
    assert C._card_touches_e2e(card) is False


def test_only_one_check_among_several_needs_to_touch_e2e() -> None:
    card = {
        "checks": [
            {"command": "python -m pytest tests/deploy -q"},
            {"command": "python -m pytest tests/e2e -k live -q"},
        ]
    }
    assert C._card_touches_e2e(card) is True


# --------------------------------------------------------------------------
# _prior_check_duration
# --------------------------------------------------------------------------
def test_a_never_verified_card_has_zero_prior_duration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: None)
    assert C._prior_check_duration("TC-001", "G3") == 0.0


def test_a_receipt_with_no_runs_has_zero_prior_duration(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: {"runs": []})
    assert C._prior_check_duration("TC-001", "G3") == 0.0


def test_prior_duration_sums_the_first_runs_check_durations(monkeypatch: pytest.MonkeyPatch) -> None:
    receipt = {
        "runs": [
            {"checks": [{"duration_s": 12.5}, {"duration_s": 7.5}]},
            {"checks": [{"duration_s": 999.0}]},  # second run must not be counted
        ]
    }
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: receipt)
    assert C._prior_check_duration("TC-001", "G3") == 20.0


def test_prior_duration_tolerates_a_missing_duration_field(monkeypatch: pytest.MonkeyPatch) -> None:
    receipt = {"runs": [{"checks": [{"duration_s": 5.0}, {}]}]}
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: receipt)
    assert C._prior_check_duration("TC-001", "G3") == 5.0


# --------------------------------------------------------------------------
# _resumable_result
# --------------------------------------------------------------------------
_FP = {"python": "3.13.2", "platform": "Windows-11", "lock_sha256": "abc123"}


def _fingerprinted_receipt(**overrides):
    receipt = {"accepted": True, "head_rev": "deadbeef", "fingerprint": dict(_FP)}
    receipt.update(overrides)
    return receipt


def test_no_receipt_is_not_resumable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: None)
    monkeypatch.setattr(C.G, "fingerprint", lambda: dict(_FP))
    assert C._resumable_result("TC-001", "G3", "deadbeef") is None


def test_a_rejected_receipt_is_not_resumable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: _fingerprinted_receipt(accepted=False))
    monkeypatch.setattr(C.G, "fingerprint", lambda: dict(_FP))
    assert C._resumable_result("TC-001", "G3", "deadbeef") is None


def test_a_receipt_for_a_different_commit_is_not_resumable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: _fingerprinted_receipt(head_rev="oldrev"))
    monkeypatch.setattr(C.G, "fingerprint", lambda: dict(_FP))
    assert C._resumable_result("TC-001", "G3", "deadbeef") is None


def test_a_receipt_with_a_different_fingerprint_is_not_resumable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: _fingerprinted_receipt())
    monkeypatch.setattr(C.G, "fingerprint", lambda: {**_FP, "python": "3.12.0"})
    assert C._resumable_result("TC-001", "G3", "deadbeef") is None


def test_an_exact_match_is_resumable(monkeypatch: pytest.MonkeyPatch) -> None:
    receipt = _fingerprinted_receipt()
    monkeypatch.setattr(C.V, "load_receipt", lambda gate, cid: receipt)
    monkeypatch.setattr(C.G, "fingerprint", lambda: dict(_FP))
    assert C._resumable_result("TC-001", "G3", "deadbeef") is receipt


# --------------------------------------------------------------------------
# wiring: cmd_gate_exit must actually use these pieces, and a --card subset
# must be structurally unable to conclude MET or write a report.
# --------------------------------------------------------------------------
def test_gate_exit_takes_card_and_resume_flags() -> None:
    parser = C.build_parser()
    args = parser.parse_args(["gate-exit", "G3", "--card", "TC-001", "--card", "TC-002", "--resume"])
    assert args.card == ["TC-001", "TC-002"]
    assert args.resume is True


def test_gate_exit_flags_default_to_the_unchanged_behaviour() -> None:
    parser = C.build_parser()
    args = parser.parse_args(["gate-exit", "G3"])
    assert args.card is None
    assert args.resume is False


def test_cmd_gate_exit_wires_in_card_concurrency_e2e_lock_scheduling_and_resume() -> None:
    src = inspect.getsource(C.cmd_gate_exit)
    assert "_gate_exit_card_concurrency(" in src
    assert "_card_touches_e2e(" in src and "e2e_lock" in src
    assert "_prior_check_duration(" in src
    assert "_resumable_result(" in src
    assert "concurrent_cards=concurrency" in src


def test_cmd_gate_exit_subset_path_never_reaches_the_met_verdict_or_report_code() -> None:
    src = inspect.getsource(C.cmd_gate_exit)
    before, _, after = src.partition("if card_subset:\n")
    # the subset branch must return before any of the gate-wide, report-writing code runs
    subset_branch, _, rest = after.partition("\n\n    # Repo-wide CI")
    assert "return G.EXIT_OK if not failures and not blocked else G.EXIT_FAIL" in subset_branch
    assert "gate_level" not in subset_branch
    assert '"MET"' not in subset_branch and '"NOT_MET"' not in subset_branch
    assert "write_text" not in subset_branch
    # the gate-wide report/manifest/verdict code only exists after the subset branch returns
    assert rest.strip(), "the subset branch must not be the whole function"
