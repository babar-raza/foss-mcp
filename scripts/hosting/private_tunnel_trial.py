#!/usr/bin/env python3
"""A private, operator-only trial of the hardened public gateway, key-gated (G3/TC-931, REQ-G3-018).

Usage:
    python scripts/hosting/private_tunnel_trial.py --key-file PATH [--image NAME:TAG] [--dry-run]
    python scripts/hosting/private_tunnel_trial.py --key-file PATH --image NAME:TAG [--open-tunnel]

This is NOT the public launch. It is a repeatable, operator-triggered way to expose all 32 pilots of
``infra/hosting/pilots.txt`` from this PC through the existing, already-hardened Cloudflare quick-tunnel
gateway (``infra/hosting/public/render.py``, ``infra/hosting/public/compose.tunnel.yaml``), gated by a
secret key: every request must carry the right ``X-Foss-Mcp-Key`` header or the gateway answers 401 -
including ``/metrics`` and ``/readyz``, which have no route of their own and would otherwise just be 404.

SAFETY. Nothing is started unless this process is actually run (never during ``gatectl review``'s offline
checks). The tunnel - the step that PUBLISHES the stack to the internet through an anonymous cloudflared
quick tunnel - is opened only when ``--open-tunnel`` is given, and only after every local 401/404 check
has passed, matching ``scripts/release/public_url_proof.py``'s own ``--open-public-tunnel`` gate exactly.
On any failure, or if the tunnel URL cannot be read, the whole stack is torn down before this process
exits non-zero. The key's value is never printed, logged, or written anywhere but the key file and the
generated (never-committed) keyed nginx.conf this run writes outside the repository.

What runs:

1. A read-only check for any container or compose project this run would use that already exists; if one
   is actually RUNNING, this script refuses to start a new stack (never stops a container it did not
   itself start).
2. ``--key-file PATH`` (required, absolute, must resolve outside this repository): read as-is if it
   exists, else a fresh ``secrets.token_urlsafe(32)`` key is generated and written there.
3. A keyed ``nginx.conf`` (``render_nginx(pilots, required_key=...)``) and a small compose override that
   only swaps the ``gateway`` service's ``nginx.conf`` bind mount, both written outside the repository.
4. ``docker compose -p <project> -f infra/hosting/public/compose.yaml -f <override> up -d --wait``, under
   a project name distinct from ``scripts/release/public_url_proof.py``'s own ``foss-mcp-proof-`` prefix.
5. The local 401/404 proof: for every pilot's four URL-prefix forms plus the generic ``/metrics`` and
   ``/readyz`` paths, sequentially (concurrency 1): no header -> 401; wrong key -> 401; the real key ->
   not 401 (a real MCP ``initialize`` for a pilot path; 404, not 401, for ``/metrics``/``/readyz``, which
   have no route past the key check either way).
6. Only if every local check passed and ``--open-tunnel`` was given: the tunnel is started against the
   same project, its public ``https://*.trycloudflare.com`` URL is read from its container log, and the
   exact same matrix is repeated against that URL, sequentially (see ``docs/RELEASE.md``'s ``L-143``: the
   anonymous quick tunnel's own concurrency ceiling, not this project's code, is what stalls under load -
   this script never contests that finding, it just stays under it).
7. Teardown (``docker compose ... down --volumes --remove-orphans``) in every outcome; a summary is
   printed with the public URL (only if the tunnel opened), the key file's path (never its contents), an
   example client header, the proof results, and the exact teardown command.

``--dry-run`` prints the docker/compose commands this run would use and runs nothing.

Exit codes: 0 every check passed (and, with ``--open-tunnel``, the tunnel opened and its own checks
passed too); 1 a check failed; 2 refused before anything ran (bad arguments, something already running).

Standard library only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import secrets
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
PUBLIC_DIR = REPO_ROOT / "infra" / "hosting" / "public"
COMPOSE_FILE = PUBLIC_DIR / "compose.yaml"
TUNNEL_FILE = PUBLIC_DIR / "compose.tunnel.yaml"


def _load_render() -> Any:
    """infra/hosting/public/render.py, imported by file path (this script does not sit beside it)."""
    name = "_private_trial_render"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, PUBLIC_DIR / "render.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {PUBLIC_DIR / 'render.py'}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


render = _load_render()

PROJECT_PREFIX = "foss-mcp-trial-"  # distinct from public_url_proof.py's "foss-mcp-proof-"
PROJECT_LABEL = "com.docker.compose.project"
KEY_HEADER = render.KEY_HEADER  # the same header render_nginx's key gate checks
# A key a real client never sends by accident, used only to prove the gate refuses a wrong value.
WRONG_KEY_PROBE = "wrong-key-for-the-private-trial-proof"
GENERIC_PROBE_PATHS = ("/metrics", "/readyz")
# A quick tunnel's hostname is several hyphenated words; an incidental mention of the apex domain is not one.
TUNNEL_URL_RE = re.compile(r"https://[a-z0-9]+(?:-[a-z0-9]+)+\.trycloudflare\.com\b")
_HOST_PORT_RE = re.compile(r"127\.0\.0\.1:([0-9]{1,5})\s*$", re.MULTILINE)


class Refused(Exception):
    """The request cannot be run as asked. Nothing has been started; the exit code is 2."""


# ---------------------------------------------------------------------------------------------------------------
# a. read-only check for anything already running or present under a name/project this run would use
# ---------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ContainerInfo:
    name: str
    state: str
    project: str


def parse_ps_output(output: str) -> list[ContainerInfo]:
    """``docker ps -a --format "{{.Names}}\\t{{.State}}\\t{{.Label \\"com.docker.compose.project\\"}}"``."""
    found: list[ContainerInfo] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        name = parts[0].strip() if parts else ""
        if not name:
            continue
        state = parts[1].strip() if len(parts) > 1 else ""
        project = parts[2].strip() if len(parts) > 2 else ""
        found.append(ContainerInfo(name, state, project))
    return found


def watched_names(pilots: Sequence[str]) -> set[str]:
    """Every container name this run would itself create, plus the gateway and the tunnel."""
    return {"mcp-tunnel", "mcp-gateway", *(render.service_name(pilot) for pilot in pilots)}


@dataclass(frozen=True)
class ExistingReport:
    present: list[str]
    running: list[str]
    projects: list[str]

    @property
    def blocks_start(self) -> bool:
        return bool(self.running)


def find_existing(
    containers: Sequence[ContainerInfo], pilots: Sequence[str], project_prefix: str = PROJECT_PREFIX
) -> ExistingReport:
    """What of *containers* carries a name or a compose project this run would use. Read-only: callers
    must never stop or remove anything this function finds - only report it and let the caller decide."""
    watched = watched_names(pilots)
    present: set[str] = set()
    running: set[str] = set()
    projects: set[str] = set()
    for info in containers:
        matches = info.name in watched or (bool(info.project) and info.project.startswith(project_prefix))
        if not matches:
            continue
        present.add(info.name)
        if info.state == "running":
            running.add(info.name)
        if info.project:
            projects.add(info.project)
    return ExistingReport(present=sorted(present), running=sorted(running), projects=sorted(projects))


# ---------------------------------------------------------------------------------------------------------------
# b. the key file: an absolute path outside the repository, read as-is or generated
# ---------------------------------------------------------------------------------------------------------------


def ensure_outside_repo(path: Path, label: str, repo_root: Path = REPO_ROOT) -> Path:
    """*path*, resolved, if it does not sit inside *repo_root*; otherwise refused."""
    resolved = path.resolve()
    try:
        resolved.relative_to(repo_root.resolve())
    except ValueError:
        return resolved
    raise Refused(f"{label} must resolve outside this repository, got {resolved}")


def resolve_key_file(path_str: str, repo_root: Path = REPO_ROOT) -> Path:
    """``--key-file``'s value: must be an absolute path outside *repo_root*."""
    path = Path(path_str)
    if not path.is_absolute():
        raise Refused(f"--key-file must be an absolute path, got {path_str!r}")
    return ensure_outside_repo(path, "--key-file", repo_root)


