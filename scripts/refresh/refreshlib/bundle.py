"""The proposal bundle: what one preparation produced, bound together by one content hash.

``proposals/<id>/`` holds ``proposal.json``, ``changes.patch`` (against the base commit, binary safe),
``files.json``, ``SUMMARY.md``, ``reports/`` and ``logs/``. ``content.json`` records the SHA-256 of every other
file and the SHA-256 of that listing: the number an operator approval names. Any change to any file changes it.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from refreshlib.common import RefreshError, dump_json, read_json, sha256_file, write_json, write_text
from refreshlib.net import Git

CONTENT_FILE = "content.json"
PATCH_FILE = "changes.patch"
ID_RE = re.compile(r"^[a-z0-9]+_[a-z0-9]+-[0-9a-f]{8,12}-\d{8}T\d{6}Z(?:-r\d{1,3})?$")


def proposal_dir(home: Path, proposal: str) -> Path:
    if not ID_RE.fullmatch(proposal):
        raise RefreshError(f"not a proposal id: {proposal!r}")
    path = Path(home) / "proposals" / proposal
    if not path.is_dir():
        raise RefreshError(f"no proposal {proposal} under {Path(home) / 'proposals'}")
    return path


def file_hashes(directory: Path) -> dict[str, str]:
    directory = Path(directory)
    hashes = {}
    for path in sorted(directory.rglob("*")):
        relative = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise RefreshError(f"{directory.name}: a proposal holds no links ({relative})")
        if path.is_file() and relative != CONTENT_FILE:
            hashes[relative] = sha256_file(path)
    return hashes


def content_hash(hashes: Mapping[str, str]) -> str:
    listing = "".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items()))
    return hashlib.sha256(listing.encode("utf-8")).hexdigest()


def seal(directory: Path) -> str:
    hashes = file_hashes(directory)
    digest = content_hash(hashes)
    write_json(Path(directory) / CONTENT_FILE, {"content_sha256": digest, "files": hashes})
    return digest


def verify_seal(directory: Path) -> str:
    """The content hash recomputed from the files; refuses when it differs from the sealed record."""
    record = read_json(Path(directory) / CONTENT_FILE)
    if not isinstance(record, dict):
        raise RefreshError(f"{Path(directory).name}: the proposal was never sealed (no {CONTENT_FILE})")
    hashes = file_hashes(directory)
    digest = content_hash(hashes)
    if digest != record.get("content_sha256") or hashes != record.get("files"):
        changed = sorted(set(hashes.items()) ^ set((record.get("files") or {}).items()))
        names = sorted({name for name, _ in changed})
        raise RefreshError(
            f"{Path(directory).name}: the proposal changed after it was sealed: "
            f"{', '.join(names[:5]) or 'the recorded hash'}"
        )
    return digest


def write_diff(git: Git, worktree: Path, base: str, directory: Path) -> list[dict[str, str]]:
    """``changes.patch`` and ``files.json`` for what the worktree's index holds on top of *base*. The caller
    stages the work before running any check, so files a check leaves behind never enter the patch."""
    patch = git.run(["diff", "--cached", "--binary", "--full-index", "--no-renames", base], worktree).stdout
    (Path(directory) / PATCH_FILE).write_bytes(patch)
    names = git.run(["diff", "--cached", "--name-status", "--no-renames", "-z", base], worktree).stdout
    parts = [p.decode("utf-8", "replace") for p in names.split(b"\0") if p]
    files = [{"status": status, "path": path} for status, path in zip(parts[::2], parts[1::2], strict=True)]
    write_text(Path(directory) / "files.json", dump_json(files))
    return files


def summary(record: Mapping[str, Any], files: list[dict[str, str]]) -> str:
    verdict = (
        "publishable (waits for the operator's signed approval)"
        if record["publishable"]
        else "NOT publishable"
    )
    lines = [
        f"# Proposal {record['id']}",
        "",
        f"{record['kind']} of {record['library']} ({record['repository']} at {record['commit']}), "
        f"on base {record['base_commit'][:12]}.",
        f"Status: {verdict}.",
        "",
    ]
    lines += [f"- blocked by: {reason}" for reason in record["blockers"]]
    lines += ["", "## Steps", "", "| step | result | seconds | detail |", "|---|---|---|---|"]
    lines += [
        f"| {s['name']} | {s['status']} | {s['seconds']} | {s['detail'].replace('|', '/')} |"
        for s in record["steps"]
    ]
    if record.get("size"):
        size = record["size"]
        lines += [
            "",
            "## Size",
            "",
            f"infra/demo-manifests: {size['before']:,} -> {size['after']:,} bytes "
            f"(delta {size['after'] - size['before']:+,}; ceiling {size['ceiling']:,}).",
        ]
    for title, key in (
        ("Verified examples", "verification"),
        ("Generation diff", "generation_diff"),
        ("Answer diff", "answer_diff"),
        ("Checks", "tests"),
    ):
        if record.get(key):
            lines += ["", f"## {title}", "", "```json", dump_json(record[key]).rstrip(), "```"]
    lines += ["", "## Still needs a person", ""] + (
        [f"- {m}" for m in record["manual"]] or ["- nothing recorded"]
    )
    lines += ["", f"## Changed files ({len(files)})", ""] + [f"- {f['status']} {f['path']}" for f in files]
    return "\n".join(lines) + "\n"


def write_proposal(
    home: Path,
    record: Mapping[str, Any],
    git: Git,
    worktree: Path | None,
    attachments: Mapping[str, Path],
    stage: bool = True,
) -> tuple[Path, str]:
    """Write and seal ``proposals/<id>``; *attachments* maps a path inside the bundle to a file to copy."""
    directory = Path(home) / "proposals" / str(record["id"])
    if directory.exists():
        raise RefreshError(f"proposal {record['id']} already exists")
    directory.mkdir(parents=True)
    files: list[dict[str, str]] = []
    if worktree is not None and (Path(worktree) / ".git").exists():
        if stage:
            git.run(["add", "--all"], Path(worktree))
        files = write_diff(git, Path(worktree), str(record["base_commit"]), directory)
    for name, source in sorted(attachments.items()):
        if Path(source).is_file():
            target = directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    write_json(directory / "proposal.json", record)
    write_text(directory / "SUMMARY.md", summary(record, files))
    return directory, seal(directory)


def list_proposals(home: Path) -> list[dict[str, Any]]:
    found = []
    for directory in sorted((Path(home) / "proposals").glob("*")):
        try:
            record = json.loads((directory / "proposal.json").read_text(encoding="utf-8"))
            digest = verify_seal(directory)
        except (OSError, ValueError, RefreshError):
            continue
        found.append(
            {
                "id": record["id"],
                "library": record["library"],
                "commit": record["commit"],
                "publishable": record["publishable"],
                "content_sha256": digest,
            }
        )
    return found
