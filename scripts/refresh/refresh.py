#!/usr/bin/env python3
"""Automated product discovery, refresh and inclusion for foss-mcp: "prepare, you approve".

Usage (from the repository root; run scripts/toolchain/activate.ps1 in the same shell for prepare/auto):

    python scripts/refresh/refresh.py discover                      list upstream organisations, classify, report changes
    python scripts/refresh/refresh.py check-updates [--only KEY]    upstream changes of the served libraries
    python scripts/refresh/refresh.py detect --baseline FILE        both, compared with a committed baseline (CI)
    python scripts/refresh/refresh.py baseline --out FILE           write the baseline from the last two runs
    python scripts/refresh/refresh.py prepare KEY                   onboard or re-pin one library into a proposal
    python scripts/refresh/refresh.py retest PROPOSAL [--rebuild]   after manual edits: new revision
    python scripts/refresh/refresh.py auto [--max 1]                detect, then prepare the first candidates
    python scripts/refresh/refresh.py proposals                     list proposals
    python scripts/refresh/refresh.py verify-approval PROPOSAL --approval FILE
    python scripts/refresh/refresh.py publish PROPOSAL --approval FILE [--target REPO]

Nothing here pushes, publishes an image, opens an issue or changes the checkout it is run from. Work, state and
proposals live in the refresh home (--home, else FOSS_MCP_REFRESH_HOME, else %LOCALAPPDATA%/foss-mcp-refresh).
GitHub is read anonymously; no command reads or sends a credential except that prepare passes the embedding
gateway variables, by name, to the one container step that writes vectors and runs no upstream code.

THE APPROVAL (operator only - no command of this tool creates it):
  1. once: create a passphrase-protected key, for example
       ssh-keygen -t ed25519 -f %USERPROFILE%\\.ssh\\foss_mcp_approver
     and have its public key committed to config/discovery/allowed_signers as
       <your approver name> namespaces="foss-mcp-refresh" ssh-ed25519 AAAA...
  2. per proposal: read the proposal's SUMMARY.md, then write a text file with exactly these five lines
       proposal: <id>
       content-sha256: <hash printed by `proposals`; the proposal's content.json records it>
       decision: approve
       approver: <your approver name>
       date: YYYY-MM-DD
  3. sign it (you are asked for the passphrase):
       ssh-keygen -Y sign -f %USERPROFILE%\\.ssh\\foss_mcp_approver -n foss-mcp-refresh approval.txt
  4. python scripts/refresh/refresh.py publish <id> --approval approval.txt
     The signer list is the one committed at the HEAD of the repository this script is part of; --repo and
     --target do not change it.

SCHEDULING the local preparation (a step for the operator; this tool registers nothing):
  Windows Task Scheduler, "Create Task", daily, "Start a program": powershell.exe with arguments
    -NoProfile -Command "cd <checkout>; . .\\scripts\\toolchain\\activate.ps1; python scripts\\refresh\\refresh.py auto"
  with "Run only when user is logged on" (Docker Desktop and the gateway variables belong to that session).

Exit codes: 0 done; 1 a step failed; 2 a detection run was incomplete; 3 refused; 10 a --fail-on change was found.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from refreshlib import approval, bundle, discover, prepare, updates  # noqa: E402
from refreshlib.common import (  # noqa: E402
    REPO_ROOT,
    RefreshError,
    check_home,
    default_home,
    now_iso,
    read_json,
    write_json,
    write_text,
)
from refreshlib.net import Git, HttpClient  # noqa: E402

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INCOMPLETE = 2
EXIT_REFUSED = 3
EXIT_CHANGES = 10
SIGNAL_KINDS = ("new_security_signal", "new_data_loss_signal")
FAIL_KINDS = discover.CHANGE_KINDS + SIGNAL_KINDS
DEFAULT_FAIL_ON = "new_organisation,new_launchable,served_missing,new_security_signal,incomplete"


def run_discover(
    args: argparse.Namespace,
    home: Path,
    previous: dict | None = None,
    compared_with: str = "the previous run",
) -> tuple[dict, list[dict[str, str]]]:
    state = home / "state"
    last = read_json(state / "discovery.json")
    snapshot = discover.run(args.repo, HttpClient(), Git(), state / "scratch", last)
    base = previous if previous is not None else last
    found = discover.changes(base, snapshot)
    if base is None:
        compared_with = "nothing (first run)"
    if last is not None:
        write_json(state / "discovery.previous.json", last)
    write_json(state / "discovery.json", snapshot)
    write_json(state / "discovery.changes.json", found)
    write_text(state / "discovery.md", discover.report(snapshot, found, compared_with))
    return snapshot, found


def run_updates(args: argparse.Namespace, home: Path, only: Sequence[str] = ()) -> tuple[dict, list]:
    state = home / "state"
    last = read_json(state / "updates.json")
    report = updates.run(args.repo, HttpClient(), Git(), state / "git", only or None)
    found = updates.new_signals(updates.signal_ids(last), report) if last else []
    if not only:
        write_json(state / "updates.json", report)
        write_text(state / "updates.md", updates.markdown(report))
    else:
        write_json(state / "updates.partial.json", report)
        write_text(state / "updates.partial.md", updates.markdown(report))
    return report, found


def cmd_discover(args: argparse.Namespace, home: Path) -> int:
    snapshot, found = run_discover(args, home)
    totals = ", ".join(f"{k} {v}" for k, v in discover.counts(snapshot).items() if v)
    print(
        f"{len(snapshot['organisations'])} organisations, {len(snapshot['repositories'])} repositories: {totals}"
    )
    for change in found:
        print(f"{change['kind']}: {change['subject']} - {change['detail']}")
    print(f"report: {home / 'state' / 'discovery.md'}")
    return EXIT_OK if snapshot["complete"] else EXIT_INCOMPLETE


def cmd_check_updates(args: argparse.Namespace, home: Path) -> int:
    report, found = run_updates(args, home, args.only)
    for item in report["libraries"]:
        print(
            f"{item['pilot']:18} {item['priority']:12} commits {item['commits_ahead']} "
            f"tags {len(item['newer_tags'])} errors {len(item['errors'])}"
        )
    for change in found:
        print(f"{change['kind']}: {change['subject']} - {change['detail']}")
    name = "updates.partial.md" if args.only else "updates.md"
    print(f"report: {home / 'state' / name}")
    return EXIT_OK if report["complete"] else EXIT_INCOMPLETE


def cmd_detect(args: argparse.Namespace, home: Path) -> int:
    fail_on = {k.strip() for k in args.fail_on.split(",") if k.strip()}
    unknown = fail_on - set(FAIL_KINDS)
    if unknown:
        raise RefreshError(
            f"unknown change kind(s): {', '.join(sorted(unknown))}; known: {', '.join(FAIL_KINDS)}"
        )
    baseline = read_json(args.baseline)
    if baseline is None:
        raise RefreshError(f"no baseline at {args.baseline}; write one with `refresh.py baseline`")
    compared_with = f"the committed baseline of {baseline.get('generated_at')}"
    snapshot, found = run_discover(args, home, previous=baseline, compared_with=compared_with)
    report, _ = run_updates(args, home)
    found = found + updates.new_signals(baseline.get("update_signals") or [], report)
    if not report["complete"]:
        found.append(
            {"kind": "incomplete", "subject": "check-updates", "detail": "some libraries could not be read"}
        )
    failing = [c for c in found if c["kind"] in fail_on]
    header = [
        f"# Scheduled detection {now_iso()}",
        "",
        f"{len(found)} changes since {compared_with}; {len(failing)} need attention "
        f"({', '.join(sorted(fail_on))}).",
        "",
    ]
    header += [f"- {c['kind']}: {c['subject']} - {c['detail']}" for c in failing]
    header += [
        "",
        "Nothing was changed, pushed or published. To prepare a proposal, on the build host run "
        "`python scripts/refresh/refresh.py auto`.",
        "",
    ]
    summary = (
        "\n".join(header)
        + "\n"
        + discover.report(snapshot, [c for c in found if c["kind"] not in SIGNAL_KINDS], compared_with)
    )
    summary += "\n" + updates.markdown(report)
    write_text(home / "state" / "detect.md", summary)
    write_json(home / "state" / "detect.changes.json", found)
    if args.summary:
        with Path(args.summary).open("a", encoding="utf-8") as stream:
            stream.write(summary[:900_000])
    print("\n".join(header))
    print(f"report: {home / 'state' / 'detect.md'}")
    if failing:
        return EXIT_INCOMPLETE if {c["kind"] for c in failing} == {"incomplete"} else EXIT_CHANGES
    return EXIT_OK


def cmd_baseline(args: argparse.Namespace, home: Path) -> int:
    state = home / "state"
    snapshot, report = read_json(state / "discovery.json"), read_json(state / "updates.json")
    if snapshot is None or report is None:
        raise RefreshError("run discover and check-updates first")
    incomplete = [
        name for name, run in (("discover", snapshot), ("check-updates", report)) if not run["complete"]
    ]
    if incomplete and not args.allow_incomplete:
        raise RefreshError(
            f"the last {' and '.join(incomplete)} run was incomplete; run it again (or --allow-incomplete)"
        )
    projected = discover.project(snapshot)
    baseline = {
        "schema": 1,
        "generated_at": snapshot["generated_at"],
        **projected,
        "update_signals": updates.signal_ids(report),
    }
    write_json(args.out, baseline)
    print(
        f"baseline written to {args.out}: {len(projected['repositories'])} repositories, "
        f"{len(baseline['update_signals'])} acknowledged signals"
    )
    return EXIT_OK


def cmd_prepare(args: argparse.Namespace, home: Path) -> int:
    options = prepare.Options(
        library=args.library,
        home=home,
        source_repo=args.repo,
        base=args.base,
        repository=args.repository,
        commit=args.commit,
        image=args.image,
        run_tests=not args.no_tests,
        discovery=read_json(home / "state" / "discovery.json"),
    )
    result = prepare.run(options)
    print(prepare.describe(result))
    return EXIT_OK if result["publishable"] else EXIT_FAILED


def cmd_retest(args: argparse.Namespace, home: Path) -> int:
    result = prepare.retest(home, args.proposal, args.repo, rebuild=args.rebuild, run_tests=not args.no_tests)
    print(prepare.describe(result))
    return EXIT_OK if result["publishable"] else EXIT_FAILED


def cmd_auto(args: argparse.Namespace, home: Path) -> int:
    snapshot, _ = run_discover(args, home)
    report, _ = run_updates(args, home)
    candidates = prepare.candidates(snapshot, report, bundle.list_proposals(home))
    print(
        f"{len(candidates)} candidate(s): "
        + ", ".join(f"{c['library']} ({c['why']})" for c in candidates[:12])
    )
    if args.list_only or not candidates:
        return EXIT_OK
    status = EXIT_OK
    for candidate in candidates[: args.max]:
        options = prepare.Options(
            library=candidate["library"],
            home=home,
            source_repo=args.repo,
            base=args.base,
            repository=candidate["repository"],
            commit=candidate["commit"],
            image=args.image,
            discovery=snapshot,
        )
        result = prepare.run(options)
        print(prepare.describe(result))
        status = status if result["publishable"] else EXIT_FAILED
    print("Stopped before publishing: each proposal waits for the operator's signed approval.")
    return status


def cmd_proposals(args: argparse.Namespace, home: Path) -> int:
    found = bundle.list_proposals(home)
    for item in found:
        print(
            f"{item['id']}  {item['library']}  {'publishable' if item['publishable'] else 'NOT publishable'}  "
            f"content-sha256 {item['content_sha256']}"
        )
    if not found:
        print(f"no proposals under {home / 'proposals'}")
    return EXIT_OK


def cmd_verify_approval(args: argparse.Namespace, home: Path) -> int:
    # The signer list is always the one committed in this tool's own repository, whatever --repo names.
    directory = bundle.proposal_dir(home, args.proposal)
    verdict = approval.verify(directory, args.approval, args.target or args.repo, gate=REPO_ROOT)
    print(
        f"approved: {verdict['proposal']} by {verdict['approver']} on {verdict['date']} "
        f"(content-sha256 {verdict['content_sha256']})"
    )
    return EXIT_OK


def cmd_publish(args: argparse.Namespace, home: Path) -> int:
    target = args.target or args.repo
    handoff = approval.publish(home, args.proposal, args.approval, target, gate=REPO_ROOT)
    print(f"approved proposal released to {handoff}; nothing was pushed. Follow {handoff / 'HANDOFF.md'}.")
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--repo", type=Path, default=REPO_ROOT, help="the foss-mcp checkout (read only)")
    parser.add_argument("--home", type=Path, default=None, help="work, state and proposals directory")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("discover", help="classify every upstream repository").set_defaults(run=cmd_discover)
    sub = commands.add_parser("check-updates", help="upstream changes of the served libraries")
    sub.add_argument("--only", action="append", default=[], metavar="FAMILY_PLATFORM")
    sub.set_defaults(run=cmd_check_updates)
    sub = commands.add_parser("detect", help="discover and check-updates against a baseline (read only)")
    sub.add_argument("--baseline", type=Path, required=True)
    sub.add_argument("--summary", type=Path, help="append the report here (GITHUB_STEP_SUMMARY)")
    sub.add_argument(
        "--fail-on", default=DEFAULT_FAIL_ON, help="change kinds that make the exit code non-zero"
    )
    sub.set_defaults(run=cmd_detect)
    sub = commands.add_parser("baseline", help="write the baseline from the last runs")
    sub.add_argument("--out", type=Path, required=True)
    sub.add_argument("--allow-incomplete", action="store_true")
    sub.set_defaults(run=cmd_baseline)

    def preparation(sub: argparse.ArgumentParser) -> None:
        sub.add_argument("--base", default="HEAD", help="revision of --repo to prepare on (default HEAD)")
        sub.add_argument(
            "--image", default=None, help="ingestion image (default: config/discovery/onboarding.yaml)"
        )

    sub = commands.add_parser("prepare", help="onboard or re-pin one library into a proposal")
    sub.add_argument("library", help="family_platform, for example font_python")
    sub.add_argument("--repository", help="owner/name for a library that is not served yet")
    sub.add_argument("--commit", help="upstream commit (default: the current head)")
    sub.add_argument(
        "--no-tests", action="store_true", help="skip the checks (the proposal is not publishable)"
    )
    preparation(sub)
    sub.set_defaults(run=cmd_prepare)
    sub = commands.add_parser("retest", help="re-test a proposal's worktree and write a new revision")
    sub.add_argument("proposal")
    sub.add_argument("--rebuild", action="store_true", help="run the containers again before measuring")
    sub.add_argument(
        "--no-tests", action="store_true", help="skip the checks (the revision is not publishable)"
    )
    sub.set_defaults(run=cmd_retest)
    sub = commands.add_parser("auto", help="detect, then prepare the first candidates, then stop")
    sub.add_argument("--max", type=int, default=1, help="proposals to prepare in this run")
    sub.add_argument("--list-only", action="store_true", help="only list the candidates")
    preparation(sub)
    sub.set_defaults(run=cmd_auto)
    commands.add_parser("proposals", help="list proposals").set_defaults(run=cmd_proposals)
    for name, function, text in (
        ("verify-approval", cmd_verify_approval, "check an approval record against a proposal"),
        ("publish", cmd_publish, "release an approved proposal for integration (never pushes)"),
    ):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("proposal")
        sub.add_argument("--approval", type=Path, required=True, help="the operator's signed approval record")
        sub.add_argument("--target", type=Path, help="repository to release against (default --repo)")
        sub.set_defaults(run=function)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        home = check_home(args.home or default_home(), args.repo)
        return args.run(args, home)
    except approval.ApprovalRefused as refusal:
        print(f"refresh: REFUSED: {refusal}", file=sys.stderr)
        return EXIT_REFUSED
    except RefreshError as error:
        print(f"refresh: {error}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