def load_or_generate_key(
    path: Path, token_factory: Callable[[], str] = lambda: secrets.token_urlsafe(32)
) -> tuple[str, bool]:
    """The key text at *path*, and whether it was just generated. Read as-is if present; otherwise a fresh
    key is generated and written with no trailing newline. The key's value is returned, never printed."""
    if path.exists():
        return path.read_text(encoding="utf-8"), False
    path.parent.mkdir(parents=True, exist_ok=True)
    key = token_factory()
    path.write_text(key, encoding="utf-8")
    return key, True


# ---------------------------------------------------------------------------------------------------------------
# c, d. the keyed nginx.conf and the compose override, both written outside the repository
# ---------------------------------------------------------------------------------------------------------------


def keyed_nginx_text(pilots: Sequence[str], key: str) -> str:
    return render.render_nginx(list(pilots), required_key=key)


def write_keyed_nginx(path: Path, pilots: Sequence[str], key: str) -> Path:
    path = ensure_outside_repo(path, "the keyed nginx.conf path")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(keyed_nginx_text(pilots, key), encoding="utf-8", newline="\n")
    return path


def override_compose_text(nginx_path: Path) -> str:
    """A compose override that changes only the ``gateway`` service's ``nginx.conf`` bind mount."""
    return (
        f'services:\n  gateway:\n    volumes:\n      - "{nginx_path.as_posix()}:/etc/nginx/nginx.conf:ro"\n'
    )


