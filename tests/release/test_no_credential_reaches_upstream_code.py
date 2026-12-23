"""G3/TC-908 (REQ-G3-019/REQ-G3-017): no credential ever reaches the step that runs upstream code.

infra/build_chunks.py clones, builds and RUNS upstream example code (G1/TC-091's example_verifier);
its subprocesses inherit whatever environment the process that launched build_chunks.py was given.
Before this card, both the local regeneration script (scripts/release/regenerate_local.py) and the
Helm ingestion Job ran build_chunks.py in the SAME container as the step that holds the embedding
gateway credential (and, in the Helm Job, the step that holds GITHUB_TOKEN) - so build_chunks.py's
upstream-code subprocess tree always inherited both, even though it never used either.

This module proves the fix holds from BOTH sides, as two independent probes:

  1. the local script: a fake `docker run`/`helm` runner captures the exact `env=` mapping and `-e`
     flags scripts/release/regenerate_local.py launches the build_chunks.py container with, for a
     real run with a complete gateway pair AND a GitHub token present in the operator's own shell.
  2. the Helm Job: `helm template` is run for real, with a real embedding-gateway secret AND a real
     GitHub-token secret both configured, and the rendered build-chunks initContainer's env list is
     asserted to hold neither - while the ingest initContainer and sidecars container (asserted in
     the same render) DO carry their own single credential, proving the secrets really were
     configured and this is not a vacuous "nothing renders a credential" result.

Scrubbing a variable out of a process that already held it is called out, in this module's own
docstring and in AGENTS.md, as NOT sufficient - a child can still read the parent's initial
environment (e.g. /proc/<pid>/environ on Linux). Every assertion here is therefore about what a
container/process is launched WITH, never about what it is told to forget afterwards.

Offline. The local-script probe uses an in-memory fake docker/helm runner (same shape as
tests/deploy/test_regenerate_local.py's FakeRun) - no docker, no network. The Helm probe needs the
real helm binary (source scripts/toolchain/activate.ps1 first) and renders only with `helm template`
(never `helm install`) - no cluster, no network.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_DIR = REPO_ROOT / "scripts" / "release"
DEPLOY_DIR = REPO_ROOT / "scripts" / "deploy"
CHART = REPO_ROOT / "infra" / "helm" / "foss-mcp"

for _dir in (RELEASE_DIR, DEPLOY_DIR):
    if str(_dir) not in sys.path:
        sys.path.insert(0, str(_dir))

import pilots  # noqa: E402
import regenerate_local as regen  # noqa: E402

SECRET_ENDPOINT = "https://gateway.invalid/very-private-endpoint"
SECRET_KEY = "sk-test-0123456789-never-print-me"
SECRET_GH = "ghp_testtokenvalue_never_print_me"
GATEWAY_ENV = {"GPT_OSS_ENDPOINT": SECRET_ENDPOINT, "GPT_OSS_API_KEY": SECRET_KEY}
FULL_ENVIRON = {**GATEWAY_ENV, "GITHUB_TOKEN": SECRET_GH, "PATH": "/usr/bin"}

# Every credential-shaped variable name this project's ingestion path ever carries, by any name.
ALL_CREDENTIAL_NAMES = frozenset(
    {
        regen.GATEWAY_ENDPOINT_ENV,
        regen.GATEWAY_API_KEY_ENV,
        "GPT_OSS_ENDPOINT",
        "GPT_OSS_API_KEY",
        "GITHUB_TOKEN",
        "GH_TOKEN",
    }
)


def _env_pairs(cmd: list[str]) -> dict[str, str]:
    """The literal `-e NAME=VALUE` pairs of a `docker run` command (never `-e NAME` alone, which
    carries no value on the command line at all)."""
    pairs: dict[str, str] = {}
    for i in range(len(cmd) - 1):
        if cmd[i] == "-e" and "=" in cmd[i + 1]:
            name, _, value = cmd[i + 1].partition("=")
            pairs[name] = value
    return pairs


def _env_names(cmd: list[str]) -> set[str]:
    """Every variable NAME a `docker run` command's `-e` flags mention, with or without a literal
    value on the command line (`-e NAME` alone means "copy NAME from the client's own environment",
    which is exactly how this project forwards a credential - the value never appears in argv)."""
    names: set[str] = set()
    for i in range(len(cmd) - 1):
        if cmd[i] == "-e":
            names.add(cmd[i + 1].split("=", 1)[0])
    return names


# ---------------------------------------------------------------------------------------------------
# 1. the local script (scripts/release/regenerate_local.py)
# ---------------------------------------------------------------------------------------------------


class _RecordingRunner:
    """Stands in for docker/helm. Records every command and its `env=` kwarg; answers `helm
    template`, `docker image inspect` and `docker run` just well enough for one pilot to reach the
    point where both the build_chunks.py and ingest.py containers would actually be launched."""

    def __init__(self, job_yaml_text: str) -> None:
        self.job_yaml_text = job_yaml_text
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(cmd), dict(kwargs)))
        if cmd[0] == "helm":
            return subprocess.CompletedProcess(cmd, 0, self.job_yaml_text, "")
        if cmd[:3] == ["docker", "image", "inspect"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[:2] == ["docker", "run"]:
            # Never actually ingest anything: the pilot is left "failed", which is fine - this
            # probe only cares about what the build_chunks.py container was LAUNCHED with, not
            # about a real ingestion result.
            return subprocess.CompletedProcess(cmd, 1, "", "probe: not actually run")
        raise AssertionError(f"unexpected command {cmd}")

    def docker_run_calls(self) -> list[tuple[list[str], dict[str, Any]]]:
        return [(c, kw) for c, kw in self.calls if c[:2] == ["docker", "run"]]


def _rendered_job_yaml(pilot: dict[str, Any]) -> str:
    """A believable rendered Job for *pilot*, in the real chart's current shape (two initContainers
    then one sidecars container) - built with the SAME job_yaml-construction logic the real chart
    uses, so this probe exercises the real extract_job_args/build_chain code, not a stand-in for it.
    """
    key = pilots.pilot_key(pilot)
    fam, plat, kind = pilot["family"], pilot["platform"], pilot["sourceKind"]
    build_args = (
        f"python /app/infra/build_chunks.py --api-surface {pilot['apiSurface']} "
        f'--title "{key} API surface" --max-types 10 --out /tmp/{key}_chunks.json'
    )
    ingest_args = (
        f"python /app/infra/ingest.py --family {fam} --platform {plat} --source-kind {kind} "
        f"--chunks /tmp/{key}_chunks.json --manifest-store /data/manifests "
        f"--embedding-provider {regen.GATEWAY_PROVIDER} --vector-scope examples --vector-decimals 5 "
        f"--api-surface {pilot['apiSurface']} --held-by ingestion-{fam}-{plat}"
    )
    job = {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {"name": f"x-ingest-{fam}-{plat}"},
        "spec": {
            "template": {
                "spec": {
                    "initContainers": [
                        {"name": "build-chunks", "command": ["sh", "-c"], "args": [build_args]},
                        {"name": "ingest", "command": ["sh", "-c"], "args": [ingest_args]},
                    ],
                    "containers": [
                        {
                            "name": "sidecars",
                            "command": ["sh", "-c"],
                            "args": ["{ python /app/infra/fetch_recent_releases.py || true; }"],
                        }
                    ],
                }
            }
        },
    }
    return "---\n# Source: foss-mcp/templates/ingestion-job.yaml\n" + yaml.safe_dump(job)


def _seed_baseline(tmp_path: Path, pilot: dict[str, Any]) -> None:
    """An (empty) committed-baseline scope directory, so seed_work_dir's TC-510 shrink-guard
    precondition is satisfied and execute_pilot reaches the (fake) docker run at all."""
    scope = "__".join((pilot["family"], pilot["platform"], pilot["sourceKind"]))
    (tmp_path / "manifests" / scope).mkdir(parents=True)


def test_local_script_build_container_env_holds_no_credential(tmp_path: Path) -> None:
    """A real `regenerate_local.main()` run, with a complete gateway pair AND a GitHub token both
    present in the operator's own shell: the `docker run` command that launches build_chunks.py -
    the step that clones, builds and runs upstream example code - is probed directly. Neither its
    `-e` flags nor the `env=` mapping its docker-client subprocess is launched with names or carries
    any credential, by name or by value."""
    pdf_net = pilots.select_pilots(pilots.load_pilots(), ["pdf_net"])[0]
    _seed_baseline(tmp_path, pdf_net)
    runner = _RecordingRunner(_rendered_job_yaml(pdf_net))

    regen.main(
        [
            "--only",
            "pdf_net",
            "--root",
            str(tmp_path / "manifests"),
            "--cache-dest",
            str(tmp_path / "cache"),
            "--work-dir",
            str(tmp_path / "work"),
        ],
        run=runner,
        environ=FULL_ENVIRON,
        which=lambda name: f"/usr/bin/{name}",
    )

    docker_runs = runner.docker_run_calls()
    assert len(docker_runs) == 1, "the build container must be probed before the (failing) ingest step runs"
    (build_cmd, build_kwargs) = docker_runs[0]
    assert "build_chunks.py" in build_cmd[-1] and "ingest.py" not in build_cmd[-1]

    # Nothing on the command line names a credential.
    for secret in (SECRET_ENDPOINT, SECRET_KEY, SECRET_GH):
        assert secret not in " ".join(build_cmd)
    assert not (_env_names(build_cmd) & ALL_CREDENTIAL_NAMES), _env_names(build_cmd)

    # The docker CLIENT subprocess (the process that would create the build container) is never
    # even launched with a credential in ITS OWN environment - not scrubbed afterwards, never
    # present. This is the actual probe: `env=` is what subprocess.Popen gives the new process at
    # creation time, exactly like a container runtime resolves a container's env once, before its
    # PID 1 starts.
    build_env = build_kwargs["env"]
    for name in ALL_CREDENTIAL_NAMES:
        assert name not in build_env, f"{name} is in the build container's own environment"
    for secret in (SECRET_ENDPOINT, SECRET_KEY, SECRET_GH):
        assert secret not in build_env.values()


def test_local_script_ingest_container_gets_the_gateway_only_never_github(tmp_path: Path) -> None:
    """The companion positive check: the SEPARATE ingest.py container (no upstream code) is the
    only one given the embedding gateway pair, and is never given GITHUB_TOKEN either - this tool
    drops the sidecar tail entirely, so nothing it runs would ever read a GitHub token. Checked
    directly against the two functions that decide what any container is launched with, the same
    ones a real `main()` run calls (build_plan -> ingest_docker_command, gateway_credentials)."""
    ingest_cmd = regen.ingest_docker_command(
        image="foss-mcp-ingestion:regen",
        memory="4g",
        work_pilot_dir=tmp_path / "work" / "pdf_net",
        chain="python /app/infra/ingest.py --family pdf --platform net",
        name="probe-ingest",
    )
    names = _env_names(ingest_cmd)
    assert names & {regen.GATEWAY_ENDPOINT_ENV, regen.GATEWAY_API_KEY_ENV} == {
        regen.GATEWAY_ENDPOINT_ENV,
        regen.GATEWAY_API_KEY_ENV,
    }
    assert "GITHUB_TOKEN" not in names and "GH_TOKEN" not in names

    credentials = regen.gateway_credentials(FULL_ENVIRON)
    assert credentials.child_env[regen.GATEWAY_ENDPOINT_ENV] == SECRET_ENDPOINT
    assert credentials.child_env[regen.GATEWAY_API_KEY_ENV] == SECRET_KEY
    assert "GITHUB_TOKEN" not in credentials.child_env and "GH_TOKEN" not in credentials.child_env


# ---------------------------------------------------------------------------------------------------
# 2. the Helm ingestion Job
# ---------------------------------------------------------------------------------------------------


def _helm() -> str:
    helm = shutil.which("helm")
    if helm is None:
        pytest.fail(
            "helm is not on PATH. This probe requires it: source scripts/toolchain/activate.ps1, "
            "which adds C:\\dev-tools\\foss-mcp\\helm\\windows-amd64."
        )
    return helm


def _render(*extra: str) -> list[dict[str, Any]]:
    result = subprocess.run(
        [_helm(), "template", "foss-mcp", str(CHART), "--set", "image.tag=tc908-probe", *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _pdf_net_job(docs: list[dict[str, Any]]) -> dict[str, Any]:
    jobs = [
        doc
        for doc in docs
        if doc.get("kind") == "Job" and doc["metadata"]["name"].endswith("-ingest-pdf-net")
    ]
    assert len(jobs) == 1, f"expected exactly one pdf/net ingestion Job, got {len(jobs)}"
    return jobs[0]


def _env_names_of(container: dict[str, Any]) -> set[str]:
    return {entry["name"] for entry in container.get("env", [])}


def test_helm_build_chunks_initcontainer_gets_neither_credential() -> None:
    """With BOTH a real embedding-gateway secret AND a real GitHub-token secret configured, the
    build-chunks initContainer - the step that clones, builds and runs upstream example code -
    carries neither in its env list. Rendered with both secrets configured, so this is never
    vacuously true because nothing names a credential anywhere in the render (see the next test)."""
    docs = _render(
        "--set",
        "embeddingGateway.existingSecret=gw-secret",
        "--set",
        "ingestion.githubToken.existingSecret=gh-secret",
    )
    job = _pdf_net_job(docs)
    init_containers = job["spec"]["template"]["spec"]["initContainers"]
    by_name = {c["name"]: c for c in init_containers}
    assert by_name["build-chunks"]["name"] == "build-chunks"
    build_env = _env_names_of(by_name["build-chunks"])
    assert not (build_env & ALL_CREDENTIAL_NAMES), build_env


def test_helm_ingest_initcontainer_gets_the_gateway_pair_and_nothing_else() -> None:
    docs = _render(
        "--set",
        "embeddingGateway.existingSecret=gw-secret",
        "--set",
        "ingestion.githubToken.existingSecret=gh-secret",
    )
    job = _pdf_net_job(docs)
    by_name = {c["name"]: c for c in job["spec"]["template"]["spec"]["initContainers"]}
    ingest_env = _env_names_of(by_name["ingest"])
    assert {"FOSS_MCP_EMBEDDING_GATEWAY_ENDPOINT", "FOSS_MCP_EMBEDDING_GATEWAY_API_KEY"} <= ingest_env
    assert "GITHUB_TOKEN" not in ingest_env and "GH_TOKEN" not in ingest_env


def test_helm_sidecars_container_gets_the_github_token_and_nothing_else() -> None:
    docs = _render(
        "--set",
        "embeddingGateway.existingSecret=gw-secret",
        "--set",
        "ingestion.githubToken.existingSecret=gh-secret",
    )
    job = _pdf_net_job(docs)
    sidecars = job["spec"]["template"]["spec"]["containers"]
    assert len(sidecars) == 1 and sidecars[0]["name"] == "sidecars"
    sidecar_env = _env_names_of(sidecars[0])
    assert "GITHUB_TOKEN" in sidecar_env
    assert "FOSS_MCP_EMBEDDING_GATEWAY_ENDPOINT" not in sidecar_env
    assert "FOSS_MCP_EMBEDDING_GATEWAY_API_KEY" not in sidecar_env


def test_helm_build_chunks_initcontainer_runs_upstream_code_and_nothing_else_does() -> None:
    """Cross-check: build-chunks (no credential) is where build_chunks.py runs; ingest (gateway
    only) and sidecars (GitHub token only) never run it."""
    docs = _render()
    job = _pdf_net_job(docs)
    by_name = {c["name"]: c for c in job["spec"]["template"]["spec"]["initContainers"]}
    build_chunks_args = by_name["build-chunks"]["args"][0]
    ingest_args = by_name["ingest"]["args"][0]
    sidecars_args = job["spec"]["template"]["spec"]["containers"][0]["args"][0]
    assert "build_chunks.py" in build_chunks_args
    assert "build_chunks.py" not in ingest_args
    assert "build_chunks.py" not in sidecars_args
    assert "ingest.py" not in build_chunks_args


def test_helm_default_render_without_any_secret_names_no_credential_anywhere() -> None:
    """Without either secret configured (the chart's own default), no step of the Job - not even
    the ones that would otherwise carry a credential - ever names one."""
    docs = _render()
    job = _pdf_net_job(docs)
    pod = job["spec"]["template"]["spec"]
    for container in [*pod["initContainers"], *pod["containers"]]:
        names = _env_names_of(container)
        assert not (names & ALL_CREDENTIAL_NAMES), (container["name"], names)
