"""Prepare one proposal: onboard a new library or move a pin, in a copy of the repository, and stop.

Everything happens under the refresh home: ``work/<id>/repo`` is a shared clone of the source repository at the
base commit (the source repository and its checkout are only read), ``work/<id>/upstream`` the upstream files at
the proposed commit. Upstream code runs only inside the project's ingestion image, in containers with no
capabilities and a memory cap, one at a time:

  A  build_chunks.py   fetches and RUNS upstream examples; gets no credential and its own empty output folder;
  B  ingest.py         turns A's chunk file into the generation; the only step given the embedding gateway, by
                       variable name, and it runs no upstream code and sees nothing else A wrote;
  C  sidecar fetchers  anonymous GitHub and registry reads.

Then the project's own tools copy the result into the prepared repository, the generation and answer diffs, the
size ceiling and the offline checks run, and the proposal bundle is written. Nothing is committed, pushed or
published, and the prepared repository is kept so a person can finish the manual items and ``retest``.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from refreshlib import bundle, classify, facts, onboard
from refreshlib.common import (
    COMMIT_RE,
    DEMO_MANIFESTS,
    VALUES_PATH,
    RefreshError,
    chart_pilots,
    clean_text,
    load_config,
    now_iso,
    pilot_key,
    read_json,
    split_repository,
    write_json,
    write_text,
)
from refreshlib.net import Git, HttpClient

CONTAINER_PREFIX = "foss-mcp-refresh-"
CONTAINER_MANIFESTS = "/data/manifests"
WORK_SUBDIR = "_refresh"
HELPER = Path(__file__).resolve().parent / "in_worktree.py"
# Manual items the containers produce: a rebuild replaces them with its own.
BUILD_NOTES = ("example candidates did not verify", "no example verified", "no vector points")
GATEWAY_ENDPOINT = "FOSS_MCP_EMBEDDING_GATEWAY_ENDPOINT"
GATEWAY_KEY = "FOSS_MCP_EMBEDDING_GATEWAY_API_KEY"
# (endpoint, key) variable names on this host, in order of preference. Values are only ever passed through.
GATEWAY_SOURCES = ((GATEWAY_ENDPOINT, GATEWAY_KEY), ("GPT_OSS_ENDPOINT", "GPT_OSS_API_KEY"))
_SECRET_NAME_RE = re.compile(
    r"(?i)(?:^|_)(?:TOKEN|KEY|APIKEY|SECRET|PASSWORD|PASSWD|PASS|AUTH|PAT|CREDENTIALS?)(?:_|$)"
    r"|^GPT_OSS_|^FOSS_MCP_EMBEDDING_|TOKEN$|KEY$|SECRET$|PASSWORD$"
)
Runner = Callable[..., "subprocess.CompletedProcess[str]"]


@dataclass
class Options:
    library: str
    home: Path
    source_repo: Path
    base: str = "HEAD"
    repository: str | None = None
    commit: str | None = None
    image: str | None = None
    run_tests: bool = True
    discovery: Mapping[str, Any] | None = None


@dataclass
class Recorder:
    """The steps of one preparation with their wall-clock times. A step runs only when what it needs succeeded."""

    log: Callable[[str], None] = print
    steps: list[dict[str, Any]] = field(default_factory=list)
    manual: list[str] = field(default_factory=list)

    def ok(self, name: str) -> bool:
        return any(s["name"] == name and s["status"] == "ok" for s in self.steps)

    def run(self, name: str, action: Callable[[], str | None], needs: Sequence[str] = ()) -> bool:
        missing = [n for n in needs if not self.ok(n)]
        if missing:
            self.steps.append(
                {"name": name, "status": "skipped", "seconds": 0.0, "detail": f"needs {', '.join(missing)}"}
            )
            return False
        self.log(f"[{now_iso()}] {name} ...")
        started = time.monotonic()
        try:
            detail, status = action() or "", "ok"
        except Exception as error:  # any failure of any step belongs in the proposal, never a lost run
            detail, status = f"{type(error).__name__}: {error}", "failed"
        seconds = round(time.monotonic() - started, 1)
        self.steps.append({"name": name, "status": status, "seconds": seconds, "detail": detail[:1500]})
        self.log(f"[{now_iso()}] {name}: {status} in {seconds}s {detail[:300]}")
        return status == "ok"


def scrubbed_environment(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment without anything that looks like a credential: what every child except B gets."""
    return {k: v for k, v in environ.items() if not _SECRET_NAME_RE.search(k)}


def gateway_environment(environ: Mapping[str, str]) -> tuple[dict[str, str], tuple[str, str]]:
    """The docker client environment of the ingest container and the names the values came from."""
    for endpoint, key in GATEWAY_SOURCES:
        if environ.get(endpoint) and environ.get(key):
            child = scrubbed_environment(environ)
            child[GATEWAY_ENDPOINT], child[GATEWAY_KEY] = environ[endpoint], environ[key]
            return child, (endpoint, key)
    raise RefreshError(
        "no embedding gateway: set GPT_OSS_ENDPOINT and GPT_OSS_API_KEY in this shell (vectors from "
        "any other provider are refused)"
    )


def redact(text: str, environ: Mapping[str, str]) -> str:
    secrets = {k: v for k, v in environ.items() if _SECRET_NAME_RE.search(k) and len(v) >= 6}
    for name, value in sorted(secrets.items(), key=lambda item: -len(item[1])):
        text = text.replace(value, f"<{name}>")
    return text


def free_memory_gb() -> float:
    if sys.platform == "win32":
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("load", ctypes.c_ulong),
                *[
                    (name, ctypes.c_ulonglong)
                    for name in (
                        "total",
                        "available",
                        "page_total",
                        "page_free",
                        "virtual_total",
                        "virtual_free",
                        "extended",
                    )
                ],
            ]

        status = Status()
        status.length = ctypes.sizeof(status)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.available / 2**30
    for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 2**20
    return 0.0


def container_command(
    name: str,
    image: str,
    memory: str,
    worktree: Path,
    output: Path,
    script: str,
    cpus: str,
    pids: int,
    gateway: bool = False,
) -> list[str]:
    """``docker run`` for one step: capped, no capabilities, repository files read-only, one writable folder.
    With *gateway* the two gateway variables are named (never their values)."""
    command = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "-m",
        memory,
        "--memory-swap",
        memory,
        "--cpus",
        cpus,
        "--pids-limit",
        str(pids),
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "-e",
        "HOME=/tmp/h",
        "-e",
        "CARGO_HOME=/tmp/h/.cargo",
    ]
    if gateway:
        command += ["-e", GATEWAY_ENDPOINT, "-e", GATEWAY_KEY]
    for source, target in (
        ("src", "/app/src"),
        ("infra", "/app/infra"),
        ("config", "/app/config"),
        ("tests/fixtures", "/app/fixtures"),
    ):
        command += ["-v", f"{Path(worktree) / source}:{target}:ro"]
    command += ["-v", f"{output}:{CONTAINER_MANIFESTS}", "--entrypoint", "sh", image, "-c", script]
    return command


