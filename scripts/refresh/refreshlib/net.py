"""Anonymous HTTP and sanitised git.

Every request is anonymous: no ``Authorization`` header is ever built, no token variable is read, git runs with the
system and global configuration disabled, no configuration taken from the environment, no credential helper and a
home folder that holds no ``.netrc``, and only the ``https`` transport is allowed (tests pass ``allow_file=True``
to use local fixture repositories). Tests replace ``HttpClient`` with ``ReplayClient``, which answers from recorded
files and never opens a socket.
"""

from __future__ import annotations

import gzip
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from refreshlib.common import RefreshError

USER_AGENT = "foss-mcp-refresh"
MAX_BODY_BYTES = 32 * 1024 * 1024
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_GIT_ENV_DROPPED = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_ASKPASS",
    "SSH_ASKPASS",
    "XDG_CONFIG_HOME",
    "NETRC",
)
# A folder that is never created: git's HTTP library looks under HOME for a .netrc with a password.
NO_HOME = str(Path(tempfile.gettempdir()) / "foss-mcp-refresh-no-home")
GIT_TIMEOUT_SECONDS = 600


@dataclass
class Response:
    status: int
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == 200

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> object:
        return json.loads(self.text)

    @property
    def rate_limited(self) -> bool:
        return self.status == 429 or (self.status == 403 and self.headers.get("x-ratelimit-remaining") == "0")


