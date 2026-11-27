"""The operator approval gate: nothing is released for publishing without the operator's signature on the exact
bytes of one proposal.

An approval is a five-line text record plus an OpenSSH signature of it (``ssh-keygen -Y sign -n
foss-mcp-refresh``). It is accepted only when

* the proposal's files still hash to the sealed content hash, and the record names that hash and that proposal;
* the proposal itself is publishable;
* the signature verifies against ``config/discovery/allowed_signers`` as COMMITTED at the HEAD of the gate
  repository (the command line always uses the repository the tool itself is part of, so pointing ``--repo`` or
  ``--target`` elsewhere never brings another signer list), for the approver the record names;
* the patch touches no protected path (the gate, its configuration and tests, governance, hooks, workflows).

A release is checked and written from a private copy of the proposal and the approval, so a file swapped while the
gate runs changes nothing. This module only reads approvals. No function of this tool writes one or signs
anything.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

import yaml

from refreshlib import bundle
from refreshlib.common import CONFIG_DIR_NAME, RefreshError, read_json, write_text
from refreshlib.net import Git

NAMESPACE = "foss-mcp-refresh"
FIELDS = ("proposal", "content-sha256", "decision", "approver", "date")
_APPROVER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class ApprovalRefused(RefreshError):
    """The gate stays closed; the message says why."""


def parse_record(text: str) -> dict[str, str]:
    record: dict[str, str] = {}
    for line in text.replace("\r\n", "\n").split("\n"):
        if not line.strip():
            continue
        name, separator, value = line.partition(":")
        name, value = name.strip(), value.strip()
        if not separator or name not in FIELDS or name in record:
            raise ApprovalRefused(f"the approval record has an unexpected line: {line.strip()[:80]!r}")
        record[name] = value
    missing = [f for f in FIELDS if f not in record]
    if missing:
        raise ApprovalRefused(f"the approval record lacks: {', '.join(missing)}")
    if not _APPROVER_RE.fullmatch(record["approver"]):
        raise ApprovalRefused("the approver is not a plain name")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", record["date"]):
        raise ApprovalRefused("the date is not YYYY-MM-DD")
    return record


def read_record(path: Path) -> str:
    """The record's text (a byte order mark is allowed; the signature covers the file's bytes either way)."""
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise ApprovalRefused(
            "the approval record is not UTF-8 text (Windows PowerShell redirection writes UTF-16)"
        ) from error


def committed_file(git: Git, repo: Path, relative: str) -> str:
    """One file as committed at the HEAD of *repo*: neither an uncommitted edit nor a replace ref changes the
    gate."""
    proc = git.run(["--no-replace-objects", "show", f"HEAD:{relative}"], repo, check=False)
    if proc.returncode != 0:
        raise ApprovalRefused(f"{relative} is not committed at the HEAD of {repo}")
    return proc.stdout.decode("utf-8", "replace")


def patch_paths(patch: bytes) -> list[str]:
    paths: set[str] = set()
    for line in patch.decode("utf-8", "replace").split("\n"):
        match = re.match(r'^diff --git "?a/(.+?)"? "?b/(.+?)"?$', line)
        if match:
            paths.update(match.groups())
        elif line.startswith(("rename to ", "rename from ", "copy to ", "copy from ")):
            paths.add(line.split(" ", 2)[2].strip('"'))
    return sorted(paths)


def changed_paths(git: Git, patch: Path) -> list[str]:
    """Every path the patch changes: its ``diff --git`` headers plus git's own reading of it, so a patch built
    without those headers hides nothing."""
    with tempfile.TemporaryDirectory(prefix="foss-mcp-numstat-") as empty:
        # Its own empty repository: inside another one's subfolder, git would leave paths out of the list.
        git.run(["init", "--quiet", empty])
        proc = git.run(["apply", "--numstat", "-z", str(Path(patch).resolve())], Path(empty), check=False)
    if proc.returncode != 0:
        raise ApprovalRefused("git cannot read the patch")
    entries = proc.stdout.decode("utf-8", "replace").split("\0")
    read = [entry.split("\t", 2)[2] for entry in entries if entry.count("\t") >= 2]
    return sorted({*patch_paths(Path(patch).read_bytes()), *read})


def protected_paths(git: Git, gate: Path) -> list[str]:
    settings = yaml.safe_load(committed_file(git, gate, f"{CONFIG_DIR_NAME}/onboarding.yaml"))
    protected = settings.get("protected_paths") if isinstance(settings, dict) else None
    if not isinstance(protected, list) or not protected:
        raise ApprovalRefused("the committed onboarding.yaml names no protected path")
    return [str(p) for p in protected]


def refuse_protected(paths: Sequence[str], protected: Sequence[str]) -> None:
    hits = protected_hits(paths, protected)
    if hits:
        raise ApprovalRefused(f"the patch touches protected paths: {', '.join(hits[:5])}")


def protected_hits(paths: Sequence[str], protected: Sequence[str]) -> list[str]:
    folded = [p.casefold() for p in protected]
    return [
        p
        for p in paths
        if ".." in p.split("/")
        or p.casefold().startswith(tuple(folded))
        or p.casefold().split("/")[0] == ".git"
    ]


def verify_signature(record: Path, signers: str, approver: str, ssh_keygen: str | None = None) -> None:
    signature = Path(str(record) + ".sig")
    if not signature.is_file():
        raise ApprovalRefused(f"the approval is not signed: no {signature.name} beside the record")
    ssh_keygen = ssh_keygen or shutil.which("ssh-keygen")
    if not ssh_keygen:
        raise ApprovalRefused("ssh-keygen is not on PATH, so no signature can be checked")
    with tempfile.TemporaryDirectory(prefix="foss-mcp-approval-") as folder:
        allowed = write_text(Path(folder) / "allowed_signers", signers)
        proc = subprocess.run(
            [
                ssh_keygen,
                "-Y",
                "verify",
                "-f",
                str(allowed),
                "-I",
                approver,
                "-n",
                NAMESPACE,
                "-s",
                str(signature),
            ],
            input=Path(record).read_bytes(),
            capture_output=True,
            timeout=60,
        )
    if proc.returncode != 0:
        raise ApprovalRefused(
            f"the signature does not verify for approver {approver!r} with the committed allowed_signers"
        )


def verify(
    directory: Path, approval: Path, target: Path, git: Git | None = None, gate: Path | None = None
) -> dict[str, str]:
    """The accepted approval of one sealed proposal, or ``ApprovalRefused``. The signer list and the protected
    paths are read from the committed HEAD of *gate* (default: *target*)."""
    git = git or Git(allow_file=True)
    gate = Path(target if gate is None else gate)
    directory, approval = Path(directory), Path(approval)
    try:
        digest = bundle.verify_seal(directory)
    except RefreshError as error:
        raise ApprovalRefused(str(error)) from error
    proposal = read_json(directory / "proposal.json") or {}
    if proposal.get("id") != directory.name:
        raise ApprovalRefused("proposal.json names another proposal than its directory")
    if proposal.get("publishable") is not True:
        raise ApprovalRefused("the proposal is not publishable: " + "; ".join(proposal.get("blockers") or []))
    if not approval.is_file():
        raise ApprovalRefused(f"no approval record at {approval}; only the operator writes one")
    record = parse_record(read_record(approval))
    if record["decision"] != "approve":
        raise ApprovalRefused(f"the decision is {record['decision']!r}, not 'approve'")
    if record["proposal"] != directory.name:
        raise ApprovalRefused(f"the approval is for proposal {record['proposal']!r}")
    if record["content-sha256"] != digest:
        raise ApprovalRefused(
            "the approval names another content hash than this proposal's "
            f"({record['content-sha256'][:16]} != {digest[:16]})"
        )
    signers = committed_file(git, gate, f"{CONFIG_DIR_NAME}/allowed_signers")
    if not [line for line in signers.split("\n") if line.strip() and not line.lstrip().startswith("#")]:
        raise ApprovalRefused(
            f"no approver is configured: the committed {CONFIG_DIR_NAME}/allowed_signers names no key"
        )
    verify_signature(approval, signers, record["approver"])
    patch = directory / bundle.PATCH_FILE
    if not patch.is_file() or not patch.stat().st_size:
        raise ApprovalRefused("the proposal holds no change")
    refuse_protected(changed_paths(git, patch), protected_paths(git, gate))
    return {
        "proposal": directory.name,
        "content_sha256": digest,
        "approver": record["approver"],
        "date": record["date"],
        "base_commit": proposal["base_commit"],
        "library": proposal["library"],
    }


def publish(home: Path, proposal: str, approval: Path, target: Path, gate: Path | None = None) -> Path:
    """Release an approved proposal for integration: a checked copy of the patch with its approval and the
    exact file list, under ``<home>/published/<id>``. Nothing is committed to, or pushed from, any repository."""
    git = Git(allow_file=True)
    directory = bundle.proposal_dir(home, proposal)
    approval = Path(approval)
    if not approval.is_file():
        raise ApprovalRefused(f"no approval record at {approval}; only the operator writes one")
    destination = Path(home) / "published" / proposal
    if destination.exists():
        raise ApprovalRefused(f"{proposal} was already released to {destination}")
    with tempfile.TemporaryDirectory(prefix="foss-mcp-publish-") as folder:
        # Checked and released from these copies only: the originals are not read a second time.
        staged = Path(folder) / proposal
        shutil.copytree(directory, staged, symlinks=True)
        record = Path(folder) / "approval.txt"
        shutil.copyfile(approval, record)
        signature = Path(str(approval) + ".sig")
        if signature.is_file():
            shutil.copyfile(signature, str(record) + ".sig")
        verdict = verify(staged, record, target, git, gate)
        patch = staged / bundle.PATCH_FILE
        files = read_json(staged / "files.json") or []
        clone = Path(folder) / "repo"
        git.run(["clone", "--quiet", "--shared", "--no-checkout", str(Path(target).resolve()), str(clone)])
        git.run(["checkout", "--quiet", "--detach", verdict["base_commit"]], clone)
        git.run(["apply", "--index", str(patch.resolve())], clone)
        listing = git.run(
            ["diff", "--cached", "--name-only", "--no-renames", "-z", verdict["base_commit"]], clone
        ).stdout
        applied = sorted(p.decode("utf-8", "replace") for p in listing.split(b"\0") if p)
        # What the patch really changes decides, and the handoff's file list has to be exactly that.
        refuse_protected(applied, protected_paths(git, Path(target if gate is None else gate)))
        if applied != sorted(f["path"] for f in files):
            raise ApprovalRefused("files.json does not list exactly what the patch changes")
        head = git.text(["rev-parse", "HEAD"], Path(target))
        git.run(["reset", "--quiet", "--hard"], clone)
        git.run(["checkout", "--quiet", "--detach", head], clone)
        applies_on_head = (
            git.run(["apply", "--check", "--index", str(patch.resolve())], clone, check=False).returncode == 0
        )
        destination.mkdir(parents=True)
        for source in (
            patch,
            staged / "files.json",
            staged / "SUMMARY.md",
            staged / bundle.CONTENT_FILE,
            record,
            Path(str(record) + ".sig"),
        ):
            shutil.copyfile(source, destination / source.name)
    write_text(
        destination / "HANDOFF.md",
        "\n".join(
            [
                f"# Approved proposal {proposal}",
                "",
                f"Approved by {verdict['approver']} on {verdict['date']}, content-sha256 {verdict['content_sha256']}.",
                f"Prepared on {verdict['base_commit']}; target HEAD {head}: the patch "
                + (
                    "applies there unchanged."
                    if applies_on_head
                    else "does NOT apply there - prepare it again."
                ),
                "",
                "To publish: a taskcard whose write_paths are exactly the files below applies changes.patch on a worker",
                "branch (`git apply --index changes.patch`), goes through gatectl verify, accept and integrate, and only",
                "then the usual release scripts build and push the image. This tool pushes nothing.",
                "",
                *[f"- {f['status']} {f['path']}" for f in files],
                "",
            ]
        ),
    )
    return destination