def plain_file(root: Path, path: Path) -> bool:
    """True when *path* is a regular file reached from *root* through no link. A container that ran upstream code
    could point a link at any file of the host, which would then travel into the proposal."""
    current = Path(root)
    for part in Path(path).relative_to(root).parts:
        current = current / part
        if current.is_symlink() or current.is_junction():
            return False
    return current.is_file()


def check_chain(segments: Sequence[Sequence[str]]) -> None:
    """The rendered command is exactly: make the home folder, build_chunks.py, ingest.py. The container that is
    given the gateway runs the third part, so nothing else may ever stand there."""
    expected = [["python", f"/app/infra/{name}"] for name in ("build_chunks.py", "ingest.py")]
    if len(segments) != 3 or [list(s[:2]) for s in segments[1:]] != expected:
        raise RefreshError(
            "the rendered ingestion command is not exactly build_chunks.py followed by ingest.py: "
            f"{[list(s[:2]) for s in segments]}"
        )


def say(line: str) -> None:
    """Progress, flushed at once so a redirected log shows which step is running."""
    print(line, flush=True)


def default_runner(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    kwargs.setdefault("encoding", "utf-8")
    kwargs.setdefault("errors", "replace")
    kwargs.setdefault("capture_output", True)
    return subprocess.run(command, check=False, **kwargs)


def find_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    raise RefreshError(
        f"{name} is not on PATH; run scripts/toolchain/activate.ps1 in the same shell command first"
    )


def chart_at(git: Git, repo: Path, base: str) -> list[dict[str, Any]]:
    text = git.text(["show", f"{base}:{VALUES_PATH}"], repo)
    return yaml.safe_load(text)["ingestion"]["pilots"]


class Preparation:
    def __init__(
        self,
        options: Options,
        runner: Runner = default_runner,
        git: Git | None = None,
        http: HttpClient | None = None,
        upstream: Git | None = None,
        environ: Mapping[str, str] | None = None,
        log: Callable[[str], None] = say,
    ):
        self.options = options
        self.runner = runner
        self.git = git or Git(allow_file=True)
        self.upstream = upstream or Git()
        self.http = http or HttpClient()
        self.environ = dict(os.environ if environ is None else environ)
        self.record = Recorder(log=log)
        repo = Path(options.source_repo)
        self.settings = load_config(repo, "onboarding")
        self.rules = load_config(repo, "rules")
        self.image = options.image or self.settings["ingestion_image"]
        self.data: dict[str, Any] = {}
        self.staged = False
        self.revision = ""  # "-r2" and so on for a retest, which writes into new output folders

    # -- resolve ------------------------------------------------------------------------------------------

    def resolve(self) -> None:
        """What is prepared: the kind (new or repin), the repository and the exact upstream commit."""
        options = self.options
        if not re.fullmatch(r"[a-z0-9]+_[a-z0-9]+", options.library):
            raise RefreshError(f"a library is named family_platform, not {options.library!r}")
        self.family, self.platform = options.library.split("_", 1)
        self.base = self.git.text(
            ["rev-parse", "--verify", f"{options.base}^{{commit}}"], options.source_repo
        )
        pilots = {pilot_key(p): p for p in chart_at(self.git, options.source_repo, self.base)}
        self.pilot = pilots.get(options.library)
        self.kind = "repin" if self.pilot else "new"
        repository = options.repository
        if self.pilot:
            repository = self.pilot["library"]["repository"]
        elif not repository:
            known = (options.discovery or {}).get("repositories") or {}
            matches = [
                r
                for r in known.values()
                if r.get("library") == options.library and r["classification"]["class"] == classify.LAUNCHABLE
            ]
            if len(matches) != 1:
                raise RefreshError(
                    f"{options.library}: {len(matches)} launchable repositories in the last discovery "
                    "run; run discover, or pass --repository owner/name"
                )
            repository = matches[0]["repository"]
        split_repository(repository)
        self.repository = repository
        self.remote = self.upstream.ls_remote(repository)
        self.commit = options.commit or self.remote["head"]
        if not COMMIT_RE.fullmatch(str(self.commit or "")):
            raise RefreshError(f"{repository}: not a full commit id: {self.commit!r}")
        self.previous = self.pilot["library"]["commit"] if self.pilot else None
        if self.previous == self.commit:
            raise RefreshError(f"{options.library} is already pinned to {self.commit[:12]}")
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        self.id = f"{options.library}-{self.commit[:12]}-{stamp}"
        self.work = Path(options.home) / "work" / self.id
        self.worktree = self.work / "repo"
        self.logs = self.work / "logs"
        self.reports = self.work / "reports"

    # -- steps --------------------------------------------------------------------------------------------

    def workspace(self) -> str:
        self.logs.mkdir(parents=True, exist_ok=True)
        self.reports.mkdir(parents=True, exist_ok=True)
        self.git.run(
            [
                "clone",
                "--quiet",
                "--shared",
                "--no-checkout",
                str(Path(self.options.source_repo).resolve()),
                str(self.worktree),
            ]
        )
        self.git.run(["checkout", "--quiet", "--detach", self.base], self.worktree)
        # With no remote, nothing run in the prepared repository can send a commit back to the source.
        self.git.run(["remote", "remove", "origin"], self.worktree)
        return f"shared clone of base {self.base[:12]}"

    def fetch_upstream(self) -> str:
        target = self.work / "upstream"
        self.upstream.run(["init", "--quiet", str(target)])
        self.upstream.run(
            [
                "fetch",
                "--quiet",
                "--depth",
                "1",
                "--filter=blob:none",
                self.upstream.url_for(self.repository),
                self.commit,
            ],
            target,
        )
        self.upstream.run(["update-ref", "HEAD", "FETCH_HEAD"], target)
        self.upstream.run(["remote", "add", "origin", self.upstream.url_for(self.repository)], target)
        self.upstream.run(["config", "remote.origin.promisor", "true"], target)
        self.upstream.run(["config", "remote.origin.partialclonefilter", "blob:none"], target)
        self.tree = facts.inspect_tree(self.upstream, target, self.platform, self.rules)
        self.paths = self.upstream.files(target)
        return (
            f"{self.tree['files']} files, {self.tree['source_files']} library source files, manifest "
            f"{(self.tree['build_manifests'] or ['none'])[0]}"
        )

    def check_launchable(self) -> str:
        display = self.settings["family_display"].get(self.family)
        registry = facts.registry_facts(
            self.http, self.platform, self.family, display or self.family.title(), self.tree, self.rules
        )
        record = {
            "name": self.repository.split("/")[1],
            "platform": self.platform,
            "tree": self.tree,
            "registry": registry,
            "tags": list(self.remote["tags"]),
            "served": None,
        }
        verdict = classify.classify(record, self.rules)
        if verdict["class"] != classify.LAUNCHABLE:
            raise RefreshError(f"not launchable at {self.commit[:12]}: {'; '.join(verdict['reasons'])}")
        self.record.manual.extend(f"discovery warning: {w}" for w in verdict["warnings"])
        if not display:
            raise RefreshError(
                f"add family_display.{self.family} to config/discovery/onboarding.yaml: the public "
                "family name is never guessed"
            )
        self.display = display
        return "; ".join(verdict["reasons"])

    def configure(self) -> str:
        """The chart entry draft (new) or the pin move (repin)."""
        if self.kind == "repin":
            changed = onboard.repin(self.worktree, self.options.library, self.previous, self.commit)
            self.entry = dict(self.pilot, library=dict(self.pilot["library"], commit=self.commit))
            authored = self.worktree / "tests" / "fixtures" / "furnished" / self.options.library
            authored /= "authored_examples.yaml"
            if authored.is_file() and self.previous in authored.read_text(encoding="utf-8"):
                self.record.manual.append(
                    "the authored examples are bound to the old commit, so this build ignores them: re-verify "
                    "each against the new commit, set library_commit and every example's source.commit in "
                    "authored_examples.yaml, then run "
                    "`refresh.py retest <proposal> --rebuild`"
                )
            defects = self.worktree / "config" / "known_defects" / f"{self.family}__{self.platform}.yaml"
            if defects.is_file():
                self.record.manual.append(
                    f"re-verify every entry of {defects.relative_to(self.worktree).as_posix()} "
                    "against the new commit before removing or keeping it"
                )
            return f"pin moved {self.previous[:12]} -> {self.commit[:12]} in {', '.join(changed)}"
        library, manifest, manual = onboard.library_block(
            self.repository, self.commit, self.platform, self.tree, self.settings, self.paths
        )
        self.record.manual.extend(manual)
        self.entry = onboard.pilot_entry(
            self.family, self.platform, library, manifest, int(self.settings["max_types_default"])
        )
        path = onboard.write_product_manifest(
            self.worktree, self.family, self.platform, self.repository, self.display, self.settings
        )
        return f"wrote {path}"

    def furnished_page(self) -> str:
        page = (
            self.worktree / "tests" / "fixtures" / "furnished" / self.options.library / "pages" / "_index.md"
        )
        if self.kind == "repin":
            if not page.is_file():
                return "the pilot has no furnished page"
            if "doc_source: github_readme" not in page.read_text(encoding="utf-8"):
                self.record.manual.append(
                    "the furnished page is a reviewed, hand-kept page: compare it with the new README"
                )
                return "page kept (not generated from the README)"
        readme = self.tree["readme"]["path"]
        if not readme:
            raise RefreshError("the upstream repository has no README at its root")
        data = self.upstream.blob(self.work / "upstream", readme, limit=2 * 1024 * 1024) or b""
        readme_file = self.work / "README.upstream.md"
        readme_file.write_bytes(data)
        pilot_file = write_json(self.work / "pilot.json", self.entry)
        proc = self.python(
            ["-I", str(HELPER), "page", str(self.worktree), str(pilot_file), str(readme_file), str(page)],
            "page",
        )
        if proc.returncode == 3:
            raise RefreshError(
                f"the README is too thin for a documentation page: {proc.stderr.strip()[-300:]}"
            )
        self.check(proc, "generate the furnished page")
        report = json.loads(proc.stdout.strip().splitlines()[-1])
        if report["missing"]:
            self.record.manual.append(
                "README sections absent from the furnished page: " + ", ".join(report["missing"])
            )
        examples = page.parent.parent / "authored_examples.yaml"
        if not examples.is_file():
            self.record.manual.append(
                f"no authored examples: write and verify tests/fixtures/furnished/"
                f"{self.options.library}/authored_examples.yaml to reach the minimum example "
                f"count (the README offers {report['examples']} candidate blocks)"
            )
        return f"{report['examples']} example blocks, sections found: {', '.join(report['found'])}"

    def extract(self) -> str:
        library = self.options.library
        fixture = self.worktree / "tests" / "fixtures" / library / "api_surface.json"
        manifest = f"config/products/{self.family}/{self.platform}.yaml"
        page = f"tests/fixtures/furnished/{library}/pages/_index.md"
        command = [
            "-m",
            "foss_mcp.extraction.run_extraction",
            manifest,
            str(fixture),
            "--commit",
            self.commit,
            "--max-types",
            "100000",
        ]
        if (self.worktree / page).is_file():
            command += ["--keep-names-from", page]
        proc = self.python(
            command,
            "extract",
            environment={
                # The extractor clones with git itself: the same anonymous settings as every other git call here.
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_LFS_SKIP_SMUDGE": "1",
                "GIT_CONFIG_COUNT": "3",
                "GIT_CONFIG_KEY_0": "credential.helper",
                "GIT_CONFIG_VALUE_0": "",
                "GIT_CONFIG_KEY_1": "core.longpaths",
                "GIT_CONFIG_VALUE_1": "true",
                "GIT_CONFIG_KEY_2": "http.sslBackend",
                "GIT_CONFIG_VALUE_2": "schannel" if sys.platform == "win32" else "openssl",
            },
        )
        self.check(proc, "extract the API surface")
        artifact = read_json(fixture)
        total = int(artifact["type_count"])
        if (artifact.get("parse_failures") or {}).get("failed"):
            self.record.manual.append(
                f"extraction parse failures: {json.dumps(artifact['parse_failures'])[:400]}"
            )
        if artifact.get("unresolved"):
            self.record.manual.append(f"{len(artifact['unresolved'])} unresolved symbols in the extraction")
        current = int(self.entry["maxTypes"])
        wanted = max(current, total)
        if wanted > int(self.settings["max_types_ceiling"]):
            self.record.manual.append(
                f"{total} types is above the cap ceiling "
                f"{self.settings['max_types_ceiling']}: choose maxTypes and re-check memory"
            )
            wanted = current
        self.entry["maxTypes"] = wanted
        if total > wanted:
            command[command.index("--max-types") + 1] = str(wanted)
            self.check(self.python(command, "extract-capped"), "extract the capped API surface")
        return f"{total} types extracted ({json.dumps(artifact['counts'])}), maxTypes {wanted}"

    def rosters(self) -> str:
        """Every committed list that has to name the pilot. New pilots add one; a pin move changes only caps."""
        key, root = self.options.library, self.worktree
        recommended = int(self.entry["maxTypes"])
        if self.kind == "repin":
            left = onboard.remaining_references(root, self.previous)
            if left:
                self.record.manual.append(
                    f"{len(left)} committed files still name the old pin {self.previous[:12]}: "
                    f"{', '.join(left[:12])}{' ...' if len(left) > 12 else ''}"
                )
            if recommended == int(self.pilot["maxTypes"]):
                return "no cap change"
            self._set_chart_cap(recommended)
            onboard.set_recommended_max_types(root, f"{self.family}/{self.platform}", recommended)
            return f"maxTypes raised to {recommended} in the chart, compose and extractor"
        onboard.add_chart_pilot(root, self.entry)
        port = onboard.add_compose(root, self.entry)
        onboard.add_dockerfile_copy(root, key)
        onboard.add_hosting(root, self.family, self.platform)
        count = onboard.bump_pilot_count(root)
        onboard.add_cohort(root, key, self.settings["cohort"][self.platform])
        added_family = onboard.add_family_display(root, self.family, self.display)
        if recommended > int(self.settings["max_types_default"]):
            onboard.set_recommended_max_types(root, f"{self.family}/{self.platform}", recommended)
        for script in ("infra/hosting/public/render.py", "scripts/release/generate_demo_compose.py"):
            self.check(self.python([script], Path(script).stem), script)
        edited = [
            p for p in (onboard.PILOTS_PY, onboard.REGEN_PY, onboard.IDENTITY_PY, onboard.EXTRACTION_PY)
        ]
        self.check(self.python(["-m", "ruff", "format", *edited], "ruff"), "format the edited Python files")
        self.record.manual.append(
            f"roster is now {count} pilots: re-pin the tests and documents that state the old count (README, "
            "docs/RELEASE.md, docs/DEPLOYMENT.md, tests listed under Checks)"
        )
        self.record.manual.append(
            f"measure and review tests/fixtures/pilot_pins/{key}.json and "
            f"tests/fixtures/conformance/pilot_{key}.json (the tool never writes test pins)"
        )
        return (
            f"chart, compose (host port {port}), Dockerfile, hosting, demo compose, cohort "
            f"{self.settings['cohort'][self.platform]}, PILOT_COUNT {count}"
            + (", family display name" if added_family else "")
        )

    def _set_chart_cap(self, value: int) -> None:
        for relative, pattern in (
            (VALUES_PATH, rf"(title: {self.family}/{self.platform} API surface\n\s+maxTypes: )\d+"),
            (
                onboard.COMPOSE,
                rf'(--title "{self.family}/{self.platform} API surface"\n\s+'
                r"--max-types )\d+",
            ),
        ):
            path = self.worktree / relative
            text, replaced = re.subn(pattern, rf"\g<1>{value}", path.read_text(encoding="utf-8"))
            if replaced != 1:
                raise RefreshError(f"{relative}: could not set maxTypes of {self.options.library}")
            write_text(path, text)

    def chain(self) -> str:
        tag = self.image.rsplit(":", 1)[1] if ":" in self.image else "local"
        proc = self.python(
            ["-I", str(HELPER), "chain", str(self.worktree), self.options.library, tag], "chain"
        )
        self.check(proc, "render the chart's ingestion command (is helm on PATH?)")
        self.job = json.loads(proc.stdout.strip().splitlines()[-1])
        check_chain(self.job["segments"])
        probe = self.runner([find_tool("docker"), "image", "inspect", "--format", "{{.Id}}", self.image])
        if probe.returncode != 0:
            raise RefreshError(
                f"no image {self.image}; build it: docker build -f Dockerfile.ingestion -t {self.image} ."
            )
        self.image_id = probe.stdout.strip()
        return f"memory {self.job['memory']}, image {self.image} {self.image_id[:19]}"

    # -- containers ---------------------------------------------------------------------------------------

    def container(
        self, label: str, output: Path, script: str, gateway: bool = False
    ) -> subprocess.CompletedProcess:
        memory = self.job["memory"]
        if gateway:
            environment, _names = gateway_environment(self.environ)
        else:
            environment = scrubbed_environment(self.environ)
        gigabytes = int(re.match(r"\d+", memory)[0]) if memory.endswith("g") else 1
        if gigabytes > 4 and free_memory_gb() < float(self.settings["free_memory_required_gb_for_large"]):
            raise RefreshError(
                f"a {memory} container needs {self.settings['free_memory_required_gb_for_large']} GB "
                f"free; {free_memory_gb():.1f} GB are"
            )
        running = self.runner([find_tool("docker"), "ps", "-q", "--filter", f"name={CONTAINER_PREFIX}"])
        if running.returncode != 0 or running.stdout.strip():
            raise RefreshError(
                "docker is not reachable, or another refresh container is running (one at a time)"
            )
        name = f"{CONTAINER_PREFIX}{self.options.library}-{label}-{os.getpid()}"
        output.mkdir(parents=True, exist_ok=True)
        command = container_command(
            name,
            self.image_id,
            memory,
            self.worktree,
            output,
            script,
            str(self.settings["container_cpus"]),
            int(self.settings["container_pids"]),
            gateway,
        )
        command[0] = find_tool("docker")
        timeout = int(self.settings["container_timeout_minutes"]) * 60
        try:
            proc = self.runner(command, env=environment, timeout=timeout)
        except subprocess.TimeoutExpired as error:
            self.runner([find_tool("docker"), "rm", "-f", name])
            raise RefreshError(
                f"container {name} did not finish within {timeout}s and was removed"
            ) from error
        write_text(
            self.logs / f"container-{label}.log",
            redact(f"{proc.stdout}\n--- stderr ---\n{proc.stderr}", self.environ),
        )
        return proc

    def build_verify(self) -> str:
        build = list(self.job["segments"][1])
        key = self.options.library
        chunks = f"{CONTAINER_MANIFESTS}/{WORK_SUBDIR}/{key}_chunks.json"
        build[build.index("--out") + 1] = chunks
        output = self.work / f"a-build{self.revision}"
        script = f"mkdir -p /tmp/h {CONTAINER_MANIFESTS}/{WORK_SUBDIR} && {shlex.join(build)}"
        proc = self.container("build", output, script)
        report = output / WORK_SUBDIR / f"{key}_chunks.verification.json"
        self.chunks = output / WORK_SUBDIR / f"{key}_chunks.json"
        self.cache = output / f"verification_cache_{key}.json"
        # Upstream code wrote this folder: a link is refused before anything in it is read.
        for path in (report, self.chunks, self.cache):
            if os.path.lexists(path) and not plain_file(output, path):
                raise RefreshError(f"{path.name} written by the build container is not a plain file")
        if report.is_file():
            shutil.copyfile(report, self.reports / "verification.json")
            records = read_json(report) or []
            verified = sum(1 for r in records if r.get("verified") is True)
            self.data["verification"] = {
                "candidates": len(records),
                "verified": verified,
                "rejected": len(records) - verified,
                "rejections": [_rejection(r) for r in records if r.get("verified") is not True][:30],
            }
        if proc.returncode != 0:
            raise RefreshError(_exit_reason("build_chunks.py", proc, self.environ))
        count = len(json.loads(self.chunks.read_text(encoding="utf-8"))["chunks"])
        found = self.data.get("verification") or {}
        if found and found["rejected"]:
            self.record.manual.append(
                f"{found['rejected']} example candidates did not verify (see reports/verification.json)"
            )
        if found and not found["verified"]:
            self.record.manual.append("no example verified: the library would be served without examples")
        return f"{count} chunks; examples verified {found.get('verified', 0)} of {found.get('candidates', 0)}"

    def ingest(self) -> str:
        output = self.work / f"b-ingest{self.revision}"
        scope = f"{self.family}__{self.platform}__self_extracted"
        if self.kind == "repin":
            self.copy_from_base(f"{DEMO_MANIFESTS}/{scope}", output / scope)
        (output / WORK_SUBDIR).mkdir(parents=True)
        shutil.copyfile(self.chunks, output / WORK_SUBDIR / self.chunks.name)
        ingest = list(self.job["segments"][2])
        ingest[ingest.index("--chunks") + 1] = f"{CONTAINER_MANIFESTS}/{WORK_SUBDIR}/{self.chunks.name}"
        proc = self.container("ingest", output, f"mkdir -p /tmp/h && {shlex.join(ingest)}", gateway=True)
        if proc.returncode != 0:
            raise RefreshError(_exit_reason("ingest.py", proc, self.environ))
        pointer = read_json(output / scope / "active_pointer.json")
        if not pointer:
            raise RefreshError("ingest.py published no active generation")
        generations = sorted((output / scope).glob("generation__*.json"), key=lambda p: p.stat().st_mtime)
        document = read_json(generations[-1])
        index = (document.get("payload") or {}).get("vector_index") or {}
        points = index.get("points") or []
        wanted = int(self.job["dimension"])
        if index.get("dimension") != wanted or any(len(p.get("vector") or []) != wanted for p in points):
            raise RefreshError(f"the vector index is not {wanted}-dimensional gateway vectors")
        self.ingested = output
        if not points:
            self.record.manual.append(
                "no vector points (no verified example): find_examples would answer by word overlap only"
            )
        return f"generation published, {len(points)} vector points of {wanted} dimensions"

    def copy_from_base(self, folder: str, destination: Path) -> None:
        """The files of *folder* as the base commit holds them: the shrink guard's baseline is what is served
        today, also when a retest rebuilds in a workspace that already holds a newer generation."""
        names = self.git.text(["ls-tree", "-r", "--name-only", self.base, "--", folder], self.worktree)
        if not names:
            raise RefreshError(f"{folder} is not in the base commit")
        for name in names.split("\n"):
            target = Path(destination) / name[len(folder) + 1 :]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.git.run(["show", f"{self.base}:{name}"], self.worktree).stdout)

    def _registry_recheck_flags(self, key: str) -> str:
        """G3/TC-918 (RD4-007/RD4-008): `` --registry-ecosystem <e> --registry-coordinate <c>`` read
        from *key*'s own `package_registry_<key>.json` sidecar, when that sidecar exists for the
        pilot being repinned (28 of ~32-40 pilots; cpp pilots do not), else the empty string - in
        which case `recheck_registry` already no-ops without both flags. The sidecar's own
        `ecosystem`/`coordinate` fields are the identity `fetch_product_reference.py`'s
        `recheck_registry` live-rechecks against (never the Helm-ingestion-job command in
        `onboard.py`, deliberately out of scope here - see ops/open_questions.jsonl OQ-030)."""
        path = self.worktree / DEMO_MANIFESTS / f"package_registry_{key}.json"
        if not path.is_file():
            return ""
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return ""
        ecosystem, coordinate = data.get("ecosystem"), data.get("coordinate")
        if not ecosystem or not coordinate:
            return ""
        return f" --registry-ecosystem {ecosystem} --registry-coordinate {coordinate}"

    def sidecars(self) -> str:
        key, output = self.options.library, self.work / f"c-sidecars{self.revision}"
        output.mkdir(parents=True)
        if self.kind == "repin":
            for path in (self.worktree / DEMO_MANIFESTS).glob(f"*_{key}.json*"):
                shutil.copyfile(path, output / path.name)
        library = self.entry["library"]
        python = "python /app/infra/"
        reference = f"{CONTAINER_MANIFESTS}/product_reference_{key}.json"
        steps = []
        if self.entry.get("manifestPath"):
            steps.append(
                f"{python}fetch_product_reference.py --repository {library['repository']} --platform "
                f"{self.platform} --manifest-path {self.entry['manifestPath']} --ref {self.commit} "
                f"--output {reference} --force{self._registry_recheck_flags(key)}"
            )
            steps.append(
                f"{python}verify_product_reference_install.py --family {self.family} --platform "
                f"{self.platform} --manifests-dir {CONTAINER_MANIFESTS}"
            )
        steps.append(
            f"{python}fetch_recent_releases.py --repository {library['repository']} --output "
            f"{CONTAINER_MANIFESTS}/recent_releases_{key}.json --force"
        )
        script = "; ".join(
            f"{step} || echo REFRESH_STEP_FAILED {number}" for number, step in enumerate(steps)
        )
        proc = self.container("sidecars", output, f"mkdir -p /tmp/h; {script}")
        # This step installs the upstream package, so its folder is used only when it holds plain files.
        linked = sorted(p.name for p in output.glob(f"*_{key}.json*") if not plain_file(output, p))
        if linked:
            raise RefreshError(f"the sidecar container wrote links, not files: {', '.join(linked[:5])}")
        problems = [
            steps[int(n)].split()[1].rsplit("/", 1)[-1]
            for n in re.findall(r"REFRESH_STEP_FAILED (\d+)", proc.stdout)
        ]
        problems += [f"{p.name} records a failed fetch" for p in output.glob("*.failed")]
        present = sorted(p.name for p in output.glob(f"*_{key}.json"))
        expected = [f"recent_releases_{key}.json"]
        if self.entry.get("manifestPath"):
            expected.append(f"product_reference_{key}.json")
        problems += [f"{name} was not written" for name in expected if name not in present]
        self.sidecar_dir = output
        if proc.returncode != 0 or problems:
            raise RefreshError("; ".join(problems) or _exit_reason("sidecar fetch", proc, self.environ))
        return ", ".join(present)

    def collect(self) -> str:
        """The project's own snapshot and cache tools copy the verified output into the prepared repository."""
        key, merged = self.options.library, self.work / f"d-merged{self.revision}"
        shutil.copytree(self.ingested, merged, ignore=shutil.ignore_patterns(WORK_SUBDIR))
        sidecar_dir = getattr(self, "sidecar_dir", None)
        for path in sidecar_dir.glob(f"*_{key}.json*") if sidecar_dir else []:
            # The verification cache comes from the build step alone.
            if not path.name.startswith("verification_cache_"):
                shutil.copyfile(path, merged / path.name)
        if self.cache.is_file():
            shutil.copyfile(self.cache, merged / self.cache.name)
        self.check(
            self.python(
                [
                    "scripts/release/snapshot_demo_from_cluster.py",
                    "--from-dir",
                    str(merged),
                    "--only",
                    key,
                    "--allow-missing-sidecars",
                ],
                "snapshot",
            ),
            "copy the generation",
        )
        if self.cache.is_file():
            self.check(
                self.python(
                    ["scripts/release/pull_verification_cache.py", "--from-dir", str(merged), "--only", key],
                    "cache",
                ),
                "merge the verification cache",
            )
        return "generation, sidecars and verification cache copied into the prepared repository"

    # -- measurements -------------------------------------------------------------------------------------

    def generation_diff(self) -> str:
        base = ["scripts/release/generation_diff.py", "--git-rev", self.base, "infra/demo-manifests"]
        proc = self.python(base, "generation-diff")
        self.check(proc, "generation diff")
        write_text(self.reports / "generation_diff.json", proc.stdout)
        text = self.python([*base, "--format", "text"], "generation-diff-text")
        write_text(self.reports / "generation_diff.txt", text.stdout)
        self.data["generation_diff"] = summarise_generation_diff(json.loads(proc.stdout))
        return json.dumps(self.data["generation_diff"])[:600]

    def answer_diff(self) -> str:
        report = self.reports / "answer_diff.json"
        proc = self.python(
            [
                "scripts/release/answer_diff.py",
                "--old-rev",
                self.base,
                "--new-dir",
                "infra/demo-manifests",
                "--json-out",
                str(report),
                "--markdown-out",
                str(self.reports / "answer_diff.md"),
            ],
            "answer-diff",
        )
        if proc.returncode not in (0, 1):
            self.check(proc, "answer diff")
        self.data["answer_diff"] = summarise_answer_diff(read_json(report) or {})
        if proc.returncode == 1:
            raise RefreshError(f"answers are lost compared with the base: {self.data['answer_diff']}")
        return json.dumps(self.data["answer_diff"])[:600]

    def size(self) -> str:
        after = sum(p.stat().st_size for p in (self.worktree / DEMO_MANIFESTS).rglob("*") if p.is_file())
        listing = self.git.text(["ls-tree", "-r", "-l", self.base, "--", DEMO_MANIFESTS], self.worktree)
        before = sum(int(line.split()[3]) for line in listing.split("\n") if line)
        ceiling = size_ceiling(self.worktree, self.settings)
        self.data["size"] = {"before": before, "after": after, "ceiling": ceiling}
        if after > ceiling:
            raise RefreshError(f"infra/demo-manifests is {after:,} bytes, over the ceiling of {ceiling:,}")
        return f"{before:,} -> {after:,} of {ceiling:,} bytes"

    def tests(self) -> str:
        selected = [t for t in self.settings["tests"] if (self.worktree / t).exists()]
        if not selected:  # pytest without a target would run the whole suite, end to end included
            raise RefreshError("none of the checks of onboarding.yaml exists in the prepared repository")
        failures, totals = self.pytest(self.worktree, selected, "tests")
        before: set[str] = set()
        if failures:
            pristine = self.work / "base"
            if not pristine.exists():
                self.git.run(
                    [
                        "clone",
                        "--quiet",
                        "--shared",
                        "--no-checkout",
                        str(Path(self.options.source_repo).resolve()),
                        str(pristine),
                    ]
                )
                self.git.run(["checkout", "--quiet", "--detach", self.base], pristine)
                self.git.run(["remote", "remove", "origin"], pristine)
            files = sorted({f["file"] for f in failures if (pristine / f["file"]).is_file()})
            present = self.collected(pristine, files) if files else set()
            again = sorted({f["id"] for f in failures} & present)
            if again:
                base_failures, _ = self.pytest(pristine, again, "tests-base")
                before = {f["id"] for f in base_failures}
        new = [f for f in failures if f["id"] not in before]
        self.data["tests"] = {
            **totals,
            "selected": len(selected),
            "failed_new": len(new),
            "failed_also_on_base": len(failures) - len(new),
            "new_failures": [f"{f['id']}: {f['message']}" for f in new][:60],
            "files_with_new_failures": sorted({f["file"] for f in new}),
        }
        write_json(self.reports / "test_failures.json", {"new": new, "also_on_base": sorted(before)})
        if new:
            raise RefreshError(
                f"{len(new)} checks fail that do not fail on the base, in "
                f"{', '.join(self.data['tests']['files_with_new_failures'])}"
            )
        return f"{totals['tests']} checks, {len(failures)} failures all present on the base too"

    def collected(self, root: Path, files: list[str]) -> set[str]:
        """The test ids *files* hold in *root*, so only checks that exist there are run again."""
        # addopts is cleared: with the project's own -q a second -q prints counts per file instead of ids.
        proc = self.python(
            ["-m", "pytest", *files, "--collect-only", "-q", "-o", "addopts=", "-p", "no:cacheprovider"],
            "tests-base-collect",
            root=root,
        )
        found = {line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if "::" in line}
        if not found:
            raise RefreshError(
                f"no check could be collected on the base, so failures cannot be compared: {proc.stdout[-400:]}"
            )
        return found

    def pytest(
        self, root: Path, targets: list[str], label: str
    ) -> tuple[list[dict[str, str]], dict[str, int]]:
        junit = self.reports / f"{label}.xml"
        proc = self.python(
            [
                "-m",
                "pytest",
                *targets,
                "-q",
                "-p",
                "no:cacheprovider",
                "-o",
                "junit_family=xunit1",
                f"--junitxml={junit}",
            ],
            label,
            root=root,
            timeout=int(self.settings["test_timeout_minutes"]) * 60,
        )
        if not junit.is_file():
            raise RefreshError(f"pytest wrote no report (exit {proc.returncode}): {proc.stdout[-600:]}")
        failures, totals = parse_junit(junit)
        # 0: all passed; 1: some failed. Anything else (a collection error interrupts the whole run) means
        # checks did not run, which must never pass as "the same failures as on the base".
        if proc.returncode not in (0, 1) or not totals["tests"]:
            named = ", ".join(sorted({f["file"] for f in failures})[:8]) or "no file named"
            raise RefreshError(
                f"{label}: pytest did not run the checks (exit {proc.returncode}, {totals['tests']} results; "
                f"{named}): {proc.stdout[-600:]}"
            )
        return failures, totals

    # -- helpers ------------------------------------------------------------------------------------------

    def python(
        self,
        arguments: list[str],
        label: str,
        root: Path | None = None,
        environment: Mapping[str, str] | None = None,
        timeout: int = 1800,
    ) -> subprocess.CompletedProcess:
        root = root or self.worktree
        env = scrubbed_environment(self.environ)
        for name in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_CONFIG_PARAMETERS",
            "PYTEST_ADDOPTS",
        ):
            env.pop(name, None)
        env.update(
            PYTHONPATH=os.pathsep.join([str(root / "src"), str(root)]),
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONIOENCODING="utf-8",
            **(environment or {}),
        )
        proc = self.runner([sys.executable, *arguments], cwd=root, env=env, timeout=timeout)
        write_text(
            self.logs / f"{label}.log", redact(f"{proc.stdout}\n--- stderr ---\n{proc.stderr}", self.environ)
        )
        return proc

    def check(self, proc: subprocess.CompletedProcess, what: str) -> None:
        if proc.returncode != 0:
            raise RefreshError(_exit_reason(what, proc, self.environ))

    # -- the run ------------------------------------------------------------------------------------------

    def execute(self) -> dict[str, Any]:
        record = self.record
        record.run(
            "resolve", lambda: self.resolve() or f"{self.kind} {self.repository} at {self.commit[:12]}"
        )
        if not record.ok("resolve"):
            raise RefreshError(record.steps[-1]["detail"])
        record.run("workspace", self.workspace)
        record.run("upstream", self.fetch_upstream, needs=["workspace"])
        gate = ["upstream"]
        if self.kind == "new":
            record.run("launchable", self.check_launchable, needs=["upstream"])
            gate = ["launchable"]
        record.run("configure", self.configure, needs=gate)
        record.run("furnished-page", self.furnished_page, needs=["configure"])
        record.run("extract", self.extract, needs=["configure"])
        record.run("rosters", self.rosters, needs=["extract", "furnished-page"])
        self.build(needs=["rosters"])
        self.measure(needs=["collect"])
        return self.seal()

    def build(self, needs: Sequence[str]) -> None:
        """The containers and the copy of their output into the workspace."""
        record = self.record
        record.run("ingest-command", self.chain, needs=needs)
        record.run("build-verify", self.build_verify, needs=["ingest-command"])
        record.run("ingest", self.ingest, needs=["build-verify"])
        record.run("sidecars", self.sidecars, needs=["build-verify"])
        record.run("collect", self.collect, needs=["ingest"])

    def measure(self, needs: Sequence[str]) -> None:
        record = self.record
        record.run("generation-diff", self.generation_diff, needs=needs)
        record.run("answer-diff", self.answer_diff, needs=needs)
        record.run("size", self.size, needs=needs)
        if (self.worktree / ".git").exists():
            # The patch is what is staged now: whatever a check writes into the workspace stays out of it.
            self.git.run(["add", "--all"], self.worktree)
            self.staged = True
        if self.options.run_tests:
            record.run("tests", self.tests, needs=needs)
        else:
            record.steps.append(
                {"name": "tests", "status": "skipped", "seconds": 0.0, "detail": "disabled with --no-tests"}
            )

    def seal(self) -> dict[str, Any]:
        steps = self.record.steps
        blockers = [
            f"step {s['name']} {s['status']}: {s['detail'][:300]}" for s in steps if s["status"] != "ok"
        ]
        result = {
            "schema": 1,
            "id": self.id,
            "kind": self.kind,
            "library": self.options.library,
            "repository": self.repository,
            "commit": self.commit,
            "previous_commit": self.previous,
            "base_commit": self.base,
            "created_at": now_iso(),
            "image": self.image,
            "image_id": getattr(self, "image_id", None),
            "workspace": f"work/{self.work.name}",
            "steps": steps,
            "seconds_total": round(sum(s["seconds"] for s in steps), 1),
            "manual": list(dict.fromkeys(self.record.manual)),
            "blockers": blockers,
            "publishable": not blockers,
            "verification": self.data.get("verification"),
            "generation_diff": self.data.get("generation_diff"),
            "answer_diff": self.data.get("answer_diff"),
            "size": self.data.get("size"),
            "tests": self.data.get("tests"),
        }
        # proposal.json and SUMMARY.md travel with an approved handoff: they carry no local user paths.
        result = without_local_paths(result, Path(self.options.home))
        attachments = (
            {f"reports/{p.name}": p for p in self.reports.glob("*")} if self.reports.exists() else {}
        )
        if self.logs.exists():
            attachments.update({f"logs/{p.name}": p for p in self.logs.glob("*.log")})
        worktree = self.worktree if self.record.ok("workspace") or (self.worktree / ".git").exists() else None
        directory, digest = bundle.write_proposal(
            self.options.home, result, self.git, worktree, attachments, stage=not self.staged
        )
        return {**result, "directory": str(directory), "content_sha256": digest}


