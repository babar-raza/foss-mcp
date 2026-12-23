"""TC-201: each ingestion Job writes its pilot's packaging-manifest sidecar; serving reads its own.

Offline. Renders the chart with the real helm binary (image.tag set) and parses the output with
PyYAML, then reads the Dockerfiles as text and calls the real sidecar functions. A missing helm
binary FAILS these tests; it never skips them.
"""

from __future__ import annotations

import copy
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

import infra.fetch_product_reference as fetch_product_reference
import infra.fetch_recent_releases as fetch_recent_releases
from foss_mcp.mcp.routing import DeploymentConfig

REPO_ROOT = Path(__file__).resolve().parents[2]
CHART = REPO_ROOT / "infra" / "helm" / "foss-mcp"
VALUES = CHART / "values.yaml"
DOCKERFILE_SERVING = REPO_ROOT / "Dockerfile.serving"
DOCKERFILE_INGESTION = REPO_ROOT / "Dockerfile.ingestion"
TAG = "tc201-test-tag"
FETCH_COMMAND = "/app/infra/fetch_product_reference.py"
# G2/TC-275 (C2 part 2): the registry-verification step, conditioned the SAME way as
# FETCH_COMMAND (only pilots with a manifestPath get it), immediately after it.
VERIFY_INSTALL_COMMAND = "/app/infra/verify_product_reference_install.py"
# G2/TC-244: the recent-releases fetch step, appended after the chain above for EVERY pilot
# (never conditional on manifestPath - every self_extracted pilot already has a
# library.repository field).
RECENT_RELEASES_COMMAND = "/app/infra/fetch_recent_releases.py"

# infra/ is not a package; serve_http is imported from its path, as in tests/infra/test_serve_manifest_sidecar.py.
sys.path.insert(0, str(REPO_ROOT / "infra"))
import serve_http  # noqa: E402


def _helm() -> str:
    helm = shutil.which("helm")
    if helm is None:
        pytest.fail(
            "helm is not on PATH. TC-201 requires it: source scripts/toolchain/activate.ps1, "
            "which adds C:\\dev-tools\\foss-mcp\\helm\\windows-amd64."
        )
    return helm


