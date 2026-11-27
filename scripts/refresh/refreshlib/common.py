"""Paths, committed configuration, JSON files and redaction shared by the refresh tool."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

# scripts/refresh/refreshlib/common.py -> the repository this tool is part of.
REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG_DIR_NAME = "config/discovery"
VALUES_PATH = "infra/helm/foss-mcp/values.yaml"
PRODUCTS_DIR = "config/products"
DEMO_MANIFESTS = "infra/demo-manifests"
HOME_ENV = "FOSS_MCP_REFRESH_HOME"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Names taken from upstream data before they are used in a URL, a path or a command.
SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
SAFE_PACKAGE_RE = re.compile(r"^@?[A-Za-z0-9._-]{1,100}(?:[/:][A-Za-z0-9._-]{1,150}){0,6}$")
COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
# A repository path that may be written into a shell command as it is: no space, quote or shell character, and
# never read as an option.
SAFE_PATH_RE = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9._+-]*(?:/[A-Za-z0-9._+-]+)*$")
_TRAILER_RE = re.compile(r"^\s*[A-Za-z-]+(?:-by|-By):.*$", re.MULTILINE)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class RefreshError(Exception):
    """An expected failure; the message says what a person has to do."""


def now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(text: str, limit: int = 200) -> str:
    """Upstream text made safe to store and print: no personal details (e-mail addresses, name trailers),
    no control characters, one line, bounded."""
    text = _TRAILER_RE.sub("", text or "")
    text = EMAIL_RE.sub("<email>", text)
    text = " ".join(_CONTROL_RE.sub(" ", text).split())
    return text if len(text) <= limit else text[: limit - 3] + "..."


def safe_name(value: str, what: str = "name") -> str:
    if not isinstance(value, str) or not SAFE_NAME_RE.fullmatch(value) or value in {".", ".."}:
        raise RefreshError(f"unsafe upstream {what}: {value!r}")
    return value


def split_repository(full_name: str) -> tuple[str, str]:
    owner, _, name = str(full_name).partition("/")
    return safe_name(owner, "organisation"), safe_name(name, "repository name")


def load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise RefreshError(f"{path}: expected a mapping")
    return data


def load_config(repo: Path, name: str) -> dict[str, Any]:
    """One of the committed files under config/discovery/ of *repo*."""
    path = Path(repo) / CONFIG_DIR_NAME / f"{name}.yaml"
    if not path.is_file():
        raise RefreshError(f"missing committed configuration {path}")
    return load_yaml(path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def dump_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def write_text(path: Path, text: str) -> Path:
    """Atomic write with LF newlines, so a crash never leaves half a state file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(text)
    os.replace(temp, path)
    return path


def write_json(path: Path, data: Any) -> Path:
    return write_text(path, dump_json(data))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def default_home(environ: Mapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    if environ.get(HOME_ENV):
        return Path(environ[HOME_ENV])
    base = environ.get("LOCALAPPDATA") or environ.get("XDG_STATE_HOME") or tempfile.gettempdir()
    return Path(base) / "foss-mcp-refresh"


def check_home(home: Path, repo: Path = REPO_ROOT) -> Path:
    """The working home, refused inside the repository (it would dirty the checkout) or under OneDrive (file
    locks break git and the ingestion)."""
    resolved = Path(home).resolve()
    repo = Path(repo).resolve()
    if resolved == repo or repo in resolved.parents:
        raise RefreshError(
            f"the refresh home {resolved} is inside the repository; choose a directory outside it"
        )
    if any("onedrive" in part.lower() for part in resolved.parts):
        raise RefreshError(f"the refresh home {resolved} is under OneDrive; choose a local directory")
    return resolved


# -- the served libraries ------------------------------------------------------------------------------------


def chart_pilots(repo: Path) -> list[dict[str, Any]]:
    data = load_yaml(Path(repo) / VALUES_PATH)
    pilots = (data.get("ingestion") or {}).get("pilots")
    if not isinstance(pilots, list) or not pilots:
        raise RefreshError(f"{repo}/{VALUES_PATH} declares no ingestion.pilots")
    return [dict(p) for p in pilots]


def pilot_key(pilot: Mapping[str, Any]) -> str:
    return f"{pilot['family']}_{pilot['platform']}"


def served_index(repo: Path) -> dict[str, dict[str, Any]]:
    """casefolded ``owner/name`` -> the served library: key, repository, indexed commit (None when only a
    product manifest names it)."""
    index: dict[str, dict[str, Any]] = {}
    for pilot in chart_pilots(repo):
        library = pilot.get("library") or {}
        repository = library.get("repository")
        if repository:
            index[str(repository).casefold()] = {
                "key": pilot_key(pilot),
                "repository": repository,
                "commit": library.get("commit"),
            }
    for path in sorted((Path(repo) / PRODUCTS_DIR).glob("*/*.yaml")):
        manifest = load_yaml(path)
        repository = str(manifest.get("repository") or "")
        if repository and repository.casefold() not in index:
            index[repository.casefold()] = {
                "key": f"{manifest.get('family')}_{manifest.get('platform')}",
                "repository": repository,
                "commit": None,
            }
    return index