def without_local_paths(value: Any, home: Path) -> Any:
    """*value* with the refresh home and the user's home directory replaced by placeholders, in every spelling a
    message may carry them (native, forward slashes, escaped backslashes)."""
    if isinstance(value, dict):
        return {key: without_local_paths(item, home) for key, item in value.items()}
    if isinstance(value, list):
        return [without_local_paths(item, home) for item in value]
    if not isinstance(value, str):
        return value
    for folder, name in ((Path(home), "<refresh-home>"), (Path.home(), "<user-home>")):
        native = str(folder)
        for spelling in (native.replace("\\", "\\\\"), native, folder.as_posix()):
            value = re.sub(re.escape(spelling), name, value, flags=re.IGNORECASE)
    return value


def _exit_reason(what: str, proc: subprocess.CompletedProcess, environ: Mapping[str, str]) -> str:
    """Why a command failed: its last exception line when it raised one, else its last lines."""
    lines = redact(f"{proc.stdout or ''}\n{proc.stderr or ''}", environ).strip().splitlines()
    raised = [line for line in lines if re.match(r"[\w.]*(?:Error|Exception)\b: ", line)]
    shown = raised[-1:] or lines[-8:]
    memory = " (killed: out of memory?)" if proc.returncode == 137 else ""
    return f"{what} exited {proc.returncode}{memory}: {' | '.join(line.strip() for line in shown)}"


