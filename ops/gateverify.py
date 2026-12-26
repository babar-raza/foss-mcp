"""Verification engine and state derivation for gatectl.

Split from gatectl.py so the primitives (paths, scope, fingerprint) stay
readable on their own. Nothing here is imported by src/ - ops/ is supervisor
tooling and never counts toward a gate.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import containerrun
import gateparallel as PAR
import release
from capabilities import missing as capabilities_missing
from gatectl import (
    EVIDENCE,
    GATES,
    INSTRUCTIONS_JSONL,
    OPS,
    QUESTIONS_JSONL,
    REPO,
    all_cards,
    check_scope,
    drop_worktree,
    ensure_shared_venv,
    fingerprint,
    load_card_at_rev,
    load_yaml,
    make_worktree,
    now_utc,
    parse_junit,
    resolve_rev,
    run,
    sha256_bytes,
    sha256_file,
)

OWNER_FILE = OPS / "owner_items.yaml"

# D-parallel (DECISION_LOG 2026-10-04): the concurrency cap. Keep equal to the schema maximum.
MAX_WORKERS_IN_FLIGHT = 4


def receipt_dir(gate: str, card_id: str) -> Path:
    return EVIDENCE / "build" / gate / card_id


# --------------------------------------------------------------------------
# running a card's checks
# --------------------------------------------------------------------------
def _run_checks_in_container(card, wt: Path, log_lines):
    """D2: the same checks, each in a container with the pinned toolchain.

    Offline cards get `--network none`, a real boundary. The dead-proxy trick is
    not used here. Results carry the same fields as the host runner, so receipts and
    the derived state need no special case.
    """
    from gatectl import CANONICAL_ENV

    junit_dir = wt.parent / f"{wt.name}.junit"
    junit_dir.mkdir(parents=True, exist_ok=True)
    offline = not card.get("network", False)
    env = containerrun.container_env(offline, CANONICAL_ENV)

    results, all_passed = [], True
    for idx, chk in enumerate(card["checks"]):
        junit_name = f"{idx}.xml" if chk.get("junitxml") else None
        junit = junit_dir / junit_name if junit_name else None
        if junit is not None and junit.exists():
            junit.unlink()  # a stale report from a previous run must never be counted
        cmd = containerrun.container_command(chk["command"], junit_name)
        argv = containerrun.docker_run_argv(
            workdir=str(wt),
            junit_dir=str(junit_dir),
            cwd_rel=chk.get("cwd", "."),
            command=cmd,
            env=env,
            offline=offline,
        )
        t0 = time.time()
        rc, out, err = run(argv, timeout=chk.get("timeout_seconds", 600))
        dur = round(time.time() - t0, 3)
        log_lines.append(f"$ [container] {cmd}\n--- stdout ---\n{out}\n--- stderr ---\n{err}\n")
        entry = {
            "command": chk["command"],
            "exit_code": rc,
            "duration_s": dur,
            "stdout_sha256": sha256_bytes((out + err).encode("utf-8", "replace")),
        }
        if junit is not None and junit.exists():
            entry.update(parse_junit(junit))
        results.append(entry)
        if rc != 0:
            all_passed = False
    return results, all_passed


def run_checks(card, wt: Path, py: Path, log_lines, runner: str = "host", concurrent_cards: int = 1):
    """Execute the card's declared checks once. Returns (checks[], all_passed).

    `runner` is decided once per card in do_verify, never per check, so a card's
    receipt describes one environment, not a mixture of two. `concurrent_cards` is gate-exit's
    own card concurrency (default 1, meaning unchanged behaviour): PAR.parallelize_command
    divides the total pytest-worker ceiling across it, so N cards verified at once can never
    together oversubscribe the host (docs/gate_exit_speedup_design_2026-12-25.md).
    """
    import os

    from gatectl import CANONICAL_ENV

    if runner == "container":
        return _run_checks_in_container(card, wt, log_lines)

    env = dict(CANONICAL_ENV)
    env["PATH"] = str(py.parent) + os.pathsep + os.environ.get("PATH", "")
    env["GATECTL_PYTHON"] = str(py)
    env["VIRTUAL_ENV"] = str(py.parent.parent)
    # Every taskcard's own `inputs` field documents this same PYTHONPATH convention for a
    # human running the check by hand (repo root, src, infra); a subprocess here must not
    # depend on whatever the launching shell happened to export (found via 32 ModuleNotFoundError
    # failures - infra/fetch_product_reference.py's bare `from verify_package_registry import ...` -
    # during the 2026-12-25 gate-exit trial).
    existing_pp = os.environ.get("PYTHONPATH", "")
    pp_roots = [str(wt), str(wt / "src"), str(wt / "infra")]
    if existing_pp:
        pp_roots.append(existing_pp)
    env["PYTHONPATH"] = os.pathsep.join(pp_roots)
    if not card.get("network", False):
        # Blunt but effective offline signal: proxies pointed at a dead port. NO_PROXY must exclude
        # loopback, or urllib (which honours HTTP_PROXY/HTTPS_PROXY even for 127.0.0.1 by default)
        # routes a test's own legitimate local-server connection through the dead port too, failing
        # an offline card's checks for a reason that has nothing to do with real network access.
        env["HTTP_PROXY"] = env["HTTPS_PROXY"] = "http://127.0.0.1:9"
        env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost,::1"
        env["GATECTL_OFFLINE"] = "1"
    else:
        # TC-914's `live` pytest marker (tests/conftest.py's NETWORK_OPT_IN_ENV) deselects
        # by default; a network-enabled card's own checks need it opted back in, or their
        # collected-test count silently drops below min_tests (TC-805, TC-538 - found
        # during the same trial).
        env["FOSS_MCP_NETWORK_TESTS"] = "1"

    results, all_passed = [], True
    for idx, chk in enumerate(card["checks"]):
        cmd = PAR.parallelize_command(
            chk["command"].replace("{python}", str(py)),
            py,
            min_tests=card.get("min_tests"),
            concurrent_cards=concurrent_cards,
        )
        junit = None
        if chk.get("junitxml"):
            junit = wt / f".junit-{idx}.xml"
            cmd = f'{cmd} "--junitxml={junit}"'
        cwd = wt / chk.get("cwd", ".")
        t0 = time.time()
        rc, out, err = run(cmd, cwd=cwd, env=env, timeout=chk.get("timeout_seconds", 600))
        dur = round(time.time() - t0, 3)
        log_lines.append(f"$ {cmd}\n--- stdout ---\n{out}\n--- stderr ---\n{err}\n")
        entry = {
            "command": chk["command"],
            "exit_code": rc,
            "duration_s": dur,
            "stdout_sha256": sha256_bytes((out + err).encode("utf-8", "replace")),
        }
        if junit:
            entry.update(parse_junit(junit))
        results.append(entry)
        if rc != 0:
            all_passed = False
    return results, all_passed


def structural_gate(card, checks):
    """Exit code 0 is a near-worthless predicate on its own.

    pytest exits 0 for an all-skipped run, an xfail sweep, or `assert True`.
    Where a check reports junit counts, demand real, unskipped tests.
    """
    problems = []
    min_tests = card.get("min_tests")
    for c in checks:
        if "tests" not in c:
            continue
        if min_tests is not None and c["tests"] < min_tests:
            problems.append(f"{c['command']}: collected {c['tests']} tests, card requires >= {min_tests}")
        if c.get("skipped", 0) > 0:
            problems.append(f"{c['command']}: {c['skipped']} skipped test(s); skips are not evidence")
        if c.get("errors", 0) > 0:
            problems.append(f"{c['command']}: {c['errors']} collection error(s)")
    return problems


def run_holdout(card_id: str, wt: Path, py: Path, log_lines):
    """Run supervisor-authored checks the card never names.

    A card's own suite is written by the same worker as the code, so the two can
    agree on a wrong idea and every declared check still passes. TC-012 did
    exactly that: it classified auto-generated boilerplate as a detailed release
    note, its falsifier bit, and it was accepted while failing the requirement it
    existed to satisfy.

    Holdout tests live under evidence/holdout/<card>/, which is globally denied to
    every card, so a worker cannot read them, tune to them, or edit them. They are
    copied into the throwaway worktree at verification time.

    Returns (ran, passed, detail).
    """
    import os
    import shutil

    from gatectl import CANONICAL_ENV, EVIDENCE

    src = EVIDENCE / "holdout" / card_id
    if not src.is_dir() or not any(src.glob("test_*.py")):
        return False, True, "no holdout for this card"

    dest = wt / ".gatectl-holdout"
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest)

    env = dict(CANONICAL_ENV)
    env["PATH"] = str(py.parent) + os.pathsep + os.environ.get("PATH", "")
    cmd = f'"{py}" -m pytest .gatectl-holdout -q -p no:cacheprovider'
    rc, out, err = run(cmd, cwd=wt, env=env, timeout=600)
    log_lines.append("\n===== HOLDOUT (supervisor-authored, not named by the card) =====\n")
    log_lines.append(f"$ {cmd}\n--- stdout ---\n{out}\n--- stderr ---\n{err}\n")
    tail = [ln for ln in (out or "").splitlines() if ln.strip()][-3:]
    return True, rc == 0, " | ".join(tail) or (err or "")[:200]


# --------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------
def do_verify(
    card_id: str,
    base: str,
    head: str,
    issue_rev: str | None = None,
    evaluate_scope: bool = True,
    persist: str = "always",
    falsifier_fallback: bool = False,
    concurrent_cards: int = 1,
):
    """Run a card's checks for real and write the receipt.

    Order matters: clean run twice (flake detection), structural gate, then the
    negative-control patch, which MUST make the checks fail. If the checks still
    pass with the falsifier applied they prove nothing, and the card is rejected
    however green it looked.

    persist is "always" (review and verify: the receipt is the evidence) or "on_fail"
    (gate exit, 2026-10-05): a card that still passes keeps its stored receipt byte for
    byte, so re-verifying a whole gate does not rewrite hundreds of files, while a card
    that fails writes its failing receipt, which reopens it in the derived state. The
    gate-exit report, not the receipt, records that the passing card was re-proved.

    falsifier_fallback (gate exit only, docs/DELIVERY_2026-12-31.md, operator-approved
    2026-12-22): many falsifiers were written as `git show HEAD` reversals, which only
    ever worked on the day the card was reviewed - a later commit on top makes them
    inert forever, with no way to "fix" the card itself. When True, a falsifier that
    cannot apply at this commit is forgiven IF, and only if, a previously stored receipt
    for this exact card already proved it (accepted, with the SAME falsifier having
    applied and made the checks fail at some earlier commit) - the clean runs still run
    twice here, for real, at the current commit; only the falsifier step is skipped. A
    falsifier that applies but proves vacuous still fails the card regardless of this
    flag - this only forgives "cannot apply", never "applied and proved nothing".

    concurrent_cards (gate-exit only, docs/gate_exit_speedup_design_2026-12-25.md): how many
    other cards' own checks may be running their pytest workers at the same moment this card's
    are. Passed straight through to run_checks/PAR so a check's own worker count divides the
    total process ceiling across however many cards gate-exit is actually running concurrently,
    never changing the single-card default (1).
    """
    if persist not in ("always", "on_fail"):
        raise ValueError(f"persist must be 'always' or 'on_fail', got {persist!r}")
    base = resolve_rev(base)
    head = resolve_rev(head)
    issue_rev = resolve_rev(issue_rev or head)
    card, card_sha = load_card_at_rev(card_id, issue_rev)
    gate = card["gate"]
    outdir = receipt_dir(gate, card_id)
    outdir.mkdir(parents=True, exist_ok=True)
    prior = load_receipt(gate, card_id)

    # D1 (DECISION_LOG 2026-10-04). A missing declared capability means the checks
    # could not run at all. That is an environment fact, not a code verdict, so
    # record BLOCKED_ENV and stop before any check or falsifier executes.
    absent = capabilities_missing(card.get("requires"))
    if absent:
        return _blocked_env(card_id, gate, head, absent, outdir)

    if evaluate_scope:
        ok_scope, changed, violations = check_scope(card, base, head)
    else:
        # Gate exit re-proves that the checks still pass and the falsifiers still
        # bite at the integrated revision. Scope was settled at acceptance.
        ok_scope, changed, violations = True, [], []
    py = ensure_shared_venv()
    log_lines: list[str] = []
    runs: list[dict] = []
    nc_spec = card["negative_control"]
    nc_kind = "patch" if "patch" in nc_spec else "mutate"
    negctl = {
        "kind": nc_kind,
        "patch": nc_spec.get("patch") or nc_spec.get("mutate"),
        "patch_sha256": "0" * 64,
        "applied": False,
        "patch_applied_failed": False,
        "exit_codes": [],
    }
    structural: list[str] = []
    clean_passed = False
    holdout_ran, holdout_passed, holdout_detail = False, True, ""

    # D2: one runner per card, decided here, recorded in the fingerprint. A card that
    # needs a host-only capability stays on the host even when the container runner
    # is selected, and the receipt says so.
    runner_used = (
        "container"
        if containerrun.runner_mode() == "container" and containerrun.eligible(card)[0]
        else "host"
    )
    wt = make_worktree(head)
    try:
        for i in (1, 2):
            log_lines.append(f"\n===== CLEAN RUN {i} ({runner_used}) =====\n")
            checks, passed = run_checks(
                card, wt, py, log_lines, runner=runner_used, concurrent_cards=concurrent_cards
            )
            runs.append({"run": i, "checks": checks, "all_passed": passed})
        structural = structural_gate(card, runs[0]["checks"])
        holdout_ran, holdout_passed, holdout_detail = run_holdout(card_id, wt, py, log_lines)

        codes1 = [c["exit_code"] for c in runs[0]["checks"]]
        codes2 = [c["exit_code"] for c in runs[1]["checks"]]
        flaky = codes1 != codes2
        clean_passed = runs[0]["all_passed"] and runs[1]["all_passed"] and not flaky

        # ---- the falsifier ----
        # Break what the card built, then re-run its own checks. They MUST fail.
        # Only run this when the clean runs actually passed: falsifying an
        # already-red suite would prove nothing either way.
        if clean_passed:
            if nc_kind == "patch":
                patch = REPO / nc_spec["patch"]
                if patch.exists():
                    negctl["patch_sha256"] = sha256_file(patch)
                    rc, _, err = run(["git", "apply", "--whitespace=nowarn", str(patch)], cwd=wt)
                    applied, why = rc == 0, err
                else:
                    applied, why = False, f"patch missing: {patch}"
            else:
                cmd = nc_spec["mutate"]
                negctl["patch_sha256"] = sha256_bytes(cmd.encode("utf-8"))
                rc, out, err = run(cmd, cwd=wt, timeout=120)
                applied, why = rc == 0, (err or out)

            # A falsifier that exits 0 while changing NOTHING is the worst
            # possible outcome: it silently converts the strongest control in
            # the system into a rubber stamp. Exit status is not evidence that
            # a mutation happened - the tree is.
            if applied:
                _, dirty, _ = run(["git", "status", "--porcelain"], cwd=wt)
                if not dirty.strip():
                    applied = False
                    why = (
                        "command exited 0 but left the tree byte-identical - it mutated "
                        "nothing (a regex that matched no lines, a no-op edit, a typo in a "
                        "path). This is NOT a passing falsifier."
                    )
                else:
                    negctl["tree_changed"] = [ln.strip() for ln in dirty.strip().splitlines()]

            if applied:
                negctl["applied"] = True
                log_lines.append("\n===== NEGATIVE CONTROL (checks MUST now fail) =====\n")
                log_lines.append("mutated: " + ", ".join(negctl.get("tree_changed", [])) + "\n")
                nchecks, npassed = run_checks(
                    card, wt, py, log_lines, runner=runner_used, concurrent_cards=concurrent_cards
                )
                negctl["exit_codes"] = [c["exit_code"] for c in nchecks]
                negctl["patch_applied_failed"] = not npassed
            else:
                log_lines.append(f"\n!! falsifier did not apply ({nc_kind}): {why}\n")
        else:
            log_lines.append("\n!! clean runs failed; falsifier skipped (it would prove nothing)\n")
    finally:
        drop_worktree(wt)

    log_text = "".join(log_lines)

    reasons = []
    if holdout_ran and not holdout_passed:
        reasons.append(f"HOLDOUT FAILED (checks the card does not name): {holdout_detail}")
    if not ok_scope:
        reasons.append("scope violation: " + "; ".join(violations[:5]))
    if not clean_passed:
        if runs and runs[0]["all_passed"] != runs[1]["all_passed"]:
            reasons.append("FLAKY: the two clean runs disagreed")
        elif runs and not runs[0]["all_passed"]:
            failed = [c["command"] for c in runs[0]["checks"] if c["exit_code"] != 0]
            reasons.append("checks failed: " + "; ".join(failed))
        else:
            reasons.append("clean checks did not pass identically twice")
    if structural:
        reasons.append("structural gate: " + "; ".join(structural))
    prior_nc = (prior or {}).get("negative_control") or {}
    prior_proved = bool(
        prior and prior.get("accepted") and prior_nc.get("applied") and prior_nc.get("patch_applied_failed")
    )
    negctl["accepted_via_prior_receipt"] = False
    if not negctl["applied"]:
        if falsifier_fallback and prior_proved:
            negctl["accepted_via_prior_receipt"] = True
        else:
            reasons.append("negative-control patch did not apply")
    elif not negctl["patch_applied_failed"]:
        reasons.append("VACUOUS CHECKS: the suite still passed with the falsifier applied")

    receipt = {
        "schema_version": 1,
        "card": card_id,
        "gate": gate,
        "generated_by": "gatectl",
        "generated_at": now_utc(),
        "base_rev": base,
        "head_rev": head,
        "card_sha256": card_sha,
        "fingerprint": {
            **fingerprint(),
            "env": {**fingerprint()["env"], "verify_runner": runner_used},
        },
        "scope": {
            "ok": ok_scope,
            "changed_paths": changed,
            "violations": violations,
            "evaluated": evaluate_scope,
        },
        "runs": runs,
        "negative_control": negctl,
        "holdout": {"ran": holdout_ran, "passed": holdout_passed, "detail": holdout_detail},
        "accepted": len(reasons) == 0,
        "reason": "; ".join(reasons) if reasons else "all gates passed",
    }
    # A pass now replaces a stored receipt that did not pass. Without this, a card that failed, was fixed,
    # and passed again at gate exit kept its old failing receipt and stayed red (found 2026-10-05).
    stored = load_receipt(gate, card_id)
    stored_passed = bool(stored and stored.get("accepted"))
    if persist == "always" or not receipt["accepted"] or not stored_passed:
        (outdir / "stdout.log").write_text(log_text, encoding="utf-8")
        (outdir / "receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


# --------------------------------------------------------------------------
# gate exit evidence (2026-10-05)
# --------------------------------------------------------------------------
# Gate exit used to print a verdict and, unless the gate was MET, persist nothing about
# itself. The derived state then still said "G2 IN_PROGRESS, no READY card" after a run
# that had found thirteen failing cards, a broken CI step and open questions. The exit
# report is the primary evidence that fixes that: it is written every time, MET or not,
# and rebuild_state reads it, so the blockers are part of the status authority.
GATE_EXIT_VERDICTS = ("MET", "NOT_MET", "BLOCKED_ENV")


def exit_report_path(gate: str) -> Path:
    return EVIDENCE / "build" / gate / "exit_report.json"


def gate_manifest_path(gate: str) -> Path:
    return EVIDENCE / "build" / gate / "manifest.json"


def load_exit_report(gate: str):
    f = exit_report_path(gate)
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def gate_manifest_accepted(gate: str) -> bool:
    """True when gate exit wrote an ACCEPTED manifest for this gate (the MET artifact)."""
    f = gate_manifest_path(gate)
    if not f.exists():
        return False
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("gate_status") == "ACCEPTED"
    except json.JSONDecodeError:
        return False


def build_exit_report(
    gate: str,
    head: str,
    results: dict,
    gate_level: list[str],
    ci: dict,
    live_smoke: dict,
    open_questions: list[str],
    owner_items: list[str],
    blocked_env: list[str],
    falsifier_fallback_cards: list[str] | None = None,
) -> dict:
    """The compact, committed record of one gate-exit run. Pure, so it is testable.

    Failing cards carry their reason (cut at 400 characters); passing cards carry only the
    fact and the test count, because their stored receipts already hold the detail.

    falsifier_fallback_cards (docs/DELIVERY_2026-12-31.md, 2026-12-23): named explicitly, by
    card id, whenever a card passed this run only because its falsifier could not re-apply and
    an earlier accepted receipt was trusted instead - never silently merged into "accepted".
    """
    cards = {}
    for cid, r in sorted(results.items()):
        entry: dict[str, object] = {"accepted": bool(r["accepted"])}
        tests = (r.get("runs") or [{}])[0].get("checks", [{}])[0].get("tests")
        if tests is not None:
            entry["tests"] = tests
        if not r["accepted"]:
            entry["reason"] = str(r.get("reason", ""))[:400]
        cards[cid] = entry
    failing = [cid for cid, e in cards.items() if not e["accepted"]]
    if failing or gate_level or open_questions or owner_items:
        verdict = "NOT_MET"
    elif blocked_env:
        verdict = "BLOCKED_ENV"
    else:
        verdict = "MET"
    return {
        "schema_version": 1,
        "gate": gate,
        "verdict": verdict,
        "generated_by": "gatectl",
        "recorded_at": now_utc(),
        "checked_head": head,
        "cards": cards,
        "failing_cards": failing,
        "gate_level_failures": [str(g)[:400] for g in gate_level],
        "repo_wide_ci": ci,
        "live_smoke": live_smoke,
        "open_questions": sorted(open_questions),
        "owner_items": sorted(owner_items),
        "falsifier_fallback_cards": sorted(falsifier_fallback_cards or []),
        "blocked_env": [str(b)[:400] for b in blocked_env],
    }


def gate_exit_blockers(report: dict | None) -> list[str]:
    """One short line per thing that stops the gate, in the order the supervisor should clear them."""
    if not report or report.get("verdict") == "MET":
        return []
    lines = []
    for cid in report.get("failing_cards", []):
        reason = (report.get("cards", {}).get(cid, {}).get("reason") or "").split(";")[0][:140]
        lines.append(f"card {cid}: {reason}")
    lines += [f"gate: {g[:160]}" for g in report.get("gate_level_failures", [])]
    lines += [f"open question {q}" for q in report.get("open_questions", [])]
    lines += [f"owner item {o}" for o in report.get("owner_items", [])]
    lines += [f"environment: {b[:160]}" for b in report.get("blocked_env", [])]
    return lines


def gate_status(card_statuses: list[str], exit_accepted: bool, exit_verdict: str | None) -> str:
    """The current gate's status from its cards and its exit evidence. Pure.

    Every card accepted is necessary and no longer sufficient: the gate is ACCEPTED only when
    its exit was MET. Until then it is EXIT_PENDING (never tried) or EXIT_FAILED (tried, not met).
    """
    if card_statuses and all(s in ("ACCEPTED", "SUPERSEDED") for s in card_statuses):
        if exit_accepted:
            return "ACCEPTED"
        return "EXIT_FAILED" if exit_verdict in ("NOT_MET", "BLOCKED_ENV") else "EXIT_PENDING"
    if any(s in ("IN_PROGRESS", "VERIFYING") for s in card_statuses):
        return "IN_PROGRESS"
    if any(s == "BLOCKED_ENV" for s in card_statuses):
        return "BLOCKED_ENV"
    if any(s == "FAILED_INTERNAL" for s in card_statuses):
        return "FAILED_INTERNAL"
    return "READY"


# --------------------------------------------------------------------------
# derived state
# --------------------------------------------------------------------------
def read_jsonl(p: Path):
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def load_receipt(gate: str, card_id: str):
    f = receipt_dir(gate, card_id) / "receipt.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def load_env_blocked(gate: str, card_id: str):
    f = receipt_dir(gate, card_id) / "env_blocked.json"
    if not f.exists():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _blocked_env(card_id: str, gate: str, head: str, absent: list, outdir: Path) -> dict:
    """Record an environment-blocked verify and return it in review's result shape.

    Nothing runs: no check, no falsifier, no receipt. The returned dict carries the
    same keys as a real verify so `review` and `gate-exit` need no special casing,
    and `blocked_env` is what tells them apart.
    """
    record = {
        "schema_version": 1,
        "card": card_id,
        "gate": gate,
        "generated_by": "gatectl",
        "generated_at": now_utc(),
        "head_rev": head,
        "missing": absent,
        "detail": "declared capabilities are absent on this host; no check was run",
    }
    (outdir / "env_blocked.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return {
        "gate": gate,
        "accepted": False,
        "reason": "BLOCKED_ENV: missing capability " + ", ".join(absent),
        "blocked_env": absent,
        "head_rev": head,
        "base_rev": None,
        "scope": {"ok": True, "changed_paths": [], "violations": []},
        "runs": [],
        "negative_control": {"kind": "none", "applied": False, "patch_applied_failed": False},
    }


def env_block_is_current(eb, receipt) -> bool:
    """An env-blocked record governs only while it is newer than the card's receipt.

    Ties go to the receipt. A card that was verified after its environment was fixed
    must never stay blocked because of an older record.
    """
    if eb is None:
        return False
    if receipt is None:
        return True
    return eb.get("generated_at", "") > receipt.get("generated_at", "")


def load_owner_items():
    if not OWNER_FILE.exists():
        return []
    data = load_yaml(OWNER_FILE)
    return data.get("owner_items", []) if isinstance(data, dict) else []


def rebuild_state(as_if_unstarted: str | None = None):
    """project/state.yaml is a FUNCTION of primary evidence, never a narration.

    Inputs: the cards on disk, the receipts gatectl wrote, and the dispatch log.
    `validate` asserts the committed file equals this rebuild, so drift in the
    status authority is impossible rather than merely discouraged.

    `as_if_unstarted` answers "what did the queue look like BEFORE this card was
    started?" - it ignores both the card's receipt and its dispatch marker.
    `accept` needs this: by the time there is a receipt the card already reads as
    ACCEPTED and `next` has moved on, and merely ignoring the receipt would leave
    it IN_PROGRESS, which is not READY either.
    """
    cards = all_cards()
    instructions = read_jsonl(INSTRUCTIONS_JSONL)
    questions = read_jsonl(QUESTIONS_JSONL)

    attempts: dict[str, int] = {}
    dispatched: set[str] = set()
    superseded_by: dict[str, str] = {}
    for ins in instructions:
        t = ins.get("target_card")
        if t and t != "ALL":
            attempts[t] = max(attempts.get(t, 0), int(ins.get("attempt", 0)))
            if ins.get("kind") in ("dispatch", "rework"):
                dispatched.add(t)
            if ins.get("kind") == "supersede" and ins.get("successor"):
                superseded_by[t] = ins["successor"]

    def _successor_accepted(succ: str) -> bool:
        # D6: a supersession holds only while the successor itself is ACCEPTED.
        # Checked from the receipt directly, so the order of cards cannot matter.
        s = cards.get(succ)
        if s is None:
            return False
        sr = load_receipt(s["gate"], succ)
        return bool(sr and sr.get("accepted"))

    rows, accepted_ids = [], set()
    for cid in sorted(cards):
        c = cards[cid]
        r = None if cid == as_if_unstarted else load_receipt(c["gate"], cid)
        row = {
            "id": cid,
            "gate": c["gate"],
            "status": "PENDING",
            "attempt": attempts.get(cid, 0),
            "blocker": None,
        }
        succ = superseded_by.get(cid)
        if succ and cid != as_if_unstarted and _successor_accepted(succ):
            # D6 (DECISION_LOG 2026-10-04): the card's work was carried by an accepted
            # successor. It is complete, and it satisfies dependencies. Its own receipt,
            # if any, is history and no longer governs.
            row["status"] = "SUPERSEDED"
            rows.append(row)
            accepted_ids.add(cid)
            continue
        eb = None if cid == as_if_unstarted else load_env_blocked(c["gate"], cid)
        if eb is not None and env_block_is_current(eb, r) and cid in dispatched:
            # D1: the environment blocked this card's checks, and nothing newer has
            # verified it since. Not FAIL, and not counted against the attempt budget.
            row["status"] = "BLOCKED_ENV"
            row["blocker"] = {
                "class": "BLOCKED_ENV",
                "summary": "missing capability: " + ", ".join(eb.get("missing", [])),
                "resume_predicate": f"the missing capabilities are present on this host, then `gatectl review {cid}`",
                "recorded_at": eb.get("generated_at", now_utc()),
            }
        elif r and r.get("accepted"):
            row["status"] = "ACCEPTED"
            row["commit"] = r["head_rev"]
            row["receipt"] = f"{r['gate']}/{cid}/receipt.json"
            accepted_ids.add(cid)
        elif r and not r.get("accepted"):
            if row["attempt"] >= 3:
                row["status"] = "FAILED_INTERNAL"
                row["blocker"] = {
                    "class": "FAILED_INTERNAL",
                    "summary": r.get("reason", "verification failed"),
                    "resume_predicate": f"a new commit for {cid} passes `gatectl verify {cid}`",
                    "recorded_at": r.get("generated_at", now_utc()),
                }
            else:
                row["status"] = "IN_PROGRESS"
        elif cid in dispatched and cid != as_if_unstarted:
            row["status"] = "IN_PROGRESS"
        rows.append(row)

    for row in rows:
        if row["status"] == "PENDING":
            deps = cards[row["id"]].get("depends_on", [])
            if all(d in accepted_ids for d in deps):
                row["status"] = "READY"

    gates_present = {c["gate"] for c in cards.values()}
    accepted_gates = []
    for g in GATES:
        if g in gates_present:
            ids = [r for r in rows if r["gate"] == g]
            # 2026-10-05: every card accepted is necessary, not sufficient. A gate is accepted
            # only once its exit was MET (the ACCEPTED manifest gate-exit writes then).
            if (
                ids
                and all(r["status"] in ("ACCEPTED", "SUPERSEDED") for r in ids)
                and gate_manifest_accepted(g)
            ):
                accepted_gates.append(g)

    current = next((g for g in GATES if g in gates_present and g not in accepted_gates), GATES[0])
    cg_rows = [r for r in rows if r["gate"] == current]
    exit_report = load_exit_report(current)
    cg_status = gate_status(
        [r["status"] for r in cg_rows],
        current in accepted_gates,
        (exit_report or {}).get("verdict"),
    )
    gate_exit = None
    if exit_report and exit_report.get("verdict") in GATE_EXIT_VERDICTS:
        gate_exit = {
            "verdict": exit_report["verdict"],
            "checked_head": exit_report.get("checked_head", ""),
            "recorded_at": exit_report.get("recorded_at", ""),
            "report": f"evidence/build/{current}/exit_report.json",
            "blockers": gate_exit_blockers(exit_report),
        }

    open_q = [q["id"] for q in questions if q.get("status") == "OPEN"]
    return {
        "schema_version": 1,
        "project": "foss-mcp",
        "generated_by": "gatectl",
        "generated_at": now_utc(),
        "current_gate": {"id": current, "status": cg_status},
        "gate_exit": gate_exit,
        "accepted_gates": accepted_gates,
        "cards": rows,
        "owner_items": load_owner_items(),
        "open_questions": {"open": len(open_q), "ids": sorted(open_q)},
        "release_images": release.state_rows(),
        "execution_limits": {
            "workers_in_flight": MAX_WORKERS_IN_FLIGHT,
            "max_attempts_per_card": 3,
            "supervisor_writes_product_code": False,
            "worker_issues_verdicts": False,
        },
    }


def ready_cards(state):
    return [r["id"] for r in state["cards"] if r["status"] == "READY"]


def next_card(state):
    """Exactly ONE card id, deterministically.

    The DAG makes an ordering legal; it does not make it determined. Two runs of
    the same plan must dispatch the same card, so: topological by gate, then
    ascending id. accept() refuses any card that was not this function's output.
    """
    ready = []
    for g in GATES:
        ready += sorted(r["id"] for r in state["cards"] if r["status"] == "READY" and r["gate"] == g)
        if ready:
            break
    return ready[0] if ready else None