def write_override_compose(path: Path, nginx_path: Path) -> Path:
    path = ensure_outside_repo(path, "the compose override path")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(override_compose_text(nginx_path), encoding="utf-8", newline="\n")
    return path


# ---------------------------------------------------------------------------------------------------------------
# the compose project and its commands
# ---------------------------------------------------------------------------------------------------------------


def project_name(run_id: str) -> str:
    return f"{PROJECT_PREFIX}{run_id}"


def compose_command(
    project: str, env_file: Path, override_file: Path, *args: str, tunnel: bool = False
) -> list[str]:
    files = ["-f", str(COMPOSE_FILE), "-f", str(override_file)]
    if tunnel:
        files += ["-f", str(TUNNEL_FILE)]
    return ["compose", "-p", project, "--env-file", str(env_file), *files, *args]


def teardown_command(project: str, env_file: Path, override_file: Path, tunnel: bool) -> list[str]:
    return compose_command(
        project, env_file, override_file, "down", "--volumes", "--remove-orphans", tunnel=tunnel
    )


@dataclass
class DockerResult:
    rc: int
    stdout: str
    stderr: str


def _text(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value if isinstance(value, str) else ""


def discover_port(port_output: str) -> int | None:
    """The loopback host port from ``docker compose ... port gateway 8080``'s output, or None."""
    match = _HOST_PORT_RE.search(port_output)
    if match is None:
        return None
    port = int(match.group(1))
    return port if 1 <= port <= 65535 else None


def extract_tunnel_url(logs_text: str) -> str | None:
    """The public ``https://*.trycloudflare.com`` URL in *logs_text*, or None."""
    match = TUNNEL_URL_RE.search(logs_text)
    return match.group(0) if match else None


# ---------------------------------------------------------------------------------------------------------------
# e, f. the 401/404 proof matrix: every pilot's four prefixes, plus the two generic unrouted paths
# ---------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ProofCase:
    pilot: str | None  # None for the generic, non-pilot-specific probe paths
    path: str
    kind: str  # "mcp" (a real pilot /mcp route) or "probe" (a generically unrouted path)


def proof_cases(pilots: Sequence[str]) -> list[ProofCase]:
    cases = [
        ProofCase(pilot, f"{prefix}/mcp", "mcp")
        for pilot in pilots
        for prefix in render.public_prefixes(pilot)
    ]
    cases += [ProofCase(None, path, "probe") for path in GENERIC_PROBE_PATHS]
    return cases


def initialize_request_body() -> bytes:
    """A real MCP ``initialize`` request, Streamable-HTTP style."""
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "foss-mcp-private-tunnel-trial", "version": "1"},
        },
    }
    return json.dumps(payload).encode("utf-8")