def _rejection(record: Mapping[str, Any]) -> str:
    """One rejected candidate as ``title: last line of its output``, the part a person needs to see why."""
    lines = [
        line.strip()
        for line in str(record.get("output") or "").splitlines()
        if line.strip() and not line.startswith("[foss-mcp] assembly")
    ]
    title = (
        record.get("title") or record.get("heading") or (record.get("candidate") or {}).get("title") or "?"
    )
    return clean_text(f"{title}: {lines[-1] if lines else 'no output'}", 260)


def size_ceiling(root: Path, settings: Mapping[str, Any]) -> int:
    path = Path(root) / settings["size_ceiling_file"]
    if path.is_file():
        found = re.search(
            rf"(?m)^{settings['size_ceiling_constant']}\s*=\s*([0-9_]+)", path.read_text("utf-8")
        )
        if found:
            return int(found[1].replace("_", ""))
    return int(settings["size_ceiling_bytes"])


def parse_junit(path: Path) -> tuple[list[dict[str, str]], dict[str, int]]:
    root = ElementTree.parse(path).getroot()
    failures, totals = [], {"tests": 0, "skipped": 0}
    for case in root.iter("testcase"):
        totals["tests"] += 1
        if case.find("skipped") is not None:
            totals["skipped"] += 1
        problem = case.find("failure")
        problem = case.find("error") if problem is None else problem
        if problem is None:
            continue
        classname = case.get("classname") or ""
        file = (case.get("file") or classname.replace(".", "/") + ".py").replace("\\", "/")
        module = file.removesuffix(".py").replace("/", ".")
        owner = classname[len(module) + 1 :] + "::" if classname.startswith(module + ".") else ""
        message = (problem.get("message") or "").split("\n")[0][:240]
        failures.append({"id": f"{file}::{owner}{case.get('name')}", "file": file, "message": message})
    return failures, totals