class HttpClient:
    """GET and HEAD with bounded retries. ``status`` 0 means the request never got an answer."""

    def __init__(self, timeout: float = 40.0, retries: int = 2, sleep: Callable[[float], None] = time.sleep):
        self.timeout = timeout
        self.retries = retries
        self.sleep = sleep
        self.requests: list[tuple[str, str, int]] = []

    def request(self, url: str, method: str = "GET", accept: str | None = None) -> Response:
        if not url.startswith("https://"):
            raise RefreshError(f"refusing a non-https request: {url!r}")
        headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"}
        if accept:
            headers["Accept"] = accept
        response = Response(0)
        for attempt in range(self.retries + 1):
            request = urllib.request.Request(url, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as answer:
                    body = answer.read(MAX_BODY_BYTES + 1)
                    found = {k.lower(): v for k, v in answer.headers.items()}
                    if found.get("content-encoding") == "gzip" or body[:2] == b"\x1f\x8b":
                        body = gzip.decompress(body)
                    response = Response(answer.status, body[:MAX_BODY_BYTES], found)
            except urllib.error.HTTPError as error:
                response = Response(error.code, b"", {k.lower(): v for k, v in error.headers.items()})
            except (urllib.error.URLError, http.client.HTTPException, zlib.error, TimeoutError, OSError):
                response = Response(0)
            if response.status not in _RETRY_STATUSES and response.status != 0:
                break
            if attempt < self.retries:
                self.sleep(2.0 * (attempt + 1))
        self.requests.append((method, url, response.status))
        return response

    def get(self, url: str, accept: str | None = None) -> Response:
        return self.request(url, "GET", accept)

    def head(self, url: str) -> Response:
        return self.request(url, "HEAD")


class ReplayClient(HttpClient):
    """Answers from recorded files: ``<directory>/index.json`` maps ``"GET <url>"`` to ``{"status", "file"?,
    "headers"?}``. A URL that was not recorded is listed in ``misses`` and answered with status 0."""

    def __init__(self, directory: Path):
        super().__init__(retries=0)
        self.directory = Path(directory)
        self.index = json.loads((self.directory / "index.json").read_text(encoding="utf-8"))
        self.misses: list[str] = []

    def request(self, url: str, method: str = "GET", accept: str | None = None) -> Response:
        entry = self.index.get(f"{method} {url}")
        if entry is None:
            self.misses.append(f"{method} {url}")
            response = Response(0)
        else:
            body = (self.directory / entry["file"]).read_bytes() if entry.get("file") else b""
            response = Response(int(entry["status"]), body, dict(entry.get("headers") or {}))
        self.requests.append((method, url, response.status))
        return response


def github_url(full_name: str) -> str:
    return f"https://github.com/{full_name}.git"


class Git:
    """git with a clean environment. ``url_for`` maps ``owner/name`` to the clone URL."""

    def __init__(self, url_for: Callable[[str], str] = github_url, allow_file: bool = False):
        self.url_for = url_for
        self.allow_file = allow_file
        self.executable = shutil.which("git") or "git"

    def environment(self) -> dict[str, str]:
        # Every GIT_CONFIG* variable goes: one of them can add an authorization header to each request.
        env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() not in _GIT_ENV_DROPPED and not k.upper().startswith("GIT_CONFIG")
        }
        env.update(
            HOME=NO_HOME,
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_TERMINAL_PROMPT="0",
            GCM_INTERACTIVE="never",
            GIT_LFS_SKIP_SMUDGE="1",
        )
        return env

    def command(self, args: Sequence[str]) -> list[str]:
        cmd = [self.executable, "-c", "credential.helper=", "-c", "core.longpaths=true"]
        cmd += ["-c", "core.quotepath=false", "-c", "core.autocrlf=false", "-c", "protocol.allow=never"]
        cmd += ["-c", "protocol.https.allow=always"]
        if self.allow_file:
            cmd += ["-c", "protocol.file.allow=always"]
        if sys.platform == "win32":
            cmd += ["-c", "http.sslBackend=schannel"]
        return [*cmd, *args]

    def run(
        self,
        args: Sequence[str],
        cwd: Path | None = None,
        check: bool = True,
        timeout: int = GIT_TIMEOUT_SECONDS,
    ) -> subprocess.CompletedProcess[bytes]:
        try:
            proc = subprocess.run(
                self.command(args), cwd=cwd, env=self.environment(), capture_output=True, timeout=timeout
            )
        except subprocess.TimeoutExpired as error:
            raise RefreshError(f"git {args[0]} did not finish within {timeout}s") from error
        if check and proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
            raise RefreshError(f"git {' '.join(args[:3])} failed: {detail[0]}")
        return proc

    def text(self, args: Sequence[str], cwd: Path | None = None, check: bool = True) -> str:
        return self.run(args, cwd, check).stdout.decode("utf-8", "replace").strip()

    def ls_remote(self, full_name: str) -> dict[str, object]:
        """``{"head", "default_branch", "tags": {name: commit}}`` of the remote, without an API request."""
        out = self.text(["ls-remote", "--symref", self.url_for(full_name), "HEAD", "refs/tags/*"])
        head, branch, tags, peeled = None, None, {}, {}
        for line in out.splitlines():
            if line.startswith("ref:"):
                branch = line.split()[1].removeprefix("refs/heads/")
                continue
            sha, _, ref = line.partition("\t")
            if ref == "HEAD":
                head = sha
            elif ref.startswith("refs/tags/"):
                name = ref.removeprefix("refs/tags/")
                if name.endswith("^{}"):
                    peeled[name[:-3]] = sha
                else:
                    tags[name] = sha
        tags.update(peeled)
        return {"head": head, "default_branch": branch, "tags": tags}

    def snapshot_tree(self, full_name: str, destination: Path) -> str:
        """A blobless depth-1 clone without checkout: the file list is local, file contents are fetched only
        when read. Returns the commit."""
        destination = Path(destination)
        if destination.exists():
            remove_tree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        self.run(
            [
                "clone",
                "--quiet",
                "--depth",
                "1",
                "--filter=blob:none",
                "--no-checkout",
                self.url_for(full_name),
                str(destination),
            ]
        )
        return self.text(["rev-parse", "HEAD"], destination)

    def history(self, full_name: str, destination: Path) -> Path:
        """A cached bare blobless clone with every branch and tag, refreshed on each call."""
        destination = Path(destination)
        url = self.url_for(full_name)
        if not (destination / "HEAD").is_file():
            destination.parent.mkdir(parents=True, exist_ok=True)
            self.run(["clone", "--quiet", "--bare", "--filter=blob:none", url, str(destination)])
        else:
            self.run(
                [
                    "fetch",
                    "--quiet",
                    "--prune",
                    "--force",
                    "--filter=blob:none",
                    url,
                    "+refs/heads/*:refs/heads/*",
                    "+refs/tags/*:refs/tags/*",
                ],
                destination,
            )
        return destination

    def files(self, repo_dir: Path, rev: str = "HEAD") -> list[str]:
        out = self.run(["ls-tree", "-r", "-z", "--name-only", rev], repo_dir).stdout
        return [p.decode("utf-8", "replace") for p in out.split(b"\0") if p]

    def blob(self, repo_dir: Path, path: str, rev: str = "HEAD", limit: int = 512 * 1024) -> bytes | None:
        """The first *limit* bytes of one file at *rev*, or None when it cannot be read."""
        proc = self.run(["cat-file", "blob", f"{rev}:{path}"], repo_dir, check=False)
        return proc.stdout[:limit] if proc.returncode == 0 else None


def remove_tree(path: Path) -> None:
    """``rm -rf`` that also removes git's read-only pack files on Windows."""

    def writable(function: Callable[[str], object], target: str, _error: object) -> None:
        os.chmod(target, 0o700)
        function(target)

    shutil.rmtree(path, onexc=writable)
