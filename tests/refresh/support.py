"""Shared helpers of the refresh tests: local upstream repositories and a tiny target repository."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

from refreshlib.net import Git

REPO_ROOT = Path(__file__).resolve().parents[2]
REFRESH_DIR = REPO_ROOT / "scripts" / "refresh"
REPLAY = Path(__file__).resolve().parent / "fixtures" / "replay"

MIT = "MIT License\n\nPermission is hereby granted, free of charge, to any person obtaining a copy.\n"
README = "# Fixture library\n\n" + "A real-looking description of the library.\n" * 30


def git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
    )
    return env


def git(repo: Path, *args: str, date: str | None = None) -> str:
    env = git_env()
    if date:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    proc = subprocess.run(
        ["git", "-c", "core.autocrlf=false", "-C", str(repo), *args],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout.strip()


def make_repo(path: Path, files: Mapping[str, str], message: str = "initial", date: str | None = None) -> str:
    """A git repository holding *files*; returns the commit."""
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        git(path, "init", "--quiet", "--initial-branch=main")
        git(path, "config", "uploadpack.allowFilter", "true")
        git(path, "config", "uploadpack.allowAnySHA1InWant", "true")
    return commit(path, files, message, date)


def commit(path: Path, files: Mapping[str, str], message: str, date: str | None = None) -> str:
    for name, text in files.items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    git(path, "add", "--all")
    git(path, "commit", "--quiet", "--allow-empty", "-m", message, date=date)
    return git(path, "rev-parse", "HEAD")


def local_git(root: Path) -> Git:
    """A ``Git`` whose upstream ``owner/name`` is the local repository ``root/owner/name``."""
    return Git(url_for=lambda full_name: (root / full_name).as_uri(), allow_file=True)


def copy_config(destination: Path) -> None:
    shutil.copytree(REPO_ROOT / "config" / "discovery", destination / "config" / "discovery")


def chart(pilots: list[tuple[str, str, str, str]]) -> str:
    """A minimal values.yaml naming ``(family, platform, repository, commit)`` pilots."""
    lines = ["ingestion:", "  pilots:"]
    for family, platform, repository, pin in pilots:
        lines += [
            f"    - family: {family}",
            f"      platform: {platform}",
            "      sourceKind: self_extracted",
            "      maxTypes: 300",
            "      library:",
            f"        repository: {repository}",
            f'        commit: "{pin}"',
        ]
    return "\n".join(lines) + "\n"