@dataclass
class Reply:
    status: int | None
    error: str | None = None


Send = Callable[[str, str, Mapping[str, str], bytes | None], Reply]


def http_send(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float = 10.0
) -> Reply:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - trial's own gateway
            return Reply(int(response.status))
    except urllib.error.HTTPError as exc:
        return Reply(int(exc.code))
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return Reply(None, f"{type(exc).__name__}: {exc}")


def _case_request(case: ProofCase) -> tuple[str, bytes | None, dict[str, str]]:
    if case.kind == "mcp":
        return (
            "POST",
            initialize_request_body(),
            {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
        )
    return "GET", None, {}


def run_matrix(
    send: Send,
    base_url: str,
    pilots: Sequence[str],
    key: str,
    *,
    wrong_key: str = WRONG_KEY_PROBE,
) -> list[str]:
    """The 401/404 matrix of (e)/(f): no header -> 401; wrong key -> 401; real key -> not 401 (mcp paths)
    or exactly 404 (the generic probe paths, which have no route of their own past the key check either
    way). Sequential (concurrency 1): every case is sent one request at a time, in order. Returns the
    failure reasons; empty means every case of the matrix passed."""
    reasons: list[str] = []
    for case in proof_cases(pilots):
        method, body, base_headers = _case_request(case)
        url = base_url.rstrip("/") + case.path

        without_header = send(method, url, base_headers, body)
        if without_header.status != 401:
            got = without_header.status if without_header.status is not None else without_header.error
            reasons.append(f"{case.path}: no key header -> expected 401, got {got}")

        with_wrong = send(method, url, {**base_headers, KEY_HEADER: wrong_key}, body)
        if with_wrong.status != 401:
            got = with_wrong.status if with_wrong.status is not None else with_wrong.error
            reasons.append(f"{case.path}: wrong key -> expected 401, got {got}")

        with_real = send(method, url, {**base_headers, KEY_HEADER: key}, body)
        if case.kind == "probe":
            if with_real.status != 404:
                got = with_real.status if with_real.status is not None else with_real.error
                reasons.append(f"{case.path}: real key -> expected 404 (no route of its own), got {got}")
        else:
            if with_real.status == 401:
                reasons.append(f"{case.path}: real key -> still 401")
            elif with_real.status is None:
                reasons.append(f"{case.path}: real key -> no reply ({with_real.error})")
    return reasons


# ---------------------------------------------------------------------------------------------------------------
# Dependencies the tests replace: the docker/compose subprocess, sleep, clock, the HTTP sender.
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class Deps:
    run: Callable[..., Any] = subprocess.run
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    send: Send = http_send


def run_docker(deps: Deps, args: list[str], *, timeout: float = 120.0) -> DockerResult:
    cmd = ["docker", *args]
    try:
        proc = deps.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return DockerResult(-1, "", f"docker {args[0] if args else ''} timed out after {timeout:g} s")
    except OSError as exc:
        return DockerResult(-1, "", f"could not run docker ({type(exc).__name__}); is it on PATH?")
    return DockerResult(int(proc.returncode), _text(proc.stdout), _text(proc.stderr))


def list_containers(deps: Deps) -> list[ContainerInfo] | None:
    result = run_docker(
        deps,
        [
            "ps",
            "-a",
            "--format",
            f'{{{{.Names}}}}\t{{{{.State}}}}\t{{{{.Label "{PROJECT_LABEL}"}}}}',
        ],
    )
    if result.rc != 0:
        return None
    return parse_ps_output(result.stdout)


# ---------------------------------------------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class Settings:
    key_file: Path
    image: str
    open_tunnel: bool
    out_dir: Path


class Trial:
    def __init__(self, settings: Settings, deps: Deps, pilots: list[str], project: str) -> None:
        self.settings, self.deps, self.pilots, self.project = settings, deps, pilots, project
        self.override_file = settings.out_dir / "compose.override.yaml"
        self.nginx_file = settings.out_dir / "nginx.conf"
        self.env_file = settings.out_dir / "trial.env"
        self.up_attempted = False
        self.tunnel_added = False
        self.public_url: str | None = None

    def compose(self, *args: str, tunnel: bool = False, timeout: float = 120.0) -> DockerResult:
        return run_docker(
            self.deps,
            compose_command(self.project, self.env_file, self.override_file, *args, tunnel=tunnel),
            timeout=timeout,
        )

    def teardown(self) -> DockerResult | None:
        if not self.up_attempted:
            return None
        return self.compose(
            "down", "--volumes", "--remove-orphans", "--timeout", "10", tunnel=self.tunnel_added, timeout=180
        )

    def teardown_command_text(self) -> str:
        return shlex.join(
            ["docker", *teardown_command(self.project, self.env_file, self.override_file, self.tunnel_added)]
        )

    def run(self) -> int:
        key, generated = load_or_generate_key(self.settings.key_file)
        write_keyed_nginx(self.nginx_file, self.pilots, key)
        write_override_compose(self.override_file, self.nginx_file)
        self.env_file.parent.mkdir(parents=True, exist_ok=True)
        self.env_file.write_text(
            f"{render.IMAGE_ENV}={self.settings.image}\n", encoding="utf-8", newline="\n"
        )
        print(
            f"private_tunnel_trial: project {self.project}; key file {self.settings.key_file} "
            f"({'generated' if generated else 'read'})",
            file=sys.stderr,
        )

        try:
            self.up_attempted = True
            up = self.compose("up", "-d", "--wait", "--wait-timeout", "300", timeout=420)
            if up.rc != 0:
                print(f"private_tunnel_trial: docker compose up failed: {up.stderr[:600]}", file=sys.stderr)
                return 1
            mapped = self.compose("port", "gateway", "8080")
            port = discover_port(mapped.stdout) if mapped.rc == 0 else None
            if port is None:
                print("private_tunnel_trial: the gateway published no loopback port", file=sys.stderr)
                return 1
            base = f"http://127.0.0.1:{port}"
            local_reasons = run_matrix(self.deps.send, base, self.pilots, key)
            if local_reasons:
                print("private_tunnel_trial: the local 401/404 matrix failed:", file=sys.stderr)
                for reason in local_reasons:
                    print(f"    {reason}", file=sys.stderr)
                return 1
            print("private_tunnel_trial: local 401/404 matrix: PASS", file=sys.stderr)

            if not self.settings.open_tunnel:
                print(
                    "private_tunnel_trial: --open-tunnel was not given; nothing was published. "
                    f"Teardown: {self.teardown_command_text()}"
                )
                return 0

            self.tunnel_added = True
            tunnel_up = self.compose("up", "-d", "--no-deps", "tunnel", tunnel=True, timeout=180)
            if tunnel_up.rc != 0:
                print(
                    f"private_tunnel_trial: the tunnel did not start: {tunnel_up.stderr[:600]}",
                    file=sys.stderr,
                )
                return 1
            url = self._wait_for_tunnel_url()
            if url is None:
                print(
                    "private_tunnel_trial: no public URL appeared in the tunnel's log in time",
                    file=sys.stderr,
                )
                return 1
            self.public_url = url
            public_reasons = run_matrix(self.deps.send, url, self.pilots, key)
            if public_reasons:
                print("private_tunnel_trial: the public 401/404 matrix failed:", file=sys.stderr)
                for reason in public_reasons:
                    print(f"    {reason}", file=sys.stderr)
                return 1
            print(f"private_tunnel_trial: public URL: {url}", file=sys.stderr)
            print(f"private_tunnel_trial: key file: {self.settings.key_file}", file=sys.stderr)
            print(
                f'private_tunnel_trial: example client header: "{KEY_HEADER}: <the key file contents>"',
                file=sys.stderr,
            )
            print("private_tunnel_trial: public 401/404 matrix: PASS", file=sys.stderr)
            print(f"private_tunnel_trial: teardown: {self.teardown_command_text()}")
            return 0
        finally:
            down = self.teardown()
            if down is not None and down.rc != 0:
                print(
                    f"private_tunnel_trial: teardown failed (exit {down.rc}); run yourself: "
                    f"{self.teardown_command_text()}",
                    file=sys.stderr,
                )

    def _wait_for_tunnel_url(self, timeout_s: float = 180.0, poll_s: float = 3.0) -> str | None:
        deadline = self.deps.clock() + timeout_s
        while True:
            logs = self.compose("logs", "--no-color", "tunnel", tunnel=True)
            url = extract_tunnel_url(logs.stdout + logs.stderr)
            if url is not None:
                return url
            if self.deps.clock() >= deadline:
                return None
            self.deps.sleep(poll_s)


def print_dry_run(settings: Settings, project: str, env_file: Path, override_file: Path) -> None:
    commands = [
        compose_command(project, env_file, override_file, "up", "-d", "--wait"),
        compose_command(project, env_file, override_file, "port", "gateway", "8080"),
    ]
    if settings.open_tunnel:
        print("# the next command would PUBLISH the stack to the internet")
        commands.append(
            compose_command(project, env_file, override_file, "up", "-d", "--no-deps", "tunnel", tunnel=True)
        )
    commands.append(teardown_command(project, env_file, override_file, settings.open_tunnel))
    for command in commands:
        print(shlex.join(["docker", *command]))
    print("private_tunnel_trial: dry run; nothing was run and nothing was written.", file=sys.stderr)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="A private, key-gated trial of the hardened public gateway for all 32 pilots."
    )
    parser.add_argument(
        "--key-file",
        required=True,
        help="absolute path, outside this repository, of the secret key (generated if it does not exist)",
    )
    parser.add_argument(
        "--image", help="image NAME:TAG to run behind the gateway (required unless --dry-run)"
    )
    parser.add_argument(
        "--open-tunnel",
        action="store_true",
        help="PUBLISH the stack through a cloudflared quick tunnel once the local checks pass; default false",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the docker commands and run nothing")
    parser.add_argument("--run-id", help="override the generated run id (tests only)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, deps: Deps | None = None) -> int:
    deps = deps or Deps()
    args = parse_args(argv)
    try:
        key_file = resolve_key_file(args.key_file)
        pilots = render.load_pilots()
    except (Refused, OSError, ValueError) as exc:
        print(f"private_tunnel_trial: {exc}", file=sys.stderr)
        return 2

    run_id = args.run_id or secrets.token_hex(4)
    project = project_name(run_id)
    out_dir = key_file.parent / f".{project}"

    if args.dry_run:
        settings = Settings(key_file, args.image or "<image>", args.open_tunnel, out_dir)
        print_dry_run(settings, project, out_dir / "trial.env", out_dir / "compose.override.yaml")
        return 0

    if not args.image:
        print("private_tunnel_trial: --image is required unless --dry-run", file=sys.stderr)
        return 2

    containers = list_containers(deps)
    if containers is None:
        print("private_tunnel_trial: docker could not list existing containers", file=sys.stderr)
        return 2
    existing = find_existing(containers, pilots)
    if existing.present:
        print(f"private_tunnel_trial: already present: {existing.present}", file=sys.stderr)
    if existing.blocks_start:
        print(
            f"private_tunnel_trial: refusing to start: already RUNNING: {existing.running}. "
            "Remove it yourself before running this trial; this script never stops a container it did "
            "not itself start.",
            file=sys.stderr,
        )
        return 2

    settings = Settings(key_file=key_file, image=args.image, open_tunnel=args.open_tunnel, out_dir=out_dir)
    trial = Trial(settings, deps, pilots, project)
    return trial.run()


if __name__ == "__main__":
    sys.exit(main())