def summarise_generation_diff(report: Mapping[str, Any]) -> dict[str, Any]:
    changed = {}
    for name, entry in (report.get("pilots") or {}).items():
        if entry.get("status") == "unchanged":
            continue
        symbols = entry.get("symbols") or {}
        changed[name] = {
            "status": entry.get("status"),
            **{k: symbols[k] for k in ("added_count", "removed_count", "changed_count") if k in symbols},
            "members_delta": (entry.get("members") or {}).get("delta"),
            "documentation_delta": (entry.get("documentation") or {}).get("delta"),
            "examples_delta": (entry.get("examples") or {}).get("delta"),
        }
    return {"pilots_changed": len(changed), "pilots": changed}


def summarise_answer_diff(report: Mapping[str, Any]) -> dict[str, Any]:
    lost = [e for e in report.get("lost") or [] if "allowed" not in e]
    return {
        "totals": report.get("totals") or {},
        "old_answered": report.get("old_answered"),
        "new_answered": report.get("new_answered"),
        "lost": len(lost),
        "lost_queries": [e.get("id") for e in lost][:30],
    }


def run(options: Options, **seams: Any) -> dict[str, Any]:
    return Preparation(options, **seams).execute()


def retest(
    home: Path,
    proposal: str,
    source_repo: Path,
    rebuild: bool = False,
    run_tests: bool = True,
    **seams: Any,
) -> dict[str, Any]:
    """After a person finished manual items in the kept workspace: measure and check again, and seal a new
    proposal revision (a new content hash, which needs its own approval). With *rebuild* the containers run
    first, on the workspace files as they are (for example with newly authored examples)."""
    directory = bundle.proposal_dir(home, proposal)
    old = read_json(directory / "proposal.json")
    root_id = re.sub(r"-r\d+$", "", old["id"])
    work = Path(home) / "work" / root_id  # every revision shares the first one's workspace
    if not (work / "repo" / ".git").exists():
        raise RefreshError(f"the workspace {work} is gone; prepare the library again")
    options = Options(library=old["library"], home=Path(home), source_repo=source_repo, run_tests=run_tests)
    preparation = Preparation(options, **seams)
    preparation.family, preparation.platform = old["library"].split("_", 1)
    preparation.kind, preparation.repository = old["kind"], old["repository"]
    preparation.commit, preparation.previous = old["commit"], old["previous_commit"]
    preparation.base, preparation.image = old["base_commit"], old["image"]
    preparation.image_id = old.get("image_id")
    revisions = len(list((Path(home) / "proposals").glob(f"{root_id}-r*")))
    preparation.id = f"{root_id}-r{revisions + 2}"
    preparation.work, preparation.worktree = work, work / "repo"
    preparation.logs, preparation.reports = (
        work / f"logs-r{revisions + 2}",
        work / f"reports-r{revisions + 2}",
    )
    preparation.logs.mkdir(parents=True, exist_ok=True)
    preparation.reports.mkdir(parents=True, exist_ok=True)
    preparation.revision = f"-r{revisions + 2}"
    again = {"generation-diff", "answer-diff", "size", "tests"}
    if rebuild:
        again |= {"ingest-command", "build-verify", "ingest", "sidecars", "collect"}
        pilots = chart_pilots(preparation.worktree)
        preparation.entry = next((p for p in pilots if pilot_key(p) == old["library"]), None)
        if preparation.entry is None:
            raise RefreshError(f"the workspace chart does not name {old['library']}; prepare it again")
    else:
        preparation.data["verification"] = old.get("verification")
    preparation.record.steps = [s for s in old["steps"] if s["name"] not in again]
    preparation.record.manual = [
        m for m in old["manual"] if not (rebuild and any(note in m for note in BUILD_NOTES))
    ]
    if rebuild:
        preparation.build(needs=[])
    preparation.measure(needs=["collect"] if rebuild else [])
    return preparation.seal()