def _render(*extra: str) -> list[dict[str, Any]]:
    result = subprocess.run(
        [_helm(), "template", "foss-mcp", str(CHART), "--set", f"image.tag={TAG}", *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return [doc for doc in yaml.safe_load_all(result.stdout) if doc]


def _values() -> dict[str, Any]:
    return yaml.safe_load(VALUES.read_text(encoding="utf-8"))


def _kind(docs: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [doc for doc in docs if doc.get("kind") == kind]


def _job(docs: list[dict[str, Any]], pilot: dict[str, Any]) -> dict[str, Any]:
    suffix = f"-ingest-{pilot['family']}-{pilot['platform']}"
    matches = [job for job in _kind(docs, "Job") if job["metadata"]["name"].endswith(suffix)]
    assert len(matches) == 1, (
        f"expected one Job for {pilot['family']}/{pilot['platform']}, got {len(matches)}"
    )
    return matches[0]


def _job_tokens(job: dict[str, Any]) -> list[str]:
    container = job["spec"]["template"]["spec"]["containers"][0]
    return shlex.split(container["args"][0])


def _flag_after(tokens: list[str], start: int, flag: str) -> str:
    index = tokens.index(flag, start)
    return tokens[index + 1]


def _fetch_tokens(tokens: list[str]) -> list[str]:
    """The tokens of the fetch step only: from its command to the end of the chain."""
    return tokens[tokens.index(FETCH_COMMAND) - 1 :]


def _claim_name(docs: list[dict[str, Any]]) -> str:
    claims = _kind(docs, "PersistentVolumeClaim")
    assert len(claims) == 1, f"expected exactly one PersistentVolumeClaim, got {len(claims)}"
    return claims[0]["metadata"]["name"]


def _pilots_with_a_manifest_path() -> list[dict[str, Any]]:
    return [p for p in _values()["ingestion"]["pilots"] if "manifestPath" in p]


def test_every_pilot_with_a_manifest_path_gets_the_fetch_step_on_the_read_write_claim() -> None:
    values = _values()
    pilots = _pilots_with_a_manifest_path()
    assert pilots, "expected at least one pilot with a manifestPath in values.yaml"
    docs = _render()
    claim = _claim_name(docs)
    mount_path = values["manifests"]["mountPath"]
    for pilot in pilots:
        job = _job(docs, pilot)
        tokens = _job_tokens(job)
        assert FETCH_COMMAND in tokens, pilot["family"] + "/" + pilot["platform"]
        # G3/TC-908: ingest.py now runs in its own initContainer (initContainers[1]), never in the
        # "sidecars" container (containers[0]) that carries the fetch step, so it can no longer be
        # found inside `tokens`. The "fetch step must run after the build and ingest steps"
        # ordering this used to assert via token position is now a structural guarantee of
        # Kubernetes' own initContainer semantics (every initContainer completes, in order,
        # before any container starts) - what remains to assert here is that the ingest step
        # really exists.
        ingest_tokens = shlex.split(job["spec"]["template"]["spec"]["initContainers"][1]["args"][0])
        assert "/app/infra/ingest.py" in ingest_tokens, (
            "the ingest step must exist in the ingest initContainer, which Kubernetes always "
            "finishes before the fetch step's sidecars container even starts"
        )
        fetch = _fetch_tokens(tokens)
        assert _flag_after(fetch, 0, "--manifest-path") == pilot["manifestPath"]
        assert _flag_after(fetch, 0, "--repository") == pilot["library"]["repository"]
        assert _flag_after(fetch, 0, "--ref") == pilot["library"]["commit"]
        pod = job["spec"]["template"]["spec"]
        volumes = {volume["name"]: volume for volume in pod["volumes"]}
        assert volumes["manifests"]["persistentVolumeClaim"]["claimName"] == claim
        mounts = {mount["mountPath"]: mount for mount in pod["containers"][0]["volumeMounts"]}
        assert mounts[mount_path].get("readOnly") is not True, (
            "the fetch step writes, so the claim is read-write"
        )


def test_the_rendered_pdf_cpp_fetch_step_passes_its_manifest_path_CMakeLists_txt() -> None:
    # The expected value is a literal, not read from values.yaml. Editing manifestPath in values.yaml
    # changes the rendered command and the value together, so the per-pilot equality above cannot
    # catch it; this literal does.
    pilot = next(
        p for p in _values()["ingestion"]["pilots"] if p["family"] == "pdf" and p["platform"] == "cpp"
    )
    docs = _render()
    fetch = _fetch_tokens(_job_tokens(_job(docs, pilot)))
    assert _flag_after(fetch, 0, "--manifest-path") == "CMakeLists.txt"


def test_the_rendered_email_python_fetch_step_passes_its_manifest_path_pyproject_toml() -> None:
    # The expected value is a literal, not read from values.yaml. Editing manifestPath in values.yaml
    # changes the rendered command and the value together, so the per-pilot equality above cannot
    # catch it; this literal does.
    pilot = next(
        p for p in _values()["ingestion"]["pilots"] if p["family"] == "email" and p["platform"] == "python"
    )
    docs = _render()
    fetch = _fetch_tokens(_job_tokens(_job(docs, pilot)))
    assert _flag_after(fetch, 0, "--manifest-path") == "pyproject.toml"


def test_the_rendered_cells_java_fetch_step_passes_its_manifest_path_pom_xml() -> None:
    # The expected value is a literal, not read from values.yaml. Editing manifestPath in values.yaml
    # changes the rendered command and the value together, so the per-pilot equality above cannot
    # catch it; this literal does. Matched on family AND platform: pdf/java, slides/java and
    # 3d/java also have platform == "java", so platform alone would not identify this pilot.
    pilot = next(
        # re-pinned by TC-551: <removed pilot> -> cells
        p
        for p in _values()["ingestion"]["pilots"]
        if p["family"] == "cells" and p["platform"] == "java"
    )
    docs = _render()
    fetch = _fetch_tokens(_job_tokens(_job(docs, pilot)))
    assert _flag_after(fetch, 0, "--manifest-path") == "pom.xml"


def test_the_rendered_3d_net_fetch_step_passes_its_manifest_path_literally() -> None:
    # The expected value is a literal, not read from values.yaml. Editing manifestPath in values.yaml
    # changes the rendered command and the value together, so the per-pilot equality above cannot
    # catch it; this literal does. Found via a real shallow clone of aspose-3d-foss/Aspose.3D-FOSS-
    # for-.NET: the packaged library's csproj lives under src/main/Aspose.ThreeD/, not the repo root
    # (the root also has a converter CLI project and a test project, neither the packaged library) -
    # unlike every other .NET pilot's manifestPath, so this is deliberately not assumed from another
    # .NET pilot's path.
    pilot = next(
        p for p in _values()["ingestion"]["pilots"] if p["family"] == "3d" and p["platform"] == "net"
    )
    docs = _render()
    fetch = _fetch_tokens(_job_tokens(_job(docs, pilot)))
    assert _flag_after(fetch, 0, "--manifest-path") == "src/main/Aspose.ThreeD/Aspose.ThreeD.csproj"


def test_the_rendered_3d_python_fetch_step_passes_its_manifest_path_literally() -> None:
    # The expected value is a literal, not read from values.yaml. Editing manifestPath in values.yaml
    # changes the rendered command and the value together, so the per-pilot equality above cannot
    # catch it; this literal does. Found via a live GitHub contents read of aspose-3d-foss/Aspose.3D-
    # FOSS-for-Python on 2026-10-07: the repo root holds setup.py, MANIFEST.in, and an aspose/ package
    # directory, with no pyproject.toml anywhere - unlike most other python pilots, so this is
    # deliberately not assumed from another python pilot's manifestPath.
    pilot = next(
        p for p in _values()["ingestion"]["pilots"] if p["family"] == "3d" and p["platform"] == "python"
    )
    docs = _render()
    fetch = _fetch_tokens(_job_tokens(_job(docs, pilot)))
    assert _flag_after(fetch, 0, "--manifest-path") == "setup.py"


def test_a_pilot_without_a_manifest_path_gets_no_fetch_step(tmp_path: Path) -> None:
    pilots = copy.deepcopy(_values()["ingestion"]["pilots"])
    for pilot in pilots:
        pilot.pop("manifestPath", None)
    # One pilot keeps its manifest path, so one render shows the step on one Job and none on the rest.
    pilots[0]["manifestPath"] = _values()["ingestion"]["pilots"][0]["manifestPath"]
    path = tmp_path / "pilots.yaml"
    path.write_text(yaml.safe_dump({"ingestion": {"pilots": pilots}}), encoding="utf-8")
    docs = _render("-f", str(path))
    assert FETCH_COMMAND in _job_tokens(_job(docs, pilots[0]))
    for pilot in pilots[1:]:
        tokens = _job_tokens(_job(docs, pilot))
        assert FETCH_COMMAND not in tokens, pilot["family"] + "/" + pilot["platform"]
        assert "fetch_product_reference" not in " ".join(tokens), pilot["family"] + "/" + pilot["platform"]


def _verify_install_tokens(tokens: list[str]) -> list[str]:
    """The tokens of the verify-install step only: from its command to the end of the chain."""
    return tokens[tokens.index(VERIFY_INSTALL_COMMAND) - 1 :]


def test_every_pilot_with_a_manifest_path_gets_the_verify_install_step_after_the_fetch_step() -> None:
    # G2/TC-275 (C2 part 2): conditioned the SAME way FETCH_COMMAND already is - only pilots with
    # a manifestPath get it - and immediately after it, on the same read-write manifests claim.
    values = _values()
    pilots = _pilots_with_a_manifest_path()
    docs = _render()
    for pilot in pilots:
        identity = pilot["family"] + "/" + pilot["platform"]
        tokens = _job_tokens(_job(docs, pilot))
        assert VERIFY_INSTALL_COMMAND in tokens, identity
        assert tokens.index(VERIFY_INSTALL_COMMAND) > tokens.index(FETCH_COMMAND), (
            "the verify-install step must run after the fetch step"
        )
        verify = _verify_install_tokens(tokens)
        assert verify[:2] == ["python", VERIFY_INSTALL_COMMAND], identity
        assert _flag_after(verify, 0, "--family") == pilot["family"], identity
        assert _flag_after(verify, 0, "--platform") == pilot["platform"], identity
        assert _flag_after(verify, 0, "--manifests-dir") == values["manifests"]["mountPath"], identity


def test_a_pilot_without_a_manifest_path_gets_no_verify_install_step_either(tmp_path: Path) -> None:
    pilots = copy.deepcopy(_values()["ingestion"]["pilots"])
    for pilot in pilots:
        pilot.pop("manifestPath", None)
    # One pilot keeps its manifest path, so one render shows the step on one Job and none on the rest.
    pilots[0]["manifestPath"] = _values()["ingestion"]["pilots"][0]["manifestPath"]
    path = tmp_path / "pilots.yaml"
    path.write_text(yaml.safe_dump({"ingestion": {"pilots": pilots}}), encoding="utf-8")
    docs = _render("-f", str(path))
    assert VERIFY_INSTALL_COMMAND in _job_tokens(_job(docs, pilots[0]))
    for pilot in pilots[1:]:
        tokens = _job_tokens(_job(docs, pilot))
        assert VERIFY_INSTALL_COMMAND not in tokens, pilot["family"] + "/" + pilot["platform"]
        assert "verify_product_reference_install" not in " ".join(tokens), (
            pilot["family"] + "/" + pilot["platform"]
        )


def test_the_verify_install_step_is_brace_grouped_with_or_true_and_precedes_recent_releases() -> None:
    # pdf/cpp has a manifestPath and is used as a stable example by other tests in this file.
    pilot = next(
        p for p in _values()["ingestion"]["pilots"] if p["family"] == "pdf" and p["platform"] == "cpp"
    )
    docs = _render()
    tokens = _job_tokens(_job(docs, pilot))
    verify_index = tokens.index(VERIFY_INSTALL_COMMAND)
    assert tokens[verify_index - 1] == "python" and tokens[verify_index - 2] == "{", tokens[
        : verify_index + 1
    ]
    assert tokens[verify_index - 3] == "&&", tokens[: verify_index + 1]
    or_index = tokens.index("||", verify_index)
    true_index = or_index + 1
    assert tokens[true_index].rstrip(";") == "true", tokens[verify_index:]
    # The verify-install step's own brace group ends the manifestPath-conditional block: only its
    # own closing "}" follows, then the unconditional recent-releases step's own "&& { python ..."
    # chain continues - mirroring how the fetch step's own closing "}" is followed by this same
    # verify-install step rather than the end of the chain.
    assert tokens[true_index + 1] == "}", tokens[verify_index:]
    assert tokens[true_index + 2 : true_index + 5] == ["&&", "{", "python"], tokens[verify_index:]
    assert tokens[true_index + 5] == RECENT_RELEASES_COMMAND, tokens[verify_index:]


def test_the_serving_deployment_mounts_the_manifests_claim_read_only() -> None:
    values = _values()
    docs = _render()
    deployments = _kind(docs, "Deployment")
    assert len(deployments) == 1, f"expected one serving Deployment, got {len(deployments)}"
    spec = deployments[0]["spec"]["template"]["spec"]
    volumes = {volume["name"]: volume for volume in spec["volumes"]}
    assert volumes["manifests"]["persistentVolumeClaim"]["claimName"] == _claim_name(docs)
    mounts = {mount["mountPath"]: mount for mount in spec["containers"][0]["volumeMounts"]}
    assert mounts[values["manifests"]["mountPath"]]["readOnly"] is True


def test_each_pilot_sidecar_name_is_distinct_and_is_the_name_its_own_pilot_writes() -> None:
    names = []
    for pilot in _pilots_with_a_manifest_path():
        names.append(fetch_product_reference.sidecar_name(pilot["family"], pilot["platform"]))
    # re-pinned by TC-551: 40 -> 32
    assert len(names) == len(set(names)) == len(_pilots_with_a_manifest_path()) == 32, names
    assert "product_reference_pdf_net.json" in names
    assert "product_reference_pdf_java.json" in names


def test_the_job_step_writes_the_sidecar_name_sidecar_name_returns_for_its_pilot() -> None:
    values = _values()
    docs = _render()
    for pilot in _pilots_with_a_manifest_path():
        fetch = _fetch_tokens(_job_tokens(_job(docs, pilot)))
        expected = f"{values['manifests']['mountPath']}/" + fetch_product_reference.sidecar_name(
            pilot["family"], pilot["platform"]
        )
        assert _flag_after(fetch, 0, "--output") == expected, pilot["family"] + "/" + pilot["platform"]


def test_the_rendered_job_command_invokes_the_fetch_script_with_the_sidecar_name_for_its_pilot() -> None:
    # Reads the command from helm template output, not from the template text. Editing the fetch
    # command in templates/ingestion-job.yaml changes this rendered command and fails here.
    values = _values()
    docs = _render()
    for pilot in _pilots_with_a_manifest_path():
        identity = pilot["family"] + "/" + pilot["platform"]
        tokens = _job_tokens(_job(docs, pilot))
        assert FETCH_COMMAND in tokens, identity
        fetch = _fetch_tokens(tokens)
        assert fetch[:2] == ["python", FETCH_COMMAND], identity
        sidecar = fetch_product_reference.sidecar_name(pilot["family"], pilot["platform"])
        assert _flag_after(fetch, 0, "--output") == f"{values['manifests']['mountPath']}/{sidecar}", identity


def test_the_fetch_step_failure_is_swallowed_but_still_logged() -> None:
    # pdf/cpp has a manifestPath and is used as a stable example by other tests in this file.
    pilot = next(
        p for p in _values()["ingestion"]["pilots"] if p["family"] == "pdf" and p["platform"] == "cpp"
    )
    docs = _render()
    job = _job(docs, pilot)
    tokens = _job_tokens(job)
    fetch_index = tokens.index(FETCH_COMMAND)
    # The fetch step is wrapped in POSIX sh brace-grouping ending in "|| echo <WARNING ...>": its
    # own failure (e.g. a transient GitHub rate limit, or OWNER-14's rejected token) can never
    # fail the Job, because the brace group's exit status is always 0 - but the failure is now
    # echoed to the Job's own stdout instead of silently discarded (G3/TC-575). Search forward
    # from FETCH_COMMAND for "||" - there may be intervening flag tokens before it.
    or_index = tokens.index("||", fetch_index)
    assert tokens[or_index + 1] == "echo", tokens[fetch_index:]
    warning_token = tokens[or_index + 2]
    assert warning_token.startswith("WARNING:") and "fetch_product_reference.py failed" in warning_token, (
        tokens[fetch_index:]
    )
    # The warning message's own trailing ";" (from the brace group's statement separator, stuck
    # to the closing quote with no space) is the last relevant token the fetch step's OWN brace
    # group ends on: the group's own closing "}" follows it, and then (G2/TC-275) the
    # verify-install step's own "&& { python ..." chain continues, immediately followed
    # (G2/TC-244) by the unconditional recent-releases step's own "&& { python ..." chain - this
    # fetch step is no longer the last one in the Job's overall chain, but its own grouping is
    # still exactly self-contained.
    assert warning_token.endswith(";"), tokens[fetch_index:]
    true_index = or_index + 2
    assert tokens[true_index + 1] == "}", tokens[fetch_index:]
    assert tokens[true_index + 2 : true_index + 5] == ["&&", "{", "python"], tokens[fetch_index:]
    assert tokens[true_index + 5] == VERIFY_INSTALL_COMMAND, tokens[fetch_index:]
    # build_chunks.py and ingest.py are NOT wrapped: a real content-publish failure in either one
    # must still fail the Job outright, exactly as before. G3/TC-908 moved each into its own
    # initContainer, so neither is chained with "&&" to anything else any more - each now runs
    # alone as that initContainer's whole command, unwrapped by any "|| true" grouping of its own,
    # so a failing exit code fails that initContainer (and so the Job) directly; it is Kubernetes'
    # own initContainer-then-container ordering, not a shell "&&", that keeps this fetch step (in
    # the "sidecars" container) from ever starting until both have already succeeded.
    init_containers = job["spec"]["template"]["spec"]["initContainers"]
    build_chunks_tokens = shlex.split(init_containers[0]["args"][0])
    ingest_tokens = shlex.split(init_containers[1]["args"][0])
    assert "/app/infra/build_chunks.py" in build_chunks_tokens
    assert "/app/infra/ingest.py" in ingest_tokens
    assert "||" not in build_chunks_tokens, "build_chunks.py must still fail the Job outright"
    assert "||" not in ingest_tokens, "ingest.py must still fail the Job outright"
    assert tokens[fetch_index - 1] == "python" and tokens[fetch_index - 2] == "{", tokens[: fetch_index + 1]


def test_every_pilot_gets_the_recent_releases_step_brace_grouped_with_or_true() -> None:
    # G2/TC-244: unlike the product-reference fetch step above, this one is unconditional - EVERY
    # pilot in values.yaml gets it, not only the ones with a manifestPath - because every
    # self_extracted pilot already has a library.repository field. Mirrors
    # test_the_fetch_step_failure_is_swallowed_but_still_logged's own shape: the step must be
    # brace-grouped with "|| true" so a transient failure here (e.g. a GitHub rate limit) can
    # never fail the whole ingestion Job, and it must still write to the exact sidecar name
    # recent_releases_sidecar_name returns for its pilot.
    values = _values()
    docs = _render()
    pilots = values["ingestion"]["pilots"]
    assert pilots, "expected at least one pilot in values.yaml"
    for pilot in pilots:
        identity = pilot["family"] + "/" + pilot["platform"]
        tokens = _job_tokens(_job(docs, pilot))
        assert RECENT_RELEASES_COMMAND in tokens, identity
        fetch_index = tokens.index(RECENT_RELEASES_COMMAND)
        assert tokens[fetch_index - 1] == "python" and tokens[fetch_index - 2] == "{", (
            identity,
            tokens[: fetch_index + 1],
        )
        and_index = fetch_index - 3
        assert tokens[and_index] == "&&", (identity, tokens[: fetch_index + 1])
        or_index = tokens.index("||", fetch_index)
        true_index = or_index + 1
        assert tokens[true_index].rstrip(";") == "true", (identity, tokens[fetch_index:])
        # This step is the LAST one in the chain: only the brace-group's own closing "}" follows.
        assert tokens[true_index + 1 :] == ["}"], (identity, tokens[fetch_index:])
        assert _flag_after(tokens, fetch_index, "--repository") == pilot["library"]["repository"], identity
        expected_sidecar = fetch_recent_releases.recent_releases_sidecar_name(
            pilot["family"], pilot["platform"]
        )
        expected_output = f"{values['manifests']['mountPath']}/{expected_sidecar}"
        assert _flag_after(tokens, fetch_index, "--output") == expected_output, identity


def test_each_pilot_recent_releases_sidecar_name_is_distinct() -> None:
    values = _values()
    pilots = values["ingestion"]["pilots"]
    names = [fetch_recent_releases.recent_releases_sidecar_name(p["family"], p["platform"]) for p in pilots]
    assert len(names) == len(set(names)) == len(pilots)
    assert "recent_releases_pdf_net.json" in names


def test_serving_with_the_pdf_java_identity_never_reads_the_pdf_net_sidecar(tmp_path: Path) -> None:
    net_sidecar = {
        "manifest_text": '<Project Sdk="Microsoft.NET.Sdk"/>',
        "platform": "net",
        "contributing": {"status": "not_present", "path": "CONTRIBUTING.md"},
        "agent_guidance": {"status": "not_present", "path": "AGENTS.md"},
    }
    (tmp_path / fetch_product_reference.sidecar_name("pdf", "net")).write_text(
        json.dumps(net_sidecar), encoding="utf-8"
    )
    # Only the pdf/net file exists, so the pdf/java identity has no sidecar of its own. Since
    # G3/TC-650, pdf/java carries a real `known_hazards` entry in config/products/pdf/java.yaml,
    # and _with_deployment_known_hazards (G3/TC-582) upgrades the None case for ANY
    # hazard-bearing deployment into a fresh ProductReferenceInputs carrying only that local
    # disclosure - so the answer here is non-None, but it must carry NONE of the pdf/net
    # sidecar's manifest-derived content: that is the cross-identity isolation this test exists
    # to prove.
    java = DeploymentConfig(family="pdf", platform="java")
    java_inputs = serve_http._serving_product_reference_inputs(tmp_path, java)
    assert java_inputs is not None
    assert java_inputs.manifest_text is None
    assert java_inputs.contributing is None
    assert java_inputs.agent_guidance is None
    assert java_inputs.platform == "java"
    assert len(java_inputs.known_hazards) > 0
    net = DeploymentConfig(family="pdf", platform="net")
    assert serve_http._serving_product_reference_inputs(tmp_path, net).platform == "net"


def test_serving_fails_at_start_when_its_identity_env_is_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(serve_http.FAMILY_ENV, raising=False)
    with pytest.raises(RuntimeError, match="FOSS_MCP_FAMILY"):
        serve_http._required_env(serve_http.FAMILY_ENV)


def test_dockerfile_serving_copies_the_fetch_module_that_serve_http_imports() -> None:
    lines = DOCKERFILE_SERVING.read_text(encoding="utf-8").splitlines()
    copies = [line for line in lines if line.startswith("COPY ") and "fetch_product_reference.py" in line]
    assert copies == ["COPY infra/fetch_product_reference.py ./infra/fetch_product_reference.py"], copies


def test_dockerfile_ingestion_copies_the_fetch_module_the_job_step_runs() -> None:
    lines = DOCKERFILE_INGESTION.read_text(encoding="utf-8").splitlines()
    copies = [line for line in lines if line.startswith("COPY ") and "fetch_product_reference.py" in line]
    assert copies == ["COPY infra/fetch_product_reference.py ./infra/fetch_product_reference.py"], copies


def test_dockerfile_serving_copies_the_recent_releases_module_that_serve_http_imports() -> None:
    lines = DOCKERFILE_SERVING.read_text(encoding="utf-8").splitlines()
    copies = [line for line in lines if line.startswith("COPY ") and "fetch_recent_releases.py" in line]
    assert copies == ["COPY infra/fetch_recent_releases.py ./infra/fetch_recent_releases.py"], copies


def test_dockerfile_ingestion_copies_the_recent_releases_module_the_job_step_runs() -> None:
    lines = DOCKERFILE_INGESTION.read_text(encoding="utf-8").splitlines()
    copies = [line for line in lines if line.startswith("COPY ") and "fetch_recent_releases.py" in line]
    assert copies == ["COPY infra/fetch_recent_releases.py ./infra/fetch_recent_releases.py"], copies


# ---------------------------------------------------------------------
# G2/TC-275 (C2 part 2): Dockerfile COPY lines for the new wiring. TC-244 itself hit and had to
# fast-follow-fix (commits e107e55/0dae519) the exact gap these tests guard against: a module
# imported at the top of serve_http.py, or run as the ingestion Job's new step, that the built
# image never actually copied in.
# ---------------------------------------------------------------------


def test_dockerfile_serving_copies_the_package_registry_module_that_serve_http_imports() -> None:
    lines = DOCKERFILE_SERVING.read_text(encoding="utf-8").splitlines()
    copies = [line for line in lines if line.startswith("COPY ") and "verify_package_registry.py" in line]
    assert copies == ["COPY infra/verify_package_registry.py ./infra/verify_package_registry.py"], copies


def test_dockerfile_ingestion_copies_the_package_registry_module_the_new_cli_imports() -> None:
    lines = DOCKERFILE_INGESTION.read_text(encoding="utf-8").splitlines()
    copies = [line for line in lines if line.startswith("COPY ") and "verify_package_registry.py" in line]
    assert copies == ["COPY infra/verify_package_registry.py ./infra/verify_package_registry.py"], copies


def test_dockerfile_ingestion_copies_the_verify_install_module_the_job_step_runs() -> None:
    lines = DOCKERFILE_INGESTION.read_text(encoding="utf-8").splitlines()
    copies = [
        line for line in lines if line.startswith("COPY ") and "verify_product_reference_install.py" in line
    ]
    assert copies == [
        "COPY infra/verify_product_reference_install.py ./infra/verify_product_reference_install.py"
    ], copies
