"""gatectl command surface.

Every verdict in this system is one of these exit codes. In particular `accept`
is a pure table lookup over gatectl's own computations - no model decides
whether a card passed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from xml.etree import ElementTree

import cardlint as CL
import cardpreflight as PF
import gatectl as G
import gateparallel as PAR
import gateverify as V
import release as R
import secretscan as S

SCHEMA_FOR = {
    "taskcard": "taskcard.schema.json",
    "state": "state.schema.json",
    "status": "status-line.schema.json",
    "instruction": "instruction-line.schema.json",
    "receipt": "receipt.schema.json",
    "question": "open-question.schema.json",
    "gate_exit": "gate-exit.schema.json",
}


# --------------------------------------------------------------------------
# validate
# --------------------------------------------------------------------------
def cmd_validate(args) -> int:
    problems: list[str] = []
    cards = G.all_cards()

    # 1. every card validates, declares only legal paths, and never claims a
    #    globally denied path (enforced at AUTHORING time, before any worker
    #    is spawned - not after the damage).
    card_schema = G.load_schema(SCHEMA_FOR["taskcard"])
    for cid, c in sorted(cards.items()):
        for e in G.schema_errors(card_schema, c):
            problems.append(f"{cid}: {e}")
        if c.get("id") != cid:
            problems.append(f"{cid}: id field disagrees with filename")
        for wp in c.get("write_paths", []):
            if G.matches_any(wp, G.GLOBAL_DENY):
                problems.append(f"{cid}: write_paths declares globally denied path {wp!r}")
            for reason in G.illegal_path_reasons(wp):
                problems.append(f"{cid}: write_path {wp!r} {reason}")

    # 2. the DAG must be acyclic and fully resolvable
    for cid, c in cards.items():
        for d in c.get("depends_on", []):
            if d not in cards:
                problems.append(f"{cid}: depends on unknown card {d}")
    problems.extend(_cycle_problems(cards))

    # 3. no two non-terminal cards may own overlapping write_paths
    problems.extend(_overlap_problems(cards))

    # 3b. D5 (DECISION_LOG 2026-10-04): authoring-time lint of each card's checks.
    # Cards with an accepted receipt are grandfathered inside lint_card.
    import cardlint

    for cid, c in sorted(cards.items()):
        accepted = bool((V.load_receipt(c["gate"], cid) or {}).get("accepted"))
        problems.extend(cardlint.lint_card(c, G.REPO, accepted=accepted))

    # 4. case-only collisions are invisible on this repo (core.ignorecase=true)
    seen: dict[str, str] = {}
    for cid, c in sorted(cards.items()):
        for wp in c.get("write_paths", []):
            k = G.norm_path(wp).casefold()
            if k in seen and seen[k] != wp:
                problems.append(f"{cid}: write_path {wp!r} collides case-only with {seen[k]!r}")
            seen[k] = wp

    # 5. channel lines and questions validate line by line
    problems.extend(_jsonl_problems(G.STATUS_JSONL, SCHEMA_FOR["status"], "status"))
    problems.extend(_jsonl_problems(G.INSTRUCTIONS_JSONL, SCHEMA_FOR["instruction"], "instruction"))
    problems.extend(_jsonl_problems(G.QUESTIONS_JSONL, SCHEMA_FOR["question"], "question"))

    # 6. receipts validate
    receipt_schema = G.load_schema(SCHEMA_FOR["receipt"])
    for f in sorted((G.EVIDENCE / "build").rglob("receipt.json")):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            problems.append(f"{f}: unparseable ({exc})")
            continue
        for e in G.schema_errors(receipt_schema, r):
            problems.append(f"{f}: {e}")

    # 6b. gate-exit reports validate (2026-10-05), and a report that names a failing card must
    #     name it among its cards, so the blockers list cannot drift from the evidence.
    exit_schema = G.load_schema(SCHEMA_FOR["gate_exit"])
    for f in sorted((G.EVIDENCE / "build").rglob("exit_report.json")):
        try:
            rep = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            problems.append(f"{f}: unparseable ({exc})")
            continue
        for e in G.schema_errors(exit_schema, rep):
            problems.append(f"{f}: {e}")
        for cid in rep.get("failing_cards", []):
            if rep.get("cards", {}).get(cid, {}).get("accepted", True):
                problems.append(f"{f}: failing_cards names {cid} but its entry is accepted")

    # 7. source_refs must resolve, and the plan must not have moved under an
    #    issued card (bootstrap-fidelity control F2)
    problems.extend(_source_ref_problems(cards))

    # 8. REQ coverage (bootstrap-fidelity control F1) - catches OMISSION, which
    #    a per-card review structurally cannot see.
    problems.extend(_req_problems(cards))

    # 9. the derived status authority must equal a fresh rebuild
    rebuilt = V.rebuild_state()
    state_schema = G.load_schema(SCHEMA_FOR["state"])
    for e in G.schema_errors(state_schema, rebuilt):
        problems.append(f"rebuilt state: {e}")
    if G.STATE_FILE.exists():
        committed = G.load_yaml(G.STATE_FILE)
        if _state_core(committed) != _state_core(rebuilt):
            problems.append(
                "project/state.yaml does not match a fresh rebuild from receipts+git "
                "(run `gatectl state --write`); the status authority must never be hand-edited"
            )
    elif cards:
        problems.append("project/state.yaml is missing (run `gatectl state --write`)")

    # 9b. every commit tagged for a card already on `main` must belong to a card that was
    # ACCEPTED (or SUPERSEDED, or accepted at some point in main's own history and later
    # legitimately regressed by a gate-exit re-verification) - see _commit_provenance_problems'
    # own docstring. TC-574 (2026-10-23): a product-code fix landed directly on a checked-out
    # main, self-declared "verified" with no gatectl verify/accept ever run; nothing else in
    # this function would have caught it, and `next` only surfaced it days and six cards later
    # once it ran out of READY work.
    problems.extend(_commit_provenance_problems(rebuilt, cards))

    # 10. every schema-declared budget checked against the REAL artifact.
    #     A const nothing reads is a lie with a certificate.
    problems.extend(_budget_problems())

    # 11. this checkout's own LOCAL git config must never override user.email/user.name or
    #     set core.bare=true - a persistent, always-on detector for the exact corruption class
    #     (a leaked GIT_DIR redirecting a test fixture's own git init/config onto this real
    #     repo) recorded in docs/DECISION_LOG.md's 2026-10-10 entry. Independent of the
    #     .githooks/pre-commit and pre-push guards - this catches it even if config changes
    #     between commits, or hooks are bypassed, with no commit required to notice.
    problems.extend(_git_identity_problems())

    # 12. every standalone-image record (evidence/release/*.json, REQ-G3-004) validates against its
    #     schema, was built from a commit in this history, and still matches its copied gate report.
    problems.extend(R.problems())

    for p in problems:
        print(f"FAIL {p}")
    if problems:
        print(f"\n{len(problems)} problem(s)")
        return G.EXIT_FAIL
    print(f"OK  {len(cards)} card(s), state matches rebuild, all artifacts valid")
    return G.EXIT_OK


def _state_core(s):
    """Compare everything except the generation timestamp."""
    return {k: v for k, v in s.items() if k != "generated_at"} if isinstance(s, dict) else s


def _cycle_problems(cards):
    colour: dict[str, int] = {}
    out: list[str] = []

    def visit(n, stack):
        if colour.get(n) == 2:
            return
        if colour.get(n) == 1:
            out.append(f"dependency cycle: {' -> '.join([*stack, n])}")
            return
        colour[n] = 1
        for d in cards.get(n, {}).get("depends_on", []):
            if d in cards:
                visit(d, [*stack, n])
        colour[n] = 2

    for cid in sorted(cards):
        visit(cid, [])
    return out


def _ancestors(cards, cid, seen=None):
    """Every card `cid` transitively depends on."""
    seen = seen if seen is not None else set()
    for d in cards.get(cid, {}).get("depends_on", []):
        if d in cards and d not in seen:
            seen.add(d)
            _ancestors(cards, d, seen)
    return seen


def _superseded_card_ids() -> set[str]:
    """Cards retired by a `supersede` instruction. A superseded card no longer writes anything; its
    successor carries its write paths (TC-199 -> TC-202, 2026-10-04). Read from the channel directly,
    so this check never depends on the derived state it is validating."""
    out: set[str] = set()
    channel = G.REPO / "ops" / "instructions.jsonl"
    if not channel.exists():
        return out
    for line in channel.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if d.get("kind") == "supersede" and d.get("target_card"):
            out.add(d["target_card"])
    return out


def _overlap_problems(cards):
    """Overlapping write_paths are a race - but only between cards that can be
    in flight at the same time. A superseded card claims nothing: its successor carries its paths.

    Two cards ordered by a dependency edge can never race: the later one starts
    only after the earlier is ACCEPTED. So a skeleton card owning `src/pkg/**`
    and a later card owning `src/pkg/indexing/**` is correct design, not a
    conflict. Flagging it anyway would push card authors into contorted,
    file-by-file path lists for no safety gain.
    """
    out = []
    retired = _superseded_card_ids()
    # 2026-10-05: retired cards leave the racing set but stay in the dependency graph. A chain
    # A -> R -> B through a superseded R still orders A before B; dropping R would make A and B look
    # concurrent and flag a race that cannot happen (found when four cards were superseded at once).
    ids = sorted(cid for cid in cards if cid not in retired)
    for i, a in enumerate(ids):
        for b in ids[i + 1 :]:
            if b in _ancestors(cards, a) or a in _ancestors(cards, b):
                continue  # dependency-ordered: they cannot overlap in time
            for x in cards[a].get("write_paths", []):
                for y in cards[b].get("write_paths", []):
                    nx, ny = G.norm_path(x).casefold(), G.norm_path(y).casefold()
                    if nx == ny or G.path_matches(y.rstrip("/*"), x) or G.path_matches(x.rstrip("/*"), y):
                        out.append(f"{a} and {b} both claim overlapping write_paths ({x} / {y})")
    return out


def _jsonl_problems(path: Path, schema_name: str, label: str):
    if not path.exists():
        return []
    schema = G.load_schema(schema_name)
    out, prev_ts = [], ""
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            out.append(f"{path.name}:{n}: unparseable ({exc})")
            continue
        for e in G.schema_errors(schema, obj):
            out.append(f"{path.name}:{n}: {e}")
        ts = obj.get("ts", "")
        if ts and prev_ts and ts < prev_ts:
            out.append(f"{path.name}:{n}: timestamp {ts} goes backwards (after {prev_ts})")
        prev_ts = ts or prev_ts
    return out


def _source_ref_problems(cards):
    """A card's source_refs must still resolve to the exact section they were written against.

    Fully grandfathered once a card is ACCEPTED or SUPERSEDED (`_accepted_or_superseded_cards`,
    the same done-signal already used by the commit-guard fix above) - closely mirroring
    cardlint's own `accepted` grandfather clause just above this call site, extended to
    SUPERSEDED since a superseded card's own receipt was never separately accepted, only its
    successor's. source_refs are how a card was justified at AUTHORING time; once its work is
    done, that justification is historical record, not a live constraint re-checked forever
    after.

    This now covers the file-existence case too, not only hash-drift, per an explicit operator
    decision (docs/DECISION_LOG.md, 2026-10-10): the former external mission-plan file
    (C:\\Users\\prora\\.claude\\plans\\mission-plan-and-stateful-sprout.md) that ~300 already-
    accepted cards cite is retired and not coming back - "you do not need the legacy plan file...
    validate from internally maintained taskcards" - yet every one of those cards' source_refs
    still pointed at it, so gatectl validate reported hundreds of failures. That alone was
    already an accepted condition, but it has a sharper consequence found while pushing this
    very commit: `scripts/ci_check.sh`'s gatectl step hard-fails on any validate problem, which
    made `.githooks/pre-push` refuse every push, from any commit, unconditionally, until this
    was fixed - not a cosmetic validate-output issue but a full push outage. Recorded as a
    PROVISIONAL_ACCEPT rather than stopping the loop to ask (AGENTS.md's "you decide, you never
    ask"): an unaccepted card whose cited file truly vanishes is still a real authoring problem
    and is NOT grandfathered.
    """
    out = []
    done_cards = _accepted_or_superseded_cards()
    for cid, c in sorted(cards.items()):
        if done_cards.get(cid):
            continue
        for ref in c.get("source_refs", []):
            f = Path(ref["file"])
            if not f.is_absolute():
                f = G.REPO / f
            if not f.exists():
                out.append(f"{cid}: source_ref file does not exist: {ref['file']}")
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if ref["anchor"] not in text:
                out.append(f"{cid}: source_ref anchor not found in {ref['file']}: {ref['anchor']!r}")
                continue
            digest = G.sha256_bytes(_section_bytes(text, ref["anchor"]))
            if digest != ref["sha256"]:
                out.append(
                    f"{cid}: source_ref {ref['anchor']!r} has changed since this card was written "
                    f"(expected {ref['sha256'][:12]}, got {digest[:12]}) - re-read the section "
                    f"and re-issue the card rather than updating the hash"
                )
    return out


def _section_bytes(text: str, anchor: str) -> bytes:
    """Bytes of the section starting at `anchor` up to the next heading."""
    i = text.index(anchor)
    rest = text[i:]
    lines = rest.splitlines()
    body = [lines[0]]
    for ln in lines[1:]:
        if ln.startswith("#") or ln.startswith("### "):
            break
        body.append(ln)
    return "\n".join(body).encode("utf-8")


def _req_problems(cards):
    reqs_file = G.OPS / "requirements.yaml"
    if not reqs_file.exists():
        return []
    data = G.load_yaml(reqs_file) or {}
    reqs = {r["id"]: r for r in data.get("requirements", [])}
    out = []
    claimed: dict[str, list[str]] = {}
    proven: set[str] = set()
    for cid, c in sorted(cards.items()):
        for r in c.get("satisfies", []):
            if r not in reqs:
                out.append(f"{cid}: satisfies unknown requirement {r}")
            claimed.setdefault(r, []).append(cid)
        for chk in c.get("checks", []):
            for r in chk.get("proves", []):
                if r not in reqs:
                    out.append(f"{cid}: a check proves unknown requirement {r}")
                proven.add(r)
    for rid, r in sorted(reqs.items()):
        if rid not in claimed:
            out.append(f"{rid} ({r.get('gate')}) is claimed by no card - a missing REQ is a missing card")
        elif rid not in proven:
            out.append(f"{rid} is claimed by {claimed[rid]} but no check names it in `proves`")
    return out


def _git_identity_problems():
    """This checkout's own LOCAL git config must never override user.email/user.name, or set
    core.bare=true - see cmd_validate's own section 11 call site for the full rationale.
    `git config --local --get` exits non-zero when the key is unset at local scope, which is
    the only state this checkout should ever be in; any success means a local override exists
    regardless of its value, since this project has no legitimate reason to ever set one.
    """
    out = []
    rc, _, _ = G.run(["git", "config", "--local", "--get", "user.email"])
    if rc == 0:
        out.append(
            "this checkout's LOCAL git config sets user.email - local config overrides the "
            "global identity and must never be set here (see docs/DECISION_LOG.md's "
            "2026-10-10 entry); run `git config --unset user.email`"
        )
    rc, _, _ = G.run(["git", "config", "--local", "--get", "user.name"])
    if rc == 0:
        out.append(
            "this checkout's LOCAL git config sets user.name - same issue as user.email "
            "above; run `git config --unset user.name`"
        )
    rc, out_bare, _ = G.run(["git", "config", "--get", "core.bare"])
    if rc == 0 and out_bare.strip() == "true":
        out.append(
            "core.bare=true in this checkout's own config - a real working checkout must "
            "never be bare (see docs/DECISION_LOG.md's 2026-10-10 entry); run "
            "`git config core.bare false`"
        )
    return out


_CARD_TAG_RE = re.compile(r"\((G[0-5])/(TC-\d{3}[a-z]?)\)\s*$")


def _commit_provenance_problems(rebuilt, cards):
    """Every commit on `main` tagged `(GATE/TC-NNN)` (AGENTS.md Worker Rule 6) must belong to a
    card that is accepted now, or was accepted at some point in main's own history. The only
    governed path onto main is `gatectl integrate`, which refuses unless that card's receipt is
    already accepted (ops/integrate.py) - a commit that reaches main any other way is
    indistinguishable by eye from a properly integrated one, so this reads git history directly
    rather than trusting anything derived from it.

    Found by direct reflog comparison (2026-10-24 audit): a properly integrated commit is
    `cherry-pick: ...`; TC-574's two commits were plain `commit: ...`, with no `worker/TC-574`
    branch ever created and no `evidence/build/G3/TC-574/` ever written. `cmd_validate`'s step 9
    (state-rebuild check) does not catch this: an IN_PROGRESS card under the 3-attempt cap is an
    ordinary, unremarkable status, so nothing else here treats it as a problem, and the only
    thing that eventually surfaced it was `next` running out of READY cards once enough later
    cards had been dispatched on top of it.

    A card accepted once and later regressed by a real gate-exit re-verification (confirmed for
    TC-345/346/347/349/350/377: each has its own `worker/<card>` branch that is NOT an ancestor
    of main, and a real receipt with a genuine failure reason) is a tracked rework-backlog gap,
    not a provenance bypass - the "ever accepted in main's own history" clause below exists
    specifically so this check does not conflate the two and drown the real signal.
    """
    out: list[str] = []
    rc, _, _ = G.run(["git", "rev-parse", "--verify", "main"])
    if rc != 0:
        return out
    status_by_id = {r["id"]: r["status"] for r in rebuilt.get("cards", [])}
    gate_by_id = {r["id"]: r["gate"] for r in rebuilt.get("cards", [])}
    _, log, _ = G.run(["git", "log", "main", "--format=%H\x1f%s"])
    tagged: dict[str, list[str]] = {}
    for line in log.splitlines():
        if "\x1f" not in line:
            continue
        sha, subject = line.split("\x1f", 1)
        m = _CARD_TAG_RE.search(subject.strip())
        if m:
            tagged.setdefault(m.group(2), []).append(sha)
    for cid, shas in sorted(tagged.items()):
        if cid not in cards:
            continue  # retired, pre-redesign card id; outside this check's jurisdiction
        if status_by_id.get(cid) in ("ACCEPTED", "SUPERSEDED"):
            continue
        gate = gate_by_id.get(cid) or cards[cid].get("gate", "")
        receipt_path = f"evidence/build/{gate}/{cid}/receipt.json"
        _, path_log, _ = G.run(["git", "log", "main", "--format=%H", "--", receipt_path])
        ever_accepted = False
        for rev in path_log.splitlines():
            rev = rev.strip()
            if not rev:
                continue
            rc2, blob, _ = G.run(["git", "show", f"{rev}:{receipt_path}"])
            if rc2 != 0:
                continue
            try:
                if json.loads(blob).get("accepted"):
                    ever_accepted = True
                    break
            except json.JSONDecodeError:
                continue
        if ever_accepted:
            continue
        out.append(
            f"UNVERIFIED COMMIT ON main: {cid} has {len(shas)} commit(s) tagged for it already "
            f"on main (e.g. {shas[0][:12]}) but it has NEVER been accepted (current status "
            f"{status_by_id.get(cid, 'UNKNOWN')}). A commit for a card may reach main ONLY via "
            f"`gatectl integrate`, which refuses unless that card's receipt is already accepted "
            f"- this commit got onto main some other way (a direct commit on a checked-out main "
            f"is a known failure mode; see TC-574, 2026-10-23, for the precedent). Run `gatectl "
            f"verify {cid}` and `gatectl accept {cid}` against the commit already on main to "
            f"close the gap retroactively, or, if it cannot pass, treat it as FAILED_INTERNAL "
            f"and open a rework/replacement card - never edit project/state.yaml or the card to "
            f"make this message go away."
        )
    return out


def _budget_problems():
    """Walk schema-declared limits and assert them against the real file."""
    out = []
    budgets = {
        G.REPO / "AGENTS.md": 200,
    }
    for path, maxlines in budgets.items():
        if path.exists():
            n = len(path.read_text(encoding="utf-8").splitlines())
            if n > maxlines:
                out.append(f"{path.name} is {n} lines, budget is {maxlines}")
    return out


def _dispatch_rev_for(card_id: str):
    """The revision this card was last dispatched at.

    The supervisor should not have to remember a base SHA per card - getting it
    wrong produced two spurious verdicts already (an attempt-1 base reused for
    attempt 2 swept the supervisor's own governance commits into the diff and
    reported a scope violation that was not the worker's). The dispatch log
    already records it, so read it from there.
    """
    rev = None
    for ins in V.read_jsonl(G.INSTRUCTIONS_JSONL):
        if ins.get("target_card") == card_id and ins.get("kind") in ("dispatch", "rework"):
            rev = ins.get("issue_rev")
    return rev if rev and rev != "NONE" else None


def _resolve_base_and_issue(args):
    """Fill --base / --issue-rev from the dispatch log when not given."""
    base = getattr(args, "base", None)
    issue = getattr(args, "issue_rev", None)
    logged = _dispatch_rev_for(args.card)
    if not base:
        if not logged:
            G.die(f"no dispatch recorded for {args.card}; pass --base explicitly")
        base = logged
    if not issue:
        # Read the card as it stands on the current branch tip, which is where
        # a supervisor correction to the card itself would live.
        rc, head, _ = G.git("rev-parse", "HEAD")
        issue = _last_rev_touching(f"plans/{args.card}.yaml") or head
    return base, issue


def _last_rev_touching(path: str):
    rc, out, _ = G.git("log", "-1", "--format=%H", "--", path)
    return out.strip() or None


# --------------------------------------------------------------------------
# the worker loop's single decision point
# --------------------------------------------------------------------------
def _main_checkout() -> Path:
    """The main checkout's root, even when called from a worker worktree.

    Every worktree shares one git common directory, and its parent is the main checkout.
    The supervisor channel lives there, so a worker reads one authority and never a stale copy.
    """
    rc, out, _ = G.git("rev-parse", "--git-common-dir")
    if rc != 0 or not out:
        return G.REPO
    common = Path(out.strip())
    if not common.is_absolute():
        common = G.REPO / common
    return common.resolve().parent


def _accepted_or_superseded_cards() -> dict:
    """Card id -> True if gatectl's own rebuilt state already considers it done.

    This is the real, receipt-backed signal (`gateverify.rebuild_state`, the same function
    `project/state.yaml` is asserted equal to) - not status.jsonl's `committed`/`blocked` phase
    lines, which real acceptance (`gatectl accept`) never writes. Checking status.jsonl alone
    was stale: every card ever dispatched read as permanently open regardless of being long
    since ACCEPTED or SUPERSEDED on main, defeating the open-dispatch check's own purpose
    (found 2026-10-10 while fixing the git-identity incident - see docs/DECISION_LOG.md).
    """
    s = V.rebuild_state()
    return {c["id"]: c["status"] in ("ACCEPTED", "SUPERSEDED") for c in s["cards"]}


def _all_open_dispatches() -> list:
    """Every open dispatch, one per card. The commit guard must see all of them, not only the newest."""
    latest = {}
    for ins in V.read_jsonl(_main_checkout() / "ops" / "instructions.jsonl"):
        if ins.get("kind") in ("dispatch", "rework") and ins.get("target_card") != "ALL":
            latest[ins["target_card"]] = ins
    closed = {
        (st.get("card"), st.get("attempt"))
        for st in V.read_jsonl(G.STATUS_JSONL)
        if st.get("phase") in ("committed", "blocked")
    }
    done_cards = _accepted_or_superseded_cards()
    return [
        ins
        for ins in latest.values()
        if (ins["target_card"], ins["attempt"]) not in closed and not done_cards.get(ins["target_card"])
    ]


def _open_dispatch(card: str | None = None):
    """The dispatch the worker still owes work for, if any.

    A dispatch is OPEN when the latest dispatch/rework instruction for a card has no matching
    `committed` or `blocked` status line at that same attempt, AND the card is not already
    ACCEPTED or SUPERSEDED (see `_accepted_or_superseded_cards`). With `card`, only that card is
    considered, which is what lets several workers run at once, each in its own worktree. Without
    it, the most recent open dispatch across all cards is returned, as before.

    The instructions come from the main checkout (see _main_checkout). The status lines come from
    the current checkout, because the worker appends its own status in its worktree.
    """
    latest = {}
    for ins in V.read_jsonl(_main_checkout() / "ops" / "instructions.jsonl"):
        if ins.get("kind") in ("dispatch", "rework") and ins.get("target_card") != "ALL":
            latest[ins["target_card"]] = ins
    if not latest:
        return None
    if card is not None:
        ins = latest.get(card)
        if ins is None:
            return None
    else:
        ins = max(latest.values(), key=lambda i: i["ts"])

    done = any(
        st.get("card") == ins["target_card"]
        and st.get("attempt") == ins["attempt"]
        and st.get("phase") in ("committed", "blocked")
        for st in V.read_jsonl(G.STATUS_JSONL)
    ) or _accepted_or_superseded_cards().get(ins["target_card"], False)
    return None if done else ins


def cmd_worker_tick(args) -> int:
    """Print exactly one instruction for the worker loop, then exit.

    The worker never decides what to work on, never verifies, and never
    accepts. It does the work named here and stops. Verification authority
    stays with the supervisor - a loop that graded its own homework would
    forfeit the one property this design rests on.
    """
    state = V.rebuild_state()
    cards = state["cards"]

    if (
        cards
        and all(c["status"] in ("ACCEPTED", "SUPERSEDED") for c in cards)
        and not state["open_questions"]["open"]
    ):
        print("DONE")
        print("Every card is ACCEPTED and no open question remains. Stop the loop.")
        return G.EXIT_OK

    ins = _open_dispatch(getattr(args, "card", None))
    if ins is None:
        print("WAIT")
        blocked = [
            c["id"] for c in cards if c["status"] in ("FAILED_INTERNAL", "BLOCKED_EXTERNAL", "BLOCKED_ENV")
        ]
        if blocked:
            print(f"No open dispatch. Cards needing supervisor attention: {blocked}")
        else:
            print("No open dispatch. Your last commit is awaiting supervisor verification,")
            print("or the supervisor has not dispatched the next card yet. Do no work.")
        return G.EXIT_OK

    card_id = ins["target_card"]
    # D1: a worker must not be sent to a card whose checks cannot run here.
    row: dict = next((c for c in cards if c["id"] == card_id), {})
    if row.get("status") == "BLOCKED_ENV":
        print("WAIT")
        print(f"{card_id} is BLOCKED_ENV: {row['blocker']['summary']}.")
        print("Do no work. The supervisor re-runs review once the environment is fixed.")
        return G.EXIT_OK
    print(f"WORK {card_id} attempt={ins['attempt']}")
    print(f"card file    : plans/{card_id}.yaml")
    print(f"card_sha256  : {ins['card_sha256'][:16]}")
    print(f"dispatched at: {ins['issue_rev'][:12]}")
    print()
    print("SUPERVISOR INSTRUCTION:")
    print(f"  {ins['instruction']}")

    # Corrections issued AFTER the dispatch must reach the worker too. Without
    # this only dispatch/rework lines were ever surfaced, so a mid-flight
    # root_cause - a card defect the supervisor found before it bit - would sit
    # in the channel unread until the card had already failed once.
    later = [
        i
        for i in V.read_jsonl(G.INSTRUCTIONS_JSONL)
        if i["ts"] > ins["ts"]
        and i.get("kind") in ("root_cause", "stop")
        and i.get("target_card") in (card_id, "ALL")
    ]
    for i in later:
        print()
        print(f"LATER {i['kind'].upper()} ({i['ts']}):")
        print(f"  {i['instruction']}")
    return G.EXIT_OK


def _preflight_card(card_id: str) -> tuple[list[str], list[str]]:
    """Run the card preflight (ops/cardpreflight.py) for one card against the working tree."""
    card = G.all_cards()[card_id]
    count = PF.venv_collect_count(
        G.REPO, str(G.venv_python()), G.run, network=bool(card.get("network", False))
    )
    return PF.preflight(card, G.REPO, count)


def cmd_preflight(args) -> int:
    """Check cards for authoring defects before any worker is dispatched (Round-3 item SUP-1).

    With no argument it checks every card that is not yet accepted or superseded.
    """
    cards = G.all_cards()
    if args.cards:
        ids = list(args.cards)
    else:
        done = {
            row["id"] for row in V.rebuild_state()["cards"] if row["status"] in ("ACCEPTED", "SUPERSEDED")
        }
        ids = sorted(c for c in cards if c not in done)
    bad = 0
    for cid in ids:
        if cid not in cards:
            print(f"FAIL {cid}: no such card")
            bad += 1
            continue
        problems, warnings = _preflight_card(cid)
        for p in problems:
            print(f"FAIL {p}")
        for w in warnings:
            print(f"WARN {w}")
        if problems:
            bad += 1
        else:
            print(f"OK   {cid}: preflight clean" + (f" ({len(warnings)} warning(s))" if warnings else ""))
    return G.EXIT_FAIL if bad else G.EXIT_OK


def cmd_dispatch_next(args) -> int:
    """Supervisor: dispatch the deterministic next card in one step.

    The card must pass the preflight first (a defective card costs a worker round trip and a review). There is no bypass flag:
    fix the card.
    """
    state = V.rebuild_state()
    card_id = args.card or V.next_card(state)
    if not card_id:
        print("no READY card to dispatch")
        return G.EXIT_FAIL
    if getattr(args, "preflight", False):
        problems, warnings = _preflight_card(card_id)
        for w in warnings:
            print(f"WARN {w}")
        if problems:
            for p in problems:
                print(f"FAIL {p}")
            print(
                f"DISPATCH REFUSED - {card_id} failed the preflight; fix the card (it has not been dispatched)"
            )
            return G.EXIT_FAIL
    ns = argparse.Namespace(
        target=card_id,
        kind=args.kind,
        instruction=args.instruction
        or (
            f"Execute plans/{card_id}.yaml exactly. Write only inside its write_paths. "
            "Before you commit, run `ruff format` and `ruff check` on every Python file you changed "
            "(the review rejects unformatted files), run every check of the card, and kill any process "
            "you start. Your branch must descend from the commit named in this instruction. "
            "You do not decide whether your card passed."
        ),
        attempt=args.attempt,
    )
    return cmd_instruct(ns)


def cmd_question_append(args) -> int:
    """Open a provisional decision. Work continues; gate exit does not.

    This is how "no human in the loop" survives contact with a question nobody
    present can answer: the loop records what it decided and why, keeps going,
    and the debt is collected at a gate boundary in daylight instead of stalling
    at 3am.
    """
    existing = V.read_jsonl(G.QUESTIONS_JSONL)
    nid = f"OQ-{len(existing) + 1:03d}"
    line = {
        "ts": G.now_utc(),
        "id": nid,
        "card": args.card,
        "question": args.question,
        "provisional_decision": args.decision,
        "rationale": args.rationale,
        "status": "OPEN",
        "consumed_by": args.consumed_by.split(","),
    }
    errs = G.schema_errors(G.load_schema(SCHEMA_FOR["question"]), line)
    if errs:
        for e in errs:
            print(f"FAIL {e}")
        return G.EXIT_FAIL
    G.QUESTIONS_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with G.QUESTIONS_JSONL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    G.STATE_FILE.write_text(G.dump_yaml(V.rebuild_state()), encoding="utf-8")
    print(f"opened {nid} (blocks gate exit for {line['consumed_by']}, blocks no work)")
    return G.EXIT_OK


def cmd_holdout_check(args) -> int:
    """Run a holdout against the WORKING TREE before it is ever wired into a verdict.

    Holdouts are the one thing in this system nothing else checks. They are
    supervisor-authored, unreviewed, and they can reject a card outright - so a
    bug in a holdout is indistinguishable, from the worker's side, from a real
    defect in its own work. Three consecutive bugs in one holdout (wrong
    constructor, wrong field names, invalid enum value) is what made this a
    command rather than a habit.

    Green here does not mean the card is right. It means the ORACLE runs, so a
    red result during verification is a real finding rather than my typo.
    """
    src = G.EVIDENCE / "holdout" / args.card
    if not src.is_dir():
        print(f"no holdout at {src.relative_to(G.REPO)}")
        return G.EXIT_FAIL
    py = G.venv_python()
    rc, out, err = G.run([str(py), "-m", "pytest", str(src), "-q", "-p", "no:cacheprovider"], timeout=600)
    print(out[-1500:] or err[-1500:])
    if rc == 0:
        print(f"HOLDOUT OK - {args.card}'s oracle runs clean against the working tree")
    else:
        print(f"HOLDOUT BROKEN - fix the oracle before trusting any verdict it produces (exit {rc})")
    return rc


def _worker_commit_problems(card: str, write_paths: list[str], staged: list[str]) -> list[str]:
    """Why a worker's staged paths may not be committed. Empty when they may.

    Pure, so the rule is testable without git. The old escape, FOSS_MCP_WORKER=1, skipped the
    guard for every path. A worker now names its own card, and may commit only paths that card
    declares. GLOBAL_DENY is refused even when a write path would match it.
    """
    if not staged:
        return [f"{card}: nothing is staged"]
    out = []
    for p in sorted(staged):
        if G.matches_any(p, G.GLOBAL_DENY):
            out.append(f"{p}: globally denied for workers")
        elif not G.matches_any(p, write_paths):
            out.append(f"{p}: outside {card}'s declared write_paths")
    return out


def _worker_commit_guard(card: str) -> int:
    """A worker's commit check: its card must have an open dispatch, and every staged path must be in its write_paths."""
    ins = _open_dispatch(card)
    if ins is None:
        print(f"WORKER COMMIT BLOCKED - {card} has no open dispatch on the channel")
        return G.EXIT_FAIL
    data, _ = G.load_card_at_rev(card, ins["issue_rev"])
    _, out, _ = G.run(["git", "diff", "--cached", "--name-only"])
    staged = [line.strip() for line in out.splitlines() if line.strip()]
    problems = _worker_commit_problems(card, data.get("write_paths", []), staged)
    if problems:
        print(f"WORKER COMMIT BLOCKED - {card}:")
        for p_ in problems[:20]:
            print(f"    {p_}")
        return G.EXIT_FAIL
    print(f"OK  {card}: every staged path is inside its declared write_paths")
    return G.EXIT_OK


# The baked demo data and the verification caches are refreshed by the supervisor from the validated
# cluster after each content wave (docs/DECISION_LOG.md 2026-10-11 and 2026-10-17). They are data, not
# product code. A path under them can only be an in-flight worker's work if an OPEN card lists it in its
# write_paths; otherwise it cannot be swept by mistake, and refusing the commit only forces the supervisor
# to wait for an unrelated worker (2026-10-17: the second data refresh was blocked by TC-553).
SUPERVISOR_DATA_PREFIXES = ("infra/demo-manifests/", "tests/fixtures/verified_examples/")


def supervisor_data_not_owned_by_open_card(path: str, open_dispatches: list) -> bool:
    """True when *path* is supervisor-owned data and no open dispatch's card (as issued) may write it.

    Strict on any doubt: a card that cannot be read counts as owning the path.
    """
    if not path.startswith(SUPERVISOR_DATA_PREFIXES):
        return False
    for ins in open_dispatches:
        try:
            card, _ = G.load_card_at_rev(ins["target_card"], ins["issue_rev"])
        except SystemExit:
            return False
        if G.matches_any(path, card.get("write_paths", []) or []):
            return False
    return True


def cmd_commit_guard(args) -> int:
    """Refuse to let the supervisor sweep a worker's uncommitted work into its own commit.

    This happened for real: `git add -A` while a worker had TC-018's deliverable
    sitting in the tree put eleven product files into a supervisor commit whose
    message was about a lockfile. Provenance was corrupted three ways - the work
    was attributed to the wrong author, the message described something else, and
    because the commit carried the supervisor trailer, scope attribution
    classified it as governance and skipped it, so that product code was never
    scope-checked at all.

    The two roles share one filesystem, which was already identified as the
    design's weak point. Prose did not prevent it, so this does.

    The real risk condition is narrower than "any non-governance path is
    uncommitted": it is specifically that a WORKER CARD IS IN FLIGHT. A path
    heuristic (GLOBAL_DENY-complement) is only a proxy for that, and it produces
    real false positives - the supervisor legitimately writing CI infrastructure
    or a governance test file outside GLOBAL_DENY (`.github/**`,
    `tests/test_githooks.py`) gets blocked identically to a genuinely swept
    worker deliverable. So check the actual signal first: if no dispatch is
    open, nothing in the tree can be an in-flight worker's forgotten work, by
    definition, and the path heuristic is skipped entirely.
    """
    worker = getattr(args, "worker", None)
    if worker:
        return _worker_commit_guard(worker)
    if not _all_open_dispatches():
        print("OK  no dispatch is open; nothing in the tree can be an in-flight worker's work")
        return G.EXIT_OK

    # A dispatch IS open. Per AGENTS.md the supervisor never writes product code
    # while that is true, so the coarse heuristic is the right, deliberately
    # strict rule here: anything outside GLOBAL_DENY/docs is presumptively the
    # open card's own work and must not be swept into a supervisor commit.
    # G.git() strips its output, which eats the leading space of porcelain's
    # first line and makes fixed-width slicing lose a character. Use the raw
    # runner so "XY<space>PATH" stays intact.
    # -uall: list every untracked file, not a collapsed directory, so each path can be judged on its own.
    _, out, _ = G.run(["git", "status", "--porcelain", "-uall"])
    product = []
    open_dispatches = _all_open_dispatches()
    for line in out.splitlines():
        if len(line) < 4:
            continue
        # porcelain v1 is "XY<space>PATH"; a rename is "PATH -> NEWPATH".
        path = line[3:].strip().strip('"')
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip().strip('"')
        if not path:
            continue
        if G.matches_any(path, G.GLOBAL_DENY) or path.startswith("docs/") or path == "AGENTS.md":
            continue  # supervisor-owned or shared documentation
        if supervisor_data_not_owned_by_open_card(path, open_dispatches):
            continue  # supervisor-owned baked data that no open card is allowed to write
        product.append(path)

    if product:
        print("SUPERVISOR COMMIT BLOCKED - uncommitted product paths present:")
        for p_ in sorted(product)[:20]:
            print(f"    {p_}")
        print("\nThese belong to a worker. Stage explicit supervisor paths instead of `git add -A`,")
        print("or wait for the worker to commit. Never let them land under the supervisor trailer.")
        return G.EXIT_FAIL
    print("OK  no worker product paths are uncommitted; a supervisor commit is safe")
    return G.EXIT_OK


def related_offline_tests(write_paths: list[str], tests: dict[str, str]) -> list[str]:
    """Test files that exercise the same modules as a card's write_paths and can run offline.

    Pure, so the rule is testable without git. A test is related when its text names the stem of a
    product or infrastructure write path (build_chunks for infra/build_chunks.py). A test that reaches
    the network, or that runs the CI or a hook, is excluded: it cannot run in review, and it would
    recurse. These are the same rules cardlint applies to cards.
    """
    stems = {Path(p).stem for p in write_paths if not p.startswith("tests/") and len(Path(p).stem) >= 5}
    out = []
    for name, text in sorted(tests.items()):
        # A helper module under tests/ (reextraction_checks.py) is imported by tests, never collected: named on
        # the pytest command line it is collected anyway and its `test_*` helper functions error for missing fixtures
        # (TC-553 review, 2026-10-17). Only files pytest itself would collect belong here.
        base = Path(name).name
        if not (base.startswith("test_") or base.endswith("_test.py")):
            continue
        if not any(s in text for s in stems):
            continue
        if any(h in text for h in CL.NETWORK_HINTS) or any(h in text for h in CL.CI_HINTS):
            continue
        out.append(name)
    return out


PRODUCT_ROOTS = ("src/", "infra/", "config/", "schemas/", "scripts/", "ops/")
REVIEW_SUITE_ENV = "FOSS_MCP_REVIEW_SUITE"


def touches_product(write_paths: list[str]) -> bool:
    """True when a card may change code, served data or configuration. Pure, so the rule is testable."""
    return any(p.startswith(PRODUCT_ROOTS) for p in write_paths)


def full_suite_selection(tests: dict[str, str]) -> list[str]:
    """The pytest arguments for the whole offline suite: both test trees, without the container tests (they
    cannot share the machine with a copy of themselves) and without any test that runs the CI or a hook
    (it would recurse into this gate).

    Pure, so the rule is testable without git.
    """
    roots = [r for r in ("tests", "ops/tests") if any(p.startswith(f"{r}/") for p in tests)]
    ignored = ["tests/e2e"]
    ignored += sorted(
        p
        for p, text in tests.items()
        if not p.startswith("tests/e2e/") and any(h in text for h in CL.CI_HINTS)
    )
    return [*roots, *(f"--ignore={p}" for p in ignored)]


def _review_related_tests(card: str, head: str, issue: str) -> tuple[bool, str]:
    """Run the offline tests at the head, in a throwaway worktree: the whole offline suite when it can run
    in parallel, otherwise the tests related to the card's write_paths.

    Returns (passed, output). The worktree is removed afterwards, so the main checkout is not touched.
    """
    data, _ = G.load_card_at_rev(card, issue)
    _, listing, _ = G.run(["git", "ls-tree", "-r", "--name-only", head, "--", "tests", "ops/tests"])
    texts: dict[str, str] = {}
    for p in listing.splitlines():
        if p.endswith(".py"):
            _, text, _ = G.run(["git", "show", f"{head}:{p}"])
            texts[p] = text
    related = related_offline_tests(data.get("write_paths", []), texts)
    # 2026-11-25: running only the related files let a card land with `main` red (TC-853), and every worker
    # therefore ran the whole suite serially, about 70 minutes per card. In parallel the gate itself can run
    # all of it in a fraction of that, so it does, and the result is the gate's evidence, not a worker's claim.
    # The whole suite took more than half an hour on the loaded host and held up every other card, so a review
    # runs the related tests; the supervisor runs the whole suite beside the loop after integrations, and a push
    # runs it again. FOSS_MCP_REVIEW_SUITE=full puts it back into the review for a card that can change the product.
    wants_full = os.environ.get(REVIEW_SUITE_ENV) == "full" and touches_product(data.get("write_paths", []))
    if wants_full and PAR.parallel_args(G.venv_python()):
        related = full_suite_selection(texts)
    if not related:
        return True, "no related offline tests"
    # 2026-10-17: three reviews (TC-549, TC-530, TC-550) were rejected here with failures that matched the
    # card's own negative control (a mutated value such as `cap 9357`) although the head was clean, and two
    # of them passed unchanged on a solo rerun; each false rejection cost about 45 minutes. The cause was
    # not found, so this step now proves its tree is the head with no local change and, on a failure,
    # repeats once in a FRESH worktree. A genuine failure fails twice and is still rejected.
    return related_with_one_retry(related_runner(related, head, _run_related_once), len(related))


def related_runner(related: list[str], head: str, run):
    """The two attempts of the related step: first everything, in parallel; then only what failed, alone.

    Several tests start a test run of their own under a fixed time limit, which a loaded host running twelve
    workers exceeds (TC-865, 2026-11-25). When the failed files cannot be identified, the second attempt runs
    everything again, also serially. Pure apart from `run`, so the rule is testable.
    """
    state = {"files": related, "parallel": True}

    def attempt() -> tuple[bool, str]:
        ok, out, failed = run(state["files"], head, state["parallel"])
        if not ok and state["parallel"]:
            state["files"] = failed or related
        state["parallel"] = False
        return ok, out

    return attempt


def failed_test_files(junit_xml: str) -> list[str]:
    """The test files with a failure or error in a junit report; empty when any of them cannot be named."""
    try:
        root = ElementTree.fromstring(junit_xml)
    except ElementTree.ParseError:
        return []
    files: set[str] = set()
    for case in root.iter("testcase"):
        if case.find("failure") is None and case.find("error") is None:
            continue
        parts = (case.get("classname") or "").split(".")
        index = next((i for i in range(len(parts) - 1, -1, -1) if parts[i].startswith("test_")), None)
        if index is None:
            return []
        files.add("/".join(parts[: index + 1]) + ".py")
    return sorted(files)


def related_with_one_retry(run_once, count: int) -> tuple[bool, str]:
    """(passed, output) of `run_once()`, repeated once after a failure. Pure, so the rule is testable."""
    ok, first_out = run_once()
    if ok:
        return True, first_out
    ok, out = run_once()
    if ok:
        return True, (
            f"{count} related files passed on the second attempt (first attempt failed; tail follows)\n"
            f"{first_out[-600:]}"
        )
    return False, (
        "related tests failed on both attempts; first attempt tail:\n" + first_out[-1200:] + "\n---\n" + out
    )[-3000:]


def _run_related_once(related: list[str], head: str, parallel: bool = True) -> tuple[bool, str, list[str]]:
    """One run of the related tests in a throwaway worktree that must be exactly `head`.

    Returns (passed, output tail, the files that failed).
    """
    tmp = Path(tempfile.mkdtemp(prefix="review_related_"))
    junit = tmp.parent / f"{tmp.name}.xml"
    try:
        G.run(["git", "worktree", "add", "--detach", str(tmp), head])
        rc, rev, _ = G.run(["git", "rev-parse", "HEAD"], cwd=tmp)
        _, dirty, _ = G.run(["git", "status", "--porcelain"], cwd=tmp)
        want_rc, want, _ = G.run(["git", "rev-parse", f"{head}^{{commit}}"])
        if rc != 0 or want_rc != 0 or rev.strip() != want.strip() or dirty.strip():
            return (
                False,
                f"related-tests worktree is not a clean checkout of {head[:12]}: HEAD {rev.strip()[:12]}, dirty {dirty.strip()[:200]!r}",
                [],
            )
        # G.run kills the whole process tree on a timeout (d7f5e846), so a hung related test cannot hang a review.
        prc, pout, perr = G.run(
            [
                str(G.venv_python()),
                "-m",
                "pytest",
                *related,
                *(PAR.parallel_args(G.venv_python()) if parallel else []),
                "-q",
                "-p",
                "no:cacheprovider",
                f"--junitxml={junit}",
            ],
            cwd=tmp,
            timeout=3000,
        )
        failed = failed_test_files(junit.read_text(encoding="utf-8")) if junit.is_file() else []
        return prc == 0, (pout + perr)[-3000:], failed
    finally:
        junit.unlink(missing_ok=True)
        G.run(["git", "worktree", "remove", "--force", str(tmp)])


def format_check_targets(changed_paths: list[str]) -> list[str]:
    """The Python files a card changed, which the repository formatter must leave untouched.

    Pure, so the rule is testable without git or ruff.
    """
    return sorted(p for p in changed_paths if p.endswith(".py"))


def _review_format(changed_paths: list[str], head: str) -> tuple[bool, str]:
    """Run `ruff format --check` on the card's changed Python files at the head.

    Added 2026-10-05, after three accepted cards (TC-209, TC-212, TC-213) left test files the CI format
    gate rejects: a card's own checks are not the whole contract, and the formatter is part of it.
    Returns (passed, output). Files the card deleted are skipped. The worktree is removed afterwards.
    """
    targets = format_check_targets(changed_paths)
    if not targets:
        return True, "no python files changed"
    tmp = Path(tempfile.mkdtemp(prefix="review_format_"))
    try:
        G.run(["git", "worktree", "add", "--detach", str(tmp), head])
        present = [p for p in targets if (tmp / p).is_file()]
        if not present:
            return True, "no python files remain at the head"
        proc = subprocess.run(
            [str(G.venv_python()), "-m", "ruff", "format", "--check", *present],
            cwd=tmp,
            capture_output=True,
            text=True,
        )
        return proc.returncode == 0, (proc.stdout + proc.stderr)[-2000:]
    finally:
        G.run(["git", "worktree", "remove", "--force", str(tmp)])


def receipt_rejected_by_review_gate(receipt: dict, prefix: str, output: str) -> dict:
    """The receipt a card keeps when a post-verify review gate (coverage, format, ...) rejects it.

    Pure, so it is testable. Keeps every other field, so the evidence still shows what ran, and
    records the rejection as the reason, prefixed with which gate caught it.
    """
    out = dict(receipt)
    out["accepted"] = False
    first = (output or "").strip().splitlines()[:1]
    out["reason"] = f"{prefix}: " + (first[0][:200] if first else "no detail")
    return out


def receipt_rejected_by_format(receipt: dict, format_output: str) -> dict:
    """Back-compat alias: the format gate's own rejection, with its historical reason prefix."""
    return receipt_rejected_by_review_gate(receipt, "ruff format --check failed", format_output)


def _reject_receipt(card: str, verified: dict, prefix: str, output: str) -> None:
    """Write the rejected receipt over the accepted one that verification just wrote.

    Without this, a review gate that runs after do_verify (coverage, format, ...) can print REWORK
    REQUIRED while the receipt on disk still says accepted: true, because do_verify already wrote it
    before the gate ran. The derived state reads only the receipt, so it would read ACCEPTED anyway
    (found on the format gate 2026-10-05/TC-217, found again on the coverage gate 2026-10-07/TC-227 -
    the same gate predates this fix and had the same bug the whole time).
    """
    gate = G.all_cards()[card]["gate"]
    path = V.receipt_dir(gate, card) / "receipt.json"
    path.write_text(
        json.dumps(receipt_rejected_by_review_gate(verified, prefix, output), indent=2) + "\n",
        encoding="utf-8",
    )


def cmd_review(args) -> int:
    """The supervisor's whole per-card action: verify, then accept or reject.

    Deliberately one command producing a bounded verdict. The dominant cost in
    this system is not the workers, it is a supervisor re-reading context every
    few minutes, so the review surface is a short program output rather than a
    reasoning task over raw logs.
    """
    base, issue = _resolve_base_and_issue(args)
    r = V.do_verify(args.card, base, args.head, issue)
    if r.get("blocked_env"):
        # D1: an environment fact, not a code verdict. Say so, and do not print
        # "REWORK REQUIRED", which would send a worker to change correct code.
        print(f"--- {args.card} ---")
        print(f"verdict      : BLOCKED_ENV (missing: {', '.join(r['blocked_env'])})")
        print("no check was run; this does not count against the attempt budget")
        return G.EXIT_FAIL
    print(f"--- {args.card} ---")
    print(f"base         : {base[:12]}   card as of: {issue[:12]}")
    print(
        f"scope        : {'ok' if r['scope']['ok'] else 'VIOLATION'} "
        f"({len(r['scope']['changed_paths'])} paths)"
    )
    for v in r["scope"]["violations"][:5]:
        print(f"  ! {v}")
    for run_ in r["runs"]:
        c0 = run_["checks"][0]
        counts = (
            f" tests={c0['tests']} skipped={c0['skipped']} failures={c0['failures']}" if "tests" in c0 else ""
        )
        print(f"clean run {run_['run']}  : exit {[c['exit_code'] for c in run_['checks']]}{counts}")
    nc = r["negative_control"]
    print(
        f"falsifier    : {nc['kind']} applied={nc['applied']} made_checks_fail={nc['patch_applied_failed']}"
    )
    print(f"verdict      : {r['reason']}")
    if not r["accepted"]:
        print(f"REWORK REQUIRED — see evidence/build/{r['gate']}/{args.card}/stdout.log")
        return G.EXIT_FAIL
    # Coverage (2026-10-04, after TC-190 broke an accepted card's test): the offline tests of the files
    # this card touches must also pass at the head. A card's own checks are not the whole contract.
    related_ok, related_out = _review_related_tests(args.card, args.head, issue)
    if not related_ok:
        _reject_receipt(
            args.card, r, "offline tests of files this card touches fail at the head", related_out
        )
        print("REWORK REQUIRED — offline tests of files this card touches fail at the head:")
        print(related_out)
        return G.EXIT_FAIL
    print(f"coverage     : ok ({related_out.splitlines()[-1] if related_out else 'no related tests'})")
    format_ok, format_out = _review_format(r["scope"]["changed_paths"], args.head)
    if not format_ok:
        _reject_receipt(args.card, r, "ruff format --check failed", format_out)
        print("REWORK REQUIRED — ruff format --check fails for files this card changed:")
        print(format_out)
        return G.EXIT_FAIL
    print(f"format       : ok ({format_out.splitlines()[-1] if format_out else 'clean'})")
    args_accept = argparse.Namespace(card=args.card, force_order=args.force_order)
    return cmd_accept(args_accept)


def _live_smoke():
    """Run the live-content e2e tests against real containers (D8).

    Returns (status, detail), status one of PASS, FAIL, BLOCKED_ENV. Docker absent is
    BLOCKED_ENV, because that is an environment fact and not a defect in the code.
    """
    import sys

    rc, _, err = G.run(["docker", "info"], timeout=60)
    if rc != 0:
        return "BLOCKED_ENV", "docker engine not reachable: " + (err or "").strip()[:160]
    rc, out, err = G.run(
        [sys.executable, "-m", "pytest", "tests/e2e", "-k", "live_content", "-q", "-p", "no:cacheprovider"],
        env={"FOSS_MCP_LIVE_E2E": "1"},
        timeout=5400,
    )
    tail = [ln for ln in (out or "").splitlines() if ln.strip()][-1:] or [""]
    return ("PASS" if rc == 0 else "FAIL"), tail[0][:200]


# 2026-12-26 (docs/gate_exit_speedup_design_2026-12-25.md, "a setting for how many cards run at
# once"): gate-exit's card-level concurrency was hardcoded at 4. Unchanged as the default; now
# env-configurable so a quieter or busier host can be given a different ceiling without editing
# this file.
GATE_EXIT_CARD_CONCURRENCY_ENV = "FOSS_MCP_GATE_EXIT_CARDS"
DEFAULT_GATE_EXIT_CARD_CONCURRENCY = 4


def _gate_exit_card_concurrency(environ: dict[str, str] | None = None) -> int:
    """How many cards gate-exit verifies at once; an unset or unparsable value is today's
    unchanged default, never zero (a concurrency of zero would verify nothing)."""
    raw = (os.environ if environ is None else environ).get(GATE_EXIT_CARD_CONCURRENCY_ENV, "")
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_GATE_EXIT_CARD_CONCURRENCY
    return max(value, 1)


def _card_touches_e2e(card: dict) -> bool:
    """Whether any of this card's own check commands matches ``PAR.SERIAL_ONLY_HINTS``. Those
    checks start containers under fixed compose project names and ports: two such checks running
    at once collide, whether they are two copies of the same check (already handled inside one
    check) or, as found during the 2026-12-25 trial design review, two DIFFERENT cards that both
    happen to touch tests/e2e and gate-exit scheduled concurrently."""
    return any(hint in chk["command"] for chk in card["checks"] for hint in PAR.SERIAL_ONLY_HINTS)


def _prior_check_duration(cid: str, gate: str) -> float:
    """The summed duration of this card's own first clean run, from its last stored receipt (0.0
    if never verified). Used only to order gate-exit's dispatch queue, longest first, so one huge
    check is not left running alone after every shorter one has already finished - never to skip,
    shorten or otherwise change what any check does."""
    r = V.load_receipt(gate, cid)
    if not r or not r.get("runs"):
        return 0.0
    return sum(c.get("duration_s") or 0.0 for c in r["runs"][0]["checks"])


def _resumable_result(cid: str, gate: str, head: str) -> dict | None:
    """A gate-exit resume-cache hit for ``cid``: its own stored receipt, reused only when it is
    for this EXACT head commit, was itself accepted, and carries the same fingerprint (python
    version, platform, lock hash) ``gatectl verify`` already records in every receipt - never a
    receipt from a different commit or a different machine/toolchain state. A cached receipt is
    real prior work (its two clean runs and its falsifier already ran for real when it was
    written); this reuses that proof, it does not skip proving anything."""
    r = V.load_receipt(gate, cid)
    if not r or not r.get("accepted") or r.get("head_rev") != head:
        return None
    fp = G.fingerprint()
    rfp = r.get("fingerprint") or {}
    if (rfp.get("python"), rfp.get("platform"), rfp.get("lock_sha256")) != (
        fp["python"],
        fp["platform"],
        fp["lock_sha256"],
    ):
        return None
    return r


def cmd_gate_exit(args) -> int:
    """Re-verify EVERY card in the gate from scratch, ignoring stored receipts.

    Receipts are a cache, and this is where the cache is invalidated. The whole
    trust model otherwise rests on the supervisor - the same class of pressured
    executor that fabricates elsewhere - having actually run what it says it
    ran. There are only a handful of gates, so the cost is small and the
    property it buys is the one the design claims to have.

    It also catches cross-card damage that per-card verification cannot: a later
    card breaking an earlier card's checks looks green card-by-card and red
    here. That happened for real in G0.

    ``--resume`` (2026-12-26, docs/gate_exit_speedup_design_2026-12-25.md) is the one declared
    exception to "ignoring stored receipts": an interrupted run can skip a card whose own receipt
    already proves it, for real, at this exact commit and fingerprint (see
    ``_resumable_result``) - default off, so a plain ``gatectl gate-exit`` still means what its
    own docstring says.

    ``--card`` (repeatable) restricts the run to the named cards, for checking a fix quickly. A
    subset run never writes a gate-exit report or a manifest and never prints a MET/NOT_MET
    verdict - only a run over every live card in the gate may conclude that.
    """
    cards = {k: v for k, v in G.all_cards().items() if v["gate"] == args.gate}
    if not cards:
        G.die(f"no cards in gate {args.gate}")

    card_subset = sorted(set(args.card)) if getattr(args, "card", None) else None
    if card_subset:
        unknown = [cid for cid in card_subset if cid not in cards]
        if unknown:
            G.die(f"--card named card(s) not in gate {args.gate}: {unknown}")

    questions = V.read_jsonl(G.QUESTIONS_JSONL)
    open_q = [
        q["id"] for q in questions if q.get("status") == "OPEN" and args.gate in q.get("consumed_by", [])
    ]

    rc, head, _ = G.git("rev-parse", "HEAD")
    results, failures, blocked = {}, [], []
    # D8: an OPEN owner item consumed by this gate is a hard block. Before this, gate-exit
    # never read ops/owner_items.yaml, so OWNER-05 and OWNER-06 could not stop it.
    owner_open = [
        o["id"]
        for o in V.load_owner_items()
        if o.get("status") == "OPEN" and args.gate in (o.get("consumed_by") or [])
    ]
    # D6: a superseded card is complete once its accepted successor exists. Its plan
    # file may still be present, so it is skipped here rather than re-verified.
    superseded = {row["id"] for row in V.rebuild_state()["cards"] if row["status"] == "SUPERSEDED"}
    # D9 (2026-10-28): each card's do_verify runs in its own throwaway worktree (make_worktree uses
    # tempfile.mkdtemp, so paths never collide) and writes only to its own evidence/build/<gate>/<cid>/
    # directory, so cards are independent and safe to verify concurrently - nothing here changes WHAT
    # is checked, only that waiting on one card's subprocesses no longer blocks starting the next.
    # Concurrency is env-configurable (_gate_exit_card_concurrency), default unchanged at 4. Found
    # necessary live: a fully serial re-verification of G3's 201 cards ran past 14 hours (most of it
    # idle wall-clock waiting on one subprocess at a time), which is not "a handful of gates, so the
    # cost is small" any more at this scale.
    todo: list[tuple[str, str, str]] = []
    for cid in sorted(card_subset or cards):
        if cid in superseded:
            continue
        base = _dispatch_rev_for(cid)
        if not base:
            failures.append(f"{cid}: never dispatched")
            continue
        issue = _last_rev_touching(f"plans/{cid}.yaml") or head
        todo.append((cid, base, issue))

    # Longest-running cards first (2026-12-25 design): submission order otherwise can leave one
    # huge check running alone at the end while every other worker slot sits idle, inflating the
    # pool's total wall clock well past its busiest single card.
    todo.sort(key=lambda item: -_prior_check_duration(item[0], args.gate))

    # --resume (default off): a card whose own receipt already proves it at this EXACT commit and
    # fingerprint is reused instead of re-run. Never changes WHAT is checked - a reused receipt's
    # two clean runs and falsifier already ran for real when it was written.
    resumed: list[str] = []
    if getattr(args, "resume", False):
        remaining = []
        for cid, base, issue in todo:
            cached = _resumable_result(cid, args.gate, head)
            if cached is not None:
                results[cid] = cached
                resumed.append(cid)
            else:
                remaining.append((cid, base, issue))
        todo = remaining
        resumed.sort()

    V.ensure_shared_venv()  # pre-warm once; avoids every worker racing to create it on first use
    print_lock = threading.Lock()
    e2e_lock = threading.Lock()
    concurrency = _gate_exit_card_concurrency()

    def verify_one(cid: str, base: str, issue: str):
        with print_lock:
            print(f"re-verifying {cid} at HEAD ...", flush=True)
        # persist="on_fail": a card that still passes keeps its stored receipt byte for byte, so a
        # gate exit does not rewrite hundreds of files; a failing card writes its failing receipt,
        # which reopens it in the derived state. The exit report records every card either way.
        # falsifier_fallback=True: docs/DELIVERY_2026-12-31.md's operator-approved rule - a
        # falsifier that cannot apply at this commit is forgiven only if an earlier accepted
        # receipt already proved it; the clean runs still run for real either way.
        # Extends the single-check tests/e2e exclusivity rule across DIFFERENT concurrently
        # running cards (2026-12-25 design): two e2e-touching cards never start their containers
        # at the same time, whichever two cards they are.
        lock = e2e_lock if _card_touches_e2e(cards[cid]) else contextlib.nullcontext()
        with lock:
            return cid, V.do_verify(
                cid,
                base,
                head,
                issue,
                evaluate_scope=False,
                persist="on_fail",
                falsifier_fallback=True,
                concurrent_cards=concurrency,
            )

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futures = [pool.submit(verify_one, cid, base, issue) for cid, base, issue in todo]
        for future in as_completed(futures):
            cid, r = future.result()
            results[cid] = r
            if r.get("blocked_env"):
                blocked.append(f"{cid}: {r['reason']}")
            elif not r["accepted"]:
                failures.append(f"{cid}: {r['reason']}")
    blocked.sort()
    failures.sort()

    if card_subset:
        # A --card subset is for checking a fix quickly (design doc, item 4): never writes a
        # gate-exit report or manifest, never rebuilds project/state.yaml for a verdict, never
        # prints a MET/NOT_MET gate verdict - only a run over every live card in the gate may
        # conclude that. Skips the repo-wide CI-equivalent and the live-content smoke test too:
        # both are GATE properties, not properties of the named cards.
        print()
        print(f"=== GATE {args.gate} SUBSET ({len(card_subset)} card(s) named) - not a gate verdict ===")
        for cid in sorted(results):
            r = results[cid]
            mark = "BLOCKED_ENV" if r.get("blocked_env") else ("PASS" if r["accepted"] else "FAIL")
            tag = " (resumed from cache)" if cid in resumed else ""
            print(f"  [{mark}] {cid}{tag}")
        for f in failures:
            print(f"  ! {f}")
        for b in blocked:
            print(f"  ~ BLOCKED_ENV: {b}")
        return G.EXIT_OK if not failures and not blocked else G.EXIT_FAIL

    # Repo-wide CI is a GATE property, not a card property. Card checks are
    # scoped to what each card touched, so lint, format and typecheck drifted
    # across the whole tree while every single card stayed green. Recorded as a
    # gap at G0 and then not closed until it bit again at G1 - so it lives here
    # now rather than in anyone's memory.
    # Refresh the derived cursor BEFORE running CI. gate-exit rewrites every
    # receipt in the gate, and ci_check.sh runs `gatectl validate`, which asserts
    # the committed cursor equals a fresh rebuild - so without this the gate fails
    # on a mismatch gate-exit caused itself, mid-flight.
    G.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    G.STATE_FILE.write_text(G.dump_yaml(V.rebuild_state()), encoding="utf-8")

    gate_level: list[str] = []
    print("running the repo-wide CI-equivalent ...", flush=True)
    bash = G.bash_exe()
    ci_summary: list[str] = []
    ci_detail = ""
    if bash is None:
        rc_ci = 127
        blocked.append("no usable bash for scripts/ci_check.sh (only the Windows WSL launcher was found)")
    else:
        # 3600s (1h) was measured false: docs/DECISION_LOG.md's 2026-11-30 entry timed the real
        # suite at 70-90 minutes end to end, so a gate-exit run would fail on wall clock alone,
        # never having run the actual checks. 9000s (2h30m) covers that with real margin.
        rc_ci, ci_out, ci_err = G.run([bash, "scripts/ci_check.sh"], timeout=9000)
        ci_summary = [ln for ln in (ci_out or "").splitlines() if ": success" in ln or ": failure" in ln]
        if rc_ci != 0:
            # The old text was `"..." + "; ".join(summary) or stderr`, which never reached stderr.
            ci_detail = ((ci_err or "") or (ci_out or ""))[-300:].strip()
            gate_level.append(
                "repo-wide CI failed: " + ("; ".join(ci_summary) or ci_detail or f"exit {rc_ci}")
            )

    # D8 live-content smoke (AGENTS.md, Integration and liveness). A real container must
    # answer a real query. Without Docker the result is BLOCKED_ENV, never a silent pass.
    # REQ-G3-004: the final standalone image must be in the state machine - pushed, gate-tested on every
    # pilot, and built from this history - or G3 cannot exit.
    gate_level.extend(R.gate_exit_problems(args.gate))

    live_status, live_detail = _live_smoke()
    if live_status == "FAIL":
        gate_level.append(f"live-content smoke test failed: {live_detail}")
    elif live_status == "BLOCKED_ENV":
        blocked.append(f"live-content smoke needs Docker: {live_detail}")

    # docs/DELIVERY_2026-12-31.md's falsifier rule: named here, not folded into pass/fail, so a
    # MET gate still shows exactly which cards it trusted on a prior proof rather than today's.
    falsifier_fallback_cards = sorted(
        cid
        for cid, r in results.items()
        if (r.get("negative_control") or {}).get("accepted_via_prior_receipt")
    )

    report = V.build_exit_report(
        args.gate,
        head,
        results,
        gate_level + [f for f in failures if f.endswith("never dispatched")],
        {"exit_code": rc_ci, "steps": [s.strip() for s in ci_summary], "detail": ci_detail},
        {"status": live_status, "detail": live_detail},
        open_q,
        owner_open,
        blocked,
        falsifier_fallback_cards=falsifier_fallback_cards,
    )

    print()
    print(f"=== GATE {args.gate} EXIT ===")
    for ln in ci_summary:
        print(f"  CI {ln.strip()}")
    for cid in sorted(results):
        r = results[cid]
        mark = "BLOCKED_ENV" if r.get("blocked_env") else ("PASS" if r["accepted"] else "FAIL")
        tag = " (falsifier fallback: prior receipt trusted)" if cid in falsifier_fallback_cards else ""
        tag += " (resumed from cache)" if cid in resumed else ""
        print(f"  [{mark}] {cid}{tag}")
    print(f"  [live-content smoke] {live_status}")
    for f in failures + gate_level:
        print(f"  ! {f}")
    for b in blocked:
        print(f"  ~ BLOCKED_ENV: {b}")
    if open_q:
        print(f"  ! unresolved open questions consumed by {args.gate}: {open_q}")
    if owner_open:
        print(f"  ! OPEN owner items consumed by {args.gate}: {owner_open}")

    # The report is written on EVERY run (2026-10-05), so a failed exit is evidence that the
    # derived state reads, not a verdict that scrolled past. The state is rebuilt right after.
    outdir = G.EVIDENCE / "build" / args.gate
    outdir.mkdir(parents=True, exist_ok=True)
    V.exit_report_path(args.gate).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if report["verdict"] != "MET":
        G.STATE_FILE.write_text(G.dump_yaml(V.rebuild_state()), encoding="utf-8")
        if report["verdict"] == "NOT_MET":
            print(
                f"GATE {args.gate} NOT MET - {len(V.gate_exit_blockers(report))} blocker(s) in {V.exit_report_path(args.gate).relative_to(G.REPO)}"
            )
        else:
            print(f"GATE {args.gate} BLOCKED_ENV - no code failure; the environment must be fixed")
        return G.EXIT_FAIL

    manifest = {
        "schema_version": 1,
        "gate": args.gate,
        "gate_status": "ACCEPTED",
        "generated_by": "gatectl",
        "recorded_at": G.now_utc(),
        "control_revision": head,
        "method": "every card re-verified from scratch at this revision; stored receipts ignored",
        "fingerprint": G.fingerprint(),
        "repo_wide_ci": {"exit_code": rc_ci, "steps": ci_summary},
        "cards": {
            cid: {
                "accepted": r["accepted"],
                "head_rev": r["head_rev"],
                "tests": r["runs"][0]["checks"][0].get("tests"),
                "falsifier_made_checks_fail": r["negative_control"]["patch_applied_failed"],
                "falsifier_accepted_via_prior_receipt": r["negative_control"].get(
                    "accepted_via_prior_receipt", False
                ),
                "receipt": f"evidence/build/{args.gate}/{cid}/receipt.json",
            }
            for cid, r in sorted(results.items())
        },
        "falsifier_fallback_cards": falsifier_fallback_cards,
    }
    (outdir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    G.STATE_FILE.write_text(G.dump_yaml(V.rebuild_state()), encoding="utf-8")
    print(f"GATE {args.gate} MET - evidence/build/{args.gate}/manifest.json")
    return G.EXIT_OK


# --------------------------------------------------------------------------
# state / next / scope / verify / accept
# --------------------------------------------------------------------------
def cmd_state(args) -> int:
    s = V.rebuild_state()
    if args.write:
        G.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        G.STATE_FILE.write_text(G.dump_yaml(s), encoding="utf-8")
        print(f"wrote {G.STATE_FILE.relative_to(G.REPO)}")
    else:
        print(G.dump_yaml(s))
    return G.EXIT_OK


def cmd_next(args) -> int:
    s = V.rebuild_state()
    n = V.next_card(s)
    if not n:
        print("NONE")
        return G.EXIT_FAIL
    print(n)
    return G.EXIT_OK


def cmd_scope(args) -> int:
    card, _ = G.load_card_at_rev(args.card, args.issue_rev or args.head)
    ok, changed, violations = G.check_scope(card, args.base, args.head)
    for p in changed:
        print(f"  changed: {p}")
    for v in violations:
        print(f"FAIL {v}")
    print("SCOPE OK" if ok else f"SCOPE VIOLATION ({len(violations)})")
    return G.EXIT_OK if ok else G.EXIT_FAIL


def cmd_verify(args) -> int:
    r = V.do_verify(args.card, args.base, args.head, args.issue_rev)
    print(f"card={r['card']} accepted={r['accepted']}")
    print(f"reason: {r['reason']}")
    for run_ in r["runs"]:
        codes = [c["exit_code"] for c in run_["checks"]]
        print(f"  clean run {run_['run']}: exit codes {codes}")
    nc = r["negative_control"]
    print(
        f"  negative control: applied={nc['applied']} checks_failed_as_required={nc['patch_applied_failed']}"
    )
    print(f"  receipt: evidence/build/{r['gate']}/{r['card']}/receipt.json")
    return G.EXIT_OK if r["accepted"] else G.EXIT_FAIL


def cmd_accept(args) -> int:
    """Pure table lookup. No judgement, no prose, no discretion."""
    # Ask what `next` WOULD have said before this card was verified: once a
    # receipt exists the card reads as ACCEPTED and next has moved on, so
    # comparing against the current queue would always refuse.
    expected = V.next_card(V.rebuild_state(as_if_unstarted=args.card))
    r = V.load_receipt(_gate_of(args.card), args.card)
    # Includes args.card itself harmlessly: by the time accept runs, verify has already written
    # an accepted receipt for it, so rebuild_state() already reads its status as ACCEPTED and
    # _commit_provenance_problems skips it - this only ever fires for a DIFFERENT card already
    # sitting unverified on main (the TC-574/TC-575 shape: catches it one card later, at the
    # next card's own accept, instead of six cards and a stalled dispatcher later).
    unverified_on_main = _commit_provenance_problems(V.rebuild_state(), G.all_cards())
    conditions = {
        "receipt exists": r is not None,
        "receipt.accepted": bool(r and r.get("accepted")),
        "scope ok": bool(r and r["scope"]["ok"]),
        "negative control failed as required": bool(r and r["negative_control"]["patch_applied_failed"]),
        "card was the deterministic next card": expected == args.card or args.force_order,
        "no other card sits unaccepted on main": not unverified_on_main,
    }
    for k, v in conditions.items():
        print(f"  [{'x' if v else ' '}] {k}")
    if not all(conditions.values()):
        print("ACCEPT REFUSED")
        return G.EXIT_FAIL
    G.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    G.STATE_FILE.write_text(G.dump_yaml(V.rebuild_state()), encoding="utf-8")
    print(f"ACCEPTED {args.card}")
    return G.EXIT_OK


def _gate_of(card_id: str) -> str:
    cards = G.all_cards()
    if card_id not in cards:
        G.die(f"unknown card {card_id}")
    return cards[card_id]["gate"]


# --------------------------------------------------------------------------
# channel append (gatectl fills ts and commit itself)
# --------------------------------------------------------------------------
def cmd_status_append(args) -> int:
    rc, head, _ = G.git("rev-parse", "HEAD")
    commit = head
    if args.phase == "committed":
        # A worker's commit lives on its own branch. Run from the main checkout, HEAD is the
        # supervisor's, and a committed line that names it would put the supervisor's commit in
        # the card's scope (TC-196). So the commit for this phase is the card's branch tip.
        rc_b, tip, _ = G.git("rev-parse", "--verify", f"worker/{args.card}^{{commit}}")
        if rc_b == 0 and tip:
            commit = tip
    line = {
        "ts": G.now_utc(),
        "card": args.card,
        "phase": args.phase,
        "verdict": args.verdict,
        "summary": args.summary,
        "commit": commit,
        "attempt": args.attempt,
    }
    errs = G.schema_errors(G.load_schema(SCHEMA_FOR["status"]), line)
    if errs:
        for e in errs:
            print(f"FAIL {e}")
        return G.EXIT_FAIL
    G.STATUS_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with G.STATUS_JSONL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    print("appended")
    return G.EXIT_OK


def cmd_instruct(args) -> int:
    rc, head, _ = G.git("rev-parse", "HEAD")
    card_sha = "NONE"
    if args.target != "ALL":
        p = G.card_path(args.target)
        card_sha = G.sha256_file(p) if p.exists() else "NONE"
    line = {
        "ts": G.now_utc(),
        "target_card": args.target,
        **({"successor": args.successor} if getattr(args, "successor", None) else {}),
        "kind": args.kind,
        "instruction": args.instruction,
        "card_sha256": card_sha,
        "issue_rev": head if head else "NONE",
        "attempt": args.attempt,
    }
    errs = G.schema_errors(G.load_schema(SCHEMA_FOR["instruction"]), line)
    if errs:
        for e in errs:
            print(f"FAIL {e}")
        return G.EXIT_FAIL
    G.INSTRUCTIONS_JSONL.parent.mkdir(parents=True, exist_ok=True)
    with G.INSTRUCTIONS_JSONL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line) + "\n")
    # A dispatch changes derived state (the card becomes IN_PROGRESS), so refresh
    # the cursor here. Otherwise the very next `validate` fails on a mismatch the
    # dispatch itself caused - which blocked a push once already.
    G.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    G.STATE_FILE.write_text(G.dump_yaml(V.rebuild_state()), encoding="utf-8")
    print(f"dispatched {args.target} (card_sha256={card_sha[:12]}, issue_rev={line['issue_rev'][:12]})")
    return G.EXIT_OK


# --------------------------------------------------------------------------
# tick / doctor / resume-brief
# --------------------------------------------------------------------------
def cmd_tick(args) -> int:
    """The supervisor's ENTIRE per-iteration input. Bounded on purpose.

    The dominant cost in this system is not the workers; it is a supervisor
    re-reading context every few minutes. So this prints a fixed-size brief and
    the supervisor is instructed to read nothing else.
    """
    s = V.rebuild_state()
    G.HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
    G.HEARTBEAT.write_text(
        json.dumps(
            {
                "ts": G.now_utc(),
                "gate": s["current_gate"]["id"],
                "status": s["current_gate"]["status"],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    counts: dict[str, int] = {}
    for r in s["cards"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    if not s["cards"]:
        print("STATE: no taskcards exist yet - bootstrap is incomplete")
        print("ACTION: author the G0 cards, then re-run tick")
        return G.EXIT_OK

    print(
        f"GATE {s['current_gate']['id']} ({s['current_gate']['status']})  "
        f"accepted_gates={s['accepted_gates'] or 'none'}"
    )
    print("CARDS " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if s["open_questions"]["open"]:
        print(f"OPEN QUESTIONS {s['open_questions']['ids']} (these block gate exit, not work)")
    for r in s["cards"]:
        if r["status"] in ("IN_PROGRESS", "FAILED_INTERNAL", "BLOCKED_EXTERNAL", "BLOCKED_ENV"):
            print(
                f"  {r['id']}: {r['status']} attempt={r['attempt']}"
                + (f" blocker={r['blocker']['summary'][:80]}" if r["blocker"] else "")
            )
    ge = s.get("gate_exit")
    if ge:
        print(
            f"GATE EXIT {ge['verdict']}  checked {ge['checked_head'][:7]} at {ge['recorded_at']}  ({ge['report']})"
        )
        for line in ge["blockers"][:40]:
            print(f"  blocker: {line}")
        if len(ge["blockers"]) > 40:
            print(f"  ... and {len(ge['blockers']) - 40} more in the report")
    nxt = V.next_card(s)
    gate_open = s["current_gate"]["status"] in ("EXIT_PENDING", "EXIT_FAILED")
    if (
        not gate_open
        and all(r["status"] in ("ACCEPTED", "SUPERSEDED") for r in s["cards"])
        and not s["open_questions"]["open"]
    ):
        print("ALL_GATES_COMPLETE")
        return G.EXIT_OK
    if nxt:
        print(f"ACTION: dispatch {nxt}")
    elif gate_open:
        print(
            f"ACTION: run `gatectl gate-exit {s['current_gate']['id']}`"
            if s["current_gate"]["status"] == "EXIT_PENDING"
            else "ACTION: clear the gate-exit blockers above, then re-run `gatectl gate-exit "
            f"{s['current_gate']['id']}`"
        )
    elif ge and ge["blockers"]:
        print(
            "ACTION: clear the gate-exit blockers above (rework a failing card with `gatectl dispatch-next "
            "--card X --kind rework`, or supersede it with an accepted successor), then re-run gate-exit"
        )
    else:
        print("ACTION: no READY card - resolve a blocker above")
    return G.EXIT_OK


def cmd_doctor(args) -> int:
    """Detect what path checks structurally cannot: drift outside the repo."""
    flags = []

    hp = G.git("config", "--get", "core.hooksPath")[1]
    if hp != ".githooks":
        flags.append(f"core.hooksPath is {hp!r}, expected '.githooks' - versioned hooks are inert without it")

    if not (G.REPO / ".gitattributes").exists():
        flags.append(".gitattributes missing - core.autocrlf=true means disk bytes != blob bytes")

    rc, out, _ = G.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "if (Get-Process OneDrive -ErrorAction SilentlyContinue) {'RUNNING'} else {'STOPPED'}",
        ]
    )
    if "RUNNING" in out and "OneDrive" in str(G.REPO):
        flags.append(
            "OneDrive is RUNNING against this repo path - sync will rewrite mtimes and "
            "contend for .git/index.lock; exclude .git/.venv or move the repo"
        )

    # The E2E suite genuinely requires a container, and it refuses to skip when
    # it cannot get one - correctly, since a skip is not evidence. But that
    # surfaces as an opaque named-pipe connect error buried in a pytest
    # traceback. Name the precondition instead.
    rc_d, _, _ = G.run(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=30)
    if rc_d != 0:
        flags.append(
            "the Docker engine is not reachable - tests/e2e cannot run, so the repo-wide CI "
            "equivalent will fail and any push will be blocked. This is a precondition, not a "
            "code defect: start Docker Desktop."
        )

    if not G.LOCKFILE.exists():
        flags.append("requirements.lock missing - verification environment is unpinned")

    hb = G.HEARTBEAT
    if hb.exists():
        import datetime as _dt

        ts = json.loads(hb.read_text(encoding="utf-8")).get("ts", "")
        try:
            age = _dt.datetime.now(_dt.UTC) - _dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=_dt.UTC
            )
            # A finished queue is not a wedged one. Flagging 'may be wedged'
            # when every card is ACCEPTED is a false alarm, and a monitor that
            # cries wolf when the work is simply done is one an operator learns
            # to ignore - which is worse than not having it at all.
            _s = V.rebuild_state()
            _done = bool(_s["cards"]) and all(c["status"] in ("ACCEPTED", "SUPERSEDED") for c in _s["cards"])
            if age.total_seconds() > 900 and not _done:
                flags.append(
                    f"heartbeat is {int(age.total_seconds() / 60)} min old (> 15) and work "
                    f"remains - the loop may be wedged"
                )
            elif age.total_seconds() > 900:
                print(
                    f"note: heartbeat {int(age.total_seconds() / 60)} min old, but every card "
                    f"is ACCEPTED - the loop stopped because it finished, not because it wedged"
                )
        except ValueError:
            flags.append(f"heartbeat timestamp unparseable: {ts!r}")

    for f in flags:
        print(f"FLAG {f}")
    if not flags:
        print("OK  no flags")
    return G.EXIT_FAIL if flags else G.EXIT_OK


def cmd_resume_brief(args) -> int:
    """Everything a COLD supervisor needs, small enough to paste."""
    s = V.rebuild_state()
    print("# foss-mcp supervised loop - resume brief")
    print(f"repo: {G.REPO}")
    print(f"gate: {s['current_gate']['id']} ({s['current_gate']['status']})")
    print(f"accepted gates: {s['accepted_gates'] or 'none'}")
    print("\n## cards")
    for r in s["cards"]:
        extra = f" blocker: {r['blocker']['summary']}" if r["blocker"] else ""
        print(f"  {r['id']} {r['status']} attempt={r['attempt']}{extra}")
    if s["open_questions"]["open"]:
        print(f"\n## open questions (block gate exit only): {s['open_questions']['ids']}")
    print(f"\n## next action\n  dispatch {V.next_card(s) or '(none READY)'}")
    print("\n## how to continue\n  python ops/gatectl.py tick   # then do exactly what it prints")
    return G.EXIT_OK


def build_parser():
    p = argparse.ArgumentParser(prog="gatectl", description="deterministic core of the foss-mcp loop")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("validate", help="schema + DAG + coverage + state-rebuild assertions")

    sp = sub.add_parser("state", help="derive project/state.yaml from primary evidence")
    sp.add_argument("--write", action="store_true")

    sub.add_parser("next", help="print exactly one card id to dispatch")
    sub.add_parser("tick", help="the supervisor's bounded per-iteration brief")
    sp = sub.add_parser("worker-tick", help="the worker loop's decision point: WORK / WAIT / DONE")
    sp.add_argument("card", nargs="?", help="this worker's own card; omit for the legacy single-worker mode")

    cg = sub.add_parser("commit-guard", help="refuse to sweep a worker's work into a supervisor commit")
    cg.add_argument(
        "--worker",
        metavar="CARD",
        help="a worker commits its own card: every staged path must be in that card's write_paths",
    )

    sp = sub.add_parser("holdout-check", help="run a card's holdout against the working tree")
    sp.add_argument("card")

    sp = sub.add_parser("question-append", help="open a provisional decision; blocks gate exit only")
    sp.add_argument("--card", required=True)
    sp.add_argument("--question", required=True)
    sp.add_argument("--decision", required=True)
    sp.add_argument("--rationale", required=True)
    sp.add_argument("--consumed-by", required=True)

    sp = sub.add_parser("dispatch-next", help="supervisor: dispatch the deterministic next card")
    sp.add_argument("--card")
    sp.add_argument("--kind", default="dispatch")
    sp.add_argument("--instruction")
    sp.add_argument("--attempt", type=int, default=1)
    sp.set_defaults(preflight=True)
    sp = sub.add_parser(
        "preflight",
        help="check cards for authoring defects before dispatch (min_tests, check paths, negative control)",
    )
    sp.add_argument(
        "cards", nargs="*", help="card ids; default: every card that is not accepted or superseded"
    )
    sub.add_parser("doctor", help="out-of-repo drift and liveness flags")
    sub.add_parser("resume-brief", help="cold-start brief")

    sp = sub.add_parser("scope", help="assert a diff stays inside a card's write_paths")
    sp.add_argument("card")
    sp.add_argument("--base", required=True)
    sp.add_argument("--head", default="HEAD")
    sp.add_argument("--issue-rev")

    sp = sub.add_parser("verify", help="run a card's checks and the falsifier; write the receipt")
    sp.add_argument("card")
    sp.add_argument("--base", required=True)
    sp.add_argument("--head", default="HEAD")
    sp.add_argument("--issue-rev")

    sp = sub.add_parser("gate-exit", help="re-verify every card in a gate from scratch")
    sp.add_argument("gate")
    sp.add_argument(
        "--card",
        action="append",
        help="restrict the run to this card; repeatable. A subset run never concludes MET.",
    )
    sp.add_argument(
        "--resume",
        action="store_true",
        help="reuse a card's own receipt when it already proves it at this exact commit and fingerprint",
    )

    sp = sub.add_parser("review", help="verify then accept - the supervisor's whole per-card action")
    sp.add_argument("card")
    sp.add_argument("--base")
    sp.add_argument("--head", default="HEAD")
    sp.add_argument("--issue-rev")
    sp.add_argument("--force-order", action="store_true")

    sp = sub.add_parser("accept", help="table lookup; refuses unless every condition holds")
    sp.add_argument("card")
    sp.add_argument(
        "--force-order", action="store_true", help="bypass the deterministic-order check (canaries only)"
    )

    sp = sub.add_parser("status-append", help="worker channel; ts and commit are filled by gatectl")
    sp.add_argument("--card", required=True)
    sp.add_argument("--phase", required=True)
    sp.add_argument("--verdict", default="n/a")
    sp.add_argument("--summary", required=True)
    sp.add_argument("--attempt", type=int, default=1)

    sp = sub.add_parser("instruct", help="supervisor channel; pins card_sha256 and issue_rev")
    sp.add_argument("--target", required=True)
    sp.add_argument("--kind", required=True)
    sp.add_argument("--instruction", required=True)
    sp.add_argument("--attempt", type=int, default=1)
    sp.add_argument(
        "--successor", help="kind supersede only: the accepted card that carries this card's work"
    )

    sp = sub.add_parser(
        "integrate", help="D7: atomically replay an accepted card onto main with its evidence"
    )
    sp.add_argument("card")
    sp.add_argument(
        "--dry-run", action="store_true", help="check every precondition and print the plan; write nothing"
    )

    sp = sub.add_parser(
        "secret-scan",
        help="refuse credential-shaped values in added lines (staged diff, a push range, or the tracked tree)",
    )
    grp = sp.add_mutually_exclusive_group(required=True)
    grp.add_argument("--staged", action="store_true", help="the staged diff (pre-commit)")
    grp.add_argument(
        "--pushed", metavar="SHA", help="every commit reachable from SHA and not already published (pre-push)"
    )
    grp.add_argument("--tree", action="store_true", help="every tracked file at HEAD (CI)")
    grp.add_argument("--message", metavar="FILE", help="a commit message file (commit-msg hook)")
    sp.add_argument("--base", help="with --pushed: the remote's recorded tip for the ref (pre-push protocol)")
    sp.add_argument("--remote", help="with --pushed: the remote's name")

    sp = sub.add_parser(
        "release-record",
        help="REQ-G3-004: record the final standalone image (and its gate report, and push result) in the state machine",
    )
    sp.add_argument(
        "--image",
        required=True,
        help="local image reference with an explicit tag, e.g. foss-mcp-serving:demo-ab12cd3",
    )
    sp.add_argument(
        "--gate-report",
        required=True,
        type=Path,
        help="summary.json written by scripts/release/image_workflow_gate.py",
    )
    sp.add_argument(
        "--push-result", type=Path, help="the JSON written by scripts/release/push_image.py --record"
    )
    return p


def cmd_secret_scan(args) -> int:
    try:
        if args.staged:
            found = S.scan_staged()
        elif args.pushed:
            found = S.scan_pushed(args.pushed, base=args.base, remote=args.remote)
        elif args.message:
            found = S.scan_message(
                Path(args.message).read_text(encoding="utf-8", errors="ignore"), "commit message"
            )
        else:
            found = S.scan_tree()
    except RuntimeError as exc:
        # Fail closed: a scan that could not run is not a scan that passed.
        print(f"SECRET SCAN COULD NOT RUN: {exc}")
        return G.EXIT_FAIL
    if found:
        print(S.report(found))
        return G.EXIT_FAIL
    print("OK  secret scan: no credential-shaped values in the scanned lines")
    return G.EXIT_OK


def cmd_release_record(args) -> int:
    try:
        doc, path = R.record(args.image, args.gate_report, args.push_result)
    except R.ReleaseRefused as exc:
        print(f"REFUSED: {exc}")
        return G.EXIT_FAIL
    gr = doc["gate_report"]
    reg = doc["registry"]
    print(
        f"RECORDED {doc['image']['reference']} {doc['status']}: gate {gr['verdict']} {gr['pilots_passed']}/{gr['pilots_total']}, "
        f"commit {doc['image']['source_commit'][:12]}, "
        + (f"registry digest {reg['digest'][:19]}" if reg else "not pushed yet")
        + f" -> {path.relative_to(G.REPO).as_posix()}"
    )
    print("run `gatectl state --write` and commit the evidence and project/state.yaml")
    return G.EXIT_OK


def cmd_integrate(args) -> int:
    """D7 (DECISION_LOG 2026-10-04). Refuses before writing if any precondition fails."""
    import integrate as I

    try:
        if args.dry_run:
            p = I.plan(args.card)
            print(f"PLAN {args.card}: {len(p['commits_to_replay'])} commit(s) to replay from {p['branch']}")
            for sha in p["commits_to_replay"]:
                print(f"  replay {sha[:12]}")
            print(
                f"  status line to copy: {'yes' if p['status_line_to_copy'] else 'already present or none'}"
            )
            return G.EXIT_OK
        r = I.integrate(args.card)
    except I.IntegrateRefused as exc:
        print(f"REFUSED: {exc}")
        return G.EXIT_FAIL
    print(
        f"INTEGRATED {args.card}: replayed {len(r['replayed'])} commit(s); evidence commit {r['evidence_commit']}"
    )
    return G.EXIT_OK


HANDLERS = {
    "release-record": cmd_release_record,
    "secret-scan": cmd_secret_scan,
    "validate": cmd_validate,
    "state": cmd_state,
    "next": cmd_next,
    "scope": cmd_scope,
    "verify": cmd_verify,
    "accept": cmd_accept,
    "review": cmd_review,
    "gate-exit": cmd_gate_exit,
    "status-append": cmd_status_append,
    "instruct": cmd_instruct,
    "tick": cmd_tick,
    "worker-tick": cmd_worker_tick,
    "dispatch-next": cmd_dispatch_next,
    "preflight": cmd_preflight,
    "question-append": cmd_question_append,
    "holdout-check": cmd_holdout_check,
    "commit-guard": cmd_commit_guard,
    "doctor": cmd_doctor,
    "resume-brief": cmd_resume_brief,
    "integrate": cmd_integrate,
}


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return HANDLERS[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