def candidates(
    snapshot: Mapping[str, Any],
    report: Mapping[str, Any],
    proposals: Sequence[Mapping[str, Any]],
    order: Sequence[str] = ("security", "data-loss", "new-library", "new-release"),
) -> list[dict[str, str]]:
    """What ``auto`` would prepare, in order; a library with a proposal for the same commit is skipped."""
    done = {(p["library"], p["commit"]) for p in proposals}
    found: dict[str, list[dict[str, str]]] = {kind: [] for kind in order}
    for item in report.get("libraries") or []:
        if item["priority"] in found and item.get("head") and item["head"] != item["indexed_commit"]:
            found[item["priority"]].append(
                {
                    "library": item["pilot"],
                    "repository": item["repository"],
                    "commit": item["head"],
                    "why": item["priority"],
                }
            )
    launchable = [
        r
        for r in (snapshot.get("repositories") or {}).values()
        if r["classification"]["class"] == classify.LAUNCHABLE and r.get("head")
    ]
    for record in sorted(launchable, key=lambda r: (-(r["classification"]["score"] or 0), r["repository"])):
        if "new-library" in found:
            found["new-library"].append(
                {
                    "library": record["library"],
                    "repository": record["repository"],
                    "commit": record["head"],
                    "why": "new-library",
                }
            )
    return [c for kind in order for c in found[kind] if (c["library"], c["commit"]) not in done]


def describe(result: Mapping[str, Any]) -> str:
    lines = [
        f"proposal {result['id']}: {'publishable' if result['publishable'] else 'NOT publishable'}",
        f"  {result['directory']}",
        f"  content-sha256 {result['content_sha256']}",
        f"  total {result['seconds_total']}s",
    ]
    lines += [f"  {s['name']:16} {s['status']:8} {s['seconds']:8.1f}s" for s in result["steps"]]
    lines += [f"  blocked: {b[:240]}" for b in result["blockers"]]
    lines += [f"  manual: {m[:240]}" for m in result["manual"]]
    lines.append(
        "Nothing was published. Publishing needs the operator's signed approval (refresh.py --help)."
    )
    return "\n".join(lines)
